/**
 * The typed client for the sync endpoints. Types come from the backend's OpenAPI schema
 * (shared/openapi.json -> src/api/schema.d.ts via `npm run api:types`), and CI fails if the
 * two drift apart. No React Native imports, so the engine and its tests run in Node too.
 */
import createClient from "openapi-fetch";
import type { components, paths } from "@/api/schema";

export type PushIn = components["schemas"]["PushIn"];
export type PushOperation = components["schemas"]["PushOperation"];
export type PushOut = components["schemas"]["PushOut"];
export type OpResult = components["schemas"]["OpResult"];
export type PullOut = components["schemas"]["PullOut"];
export type Me = components["schemas"]["MeResponse"];
export type VoiceExtractIn = components["schemas"]["VoiceExtractIn"];
export type VoiceExtractOut = components["schemas"]["VoiceExtractOut"];
export type VoiceProposal = components["schemas"]["VoiceProposal"];

/** A flag on a proposal. "old_date": a past date more than 2 months back (shown, not moved). */
export type VoiceFlagName = NonNullable<VoiceProposal["flags"]>[number] | "old_date";

/**
 * A proposal as the review cards use it. The server's VoiceProposal fits as is; direct mode adds
 * investments and series ("every day from 1 to 25 Dec"): `dates` lists every day the entry is
 * for, and `skipped_dates` the days that already have a matching entry.
 */
export type Proposal = Omit<VoiceProposal, "type" | "flags"> & {
  type: VoiceProposal["type"] | "INVESTMENT";
  flags?: VoiceFlagName[];
  dates?: string[] | null;
  skipped_dates?: string[] | null;
  repeat_label?: string | null;
};

export interface VoiceResult {
  proposals: Proposal[];
  unparsed_fragments: string[];
  quota_remaining: number;
}

export type ApiErrorKind =
  | "auth" // 401: the access token was refused
  | "rate" // 429: slow down (honour retryAfterMs)
  | "network" // no connection, timeout, DNS...
  | "server" // 5xx: try again later
  | "client"; // other 4xx: a bug in the request; retrying won't help

export class ApiError extends Error {
  constructor(
    readonly kind: ApiErrorKind,
    message: string,
    readonly status?: number,
    readonly retryAfterMs?: number,
    /** The problem's stable `code`, when the server sent one (e.g. VOICE_QUOTA_EXCEEDED). */
    readonly code?: string,
  ) {
    super(message);
  }

  get retryable(): boolean {
    return this.kind === "network" || this.kind === "server" || this.kind === "rate";
  }
}

export interface SyncApi {
  me(token: string): Promise<Me>;
  push(token: string, body: PushIn): Promise<PushOut>;
  pull(token: string, cursor: number, limit: number): Promise<PullOut>;
}

const TIMEOUT_MS = 30_000;

function retryAfter(response: Response): number | undefined {
  const header = response.headers.get("Retry-After");
  if (!header) return undefined;
  const seconds = Number(header);
  if (Number.isFinite(seconds)) return Math.max(0, seconds * 1000);
  const at = Date.parse(header);
  return Number.isFinite(at) ? Math.max(0, at - Date.now()) : undefined;
}

function failure(response: Response): ApiError {
  const s = response.status;
  if (s === 401) return new ApiError("auth", "sign-in expired", s);
  if (s === 429) return new ApiError("rate", "too many requests", s, retryAfter(response));
  if (s >= 500) return new ApiError("server", `server error ${s}`, s);
  return new ApiError("client", `request refused (${s})`, s);
}

function makeClient(baseUrl: string, fetchImpl: typeof fetch) {
  return createClient<paths>({
    baseUrl: baseUrl.replace(/\/+$/, ""),
    // A request that hangs (a captive portal, a dead connection) must not stall sync forever.
    fetch: async (request: Request) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
      try {
        return await fetchImpl(new Request(request, { signal: controller.signal }));
      } catch (error) {
        throw new ApiError("network", error instanceof Error ? error.message : "network error");
      } finally {
        clearTimeout(timer);
      }
    },
  });
}

const auth = (token: string) => ({ Authorization: `Bearer ${token}` });

export function createSyncApi(baseUrl: string, fetchImpl: typeof fetch = (...args) => fetch(...args)): SyncApi {
  const client = makeClient(baseUrl, fetchImpl);
  return {
    async me(token) {
      const { data, response } = await client.GET("/api/v1/me", { headers: auth(token) });
      if (!data) throw failure(response);
      return data;
    },
    async push(token, body) {
      const { data, response } = await client.POST("/api/v1/sync/push", { headers: auth(token), body });
      if (!data) throw failure(response);
      return data;
    },
    async pull(token, cursor, limit) {
      const { data, response } = await client.GET("/api/v1/sync/pull", {
        headers: auth(token),
        params: { query: { cursor, limit } },
      });
      if (!data) throw failure(response);
      return data;
    },
  };
}

export interface VoiceApi {
  extract(token: string, body: VoiceExtractIn): Promise<VoiceResult>;
}

/** POST /voice/extract. Errors carry the problem `code` so the queue can tell quota from outage. */
export function createVoiceApi(baseUrl: string, fetchImpl: typeof fetch = (...args) => fetch(...args)): VoiceApi {
  const client = makeClient(baseUrl, fetchImpl);
  return {
    async extract(token, body) {
      const { data, error, response } = await client.POST("/api/v1/voice/extract", { headers: auth(token), body });
      if (data) return data;
      const base = failure(response);
      const problem = (error ?? {}) as { code?: unknown; retry_after_seconds?: unknown };
      const code = typeof problem.code === "string" ? problem.code : undefined;
      const wait = typeof problem.retry_after_seconds === "number" ? problem.retry_after_seconds * 1000 : base.retryAfterMs;
      throw new ApiError(base.kind, base.message, base.status, wait, code);
    },
  };
}

export type MonthlyReportOut = components["schemas"]["MonthlyReportOut"];

export interface ReportsApi {
  monthly(token: string, month: string): Promise<MonthlyReportOut>;
}

/** GET /reports/monthly/{month}: the server computes it live from the synced ledger. */
export function createReportsApi(baseUrl: string, fetchImpl: typeof fetch = (...args) => fetch(...args)): ReportsApi {
  const client = makeClient(baseUrl, fetchImpl);
  return {
    async monthly(token, month) {
      const { data, response } = await client.GET("/api/v1/reports/monthly/{month}", {
        headers: auth(token),
        params: { path: { month } },
      });
      if (!data) throw failure(response);
      return data;
    },
  };
}

export interface AccountApi {
  /** DELETE /me: the server marks the account deleted and purges it in the background. */
  deleteMe(token: string): Promise<void>;
}

export function createAccountApi(baseUrl: string, fetchImpl: typeof fetch = (...args) => fetch(...args)): AccountApi {
  const client = makeClient(baseUrl, fetchImpl);
  return {
    async deleteMe(token) {
      const { response } = await client.DELETE("/api/v1/me", { headers: auth(token) });
      if (response.status !== 202) throw failure(response);
    },
  };
}

// ---- direct Supabase mode ------------------------------------------------------------------
// The same contracts as above, served by the database functions in mobile/supabase/schema.sql
// through Supabase's API (POST /rest/v1/rpc/<function>). Token handling is identical: an
// expired token answers 401, so the engine refreshes the session and retries once.

/** POST /rest/v1/rpc/<fn> with the user's token. Network failures and timeouts are ApiErrors. */
export async function callRpc<T>(
  supabaseUrl: string,
  publishableKey: string,
  token: string,
  fn: string,
  args: Record<string, unknown>,
  fetchImpl: typeof fetch = (...a) => fetch(...a),
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetchImpl(`${supabaseUrl.replace(/\/+$/, "")}/rest/v1/rpc/${fn}`, {
      method: "POST",
      headers: { apikey: publishableKey, ...auth(token), "Content-Type": "application/json" },
      body: JSON.stringify(args),
      signal: controller.signal,
    });
  } catch (error) {
    throw new ApiError("network", error instanceof Error ? error.message : "network error");
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) throw failure(response);
  const text = await response.text();
  return (text ? JSON.parse(text) : null) as T;
}

export function createSupabaseSyncApi(supabaseUrl: string, publishableKey: string, fetchImpl?: typeof fetch): SyncApi {
  const rpc = <T>(token: string, fn: string, args: Record<string, unknown>) =>
    callRpc<T>(supabaseUrl, publishableKey, token, fn, args, fetchImpl);
  return {
    me: (token) => rpc<Me>(token, "sync_me", {}),
    push: (token, body) => rpc<PushOut>(token, "sync_push", { operations: body.operations }),
    pull: (token, cursor, limit) => rpc<PullOut>(token, "sync_pull", { p_cursor: cursor, p_limit: limit }),
  };
}

export function createSupabaseAccountApi(supabaseUrl: string, publishableKey: string, fetchImpl?: typeof fetch): AccountApi {
  return {
    async deleteMe(token) {
      await callRpc<null>(supabaseUrl, publishableKey, token, "delete_my_account", {}, fetchImpl);
    },
  };
}
