/** Task 9: income, transfers, investments and refunds; rules mirror the backend. */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { shapeErrors } from "@/domain/ledger";
import { cardSummary, cashSummary, monthSummaryFigures } from "@/features/analytics";
import {
  cardDue,
  deleteTransaction,
  draftFromEntry,
  type EntryDraft,
  HasRefundsError,
  newEntryDraft,
  refundableAmount,
  saveEntry,
} from "@/features/entries";
import { groupByDay, listTransactions, methodBalances, monthSummary, newExpenseDraft, saveExpense } from "@/features/expenses";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import { type Database, Store } from "@/repositories";

const TODAY = "2026-08-17";

function onboarded(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse("2026-08-17T06:00:00Z");
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  // Opening balances count from the 1st, so every entry this month moves them.
  const draft = saveAccounts(store, goTo(store, loadDraft(store), 1), "2026-08-01");
  saveCategories(store, draft);
  return store;
}

const account = (store: Store, type: string) => store.accounts().find((a) => a.type === type)!;
const category = (store: Store, name: string) => store.categories({ includeInactive: true }).find((c) => c.name === name)!;

function entry(store: Store, draft: EntryDraft, patch: Partial<EntryDraft> = {}) {
  const result = saveEntry(store, { ...draft, ...patch }, TODAY);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.transaction;
}

function expense(store: Store, amount: string, method: "UPI" | "CARD" | "CASH", name = "Food") {
  const result = saveExpense(store, { ...newExpenseDraft(store, TODAY), amount, paymentMethod: method, categoryId: category(store, name).id }, TODAY);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.transaction;
}

test("the plan's demo: withdraw, spend cash, buy on card, pay the bill", () => {
  const store = onboarded();
  entry(store, newEntryDraft(store, "transfer", TODAY, { preset: "withdraw" }), { amount: "10000" });
  expense(store, "500", "CASH");
  expense(store, "1074", "CARD", "Shopping");
  const bill = newEntryDraft(store, "transfer", TODAY, { preset: "cardBill" });
  expect(bill).toMatchObject({ amount: "1074", fromAccountId: account(store, "BANK").id, toAccountId: account(store, "CREDIT_CARD").id });
  const paid = entry(store, bill);
  expect(paid).toMatchObject({ type: "TRANSFER", description: "Card bill", categoryId: null, paymentMethod: null });

  expect(monthSummary(store, TODAY).spentPaise).toBe(157_400); // the card purchase counts once
  expect(cashSummary(store, "2026-08")).toEqual({ withdrawals_paise: 1_000_000, spending_paise: 50_000, remaining_paise: 950_000 });
  expect(cardSummary(store, "2026-08")).toEqual({ spending_paise: 107_400, bill_payments_paise: 107_400, outstanding_paise: 0 });
  expect(Object.fromEntries(methodBalances(store).map((m) => [m.label, m.account.balancePaise]))).toEqual({
    Cash: 950_000,
    UPI: -1_107_400,
    Card: 0,
  });
  expect(cardDue(store, account(store, "CREDIT_CARD").id)).toBe(0);
});

test("income goes into the bank by default and counts as income, not spending", () => {
  const store = onboarded();
  const salary = entry(store, newEntryDraft(store, "income", TODAY), { amount: "90000" });
  expect(salary).toMatchObject({ type: "INCOME", toAccountId: account(store, "BANK").id, fromAccountId: null, description: "Income" });
  expense(store, "1574", "UPI");
  expect(monthSummary(store, TODAY)).toMatchObject({ incomePaise: 9_000_000, spentPaise: 157_400, savedPaise: 8_842_600 });
  expect(monthSummaryFigures(store, "2026-08").savings_rate_bps).toBe(9825);
});

test("an investment needs an investment account and is saved, not spent", () => {
  const store = onboarded();
  const draft = newEntryDraft(store, "investment", TODAY);
  expect(draft).toMatchObject({ toAccountId: account(store, "INVESTMENT").id, categoryId: category(store, "Investment").id });
  const sip = entry(store, draft, { amount: "5000" });
  expect(sip).toMatchObject({ type: "INVESTMENT", description: "Investment", fromAccountId: account(store, "BANK").id });
  expect(monthSummary(store, TODAY)).toMatchObject({ spentPaise: 0, investedPaise: 500_000 });

  const wrong = saveEntry(store, { ...draft, amount: "100", toAccountId: account(store, "CASH").id }, TODAY);
  expect(wrong.ok || wrong.errors.to).toBe("An investment must go into an investment account");
  const food = saveEntry(store, { ...draft, amount: "100", categoryId: category(store, "Food").id }, TODAY);
  expect(food.ok || food.errors.category).toBe("Pick an investment category");
});

test("transfer rules mirror the server", () => {
  const store = onboarded();
  const bank = account(store, "BANK").id;
  const same = saveEntry(store, { ...newEntryDraft(store, "transfer", TODAY), amount: "10", toAccountId: bank }, TODAY);
  expect(same.ok || same.errors.to).toBe("Pick two different accounts");
  const missing = saveEntry(store, { ...newEntryDraft(store, "transfer", TODAY), amount: "10" }, TODAY);
  expect(missing.ok || missing.errors.to).toBe("Choose the account the money goes to");
  expect(shapeErrors({ type: "TRANSFER", fromAccountId: "a", toAccountId: "b", categoryId: "c", incomeSourceId: null, refundOfTransactionId: null })).toEqual({
    category: "A transfer has no category",
  });
  expect(shapeErrors({ type: "INCOME", fromAccountId: "a", toAccountId: null, categoryId: null, incomeSourceId: null, refundOfTransactionId: null })).toEqual({
    from: "Income has no source account",
    to: "Choose the account it was paid into",
  });
});

test("a refund goes back to the paying account, reduces spending and can't exceed the expense", () => {
  const store = onboarded();
  const order = expense(store, "1074", "CARD", "Shopping");
  const draft = newEntryDraft(store, "refund", TODAY, { refundOfId: order.id });
  expect(draft).toMatchObject({ amount: "1074", toAccountId: account(store, "CREDIT_CARD").id, categoryId: category(store, "Shopping").id });

  const first = entry(store, draft, { amount: "400" });
  expect(first).toMatchObject({ type: "REFUND", paymentMethod: "CARD", refundOfTransactionId: order.id, description: "Refund: Shopping" });
  expect(refundableAmount(store, order.id)).toBe(67_400);
  expect(monthSummary(store, TODAY).spentPaise).toBe(67_400);

  const tooMuch = saveEntry(store, { ...draft, amount: "700" }, TODAY);
  expect(tooMuch.ok || tooMuch.errors.amount).toBe("You can refund up to ₹674");
  // Editing the first refund is checked without counting itself twice.
  expect(saveEntry(store, { ...draftFromEntry(store, first), amount: "1074" }, TODAY, first.id).ok).toBe(true);

  // The expense can't drop below its refunds or be deleted while they exist.
  const lower = saveExpense(store, { ...newExpenseDraft(store, TODAY), amount: "100", paymentMethod: "CARD", categoryId: category(store, "Shopping").id }, TODAY, order.id);
  expect(lower.ok || lower.errors.amount).toBe("Refunds already total ₹1,074; the amount can't be lower");
  expect(() => deleteTransaction(store, order.id)).toThrow(HasRefundsError);
  deleteTransaction(store, first.id);
  deleteTransaction(store, order.id);

  const stale = saveEntry(store, draft, TODAY);
  expect(stale.ok || stale.errors.refundOf).toBe("Only a live expense can be refunded");
});

test("the list shows every type and day totals count only spending", () => {
  const store = onboarded();
  entry(store, newEntryDraft(store, "income", TODAY), { amount: "90000" });
  entry(store, newEntryDraft(store, "transfer", TODAY, { preset: "withdraw" }), { amount: "2000" });
  const order = expense(store, "500", "UPI");
  entry(store, newEntryDraft(store, "refund", TODAY, { refundOfId: order.id }), { amount: "100" });
  const items = listTransactions(store, { month: "2026-08" });
  expect(items.map((i) => i.type).sort()).toEqual(["EXPENSE", "INCOME", "REFUND", "TRANSFER"]);
  expect(items.find((i) => i.type === "TRANSFER")).toMatchObject({ accountName: "Bank account", toAccountName: "Cash wallet" });
  expect(groupByDay(items)[0]!.totalPaise).toBe(40_000);
});

test("editing keeps a custom description and drops the default", () => {
  const store = onboarded();
  const withdraw = entry(store, newEntryDraft(store, "transfer", TODAY, { preset: "withdraw" }), { amount: "500" });
  expect(withdraw.description).toBe("Cash withdrawal");
  expect(draftFromEntry(store, withdraw).description).toBe("");
  const named = entry(store, newEntryDraft(store, "income", TODAY), { amount: "100", description: "Freelance" });
  expect(draftFromEntry(store, named).description).toBe("Freelance");
});
