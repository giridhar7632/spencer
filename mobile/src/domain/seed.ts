/** What onboarding suggests. Icon names refer to components in src/ui/icons.tsx and match the
 * server's seed (backend/app/modules/categories/seed.py), so both sides store the same value. */

import type { AccountType } from "./inference";

/** Category icon-box colours. Each category's icon sits on a solid tile of one of these, with
 * the dark `CATEGORY_INK` icon on top (at least 5.8:1 contrast on every colour). */
export const CATEGORY_COLORS = {
  yellow: "#f7cd63",
  pink: "#fc87c6",
  blue: "#a3c7fe",
  green: "#b8eb6c",
  orange: "#ff8d4d",
  cyan: "#aae8e7",
  red: "#ff7979",
} as const;
export const CATEGORY_INK = "#1F2937";
const PALETTE_ORDER = Object.values(CATEGORY_COLORS);

/** The colour for the n-th custom category, cycling through the palette. */
export function categoryColorAt(index: number): string {
  return PALETTE_ORDER[((index % PALETTE_ORDER.length) + PALETTE_ORDER.length) % PALETTE_ORDER.length]!;
}

export interface SeedCategory {
  name: string;
  kind: "EXPENSE" | "INVESTMENT";
  icon: string;
  color: string;
  /** Inactive categories stay valid for history but are hidden when adding new expenses. */
  isActive: boolean;
}

export const DEFAULT_CATEGORIES: readonly SeedCategory[] = [
  { name: "Food", kind: "EXPENSE", icon: "MugIcon", color: CATEGORY_COLORS.orange, isActive: true },
  { name: "Transport", kind: "EXPENSE", icon: "CompassIcon", color: CATEGORY_COLORS.blue, isActive: true },
  { name: "Shopping", kind: "EXPENSE", icon: "BasketIcon", color: CATEGORY_COLORS.pink, isActive: true },
  { name: "Bills & Utilities", kind: "EXPENSE", icon: "LightningIcon", color: CATEGORY_COLORS.yellow, isActive: true },
  { name: "Health & Wellness", kind: "EXPENSE", icon: "ActivityIcon", color: CATEGORY_COLORS.red, isActive: true },
  { name: "Education", kind: "EXPENSE", icon: "BookIcon", color: CATEGORY_COLORS.cyan, isActive: true },
  { name: "Entertainment", kind: "EXPENSE", icon: "JoystickIcon", color: CATEGORY_COLORS.green, isActive: true },
  { name: "Travel", kind: "EXPENSE", icon: "LocationIcon", color: CATEGORY_COLORS.blue, isActive: true },
  { name: "Mom Home Loan", kind: "EXPENSE", icon: "HomeIcon", color: CATEGORY_COLORS.yellow, isActive: true },
  { name: "Dad Hospital", kind: "EXPENSE", icon: "HeartIcon", color: CATEGORY_COLORS.red, isActive: true },
  { name: "Investment", kind: "INVESTMENT", icon: "TrendUpIcon", color: CATEGORY_COLORS.green, isActive: true },
  { name: "Flat", kind: "EXPENSE", icon: "FolderIcon", color: CATEGORY_COLORS.cyan, isActive: false },
  { name: "Home", kind: "EXPENSE", icon: "LampIcon", color: CATEGORY_COLORS.orange, isActive: false },
];

export interface AccountSuggestion {
  role: "bank" | "card" | "cash" | "investments";
  type: AccountType;
  name: string;
  /** What the opening balance means for this account, shown as the field label. */
  balanceLabel: string;
}

export const ACCOUNT_SUGGESTIONS: readonly AccountSuggestion[] = [
  { role: "bank", type: "BANK", name: "Bank account", balanceLabel: "Current balance" },
  { role: "card", type: "CREDIT_CARD", name: "Credit card", balanceLabel: "Amount owed now" },
  { role: "cash", type: "CASH", name: "Cash wallet", balanceLabel: "Cash in hand" },
  { role: "investments", type: "INVESTMENT", name: "Investments", balanceLabel: "Current value" },
];
