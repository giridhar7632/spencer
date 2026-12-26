/**
 * Repositories against a real in-memory SQLite (better-sqlite3), migrated with the same SQL
 * files the app ships. Drizzle's sync API is identical for expo-sqlite and better-sqlite3.
 */
import { randomBytes } from "node:crypto";
import path from "node:path";

import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";

import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import {
  type Clock,
  type Database,
  DuplicateNameError,
  InvalidPaymentDefaultError,
  Store,
  toPayload,
} from "@/repositories";

class TestClock implements Clock {
  ms = Date.parse("2026-08-17T06:00:00Z");
  now(): string {
    this.ms += 1000;
    return new Date(this.ms).toISOString();
  }
  newId(): string {
    return uuid7((n) => randomBytes(n), this.ms);
  }
}

function openStore(): { store: Store; sqlite: BetterSqlite3.Database } {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  return { store: new Store(db as unknown as Database, new TestClock()), sqlite };
}

const bank = { name: "HDFC Savings", type: "BANK" as const, openingBalancePaise: 0 };

test("a save writes the row and one queued outbox entry", () => {
  const { store } = openStore();
  const account = store.save("account", bank);
  expect(account).toMatchObject({ name: "HDFC Savings", version: 0, syncStatus: "pending" });
  const ops = store.outbox();
  expect(ops).toHaveLength(1);
  expect(ops[0]).toMatchObject({
    entity: "account",
    entityId: account.id,
    kind: "upsert",
    baseVersion: 0,
    status: "queued",
  });
  expect(JSON.parse(ops[0]!.payload)).toMatchObject({
    id: account.id,
    name: "HDFC Savings",
    type: "BANK",
    opening_balance_paise: 0,
    is_archived: false,
    deleted_at: null,
  });
});

test("the payload uses server field names and drops local sync columns", () => {
  expect(
    toPayload({ id: "a", openingBalancePaise: 5, syncStatus: "pending", version: 2, serverSeq: 9 }),
  ).toEqual({ id: "a", opening_balance_paise: 5 });
});

test("repeated edits before sync coalesce into one entry with a new op id", () => {
  const { store } = openStore();
  const account = store.save("account", bank);
  const first = store.outbox()[0]!;
  store.save("account", { ...bank, id: account.id, name: "HDFC" });
  store.save("account", { ...bank, id: account.id, name: "HDFC Salary" });
  const ops = store.outbox();
  expect(ops).toHaveLength(1);
  expect(ops[0]!.opId).not.toBe(first.opId);
  expect(ops[0]!.baseVersion).toBe(first.baseVersion);
  expect(JSON.parse(ops[0]!.payload).name).toBe("HDFC Salary");
});

test("an edit after the queued change was sent gets its own entry", () => {
  const { store, sqlite } = openStore();
  const account = store.save("account", bank);
  sqlite.prepare("UPDATE outbox SET status = 'in_flight'").run();
  store.save("account", { ...bank, id: account.id, name: "HDFC" });
  expect(store.outbox().map((o) => o.status)).toEqual(["in_flight", "queued"]);
});

test("saving identical values changes nothing and queues nothing", () => {
  const { store, sqlite } = openStore();
  const account = store.save("account", bank);
  sqlite.prepare("DELETE FROM outbox").run();
  const again = store.save("account", { ...bank, id: account.id });
  expect(again.updatedAt).toBe(account.updatedAt);
  expect(store.outbox()).toHaveLength(0);
});

test("a delete is a tombstone with a delete entry replacing the queued upsert", () => {
  const { store } = openStore();
  const food = store.save("category", { name: "Food", kind: "EXPENSE" });
  store.remove("category", food.id);
  expect(store.categories({ includeInactive: true })).toHaveLength(0);
  const ops = store.outbox();
  expect(ops).toHaveLength(1);
  expect(ops[0]!.kind).toBe("delete");
  expect(JSON.parse(ops[0]!.payload).deleted_at).not.toBeNull();
});

test("a deleted record can be restored by saving it again", () => {
  const { store } = openStore();
  const food = store.save("category", { name: "Food", kind: "EXPENSE" });
  store.remove("category", food.id);
  store.save("category", { id: food.id, name: "Food", kind: "EXPENSE" });
  expect(store.categories().map((c) => c.name)).toEqual(["Food"]);
  expect(store.outbox()[0]!.kind).toBe("upsert");
});

test("row and outbox entry are written atomically", () => {
  const { store, sqlite } = openStore();
  // Make every outbox insert fail; the account must not be stored either.
  sqlite.exec(
    "CREATE TRIGGER no_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'outbox down'); END",
  );
  expect(() => store.save("account", bank)).toThrow("outbox down");
  expect(store.accounts()).toHaveLength(0);
});

test("batch makes several saves all-or-nothing", () => {
  const { store } = openStore();
  expect(() =>
    store.batch((s) => {
      s.save("account", bank);
      s.save("account", { ...bank, name: "hdfc savings" }); // duplicate name
    }),
  ).toThrow(DuplicateNameError);
  expect(store.accounts()).toHaveLength(0);
  expect(store.outbox()).toHaveLength(0);
});

test("names are unique case-insensitively, but a deleted name can be reused", () => {
  const { store } = openStore();
  const food = store.save("category", { name: "Food", kind: "EXPENSE" });
  expect(() => store.save("category", { name: "FOOD", kind: "EXPENSE" })).toThrow(
    DuplicateNameError,
  );
  store.remove("category", food.id);
  expect(store.save("category", { name: "food", kind: "EXPENSE" }).name).toBe("food");
});

test("payment defaults enforce the account type and keep one row per method", () => {
  const { store } = openStore();
  const account = store.save("account", bank);
  const cash = store.save("account", { name: "Wallet", type: "CASH", openingBalancePaise: 0 });
  store.setPaymentDefault("UPI", account.id);
  expect(() => store.setPaymentDefault("UPI", cash.id)).toThrow(InvalidPaymentDefaultError);
  expect(() => store.setPaymentDefault("CASH", "missing")).toThrow(InvalidPaymentDefaultError);
  store.setPaymentDefault("CASH", cash.id);
  const other = store.save("account", { ...bank, name: "ICICI" });
  store.setPaymentDefault("UPI", other.id);
  expect(store.paymentDefaults()).toEqual({ UPI: other.id, CASH: cash.id });
  const defaultOps = store.outbox().filter((o) => o.entity === "payment_method_default");
  expect(defaultOps).toHaveLength(2); // the UPI change coalesced into its first entry
});

test("inactive categories are hidden unless asked for", () => {
  const { store } = openStore();
  store.save("category", { name: "Food", kind: "EXPENSE", sortOrder: 1 });
  store.save("category", { name: "Flat", kind: "EXPENSE", isActive: false, sortOrder: 2 });
  expect(store.categories().map((c) => c.name)).toEqual(["Food"]);
  expect(store.categories({ includeInactive: true }).map((c) => c.name)).toEqual(["Food", "Flat"]);
});

test("the database rejects broken rows even if the UI misses them", () => {
  const { store } = openStore();
  expect(() =>
    store.save("account", { name: "", type: "BANK", openingBalancePaise: 0 }),
  ).toThrow(/CHECK constraint/);
  expect(() =>
    store.save("payment_method_default", { paymentMethod: "UPI", accountId: "nope" }),
  ).toThrow(/FOREIGN KEY/);
});

test("settings are local and never queued", () => {
  const { store } = openStore();
  expect(store.getSetting("onboarding")).toBeNull();
  store.setSetting("onboarding", { step: 2 });
  store.setSetting("onboarding", { step: 3 });
  expect(store.getSetting("onboarding")).toEqual({ step: 3 });
  expect(store.outbox()).toHaveLength(0);
});
