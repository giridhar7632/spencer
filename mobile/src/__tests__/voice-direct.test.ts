/**
 * Direct Supabase mode: the voice checks ported from backend/app/modules/voice/enrich.py (same
 * cases as backend/tests/voice/test_enrich.py and the golden transcripts), the LLM function
 * client, and the Supabase sync client's requests.
 */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { addDays } from "@/domain/dates";
import { uuid7 } from "@/domain/ids";
import {
  type CategoryRef,
  defaultMethod,
  expandRepeat,
  type Repeat,
  repeatLabel,
  type EnrichContext,
  enrich,
  parseExtraction,
  type ProposedTxn,
  type RecentTxn,
  similar,
  similarityRatio,
  toPaise,
} from "@/domain/voice-enrich";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import { createDirectVoiceApi } from "@/features/voice-direct";
import { type Database, Store } from "@/repositories";
import { ApiError, createSupabaseAccountApi, createSupabaseSyncApi } from "@/sync/api";

const TODAY = "2027-03-10";
const FOOD: CategoryRef = { id: "food", name: "Food" };
const TRANSPORT: CategoryRef = { id: "transport", name: "Transport" };
const [BANK, CARD, CASH] = ["bank", "card", "cash"];

const ctx = (kw: Partial<EnrichContext> = {}): EnrichContext => ({
  today: TODAY,
  categories: [FOOD, TRANSPORT],
  defaults: { UPI: BANK, CARD, CASH },
  lastMethod: null,
  recent: [],
  ...kw,
});

const txn = (kw: Partial<ProposedTxn> = {}): ProposedTxn => ({
  type: "EXPENSE",
  amount: "450",
  description: "Lunch",
  category: "Food",
  payment_method: null,
  occurred_on: TODAY,
  confidence: 0.9,
  repeat: null,
  ...kw,
});

const one = (t: ProposedTxn, c: EnrichContext = ctx()) => {
  const { proposals } = enrich({ transactions: [t], unparsed_fragments: [] }, c);
  expect(proposals).toHaveLength(1);
  return proposals[0]!;
};

const recentTxn = (kw: Partial<RecentTxn>): RecentTxn => ({
  id: String(Math.random()),
  type: "EXPENSE",
  amountPaise: 45_000,
  description: "Lunch",
  occurredOn: TODAY,
  categoryId: null,
  ...kw,
});

describe("post-validation (same cases as the server)", () => {
  test("paise are exact and capped at ten lakh", () => {
    expect(toPaise("450")).toBe(45_000);
    expect(toPaise("99.50")).toBe(9_950);
    expect(toPaise("99.5")).toBe(9_950);
    expect(toPaise("1000000")).toBe(100_000_000);
    expect(toPaise("1000000.01")).toBeNull();
    expect(toPaise("0")).toBeNull();
    expect(toPaise("1.005")).toBeNull();
  });

  test("over the cap becomes an unparsed fragment", () => {
    const out = enrich({ transactions: [txn({ amount: "5000000", description: "Flat" })], unparsed_fragments: [] }, ctx());
    expect(out).toEqual({ proposals: [], unparsed: ["Flat ₹5000000"] });
  });

  test("category matches case-insensitively; unknown ones are cleared and flagged", () => {
    const p = one(txn({ category: "  food " }));
    expect([p.category_id, p.category_name, p.flags]).toEqual(["food", "Food", ["method_inferred"]]);
    const q = one(txn({ category: "Groceries" }));
    expect(q.category_id).toBeNull();
    expect(q.flags).toContain("needs_category");
  });

  test("past dates up to a year back are kept (older than 2 months are marked); others become today", () => {
    expect(one(txn({ occurred_on: addDays(TODAY, -60) })).flags).toEqual(["method_inferred"]);
    const november = one(txn({ occurred_on: addDays(TODAY, -100) }));
    expect([november.occurred_on, november.flags]).toEqual([addDays(TODAY, -100), ["old_date", "method_inferred"]]);
    for (const day of [addDays(TODAY, -367), addDays(TODAY, 1)]) {
      const p = one(txn({ occurred_on: day }));
      expect(p.occurred_on).toBe(TODAY);
      expect(p.flags).toContain("date_adjusted");
    }
  });

  test("a missing method uses the last one, then the first default", () => {
    expect(defaultMethod(ctx({ lastMethod: "CASH" }))).toBe("CASH");
    expect(defaultMethod(ctx())).toBe("UPI");
    expect(defaultMethod(ctx({ defaults: { CARD } }))).toBe("CARD");
    expect(defaultMethod(ctx({ defaults: {} }))).toBe("UPI");
    const p = one(txn(), ctx({ lastMethod: "CASH" }));
    expect([p.payment_method, p.account_id]).toEqual(["CASH", CASH]);
    const spoken = one(txn({ payment_method: "CARD" }), ctx({ lastMethod: "CASH" }));
    expect([spoken.payment_method, spoken.account_id, spoken.flags]).toEqual(["CARD", CARD, []]);
  });

  test("income lands in the UPI account without a category", () => {
    const p = one(txn({ type: "INCOME", description: "Salary", category: "Food", payment_method: "CASH" }));
    expect([p.category_id, p.payment_method, p.account_id, p.flags]).toEqual([null, null, BANK, []]);
  });

  test("a backdated entry is checked for duplicates around its own date", () => {
    const old = recentTxn({ id: "old", occurredOn: addDays(TODAY, -90) });
    expect(one(txn({ occurred_on: addDays(TODAY, -91) }), ctx({ recent: [old] })).duplicate_of).toBe("old");
    expect(one(txn({ occurred_on: addDays(TODAY, -95) }), ctx({ recent: [old] })).duplicate_of).toBeNull();
  });

  test("duplicate hint needs the same type and amount, similar text and the last two days", () => {
    const dup = recentTxn({ id: "dup", description: "Lunch at office", occurredOn: addDays(TODAY, -2) });
    const p = one(txn(), ctx({ recent: [dup] }));
    expect(p.duplicate_of).toBe("dup");
    expect(p.flags).toContain("possible_duplicate");
    const others = [
      recentTxn({ occurredOn: addDays(TODAY, -3) }),
      recentTxn({ amountPaise: 45_100 }),
      recentTxn({ description: "Petrol" }),
      recentTxn({ type: "INCOME" }),
    ];
    expect(one(txn(), ctx({ recent: others })).duplicate_of).toBeNull();
  });

  test("similar descriptions, and the ratio matches Python's difflib", () => {
    expect(similar("Lunch", "lunch")).toBe(true);
    expect(similar("Auto", "Auto to office")).toBe(true);
    expect(similar("Groceries", "Grocerys")).toBe(true);
    expect(similar("Lunch", "Dinner")).toBe(false);
    expect(similar("", "Lunch")).toBe(false);
    // difflib.SequenceMatcher(None, a, b).ratio() values
    expect(similarityRatio("groceries", "grocerys")).toBeCloseTo(14 / 17);
    expect(similarityRatio("abcd", "bcde")).toBeCloseTo(0.75);
    expect(similarityRatio("lunch", "dinner")).toBeCloseTo(0.1818, 3);
    expect(similarityRatio("auto ride", "auto rickshaw")).toBeCloseTo(0.6364, 3);
    expect(similarityRatio("movie tickets", "movie ticket")).toBeCloseTo(0.96, 3);
  });

  test("a refund finds the expense it returns", () => {
    const shoes = recentTxn({ id: "shoes", amountPaise: 200_000, description: "Shoes", occurredOn: addDays(TODAY, -5), categoryId: "food" });
    const p = one(txn({ type: "REFUND", amount: "2000", description: "Shoes refund", category: null }), ctx({ recent: [shoes] }));
    expect([p.refund_of_transaction_id, p.category_id]).toEqual(["shoes", "food"]);
    const lonely = one(txn({ type: "REFUND", description: "Refund", category: null }));
    expect(lonely.refund_of_transaction_id).toBeNull();
    expect(lonely.flags).toContain("needs_refund_target");
  });

  test("a blank description falls back to the category", () => {
    expect(one(txn({ description: "  " })).description).toBe("Food");
  });
});

test("a long note keeps 50 cards and says how many were left", () => {
  const many = { transactions: Array.from({ length: 53 }, (_, i) => txn({ description: `Item ${i}` })), unparsed_fragments: [] };
  const out = enrich(many, ctx());
  expect(out.proposals).toHaveLength(50);
  expect(out.unparsed).toEqual(["3 more entries in this note. Add them in another note."]);
});

describe("series (one card for many days)", () => {
  const rep = (kw: Partial<Repeat> = {}): Repeat => ({
    frequency: "DAILY",
    from: "2026-12-01",
    to: "2026-12-25",
    weekdays: null,
    day_of_month: null,
    except_dates: ["2026-12-20", "2026-12-21"],
    ...kw,
  });
  const XMAS = "2026-12-28";

  test("every day except two: 23 dates, oldest first", () => {
    const dates = expandRepeat(rep(), XMAS);
    expect([dates.length, dates[0], dates.at(-1)]).toEqual([23, "2026-12-01", "2026-12-25"]);
    expect(dates).not.toContain("2026-12-20");
    expect(repeatLabel(rep())).toBe("Every day · 1 Dec to 25 Dec, except 20 Dec, 21 Dec");
  });

  test("weekly and monthly, with short months using their last day", () => {
    const mondays = expandRepeat(rep({ frequency: "WEEKLY", weekdays: [1], except_dates: [] }), XMAS);
    expect(mondays).toEqual(["2026-12-07", "2026-12-14", "2026-12-21"]);
    const on31 = expandRepeat(rep({ frequency: "MONTHLY", from: "2026-01-31", to: "2026-04-30", day_of_month: 31, except_dates: [] }), XMAS);
    expect(on31).toEqual(["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]);
    expect(repeatLabel(rep({ frequency: "MONTHLY", day_of_month: 5, except_dates: [] }))).toBe("On the 5th · 1 Dec to 25 Dec");
  });

  test("never in the future and never more than a year back", () => {
    expect(expandRepeat(rep({ to: "2027-01-10", except_dates: [] }), XMAS).at(-1)).toBe(XMAS);
    expect(expandRepeat(rep({ from: "2027-01-01", to: "2027-01-10" }), XMAS)).toEqual([]);
    expect(expandRepeat(rep({ from: "2020-01-01", except_dates: [] }), XMAS)[0]).toBe(addDays(XMAS, -366));
  });

  test("a gold SIP series becomes one investment card; days already recorded are left out", () => {
    const gold: CategoryRef = { id: "inv", name: "Investment" };
    const done = recentTxn({ id: "x", type: "INVESTMENT", amountPaise: 60_000, description: "Gold SIP", occurredOn: "2026-12-10" });
    const { proposals } = enrich(
      { transactions: [txn({ type: "INVESTMENT", amount: "600", description: "Gold SIP", category: null, repeat: rep() })], unparsed_fragments: [] },
      ctx({ today: XMAS, investmentCategories: [gold], recent: [done] }),
    );
    const [p] = proposals;
    expect([p!.type, p!.amount_paise, p!.category_id, p!.payment_method, p!.dates!.length, p!.occurred_on]).toEqual([
      "INVESTMENT",
      60_000,
      "inv",
      null,
      23,
      "2026-12-01",
    ]);
    expect(p!.skipped_dates).toEqual(["2026-12-10"]);
    expect(p!.flags).toEqual(["possible_duplicate"]);
    expect(p!.repeat_label).toBe("Every day · 1 Dec to 25 Dec, except 20 Dec, 21 Dec");
  });

  test("a range with no past days left is named, not dropped", () => {
    const out = enrich(
      { transactions: [txn({ description: "Rent", repeat: rep({ from: "2027-02-01", to: "2027-03-01" }) })], unparsed_fragments: [] },
      ctx({ today: XMAS }),
    );
    expect(out).toEqual({ proposals: [], unparsed: ["Rent: no past dates left in that range"] });
  });

  test("the repeat must match the schema", () => {
    const base = { type: "EXPENSE", amount: 600, description: "Gold", category: null, payment_method: null, occurred_on: TODAY, confidence: 1 };
    expect(parseExtraction({ transactions: [{ ...base, repeat: rep() }], unparsed_fragments: [] })!.transactions[0]!.repeat).toEqual(rep());
    expect(parseExtraction({ transactions: [base], unparsed_fragments: [] })!.transactions[0]!.repeat).toBeNull();
    for (const bad of [{ ...rep(), frequency: "YEARLY" }, { ...rep(), from: "2026-13-01" }, { ...rep(), weekdays: [7] }, { ...rep(), day_of_month: 0 }]) {
      expect(parseExtraction({ transactions: [{ ...base, repeat: bad }], unparsed_fragments: [] })).toBeNull();
    }
  });
});

describe("the model's answer must match the schema", () => {
  const answer = (...t: Record<string, unknown>[]) => ({ transactions: t, unparsed_fragments: [] });
  const t = (kw: Record<string, unknown> = {}) => ({
    type: "EXPENSE",
    amount: 450,
    description: "Lunch",
    category: "Food",
    payment_method: null,
    occurred_on: TODAY,
    confidence: 0.9,
    ...kw,
  });

  test("a month read out in one note (44 entries, like a real answer) parses", () => {
    const entries = Array.from({ length: 44 }, (_, i) =>
      t({ amount: [200, 29000, 7, 1630][i % 4], category: i % 11 ? "Food" : null, payment_method: i % 7 ? null : "CASH", confidence: 1 }),
    );
    const parsed = parseExtraction({ transactions: entries, unparsed_fragments: ["Daily except 20 and 21st, 600 gold sip"] });
    expect(parsed!.transactions).toHaveLength(44);
    expect(enrich(parsed!, ctx()).proposals).toHaveLength(44);
  });

  test("valid answers parse, numbers and numeric strings alike", () => {
    expect(parseExtraction(answer(t(), t({ amount: "2500.00" })))!.transactions.map((x) => x.amount)).toEqual(["450", "2500.00"]);
  });

  test.each([
    ["not an object", "nope"],
    ["negative", answer(t({ amount: -5 }))],
    ["three decimals", answer(t({ amount: "12.345" }))],
    ["unknown type", answer(t({ type: "LOAN" }))],
    ["bad date", answer(t({ occurred_on: "2027-02-30" }))],
    ["long description", answer(t({ description: "x".repeat(81) }))],
    ["confidence above 1", answer(t({ confidence: 1.2 }))],
    ["bad method", answer(t({ payment_method: "CHEQUE" }))],
  ])("%s is rejected", (_, raw) => {
    expect(parseExtraction(raw)).toBeNull();
  });
});

// ---- the LLM function client --------------------------------------------------------------

function onboarded(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse(`${TODAY}T06:00:00Z`);
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  saveCategories(store, saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY));
  return store;
}

function fakeFetch(status: number, body: unknown) {
  const calls: { url: string; init: RequestInit }[] = [];
  const impl = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof fetch;
  return { calls, impl };
}

describe("direct voice client", () => {
  const golden = {
    transactions: [
      { type: "EXPENSE", amount: 450, description: "Lunch", category: "Food", payment_method: null, occurred_on: TODAY, confidence: 0.9 },
      { type: "EXPENSE", amount: 200, description: "Auto", category: "Transport", payment_method: null, occurred_on: TODAY, confidence: 0.9 },
    ],
    unparsed_fragments: [],
  };

  test("the plan's demo: two cards, Food and Transport, UPI, today", async () => {
    const store = onboarded();
    const server = fakeFetch(200, { extraction: golden, quota_remaining: 49 });
    const api = createDirectVoiceApi(store, "https://llm.example/api/extract", server.impl);
    const out = await api.extract("token", { transcript: "I spent 450 on lunch and 200 on auto today", today: TODAY, timezone: "Asia/Kolkata" });
    const food = store.categories().find((c) => c.name === "Food")!.id;
    const transport = store.categories().find((c) => c.name === "Transport")!.id;
    expect(out.proposals.map((p) => [p.amount_paise, p.category_id, p.payment_method, p.account_id, p.occurred_on])).toEqual([
      [45_000, food, "UPI", store.paymentDefaults().UPI, TODAY],
      [20_000, transport, "UPI", store.paymentDefaults().UPI, TODAY],
    ]);
    expect(out.quota_remaining).toBe(49);
    // Only text and category names are sent, with the user's token.
    const { url, init } = server.calls[0]!;
    expect(url).toBe("https://llm.example/api/extract");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer token");
    const sent = JSON.parse(String(init.body));
    expect(Object.keys(sent).sort()).toEqual(["categories", "today", "transcript"]);
    expect(sent.categories).toContain("Food");
  });

  test("errors keep their codes, so the queue knows quota from outage", async () => {
    const store = onboarded();
    const body = { transcript: "x", today: TODAY, timezone: "Asia/Kolkata" };
    const quota = createDirectVoiceApi(store, "https://llm", fakeFetch(429, { code: "VOICE_QUOTA_EXCEEDED", retry_after_seconds: 60 }).impl);
    await expect(quota.extract("t", body)).rejects.toMatchObject({ kind: "rate", code: "VOICE_QUOTA_EXCEEDED", retryAfterMs: 60_000 });
    const bad = createDirectVoiceApi(store, "https://llm", fakeFetch(200, { extraction: { transactions: "?" } }).impl);
    await expect(bad.extract("t", body)).rejects.toMatchObject({ code: "VOICE_BAD_OUTPUT" });
    const signedOut = createDirectVoiceApi(store, "https://llm", fakeFetch(401, { code: "UNAUTHORIZED" }).impl);
    await expect(signedOut.extract("t", body)).rejects.toMatchObject({ kind: "auth" });
    const offline = createDirectVoiceApi(store, "https://llm", (async () => {
      throw new TypeError("Network request failed");
    }) as unknown as typeof fetch);
    await expect(offline.extract("t", body)).rejects.toMatchObject({ kind: "network" });
    const none = createDirectVoiceApi(store, "");
    await expect(none.extract("t", body)).rejects.toMatchObject({ code: "VOICE_NOT_CONFIGURED" });
    await expect(none.extract("t", body)).rejects.toBeInstanceOf(ApiError);
  });
});

describe("Supabase sync client", () => {
  test("calls the database functions with the user's token and the publishable key", async () => {
    const server = fakeFetch(200, { results: [] });
    const api = createSupabaseSyncApi("https://p.supabase.co/", "sb_publishable_x", server.impl);
    await api.push("tok", { device_id: "d", operations: [] });
    await api.pull("tok", 5, 200);
    await api.me("tok");
    expect(server.calls.map((c) => [c.url, JSON.parse(String(c.init.body))])).toEqual([
      ["https://p.supabase.co/rest/v1/rpc/sync_push", { operations: [] }],
      ["https://p.supabase.co/rest/v1/rpc/sync_pull", { p_cursor: 5, p_limit: 200 }],
      ["https://p.supabase.co/rest/v1/rpc/sync_me", {}],
    ]);
    const headers = server.calls[0]!.init.headers as Record<string, string>;
    expect([headers.apikey, headers.Authorization]).toEqual(["sb_publishable_x", "Bearer tok"]);
  });

  test("an expired token is an auth error (the engine refreshes and retries)", async () => {
    const api = createSupabaseSyncApi("https://p.supabase.co", "k", fakeFetch(401, { code: "PGRST301" }).impl);
    await expect(api.pull("old", 0, 10)).rejects.toMatchObject({ kind: "auth", status: 401 });
  });

  test("delete my account accepts an empty answer", async () => {
    const calls: string[] = [];
    const impl = (async (url: string) => {
      calls.push(url);
      return new Response(null, { status: 204 });
    }) as unknown as typeof fetch;
    await createSupabaseAccountApi("https://p.supabase.co", "k", impl).deleteMe("tok");
    expect(calls).toEqual(["https://p.supabase.co/rest/v1/rpc/delete_my_account"]);
  });
});
