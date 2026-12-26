/** Task 12 on the phone: shared recurrence fixtures, materialisation, approvals, the rule editor. */
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { nextOccurrence, OCCURRENCE_NAMESPACE, occurrenceId, occurrences, type Schedule, uuid5 } from "@/domain/recurrence";
import { monthSummary } from "@/features/expenses";
import { goTo, loadDraft, saveAccounts, saveCategories, saveRules } from "@/features/onboarding-logic";
import {
  decide,
  describeSchedule,
  draftFromRule,
  listRules,
  materialize,
  newRuleDraft,
  pendingOccurrences,
  previewDates,
  saveRule,
} from "@/features/recurring";
import { type Database, Store } from "@/repositories";

const FIXTURES = path.join(__dirname, "../../../shared/fixtures/recurrence");

describe("shared recurrence fixtures", () => {
  const files = fs.readdirSync(FIXTURES).filter((f) => /^\d+_.*\.json$/.test(f)).sort();
  test("are present", () => expect(files.length).toBeGreaterThanOrEqual(5));

  test.each(files)("%s", (file) => {
    const f = JSON.parse(fs.readFileSync(path.join(FIXTURES, file), "utf8"));
    const rule: Schedule = { frequency: f.rule.frequency, startOn: f.rule.start_on, dayOfMonth: f.rule.day_of_month ?? null, endOn: f.rule.end_on ?? null };
    for (const w of f.windows) {
      const got = occurrences(rule, w.from, w.to, w.cap ?? 400);
      if (w.expected) expect(got).toEqual(w.expected);
      else expect([got.length, got[0], got.at(-1)]).toEqual([w.expected_count, w.expected_first, w.expected_last]);
    }
    for (const n of f.next) expect(nextOccurrence(rule, n.after)).toBe(n.expected);
  });

  test("occurrence ids match the server's uuid5", () => {
    const f = JSON.parse(fs.readFileSync(path.join(FIXTURES, "ids.json"), "utf8"));
    expect(f.namespace).toBe(OCCURRENCE_NAMESPACE);
    for (const c of f.ids) expect(occurrenceId(c.rule_id, c.on)).toBe(c.id);
    // RFC 9562 test vector: uuid5(DNS namespace, "www.example.com").
    expect(uuid5("6ba7b810-9dad-11d1-80b4-00c04fd430c8", "www.example.com")).toBe("2ed6657d-e927-568b-95e1-2665a8aea6a2");
  });
});

function onboarded(today: string) {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse(`${today}T06:00:00Z`);
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  let draft = saveAccounts(store, goTo(store, loadDraft(store), 1), today);
  draft = saveCategories(store, draft);
  draft = {
    ...draft,
    rules: {
      salary: { ...draft.rules.salary, amount: "90000", day: "1" },
      sip: { ...draft.rules.sip, amount: "5000", day: "5", mode: "AUTO" },
      emi: { ...draft.rules.emi, amount: "25000", day: "10", mode: "REQUIRE_APPROVAL" },
    },
  };
  saveRules(store, draft, today);
  return store;
}

const ruleNamed = (store: Store, name: string) => store.recurring().find((r) => r.description === name)!;
const occurrencesOf = (store: Store, ruleId: string) =>
  store.db.select().from(schema.transactions).where(eq(schema.transactions.recurringTransactionId, ruleId)).all();

describe("materialisation", () => {
  test("creates due occurrences with the server's ids, auto ones posted and the loan pending", () => {
    const store = onboarded("2026-08-03"); // salary next 2026-09-01, SIP 08-05, EMI 08-10
    expect(materialize(store, "2026-08-03")).toBe(0);
    expect(materialize(store, "2026-08-12")).toBe(2);
    const sip = ruleNamed(store, "SIP");
    const emi = ruleNamed(store, "Mom Home Loan EMI");
    expect(occurrencesOf(store, sip.id)).toEqual([
      expect.objectContaining({ id: occurrenceId(sip.id, "2026-08-05"), status: "POSTED", type: "INVESTMENT", source: "RECURRING", occurredOn: "2026-08-05" }),
    ]);
    expect(occurrencesOf(store, emi.id)[0]).toMatchObject({ status: "PENDING_APPROVAL", amountPaise: 2_500_000 });
    expect(ruleNamed(store, "SIP").nextOccurrenceOn).toBe("2026-09-05");
    // Pending isn't spending until approved.
    expect(monthSummary(store, "2026-08-12")).toMatchObject({ spentPaise: 0, investedPaise: 500_000 });
    expect(pendingOccurrences(store).map((t) => t.description)).toEqual(["Mom Home Loan EMI"]);
  });

  test("running it twice creates one row, even if the rule's cache is rewound", () => {
    const store = onboarded("2026-08-03");
    materialize(store, "2026-10-06");
    const sip = ruleNamed(store, "SIP");
    expect(occurrencesOf(store, sip.id).map((t) => t.occurredOn)).toEqual(["2026-08-05", "2026-09-05", "2026-10-05"]);
    store.save("recurring_transaction", { id: sip.id, nextOccurrenceOn: "2026-08-05" } as never);
    expect(materialize(store, "2026-10-06")).toBe(0);
    expect(occurrencesOf(store, sip.id)).toHaveLength(3);
  });

  test("approving counts it; skipping keeps it so it's never created again", () => {
    const store = onboarded("2026-08-03");
    materialize(store, "2026-09-11");
    // Salary is "ask me first" by default too; take the two loan instalments.
    const [august, september] = pendingOccurrences(store).filter((t) => t.description === "Mom Home Loan EMI");
    expect(decide(store, august!.id, true)!.status).toBe("POSTED");
    expect(decide(store, september!.id, false)!.status).toBe("SKIPPED");
    expect(decide(store, september!.id, true)).toBeNull(); // no longer pending
    expect(monthSummary(store, "2026-08-31").spentPaise).toBe(2_500_000);
    const emi = ruleNamed(store, "Mom Home Loan EMI");
    store.save("recurring_transaction", { id: emi.id, nextOccurrenceOn: "2026-09-10" } as never);
    materialize(store, "2026-09-11");
    expect(occurrencesOf(store, emi.id).map((t) => t.status)).toEqual(["POSTED", "SKIPPED"]);
  });

  test("pause and resume don't fill in the paused months", () => {
    const store = onboarded("2026-08-03");
    const sip = ruleNamed(store, "SIP");
    expect(saveRule(store, { ...draftFromRule(sip), isActive: false }, "2026-08-04", sip.id).ok).toBe(true);
    materialize(store, "2026-11-20"); // the salary and the loan keep running; the SIP doesn't
    expect(occurrencesOf(store, sip.id)).toHaveLength(0);
    const resumed = saveRule(store, { ...draftFromRule(ruleNamed(store, "SIP")), isActive: true }, "2026-11-20", sip.id);
    expect(resumed.ok && resumed.rule.nextOccurrenceOn).toBe("2026-12-05");
    materialize(store, "2026-12-06");
    expect(occurrencesOf(store, sip.id).map((t) => t.occurredOn)).toEqual(["2026-12-05"]);
  });
});

describe("the rule editor", () => {
  test("a new monthly expense starts from today and previews its next dates", () => {
    const store = onboarded("2026-08-03");
    const rent = store.categories().find((c) => c.name === "Bills & Utilities")!.id;
    const draft = { ...newRuleDraft(store, "2026-08-03"), description: "Rent", amount: "18000", categoryId: rent, day: "31" };
    expect(previewDates(draft, "2026-08-03")).toEqual(["2026-08-31", "2026-09-30", "2026-10-31"]);
    const saved = saveRule(store, draft, "2026-08-03");
    expect(saved.ok && saved.rule).toMatchObject({ type: "EXPENSE", paymentMethod: "UPI", dayOfMonth: 31, nextOccurrenceOn: "2026-08-31", approvalMode: "AUTO" });
    expect(listRules(store).map((r) => r.description)).toContain("Rent");
    expect(describeSchedule({ frequency: "MONTHLY", dayOfMonth: 31 })).toBe("Monthly on the 31st (or the last day)");
    expect(describeSchedule({ frequency: "MONTHLY", dayOfMonth: 2 })).toBe("Monthly on the 2nd");
  });

  test("validation names each problem", () => {
    const store = onboarded("2026-08-03");
    const bad = saveRule(store, { ...newRuleDraft(store, "2026-08-03"), day: "32" }, "2026-08-03");
    expect(bad.ok || bad.errors).toEqual({
      description: "Give it a name, like “Rent” or “Salary”",
      amount: "Enter an amount",
      day: "Pick a day from 1 to 31",
      category: "Pick a category",
    });
    const cash = store.accounts().find((a) => a.type === "CASH")!.id;
    const invest = saveRule(store, { ...newRuleDraft(store, "2026-08-03"), type: "INVESTMENT", description: "SIP 2", amount: "100", investAccountId: cash }, "2026-08-03");
    expect(invest.ok || invest.errors.investAccount).toBe("Choose your investments account");
  });

  test("changing the day reschedules from today; changing the amount affects new ones only", () => {
    const store = onboarded("2026-08-03");
    materialize(store, "2026-08-06");
    const sip = ruleNamed(store, "SIP");
    const edited = saveRule(store, { ...draftFromRule(sip), amount: "7000", day: "20" }, "2026-08-06", sip.id);
    expect(edited.ok && edited.rule.nextOccurrenceOn).toBe("2026-08-20");
    materialize(store, "2026-08-21");
    expect(occurrencesOf(store, sip.id).map((t) => [t.occurredOn, t.amountPaise])).toEqual([
      ["2026-08-05", 500_000],
      ["2026-08-20", 700_000],
    ]);
  });
});
