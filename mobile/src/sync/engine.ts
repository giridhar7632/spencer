/**
 * The sync engine (plan section 8): drains the outbox to POST /sync/push, then pulls server
 * changes after the saved cursor. Pure TypeScript over the Store and a SyncApi, so Jest drives it
 * with a fake API and an in-memory SQLite. The scheduler (scheduler.ts) decides when it runs.
 *
 *   push   due ops, parents first, <= 200 per request. applied/duplicate -> drop the op and keep
 *          the server version; conflict_resolved -> take the canonical copy; DUPLICATE_NAME ->
 *          remap to the server's id; retryable rejection -> try that op again later (backoff);
 *          other rejection -> "Needs attention".
 *   pull   pages of changes after the cursor. A record with a local change still queued keeps
 *          the local version. A row whose parent is on a later page waits for it, and the saved
 *          cursor never moves past a change that isn't on the phone yet.
 *   errors network / 5xx / 429 -> the run stops and reports when to try again (exponential
 *          backoff with full jitter, honouring Retry-After). 401 -> refresh the session once and
 *          retry; if that fails, sign-in is needed (local use carries on).
 */
import type { OutboxOp } from "@/db/schema";
import type { EntityName, Store } from "@/repositories";
import { ApiError, type OpResult, type PullOut, type PushOperation, type SyncApi } from "./api";
import {
  acceptCanonical,
  acknowledge,
  applyPulled,
  deviceId,
  dueOps,
  findLocalTwin,
  getMeta,
  markFailed,
  markInFlight,
  rankOf,
  recoverInFlight,
  remap,
  requeue,
  retryLater,
  setMeta,
} from "./local";

export const PUSH_LIMIT = 200; // the server's maximum per request
export const PULL_LIMIT = 200;
const BASE_MS = 1_000;
const CAP_MS = 5 * 60_000;
/** Recurring rules wait for the server to support them (Task 12); no need to ask every minute. */
const NOT_SUPPORTED_RETRY_MS = 6 * 60 * 60_000;

/** Exponential backoff with full jitter: a random delay in [0, min(5 min, 1 s * 2^attempt)). */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const ceiling = Math.min(CAP_MS, BASE_MS * 2 ** Math.max(0, attempt));
  return Math.floor(random() * ceiling);
}

export interface AuthPort {
  /** The current access token, or null when signed out. */
  token(): Promise<string | null>;
  /** Refresh the session; the new token, or null if the session can't be renewed. */
  refresh(): Promise<string | null>;
}

export type SyncStatus = "synced" | "signed_out" | "auth_required" | "offline" | "error";

export interface SyncReport {
  status: SyncStatus;
  pushed: number;
  pulled: number;
  conflicts: number;
  failed: number;
  /** When the scheduler should try again after a failure (ms from now). */
  retryInMs?: number;
  message?: string;
}

const NOT_SUPPORTED = "ENTITY_NOT_SUPPORTED";
const DUPLICATE_NAME = "DUPLICATE_NAME";

interface PulledChange {
  entity: EntityName;
  server_seq: number;
  record: Record<string, unknown>;
}

class AuthRequired extends Error {}

export class SyncEngine {
  private failures = 0;

  constructor(
    private readonly store: Store,
    private readonly api: SyncApi,
    private readonly auth: AuthPort,
    private readonly now: () => Date = () => new Date(),
    private readonly random: () => number = Math.random,
  ) {}

  /** On app start: ops a killed app left mid-flight go back to the queue. */
  recover(): number {
    return recoverInFlight(this.store);
  }

  /** Forget the backoff, e.g. when the phone gets a connection again. */
  resetBackoff(): void {
    this.failures = 0;
  }

  async run(): Promise<SyncReport> {
    const report: SyncReport = { status: "synced", pushed: 0, pulled: 0, conflicts: 0, failed: 0 };
    let token = await this.auth.token();
    if (!token) return { ...report, status: "signed_out" };

    // One refresh per run: a second 401 means the session is gone.
    let refreshed = false;
    const call = async <T>(fn: (t: string) => Promise<T>): Promise<T> => {
      try {
        return await fn(token!);
      } catch (error) {
        if (!(error instanceof ApiError) || error.kind !== "auth" || refreshed) {
          if (error instanceof ApiError && error.kind === "auth") throw new AuthRequired();
          throw error;
        }
        refreshed = true;
        token = await this.auth.refresh();
        if (!token) throw new AuthRequired();
        try {
          return await fn(token);
        } catch (again) {
          if (again instanceof ApiError && again.kind === "auth") throw new AuthRequired();
          throw again;
        }
      }
    };

    try {
      await this.push(call, report);
      await this.pull(call, report);
      setMeta(this.store, "last_sync_at", this.now().toISOString());
      this.failures = 0;
      return report;
    } catch (error) {
      if (error instanceof AuthRequired) return { ...report, status: "auth_required" };
      if (error instanceof ApiError && error.retryable) {
        const delay = error.retryAfterMs ?? backoffDelay(this.failures, this.random);
        this.failures += 1;
        return { ...report, status: error.kind === "network" ? "offline" : "error", retryInMs: Math.max(delay, BASE_MS), message: error.message };
      }
      this.failures += 1;
      return {
        ...report,
        status: "error",
        retryInMs: Math.max(backoffDelay(this.failures, this.random), BASE_MS),
        message: error instanceof Error ? error.message : String(error),
      };
    }
  }

  // ---- push ------------------------------------------------------------------------------

  private async push(call: <T>(fn: (t: string) => Promise<T>) => Promise<T>, report: SyncReport): Promise<void> {
    const device = deviceId(this.store);
    const tried = new Set<string>(); // an op retried later in this run isn't sent again in it
    for (;;) {
      const ops = dueOps(this.store, this.now().toISOString(), PUSH_LIMIT + tried.size).filter((o) => !tried.has(o.opId)).slice(0, PUSH_LIMIT);
      if (!ops.length) return;
      for (const op of ops) tried.add(op.opId);
      markInFlight(this.store, ops.map((o) => o.opId));
      let results: OpResult[];
      try {
        const response = await call((t) => this.api.push(t, { device_id: device, operations: ops.map(toOperation) }));
        results = response.results;
      } catch (error) {
        requeue(this.store, ops.map((o) => o.opId)); // nothing is lost: same op_ids next time
        throw error;
      }
      const byId = new Map(results.map((r) => [r.op_id, r]));
      const unanswered: string[] = [];
      for (const op of ops) {
        const result = byId.get(op.opId);
        if (!result) unanswered.push(op.opId);
        else this.applyResult(op, result, report);
      }
      requeue(this.store, unanswered);
    }
  }

  private applyResult(op: OutboxOp, result: OpResult, report: SyncReport): void {
    const error = result.error;
    if ((result.status === "applied" || result.status === "duplicate") && !error) {
      acknowledge(this.store, op, result.version ?? 0, result.server_seq ?? null);
      report.pushed += 1;
      return;
    }
    if (result.status === "conflict_resolved" && result.record) {
      acceptCanonical(this.store, op, result.record);
      report.pushed += 1;
      report.conflicts += 1;
      return;
    }
    const code = error?.code ?? "UNKNOWN";
    if (code === DUPLICATE_NAME && error?.existing_id) {
      remap(this.store, op.entity as EntityName, op.entityId, error.existing_id);
      report.pushed += 1;
      return;
    }
    // A stored (replayed) rejection is final even if it looked retryable the first time.
    if (error?.retryable && result.status === "rejected") {
      const delay = code === NOT_SUPPORTED ? NOT_SUPPORTED_RETRY_MS : Math.max(BASE_MS, backoffDelay(op.attempts + 1, this.random));
      retryLater(this.store, op, code, new Date(this.now().getTime() + delay).toISOString());
      return;
    }
    markFailed(this.store, op, error?.detail ? `${code}|${error.detail}` : code);
    report.failed += 1;
  }

  // ---- pull ------------------------------------------------------------------------------

  private async pull(call: <T>(fn: (t: string) => Promise<T>) => Promise<T>, report: SyncReport): Promise<void> {
    let cursor = Number(getMeta(this.store, "pull_cursor") ?? 0);
    let deferred: PulledChange[] = [];
    for (let page = 0; page < 10_000; page++) {
      const body: PullOut = await call((t) => this.api.pull(t, cursor, PULL_LIMIT));
      const changes = (body.changes as PulledChange[]).slice().sort((a, b) => rankOf(a.entity) - rankOf(b.entity) || a.server_seq - b.server_seq);
      deferred = this.applyAll([...deferred, ...changes], report);
      cursor = body.next_cursor;
      this.saveCursor(cursor, deferred);
      if (!body.has_more) break;
    }
    // Retry the waiting rows until nothing more fits (a parent may have arrived on a later page).
    for (let round = 0; deferred.length && round < 5; round++) {
      const before = deferred.length;
      deferred = this.applyAll(deferred, report);
      if (deferred.length === before) break;
    }
    this.saveCursor(cursor, deferred);
  }

  /** Apply what can be applied; return the changes that must wait for a parent. */
  private applyAll(changes: PulledChange[], report: SyncReport): PulledChange[] {
    const waiting: PulledChange[] = [];
    for (const change of changes) {
      try {
        if (this.applyOne(change)) report.pulled += 1;
      } catch (error) {
        if (/FOREIGN KEY/i.test(String(error))) waiting.push(change);
        else throw error;
      }
    }
    return waiting;
  }

  private applyOne(change: PulledChange): boolean {
    try {
      return applyPulled(this.store, change.entity, change.record) === "applied";
    } catch (error) {
      // The same name (or payment method) lives here under a local id: adopt the server's id.
      if (/UNIQUE/i.test(String(error)) && !change.record.deleted_at) {
        const local = findLocalTwin(this.store, change.entity, change.record);
        if (local) {
          remap(this.store, change.entity, local, String(change.record.id));
          return applyPulled(this.store, change.entity, change.record) === "applied";
        }
      }
      throw error;
    }
  }

  private saveCursor(cursor: number, waiting: PulledChange[]): void {
    const lowest = waiting.length ? Math.min(...waiting.map((c) => c.server_seq)) - 1 : cursor;
    const saved = Number(getMeta(this.store, "pull_cursor") ?? 0);
    setMeta(this.store, "pull_cursor", String(Math.max(saved, Math.min(cursor, lowest))));
  }
}

function toOperation(op: OutboxOp): PushOperation {
  return {
    op_id: op.opId,
    entity: op.entity as PushOperation["entity"],
    entity_id: op.entityId,
    kind: op.kind,
    base_version: op.baseVersion,
    client_updated_at: op.clientUpdatedAt,
    data: op.kind === "upsert" ? (JSON.parse(op.payload) as Record<string, unknown>) : null,
  };
}
