/**
 * What every number means. Mirrors backend/app/modules/analytics/definitions.py; both run the
 * golden fixtures in shared/fixtures/analytics.
 *
 * Counted: POSTED, not deleted, grouped by the local calendar date `occurred_on`.
 *   income          sum of INCOME
 *   expenses        sum of EXPENSE - sum of REFUND   (a refund counts in the month it happens)
 *   investments     sum of INVESTMENT                (not spending; counted as saved)
 *   savings         income - expenses
 *   savings rate    savings / income                 (null when income is 0)
 *   net cash flow   income - expenses - investments
 * TRANSFERs (ATM withdrawals, card bill payments) are never income or spending.
 * Ratios are integer basis points rounded half away from zero.
 */

export const UNKNOWN_PAYMENT_METHOD = "UNKNOWN";

/** numerator / denominator in basis points, rounded half away from zero. null when / 0. */
export function ratioBps(numerator: number, denominator: number): number | null {
  if (denominator === 0) return null;
  const n = BigInt(Math.abs(numerator)) * 10_000n;
  const d = BigInt(Math.abs(denominator));
  let quotient = n / d;
  if ((n % d) * 2n >= d) quotient += 1n;
  const negative = numerator < 0 !== denominator < 0;
  const value = Number(quotient);
  return negative && value ? -value : value;
}

/** Share of spending. Undefined when there is no positive spending to share. */
export function shareBps(part: number, total: number): number | null {
  return total > 0 ? ratioBps(part, total) : null;
}

export interface MonthFigures {
  income: number;
  expenseGross: number;
  refunds: number;
  investments: number;
}

export const EMPTY_FIGURES: MonthFigures = { income: 0, expenseGross: 0, refunds: 0, investments: 0 };

export interface Summary {
  income_paise: number;
  expenses_paise: number;
  expense_gross_paise: number;
  refunds_paise: number;
  investments_paise: number;
  savings_paise: number;
  savings_rate_bps: number | null;
  net_cash_flow_paise: number;
}

/** The derived figures, with the same field names as the server's SummaryOut. */
export function summarize(f: MonthFigures): Summary {
  const expenses = f.expenseGross - f.refunds;
  const savings = f.income - expenses;
  return {
    income_paise: f.income,
    expenses_paise: expenses,
    expense_gross_paise: f.expenseGross,
    refunds_paise: f.refunds,
    investments_paise: f.investments,
    savings_paise: savings,
    savings_rate_bps: ratioBps(savings, f.income),
    net_cash_flow_paise: f.income - expenses - f.investments,
  };
}

/** Sort spending lists like the server: by amount (largest first), then name. */
export function byAmountThenName<T extends { amountPaise: number; name: string }>(a: T, b: T): number {
  if (a.amountPaise !== b.amountPaise) return b.amountPaise - a.amountPaise;
  const x = a.name.toLowerCase();
  const y = b.name.toLowerCase();
  return x < y ? -1 : x > y ? 1 : 0;
}
