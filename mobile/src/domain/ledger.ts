/**
 * Ledger rules for every transaction type. Pure: no React and no database.
 * Mirrors backend/app/modules/transactions/domain.py (validate_shape, check_category_kind,
 * check_refund_capacity) and the reference checks in transactions/service.py.
 *
 *   type        from_account   to_account            category
 *   EXPENSE     required       none                  required (EXPENSE)
 *   INCOME      none           required              none
 *   TRANSFER    required       required, != from     none
 *   INVESTMENT  required       required (INVESTMENT)  optional (INVESTMENT)
 *   REFUND      none           required              required (EXPENSE)
 */
import type { AccountType, TransactionType } from "./inference";

export interface LedgerShape {
  type: TransactionType;
  fromAccountId: string | null;
  toAccountId: string | null;
  categoryId: string | null;
  incomeSourceId: string | null;
  refundOfTransactionId: string | null;
  /** Rows imported from Notion may lack an account or category (history is never invented). */
  imported?: boolean;
}

export type LedgerField = "from" | "to" | "category" | "incomeSource" | "refundOf";
export type LedgerErrors = Partial<Record<LedgerField, string>>;

/** Which fields do not fit the type. Empty when the shape is valid. */
export function shapeErrors(shape: LedgerShape): LedgerErrors {
  const e: LedgerErrors = {};
  const t = shape.type;
  if (shape.incomeSourceId && t !== "INCOME") e.incomeSource = "Only income has an income source";
  if (shape.refundOfTransactionId && t !== "REFUND") e.refundOf = "Only a refund can point at an expense";
  switch (t) {
    case "EXPENSE":
      if (shape.toAccountId) e.to = "An expense has no destination account";
      if (!shape.imported && !shape.fromAccountId) e.from = "Choose the account it was paid from";
      if (!shape.imported && !shape.categoryId) e.category = "Pick a category";
      break;
    case "INCOME":
      if (shape.fromAccountId) e.from = "Income has no source account";
      if (!shape.toAccountId) e.to = "Choose the account it was paid into";
      if (shape.categoryId) e.category = "Income has no category";
      break;
    case "TRANSFER":
      if (!shape.fromAccountId) e.from = "Choose the account the money leaves";
      if (!shape.toAccountId) e.to = "Choose the account the money goes to";
      else if (shape.fromAccountId === shape.toAccountId) e.to = "Pick two different accounts";
      if (shape.categoryId) e.category = "A transfer has no category";
      break;
    case "INVESTMENT":
      if (!shape.toAccountId) e.to = "Choose the investment account";
      if (!shape.imported && !shape.fromAccountId) e.from = "Choose the account it was paid from";
      if (shape.fromAccountId && shape.fromAccountId === shape.toAccountId) e.to = "Pick two different accounts";
      break;
    case "REFUND":
      if (shape.fromAccountId) e.from = "A refund has no source account";
      if (!shape.toAccountId) e.to = "Choose the account the money came back to";
      if (!shape.categoryId) e.category = "A refund needs a category";
      break;
  }
  return e;
}

/** The category kind each type accepts (null = the type takes no category). */
export function requiredCategoryKind(type: TransactionType): "EXPENSE" | "INVESTMENT" | null {
  if (type === "EXPENSE" || type === "REFUND") return "EXPENSE";
  if (type === "INVESTMENT") return "INVESTMENT";
  return null;
}

/** Account rules the shape alone cannot check. */
export function accountErrors(
  type: TransactionType,
  from: { type: AccountType; isArchived: boolean } | null,
  to: { type: AccountType; isArchived: boolean } | null,
): LedgerErrors {
  const e: LedgerErrors = {};
  if (from?.isArchived) e.from = "That account is archived";
  if (to?.isArchived) e.to = "That account is archived";
  if (type === "INVESTMENT" && to && to.type !== "INVESTMENT") e.to = "An investment must go into an investment account";
  if (type === "EXPENSE" && from?.type === "INVESTMENT") e.from = "An expense can't be paid from an investment account";
  return e;
}

/** How much of the original can still be refunded; `refunded` excludes the refund being saved. */
export function refundRemaining(originalPaise: number, refundedPaise: number): number {
  return Math.max(originalPaise - refundedPaise, 0);
}

export function refundExceeds(originalPaise: number, refundedPaise: number, refundPaise: number): boolean {
  return refundedPaise + refundPaise > originalPaise;
}
