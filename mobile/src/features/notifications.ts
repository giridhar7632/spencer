/**
 * Hands the reminder plan (features/reminders.ts) to the OS, and opens the right screen when a
 * notification is tapped. Local notifications only: nothing goes through a server.
 */
import * as Notifications from "expo-notifications";
import { AndroidImportance } from "expo-notifications";
import { router } from "expo-router";
import { addDatabaseChangeListener } from "expo-sqlite";
import { useEffect } from "react";
import { AppState, Platform } from "react-native";
import { store } from "@/db/client";
import { loadReminderSettings, planReminders } from "@/features/reminders";

const CHANNEL = "reminders";
const ASKED = "reminders.permissionAsked";

// Shown even while the app is open, without sound (they are gentle nudges).
Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: false, shouldSetBadge: false }),
});

async function ensureChannel(): Promise<void> {
  if (Platform.OS !== "android") return;
  await Notifications.setNotificationChannelAsync(CHANNEL, {
    name: "Reminders and summaries",
    importance: AndroidImportance.DEFAULT,
  });
}

export async function notificationsAllowed(): Promise<boolean> {
  return (await Notifications.getPermissionsAsync()).granted;
}

/** Ask the OS (it shows its own prompt once; after that only Settings can change it). */
export async function askForNotifications(): Promise<boolean> {
  await ensureChannel(); // Android 13+ shows the prompt only once a channel exists
  store.setSetting(ASKED, true);
  const result = await Notifications.requestPermissionsAsync();
  if (result.granted) await syncReminders();
  return result.granted;
}

/** After onboarding: the one time Spencer asks without the user tapping a switch. */
export async function askAfterOnboarding(): Promise<void> {
  if (store.getSetting<boolean>(ASKED)) return;
  if (loadReminderSettings(store).monthly) await askForNotifications();
}

let queue: Promise<void> = Promise.resolve();

/**
 * Replace everything scheduled with the current plan. Runs one at a time; cheap enough to call
 * on every start, foreground and settings change.
 */
export function syncReminders(): Promise<void> {
  queue = queue.then(run, run);
  return queue;
}

async function run(): Promise<void> {
  try {
    if (!(await notificationsAllowed())) return;
    await ensureChannel();
    const plan = planReminders(store, new Date(), loadReminderSettings(store));
    await Notifications.cancelAllScheduledNotificationsAsync(); // Spencer schedules nothing else
    for (const p of plan) {
      await Notifications.scheduleNotificationAsync({
        identifier: p.id,
        content: { title: p.title, body: p.body, data: { url: p.url } },
        trigger:
          p.trigger.kind === "date"
            ? { type: Notifications.SchedulableTriggerInputTypes.DATE, date: p.trigger.at, channelId: CHANNEL }
            : { type: Notifications.SchedulableTriggerInputTypes.DAILY, hour: p.trigger.hour, minute: p.trigger.minute, channelId: CHANNEL },
      });
    }
  } catch {
    // A reminder that can't be scheduled must never break the app; the next sync tries again.
  }
}

let started = false;

/** Call once from the root layout, after migrations: keeps the schedule current. */
export function startReminders(): void {
  if (started) return;
  started = true;
  void syncReminders();
  AppState.addEventListener("change", (s) => {
    if (s === "active") void syncReminders();
  });
  let timer: ReturnType<typeof setTimeout> | null = null;
  addDatabaseChangeListener(({ tableName }) => {
    if (tableName !== "recurring_transactions") return;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void syncReminders(), 1_000);
  });
}

/** Root layout hook: a tapped notification opens its screen (also when it launched the app). */
export function useNotificationTaps(ready: boolean): void {
  useEffect(() => {
    if (!ready) return;
    const open = (n: Notifications.Notification) => {
      const url = n.request.content.data?.url;
      if (typeof url === "string" && url.startsWith("/")) {
        router.push(url as never);
        Notifications.clearLastNotificationResponse();
      }
    };
    // Launched by a tap: let the start screen's redirect (home or onboarding) happen first,
    // then open the notification's screen on top of it.
    const last = Notifications.getLastNotificationResponse();
    const timer = last?.notification ? setTimeout(() => open(last.notification), 300) : null;
    const sub = Notifications.addNotificationResponseReceivedListener((r) => open(r.notification));
    return () => {
      if (timer) clearTimeout(timer);
      sub.remove();
    };
  }, [ready]);
}
