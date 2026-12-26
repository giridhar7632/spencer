/**
 * What the sync engine does to the local database. Unlike Store.save, nothing here queues a new
 * outbox entry: these writes record what the server already knows.
 *
 * Every function runs in one SQLite transaction, so a crash leaves either the old state or the
 * new one, never half of each.
 */
import { and, asc, eq, getTableColumns, getTableName, inArray, isNull, lte, or, sql } from "drizzle-orm";
import { outbox, syncMeta } from "@/db/schema";
import type { OutboxOp } from "@/db/schema";
import { ENTITIES, type EntityName, type Store } from "@/repositories";

/** Parents before children, so a push never sends a row before the rows it points at. */
const RANK: Record<EntityName, number> = {
  account: 0,
  category: 0,
  trip: 0,
  income_source: 1,
  payment_method_default: 1,
  recurring_transaction: 2,
  transaction: 3,
};

export function rankOf(entity: string): number {
  return RANK[entity as EntityName] ?? 9;
}

// ---- sync_meta -----------------------------------------------------------------------------

export type MetaKey = "pull_cursor" | "bound_user_id" | "bound_email" | "last_sync_at" | "device_id";

export function getMeta(store: Store, key: MetaKey): string | null {
  return store.db.select().from(syncMeta).where(eq(syncMeta.key, key)).get()?.value ?? null;
}

export function setMeta(store: Store, key: MetaKey, value: string | null): void {
  store.db
    .insert(syncMeta)
    .values({ key, value })
    .onConflictDoUpdate({ target: syncMeta.key, set: { value } })
    .run();
}

export function deviceId(store: Store): string {
  const existing = getMeta(store, "device_id");
  if (existing) return existing;
  const id = store.newId();
  setMeta(store, "device_id", id);
  return id;
}

// ---- outbox --------------------------------------------------------------------------------

/** Ops interrupted by a crash or a killed app go back to the queue (replaying them is safe). */
export function recoverInFlight(store: Store): number {
  const result = store.db.update(outbox).set({ status: "queued" }).where(eq(outbox.status, "in_flight")).run();
  return Number((result as { changes?: number }).changes ?? 0);
}

/**
 * Up to `limit` queued ops that are due, parents first. If an entity has an op waiting for its
 * own retry time, no newer op for the same record is sent ahead of it.
 */
export function dueOps(store: Store, nowIso: string, limit: number): OutboxOp[] {
  const rows = store.db
    .select()
    .from(outbox)
    .where(and(eq(outbox.status, "queued"), or(isNull(outbox.nextAttemptAt), lte(outbox.nextAttemptAt, nowIso))))
    .orderBy(asc(outbox.createdAt))
    .all();
  return rows.sort((a, b) => rankOf(a.entity) - rankOf(b.entity) || a.createdAt.localeCompare(b.createdAt)).slice(0, limit);
}

export function markInFlight(store: Store, opIds: string[]): void {
  if (opIds.length) store.db.update(outbox).set({ status: "in_flight" }).where(inArray(outbox.opId, opIds)).run();
}

/** After a network failure: the ops were not processed (or the result was lost); send again. */
export function requeue(store: Store, opIds: string[]): void {
  if (opIds.length) store.db.update(outbox).set({ status: "queued" }).where(inArray(outbox.opId, opIds)).run();
}

/** Try again later (the parent has not reached the server yet, or the server can't take it yet). */
export function retryLater(store: Store, op: OutboxOp, error: string, nextAttemptAt: string): void {
  store.db
    .update(outbox)
    .set({ status: "queued", attempts: op.attempts + 1, nextAttemptAt, lastError: error })
    .where(eq(outbox.opId, op.opId))
    .run();
}

/** The server refused the change for good. It stays visible under "Needs attention". */
export function markFailed(store: Store, op: OutboxOp, error: string): void {
  store.db.transaction((tx) => {
    tx.update(outbox).set({ status: "failed", attempts: op.attempts + 1, lastError: error }).where(eq(outbox.opId, op.opId)).run();
    const table = ENTITIES[op.entity as EntityName] as any;
    if (table) tx.update(table).set({ syncStatus: "failed" }).where(eq(table.id, op.entityId)).run();
  });
}

/** Send a failed change again (from "Needs attention"). */
export function retryFailed(store: Store, opId: string): void {
  store.db
    .update(outbox)
    .set({ status: "queued", attempts: 0, nextAttemptAt: null, lastError: null })
    .where(and(eq(outbox.opId, opId), eq(outbox.status, "failed")))
    .run();
}

export function failedOps(store: Store): OutboxOp[] {
  return store.db.select().from(outbox).where(eq(outbox.status, "failed")).orderBy(asc(outbox.createdAt)).all();
}

export function pendingCount(store: Store): number {
  const row = store.db.select({ n: sql<number>`count(*)` }).from(outbox).where(inArray(outbox.status, ["queued", "in_flight"])).get();
  return Number(row?.n ?? 0);
}

function otherOps(tx: Store["db"], entity: string, entityId: string, exceptOpId?: string): OutboxOp[] {
  return tx
    .select()
    .from(outbox)
    .where(and(eq(outbox.entity, entity), eq(outbox.entityId, entityId)))
    .all()
    .filter((o) => o.opId !== exceptOpId);
}

/**
 * The server accepted an op (or already had it). Remove it, record the server's version on the
 * row, and rebase any newer local edit of the same record onto that version so it doesn't look
 * like a conflict.
 */
export function acknowledge(store: Store, op: OutboxOp, version: number, serverSeq: number | null): void {
  store.db.transaction((tx) => {
    tx.delete(outbox).where(eq(outbox.opId, op.opId)).run();
    const table = ENTITIES[op.entity as EntityName] as any;
    if (!table) return;
    const rest = otherOps(tx, op.entity, op.entityId);
    for (const o of rest) tx.update(outbox).set({ baseVersion: version }).where(eq(outbox.opId, o.opId)).run();
    tx.update(table)
      .set({ version, serverSeq, ...(rest.length ? {} : { syncStatus: "synced" }) })
      .where(eq(table.id, op.entityId))
      .run();
  });
}

/** A conflict was settled on the server; take its canonical copy (unless edited again since). */
export function acceptCanonical(store: Store, op: OutboxOp, record: Record<string, unknown>): void {
  store.db.transaction((tx) => {
    tx.delete(outbox).where(eq(outbox.opId, op.opId)).run();
    const rest = otherOps(tx, op.entity, op.entityId);
    const version = Number(record.version ?? 0);
    if (rest.length) {
      for (const o of rest) tx.update(outbox).set({ baseVersion: version }).where(eq(outbox.opId, o.opId)).run();
      return;
    }
    writeRecord(tx, op.entity as EntityName, record);
  });
}

// ---- pulled records ------------------------------------------------------------------------

/** snake_case server column -> local column key, for one table. */
function columnMap(entity: EntityName): Map<string, string> {
  const columns = getTableColumns(ENTITIES[entity] as any) as Record<string, { name: string }>;
  return new Map(Object.entries(columns).map(([key, column]) => [column.name, key]));
}

const maps = new Map<EntityName, Map<string, string>>();

/** The server record as local column values, marked synced. Unknown fields are dropped. */
export function toLocal(entity: EntityName, record: Record<string, unknown>): Record<string, unknown> {
  let map = maps.get(entity);
  if (!map) maps.set(entity, (map = columnMap(entity)));
  const out: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(record)) {
    const key = map.get(name);
    if (key) out[key] = value;
  }
  out.syncStatus = "synced";
  return out;
}

function writeRecord(tx: Store["db"], entity: EntityName, record: Record<string, unknown>): void {
  const table = ENTITIES[entity] as any;
  const values = toLocal(entity, record);
  // The server always sends both; a missing one must not fail the NOT NULL column.
  const stamp = String(values.updatedAt ?? values.createdAt ?? new Date().toISOString());
  values.createdAt ??= stamp;
  values.updatedAt ??= stamp;
  const { id, ...rest } = values;
  tx.insert(table).values(values).onConflictDoUpdate({ target: table.id, set: rest }).run();
  void id;
}

export type ApplyOutcome = "applied" | "skipped";

/**
 * Apply one pulled change. A record with a local change still waiting to go up (queued, being
 * sent, or failed) is left alone: the local edit wins until the push settles it. A tombstone for
 * a record this phone never had is ignored. Throws on a foreign-key or name conflict.
 */
export function applyPulled(store: Store, entity: EntityName, record: Record<string, unknown>): ApplyOutcome {
  return store.db.transaction((tx) => {
    const id = String(record.id);
    if (otherOps(tx, entity, id).length) return "skipped";
    const table = ENTITIES[entity] as any;
    if (record.deleted_at) {
      const existing = tx.select({ id: table.id }).from(table).where(eq(table.id, id)).get();
      if (!existing) return "skipped";
    }
    writeRecord(tx, entity, record);
    return "applied";
  });
}

// ---- name collisions -----------------------------------------------------------------------

/** Columns that point at each named entity: (table entity, local column key). */
const REFERENCES: Partial<Record<EntityName, [EntityName, string][]>> = {
  account: [
    ["payment_method_default", "accountId"],
    ["income_source", "defaultAccountId"],
    ["recurring_transaction", "fromAccountId"],
    ["recurring_transaction", "toAccountId"],
    ["transaction", "fromAccountId"],
    ["transaction", "toAccountId"],
  ],
  category: [
    ["category", "parentId"],
    ["recurring_transaction", "categoryId"],
    ["transaction", "categoryId"],
  ],
  trip: [["transaction", "tripId"]],
  income_source: [
    ["recurring_transaction", "incomeSourceId"],
    ["transaction", "incomeSourceId"],
  ],
  payment_method_default: [],
};

/**
 * The server already has this record under another id (the same "Food" category created on two
 * phones, or a reinstall). Point everything at the server's id and drop the local duplicate.
 *
 * Every record pointing at the local id is unsynced (the server never had that id, so it can't
 * have accepted a child of it), so each has an outbox op; its payload is rewritten too, and the
 * next push sends the corrected record. If the server's row is not on the phone yet, a copy of
 * the local one stands in until the next pull replaces it.
 */
export function remap(store: Store, entity: EntityName, localId: string, serverId: string): void {
  if (localId === serverId) return;
  store.db.transaction((tx) => {
    // Children are repointed before the server's row exists here; check at commit instead.
    tx.run(sql`PRAGMA defer_foreign_keys = ON`);
    const table = ENTITIES[entity] as any;
    const local = tx.select().from(table).where(eq(table.id, localId)).get() as Record<string, unknown> | undefined;
    const server = tx.select({ id: table.id }).from(table).where(eq(table.id, serverId)).get();

    for (const [child, key] of REFERENCES[entity] ?? []) {
      const childTable = ENTITIES[child] as any;
      const column = childTable[key];
      const ids = (tx.select({ id: childTable.id }).from(childTable).where(eq(column, localId)).all() as { id: string }[]).map(
        (r) => r.id,
      );
      if (!ids.length) continue;
      tx.update(childTable).set({ [key]: serverId }).where(inArray(childTable.id, ids)).run();
      const snake = (getTableColumns(childTable) as Record<string, { name: string }>)[key]!.name;
      const ops = tx.select().from(outbox).where(and(eq(outbox.entity, child), inArray(outbox.entityId, ids))).all();
      for (const o of ops) {
        const payload = JSON.parse(o.payload) as Record<string, unknown>;
        if (payload[snake] === localId) payload[snake] = serverId;
        tx.update(outbox).set({ payload: JSON.stringify(payload) }).where(eq(outbox.opId, o.opId)).run();
      }
    }
    tx.delete(outbox).where(and(eq(outbox.entity, entity), eq(outbox.entityId, localId))).run();
    tx.delete(table).where(eq(table.id, localId)).run();
    if (!server && local) {
      tx.insert(table).values({ ...local, id: serverId, version: 0, serverSeq: null, syncStatus: "synced" }).run();
    }
  });
}

/** The field each named entity must keep unique (local column key, server field). */
const UNIQUE_KEY: Partial<Record<EntityName, [string, string]>> = {
  account: ["name", "name"],
  category: ["name", "name"],
  trip: ["name", "name"],
  income_source: ["name", "name"],
  payment_method_default: ["paymentMethod", "payment_method"],
};

/**
 * For a unique-key conflict on pull: the live local row holding the same name (or, for payment
 * defaults, the same payment method) as the pulled record, if any.
 */
export function findLocalTwin(store: Store, entity: EntityName, record: Record<string, unknown>): string | null {
  const unique = UNIQUE_KEY[entity];
  if (!unique) return null;
  const [key, field] = unique;
  const value = record[field];
  if (typeof value !== "string") return null;
  const table = ENTITIES[entity] as any;
  const row = store.db
    .select({ id: table.id })
    .from(table)
    .where(and(sql`lower(${table[key]}) = lower(${value})`, isNull(table.deletedAt)))
    .get() as { id: string } | undefined;
  return row && row.id !== record.id ? row.id : null;
}

// ---- sign-out ------------------------------------------------------------------------------

/** "Remove data from this phone": every table emptied, as on a fresh install. */
export function wipeAll(store: Store): void {
  store.db.transaction((tx) => {
    tx.run(sql`PRAGMA defer_foreign_keys = ON`);
    const order: EntityName[] = [
      "transaction",
      "recurring_transaction",
      "payment_method_default",
      "income_source",
      "trip",
      "category",
      "account",
    ];
    for (const entity of order) tx.delete(ENTITIES[entity] as any).run();
    tx.delete(outbox).run();
    tx.delete(syncMeta).run();
    tx.run(sql`DELETE FROM app_settings`);
    tx.run(sql`DELETE FROM voice_drafts`);
  });
}

export function tableName(entity: EntityName): string {
  return getTableName(ENTITIES[entity] as any);
}
