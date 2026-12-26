import { randomBytes } from "node:crypto";

import { nextMonthlyOn } from "@/domain/dates";
import { uuid7 } from "@/domain/ids";
import { inferAccountId, inferenceSide, typeAllowedForMethod } from "@/domain/inference";
import { amountInputText, formatBps, formatInr, parseAmountInput } from "@/domain/money";
import { CATEGORY_COLORS, categoryColorAt, DEFAULT_CATEGORIES } from "@/domain/seed";

// ---- money: same outputs as backend/app/core/money.py (see tests/unit/test_analytics_pure.py) --

test.each([
  [0, "₹0"],
  [50, "₹0.50"],
  [45000, "₹450"],
  [107450, "₹1,074.50"],
  [151500, "₹1,515"],
  [10_000_000, "₹1,00,000"],
  [1_234_567_890, "₹1,23,45,678.90"],
  [-50_000, "-₹500"],
])("formatInr(%p) = %p", (paise, text) => {
  expect(formatInr(paise)).toBe(text);
});

test.each([
  [0, "0%"],
  [8703, "87%"],
  [9375, "93.8%"],
  [3333, "33.3%"],
  [10000, "100%"],
  [-450, "-4.5%"],
])("formatBps(%p) = %p", (bps, text) => {
  expect(formatBps(bps)).toBe(text);
});

test.each([
  ["450", 45000],
  ["1,515.50", 151550],
  ["₹1,00,000", 10_000_000],
  ["  12.5 ", 1250],
  ["12.", 1200],
  ["0.05", 5],
  ["1000000000", 100_000_000_000],
])("parseAmountInput(%p) = %p paise", (text, paise) => {
  expect(parseAmountInput(text)).toBe(paise);
});

test.each(["", "0", "0.00", "-5", "12.345", "abc", "1e3", ",", "1000000001", "4.5.6"])(
  "parseAmountInput(%p) is rejected",
  (text) => {
    expect(parseAmountInput(text)).toBeNull();
  },
);

test("amount input round-trips through the editable text", () => {
  for (const paise of [1, 50, 99, 100, 151550, 151500, 10_000_000]) {
    expect(parseAmountInput(amountInputText(paise))).toBe(paise);
  }
  expect(amountInputText(151550)).toBe("1515.5");
  expect(amountInputText(null)).toBe("");
});

// ---- inference: mirrors the server's rules ----------------------------------------------------

const defaults = { UPI: "bank", CARD: "card", CASH: "cash" };

test("payment methods pick their default account on the paying side", () => {
  expect(inferAccountId({ type: "EXPENSE", paymentMethod: "UPI", defaults })).toBe("bank");
  expect(inferAccountId({ type: "EXPENSE", paymentMethod: "CARD", defaults })).toBe("card");
  expect(inferAccountId({ type: "INVESTMENT", paymentMethod: "UPI", defaults })).toBe("bank");
  expect(inferAccountId({ type: "REFUND", paymentMethod: "CARD", defaults })).toBe("card");
});

test("an explicit account always wins; transfers never infer", () => {
  expect(
    inferAccountId({ type: "EXPENSE", paymentMethod: "UPI", explicitAccountId: "cash", defaults }),
  ).toBe("cash");
  expect(inferAccountId({ type: "TRANSFER", paymentMethod: "UPI", defaults })).toBeNull();
  expect(inferenceSide("TRANSFER")).toBeNull();
});

test("income prefers its source's account, then the method default", () => {
  expect(
    inferAccountId({ type: "INCOME", paymentMethod: "CASH", incomeSourceAccountId: "salary", defaults }),
  ).toBe("salary");
  expect(inferAccountId({ type: "INCOME", paymentMethod: "CASH", defaults })).toBe("cash");
  expect(inferAccountId({ type: "EXPENSE", paymentMethod: null, defaults })).toBeNull();
  expect(inferAccountId({ type: "EXPENSE", paymentMethod: "UPI", defaults: {} })).toBeNull();
});

test.each([
  ["UPI", "BANK", true],
  ["CARD", "CREDIT_CARD", true],
  ["CASH", "CASH", true],
  ["UPI", "CASH", false],
  ["CARD", "BANK", false],
  ["CASH", "OTHER", false],
] as const)("%s on a %s account allowed: %p", (method, type, ok) => {
  expect(typeAllowedForMethod(method, type)).toBe(ok);
});

// ---- ids and dates ---------------------------------------------------------------------------

test("uuid7 has the version and variant bits and the timestamp", () => {
  const id = uuid7((n) => randomBytes(n), 0x0123456789ab);
  expect(id).toMatch(/^01234567-89ab-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("uuid7 values are unique and ordered by time", () => {
  const rng = (n: number) => randomBytes(n);
  const ids = Array.from({ length: 1000 }, (_, i) => uuid7(rng, 1_700_000_000_000 + i));
  expect(new Set(ids).size).toBe(1000);
  expect([...ids].sort()).toEqual(ids);
});

test.each([
  [5, "2026-08-01", "2026-08-05"],
  [5, "2026-08-05", "2026-08-05"],
  [5, "2026-08-06", "2026-09-05"],
  [31, "2026-02-10", "2026-02-28"],
  [31, "2028-02-10", "2028-02-29"],
  [31, "2026-03-01", "2026-03-31"],
  [30, "2026-12-31", "2027-01-30"],
  [1, "2026-12-02", "2027-01-01"],
])("monthly on day %p after %p is %p", (day, from, next) => {
  expect(nextMonthlyOn(day, from)).toBe(next);
});

test("monthly day must be 1-31", () => {
  expect(() => nextMonthlyOn(0, "2026-01-01")).toThrow(RangeError);
  expect(() => nextMonthlyOn(32, "2026-01-01")).toThrow(RangeError);
});

// ---- category colours --------------------------------------------------------------------------


test("every default category uses a palette colour", () => {
  const palette = new Set<string>(Object.values(CATEGORY_COLORS));
  for (const c of DEFAULT_CATEGORIES) expect(palette.has(c.color)).toBe(true);
});

test("custom categories cycle through the palette", () => {
  const colors = Array.from({ length: 8 }, (_, i) => categoryColorAt(i));
  expect(new Set(colors.slice(0, 7)).size).toBe(7);
  expect(colors[7]).toBe(colors[0]);
});
