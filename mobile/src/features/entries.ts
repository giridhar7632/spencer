/**
 * Income, transfers (cash withdrawal, card bill), investments and refunds. The rules live in
 * domain/ledger.ts and mirror the backend's transactions service; this module fills in the
 * defaults, checks the references against the local database and saves through the Store.
 */
import { and, eq, isNull, ne, sql } from "drizzle-orm";
import { transactions } from "@/db/schema";
import type { Transaction } from "@/db/schema";
import { DESCRIPTION_MAX, NOTES_MAX } from "@/domain/expense";
import { type PaymentMethod } from "@/domain/inference";
import {
  accountErrors,
  refundExceeds,
  refundRemaining,
  requiredCategoryKind,
  shapeErrors,
} from "@/domain/ledger";
import { amountInputText, formatInr, parseAmountInput } from "@/domain/money";
import { balances } from "@/features/analytics";
import type { Store } from "@/repositories";

export type EntryKind = "income" | "transfer" | "investment" | "refund";
/** Pre-filled transfers offered on the home screen. */
export type TransferPreset = "withdraw" | "cardBill";

const TYPE_OF: Record<EntryKind, Transaction["type"]> = {
  income: "INCOME",
  transfer: "TRANSFER",
  investment: "INVESTMENT",
  refund: "REFUND",
};

export function kindOf(type: Transaction["type"]): EntryKind | null {
  return (Object.keys(TYPE_OF) as EntryKind[]).find((k) => TYPE_OF[k] === type) ?? null;
}

export interface EntryDraft {
  kind: EntryKind;
  amount: string;
  occurredOn: string;
  fromAccountId: string | null;
  toAccountId: string | null;
  categoryId: string | null;
  incomeSourceId: string | null;
  /** The expense being refunded. */
  refundOfId: string | null;
  /** Empty = the default for the kind ("Income", "Cash withdrawal", the category name...). */
  description: string;
  notes: string;
}

export type EntryField = "amount" | "from" | "to" | "category" | "incomeSource" | "refundOf" | "date" | "description" | "notes";
export type EntryErrors = Partial<Record<EntryField, string>>;

const live = (store: Store) => store.accounts().filter((a) => !a.isArchived);

/** Sum of the live refunds of an expense, optionally leaving one refund out (the one being edited). */
export function refundedTotal(store: Store, originalId: string, excludingId?: string): number {
  const conditions = [
    eq(transactions.refundOfTransactionId, originalId),
    eq(transactions.type, "REFUND"),
    isNull(transactions.deletedAt),
  ];
  if (excludingId) conditions.push(ne(transactions.id, excludingId));
  const row = store.db
    .select({ total: sql<number>`coalesce(sum(${transactions.amountPaise}), 0)` })
    .from(transactions)
    .where(and(...conditions))
    .get();
  return Number(row?.total ?? 0);
}

/** How much of an expense is still refundable (0 when it is not a live expense). */
export function refundableAmount(store: Store, originalId: string, excludingId?: string): number {
  const original = store.transaction(originalId);
  if (!original || original.deletedAt || original.type !== "EXPENSE") return 0;
  return refundRemaining(original.amountPaise, refundedTotal(store, originalId, excludingId));
}

/** Amount owed on a card right now (0 when nothing is due). */
export function cardDue(store: Store, cardId: string | null): number {
  if (!cardId) return 0;
  const card = balances(store).find((b) => b.id === cardId);
  return card && card.balancePaise < 0 ? -card.balancePaise : 0;
}

export function newEntryDraft(
  store: Store,
  kind: EntryKind,
  today: string,
  options: { preset?: TransferPreset; refundOfId?: string } = {},
): EntryDraft {
  const defaults = store.paymentDefaults();
  const accounts = live(store);
  const bank = defaults.UPI ?? accounts.find((a) => a.type === "BANK")?.id ?? null;
  const draft: EntryDraft = {
    kind,
    amount: "",
    occurredOn: today,
    fromAccountId: null,
    toAccountId: null,
    categoryId: null,
    incomeSourceId: null,
    refundOfId: null,
    description: "",
    notes: "",
  };
  switch (kind) {
    case "income":
      return { ...draft, toAccountId: bank };
    case "transfer": {
      if (options.preset === "withdraw") {
        const cash = defaults.CASH ?? accounts.find((a) => a.type === "CASH")?.id ?? null;
        return { ...draft, fromAccountId: bank, toAccountId: cash };
      }
      if (options.preset === "cardBill") {
        const card = defaults.CARD ?? accounts.find((a) => a.type === "CREDIT_CARD")?.id ?? null;
        const due = cardDue(store, card);
        return { ...draft, fromAccountId: bank, toAccountId: card, amount: due ? amountInputText(due) : "" };
      }
      return { ...draft, fromAccountId: bank };
    }
    case "investment": {
      const into = accounts.find((a) => a.type === "INVESTMENT")?.id ?? null;
      const category = store.categories().find((c) => c.kind === "INVESTMENT")?.id ?? null;
      return { ...draft, fromAccountId: bank, toAccountId: into, categoryId: category };
    }
    case "refund": {
      const original = options.refundOfId ? store.transaction(options.refundOfId) : undefined;
      if (!original) return draft;
      const remaining = refundableAmount(store, original.id);
      return {
        ...draft,
        refundOfId: original.id,
        toAccountId: original.fromAccountId, // money goes back where it came from
        categoryId: original.categoryId,
        amount: remaining ? amountInputText(remaining) : "",
      };
    }
  }
}

/** The description used when the user leaves it empty. */
export function defaultDescription(store: Store, draft: EntryDraft, preset?: TransferPreset): string {
  switch (draft.kind) {
    case "income":
      return (draft.incomeSourceId && store.incomeSources().find((s) => s.id === draft.incomeSourceId)?.name) || "Income";
    case "transfer": {
      const to = store.accounts().find((a) => a.id === draft.toAccountId);
      if (preset === "withdraw" || to?.type === "CASH") return "Cash withdrawal";
      if (preset === "cardBill" || to?.type === "CREDIT_CARD") return "Card bill";
      return "Transfer";
    }
    case "investment":
      return (draft.categoryId && store.categories({ includeInactive: true }).find((c) => c.id === draft.categoryId)?.name) || "Investment";
    case "refund": {
      const original = draft.refundOfId ? store.transaction(draft.refundOfId) : undefined;
      return original ? `Refund: ${original.description}` : "Refund";
    }
  }
}

export function draftFromEntry(store: Store, tx: Transaction): EntryDraft {
  const kind = kindOf(tx.type)!;
  const draft: EntryDraft = {
    kind,
    amount: amountInputText(tx.amountPaise),
    occurredOn: tx.occurredOn,
    fromAccountId: tx.fromAccountId,
    toAccountId: tx.toAccountId,
    categoryId: tx.categoryId,
    incomeSourceId: tx.incomeSourceId,
    refundOfId: tx.refundOfTransactionId,
    description: "",
    notes: tx.notes ?? "",
  };
  return { ...draft, description: tx.description === defaultDescription(store, draft) ? "" : tx.description };
}

export interface EntryValues {
  type: Transaction["type"];
  amountPaise: number;
  occurredOn: string;
  description: string;
  notes: string | null;
  categoryId: string | null;
  paymentMethod: PaymentMethod | null;
  fromAccountId: string | null;
  toAccountId: string | null;
  incomeSourceId: string | null;
  refundOfTransactionId: string | null;
}

export function validateEntry(
  store: Store,
  draft: EntryDraft,
  today: string,
  id?: string,
  preset?: TransferPreset,
): { ok: true; values: EntryValues } | { ok: false; errors: EntryErrors } {
  const errors: EntryErrors = {};
  const type = TYPE_OF[draft.kind];
  const existing = id ? store.transaction(id) : undefined;

  const amountPaise = parseAmountInput(draft.amount);
  if (amountPaise === null) errors.amount = draft.amount.trim() ? "Enter an amount like 450" : "Enter an amount";

  // A refund inherits its category and payment method from the expense.
  const original = draft.refundOfId ? store.transaction(draft.refundOfId) : undefined;
  if (draft.kind === "refund" && (!original || original.deletedAt || original.type !== "EXPENSE" || original.id === id)) {
    errors.refundOf = "Only a live expense can be refunded";
  }
  const categoryId = draft.kind === "refund" ? (draft.categoryId ?? original?.categoryId ?? null) : draft.categoryId;

  const shape = shapeErrors({
    type,
    fromAccountId: draft.kind === "income" || draft.kind === "refund" ? null : draft.fromAccountId,
    toAccountId: draft.toAccountId,
    categoryId: requiredCategoryKind(type) ? categoryId : null,
    incomeSourceId: draft.kind === "income" ? draft.incomeSourceId : null,
    refundOfTransactionId: draft.kind === "refund" ? draft.refundOfId : null,
  });
  Object.assign(errors, shape);

  const accounts = store.accounts();
  const from = accounts.find((a) => a.id === draft.fromAccountId) ?? null;
  const to = accounts.find((a) => a.id === draft.toAccountId) ?? null;
  if (draft.fromAccountId && !from) errors.from = "That account no longer exists";
  if (draft.toAccountId && !to) errors.to = "That account no longer exists";
  // Keeping an archived account on an old record is fine; choosing one anew is not.
  const keep = (field: "fromAccountId" | "toAccountId", account: typeof from) =>
    account && existing && existing[field] === account.id ? { ...account, isArchived: false } : account;
  const accountRule = accountErrors(type, keep("fromAccountId", from), keep("toAccountId", to));
  for (const [field, message] of Object.entries(accountRule)) errors[field as EntryField] ??= message;

  const kind = requiredCategoryKind(type);
  if (kind && categoryId) {
    const category = store.categories({ includeInactive: true }).find((c) => c.id === categoryId);
    if (!category) errors.category = "That category no longer exists";
    else if (category.kind !== kind) errors.category = kind === "INVESTMENT" ? "Pick an investment category" : "Pick an expense category";
  }
  if (draft.kind === "income" && draft.incomeSourceId && !store.incomeSources().some((s) => s.id === draft.incomeSourceId)) {
    errors.incomeSource = "That income source no longer exists";
  }

  if (draft.kind === "refund" && original && amountPaise !== null && !errors.refundOf) {
    const already = refundedTotal(store, original.id, id);
    if (refundExceeds(original.amountPaise, already, amountPaise)) {
      const left = refundRemaining(original.amountPaise, already);
      errors.amount = left ? `You can refund up to ${formatInr(left)}` : "This expense is already fully refunded";
    }
  }

  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.occurredOn) || draft.occurredOn < "1990-01-01") errors.date = "Pick a date";
  else if (draft.occurredOn > today) errors.date = "Pick today or an earlier day";

  const description = draft.description.trim() || defaultDescription(store, draft, preset);
  if (description.length > DESCRIPTION_MAX) errors.description = `Keep it under ${DESCRIPTION_MAX} characters`;
  const notes = draft.notes.trim();
  if (notes.length > NOTES_MAX) errors.notes = `Keep notes under ${NOTES_MAX} characters`;

  if (Object.keys(errors).length) return { ok: false, errors };
  return {
    ok: true,
    values: {
      type,
      amountPaise: amountPaise!,
      occurredOn: draft.occurredOn,
      description,
      notes: notes || null,
      categoryId: kind ? categoryId : null,
      paymentMethod: draft.kind === "refund" ? (original?.paymentMethod ?? null) : null,
      fromAccountId: draft.kind === "income" || draft.kind === "refund" ? null : draft.fromAccountId,
      toAccountId: draft.toAccountId,
      incomeSourceId: draft.kind === "income" ? draft.incomeSourceId : null,
      refundOfTransactionId: draft.kind === "refund" ? draft.refundOfId : null,
    },
  };
}

export type EntryResult = { ok: true; transaction: Transaction } | { ok: false; errors: EntryErrors };

export function saveEntry(
  store: Store,
  draft: EntryDraft,
  today: string,
  id?: string,
  preset?: TransferPreset,
  source: Transaction["source"] = "MANUAL",
): EntryResult {
  const existing = id ? store.transaction(id) : undefined;
  if (id && (!existing || existing.deletedAt)) return { ok: false, errors: { amount: "This entry was deleted." } };
  const result = validateEntry(store, draft, today, id, preset);
  if (!result.ok) return result;
  const transaction = store.save("transaction", {
    ...result.values,
    id,
    status: existing?.status ?? "POSTED",
    source: existing?.source ?? source,
  });
  return { ok: true, transaction };
}

export class HasRefundsError extends Error {
  constructor() {
    super("This expense has refunds. Change or delete them first.");
  }
}

/** Delete any transaction (tombstone). An expense with live refunds cannot be deleted. */
export function deleteTransaction(store: Store, id: string): void {
  const tx = store.transaction(id);
  if (tx?.type === "EXPENSE" && refundedTotal(store, id) > 0) throw new HasRefundsError();
  store.remove("transaction", id);
}
