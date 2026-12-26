/**
 * Quick add, edit, delete and the transaction list. Reads and writes go through the Store;
 * the rules live in domain/expense.ts. No React here, so all of it runs in Jest.
 */
import { and, desc, eq, gte, inArray, isNull, lte, or, sql } from "drizzle-orm";
import { alias } from "drizzle-orm/sqlite-core";
import { accounts, categories, transactions } from "@/db/schema";
import type { Transaction } from "@/db/schema";
import { addDays, monthOf, monthRange } from "@/domain/dates";
import {
  type ExpenseContext,
  type ExpenseDraft,
  type ExpenseErrors,
  payableAccounts,
  pickableCategories,
  recentFirst,
  validateExpense,
} from "@/domain/expense";
import { type PaymentMethod, PAYMENT_METHODS } from "@/domain/inference";
import { amountInputText, formatInr, parseAmountInput } from "@/domain/money";
import { balances, monthFigures } from "@/features/analytics";
import { deleteTransaction, refundedTotal } from "@/features/entries";
import type { Store } from "@/repositories";

const LAST_METHOD = "quickAdd.lastPaymentMethod";

/** Everything the sheet needs to validate and to fill its pickers. */
export function expenseContext(store: Store, today: string, keepCategoryId?: string | null): ExpenseContext {
  return {
    categories: store.categories({ includeInactive: true }),
    accounts: store.accounts(),
    defaults: store.paymentDefaults(),
    today,
    keepCategoryId,
  };
}

/** Category ids by most recent use (newest expense first). */
export function recentCategoryIds(store: Store): string[] {
  const rows = store.db
    .select({ id: transactions.categoryId, last: sql<string>`max(${transactions.createdAt})` })
    .from(transactions)
    .where(and(isNull(transactions.deletedAt), eq(transactions.type, "EXPENSE")))
    .groupBy(transactions.categoryId)
    .orderBy(desc(sql`max(${transactions.createdAt})`))
    .all();
  return rows.flatMap((r) => (r.id ? [r.id] : []));
}

/** What the category picker shows, recent first. Inactive categories are left out. */
export function categoryOptions(store: Store, keepCategoryId?: string | null) {
  const list = pickableCategories(store.categories({ includeInactive: true }), keepCategoryId);
  return recentFirst(list, recentCategoryIds(store));
}

/** Accounts offered under "More" for paying an expense. */
export function accountOptions(store: Store) {
  return payableAccounts(store.accounts());
}

/** The method used for the last saved expense, else the first method that has an account. */
export function lastPaymentMethod(store: Store): PaymentMethod {
  const saved = store.getSetting<PaymentMethod>(LAST_METHOD);
  if (saved && PAYMENT_METHODS.includes(saved)) return saved;
  const defaults = store.paymentDefaults();
  return PAYMENT_METHODS.find((m) => defaults[m]) ?? "UPI";
}

export function newExpenseDraft(store: Store, today: string): ExpenseDraft {
  return {
    amount: "",
    categoryId: null,
    paymentMethod: lastPaymentMethod(store),
    occurredOn: today,
    accountId: null,
    description: "",
    notes: "",
    tripId: null,
  };
}

/**
 * The sheet's draft for an existing expense. The account counts as picked by hand only when it
 * differs from the payment method's default, so switching UPI -> Card moves the expense to the
 * card unless the user chose a different account on purpose.
 */
export function draftFromTransaction(store: Store, tx: Transaction): ExpenseDraft {
  const method = tx.paymentMethod ?? lastPaymentMethod(store);
  const defaults = store.paymentDefaults();
  const category = tx.categoryId ? store.categories({ includeInactive: true }).find((c) => c.id === tx.categoryId) : null;
  return {
    amount: amountInputText(tx.amountPaise),
    categoryId: tx.categoryId,
    paymentMethod: method,
    occurredOn: tx.occurredOn,
    accountId: tx.fromAccountId && tx.fromAccountId !== defaults[method] ? tx.fromAccountId : null,
    description: tx.description === category?.name ? "" : tx.description,
    notes: tx.notes ?? "",
    tripId: tx.tripId,
  };
}

export type SaveResult = { ok: true; transaction: Transaction } | { ok: false; errors: ExpenseErrors };

/**
 * Validate and save a new expense (no id) or an edit (id). Remembers the payment method.
 * `source` applies to new rows only (voice entry passes "VOICE"); an edit keeps the original.
 */
export function saveExpense(
  store: Store,
  draft: ExpenseDraft,
  today: string,
  id?: string,
  source: Transaction["source"] = "MANUAL",
): SaveResult {
  const existing = id ? store.transaction(id) : undefined;
  if (id && (!existing || existing.deletedAt)) {
    return { ok: false, errors: { amount: "This expense was deleted." } };
  }
  const result = validateExpense(draft, expenseContext(store, today, existing?.categoryId));
  if (!result.ok) return result;
  const refunded = id ? refundedTotal(store, id) : 0;
  if (refunded > (parseAmountInput(draft.amount) ?? 0)) {
    return { ok: false, errors: { amount: `Refunds already total ${formatInr(refunded)}; the amount can't be lower` } };
  }
  const transaction = store.batch((s) => {
    const row = s.save("transaction", {
      ...result.values,
      id,
      status: existing?.status ?? "POSTED",
      source: existing?.source ?? source, // an edit keeps where the row came from
    });
    s.setSetting(LAST_METHOD, draft.paymentMethod);
    return row;
  });
  return { ok: true, transaction };
}

/** Undo right after adding: the expense disappears and nothing is sent to the server. */
export function undoAdd(store: Store, id: string): void {
  store.discard("transaction", id);
}

/** Delete (a tombstone, so the server and other devices learn about it). Throws HasRefundsError. */
export function deleteExpense(store: Store, id: string): void {
  deleteTransaction(store, id);
}

/** Undo a delete (any transaction type): bring the same row back with the same values. */
export function restoreExpense(store: Store, tx: Transaction): void {
  store.save("transaction", {
    id: tx.id,
    type: tx.type,
    status: tx.status,
    amountPaise: tx.amountPaise,
    currency: tx.currency,
    occurredOn: tx.occurredOn,
    occurredAt: tx.occurredAt,
    description: tx.description,
    notes: tx.notes,
    categoryId: tx.categoryId,
    paymentMethod: tx.paymentMethod,
    fromAccountId: tx.fromAccountId,
    toAccountId: tx.toAccountId,
    incomeSourceId: tx.incomeSourceId,
    tripId: tx.tripId,
    recurringTransactionId: tx.recurringTransactionId,
    recurrenceOccurrenceOn: tx.recurrenceOccurrenceOn,
    refundOfTransactionId: tx.refundOfTransactionId,
    source: tx.source,
  });
}

// ---- totals ----------------------------------------------------------------------------------

const posted = and(isNull(transactions.deletedAt), eq(transactions.status, "POSTED"));

/** Net spending (expenses minus refunds) between two dates, both inclusive. */
export function spentBetween(store: Store, start: string, end: string): number {
  const row = store.db
    .select({
      total: sql<number>`coalesce(sum(CASE WHEN ${transactions.type} = 'EXPENSE' THEN ${transactions.amountPaise} ELSE -${transactions.amountPaise} END), 0)`,
    })
    .from(transactions)
    .where(and(posted, inArray(transactions.type, ["EXPENSE", "REFUND"]), gte(transactions.occurredOn, start), lte(transactions.occurredOn, end)))
    .get();
  return Number(row?.total ?? 0);
}

export interface MonthSummary {
  month: string;
  /** Net spending this month (expenses minus refunds), as on the server. */
  spentPaise: number;
  incomePaise: number;
  investedPaise: number;
  /** Income minus net spending; investments count as saved. */
  savedPaise: number;
  todayPaise: number;
  /** Days this month with at least one expense, and days of the month so far. */
  loggedDays: number;
  daysSoFar: number;
}

/** The month of `today`: spending, income, investments, savings and today's spending. */
export function monthSummary(store: Store, today: string): MonthSummary {
  const month = monthOf(today);
  const { start } = monthRange(month);
  const f = monthFigures(store, month);
  const spent = f.expenseGross - f.refunds;
  const days = store.db
    .select({ n: sql<number>`count(distinct ${transactions.occurredOn})` })
    .from(transactions)
    .where(and(posted, eq(transactions.type, "EXPENSE"), gte(transactions.occurredOn, start), lte(transactions.occurredOn, today)))
    .get();
  return {
    month,
    spentPaise: spent,
    incomePaise: f.income,
    investedPaise: f.investments,
    savedPaise: f.income - spent,
    todayPaise: spentBetween(store, today, today),
    loggedDays: Number(days?.n ?? 0),
    daysSoFar: Number(today.slice(8, 10)),
  };
}

// ---- the list --------------------------------------------------------------------------------

export interface ListFilter {
  month: string;
  search?: string;
  paymentMethod?: PaymentMethod | null;
  categoryId?: string | null;
  limit?: number;
}

export interface ListItem {
  id: string;
  type: Transaction["type"];
  status: Transaction["status"];
  amountPaise: number;
  occurredOn: string;
  description: string;
  paymentMethod: PaymentMethod | null;
  categoryName: string | null;
  categoryIcon: string | null;
  categoryColor: string | null;
  /** The account money left (expense, transfer, investment). */
  accountName: string | null;
  /** The account money arrived in (income, transfer, investment, refund). */
  toAccountName: string | null;
  syncStatus: Transaction["syncStatus"];
}

function escapeLike(text: string): string {
  return text.replace(/[\\%_]/g, (c) => `\\${c}`);
}

const toAccounts = alias(accounts, "to_accounts");

/** Every transaction type in a month, newest first, filtered by text, payment method and category. */
export function listTransactions(store: Store, filter: ListFilter): ListItem[] {
  const { start, end } = monthRange(filter.month);
  const conditions = [
    isNull(transactions.deletedAt),
    gte(transactions.occurredOn, start),
    lte(transactions.occurredOn, end),
  ];
  if (filter.paymentMethod) conditions.push(eq(transactions.paymentMethod, filter.paymentMethod));
  if (filter.categoryId) conditions.push(eq(transactions.categoryId, filter.categoryId));
  const term = filter.search?.trim();
  if (term) {
    const pattern = `%${escapeLike(term)}%`;
    const matches = (column: typeof transactions.description | typeof transactions.notes | typeof categories.name) =>
      sql`${column} LIKE ${pattern} ESCAPE '\\'`;
    conditions.push(or(matches(transactions.description), matches(transactions.notes), matches(categories.name))!);
  }
  let query = store.db
    .select({
      id: transactions.id,
      type: transactions.type,
      status: transactions.status,
      amountPaise: transactions.amountPaise,
      occurredOn: transactions.occurredOn,
      description: transactions.description,
      paymentMethod: transactions.paymentMethod,
      categoryName: categories.name,
      categoryIcon: categories.icon,
      categoryColor: categories.color,
      accountName: accounts.name,
      toAccountName: toAccounts.name,
      syncStatus: transactions.syncStatus,
    })
    .from(transactions)
    .leftJoin(categories, eq(categories.id, transactions.categoryId))
    .leftJoin(accounts, eq(accounts.id, transactions.fromAccountId))
    .leftJoin(toAccounts, eq(toAccounts.id, transactions.toAccountId))
    .where(and(...conditions))
    .orderBy(desc(transactions.occurredOn), desc(transactions.createdAt))
    .$dynamic();
  if (filter.limit) query = query.limit(filter.limit);
  return query.all();
}

/** Expenses only (the quick-add flows and their tests). */
export function listExpenses(store: Store, filter: ListFilter): ListItem[] {
  return listTransactions(store, filter).filter((i) => i.type === "EXPENSE");
}

/** Recent transactions across this and last month (home screen). */
export function recentTransactions(store: Store, today: string, limit = 8): ListItem[] {
  const recent = listTransactions(store, { month: monthOf(today), limit });
  if (recent.length >= limit) return recent;
  const lastMonth = monthOf(addDays(monthRange(monthOf(today)).start, -1));
  return [...recent, ...listTransactions(store, { month: lastMonth, limit: limit - recent.length })];
}

export interface DayGroup {
  day: string;
  /** Net spending that day: expenses minus refunds. Income and transfers are not spending. */
  totalPaise: number;
  items: ListItem[];
}

function spendOf(item: ListItem): number {
  if (item.status !== "POSTED") return 0;
  if (item.type === "EXPENSE") return item.amountPaise;
  if (item.type === "REFUND") return -item.amountPaise;
  return 0;
}

/** Consecutive items of the same day, with each day's net spending. Input is newest first. */
export function groupByDay(items: readonly ListItem[]): DayGroup[] {
  const groups: DayGroup[] = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && last.day === item.occurredOn) {
      last.items.push(item);
      last.totalPaise += spendOf(item);
    } else {
      groups.push({ day: item.occurredOn, totalPaise: spendOf(item), items: [item] });
    }
  }
  return groups;
}

// ---- balances --------------------------------------------------------------------------------

export interface AccountBalance {
  id: string;
  name: string;
  type: "BANK" | "CREDIT_CARD" | "CASH" | "INVESTMENT" | "OTHER";
  /** Opening balance plus every posted movement since the opening date. Negative = owed. */
  balancePaise: number;
}

/** Current balances of the accounts in use (archived ones left out). See analytics.balances. */
export function accountBalances(store: Store): AccountBalance[] {
  return balances(store)
    .filter((b) => !b.isArchived)
    .map(({ id, name, type, balancePaise }) => ({ id, name, type, balancePaise }));
}

export interface MethodBalance {
  method: PaymentMethod;
  label: string;
  account: AccountBalance;
}

/** The accounts behind Cash, UPI and Card (their default accounts), for the home card. */
export function methodBalances(store: Store): MethodBalance[] {
  const defaults = store.paymentDefaults();
  const balances = accountBalances(store);
  const order: [PaymentMethod, string][] = [["CASH", "Cash"], ["UPI", "UPI"], ["CARD", "Card"]];
  return order.flatMap(([method, label]) => {
    const account = balances.find((b) => b.id === defaults[method]);
    return account ? [{ method, label, account }] : [];
  });
}
