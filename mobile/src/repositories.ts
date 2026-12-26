/**
 * The only code that writes to the local database.
 *
 * Every change to a synced table is saved together with its outbox entry in one SQLite
 * transaction (the transactional outbox), so a change can never be stored without also being
 * queued for the server, or queued without being stored.
 */
import { and, asc, eq, getTableName, inArray, isNull, sql } from "drizzle-orm";
import type { BaseSQLiteDatabase } from "drizzle-orm/sqlite-core";

import * as schema from "@/db/schema";
import {
  accounts,
  appSettings,
  categories,
  incomeSources,
  outbox,
  paymentMethodDefaults,
  recurringTransactions,
  transactions,
  trips,
} from "@/db/schema";
import {
  type PaymentDefaults,
  type PaymentMethod,
  typeAllowedForMethod,
} from "@/domain/inference";

export type Database = BaseSQLiteDatabase<"sync", any, typeof schema>;
type Tx = Parameters<Parameters<Database["transaction"]>[0]>[0];

export interface Clock {
  /** ISO-8601 UTC timestamp. */
  now(): string;
  /** A new UUIDv7. */
  newId(): string;
}

/** Synced entities, by the name the server's sync API uses. */
export const ENTITIES = {
  account: accounts,
  payment_method_default: paymentMethodDefaults,
  category: categories,
  trip: trips,
  income_source: incomeSources,
  recurring_transaction: recurringTransactions,
  transaction: transactions,
} as const;
export type EntityName = keyof typeof ENTITIES;
type Row<E extends EntityName> = (typeof ENTITIES)[E]["$inferSelect"];
type Insert<E extends EntityName> = (typeof ENTITIES)[E]["$inferInsert"];
type Values<E extends EntityName> = Omit<
  Insert<E>,
  "id" | "createdAt" | "updatedAt" | "syncStatus" | "version" | "serverSeq" | "deletedAt"
> & { id?: string };

/** Columns that only make sense on this device; never sent to the server. */
const LOCAL_ONLY = new Set(["version", "serverSeq", "syncStatus"]);

export class DuplicateNameError extends Error {
  constructor(readonly entity: EntityName) {
    super(`a ${entity.replace("_", " ")} with this name already exists`);
  }
}

export class InvalidPaymentDefaultError extends Error {}

function snake(key: string): string {
  return key.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);
}

/** The JSON the server receives: snake_case keys, local sync columns removed. */
export function toPayload(row: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(row)) {
    if (!LOCAL_ONLY.has(key)) out[snake(key)] = value;
  }
  return out;
}

export class Store {
  constructor(
    readonly db: Database,
    private readonly clock: Clock,
  ) {}

  newId(): string {
    return this.clock.newId();
  }

  // ---- synced writes -------------------------------------------------------------------------

  /** Create or update a record and queue it for sync. Returns the stored row. */
  save<E extends EntityName>(entity: E, values: Values<E>): Row<E> {
    const id = values.id ?? this.clock.newId();
    return this.db.transaction((tx) => this.write(tx, entity, id, { ...values, id }, "upsert"));
  }

  /** Soft delete (a tombstone the server and other devices learn about). */
  remove(entity: EntityName, id: string): void {
    this.db.transaction((tx) => {
      this.write(tx, entity, id, { deletedAt: this.clock.now() }, "delete");
    });
  }

  /**
   * Take back a change the user just made (Undo). A record that has never reached the server is
   * erased together with its queued outbox entry, so nothing is ever sent. A record the server
   * already knows is soft-deleted instead, so other devices learn about it.
   * Returns false when there is no such record.
   */
  discard(entity: EntityName, id: string): boolean {
    return this.db.transaction((tx) => {
      const table = ENTITIES[entity] as any;
      const row = tx.select().from(table).where(eq(table.id, id)).get() as Record<string, unknown> | undefined;
      if (!row) return false;
      const queued = tx
        .select()
        .from(outbox)
        .where(and(eq(outbox.entity, entity), eq(outbox.entityId, id), eq(outbox.status, "queued")))
        .get();
      const neverSent = Number(row.version) === 0 && row.serverSeq == null;
      const inFlight = tx
        .select()
        .from(outbox)
        .where(and(eq(outbox.entity, entity), eq(outbox.entityId, id), eq(outbox.status, "in_flight")))
        .get();
      if (neverSent && queued && !inFlight) {
        tx.delete(outbox).where(eq(outbox.opId, queued.opId)).run();
        tx.delete(table).where(eq(table.id, id)).run();
        return true;
      }
      if (row.deletedAt == null) this.write(tx, entity, id, { deletedAt: this.clock.now() }, "delete");
      return true;
    });
  }

  /** Run several writes atomically (e.g. one onboarding step). */
  batch<T>(work: (store: Store) => T): T {
    return this.db.transaction((tx) => work(new Store(tx as unknown as Database, this.clock)));
  }

  private write<E extends EntityName>(
    tx: Tx,
    entity: E,
    id: string,
    values: Record<string, unknown>,
    kind: "upsert" | "delete",
  ): Row<E> {
    // Drizzle cannot type a table chosen at runtime; every table here has `id` and sync columns.
    const table = ENTITIES[entity] as any;
    const now = this.clock.now();
    const existing = tx.select().from(table).where(eq(table.id, id)).get() as
      | Record<string, unknown>
      | undefined;
    if (existing && kind === "upsert" && existing.deletedAt === null) {
      const changed = Object.entries(values).some(([k, v]) => existing[k] !== v);
      if (!changed) return existing as Row<E>; // nothing to store or sync
    }
    try {
      if (existing) {
        tx.update(table)
          .set({ ...values, deletedAt: kind === "delete" ? now : null, syncStatus: "pending", updatedAt: now })
          .where(eq(table.id, id))
          .run();
      } else if (kind === "upsert") {
        tx.insert(table).values({ ...values, createdAt: now, updatedAt: now }).run();
      } else {
        throw new Error(`cannot delete unknown ${entity} ${id}`);
      }
    } catch (error) {
      if (String(error).includes(`ux_${getTableName(table)}_name`)) {
        throw new DuplicateNameError(entity);
      }
      throw error;
    }
    const row = tx.select().from(table).where(eq(table.id, id)).get() as Record<string, unknown>;
    this.queue(tx, entity, row, kind, now);
    return row as Row<E>;
  }

  /** Add the change to the outbox, replacing an unsent change to the same record. */
  private queue(
    tx: Tx,
    entity: EntityName,
    row: Record<string, unknown>,
    kind: "upsert" | "delete",
    now: string,
  ): void {
    const payload = JSON.stringify(toPayload(row));
    // A change the server refused ("Needs attention") is replaced by the new edit too: editing
    // the record is how the user fixes it.
    const queued = tx
      .select()
      .from(outbox)
      .where(
        and(
          eq(outbox.entity, entity),
          eq(outbox.entityId, String(row.id)),
          inArray(outbox.status, ["queued", "failed"]),
        ),
      )
      .get();
    if (queued) {
      // A fresh op id: the replaced change was never acknowledged, so its id must not be reused
      // for different content. base_version stays: the change is still based on that version.
      tx.update(outbox)
        .set({ opId: this.clock.newId(), kind, payload, clientUpdatedAt: now, status: "queued", attempts: 0, nextAttemptAt: null, lastError: null })
        .where(eq(outbox.opId, queued.opId))
        .run();
      return;
    }
    tx.insert(outbox)
      .values({
        opId: this.clock.newId(),
        entity,
        entityId: String(row.id),
        kind,
        baseVersion: Number(row.version ?? 0),
        clientUpdatedAt: now,
        payload,
        status: "queued",
        createdAt: now,
      })
      .run();
  }

  // ---- reads ---------------------------------------------------------------------------------

  accounts(): schema.Account[] {
    return this.db
      .select()
      .from(accounts)
      .where(isNull(accounts.deletedAt))
      .orderBy(asc(accounts.sortOrder), asc(accounts.name))
      .all();
  }

  categories(options: { includeInactive?: boolean } = {}): schema.Category[] {
    const live = isNull(categories.deletedAt);
    return this.db
      .select()
      .from(categories)
      .where(options.includeInactive ? live : and(live, eq(categories.isActive, true)))
      .orderBy(sql`${categories.sortOrder} IS NULL`, asc(categories.sortOrder), asc(categories.name))
      .all();
  }

  transaction(id: string): schema.Transaction | undefined {
    return this.db.select().from(transactions).where(eq(transactions.id, id)).get();
  }

  trips(): schema.Trip[] {
    return this.db.select().from(trips).where(isNull(trips.deletedAt)).orderBy(asc(trips.name)).all();
  }

  incomeSources(): schema.IncomeSource[] {
    return this.db.select().from(incomeSources).where(isNull(incomeSources.deletedAt)).all();
  }

  recurring(): schema.RecurringTransaction[] {
    return this.db
      .select()
      .from(recurringTransactions)
      .where(isNull(recurringTransactions.deletedAt))
      .all();
  }

  paymentDefaults(): PaymentDefaults {
    const rows = this.db
      .select()
      .from(paymentMethodDefaults)
      .where(isNull(paymentMethodDefaults.deletedAt))
      .all();
    return Object.fromEntries(rows.map((r) => [r.paymentMethod, r.accountId]));
  }

  /** Point a payment method at an account. UPI needs a bank, Card a credit card, Cash cash. */
  setPaymentDefault(method: PaymentMethod, accountId: string): void {
    const account = this.db.select().from(accounts).where(eq(accounts.id, accountId)).get();
    if (!account || account.deletedAt) throw new InvalidPaymentDefaultError("account not found");
    if (account.isArchived) throw new InvalidPaymentDefaultError("account is archived");
    if (!typeAllowedForMethod(method, account.type)) {
      throw new InvalidPaymentDefaultError(`${method} cannot use a ${account.type} account`);
    }
    const current = this.db
      .select()
      .from(paymentMethodDefaults)
      .where(eq(paymentMethodDefaults.paymentMethod, method))
      .get();
    this.save("payment_method_default", {
      id: current?.id,
      paymentMethod: method,
      accountId,
    });
  }

  outbox(): schema.OutboxOp[] {
    return this.db.select().from(outbox).orderBy(asc(outbox.createdAt)).all();
  }

  // ---- device settings (local only, never synced) --------------------------------------------

  getSetting<T>(key: string): T | null {
    const row = this.db.select().from(appSettings).where(eq(appSettings.key, key)).get();
    return row ? (JSON.parse(row.value) as T) : null;
  }

  setSetting(key: string, value: unknown): void {
    const json = JSON.stringify(value);
    this.db
      .insert(appSettings)
      .values({ key, value: json })
      .onConflictDoUpdate({ target: appSettings.key, set: { value: json } })
      .run();
  }
}
