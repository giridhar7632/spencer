/**
 * Quick-add rules for an expense. Pure: no React and no database.
 * Mirrors the EXPENSE branch of backend/app/modules/transactions/domain.py (validate_shape and
 * check_category_kind) and schemas.py (description and notes limits), so a row the phone accepts
 * is a row the server accepts.
 */
import { type AccountType, type PaymentDefaults, type PaymentMethod, inferAccountId } from "./inference";
import { parseAmountInput } from "./money";

export const DESCRIPTION_MAX = 200;
export const NOTES_MAX = 2000;
const EARLIEST_DATE = "1990-01-01";

/** What the quick-add sheet holds while the user is filling it in. */
export interface ExpenseDraft {
  /** Keypad text, e.g. "450" or "1515.5". */
  amount: string;
  categoryId: string | null;
  paymentMethod: PaymentMethod;
  occurredOn: string;
  /** An account picked under "More". null = use the payment method's default account. */
  accountId: string | null;
  /** Empty = use the category name. */
  description: string;
  notes: string;
  tripId: string | null;
}

export type ExpenseField = "amount" | "category" | "account" | "date" | "description" | "notes";
export type ExpenseErrors = Partial<Record<ExpenseField, string>>;

export interface ExpenseCategory {
  id: string;
  name: string;
  kind: "EXPENSE" | "INVESTMENT";
  isActive: boolean;
}

export interface ExpenseAccount {
  id: string;
  name: string;
  type: AccountType;
  isArchived: boolean;
}

export interface ExpenseContext {
  categories: readonly ExpenseCategory[];
  accounts: readonly ExpenseAccount[];
  defaults: PaymentDefaults;
  today: string;
  /**
   * When editing: the category the transaction already has. It stays valid even if it is now
   * "for history only", so old entries can be edited without being forced into a new category.
   */
  keepCategoryId?: string | null;
}

/** The transaction columns quick add writes. */
export interface ExpenseValues {
  type: "EXPENSE";
  amountPaise: number;
  occurredOn: string;
  description: string;
  notes: string | null;
  categoryId: string;
  paymentMethod: PaymentMethod;
  fromAccountId: string;
  toAccountId: null;
  tripId: string | null;
}

/** Accounts an expense can be paid from: live, not archived and not an investment account. */
export function payableAccounts<A extends ExpenseAccount>(accounts: readonly A[]): A[] {
  return accounts.filter((a) => !a.isArchived && a.type !== "INVESTMENT");
}

/** Categories the picker offers: expense categories that are active (plus the one being kept). */
export function pickableCategories<C extends ExpenseCategory>(
  categories: readonly C[],
  keepCategoryId?: string | null,
): C[] {
  return categories.filter((c) => c.kind === "EXPENSE" && (c.isActive || c.id === keepCategoryId));
}

/** The account the expense will use: the one picked under "More", else the method's default. */
export function resolvedAccountId(draft: ExpenseDraft, defaults: PaymentDefaults): string | null {
  return inferAccountId({
    type: "EXPENSE",
    paymentMethod: draft.paymentMethod,
    explicitAccountId: draft.accountId,
    defaults,
  });
}

const METHOD_NAMES: Record<PaymentMethod, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash" };

export function validateExpense(
  draft: ExpenseDraft,
  context: ExpenseContext,
): { ok: true; values: ExpenseValues } | { ok: false; errors: ExpenseErrors } {
  const errors: ExpenseErrors = {};

  const amountPaise = parseAmountInput(draft.amount);
  if (amountPaise === null) {
    errors.amount = draft.amount.trim() ? "Enter an amount like 450" : "Enter an amount";
  }

  const category = context.categories.find((c) => c.id === draft.categoryId);
  if (!category) {
    errors.category = "Pick a category";
  } else if (category.kind !== "EXPENSE") {
    errors.category = "Pick an expense category";
  } else if (!category.isActive && category.id !== context.keepCategoryId) {
    errors.category = "This category is for history only. Pick another one.";
  }

  const accountId = resolvedAccountId(draft, context.defaults);
  const account = context.accounts.find((a) => a.id === accountId);
  if (!accountId) {
    errors.account = `No account is set for ${METHOD_NAMES[draft.paymentMethod]}. Choose one under More.`;
  } else if (!account || account.isArchived) {
    errors.account = "That account is no longer available. Choose another under More.";
  } else if (account.type === "INVESTMENT") {
    errors.account = "An expense can't be paid from an investment account.";
  }

  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.occurredOn) || draft.occurredOn < EARLIEST_DATE) {
    errors.date = "Pick a date";
  } else if (draft.occurredOn > context.today) {
    errors.date = "Pick today or an earlier day";
  }

  const description = draft.description.trim() || category?.name || "";
  if (description.length > DESCRIPTION_MAX) {
    errors.description = `Keep it under ${DESCRIPTION_MAX} characters`;
  }
  const notes = draft.notes.trim();
  if (notes.length > NOTES_MAX) errors.notes = `Keep notes under ${NOTES_MAX} characters`;

  if (Object.keys(errors).length > 0) return { ok: false, errors };
  return {
    ok: true,
    values: {
      type: "EXPENSE",
      amountPaise: amountPaise!,
      occurredOn: draft.occurredOn,
      description,
      notes: notes || null,
      categoryId: category!.id,
      paymentMethod: draft.paymentMethod,
      fromAccountId: accountId!,
      toAccountId: null,
      tripId: draft.tripId,
    },
  };
}

/**
 * Recent first, without reshuffling the whole list: the most recently used categories (up to
 * `limit`) move to the front, and the rest keep their usual order so they stay where the user
 * expects them.
 */
export function recentFirst<C extends { id: string }>(
  categories: readonly C[],
  recentIds: readonly string[],
  limit = 4,
): C[] {
  const byId = new Map(categories.map((c) => [c.id, c]));
  const front = recentIds.filter((id) => byId.has(id)).slice(0, limit);
  const picked = new Set(front);
  return [...front.map((id) => byId.get(id)!), ...categories.filter((c) => !picked.has(c.id))];
}
