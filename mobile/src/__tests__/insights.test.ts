/**
 * Task 14: the shared insight fixtures (same files as the backend), the chart data adapters and
 * the offline monthly report.
 */
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import {
  arcPath,
  deltaLabel,
  donutSlices,
  incomeExpenseBars,
  linePoints,
  methodLabel,
  OTHER_KEY,
  rateLabel,
  shortMonth,
} from "@/domain/charts";
import { uuid7 } from "@/domain/ids";
import { buildInsights, type InsightInputs } from "@/domain/insights";
import { accountSpend, elapsedDays, monthReport, NO_ACCOUNT, trends } from "@/features/analytics";
import { type Database, Store } from "@/repositories";

const FIXTURES = path.join(__dirname, "../../../shared/fixtures/insights");

describe("shared insight fixtures", () => {
  const files = fs.readdirSync(FIXTURES).filter((f) => f.endsWith(".json")).sort();
  test("are present", () => expect(files.length).toBeGreaterThanOrEqual(5));
  test.each(files)("%s", (file) => {
    const { input, expected } = JSON.parse(fs.readFileSync(path.join(FIXTURES, file), "utf8"));
    const figures = (f: { income: number; expense_gross: number; refunds: number; investments: number }) => ({
      income: f.income,
      expenseGross: f.expense_gross,
      refunds: f.refunds,
      investments: f.investments,
    });
    const inputs: InsightInputs = { ...input, figures: figures(input.figures), previous: figures(input.previous) };
    expect(buildInsights(inputs)).toEqual(expected);
  });
});

describe("chart adapters", () => {
  test("a missing savings rate shows as a dash, not 0%", () => {
    expect(rateLabel(null)).toBe("—");
    expect(rateLabel(undefined)).toBe("—");
    expect(rateLabel(0)).toBe("0%");
    expect(rateLabel(3250)).toBe("32.5%");
    expect(rateLabel(-1200)).toBe("-12%");
  });

  test("unknown buckets have readable names", () => {
    expect(methodLabel("UNKNOWN")).toBe("Not recorded");
    expect(methodLabel("CARD")).toBe("Card");
    expect(shortMonth("2026-08")).toBe("Aug");
  });

  test("donut: positive slices only, the tail merged into Other, angles add up to a turn", () => {
    const items = [
      { key: "a", label: "Food", amountPaise: 500, color: "#1" },
      { key: "b", label: "Rent", amountPaise: 300, color: "#2" },
      { key: "refund", label: "Shoes", amountPaise: -100, color: "#3" },
      { key: "c", label: "Bus", amountPaise: 100, color: "#4" },
      { key: "d", label: "Gifts", amountPaise: 60, color: "#5" },
      { key: "e", label: "Books", amountPaise: 40, color: "#6" },
    ];
    const slices = donutSlices(items, 4, "#other");
    expect(slices.map((s) => [s.key, s.amountPaise])).toEqual([
      ["a", 500],
      ["b", 300],
      ["c", 100],
      [OTHER_KEY, 100],
    ]);
    expect(slices.at(-1)!.color).toBe("#other");
    expect(slices.reduce((s, x) => s + x.fraction, 0)).toBeCloseTo(1);
    expect(slices.at(-1)!.end).toBeCloseTo(Math.PI * 2);
    // Exactly `max` items: nothing is merged.
    expect(donutSlices(items.slice(0, 4), 4).map((s) => s.key)).toEqual(["a", "b", "c"]);
    expect(donutSlices([{ key: "x", label: "Only refunds", amountPaise: -50, color: null }])).toEqual([]);
  });

  test("a single slice still draws a full ring", () => {
    const [only] = donutSlices([{ key: "a", label: "Food", amountPaise: 1, color: null }]);
    expect(only!.fraction).toBe(1);
    expect(arcPath(100, 50, 12, only!.start, only!.end)).toMatch(/^M 50.00 0.00 A 50 50 0 1 1 /);
  });

  test("bars scale to the largest value; negative spending draws as nothing", () => {
    const bars = incomeExpenseBars([
      { month: "2026-07", income_paise: 0, expenses_paise: -900, savings_paise: 900, savings_rate_bps: null },
      { month: "2026-08", income_paise: 10_000, expenses_paise: 2_500, savings_paise: 7_500, savings_rate_bps: 7500 },
    ]);
    expect(bars.map((b) => [b.label, b.incomeRatio, b.expensesRatio])).toEqual([
      ["Jul", 0, 0],
      ["Aug", 1, 0.25],
    ]);
    expect(incomeExpenseBars([{ month: "2026-01", income_paise: 0, expenses_paise: 0, savings_paise: 0, savings_rate_bps: null }])[0]!.incomeRatio).toBe(0);
  });

  test("line: zero is always on the scale, and an all-zero year is flat on the baseline", () => {
    const flat = linePoints(
      ["2026-01", "2026-02", "2026-03"].map((month) => ({ month, value: 0 })),
      200,
      100,
      10,
    );
    expect(flat.points.map((p) => p.y)).toEqual([flat.baseline, flat.baseline, flat.baseline]);
    expect(flat.points.map((p) => p.x)).toEqual([10, 100, 190]);
    const mixed = linePoints(
      [
        { month: "a", value: 100 },
        { month: "b", value: -100 },
      ],
      100,
      100,
      0,
    );
    expect([mixed.points[0]!.y, mixed.baseline, mixed.points[1]!.y]).toEqual([0, 50, 100]);
    expect(mixed.path).toBe("M 0.00 0.00 L 100.00 100.00");
  });

  test("month-over-month wording and tone", () => {
    const c = (current: number, previous: number, pct: number | null) => ({
      current_paise: current,
      previous_paise: previous,
      delta_paise: current - previous,
      pct_bps: pct,
    });
    expect(deltaLabel(c(1200, 1000, 2000), "July", false)).toEqual({ text: "20% more than July", tone: "bad" });
    expect(deltaLabel(c(800, 1000, -2000), "July", false)).toEqual({ text: "20% less than July", tone: "good" });
    expect(deltaLabel(c(1200, 1000, 2000), "July", true)).toEqual({ text: "20% more than July", tone: "good" });
    expect(deltaLabel(c(500, 0, null), "July", false)).toEqual({ text: "Nothing in July", tone: "flat" });
    expect(deltaLabel(c(0, 0, null), "July", false)).toEqual({ text: "Same as July", tone: "flat" });
  });
});

// ---- local queries behind the screens ---------------------------------------------------------

function openStore(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse("2026-09-01T00:00:00Z");
  return new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
}

function ledger() {
  const store = openStore();
  const bank = store.save("account", { name: "Bank", type: "BANK" }).id;
  const card = store.save("account", { name: "Card", type: "CREDIT_CARD" }).id;
  const cash = store.save("account", { name: "Cash", type: "CASH" }).id;
  const food = store.save("category", { name: "Food", kind: "EXPENSE" }).id;
  const rent = store.save("category", { name: "Rent", kind: "EXPENSE" }).id;
  const tx = (values: Partial<schema.Transaction> & Pick<schema.Transaction, "type" | "amountPaise" | "occurredOn">) =>
    store.save("transaction", { status: "POSTED", description: values.type.toLowerCase(), source: "MANUAL", ...values });
  return { store, bank, card, cash, food, rent, tx };
}

describe("trends", () => {
  test("twelve months, oldest first, zero-filled, with a dash-able savings rate", () => {
    const { store, bank, food, tx } = ledger();
    tx({ type: "INCOME", amountPaise: 100_000, occurredOn: "2026-06-01", toAccountId: bank });
    tx({ type: "EXPENSE", amountPaise: 40_000, occurredOn: "2026-08-10", categoryId: food, paymentMethod: "UPI", fromAccountId: bank });
    const points = trends(store, "2026-08", 12);
    expect(points).toHaveLength(12);
    expect([points[0]!.month, points.at(-1)!.month]).toEqual(["2025-09", "2026-08"]);
    const june = points.find((p) => p.month === "2026-06")!;
    const july = points.find((p) => p.month === "2026-07")!;
    const august = points.at(-1)!;
    expect([june.income_paise, june.savings_rate_bps]).toEqual([100_000, 10_000]);
    expect([july.income_paise, july.expenses_paise, july.savings_rate_bps]).toEqual([0, 0, null]);
    expect([august.expenses_paise, august.savings_paise, rateLabel(august.savings_rate_bps)]).toEqual([40_000, -40_000, "—"]);
  });
});

describe("account breakdown", () => {
  test("imported rows without an account land in No account", () => {
    const { store, bank, tx } = ledger();
    tx({ type: "EXPENSE", amountPaise: 30_000, occurredOn: "2026-08-02", paymentMethod: "UPI", fromAccountId: bank });
    tx({ type: "EXPENSE", amountPaise: 10_000, occurredOn: "2026-08-03", source: "NOTION_IMPORT" });
    expect(accountSpend(store, "2026-08").map((a) => [a.name, a.amountPaise, a.shareBps])).toEqual([
      ["Bank", 30_000, 7500],
      [NO_ACCOUNT, 10_000, 2500],
    ]);
  });
});

describe("the offline monthly report", () => {
  test("matches the server's shape, compares with last month and words the insights", () => {
    const { store, bank, card, cash, food, rent, tx } = ledger();
    // July: income 1,00,000; food 6,000 on card.
    tx({ type: "INCOME", amountPaise: 10_000_000, occurredOn: "2026-07-01", toAccountId: bank });
    tx({ type: "EXPENSE", amountPaise: 600_000, occurredOn: "2026-07-05", categoryId: food, paymentMethod: "CARD", fromAccountId: card });
    // August: income 1,00,000; food 12,000 on card; rent 30,000 by UPI; 5,000 withdrawn, 1,000 spent in cash.
    tx({ type: "INCOME", amountPaise: 10_000_000, occurredOn: "2026-08-01", toAccountId: bank });
    tx({ type: "EXPENSE", amountPaise: 1_200_000, occurredOn: "2026-08-03", categoryId: food, paymentMethod: "CARD", fromAccountId: card });
    tx({ type: "EXPENSE", amountPaise: 3_000_000, occurredOn: "2026-08-05", categoryId: rent, paymentMethod: "UPI", fromAccountId: bank });
    tx({ type: "TRANSFER", amountPaise: 500_000, occurredOn: "2026-08-06", fromAccountId: bank, toAccountId: cash });
    tx({ type: "EXPENSE", amountPaise: 100_000, occurredOn: "2026-08-06", categoryId: food, paymentMethod: "CASH", fromAccountId: cash });

    const report = monthReport(store, "2026-08", "2026-09-02");
    expect([report.title, report.is_partial, report.days_counted]).toEqual(["August 2026", false, 31]);
    expect(report.summary).toMatchObject({ month: "2026-08", income_paise: 10_000_000, expenses_paise: 4_300_000, savings_rate_bps: 5700 });
    expect(report.top_categories.map((c) => [c.name, c.amount_paise, c.share_bps])).toEqual([
      ["Rent", 3_000_000, 6977],
      ["Food", 1_300_000, 3023],
    ]);
    expect(report.changes.expenses).toEqual({ current_paise: 4_300_000, previous_paise: 600_000, delta_paise: 3_700_000, pct_bps: 61_667 });
    expect(report.changes.savings_rate).toEqual({ current_bps: 5700, previous_bps: 9400, delta_bps: -3700 });
    expect(report.cash).toEqual({ withdrawals_paise: 500_000, spending_paise: 100_000, remaining_paise: 400_000 });
    expect(report.insights.map((i) => i.code)).toEqual([
      "TOP_CATEGORIES",
      "CATEGORY_UP",
      "SAVINGS_RATE_CHANGE",
      "CASH_FLOW",
      "CARD_SPENDING_CHANGE",
      "NO_SPEND_DAYS",
    ]);
    expect(report.insights[1]!.text).toBe("Food rose 116.7% to ₹13,000 (from ₹6,000).");
    expect(report.insights.at(-1)!.text).toBe("28 days in August without any spending.");
  });

  test("a month in progress counts only the days so far", () => {
    const { store, bank, food, tx } = ledger();
    tx({ type: "EXPENSE", amountPaise: 1_000, occurredOn: "2026-08-02", categoryId: food, paymentMethod: "UPI", fromAccountId: bank });
    const report = monthReport(store, "2026-08", "2026-08-10");
    expect([report.is_partial, report.days_counted]).toEqual([true, 10]);
    expect(report.insights.at(-1)!.text).toBe("9 days in August without any spending.");
    expect(elapsedDays("2026-09", "2026-08-10")).toBe(0);
    expect(elapsedDays("2026-02", "2026-03-01")).toBe(28);
  });

  test("an empty month only notes the quiet days, like the server (the screen shows its empty state)", () => {
    const report = monthReport(ledger().store, "2026-08", "2026-09-01");
    expect(report.insights.map((i) => i.code)).toEqual(["NO_SPEND_DAYS"]);
    expect(report.top_categories).toEqual([]);
  });
});
