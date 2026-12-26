/**
 * Money is integer paise everywhere. Floats never touch an amount.
 * Mirrors backend/app/core/money.py so the phone and the server print the same text.
 */

/** 1 billion rupees; the same ceiling the server enforces per transaction. */
export const MAX_AMOUNT_PAISE = 100_000_000_000;

function indianGrouping(rupees: bigint): string {
  const digits = rupees.toString();
  if (digits.length <= 3) return digits;
  let head = digits.slice(0, -3);
  const groups: string[] = [];
  while (head.length > 2) {
    groups.unshift(head.slice(-2));
    head = head.slice(0, -2);
  }
  if (head) groups.unshift(head);
  return [...groups, digits.slice(-3)].join(",");
}

/** 45000 -> "₹450", 107450 -> "₹1,074.50", 10000000 -> "₹1,00,000", -50000 -> "-₹500". */
export function formatInr(paise: number): string {
  const value = BigInt(Math.trunc(paise));
  const negative = value < 0n;
  const abs = negative ? -value : value;
  const rupees = abs / 100n;
  const rest = abs % 100n;
  const fraction = rest === 0n ? "" : `.${rest.toString().padStart(2, "0")}`;
  return `${negative ? "-" : ""}₹${indianGrouping(rupees)}${fraction}`;
}

/** Basis points as a percentage with at most one decimal: 8703 -> "87%", 9375 -> "93.8%". */
export function formatBps(bps: number): string {
  const sign = bps < 0 ? "-" : "";
  const tenths = Math.floor((Math.abs(bps) + 5) / 10);
  const whole = Math.floor(tenths / 10);
  const decimal = tenths % 10;
  return decimal === 0 ? `${sign}${whole}%` : `${sign}${whole}.${decimal}%`;
}

const AMOUNT_INPUT = /^(?:₹\s*)?(\d[\d,]*)(?:\.(\d{0,2}))?$/;

/**
 * What the user typed into an amount field -> paise, or null if it is not a usable amount.
 * Accepts "450", "1,515.50", "₹1,00,000", "12." while typing. Rejects zero, negatives,
 * more than two decimals and anything above the per-transaction ceiling.
 */
export function parseAmountInput(text: string): number | null {
  const match = AMOUNT_INPUT.exec(text.trim());
  if (!match) return null;
  const rupees = match[1]!.replace(/,/g, "");
  if (!/^\d+$/.test(rupees) || rupees.length > 12) return null;
  const fraction = (match[2] ?? "").padEnd(2, "0");
  const paise = Number(rupees) * 100 + Number(fraction);
  if (!Number.isSafeInteger(paise) || paise <= 0 || paise > MAX_AMOUNT_PAISE) return null;
  return paise;
}

/** paise -> the plain text shown in an editable field ("1515.5" style, no symbol, no commas). */
export function amountInputText(paise: number | null | undefined): string {
  if (paise == null) return "";
  const rupees = Math.floor(paise / 100);
  const rest = paise % 100;
  if (rest === 0) return String(rupees);
  return `${rupees}.${String(rest).padStart(2, "0").replace(/0$/, "")}`;
}

// ---- amount keypad ---------------------------------------------------------------------------

export type KeypadKey = "0" | "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "." | "back";

/** Rupee digits the keypad accepts before the decimal point (up to ₹99,99,99,999). */
const MAX_RUPEE_DIGITS = 9;

/**
 * The amount text after one keypad press. Keeps the text something `parseAmountInput` can
 * read: no leading zeros, one decimal point, at most two decimals, at most nine rupee digits.
 * A press that would break a rule leaves the text unchanged.
 */
export function pressKey(text: string, key: KeypadKey): string {
  if (key === "back") return text.slice(0, -1);
  const [whole, fraction] = text.split(".") as [string, string | undefined];
  if (key === ".") {
    if (fraction !== undefined) return text;
    return `${whole || "0"}.`;
  }
  if (fraction !== undefined) return fraction.length >= 2 ? text : text + key;
  if (whole === "0") return key; // "0" then "5" -> "5"
  if (whole.length >= MAX_RUPEE_DIGITS) return text;
  return text + key;
}

/** Keypad text as the user sees it while typing: "" -> "₹0", "12345.5" -> "₹12,345.5". */
export function formatTypedAmount(text: string): string {
  if (!text) return "₹0";
  const [whole, fraction] = text.split(".") as [string, string | undefined];
  const grouped = indianGrouping(BigInt(whole || "0"));
  return `₹${grouped}${fraction === undefined ? "" : `.${fraction}`}`;
}

