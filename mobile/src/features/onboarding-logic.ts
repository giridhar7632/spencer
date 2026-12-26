/**
 * Onboarding state and the writes each step makes. No React here, so it is tested directly.
 *
 * Each "Continue" saves that step's records and the progress in one SQLite transaction, so
 * quitting halfway resumes exactly where the user left off, with nothing half-written.
 */
import { nextMonthlyOn } from "@/domain/dates";
import type { PaymentMethod } from "@/domain/inference";
import { parseAmountInput } from "@/domain/money";
import { ACCOUNT_SUGGESTIONS, categoryColorAt, DEFAULT_CATEGORIES } from "@/domain/seed";
import type { Store } from "@/repositories";

export const STEPS = ["welcome", "accounts", "payments", "categories", "recurring", "finish"] as const;
export type Step = (typeof STEPS)[number];
export const SETTING_KEY = "onboarding";

export type Role = "bank" | "card" | "cash" | "investments";
const METHOD_FOR_ROLE: Partial<Record<Role, PaymentMethod>> = { bank: "UPI", card: "CARD", cash: "CASH" };

export interface AccountDraft {
  id?: string;
  enabled: boolean;
  name: string;
  /** Typed text; for the card it is the amount owed, stored as a negative balance. */
  balance: string;
}

export interface CategoryDraft {
  key: string;
  id?: string;
  name: string;
  kind: "EXPENSE" | "INVESTMENT";
  icon: string;
  color: string;
  isActive: boolean;
  selected: boolean;
}

export type RuleKey = "salary" | "sip" | "emi";
export interface RuleDraft {
  id?: string;
  incomeSourceId?: string;
  amount: string; // empty = no rule
  day: string;
  mode: "AUTO" | "REQUIRE_APPROVAL";
}

export interface Draft {
  step: number;
  completed: boolean;
  accounts: Record<Role, AccountDraft>;
  categories: CategoryDraft[];
  rules: Record<RuleKey, RuleDraft>;
}

export function initialDraft(): Draft {
  const accounts = Object.fromEntries(
    ACCOUNT_SUGGESTIONS.map((s) => [s.role, { enabled: true, name: s.name, balance: "" }]),
  ) as Record<Role, AccountDraft>;
  return {
    step: 0,
    completed: false,
    accounts,
    categories: DEFAULT_CATEGORIES.map((c) => ({ ...c, key: c.name.toLowerCase(), selected: true })),
    rules: {
      salary: { amount: "", day: "1", mode: "REQUIRE_APPROVAL" }, // salaries vary: ask first
      sip: { amount: "", day: "5", mode: "AUTO" },
      emi: { amount: "", day: "10", mode: "AUTO" },
    },
  };
}

export function loadDraft(store: Store): Draft {
  return store.getSetting<Draft>(SETTING_KEY) ?? initialDraft();
}

export function isOnboarded(store: Store): boolean {
  return store.getSetting<Draft>(SETTING_KEY)?.completed === true;
}

/** Move between steps without writing records (Back, or Continue on read-only steps). */
export function goTo(store: Store, draft: Draft, step: number): Draft {
  const next = { ...draft, step: Math.max(0, Math.min(step, STEPS.length - 1)) };
  store.setSetting(SETTING_KEY, next);
  return next;
}

// ---- accounts -------------------------------------------------------------------------------

export type Errors = Partial<Record<string, string>>;

export function accountErrors(draft: Draft): Errors {
  const errors: Errors = {};
  const seen = new Map<string, Role>();
  for (const s of ACCOUNT_SUGGESTIONS) {
    const a = draft.accounts[s.role];
    if (!a.enabled) continue;
    const name = a.name.trim();
    if (!name) errors[`${s.role}.name`] = "Give this account a name";
    else if (name.length > 60) errors[`${s.role}.name`] = "Keep the name under 60 characters";
    else if (seen.has(name.toLowerCase())) errors[`${s.role}.name`] = "Two accounts cannot share a name";
    else seen.set(name.toLowerCase(), s.role);
    if (a.balance.trim() && parseAmountInput(a.balance) === null) {
      errors[`${s.role}.balance`] = "Enter an amount like 25,000 or leave it empty";
    }
  }
  return errors;
}

/**
 * Save the four accounts and point UPI, Card and Cash at them. Balances count from today, so
 * history imported later does not change today's balance.
 */
export function saveAccounts(store: Store, draft: Draft, today: string): Draft {
  return store.batch((s) => {
    const accounts = { ...draft.accounts };
    ACCOUNT_SUGGESTIONS.forEach((suggestion, sortOrder) => {
      const a = accounts[suggestion.role];
      if (!a.enabled) {
        if (a.id) s.remove("account", a.id);
        accounts[suggestion.role] = { ...a, id: undefined };
        return;
      }
      const paise = parseAmountInput(a.balance) ?? 0;
      const saved = s.save("account", {
        id: a.id,
        name: a.name.trim(),
        type: suggestion.type,
        openingBalancePaise: suggestion.role === "card" ? -paise : paise, // owed = negative
        openingBalanceOn: today,
        sortOrder,
      });
      accounts[suggestion.role] = { ...a, id: saved.id };
    });
    for (const [role, method] of Object.entries(METHOD_FOR_ROLE) as [Role, PaymentMethod][]) {
      s.setPaymentDefault(method, accounts[role].id!);
    }
    const next = { ...draft, accounts, step: STEPS.indexOf("payments") };
    s.setSetting(SETTING_KEY, next);
    return next;
  });
}

// ---- categories -----------------------------------------------------------------------------

export function addCustomCategory(draft: Draft, name: string): Draft | string {
  const trimmed = name.trim();
  if (!trimmed) return "Type a name first";
  if (trimmed.length > 60) return "Keep the name under 60 characters";
  if (draft.categories.some((c) => c.name.toLowerCase() === trimmed.toLowerCase())) {
    return "That category is already in the list";
  }
  const custom: CategoryDraft = {
    key: `custom:${trimmed.toLowerCase()}`,
    name: trimmed,
    kind: "EXPENSE",
    icon: "PointIcon",
    color: categoryColorAt(draft.categories.length),
    isActive: true,
    selected: true,
  };
  return { ...draft, categories: [...draft.categories, custom] };
}

export function saveCategories(store: Store, draft: Draft): Draft {
  return store.batch((s) => {
    const categories = draft.categories.map((c, sortOrder) => {
      if (!c.selected) {
        if (c.id) s.remove("category", c.id);
        return { ...c, id: undefined };
      }
      const saved = s.save("category", {
        id: c.id,
        name: c.name,
        kind: c.kind,
        icon: c.icon,
        color: c.color,
        isActive: c.isActive,
        sortOrder: sortOrder * 10,
      });
      return { ...c, id: saved.id };
    });
    const next = { ...draft, categories, step: STEPS.indexOf("recurring") };
    s.setSetting(SETTING_KEY, next);
    return next;
  });
}

// ---- recurring ------------------------------------------------------------------------------

/** Why a rule card cannot be used, or null when it can. */
export function ruleBlocker(draft: Draft, key: RuleKey): string | null {
  if (key === "sip" && !draft.accounts.investments.enabled) {
    return "Turn on the Investments account to add a SIP";
  }
  if (key === "emi" && !draft.categories.some((c) => c.name === "Mom Home Loan" && c.selected)) {
    return "Keep the Mom Home Loan category to add this EMI";
  }
  return null;
}

export function ruleErrors(draft: Draft): Errors {
  const errors: Errors = {};
  for (const key of ["salary", "sip", "emi"] as const) {
    const rule = draft.rules[key];
    if (!rule.amount.trim() || ruleBlocker(draft, key)) continue;
    if (parseAmountInput(rule.amount) === null) errors[`${key}.amount`] = "Enter an amount like 5,000";
    const day = Number(rule.day);
    if (!Number.isInteger(day) || day < 1 || day > 31) errors[`${key}.day`] = "Pick a day from 1 to 31";
  }
  return errors;
}

function categoryId(draft: Draft, name: string): string | null {
  return draft.categories.find((c) => c.name === name && c.selected)?.id ?? null;
}

/** Save the regular payments. Leaving an amount empty means "no rule" (and removes an old one). */
export function saveRules(store: Store, draft: Draft, today: string): Draft {
  return store.batch((s) => {
    const rules = { ...draft.rules };
    const bank = draft.accounts.bank.id!;
    for (const key of ["salary", "sip", "emi"] as const) {
      const rule = rules[key];
      const paise = parseAmountInput(rule.amount);
      if (paise === null || ruleBlocker(draft, key)) {
        if (rule.id) s.remove("recurring_transaction", rule.id);
        rules[key] = { ...rule, id: undefined };
        continue;
      }
      const day = Number(rule.day);
      const common = {
        id: rule.id,
        amountPaise: paise,
        frequency: "MONTHLY" as const,
        dayOfMonth: day,
        startOn: today,
        nextOccurrenceOn: nextMonthlyOn(day, today),
        approvalMode: rule.mode,
        isActive: true,
      };
      let incomeSourceId = rule.incomeSourceId;
      if (key === "salary") {
        incomeSourceId = s.save("income_source", {
          id: rule.incomeSourceId,
          name: "Salary",
          defaultAccountId: bank,
        }).id;
        const saved = s.save("recurring_transaction", {
          ...common,
          type: "INCOME",
          description: "Salary",
          toAccountId: bank,
          incomeSourceId,
        });
        rules[key] = { ...rule, id: saved.id, incomeSourceId };
      } else if (key === "sip") {
        const saved = s.save("recurring_transaction", {
          ...common,
          type: "INVESTMENT",
          description: "SIP",
          paymentMethod: "UPI",
          fromAccountId: bank,
          toAccountId: draft.accounts.investments.id!,
          categoryId: categoryId(draft, "Investment"),
        });
        rules[key] = { ...rule, id: saved.id };
      } else {
        const saved = s.save("recurring_transaction", {
          ...common,
          type: "EXPENSE",
          description: "Mom Home Loan EMI",
          paymentMethod: "UPI",
          fromAccountId: bank,
          categoryId: categoryId(draft, "Mom Home Loan"),
        });
        rules[key] = { ...rule, id: saved.id };
      }
    }
    const next = { ...draft, rules, step: STEPS.indexOf("finish") };
    s.setSetting(SETTING_KEY, next);
    return next;
  });
}

export function finish(store: Store, draft: Draft): Draft {
  const next = { ...draft, completed: true };
  store.setSetting(SETTING_KEY, next);
  return next;
}

/**
 * Show onboarding again from the first step (testing aid). The previous answers and record ids
 * are kept, so finishing again updates the same accounts, categories and rules instead of
 * creating duplicates.
 */
export function restartOnboarding(store: Store): Draft {
  const next = { ...loadDraft(store), step: 0, completed: false };
  store.setSetting(SETTING_KEY, next);
  return next;
}
