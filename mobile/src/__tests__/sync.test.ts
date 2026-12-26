/**
 * The sync engine against a fake server (same rules as backend/app/modules/sync, in memory) and
 * a real in-memory SQLite: backoff, crash recovery, 401 refresh, remap and pull precedence.
 */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { newExpenseDraft, saveExpense } from "@/features/expenses";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import { type Database, Store } from "@/repositories";
import { ApiError, type OpResult, type PullOut, type PushIn, type PushOut, type SyncApi } from "@/sync/api";
import { type AuthPort, backoffDelay, SyncEngine } from "@/sync/engine";
import { failedOps, getMeta, retryFailed } from "@/sync/local";

const TODAY = "2026-08-17";
type Row = Record<string, unknown> & { id: string; version: number; server_seq: number; client_updated_at: string };

/** The server's protocol in memory: idempotent ops, LWW conflicts, parents and unique names. */
class FakeServer implements SyncApi {
  rows = new Map<string, { entity: string; row: Row }>();
  processed = new Map<string, OpResult>();
  seq = 0;
  requests: PushIn[] = [];
  /** Throw this before handling the next request (once). */
  failNext: ApiError | null = null;
  /** Apply the next push, then lose the response (the phone sees a network error). */
  dropNextResponse = false;
  tokens = new Set(["good"]);

  private guard(token: string) {
    const error = this.failNext;
    this.failNext = null;
    if (error) throw error;
    if (!this.tokens.has(token)) throw new ApiError("auth", "expired", 401);
  }

  async me(token: string) {
    this.guard(token);
    return { id: "user-1", email: "me@example.com" } as never;
  }

  live(entity: string): Row[] {
    return [...this.rows.values()].filter((r) => r.entity === entity && !r.row.deleted_at).map((r) => r.row);
  }

  private has(id: unknown): boolean {
    const found = typeof id === "string" ? this.rows.get(id) : undefined;
    return Boolean(found && !found.row.deleted_at);
  }

  private parentsMissing(entity: string, data: Record<string, unknown>): boolean {
    const refs: Record<string, string[]> = {
      transaction: ["category_id", "from_account_id", "to_account_id", "trip_id", "income_source_id"],
      payment_method_default: ["account_id"],
      income_source: ["default_account_id"],
    };
    return (refs[entity] ?? []).some((k) => data[k] != null && !this.has(data[k]));
  }

  private nameTaken(entity: string, id: string, data: Record<string, unknown>): string | null {
    if (entity === "payment_method_default") {
      return this.live(entity).find((r) => r.payment_method === data.payment_method && r.id !== id)?.id ?? null;
    }
    if (!["account", "category", "trip", "income_source"].includes(entity)) return null;
    const name = String(data.name ?? "").toLowerCase();
    return this.live(entity).find((r) => String(r.name).toLowerCase() === name && r.id !== id)?.id ?? null;
  }

  /** Seed a record as if another device or the Notion import created it. */
  seed(entity: string, data: Record<string, unknown>): Row {
    const id = String(data.id ?? uuid7((n) => randomBytes(n)));
    const at = new Date(0).toISOString();
    const row: Row = { ...data, id, version: 1, server_seq: ++this.seq, client_updated_at: at, created_at: at, updated_at: at, deleted_at: null };
    this.rows.set(id, { entity, row });
    return row;
  }

  async push(token: string, body: PushIn): Promise<PushOut> {
    this.guard(token);
    this.requests.push(body);
    const results = body.operations.map((op): OpResult => {
      const stored = this.processed.get(op.op_id);
      if (stored) return { ...stored, status: "duplicate" };
      const current = this.rows.get(op.entity_id)?.row;
      const data = (op.data ?? {}) as Record<string, unknown>;
      if (op.kind === "upsert") {
        if (this.parentsMissing(op.entity, data)) {
          return { op_id: op.op_id, status: "rejected", error: { code: "SYNC_DEPENDENCY_MISSING", retryable: true } };
        }
        const taken = this.nameTaken(op.entity, op.entity_id, data);
        if (taken) return this.remember({ op_id: op.op_id, status: "rejected", error: { code: "DUPLICATE_NAME", retryable: false, existing_id: taken } });
      }
      const write = (): Row => {
        const row: Row = {
          ...(current ?? {}),
          ...(op.kind === "upsert" ? data : {}),
          id: op.entity_id,
          version: (current?.version ?? 0) + 1,
          server_seq: ++this.seq,
          client_updated_at: op.client_updated_at,
          deleted_at: op.kind === "delete" ? op.client_updated_at : null,
        } as Row;
        this.rows.set(op.entity_id, { entity: op.entity, row });
        return row;
      };
      if (current && op.base_version < current.version) {
        if (op.client_updated_at > current.client_updated_at) {
          const row = write();
          return this.remember({ op_id: op.op_id, status: "conflict_resolved", winner: "client", version: row.version, server_seq: row.server_seq, record: row });
        }
        return this.remember({ op_id: op.op_id, status: "conflict_resolved", winner: "server", version: current.version, server_seq: current.server_seq, record: current });
      }
      const row = write();
      return this.remember({ op_id: op.op_id, status: "applied", version: row.version, server_seq: row.server_seq });
    });
    if (this.dropNextResponse) {
      this.dropNextResponse = false;
      throw new ApiError("network", "connection lost");
    }
    return { results };
  }

  private remember(result: OpResult): OpResult {
    this.processed.set(result.op_id, result);
    return result;
  }

  async pull(token: string, cursor: number, limit: number): Promise<PullOut> {
    this.guard(token);
    const all = [...this.rows.values()].filter((r) => r.row.server_seq > cursor).sort((a, b) => a.row.server_seq - b.row.server_seq);
    const page = all.slice(0, limit);
    return {
      changes: page.map((r) => ({ entity: r.entity as never, server_seq: r.row.server_seq, record: r.row })),
      next_cursor: page.length ? page[page.length - 1]!.row.server_seq : cursor,
      has_more: all.length > limit,
    };
  }
}

class FakeAuth implements AuthPort {
  current: string | null = "good";
  next: string | null = "good";
  refreshes = 0;
  async token() {
    return this.current;
  }
  async refresh() {
    this.refreshes += 1;
    this.current = this.next;
    return this.current;
  }
}

function setup() {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse("2026-08-17T06:00:00Z");
  const now = () => new Date(ms);
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  const server = new FakeServer();
  const auth = new FakeAuth();
  const engine = new SyncEngine(store, server, auth, now, () => 0.9);
  return { store, server, auth, engine, advance: (s: number) => (ms += s * 1000) };
}

function onboard(store: Store) {
  const draft = saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY);
  saveCategories(store, draft);
}

function addExpense(store: Store, amount = "450", category = "Food") {
  const categoryId = store.categories().find((c) => c.name === category)!.id;
  const result = saveExpense(store, { ...newExpenseDraft(store, TODAY), amount, categoryId }, TODAY);
  if (!result.ok) throw new Error(JSON.stringify(result.errors));
  return result.transaction;
}

const outboxCount = (store: Store) => store.outbox().length;

test("backoff is exponential with full jitter, capped at five minutes", () => {
  const top = () => 0.999999;
  expect([0, 1, 2, 3].map((a) => backoffDelay(a, top))).toEqual([999, 1999, 3999, 7999]);
  expect(backoffDelay(20, top)).toBe(299_999);
  expect(backoffDelay(3, () => 0)).toBe(0);
});

test("everything created offline reaches the server after sign-in, parents first", async () => {
  const { store, server, engine } = setup();
  onboard(store);
  addExpense(store);
  const queued = outboxCount(store);
  expect(queued).toBeGreaterThan(10);

  const report = await engine.run();
  expect(report.status).toBe("synced");
  // Recurring rules wait for Task 12 on the server; everything else is acknowledged.
  const remaining = store.outbox();
  expect(remaining.every((o) => o.entity === "recurring_transaction")).toBe(true);
  expect(server.live("transaction")).toHaveLength(1);
  expect(server.live("account").map((a) => a.name).sort()).toEqual(["Bank account", "Cash wallet", "Credit card", "Investments"]);

  const ranks = server.requests[0]!.operations.map((o) => ["account", "category", "trip"].includes(o.entity) ? 0 : o.entity === "transaction" ? 3 : 1);
  expect(ranks).toEqual([...ranks].sort((a, b) => a - b));
  const tx = store.db.select().from(schema.transactions).get()!;
  expect(tx).toMatchObject({ syncStatus: "synced", version: 1 });
  expect(Number(getMeta(store, "pull_cursor"))).toBe(server.seq);

  const again = await engine.run();
  expect(again.pushed).toBe(0);
  expect(server.requests).toHaveLength(1); // nothing due, nothing sent
});

test("a network failure keeps every op and backs off; a lost response is replayed safely", async () => {
  const { store, server, engine } = setup();
  onboard(store);
  addExpense(store);
  server.failNext = new ApiError("network", "offline");
  const first = await engine.run();
  expect(first.status).toBe("offline");
  expect(store.outbox().every((o) => o.status === "queued")).toBe(true);
  server.failNext = new ApiError("server", "boom", 503);
  const second = await engine.run();
  expect(second.retryInMs!).toBeGreaterThan(first.retryInMs!);

  server.failNext = new ApiError("rate", "slow down", 429, 42_000);
  expect((await engine.run()).retryInMs).toBe(42_000);

  server.dropNextResponse = true; // applied on the server, response lost
  expect((await engine.run()).status).toBe("offline");
  const ok = await engine.run();
  expect(ok.status).toBe("synced");
  expect(server.live("transaction")).toHaveLength(1); // once, not twice
  expect(server.requests.at(-1)!.operations.every((o) => o.entity === "recurring_transaction" || server.processed.has(o.op_id))).toBe(true);
});

test("ops left in flight by a killed app are sent again on start", async () => {
  const { store, server, engine } = setup();
  onboard(store);
  store.db.update(schema.outbox).set({ status: "in_flight" }).run();
  expect(engine.recover()).toBe(store.outbox().length);
  await engine.run();
  expect(server.live("account")).toHaveLength(4);
});

test("401 refreshes the session once and retries; a dead session asks for sign-in", async () => {
  const { store, server, auth, engine } = setup();
  onboard(store);
  server.tokens = new Set(["fresh"]);
  auth.next = "fresh";
  expect((await engine.run()).status).toBe("synced");
  expect(auth.refreshes).toBe(1);

  addExpense(store);
  server.tokens = new Set();
  auth.next = null;
  const report = await engine.run();
  expect(report.status).toBe("auth_required");
  expect(store.outbox().filter((o) => o.entity === "transaction" && o.status === "queued")).toHaveLength(1);

  auth.current = null;
  expect((await engine.run()).status).toBe("signed_out");
});

test("a name the server already has is remapped to the server's id", async () => {
  const { store, server, engine, advance } = setup();
  const serverFood = server.seed("category", { name: "Food", kind: "EXPENSE", is_active: true });
  onboard(store);
  const localFood = store.categories().find((c) => c.name === "Food")!.id;
  const tx = addExpense(store);

  await engine.run(); // category rejected as DUPLICATE_NAME -> remap; the expense waits for it
  advance(10);
  await engine.run();
  const local = store.db.select().from(schema.transactions).where(eq(schema.transactions.id, tx.id)).get()!;
  expect(local.categoryId).toBe(serverFood.id);
  expect(store.categories().find((c) => c.id === localFood)).toBeUndefined();
  expect(store.categories().filter((c) => c.name === "Food")).toHaveLength(1);
  expect(server.live("transaction")[0]!.category_id).toBe(serverFood.id);
  expect(store.outbox().filter((o) => o.entity !== "recurring_transaction")).toHaveLength(0);
});

test("pull never overwrites a record with a queued local change", async () => {
  const { store, server, engine, advance } = setup();
  onboard(store);
  const tx = addExpense(store, "450");
  await engine.run();

  // Another device edits it; meanwhile this phone edits it too, later.
  const serverRow = server.rows.get(tx.id)!.row;
  server.rows.set(tx.id, { entity: "transaction", row: { ...serverRow, amount_paise: 99900, version: 2, server_seq: ++server.seq } });
  advance(60);
  const draft = { ...newExpenseDraft(store, TODAY), amount: "500", categoryId: tx.categoryId };
  expect(saveExpense(store, draft, TODAY, tx.id).ok).toBe(true);

  // Pull alone (push nothing): the local edit stays.
  const pending = store.outbox().filter((o) => o.entity === "transaction");
  store.db.update(schema.outbox).set({ nextAttemptAt: "2999-01-01T00:00:00Z" }).where(eq(schema.outbox.opId, pending[0]!.opId)).run();
  await engine.run();
  expect(store.transaction(tx.id)!.amountPaise).toBe(50000);

  // Now the push: the later local edit wins the conflict and the canonical copy comes back.
  store.db.update(schema.outbox).set({ nextAttemptAt: null }).run();
  const report = await engine.run();
  expect(report.conflicts).toBe(1);
  expect(server.rows.get(tx.id)!.row.amount_paise).toBe(50000);
  expect(store.transaction(tx.id)).toMatchObject({ amountPaise: 50000, version: 3, syncStatus: "synced" });
});

test("imported history arrives page by page, children waiting for parents on later pages", async () => {
  const { store, server, engine } = setup();
  onboard(store);
  await engine.run();
  // The import creates its own account and category, then (later) edits the account: the
  // account's only change now sits after the transactions that point at it.
  const account = server.seed("account", { name: "HDFC Savings", type: "BANK", opening_balance_paise: 0, is_archived: false, sort_order: 0 });
  const category = server.seed("category", { name: "Groceries", kind: "EXPENSE", is_active: true });
  for (let i = 0; i < 450; i++) {
    server.seed("transaction", {
      type: "EXPENSE", status: "POSTED", amount_paise: 100 + i, currency: "INR", occurred_on: "2024-03-01",
      description: `Row ${i}`, category_id: category.id, payment_method: "UPI", from_account_id: account.id, source: "NOTION_IMPORT",
    });
  }
  server.rows.get(account.id)!.row.server_seq = ++server.seq; // edited after the import
  server.rows.get(account.id)!.row.name = "HDFC";

  const report = await engine.run();
  expect(report.status).toBe("synced");
  expect(store.db.select().from(schema.transactions).all()).toHaveLength(450);
  expect(store.accounts().find((a) => a.id === account.id)?.name).toBe("HDFC");
  expect(Number(getMeta(store, "pull_cursor"))).toBe(server.seq);
});

test("a refused change goes to Needs attention and can be retried", async () => {
  const { store, server, engine } = setup();
  onboard(store);
  await engine.run();
  const op = store.outbox().find((o) => o.entity !== "recurring_transaction");
  expect(op).toBeUndefined();
  const tx = addExpense(store);
  const original = server.push.bind(server);
  server.push = async (token, body) => {
    const out = await original(token, body);
    return { results: out.results.map((r) => (body.operations.find((o) => o.op_id === r.op_id)?.entity === "transaction" ? { op_id: r.op_id, status: "rejected", error: { code: "LEDGER_INVALID_SHAPE", retryable: false, detail: "an expense needs a category" } } : r)) } as PushOut;
  };
  const report = await engine.run();
  expect(report.failed).toBe(1);
  expect(failedOps(store)).toHaveLength(1);
  expect(failedOps(store)[0]!.lastError).toBe("LEDGER_INVALID_SHAPE|an expense needs a category");
  expect(store.transaction(tx.id)!.syncStatus).toBe("failed");

  server.push = original;
  retryFailed(store, failedOps(store)[0]!.opId);
  await engine.run();
  expect(failedOps(store)).toHaveLength(0);
  expect(store.transaction(tx.id)!.syncStatus).toBe("synced");
});

test("editing a refused record replaces the refused change instead of piling up", async () => {
  const { store, engine } = setup();
  onboard(store);
  await engine.run();
  const tx = addExpense(store);
  const op = store.outbox().find((o) => o.entityId === tx.id)!;
  store.db.update(schema.outbox).set({ status: "failed", lastError: "VALIDATION_ERROR" }).where(eq(schema.outbox.opId, op.opId)).run();
  const draft = { ...newExpenseDraft(store, TODAY), amount: "460", categoryId: tx.categoryId };
  expect(saveExpense(store, draft, TODAY, tx.id).ok).toBe(true);
  const ops = store.outbox().filter((o) => o.entityId === tx.id);
  expect(ops).toHaveLength(1);
  expect(ops[0]).toMatchObject({ status: "queued", lastError: null });
  await engine.run();
  expect(store.outbox().filter((o) => o.entityId === tx.id)).toHaveLength(0);
});

test("a missing parent is retried later, not in a tight loop", async () => {
  const { store, server, engine, advance } = setup();
  onboard(store);
  await engine.run();
  const tx = addExpense(store);
  // Pretend the category never reached the server.
  const categoryId = store.transaction(tx.id)!.categoryId!;
  server.rows.delete(categoryId);
  await engine.run();
  const op = store.outbox().find((o) => o.entityId === tx.id)!;
  expect(op).toMatchObject({ status: "queued", attempts: 1, lastError: "SYNC_DEPENDENCY_MISSING" });
  expect(op.nextAttemptAt! > new Date(Date.parse("2026-08-17T06:00:00Z")).toISOString()).toBe(true);
  const sent = server.requests.length;
  await engine.run();
  expect(server.requests.length).toBe(sent); // not due yet
  advance(600);
  server.seed("category", { id: categoryId, name: "Food", kind: "EXPENSE", is_active: true });
  await engine.run();
  expect(server.live("transaction")).toHaveLength(1);
});
