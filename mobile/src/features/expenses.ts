/**
 * Quick add, edit, delete and the transaction list. Reads and writes go through the Store;
 * the rules live in domain/expense.ts. No React here, so all of it runs in Jest.
 */
import { and, desc, eq, gte, isNull, lte, or, sql } from "drizzle-orm";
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
import { amountInputText } from "@/domain/money";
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

/** Validate and save a new expense (no id) or an edit (id). Remembers the payment method. */
export function saveExpense(store: Store, draft: ExpenseDraft, today: string, id?: string): SaveResult {
  const existing = id ? store.transaction(id) : undefined;
  if (id && (!existing || existing.deletedAt)) {
    return { ok: false, errors: { amount: "This expense was deleted." } };
  }
  const result = validateExpense(draft, expenseContext(store, today, existing?.categoryId));
  if (!result.ok) return result;
  const transaction = store.batch((s) => {
    const row = s.save("transaction", {
      ...result.values,
      id,
      status: existing?.status ?? "POSTED",
      source: existing?.source ?? "MANUAL", // an edit keeps where the row came from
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

/** Delete (a tombstone, so the server and other devices learn about it). */
export function deleteExpense(store: Store, id: string): void {
  store.remove("transaction", id);
}

/** Undo a delete: bring the same row back with the same values. */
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

const spending = and(
  isNull(transactions.deletedAt),
  eq(transactions.type, "EXPENSE"),
  eq(transactions.status, "POSTED"),
);

export function spentBetween(store: Store, start: string, end: string): number {
  const row = store.db
    .select({ total: sql<number>`coalesce(sum(${transactions.amountPaise}), 0)` })
    .from(transactions)
    .where(and(spending, gte(transactions.occurredOn, start), lte(transactions.occurredOn, end)))
    .get();
  return Number(row?.total ?? 0);
}

export interface MonthSummary {
  month: string;
  spentPaise: number;
  todayPaise: number;
  /** Days this month with at least one expense, and days of the month so far. */
  loggedDays: number;
  daysSoFar: number;
}

/** Spending for the month of `today`, today's spending and how many days have entries. */
export function monthSummary(store: Store, today: string): MonthSummary {
  const month = monthOf(today);
  const { start } = monthRange(month);
  const days = store.db
    .select({ n: sql<number>`count(distinct ${transactions.occurredOn})` })
    .from(transactions)
    .where(and(spending, gte(transactions.occurredOn, start), lte(transactions.occurredOn, today)))
    .get();
  return {
    month,
    spentPaise: spentBetween(store, start, today),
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
  amountPaise: number;
  occurredOn: string;
  description: string;
  paymentMethod: PaymentMethod | null;
  categoryName: string | null;
  categoryIcon: string | null;
  categoryColor: string | null;
  accountName: string | null;
}

function escapeLike(text: string): string {
  return text.replace(/[\\%_]/g, (c) => `\\${c}`);
}

/** Expenses in a month, newest first, filtered by text, payment method and category. */
export function listExpenses(store: Store, filter: ListFilter): ListItem[] {
  const { start, end } = monthRange(filter.month);
  const conditions = [
    isNull(transactions.deletedAt),
    eq(transactions.type, "EXPENSE"),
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
      amountPaise: transactions.amountPaise,
      occurredOn: transactions.occurredOn,
      description: transactions.description,
      paymentMethod: transactions.paymentMethod,
      categoryName: categories.name,
      categoryIcon: categories.icon,
      categoryColor: categories.color,
      accountName: accounts.name,
    })
    .from(transactions)
    .leftJoin(categories, eq(categories.id, transactions.categoryId))
    .leftJoin(accounts, eq(accounts.id, transactions.fromAccountId))
    .where(and(...conditions))
    .orderBy(desc(transactions.occurredOn), desc(transactions.createdAt))
    .$dynamic();
  if (filter.limit) query = query.limit(filter.limit);
  return query.all();
}

/** Recent expenses across months (home screen). */
export function recentExpenses(store: Store, today: string, limit = 8): ListItem[] {
  const recent = listExpenses(store, { month: monthOf(today), limit });
  if (recent.length >= limit) return recent;
  return [...recent, ...listExpenses(store, { month: monthOf(addDays(monthRange(monthOf(today)).start, -1)), limit: limit - recent.length })];
}

export interface DayGroup {
  day: string;
  totalPaise: number;
  items: ListItem[];
}

/** Consecutive items of the same day, with each day's total. Input is newest first. */
export function groupByDay(items: readonly ListItem[]): DayGroup[] {
  const groups: DayGroup[] = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && last.day === item.occurredOn) {
      last.items.push(item);
      last.totalPaise += item.amountPaise;
    } else {
      groups.push({ day: item.occurredOn, totalPaise: item.amountPaise, items: [item] });
    }
  }
  return groups;
}
