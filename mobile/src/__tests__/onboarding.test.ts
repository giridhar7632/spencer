import { randomBytes } from "node:crypto";
import path from "node:path";

import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";

import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import {
  accountErrors,
  addCustomCategory,
  type Draft,
  finish,
  goTo,
  isOnboarded,
  loadDraft,
  restartOnboarding,
  ruleBlocker,
  ruleErrors,
  saveAccounts,
  saveCategories,
  saveRules,
} from "@/features/onboarding-logic";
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

function throughAccounts(store: Store, edit?: (d: Draft) => Draft): Draft {
  const draft = goTo(store, loadDraft(store), 1);
  return saveAccounts(store, edit ? edit(draft) : draft, TODAY);
}

test("a fresh install starts at the welcome step with the suggestions", () => {
  const store = openStore();
  const draft = loadDraft(store);
  expect(draft.step).toBe(0);
  expect(draft.accounts.bank.name).toBe("Bank account");
  expect(draft.categories).toHaveLength(13);
  expect(draft.categories.filter((c) => !c.isActive).map((c) => c.name)).toEqual(["Flat", "Home"]);
  expect(isOnboarded(store)).toBe(false);
});

test("accounts are saved with payment defaults and progress, and resume after relaunch", () => {
  const store = openStore();
  throughAccounts(store, (d) => ({
    ...d,
    accounts: {
      ...d.accounts,
      bank: { ...d.accounts.bank, name: "HDFC Savings", balance: "25,000" },
      card: { ...d.accounts.card, balance: "1,074" },
    },
  }));
  const resumed = loadDraft(store); // what the app reads after being killed and reopened
  expect(resumed.step).toBe(2);
  const accounts = Object.fromEntries(store.accounts().map((a) => [a.name, a]));
  expect(accounts["HDFC Savings"]).toMatchObject({
    type: "BANK",
    openingBalancePaise: 2_500_000,
    openingBalanceOn: TODAY,
  });
  expect(accounts["Credit card"]!.openingBalancePaise).toBe(-107_400); // owed
  expect(store.paymentDefaults()).toEqual({
    UPI: resumed.accounts.bank.id,
    CARD: resumed.accounts.card.id,
    CASH: resumed.accounts.cash.id,
  });
  const queued = store.outbox().map((o) => o.entity);
  expect(queued.filter((e) => e === "account")).toHaveLength(4);
  expect(queued.filter((e) => e === "payment_method_default")).toHaveLength(3);
});

test("going back and renaming updates the same records instead of duplicating them", () => {
  const store = openStore();
  const first = throughAccounts(store);
  const edited = goTo(store, first, 1);
  saveAccounts(
    store,
    { ...edited, accounts: { ...edited.accounts, bank: { ...edited.accounts.bank, name: "ICICI" } } },
    TODAY,
  );
  expect(store.accounts().map((a) => a.name)).toContain("ICICI");
  expect(store.accounts()).toHaveLength(4);
  expect(store.outbox().filter((o) => o.entity === "account")).toHaveLength(4); // coalesced
});

test("turning off investments removes that account", () => {
  const store = openStore();
  const first = throughAccounts(store);
  saveAccounts(
    store,
    { ...first, accounts: { ...first.accounts, investments: { ...first.accounts.investments, enabled: false } } },
    TODAY,
  );
  expect(store.accounts().map((a) => a.type)).toEqual(["BANK", "CREDIT_CARD", "CASH"]);
});

test("account validation", () => {
  const draft = loadDraft(openStore());
  const bad: Draft = {
    ...draft,
    accounts: {
      ...draft.accounts,
      bank: { ...draft.accounts.bank, name: " ", balance: "abc" },
      cash: { ...draft.accounts.cash, name: "credit CARD" },
    },
  };
  expect(accountErrors(bad)).toEqual({
    "bank.name": "Give this account a name",
    "bank.balance": "Enter an amount like 25,000 or leave it empty",
    "cash.name": "Two accounts cannot share a name",
  });
  expect(accountErrors(draft)).toEqual({});
});

test("categories: selected ones are created, Flat and Home inactive, deselected removed", () => {
  const store = openStore();
  let draft = throughAccounts(store);
  const added = addCustomCategory(draft, "Gifts");
  if (typeof added === "string") throw new Error(added);
  expect(addCustomCategory(added, "gifts")).toBe("That category is already in the list");
  draft = saveCategories(store, {
    ...added,
    categories: added.categories.map((c) => (c.name === "Entertainment" ? { ...c, selected: false } : c)),
  });
  expect(store.categories().map((c) => c.name)).not.toContain("Entertainment");
  expect(store.categories().map((c) => c.name)).toContain("Gifts");
  const hidden = store.categories({ includeInactive: true }).filter((c) => !c.isActive);
  expect(hidden.map((c) => c.name)).toEqual(["Flat", "Home"]);
  // Deselect something that was already saved: it is removed.
  saveCategories(store, {
    ...draft,
    categories: draft.categories.map((c) => (c.name === "Gifts" ? { ...c, selected: false } : c)),
  });
  expect(store.categories().map((c) => c.name)).not.toContain("Gifts");
  expect(store.categories({ includeInactive: true })).toHaveLength(12);
});

test("regular payments become recurring rules with the right accounts and next dates", () => {
  const store = openStore();
  let draft = saveCategories(store, throughAccounts(store));
  draft = saveRules(
    store,
    {
      ...draft,
      rules: {
        salary: { ...draft.rules.salary, amount: "90,000", day: "1" },
        sip: { ...draft.rules.sip, amount: "5000", day: "5" },
        emi: { ...draft.rules.emi, amount: "", day: "10" },
      },
    },
    TODAY,
  );
  const rules = Object.fromEntries(store.recurring().map((r) => [r.description, r]));
  expect(Object.keys(rules).sort()).toEqual(["SIP", "Salary"]);
  expect(rules.Salary).toMatchObject({
    type: "INCOME",
    amountPaise: 9_000_000,
    toAccountId: draft.accounts.bank.id,
    approvalMode: "REQUIRE_APPROVAL",
    nextOccurrenceOn: "2026-09-01",
  });
  expect(store.incomeSources().map((s) => s.name)).toEqual(["Salary"]);
  expect(rules.SIP).toMatchObject({
    type: "INVESTMENT",
    fromAccountId: draft.accounts.bank.id,
    toAccountId: draft.accounts.investments.id,
    approvalMode: "AUTO",
    nextOccurrenceOn: "2026-09-05",
  });
  expect(rules.SIP!.categoryId).toBe(draft.categories.find((c) => c.name === "Investment")!.id);

  // Clearing an amount later removes that rule.
  saveRules(store, { ...draft, rules: { ...draft.rules, sip: { ...draft.rules.sip, amount: "" } } }, TODAY);
  expect(store.recurring().map((r) => r.description)).toEqual(["Salary"]);
});

test("rule cards explain what they depend on, and amounts and days are validated", () => {
  const draft = loadDraft(openStore());
  const noInvest = { ...draft, accounts: { ...draft.accounts, investments: { ...draft.accounts.investments, enabled: false } } };
  expect(ruleBlocker(noInvest, "sip")).toBe("Turn on the Investments account to add a SIP");
  expect(ruleBlocker(draft, "sip")).toBeNull();
  const bad = {
    ...draft,
    rules: { ...draft.rules, salary: { ...draft.rules.salary, amount: "x", day: "40" } },
  };
  expect(ruleErrors(bad)).toEqual({
    "salary.amount": "Enter an amount like 5,000",
    "salary.day": "Pick a day from 1 to 31",
  });
});

test("finishing marks onboarding complete", () => {
  const store = openStore();
  const draft = saveRules(store, saveCategories(store, throughAccounts(store)), TODAY);
  finish(store, draft);
  expect(isOnboarded(store)).toBe(true);
});

test("a failing step writes nothing, not even the progress", () => {
  const store = openStore();
  const draft = goTo(store, loadDraft(store), 1);
  const broken = { ...draft, accounts: { ...draft.accounts, cash: { ...draft.accounts.cash, name: "" } } };
  expect(() => saveAccounts(store, broken, TODAY)).toThrow();
  expect(store.accounts()).toHaveLength(0);
  expect(loadDraft(store).step).toBe(1);
});

test("restarting onboarding goes back to step one and finishing again creates no duplicates", () => {
  const store = openStore();
  finish(store, saveRules(store, saveCategories(store, throughAccounts(store)), TODAY));
  const restarted = restartOnboarding(store);
  expect(isOnboarded(store)).toBe(false);
  expect(restarted.step).toBe(0);
  expect(restarted.accounts.bank.id).toBeDefined(); // previous answers are kept
  const again = saveCategories(store, saveAccounts(store, goTo(store, restarted, 1), TODAY));
  finish(store, saveRules(store, again, TODAY));
  expect(store.accounts()).toHaveLength(4);
  expect(store.categories({ includeInactive: true })).toHaveLength(13);
  expect(isOnboarded(store)).toBe(true);
});
