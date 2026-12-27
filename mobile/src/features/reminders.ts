/**
 * Local notifications (plan section 16, all on the phone: no server, no push service).
 *
 *   Monthly summary   09:00 on the 1st: "Your August summary" -> opens August's report.
 *                     On by default. The next three are kept scheduled, so it still arrives
 *                     if the app isn't opened for a while.
 *   Payments to review  09:00 on the day a "needs approval" regular payment is due -> To review.
 *   Daily reminder    at a time you pick, off by default -> opens Add expense.
 *
 * Pure planning here (tested in Jest); features/notifications.ts hands the plan to the OS.
 * A scheduled notification's text is fixed when it is scheduled, so the monthly one names the
 * month but not its totals (the month hasn't ended yet); the report shows them.
 */
import { addMonths, monthName, monthOf } from "@/domain/dates";
import { formatInr } from "@/domain/money";
import type { Store } from "@/repositories";

export interface ReminderSettings {
  monthly: boolean;
  approvals: boolean;
  daily: boolean;
  /** "HH:MM", 24-hour, local time. */
  dailyTime: string;
}

export const DEFAULT_REMINDERS: ReminderSettings = { monthly: true, approvals: true, daily: false, dailyTime: "21:00" };

const SETTING = "reminders";
const MONTHS_AHEAD = 3;
const MAX_APPROVAL_DAYS = 10;
export const MORNING = { hour: 9, minute: 0 };

export function loadReminderSettings(store: Store): ReminderSettings {
  return { ...DEFAULT_REMINDERS, ...(store.getSetting<Partial<ReminderSettings>>(SETTING) ?? {}) };
}

export function saveReminderSettings(store: Store, patch: Partial<ReminderSettings>): ReminderSettings {
  const next = { ...loadReminderSettings(store), ...patch };
  store.setSetting(SETTING, next);
  return next;
}

export type ReminderTrigger = { kind: "date"; at: Date } | { kind: "daily"; hour: number; minute: number };

export interface PlannedReminder {
  id: string;
  title: string;
  body: string;
  /** Where a tap goes (an Expo Router path). */
  url: string;
  trigger: ReminderTrigger;
}

/** Local time on a "YYYY-MM-DD" day. */
function localAt(day: string, hour: number, minute: number): Date {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  return new Date(y, m - 1, d, hour, minute, 0, 0);
}

export function parseTime(hhmm: string): { hour: number; minute: number } {
  const match = /^(\d{1,2}):(\d{2})$/.exec(hhmm);
  const hour = match ? Number(match[1]) : 21;
  const minute = match ? Number(match[2]) : 0;
  return hour < 24 && minute < 60 ? { hour, minute } : { hour: 21, minute: 0 };
}

/** "21:00" -> "9:00 PM" */
export function timeLabel(hhmm: string): string {
  const { hour, minute } = parseTime(hhmm);
  const h12 = hour % 12 || 12;
  return `${h12}:${String(minute).padStart(2, "0")} ${hour < 12 ? "AM" : "PM"}`;
}

/** Every half hour from 6 AM to 11:30 PM, for the time picker. */
export const DAILY_TIMES: readonly string[] = Array.from({ length: 36 }, (_, i) => {
  const minutes = 6 * 60 + i * 30;
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
});

/** What should be scheduled right now. Only future times; the OS keeps them across restarts. */
export function planReminders(store: Store, now: Date, settings: ReminderSettings): PlannedReminder[] {
  const plan: PlannedReminder[] = [];
  const today = isoDay(now);

  if (settings.monthly) {
    for (let k = 0; k < MONTHS_AHEAD; k++) {
      const month = addMonths(monthOf(today), k); // the month being summed up
      const at = localAt(`${addMonths(month, 1)}-01`, MORNING.hour, MORNING.minute);
      if (at <= now) continue;
      const name = monthName(month);
      plan.push({
        id: `monthly:${month}`,
        title: `Your ${name} summary`,
        body: `See where your money went in ${name} and what stood out.`,
        url: `/report?month=${month}`,
        trigger: { kind: "date", at },
      });
    }
  }

  if (settings.approvals) {
    const due = new Map<string, { description: string; amountPaise: number }[]>();
    for (const r of store.recurring()) {
      if (!r.isActive || r.approvalMode !== "REQUIRE_APPROVAL" || (r.endOn && r.nextOccurrenceOn > r.endOn)) continue;
      due.set(r.nextOccurrenceOn, [...(due.get(r.nextOccurrenceOn) ?? []), { description: r.description, amountPaise: r.amountPaise }]);
    }
    const days = [...due.keys()].sort().filter((d) => localAt(d, MORNING.hour, MORNING.minute) > now);
    for (const day of days.slice(0, MAX_APPROVAL_DAYS)) {
      const items = due.get(day)!;
      const [first] = items;
      plan.push({
        id: `approval:${day}`,
        title: items.length === 1 ? `${first!.description} is due today` : `${items.length} regular payments are due today`,
        body:
          items.length === 1
            ? `${formatInr(first!.amountPaise)}. Tap to approve or skip it.`
            : `${items.map((i) => i.description).join(", ")}. Tap to review them.`,
        url: "/review",
        trigger: { kind: "date", at: localAt(day, MORNING.hour, MORNING.minute) },
      });
    }
  }

  if (settings.daily) {
    plan.push({
      id: "daily",
      title: "Anything to add today?",
      body: "A few seconds now keeps this month's numbers right.",
      url: "/add",
      trigger: { kind: "daily", ...parseTime(settings.dailyTime) },
    });
  }
  return plan;
}

function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
