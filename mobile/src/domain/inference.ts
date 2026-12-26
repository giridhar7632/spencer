/**
 * Which account a transaction uses when the user does not pick one.
 * Mirrors backend/app/modules/transactions/domain.py and accounts/domain.py.
 */

export const ACCOUNT_TYPES = ["BANK", "CREDIT_CARD", "CASH", "INVESTMENT", "OTHER"] as const;
export type AccountType = (typeof ACCOUNT_TYPES)[number];

export const PAYMENT_METHODS = ["UPI", "CARD", "CASH"] as const;
export type PaymentMethod = (typeof PAYMENT_METHODS)[number];

export const TRANSACTION_TYPES = ["EXPENSE", "INCOME", "TRANSFER", "INVESTMENT", "REFUND"] as const;
export type TransactionType = (typeof TRANSACTION_TYPES)[number];

/** UPI pays from a bank account, Card from a credit card, Cash from the cash wallet. */
const ALLOWED_TYPES: Record<PaymentMethod, readonly AccountType[]> = {
  UPI: ["BANK"],
  CARD: ["CREDIT_CARD"],
  CASH: ["CASH"],
};

export function typeAllowedForMethod(method: PaymentMethod, type: AccountType): boolean {
  return ALLOWED_TYPES[method].includes(type);
}

/** Which side of a transaction the payment method's default account fills in. */
export function inferenceSide(type: TransactionType): "from" | "to" | null {
  switch (type) {
    case "EXPENSE":
    case "INVESTMENT":
      return "from";
    case "INCOME":
    case "REFUND":
      return "to"; // money arrives in the account
    case "TRANSFER":
      return null; // both accounts are always chosen explicitly
  }
}

export type PaymentDefaults = Partial<Record<PaymentMethod, string>>;

export interface InferenceInput {
  type: TransactionType;
  paymentMethod: PaymentMethod | null;
  /** An account the user chose explicitly; always wins. */
  explicitAccountId?: string | null;
  defaults: PaymentDefaults;
  /** Income may land in its income source's default account. */
  incomeSourceAccountId?: string | null;
}

/** The account id to use, or null when nothing applies (the caller must then ask). */
export function inferAccountId(input: InferenceInput): string | null {
  if (input.explicitAccountId) return input.explicitAccountId;
  if (inferenceSide(input.type) === null) return null;
  if (input.type === "INCOME" && input.incomeSourceAccountId) return input.incomeSourceAccountId;
  if (!input.paymentMethod) return null;
  return input.defaults[input.paymentMethod] ?? null;
}
