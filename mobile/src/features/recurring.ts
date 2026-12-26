/**
 * Regular payments on the phone: materialisation at start-up, the rule editor's logic, and the
 * approvals review. Mirrors backend/app/modules/recurring/service.py, and uses the same
 * deterministic occurrence ids, so the phone and the server never create the same one twice.
 */
import { and, asc, eq, isNull } from "drizzle-orm";
import { recurringTransactions, transactions } from "@/db/schema";
import type { RecurringTransaction, Transaction } from "@/db/schema";
import { type LedgerShape, shapeErrors } from "@/domain/ledger";
import { inferAccountId, type PaymentMethod } from "@/domain/inference";
import { amountInputText, parseAmountInput } from "@/domain/money";
import { firstOnOrAfter, nextOccurrence, occurrenceId, occurrences, type Schedule } from "@/domain/recurrence";
import type { Store } from "@/repositories";

export type RuleType = "EXPENSE" | "INCOME" | "INVESTMENT";

export function scheduleOf(rule: Pick<RecurringTransaction, "frequency" | "startOn" | "dayOfMonth" | "endOn">): Schedule {
  return { frequency: rule.frequency, startOn: rule.startOn, dayOfMonth: rule.dayOfMonth, endOn: rule.endOn };
}

const max = (a: string, b: string) => (a > b ? a : b);

// ---- materialisation -----------------------------------------------------------------------

/** The accounts an occurrence uses: the rule's own, else the payment method's default. */
function accountsFor(store: Store, rule: RecurringTransaction) {
  const defaults = store.paymentDefaults();
  const method = rule.paymentMethod as PaymentMethod | null;
  if (rule.type === "INCOME") {
    const source = rule.incomeSourceId ? store.incomeSources().find((s) => s.id === rule.incomeSourceId) : undefined;
    const to = inferAccountId({ type: "INCOME", paymentMethod: method, explicitAccountId: rule.toAccountId, defaults, incomeSourceAccountId: source?.defaultAccountId });
    return { from: null, to };
  }
  const from = inferAccountId({ type: rule.type, paymentMethod: method, explicitAccountId: rule.fromAccountId, defaults });
  return { from, to: rule.type === "EXPENSE" ? null : rule.toAccountId };
}

/**
 * Create every due occurrence up to `today`, then move each rule past today. An occurrence that
 * already exists (created on the server, skipped, or deleted) is never created again. Returns
 * how many were created.
 */
export function materialize(store: Store, today: string): number {
  return store.batch((s) => {
    let created = 0;
    const due = s.db
      .select()
      .from(recurringTransactions)
      .where(and(isNull(recurringTransactions.deletedAt), eq(recurringTransactions.isActive, true)))
      .all()
      .filter((r) => r.nextOccurrenceOn <= today);
    for (const rule of due) {
      const schedule = scheduleOf(rule);
      const { from, to } = accountsFor(s, rule);
      const shape: LedgerShape = {
        type: rule.type,
        fromAccountId: from,
        toAccountId: to,
        categoryId: rule.categoryId,
        incomeSourceId: rule.type === "INCOME" ? rule.incomeSourceId : null,
        refundOfTransactionId: null,
      };
      const valid = Object.keys(shapeErrors(shape)).length === 0;
      for (const on of valid ? occurrences(schedule, rule.nextOccurrenceOn, today) : []) {
        const id = occurrenceId(rule.id, on);
        if (s.transaction(id)) continue;
        s.save("transaction", {
          id,
          type: rule.type,
          status: rule.approvalMode === "AUTO" ? "POSTED" : "PENDING_APPROVAL",
          amountPaise: rule.amountPaise,
          occurredOn: on,
          description: rule.description,
          categoryId: rule.categoryId,
          paymentMethod: rule.paymentMethod,
          fromAccountId: from,
          toAccountId: to,
          incomeSourceId: shape.incomeSourceId,
          recurringTransactionId: rule.id,
          recurrenceOccurrenceOn: on,
          source: "RECURRING",
        });
        created += 1;
      }
      s.save("recurring_transaction", { id: rule.id, nextOccurrenceOn: nextOccurrence(schedule, today) } as never);
    }
    return created;
  });
}

// ---- approvals -----------------------------------------------------------------------------

export function pendingOccurrences(store: Store): Transaction[] {
  return store.db
    .select()
    .from(transactions)
    .where(and(isNull(transactions.deletedAt), eq(transactions.status, "PENDING_APPROVAL")))
    .orderBy(asc(transactions.occurredOn))
    .all();
}

/** Approve (counted from now on) or skip (kept, so it is never created again). */
export function decide(store: Store, id: string, approve: boolean): Transaction | null {
  const tx = store.transaction(id);
  if (!tx || tx.deletedAt || tx.status !== "PENDING_APPROVAL") return null;
  return store.save("transaction", { id, status: approve ? "POSTED" : "SKIPPED" } as never);
}

// ---- the rule editor -----------------------------------------------------------------------

export interface RuleDraft {
  type: RuleType;
  description: string;
  amount: string;
  categoryId: string | null;
  /** Expense and investment: the account it is paid from. Income: the account it goes into. */
  accountId: string | null;
  /** Investment: the investment account. */
  investAccountId: string | null;
  frequency: "MONTHLY" | "DAILY";
  day: string;
  approvalMode: "AUTO" | "REQUIRE_APPROVAL";
  isActive: boolean;
}

export type RuleField = "description" | "amount" | "category" | "account" | "investAccount" | "day";
export type RuleErrors = Partial<Record<RuleField, string>>;

export function listRules(store: Store): RecurringTransaction[] {
  return store
    .recurring()
    .slice()
    .sort((a, b) => Number(b.isActive) - Number(a.isActive) || a.nextOccurrenceOn.localeCompare(b.nextOccurrenceOn));
}

export function newRuleDraft(store: Store, today: string): RuleDraft {
  const bank = store.paymentDefaults().UPI ?? store.accounts().find((a) => a.type === "BANK")?.id ?? null;
  return {
    type: "EXPENSE",
    description: "",
    amount: "",
    categoryId: null,
    accountId: bank,
    investAccountId: store.accounts().find((a) => a.type === "INVESTMENT" && !a.isArchived)?.id ?? null,
    frequency: "MONTHLY",
    day: String(Number(today.slice(8, 10))),
    approvalMode: "AUTO",
    isActive: true,
  };
}

export function draftFromRule(rule: RecurringTransaction): RuleDraft {
  const income = rule.type === "INCOME";
  return {
    type: rule.type === "TRANSFER" ? "EXPENSE" : rule.type,
    description: rule.description,
    amount: amountInputText(rule.amountPaise),
    categoryId: rule.categoryId,
    accountId: income ? rule.toAccountId : rule.fromAccountId,
    investAccountId: rule.type === "INVESTMENT" ? rule.toAccountId : null,
    frequency: rule.frequency,
    day: rule.dayOfMonth ? String(rule.dayOfMonth) : "1",
    approvalMode: rule.approvalMode,
    isActive: rule.isActive,
  };
}

/** The next few dates a draft would create, for the editor's preview. */
export function previewDates(draft: RuleDraft, today: string, count = 3, startOn = today): string[] {
  const day = Number(draft.day);
  if (draft.frequency === "MONTHLY" && !(Number.isInteger(day) && day >= 1 && day <= 31)) return [];
  const schedule: Schedule = { frequency: draft.frequency, startOn, dayOfMonth: draft.frequency === "MONTHLY" ? day : null };
  const dates: string[] = [];
  for (let d = firstOnOrAfter(schedule, max(startOn, today)); dates.length < count; d = nextOccurrence(schedule, d)) dates.push(d);
  return dates;
}

export function saveRule(
  store: Store,
  draft: RuleDraft,
  today: string,
  id?: string,
): { ok: true; rule: RecurringTransaction } | { ok: false; errors: RuleErrors } {
  const errors: RuleErrors = {};
  const description = draft.description.trim();
  if (!description) errors.description = "Give it a name, like “Rent” or “Salary”";
  else if (description.length > 200) errors.description = "Keep it under 200 characters";
  const amountPaise = parseAmountInput(draft.amount);
  if (amountPaise === null) errors.amount = draft.amount.trim() ? "Enter an amount like 5,000" : "Enter an amount";
  const day = Number(draft.day);
  if (draft.frequency === "MONTHLY" && !(Number.isInteger(day) && day >= 1 && day <= 31)) errors.day = "Pick a day from 1 to 31";

  const accounts = store.accounts();
  const account = accounts.find((a) => a.id === draft.accountId && !a.isArchived);
  if (!account) errors.account = "Choose an account";
  else if (account.type === "INVESTMENT") errors.account = "Choose a bank, card or cash account";
  const categories = store.categories({ includeInactive: true });
  if (draft.type === "EXPENSE") {
    const category = categories.find((c) => c.id === draft.categoryId);
    if (!category || category.kind !== "EXPENSE") errors.category = "Pick a category";
  }
  if (draft.type === "INVESTMENT") {
    const into = accounts.find((a) => a.id === draft.investAccountId && !a.isArchived);
    if (!into || into.type !== "INVESTMENT") errors.investAccount = "Choose your investments account";
    if (draft.categoryId && categories.find((c) => c.id === draft.categoryId)?.kind !== "INVESTMENT") errors.category = "Pick an investment category";
  }
  if (Object.keys(errors).length) return { ok: false, errors };

  const existing = id ? store.recurring().find((r) => r.id === id) : undefined;
  const dayOfMonth = draft.frequency === "MONTHLY" ? day : null;
  const startOn = existing?.startOn ?? today;
  const schedule: Schedule = { frequency: draft.frequency, startOn, dayOfMonth, endOn: existing?.endOn ?? null };
  const rescheduled = !existing || existing.frequency !== draft.frequency || existing.dayOfMonth !== dayOfMonth;
  const resumed = existing && !existing.isActive && draft.isActive;
  // A new, rescheduled or resumed rule starts from today: past dates are not filled in.
  const nextOccurrenceOn = rescheduled || resumed ? firstOnOrAfter(schedule, max(startOn, today)) : existing!.nextOccurrenceOn;

  const income = draft.type === "INCOME";
  const method: PaymentMethod | null = account!.type === "CREDIT_CARD" ? "CARD" : account!.type === "CASH" ? "CASH" : income ? null : "UPI";
  const rule = store.save("recurring_transaction", {
    id,
    type: draft.type,
    amountPaise: amountPaise!,
    description,
    categoryId: draft.type === "INCOME" ? null : draft.categoryId,
    paymentMethod: method,
    fromAccountId: income ? null : account!.id,
    toAccountId: income ? account!.id : draft.type === "INVESTMENT" ? draft.investAccountId : null,
    incomeSourceId: income ? (existing?.incomeSourceId ?? null) : null,
    frequency: draft.frequency,
    dayOfMonth,
    startOn,
    endOn: existing?.endOn ?? null,
    nextOccurrenceOn,
    approvalMode: draft.approvalMode,
    isActive: draft.isActive,
  });
  return { ok: true, rule };
}

/** Stop a rule. The entries it already created stay. */
export function deleteRule(store: Store, id: string): void {
  store.remove("recurring_transaction", id);
}

/** "Monthly on the 5th" / "Every day". */
export function describeSchedule(rule: Pick<RecurringTransaction, "frequency" | "dayOfMonth">): string {
  if (rule.frequency === "DAILY") return "Every day";
  const d = rule.dayOfMonth ?? 1;
  const suffix = d % 10 === 1 && d !== 11 ? "st" : d % 10 === 2 && d !== 12 ? "nd" : d % 10 === 3 && d !== 13 ? "rd" : "th";
  return d >= 29 ? `Monthly on the ${d}${suffix} (or the last day)` : `Monthly on the ${d}${suffix}`;
}
