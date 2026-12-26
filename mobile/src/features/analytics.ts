/**
 * Local analytics over SQLite, so the dashboard works offline. Each query mirrors
 * backend/app/modules/analytics/repository.py and service.py, and the golden fixtures in
 * shared/fixtures/analytics check that the phone and the server produce identical numbers.
 * Every query counts the same rows: POSTED, not deleted, in [start, end) on the local date.
 */
import { sql } from "drizzle-orm";
import { addDays, monthRange } from "@/domain/dates";
import {
  byAmountThenName,
  EMPTY_FIGURES,
  type MonthFigures,
  shareBps,
  summarize,
  type Summary,
  UNKNOWN_PAYMENT_METHOD,
} from "@/domain/analytics";
import type { AccountType } from "@/domain/inference";
import type { Store } from "@/repositories";

export const UNCATEGORISED = "Uncategorised";

/** [start, end) for a "YYYY-MM" month. */
function bounds(month: string): { start: string; end: string } {
  const { start, end } = monthRange(month);
  return { start, end: addDays(end, 1) };
}

const counted = (start: string, end: string) =>
  sql`t.deleted_at IS NULL AND t.status = 'POSTED' AND t.occurred_on >= ${start} AND t.occurred_on < ${end}`;
const spendRows = (start: string, end: string) => sql`${counted(start, end)} AND t.type IN ('EXPENSE', 'REFUND')`;
// EXPENSE adds to spending, REFUND takes it away.
const netSpend = sql`sum(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END)`;
const expenseCount = sql`sum(CASE WHEN t.type = 'EXPENSE' THEN 1 ELSE 0 END)`;

export function monthFigures(store: Store, month: string): MonthFigures {
  const { start, end } = bounds(month);
  const row = store.db.get<{ income: number; gross: number; refunds: number; investments: number }>(sql`
    SELECT coalesce(sum(CASE WHEN t.type = 'INCOME' THEN t.amount_paise END), 0) AS income,
           coalesce(sum(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise END), 0) AS gross,
           coalesce(sum(CASE WHEN t.type = 'REFUND' THEN t.amount_paise END), 0) AS refunds,
           coalesce(sum(CASE WHEN t.type = 'INVESTMENT' THEN t.amount_paise END), 0) AS investments
      FROM transactions t
     WHERE ${counted(start, end)}
  `);
  if (!row) return EMPTY_FIGURES;
  return {
    income: Number(row.income),
    expenseGross: Number(row.gross),
    refunds: Number(row.refunds),
    investments: Number(row.investments),
  };
}

export function monthSummaryFigures(store: Store, month: string): Summary {
  return summarize(monthFigures(store, month));
}

export interface CategorySpend {
  categoryId: string | null;
  name: string;
  color: string | null;
  icon: string | null;
  amountPaise: number;
  count: number;
  shareBps: number | null;
}

/** Net spending per category between two dates (both inclusive), largest first. */
export function categorySpend(store: Store, from: string, to: string): CategorySpend[] {
  const end = addDays(to, 1);
  const rows = store.db.all<{ id: string | null; name: string | null; color: string | null; icon: string | null; amount: number; n: number }>(sql`
    SELECT t.category_id AS id, c.name, c.color, c.icon, ${netSpend} AS amount, ${expenseCount} AS n
      FROM transactions t
      LEFT JOIN categories c ON c.id = t.category_id
     WHERE ${spendRows(from, end)}
     GROUP BY t.category_id
  `);
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  return rows
    .map((r) => ({
      categoryId: r.id,
      name: r.name ?? UNCATEGORISED,
      color: r.color,
      icon: r.icon,
      amountPaise: Number(r.amount),
      count: Number(r.n),
      shareBps: shareBps(Number(r.amount), total),
    }))
    .sort(byAmountThenName);
}

export interface MethodSpend {
  paymentMethod: string;
  amountPaise: number;
  count: number;
  shareBps: number | null;
}

export function paymentMethodSpend(store: Store, month: string): MethodSpend[] {
  const { start, end } = bounds(month);
  const rows = store.db.all<{ method: string; amount: number; n: number }>(sql`
    SELECT coalesce(t.payment_method, ${UNKNOWN_PAYMENT_METHOD}) AS method, ${netSpend} AS amount, ${expenseCount} AS n
      FROM transactions t
     WHERE ${spendRows(start, end)}
     GROUP BY 1
  `);
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  return rows
    .map((r) => ({
      paymentMethod: r.method,
      amountPaise: Number(r.amount),
      count: Number(r.n),
      shareBps: shareBps(Number(r.amount), total),
    }))
    .sort((a, b) => b.amountPaise - a.amountPaise || (a.paymentMethod < b.paymentMethod ? -1 : 1));
}

/** Net spending by the account an expense was paid from (or a refund went back to). */
function spendByAccount(store: Store, start: string, end: string) {
  return store.db.all<{ id: string | null; type: AccountType | null; amount: number }>(sql`
    SELECT s.account_id AS id, a.type, sum(s.amount) AS amount
      FROM (
        SELECT CASE WHEN t.type = 'EXPENSE' THEN t.from_account_id ELSE t.to_account_id END AS account_id,
               CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END AS amount
          FROM transactions t
         WHERE ${spendRows(start, end)}
      ) s
      LEFT JOIN accounts a ON a.id = s.account_id
     GROUP BY s.account_id
  `);
}

export interface Balance {
  id: string;
  name: string;
  type: AccountType;
  isArchived: boolean;
  /** Opening balance plus every posted movement since the opening date. Negative = owed. */
  balancePaise: number;
}

/**
 * Balance of every live account (archived ones included) as of a date, or now when `asOf` is
 * null: the opening balance plus the account's ledger deltas (-amount when money leaves,
 * +amount when it arrives) for posted rows dated on or after `opening_balance_on`.
 * Mirrors the server's BALANCES_SQL over the `ledger_entries` view.
 */
export function balances(store: Store, asOf: string | null = null): Balance[] {
  const until = asOf ? sql`AND t.occurred_on <= ${asOf}` : sql``;
  const rows = store.db.all<{ id: string; name: string; type: AccountType; archived: number; balance: number }>(sql`
    SELECT a.id, a.name, a.type, a.is_archived AS archived,
      a.opening_balance_paise + coalesce(sum(
        CASE WHEN t.from_account_id = a.id THEN -t.amount_paise ELSE t.amount_paise END
      ), 0) AS balance
    FROM accounts a
    LEFT JOIN transactions t
      ON (t.from_account_id = a.id OR t.to_account_id = a.id)
      AND t.deleted_at IS NULL
      AND t.status = 'POSTED'
      AND (a.opening_balance_on IS NULL OR t.occurred_on >= a.opening_balance_on)
      ${until}
    WHERE a.deleted_at IS NULL
    GROUP BY a.id
    ORDER BY a.sort_order, a.name
  `);
  return rows.map((r) => ({
    id: r.id,
    name: r.name,
    type: r.type,
    isArchived: Boolean(r.archived),
    balancePaise: Number(r.balance),
  }));
}

export interface CashSummary {
  withdrawals_paise: number;
  spending_paise: number;
  /** Month-end balance of the cash accounts. */
  remaining_paise: number;
}

export function cashSummary(store: Store, month: string): CashSummary {
  const { start, end } = bounds(month);
  const withdrawals = store.db.get<{ total: number }>(sql`
    SELECT coalesce(sum(t.amount_paise), 0) AS total
      FROM transactions t
      JOIN accounts f ON f.id = t.from_account_id
      JOIN accounts d ON d.id = t.to_account_id
     WHERE ${counted(start, end)} AND t.type = 'TRANSFER' AND f.type = 'BANK' AND d.type = 'CASH'
  `);
  return {
    withdrawals_paise: Number(withdrawals?.total ?? 0),
    spending_paise: spendByAccount(store, start, end)
      .filter((r) => r.type === "CASH")
      .reduce((sum, r) => sum + Number(r.amount), 0),
    remaining_paise: balances(store, monthRange(month).end)
      .filter((b) => b.type === "CASH")
      .reduce((sum, b) => sum + b.balancePaise, 0),
  };
}

export interface CardSummary {
  spending_paise: number;
  bill_payments_paise: number;
  /** What you owe across cards at month end. */
  outstanding_paise: number;
}

export function cardSummary(store: Store, month: string): CardSummary {
  const { start, end } = bounds(month);
  const paid = store.db.get<{ total: number }>(sql`
    SELECT coalesce(sum(t.amount_paise), 0) AS total
      FROM transactions t
      JOIN accounts d ON d.id = t.to_account_id
     WHERE ${counted(start, end)} AND t.type = 'TRANSFER' AND d.type = 'CREDIT_CARD'
  `);
  const cards = balances(store, monthRange(month).end).filter((b) => b.type === "CREDIT_CARD");
  return {
    spending_paise: spendByAccount(store, start, end)
      .filter((r) => r.type === "CREDIT_CARD")
      .reduce((sum, r) => sum + Number(r.amount), 0),
    bill_payments_paise: Number(paid?.total ?? 0),
    outstanding_paise: cards.reduce((sum, c) => sum + (c.balancePaise < 0 ? -c.balancePaise : 0), 0),
  };
}
