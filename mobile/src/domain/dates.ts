/** Calendar dates are "YYYY-MM-DD" strings in the user's local time. Money moves on local days. */

export function localDate(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate(); // month is 1-based here
}

function iso(year: number, month: number, day: number): string {
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

/**
 * The next date on or after `fromIso` for a monthly rule anchored to `dayOfMonth`.
 * Short months clamp to their last day (31 -> 28 Feb), and the anchor is kept, so the rule
 * returns to the 31st in March instead of drifting.
 */
export function nextMonthlyOn(dayOfMonth: number, fromIso: string): string {
  if (!Number.isInteger(dayOfMonth) || dayOfMonth < 1 || dayOfMonth > 31) {
    throw new RangeError("dayOfMonth must be 1-31");
  }
  const [y, m, d] = fromIso.split("-").map(Number) as [number, number, number];
  const thisMonth = Math.min(dayOfMonth, daysInMonth(y, m));
  if (thisMonth >= d) return iso(y, m, thisMonth);
  const [ny, nm] = m === 12 ? [y + 1, 1] : [y, m + 1];
  return iso(ny, nm, Math.min(dayOfMonth, daysInMonth(ny, nm)));
}

function parts(isoDate: string): [number, number, number] {
  return isoDate.split("-").map(Number) as [number, number, number];
}

/** "2026-08-31" + 1 -> "2026-09-01". Works on calendar dates, so DST never shifts a day. */
export function addDays(isoDate: string, days: number): string {
  const [y, m, d] = parts(isoDate);
  const next = new Date(Date.UTC(y, m - 1, d + days));
  return iso(next.getUTCFullYear(), next.getUTCMonth() + 1, next.getUTCDate());
}

/** "2026-08-17" -> "2026-08" */
export function monthOf(isoDate: string): string {
  return isoDate.slice(0, 7);
}

/** "2026-08" -> first and last day of that month. */
export function monthRange(month: string): { start: string; end: string } {
  const [y, m] = month.split("-").map(Number) as [number, number];
  return { start: iso(y, m, 1), end: iso(y, m, daysInMonth(y, m)) };
}

/** "2026-08" + 1 -> "2026-09" */
export function addMonths(month: string, delta: number): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  const index = y * 12 + (m - 1) + delta;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

/** "Today", "Yesterday", or "Mon, 14 Aug" (with the year when it is not this year). */
export function dayLabel(isoDate: string, today: string): string {
  if (isoDate === today) return "Today";
  if (isoDate === addDays(today, -1)) return "Yesterday";
  const [y, m, d] = parts(isoDate);
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  const year = y === parts(today)[0] ? "" : ` ${y}`;
  return `${weekday}, ${d} ${MONTHS[m - 1]}${year}`;
}

/** "2026-08" -> "August 2026" */
export function monthLabel(month: string): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  return `${MONTH_NAMES[m - 1]} ${y}`;
}

/** "2026-08" -> "August" */
export function monthName(month: string): string {
  return MONTH_NAMES[Number(month.slice(5, 7)) - 1]!;
}

/** 0 = Sunday ... 6 = Saturday */
export function weekdayOf(isoDate: string): number {
  const [y, m, d] = parts(isoDate);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

const WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** "2026-08-14" -> "Friday, 14 August 2026" (for screen readers). */
export function longDateLabel(isoDate: string): string {
  const [y, m, d] = parts(isoDate);
  return `${WEEKDAY_NAMES[weekdayOf(isoDate)]}, ${d} ${MONTH_NAMES[m - 1]} ${y}`;
}

/**
 * The days of a month laid out in weeks starting on Sunday, with null for the blank cells
 * before the 1st and after the last day.
 */
export function calendarWeeks(month: string): (string | null)[][] {
  const { start, end } = monthRange(month);
  const days = Number(end.slice(8, 10));
  const cells: (string | null)[] = Array.from({ length: weekdayOf(start) }, () => null);
  for (let d = 1; d <= days; d++) cells.push(`${month}-${String(d).padStart(2, "0")}`);
  while (cells.length % 7) cells.push(null);
  const weeks: (string | null)[][] = [];
  for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
  return weeks;
}
