/**
 * The shared golden fixtures (shared/fixtures/analytics/*.json) through the phone's local
 * SQLite queries. The backend runs the same files through its HTTP API
 * (backend/tests/analytics/test_golden_fixtures.py), so the two cannot drift apart.
 */
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { monthRange } from "@/domain/dates";
import { ratioBps, shareBps } from "@/domain/analytics";
import { uuid7 } from "@/domain/ids";
import { accountSpend, cardSummary, cashSummary, categorySpend, monthSummaryFigures, paymentMethodSpend } from "@/features/analytics";
import { type Database, Store } from "@/repositories";

const FIXTURES = path.join(__dirname, "../../../shared/fixtures/analytics");

function openStore(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse("2026-08-17T06:00:00Z");
  return new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
}

interface Fixture {
  description: string;
  accounts: { key: string; type: string; name?: string; opening_balance_paise?: number; opening_balance_on?: string | null }[];
  categories: { key: string; name: string; kind: "EXPENSE" | "INVESTMENT" }[];
  transactions: {
    key?: string;
    type: string;
    amount_paise: number;
    occurred_on: string;
    category?: string;
    payment_method?: string;
    from?: string;
    to?: string;
    refund_of?: string;
    status?: string;
    source?: string;
    deleted?: boolean;
    description?: string;
  }[];
  expected: Record<string, Record<string, any>>;
}

/** Insert a fixture's rows directly (imports, pending and skipped rows can't come from quick add). */
function seed(store: Store, f: Fixture): Map<string, string> {
  const ids = new Map<string, string>();
  for (const a of f.accounts) {
    const row = store.save("account", {
      name: a.name ?? a.key,
      type: a.type as schema.Account["type"],
      openingBalancePaise: a.opening_balance_paise ?? 0,
      openingBalanceOn: a.opening_balance_on ?? null,
    });
    ids.set(a.key, row.id);
  }
  for (const c of f.categories) ids.set(c.key, store.save("category", { name: c.name, kind: c.kind }).id);
  const ref = (key?: string) => (key ? ids.get(key)! : null);
  for (const t of f.transactions) {
    const row = store.save("transaction", {
      type: t.type as schema.Transaction["type"],
      status: (t.status ?? "POSTED") as schema.Transaction["status"],
      amountPaise: t.amount_paise,
      occurredOn: t.occurred_on,
      description: t.description ?? t.type.toLowerCase(),
      categoryId: ref(t.category),
      paymentMethod: (t.payment_method ?? null) as schema.Transaction["paymentMethod"],
      fromAccountId: ref(t.from),
      toAccountId: ref(t.to),
      refundOfTransactionId: ref(t.refund_of),
      source: (t.source ?? "MANUAL") as schema.Transaction["source"],
    });
    if (t.key) ids.set(t.key, row.id);
    if (t.deleted) store.remove("transaction", row.id);
  }
  return ids;
}

const files = fs.readdirSync(FIXTURES).filter((f) => f.endsWith(".json")).sort();

test("the shared fixtures are present", () => {
  expect(files.length).toBeGreaterThanOrEqual(6);
});

describe.each(files)("%s", (file) => {
  const fixture = JSON.parse(fs.readFileSync(path.join(FIXTURES, file), "utf8")) as Fixture;
  const store = openStore();
  const ids = seed(store, fixture);
  const keyOf = new Map([...ids].map(([k, v]) => [v, k]));

  for (const [month, expected] of Object.entries(fixture.expected)) {
    if (expected.summary) {
      test(`${month} summary`, () => {
        expect(monthSummaryFigures(store, month)).toEqual(expected.summary);
      });
    }
    if (expected.categories) {
      test(`${month} categories`, () => {
        const { start, end } = monthRange(month);
        const got = categorySpend(store, start, end).map((c) => ({
          category: c.categoryId ? keyOf.get(c.categoryId) : null,
          amount_paise: c.amountPaise,
          count: c.count,
          share_bps: c.shareBps,
        }));
        expect(got).toEqual(expected.categories);
      });
    }
    if (expected.payment_methods) {
      test(`${month} payment methods`, () => {
        const got = paymentMethodSpend(store, month).map((m) => ({
          payment_method: m.paymentMethod,
          amount_paise: m.amountPaise,
          count: m.count,
          share_bps: m.shareBps,
        }));
        expect(got).toEqual(expected.payment_methods);
      });
    }
    if (expected.cash) {
      test(`${month} cash`, () => {
        const got = cashSummary(store, month);
        expect(Object.fromEntries(Object.keys(expected.cash).map((k) => [k, got[k as keyof typeof got]]))).toEqual(expected.cash);
      });
    }
    if (expected.credit_cards) {
      test(`${month} credit cards`, () => {
        const got = cardSummary(store, month);
        expect(
          Object.fromEntries(Object.keys(expected.credit_cards).map((k) => [k, got[k as keyof typeof got]])),
        ).toEqual(expected.credit_cards);
      });
    }
    if (expected.accounts) {
      test(`${month} accounts`, () => {
        const got = accountSpend(store, month).map((a) => ({
          account: a.accountId ? keyOf.get(a.accountId) : null,
          amount_paise: a.amountPaise,
          count: a.count,
          share_bps: a.shareBps,
        }));
        expect(got).toEqual(expected.accounts);
      });
    }
  }
});

test("basis points round half away from zero, like the server", () => {
  expect(ratioBps(1, 3)).toBe(3333);
  expect(ratioBps(2, 3)).toBe(6667);
  expect(ratioBps(1, 8)).toBe(1250);
  expect(ratioBps(-1, 3)).toBe(-3333);
  expect(ratioBps(5, 0)).toBeNull();
  expect(shareBps(5, 0)).toBeNull();
  expect(shareBps(-9000, -9000)).toBeNull(); // no positive spending to share
});
