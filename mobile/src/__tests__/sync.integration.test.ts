/**
 * The real sync engine and API client against a real backend (backend/scripts/dev_sync_server.py).
 * Skipped unless SPENCER_API_URL and SPENCER_TEST_TOKEN are set, so `npm test` stays offline.
 */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { newExpenseDraft, saveExpense } from "@/features/expenses";
import { newEntryDraft, saveEntry } from "@/features/entries";
import { goTo, loadDraft, saveAccounts, saveCategories, saveRules } from "@/features/onboarding-logic";
import { materialize } from "@/features/recurring";
import { type Database, Store } from "@/repositories";
import { createSyncApi } from "@/sync/api";
import { SyncEngine } from "@/sync/engine";
import { getMeta } from "@/sync/local";

const url = process.env.SPENCER_API_URL;
const token = process.env.SPENCER_TEST_TOKEN;
const run = url && token ? describe : describe.skip;
const TODAY = new Date().toISOString().slice(0, 10);

function phone(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  return new Store(db as unknown as Database, { now: () => new Date().toISOString(), newId: () => uuid7((n) => randomBytes(n)) });
}

run("sync against the real backend", () => {
  const api = createSyncApi(url ?? "");
  const auth = { token: async () => token ?? null, refresh: async () => null };

  test("phone A's offline data reaches the server and a fresh phone B gets all of it", async () => {
    const a = phone();
    let draft = saveAccounts(a, goTo(a, loadDraft(a), 1), TODAY);
    draft = saveCategories(a, draft);
    // A SIP due yesterday... and today: the phone adds the occurrence itself, offline.
    const day = String(Number(TODAY.slice(8, 10)));
    saveRules(a, { ...draft, rules: { ...draft.rules, sip: { ...draft.rules.sip, amount: "5000", day, mode: "AUTO" } } }, TODAY);
    expect(materialize(a, TODAY)).toBe(1);
    const food = a.categories().find((c) => c.name === "Food")!.id;
    const lunch = saveExpense(a, { ...newExpenseDraft(a, TODAY), amount: "450", categoryId: food, description: "Lunch" }, TODAY);
    expect(lunch.ok).toBe(true);
    const cash = saveEntry(a, { ...newEntryDraft(a, "transfer", TODAY, { preset: "withdraw" }), amount: "2000" }, TODAY);
    expect(cash.ok).toBe(true);

    const report = await new SyncEngine(a, api, auth).run();
    expect(report.message ?? report.status).toBe("synced");
    expect(report.failed).toBe(0);
    expect(a.outbox()).toEqual([]);
    expect(a.db.select().from(schema.transactions).all().every((t) => t.syncStatus === "synced")).toBe(true);

    const b = phone();
    const pulled = await new SyncEngine(b, api, auth).run();
    expect(pulled.status).toBe("synced");
    const names = b.accounts().map((x) => x.name).sort();
    expect(names).toEqual(["Bank account", "Cash wallet", "Credit card", "Investments"]);
    const txs = b.db.select().from(schema.transactions).all();
    expect(txs.map((t) => [t.type, t.amountPaise, t.description]).sort()).toEqual([
      ["EXPENSE", 45000, "Lunch"],
      ["INVESTMENT", 500000, "SIP"],
      ["TRANSFER", 200000, "Cash withdrawal"],
    ]);
    expect(b.recurring().map((r) => [r.description, r.nextOccurrenceOn > TODAY])).toEqual([["SIP", true]]);
    expect(materialize(b, TODAY)).toBe(0); // the occurrence came down with the same id
    expect(Number(getMeta(b, "pull_cursor"))).toBeGreaterThan(0);

    // B signs in later with the same defaults created offline: names collide and are remapped.
    const c = phone();
    saveCategories(c, saveAccounts(c, goTo(c, loadDraft(c), 1), TODAY));
    const again = await new SyncEngine(c, api, auth).run();
    await new SyncEngine(c, api, auth).run();
    expect(again.status).toBe("synced");
    expect(c.categories().filter((x) => x.name === "Food")).toHaveLength(1);
    expect(c.categories().find((x) => x.name === "Food")!.id).toBe(food);
    expect(c.accounts().find((x) => x.name === "Bank account")!.id).toBe(a.accounts().find((x) => x.name === "Bank account")!.id);
  }, 60_000);
});
