/** Task 8: quick add, edit, delete, undo and the list, against a real in-memory SQLite. */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { addDays, addMonths, calendarWeeks, dayLabel, longDateLabel, monthLabel, monthRange } from "@/domain/dates";
import { type ExpenseDraft, recentFirst, validateExpense } from "@/domain/expense";
import { uuid7 } from "@/domain/ids";
import { formatTypedAmount, type KeypadKey, pressKey } from "@/domain/money";
import {
  accountBalances,
  accountOptions,
  categoryOptions,
  deleteExpense,
  draftFromTransaction,
  expenseContext,
  groupByDay,
  lastPaymentMethod,
  listExpenses,
  methodBalances,
  monthSummary,
  newExpenseDraft,
  restoreExpense,
  saveExpense,
  undoAdd,
} from "@/features/expenses";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import { type Database, Store } from "@/repositories";

const TODAY = "2026-08-17";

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

/** A store after onboarding: bank, card, cash and investments, UPI/Card/Cash defaults, categories. */
function onboarded(): Store {
  const store = openStore();
  const draft = saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY);
  saveCategories(store, draft);
  return store;
}

const category = (store: Store, name: string) =>
  store.categories({ includeInactive: true }).find((c) => c.name === name)!;
const account = (store: Store, type: string) => store.accounts().find((a) => a.type === type)!;

function draft(store: Store, patch: Partial<ExpenseDraft> = {}): ExpenseDraft {
  return { ...newExpenseDraft(store, TODAY), amount: "450", categoryId: category(store, "Food").id, ...patch };
}

function add(store: Store, patch: Partial<ExpenseDraft> = {}) {
  const result = saveExpense(store, draft(store, patch), TODAY);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.transaction;
}

const type = (keys: string) => [...keys].reduce((t, k) => pressKey(t, (k === "<" ? "back" : k) as KeypadKey), "");

describe("amount keypad", () => {
  test("builds amounts parseAmountInput accepts", () => {
    expect(type("450")).toBe("450");
    expect(type("1515.5")).toBe("1515.5");
    expect(type(".5")).toBe("0.5");
    expect(type("0005")).toBe("5");
    expect(type("12.345")).toBe("12.34"); // at most two decimals
    expect(type("1..2")).toBe("1.2"); // one decimal point
    expect(type("1234567890")).toBe("123456789"); // nine rupee digits
    expect(type("45<<")).toBe("");
  });

  test("shows the typed amount with Indian grouping", () => {
    expect(formatTypedAmount("")).toBe("₹0");
    expect(formatTypedAmount("100000")).toBe("₹1,00,000");
    expect(formatTypedAmount("12345.")).toBe("₹12,345.");
    expect(formatTypedAmount("12345.5")).toBe("₹12,345.5");
  });
});

describe("quick-add validation", () => {
  test("names every missing field", () => {
    const store = onboarded();
    const result = validateExpense(
      { ...newExpenseDraft(store, TODAY), occurredOn: addDays(TODAY, 1) },
      expenseContext(store, TODAY),
    );
    expect(result).toEqual({
      ok: false,
      errors: { amount: "Enter an amount", category: "Pick a category", date: "Pick today or an earlier day" },
    });
  });

  test("an expense cannot use an investment category or account", () => {
    const store = onboarded();
    const ctx = expenseContext(store, TODAY);
    const investing = validateExpense(
      draft(store, { categoryId: category(store, "Investment").id, accountId: account(store, "INVESTMENT").id }),
      ctx,
    );
    expect(investing.ok).toBe(false);
    if (!investing.ok) {
      expect(investing.errors.category).toBe("Pick an expense category");
      expect(investing.errors.account).toBe("An expense can't be paid from an investment account.");
    }
  });

  test("a method with no account asks for one", () => {
    const store = onboarded();
    const ctx = { ...expenseContext(store, TODAY), defaults: {} };
    const result = validateExpense(draft(store, { paymentMethod: "CARD" }), ctx);
    expect(result.ok || result.errors.account).toBe("No account is set for Card. Choose one under More.");
  });

  test("the description defaults to the category name", () => {
    const store = onboarded();
    expect(add(store).description).toBe("Food");
    expect(add(store, { description: "  Swiggy " }).description).toBe("Swiggy");
  });
});

describe("saving and account inference", () => {
  test("₹450 Food, UPI is paid from the bank and queued for sync", () => {
    const store = onboarded();
    const tx = add(store, { paymentMethod: "UPI" });
    expect(tx).toMatchObject({
      type: "EXPENSE",
      amountPaise: 45000,
      fromAccountId: account(store, "BANK").id,
      toAccountId: null,
      source: "MANUAL",
      status: "POSTED",
      occurredOn: TODAY,
    });
    const op = store.outbox().find((o) => o.entityId === tx.id);
    expect(op).toMatchObject({ entity: "transaction", kind: "upsert", status: "queued" });
    expect(monthSummary(store, TODAY)).toMatchObject({ spentPaise: 45000, todayPaise: 45000, loggedDays: 1, daysSoFar: 17 });
  });

  test("editing UPI to Card moves the expense to the credit card", () => {
    const store = onboarded();
    const tx = add(store, { paymentMethod: "UPI" });
    const editing = draftFromTransaction(store, tx);
    expect(editing).toMatchObject({ amount: "450", accountId: null, description: "" });
    const result = saveExpense(store, { ...editing, paymentMethod: "CARD" }, TODAY, tx.id);
    expect(result.ok && result.transaction).toMatchObject({
      id: tx.id,
      paymentMethod: "CARD",
      fromAccountId: account(store, "CREDIT_CARD").id,
    });
    expect(store.outbox().filter((o) => o.entityId === tx.id)).toHaveLength(1); // coalesced
  });

  test("an account picked under More wins over the method's default and survives edits", () => {
    const store = onboarded();
    const cash = account(store, "CASH");
    const tx = add(store, { paymentMethod: "UPI", accountId: cash.id });
    expect(tx.fromAccountId).toBe(cash.id);
    expect(draftFromTransaction(store, tx).accountId).toBe(cash.id);
  });

  test("the last used payment method is pre-selected next time", () => {
    const store = onboarded();
    expect(lastPaymentMethod(store)).toBe("UPI");
    add(store, { paymentMethod: "CASH" });
    expect(newExpenseDraft(store, TODAY).paymentMethod).toBe("CASH");
  });
});

describe("undo, delete and restore", () => {
  test("undo removes the row and its outbox entry", () => {
    const store = onboarded();
    const before = store.outbox().length;
    const tx = add(store);
    undoAdd(store, tx.id);
    expect(store.transaction(tx.id)).toBeUndefined();
    expect(store.outbox()).toHaveLength(before);
    expect(monthSummary(store, TODAY).spentPaise).toBe(0);
  });

  test("undo of a row the server already has leaves a tombstone instead", () => {
    const store = onboarded();
    const tx = add(store);
    store.db.update(schema.transactions).set({ version: 1, serverSeq: 7, syncStatus: "synced" }).where(eq(schema.transactions.id, tx.id)).run();
    store.db.delete(schema.outbox).where(eq(schema.outbox.entityId, tx.id)).run();
    undoAdd(store, tx.id);
    expect(store.transaction(tx.id)?.deletedAt).not.toBeNull();
    expect(store.outbox().find((o) => o.entityId === tx.id)).toMatchObject({ kind: "delete", baseVersion: 1 });
  });

  test("delete is a tombstone and restore brings the same row back", () => {
    const store = onboarded();
    const tx = add(store, { amount: "120" });
    deleteExpense(store, tx.id);
    expect(store.transaction(tx.id)?.deletedAt).not.toBeNull();
    expect(listExpenses(store, { month: "2026-08" })).toHaveLength(0);
    restoreExpense(store, store.transaction(tx.id)!);
    expect(store.transaction(tx.id)).toMatchObject({ deletedAt: null, amountPaise: 12000 });
    expect(saveExpense(store, draft(store), TODAY, "missing").ok).toBe(false);
  });
});

describe("category picker", () => {
  test("inactive categories are hidden, but an old expense keeps its own", () => {
    const store = onboarded();
    const names = categoryOptions(store).map((c) => c.name);
    expect(names).not.toContain("Flat");
    expect(names).not.toContain("Home");
    expect(names).not.toContain("Investment"); // not an expense category
    const flat = category(store, "Flat");
    expect(categoryOptions(store, flat.id).map((c) => c.name)).toContain("Flat");
    expect(validateExpense(draft(store, { categoryId: flat.id }), expenseContext(store, TODAY)).ok).toBe(false);
    expect(validateExpense(draft(store, { categoryId: flat.id }), expenseContext(store, TODAY, flat.id)).ok).toBe(true);
  });

  test("recently used categories come first, the rest keep their order", () => {
    const store = onboarded();
    add(store, { categoryId: category(store, "Travel").id });
    add(store, { categoryId: category(store, "Shopping").id });
    const names = categoryOptions(store).map((c) => c.name);
    expect(names.slice(0, 4)).toEqual(["Shopping", "Travel", "Food", "Transport"]);
    expect(recentFirst([{ id: "a" }, { id: "b" }, { id: "c" }], ["c", "x"], 4).map((c) => c.id)).toEqual(["c", "a", "b"]);
  });

  test("the account override lists accounts an expense can be paid from", () => {
    const store = onboarded();
    expect(accountOptions(store).map((a) => a.type).sort()).toEqual(["BANK", "CASH", "CREDIT_CARD"]);
  });
});

describe("the list", () => {
  test("groups by day with totals, and filters by text, method and category", () => {
    const store = onboarded();
    add(store, { amount: "120", description: "Coffee", occurredOn: TODAY });
    add(store, { amount: "40", categoryId: category(store, "Transport").id, paymentMethod: "CASH", occurredOn: TODAY });
    add(store, { amount: "999", categoryId: category(store, "Shopping").id, paymentMethod: "CARD", occurredOn: "2026-08-02" });
    add(store, { amount: "75", occurredOn: "2026-07-31" }); // last month

    const august = listExpenses(store, { month: "2026-08" });
    expect(groupByDay(august).map((g) => [g.day, g.totalPaise, g.items.length])).toEqual([
      [TODAY, 16000, 2],
      ["2026-08-02", 99900, 1],
    ]);
    expect(listExpenses(store, { month: "2026-08", search: "coff" }).map((i) => i.description)).toEqual(["Coffee"]);
    expect(listExpenses(store, { month: "2026-08", search: "transp" })).toHaveLength(1); // category name
    expect(listExpenses(store, { month: "2026-08", search: "100%" })).toHaveLength(0); // % is literal
    expect(listExpenses(store, { month: "2026-08", paymentMethod: "CARD" })[0]).toMatchObject({
      amountPaise: 99900,
      categoryName: "Shopping",
      accountName: "Credit card",
    });
    expect(listExpenses(store, { month: "2026-08", categoryId: category(store, "Food").id })).toHaveLength(1);
    expect(monthSummary(store, TODAY)).toMatchObject({ spentPaise: 115900, todayPaise: 16000, loggedDays: 2 });
  });
});

describe("dates", () => {
  test("day and month helpers", () => {
    expect(addDays("2026-08-31", 1)).toBe("2026-09-01");
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
    expect(monthRange("2028-02")).toEqual({ start: "2028-02-01", end: "2028-02-29" });
    expect(addMonths("2026-12", 1)).toBe("2027-01");
    expect(addMonths("2026-01", -1)).toBe("2025-12");
    expect(dayLabel(TODAY, TODAY)).toBe("Today");
    expect(dayLabel("2026-08-16", TODAY)).toBe("Yesterday");
    expect(dayLabel("2026-08-14", TODAY)).toBe("Fri, 14 Aug");
    expect(dayLabel("2025-12-31", TODAY)).toBe("Wed, 31 Dec 2025");
    expect(monthLabel("2026-08")).toBe("August 2026");
    expect(longDateLabel("2026-08-14")).toBe("Friday, 14 August 2026");
  });

  test("calendar weeks start on Sunday with blanks around the month", () => {
    const weeks = calendarWeeks("2026-08"); // 1 Aug 2026 is a Saturday
    expect(weeks).toHaveLength(6);
    expect(weeks[0]).toEqual([null, null, null, null, null, null, "2026-08-01"]);
    expect(weeks[5]).toEqual(["2026-08-30", "2026-08-31", null, null, null, null, null]);
    expect(weeks.every((w) => w.length === 7)).toBe(true);
    expect(calendarWeeks("2026-02").flat().filter(Boolean)).toHaveLength(28);
  });
});

describe("balances", () => {
  test("opening balance plus movements since the opening date; card balance is what you owe", () => {
    const store = onboarded();
    const bank = account(store, "BANK");
    const card = account(store, "CREDIT_CARD");
    store.save("account", { ...bank, openingBalancePaise: 2_500_000 });
    store.save("account", { ...card, openingBalancePaise: -107_400 });
    add(store, { amount: "450", paymentMethod: "UPI" });
    add(store, { amount: "999", paymentMethod: "CARD" });
    add(store, { amount: "5000", paymentMethod: "UPI", occurredOn: "2026-08-01" }); // before opening day
    const gone = add(store, { amount: "300", paymentMethod: "UPI" });
    deleteExpense(store, gone.id);

    const byType = Object.fromEntries(accountBalances(store).map((b) => [b.type, b.balancePaise]));
    expect(byType).toMatchObject({ BANK: 2_455_000, CREDIT_CARD: -207_300, CASH: 0, INVESTMENT: 0 });
    expect(methodBalances(store).map((m) => [m.label, m.account.balancePaise])).toEqual([
      ["Cash", 0],
      ["UPI", 2_455_000],
      ["Card", -207_300],
    ]);
  });

});
