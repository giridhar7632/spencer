/** Task 17 (local): what gets scheduled for the monthly summary, payments to review and the daily reminder. */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { goTo, loadDraft, saveAccounts, saveCategories, saveRules } from "@/features/onboarding-logic";
import {
  DAILY_TIMES,
  DEFAULT_REMINDERS,
  loadReminderSettings,
  parseTime,
  planReminders,
  saveReminderSettings,
  timeLabel,
} from "@/features/reminders";
import { type Database, Store } from "@/repositories";

const TODAY = "2026-08-03";
const NOW = new Date(2026, 7, 3, 14, 0); // 3 Aug 2026, 2 PM local

function onboarded(withRules = false): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = NOW.getTime();
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  let draft = saveCategories(store, saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY));
  if (withRules) {
    draft = {
      ...draft,
      rules: {
        salary: { ...draft.rules.salary, amount: "90000", day: "1", mode: "AUTO" },
        sip: { ...draft.rules.sip, amount: "5000", day: "5", mode: "AUTO" },
        emi: { ...draft.rules.emi, amount: "25000", day: "10", mode: "REQUIRE_APPROVAL" },
      },
    };
    saveRules(store, draft, TODAY);
  }
  return store;
}

const at = (y: number, m: number, d: number, h = 9) => new Date(y, m - 1, d, h, 0, 0, 0);

test("settings default to the monthly summary on and the daily reminder off, and persist", () => {
  const store = onboarded();
  expect(loadReminderSettings(store)).toEqual(DEFAULT_REMINDERS);
  expect(DEFAULT_REMINDERS).toMatchObject({ monthly: true, daily: false });
  saveReminderSettings(store, { daily: true, dailyTime: "20:30" });
  expect(loadReminderSettings(store)).toEqual({ ...DEFAULT_REMINDERS, daily: true, dailyTime: "20:30" });
});

test("monthly summary: the next three 1sts at 9 AM, each opening its month's report", () => {
  const plan = planReminders(onboarded(), NOW, DEFAULT_REMINDERS).filter((p) => p.id.startsWith("monthly:"));
  expect(plan.map((p) => [p.id, p.url, p.trigger])).toEqual([
    ["monthly:2026-08", "/report?month=2026-08", { kind: "date", at: at(2026, 9, 1) }],
    ["monthly:2026-09", "/report?month=2026-09", { kind: "date", at: at(2026, 10, 1) }],
    ["monthly:2026-10", "/report?month=2026-10", { kind: "date", at: at(2026, 11, 1) }],
  ]);
  expect(plan[0]!.title).toBe("Your August summary");
  expect(plan[0]!.body).toBe("See where your money went in August and what stood out.");
});

test("monthly summary across the year end, and never in the past", () => {
  const plan = planReminders(onboarded(), new Date(2026, 11, 31, 23, 0), DEFAULT_REMINDERS).filter((p) => p.id.startsWith("monthly:"));
  expect(plan.map((p) => p.id)).toEqual(["monthly:2026-12", "monthly:2027-01", "monthly:2027-02"]);
  expect(plan[0]!.trigger).toEqual({ kind: "date", at: at(2027, 1, 1) });
  // At 10 AM on the 1st, that morning's summary has gone by.
  const later = planReminders(onboarded(), new Date(2026, 8, 1, 10, 0), DEFAULT_REMINDERS).filter((p) => p.id.startsWith("monthly:"));
  expect(later[0]!.id).toBe("monthly:2026-09");
});

test("payments to review: one per day a needs-approval rule is due; automatic ones don't notify", () => {
  const plan = planReminders(onboarded(true), NOW, DEFAULT_REMINDERS).filter((p) => p.id.startsWith("approval:"));
  expect(plan).toEqual([
    {
      id: "approval:2026-08-10",
      title: "Mom Home Loan EMI is due today",
      body: "₹25,000. Tap to approve or skip it.",
      url: "/review",
      trigger: { kind: "date", at: at(2026, 8, 10) },
    },
  ]);
});

test("switches turn each kind off; the daily reminder repeats at the chosen time", () => {
  const store = onboarded(true);
  const none = planReminders(store, NOW, { monthly: false, approvals: false, daily: false, dailyTime: "21:00" });
  expect(none).toEqual([]);
  const daily = planReminders(store, NOW, { monthly: false, approvals: false, daily: true, dailyTime: "20:30" });
  expect(daily).toEqual([
    {
      id: "daily",
      title: "Anything to add today?",
      body: "A few seconds now keeps this month's numbers right.",
      url: "/add",
      trigger: { kind: "daily", hour: 20, minute: 30 },
    },
  ]);
});

test("time helpers", () => {
  expect(timeLabel("21:00")).toBe("9:00 PM");
  expect(timeLabel("00:30")).toBe("12:30 AM");
  expect(timeLabel("12:00")).toBe("12:00 PM");
  expect(parseTime("bad")).toEqual({ hour: 21, minute: 0 });
  expect(parseTime("25:00")).toEqual({ hour: 21, minute: 0 });
  expect([DAILY_TIMES[0], DAILY_TIMES.at(-1), DAILY_TIMES.length]).toEqual(["06:00", "23:30", 36]);
});
