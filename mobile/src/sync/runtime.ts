/**
 * When the engine runs, and what the UI sees of it (plan section 3).
 *
 * Triggers: app start, coming back online, app to the foreground, local writes (debounced 2 s),
 * every 15 minutes while open, and a retry after a failure (the engine's backoff). Only one run
 * at a time; a trigger during a run schedules one more run right after it.
 */
import NetInfo from "@react-native-community/netinfo";
import { addDatabaseChangeListener } from "expo-sqlite";
import { useSyncExternalStore } from "react";
import { AppState } from "react-native";
import { store } from "@/db/client";
import { processVoiceDrafts, type ProcessResult } from "@/features/voice";
import { createDirectVoiceApi } from "@/features/voice-direct";
import {
  createAccountApi,
  createReportsApi,
  createSupabaseAccountApi,
  createSupabaseSyncApi,
  createSyncApi,
  createVoiceApi,
  type MonthlyReportOut,
} from "./api";
import { SyncEngine, type SyncStatus } from "./engine";
import { getMeta, pendingCount, setMeta, wipeAll } from "./local";
import {
  apiUrl,
  authConfigured,
  authPort,
  backend,
  currentEmail,
  llmUrl,
  signOutSession,
  supabaseKey,
  supabaseUrl,
} from "./session";

export interface SyncState {
  /** Signed in and bound to this phone's data. */
  signedIn: boolean;
  email: string | null;
  running: boolean;
  last: SyncStatus | null;
  lastSyncAt: string | null;
  message: string | null;
}

// Nothing here may touch the database when this file loads: Expo Router loads every screen
// (and so this module) before the root layout has run the migrations, and on a fresh install
// the tables don't exist yet. startSync fills in the stored values.
let state: SyncState = {
  signedIn: false, // set by startSync once the stored session has been read
  email: null,
  running: false,
  last: null,
  lastSyncAt: null,
  message: null,
};
const listeners = new Set<() => void>();

function update(patch: Partial<SyncState>): void {
  state = { ...state, ...patch };
  for (const l of listeners) l();
}

export function useSyncState(): SyncState {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
  );
}

// EXPO_PUBLIC_BACKEND picks who answers: Supabase's database functions (default) or the
// Python server. The engine, the voice queue and the screens are the same either way.
const direct = backend === "supabase";
const api = direct ? createSupabaseSyncApi(supabaseUrl, supabaseKey) : createSyncApi(apiUrl || "http://localhost");
const voiceApi = direct ? createDirectVoiceApi(store, llmUrl) : createVoiceApi(apiUrl || "http://localhost");
const engine = new SyncEngine(store, api, authPort);

const DEBOUNCE_MS = 2_000;
const PERIOD_MS = 15 * 60_000;
let running = false;
let again = false;
let timer: ReturnType<typeof setTimeout> | null = null;

/** Run now (or right after the current run). */
export async function syncNow(): Promise<void> {
  if (!state.signedIn) return;
  if (running) {
    again = true;
    return;
  }
  running = true;
  if (timer) clearTimeout(timer);
  timer = null;
  update({ running: true });
  try {
    const report = await engine.run();
    const patch: Partial<SyncState> = { last: report.status, message: report.message ?? null };
    if (report.status === "synced") patch.lastSyncAt = getMeta(store, "last_sync_at");
    update(patch);
    if (report.retryInMs) schedule(report.retryInMs);
    else schedule(PERIOD_MS);
  } finally {
    running = false;
    update({ running: false });
  }
  if (again) {
    again = false;
    void syncNow();
  }
}

function schedule(ms: number): void {
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => void syncNow(), ms);
}

let started = false;

/** Call once from the root layout, after migrations. */
export function startSync(): void {
  if (started) return;
  started = true;
  update({ email: getMeta(store, "bound_email"), lastSyncAt: getMeta(store, "last_sync_at") });
  engine.recover();
  let online = true;
  NetInfo.addEventListener((net) => {
    const now = Boolean(net.isConnected && net.isInternetReachable !== false);
    if (now && !online) {
      engine.resetBackoff();
      void syncNow();
      void readVoiceNotes();
    }
    online = now;
  });
  AppState.addEventListener("change", (s) => {
    if (s === "active") {
      void syncNow();
      void readVoiceNotes();
    }
  });
  addDatabaseChangeListener(({ tableName }) => {
    if (tableName === "outbox" && state.signedIn && !running) schedule(DEBOUNCE_MS);
  });
  void (async () => {
    const token = await authPort.token();
    update({ signedIn: Boolean(token && getMeta(store, "bound_user_id")) });
    void syncNow();
    void readVoiceNotes();
  })();
}

// ---- voice notes ---------------------------------------------------------------------------

const VOICE_RETRY_MS = 60_000;
let voiceTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * Read queued voice notes now. Called after a note is saved and on the same triggers as sync
 * (start, reconnect, foreground). A busy server gets one more try a minute later.
 */
export async function readVoiceNotes(): Promise<ProcessResult> {
  if (!state.signedIn) return { read: 0, stopped: "signed-out" };
  if (voiceTimer) clearTimeout(voiceTimer);
  voiceTimer = null;
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata";
  const result = await processVoiceDrafts(store, { api: voiceApi, token: () => authPort.token(), timezone });
  if (result.stopped === "unavailable") voiceTimer = setTimeout(() => void readVoiceNotes(), VOICE_RETRY_MS);
  return result;
}

// ---- server reports ------------------------------------------------------------------------

const reportsApi = createReportsApi(apiUrl || "http://localhost");

/**
 * The server's report for a month, or null when it can't be trusted to match this phone: not
 * signed in, offline, or local changes not pushed yet (the server would miss them). Callers
 * show the phone's own report meanwhile; the two use the same rules and fixtures.
 */
export async function serverReport(month: string): Promise<MonthlyReportOut | null> {
  // Direct Supabase mode has no report endpoint; the phone's own report is the report.
  if (direct || !state.signedIn || pendingCount(store) > 0) return null;
  const net = await NetInfo.fetch();
  if (!net.isConnected || net.isInternetReachable === false) return null;
  const token = await authPort.token();
  if (!token) return null;
  try {
    return await reportsApi.monthly(token, month);
  } catch {
    return null;
  }
}

// ---- account actions -----------------------------------------------------------------------

export { authConfigured };

/**
 * After the code is verified: link this phone's data to the account, then sync. A phone already
 * holding another account's data must remove it first, or the two would mix.
 */
export async function bindAccount(): Promise<string | null> {
  const token = await authPort.token();
  if (!token) return "Sign-in didn't finish. Try again.";
  try {
    const me = await api.me(token);
    const bound = getMeta(store, "bound_user_id");
    if (bound && bound !== me.id) {
      await signOutSession();
      return "This phone has data from another account. Sign out with “Remove data from this phone” first.";
    }
    setMeta(store, "bound_user_id", me.id);
    const email = me.email ?? (await currentEmail());
    setMeta(store, "bound_email", email);
    update({ signedIn: true, email });
    void syncNow();
    void readVoiceNotes();
    return null;
  } catch {
    await signOutSession();
    return "Couldn't reach Spencer's server. Check your connection and try again.";
  }
}

/** Keep everything on the phone; unsynced changes wait for the same account to sign in again. */
export async function signOutKeep(): Promise<void> {
  await signOutSession();
  update({ signedIn: false, last: null, message: null });
}

const accountApi = direct ? createSupabaseAccountApi(supabaseUrl, supabaseKey) : createAccountApi(apiUrl || "http://localhost");

/**
 * Delete the account on the server, then everything on this phone. Returns a message when it
 * couldn't be done (offline, sign-in expired); nothing is removed locally in that case.
 */
export async function deleteAccount(): Promise<string | null> {
  const token = await authPort.token();
  if (!token) return "Sign in again first, then delete your account.";
  try {
    await accountApi.deleteMe(token);
  } catch {
    return "Couldn't reach Spencer's server. Check your connection and try again.";
  }
  await signOutRemove();
  return null;
}

/** Delete this phone's copy of everything (the server keeps its copy). */
export async function signOutRemove(): Promise<void> {
  await signOutSession();
  wipeAll(store);
  update({ signedIn: false, email: null, last: null, lastSyncAt: null, message: null });
}

export function unsyncedCount(): number {
  return pendingCount(store);
}
