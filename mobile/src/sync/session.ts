/**
 * Supabase email sign-in and the encrypted session store (plan section 10).
 *
 * A Supabase session can be larger than SecureStore reliably holds, so the session is encrypted
 * with AES-GCM (expo-crypto) under a random 256-bit key kept in SecureStore, and only the
 * ciphertext goes to the SQLite key-value store. The key never leaves the Keychain / Keystore and
 * is not restored onto another device from a backup.
 *
 * Configure with EXPO_PUBLIC_SUPABASE_URL and EXPO_PUBLIC_SUPABASE_PUBLISHABLE_KEY. Both are
 * public by design; the server checks every token itself.
 */
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { AESEncryptionKey, AESSealedData, aesDecryptAsync, aesEncryptAsync } from "expo-crypto";
import * as SecureStore from "expo-secure-store";
import { AsyncStorage as KeyValue } from "expo-sqlite/kv-store";
import { AppState } from "react-native";
import type { AuthPort } from "./engine";

const KEY_NAME = "spencer.session-key";
const SECURE = { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY };

// ---- utf-8 <-> bytes (no TextEncoder dependency) -------------------------------------------

function utf8Encode(text: string): Uint8Array {
  const bytes: number[] = [];
  for (const char of text) {
    const c = char.codePointAt(0)!;
    if (c < 0x80) bytes.push(c);
    else if (c < 0x800) bytes.push(0xc0 | (c >> 6), 0x80 | (c & 63));
    else if (c < 0x10000) bytes.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    else bytes.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
  }
  return Uint8Array.from(bytes);
}

function utf8Decode(bytes: Uint8Array): string {
  let out = "";
  let i = 0;
  const next = () => bytes[i++]! & 63;
  while (i < bytes.length) {
    const b = bytes[i++]!;
    if (b < 0x80) out += String.fromCodePoint(b);
    else if (b < 0xe0) out += String.fromCodePoint(((b & 31) << 6) | next());
    else if (b < 0xf0) out += String.fromCodePoint(((b & 15) << 12) | (next() << 6) | next());
    else out += String.fromCodePoint(((b & 7) << 18) | (next() << 12) | (next() << 6) | next());
  }
  return out;
}

// ---- encrypted storage ---------------------------------------------------------------------

async function sessionKey(): Promise<AESEncryptionKey> {
  const stored = await SecureStore.getItemAsync(KEY_NAME, SECURE);
  if (stored) return AESEncryptionKey.import(stored, "hex");
  const key = await AESEncryptionKey.generate(256);
  await SecureStore.setItemAsync(KEY_NAME, await key.encoded("hex"), SECURE);
  return key;
}

/** The storage adapter Supabase persists its session through. */
export const encryptedStorage = {
  async getItem(name: string): Promise<string | null> {
    const sealed = await KeyValue.getItemAsync(name);
    if (!sealed) return null;
    try {
      const plain = await aesDecryptAsync(AESSealedData.fromCombined(sealed), await sessionKey(), { output: "bytes" });
      return utf8Decode(plain as Uint8Array);
    } catch {
      // The key is gone (app reinstalled, restored to a new phone): the session can't be read.
      await KeyValue.removeItemAsync(name);
      return null;
    }
  },
  async setItem(name: string, value: string): Promise<void> {
    const sealed = await aesEncryptAsync(utf8Encode(value), await sessionKey());
    await KeyValue.setItemAsync(name, (await sealed.combined("base64")) as string);
  },
  async removeItem(name: string): Promise<void> {
    await KeyValue.removeItemAsync(name);
  },
};

// ---- Supabase ------------------------------------------------------------------------------

const url = process.env.EXPO_PUBLIC_SUPABASE_URL;
const publishableKey = process.env.EXPO_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
export const apiUrl = process.env.EXPO_PUBLIC_API_URL ?? "";
export const supabaseUrl = url ?? "";
export const supabaseKey = publishableKey ?? "";
/** The LLM function (e.g. on Vercel) for voice notes in direct Supabase mode. */
export const llmUrl = process.env.EXPO_PUBLIC_LLM_URL ?? "";

/**
 * Where sync goes. "supabase" (the default): straight to Supabase's database functions
 * (mobile/supabase/schema.sql), no server to run. "server": the Python API at EXPO_PUBLIC_API_URL.
 */
export const backend: "supabase" | "server" = process.env.EXPO_PUBLIC_BACKEND === "server" ? "server" : "supabase";

/** null when this build has no Supabase (or, in server mode, API) settings; sign-in explains that. */
export const supabase: SupabaseClient | null =
  url && publishableKey && (backend === "supabase" || apiUrl)
    ? createClient(url, publishableKey, {
        auth: { storage: encryptedStorage, autoRefreshToken: true, persistSession: true, detectSessionInUrl: false },
      })
    : null;

export const authConfigured = supabase !== null;

if (supabase) {
  // Refresh only while the app is in the foreground (Supabase's recommendation for mobile).
  AppState.addEventListener("change", (state) => {
    if (state === "active") void supabase.auth.startAutoRefresh();
    else void supabase.auth.stopAutoRefresh();
  });
}

export const authPort: AuthPort = {
  async token() {
    if (!supabase) return null;
    const { data } = await supabase.auth.getSession();
    return data.session?.access_token ?? null;
  },
  async refresh() {
    if (!supabase) return null;
    const { data, error } = await supabase.auth.refreshSession();
    return error ? null : (data.session?.access_token ?? null);
  },
};

export async function sendCode(email: string): Promise<string | null> {
  if (!supabase) return "Sign-in isn't set up in this build.";
  const { error } = await supabase.auth.signInWithOtp({ email, options: { shouldCreateUser: true } });
  return error ? friendly(error.message) : null;
}

export async function verifyCode(email: string, code: string): Promise<string | null> {
  if (!supabase) return "Sign-in isn't set up in this build.";
  const { error } = await supabase.auth.verifyOtp({ email, token: code, type: "email" });
  return error ? friendly(error.message) : null;
}

export async function signOutSession(): Promise<void> {
  // Local scope: this phone only. Other devices stay signed in.
  await supabase?.auth.signOut({ scope: "local" });
}

export async function currentEmail(): Promise<string | null> {
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.user.email ?? null;
}

function friendly(message: string): string {
  if (/expired|invalid/i.test(message)) return "That code didn't work. Check it, or send a new one.";
  if (/rate|too many|seconds/i.test(message)) return "Too many tries. Wait a minute, then send a new code.";
  if (/network|fetch/i.test(message)) return "No connection. Try again when you're online.";
  return message;
}
