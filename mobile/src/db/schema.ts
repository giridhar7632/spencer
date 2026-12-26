/**
 * Local SQLite schema (plan section 6). The phone's database is the UI's source of truth.
 *
 * Synced tables mirror the server's, without user_id (one device database has one owner) and
 * with three local sync columns. Money is INTEGER paise, dates are ISO text, booleans are 0/1.
 * After changing this file run `npm run db:generate` to produce a migration.
 */
import { sql } from "drizzle-orm";
import { check, index, integer, sqliteTable, text, uniqueIndex } from "drizzle-orm/sqlite-core";

const syncColumns = {
  /** Last server version seen; 0 = never synced. */
  version: integer("version").notNull().default(0),
  serverSeq: integer("server_seq"),
  syncStatus: text("sync_status", { enum: ["pending", "synced", "failed"] })
    .notNull()
    .default("pending"),
  createdAt: text("created_at").notNull(),
  updatedAt: text("updated_at").notNull(),
  deletedAt: text("deleted_at"),
};

const statusCheck = (table: string) =>
  check(`${table}_sync_status`, sql`sync_status IN ('pending','synced','failed')`);

export const accounts = sqliteTable(
  "accounts",
  {
    id: text("id").primaryKey(),
    name: text("name").notNull(),
    type: text("type", { enum: ["BANK", "CREDIT_CARD", "CASH", "INVESTMENT", "OTHER"] }).notNull(),
    institution: text("institution"),
    openingBalancePaise: integer("opening_balance_paise").notNull().default(0),
    openingBalanceOn: text("opening_balance_on"),
    isArchived: integer("is_archived", { mode: "boolean" }).notNull().default(false),
    sortOrder: integer("sort_order").notNull().default(0),
    ...syncColumns,
  },
  (t) => [
    uniqueIndex("ux_accounts_name").on(sql`lower(${t.name})`).where(sql`deleted_at IS NULL`),
    check("accounts_type", sql`${t.type} IN ('BANK','CREDIT_CARD','CASH','INVESTMENT','OTHER')`),
    check("accounts_name", sql`length(${t.name}) BETWEEN 1 AND 60`),
    statusCheck("accounts"),
  ],
);

export const paymentMethodDefaults = sqliteTable(
  "payment_method_defaults",
  {
    id: text("id").primaryKey(),
    paymentMethod: text("payment_method", { enum: ["UPI", "CARD", "CASH"] }).notNull(),
    accountId: text("account_id")
      .notNull()
      .references(() => accounts.id),
    ...syncColumns,
  },
  (t) => [
    uniqueIndex("ux_payment_method_defaults_method").on(t.paymentMethod),
    check("payment_method_defaults_method", sql`${t.paymentMethod} IN ('UPI','CARD','CASH')`),
    statusCheck("payment_method_defaults"),
  ],
);

export const categories = sqliteTable(
  "categories",
  {
    id: text("id").primaryKey(),
    name: text("name").notNull(),
    kind: text("kind", { enum: ["EXPENSE", "INVESTMENT"] }).notNull(),
    parentId: text("parent_id"),
    icon: text("icon"),
    color: text("color"),
    isActive: integer("is_active", { mode: "boolean" }).notNull().default(true),
    sortOrder: integer("sort_order"),
    ...syncColumns,
  },
  (t) => [
    uniqueIndex("ux_categories_name").on(sql`lower(${t.name})`).where(sql`deleted_at IS NULL`),
    check("categories_kind", sql`${t.kind} IN ('EXPENSE','INVESTMENT')`),
    check("categories_name", sql`length(${t.name}) BETWEEN 1 AND 60`),
    statusCheck("categories"),
  ],
);

export const trips = sqliteTable(
  "trips",
  {
    id: text("id").primaryKey(),
    name: text("name").notNull(),
    startOn: text("start_on"),
    endOn: text("end_on"),
    notes: text("notes"),
    ...syncColumns,
  },
  (t) => [
    uniqueIndex("ux_trips_name").on(sql`lower(${t.name})`).where(sql`deleted_at IS NULL`),
    statusCheck("trips"),
  ],
);

export const incomeSources = sqliteTable(
  "income_sources",
  {
    id: text("id").primaryKey(),
    name: text("name").notNull(),
    defaultAccountId: text("default_account_id").references(() => accounts.id),
    isActive: integer("is_active", { mode: "boolean" }).notNull().default(true),
    ...syncColumns,
  },
  (t) => [
    uniqueIndex("ux_income_sources_name").on(sql`lower(${t.name})`).where(sql`deleted_at IS NULL`),
    statusCheck("income_sources"),
  ],
);

export const recurringTransactions = sqliteTable(
  "recurring_transactions",
  {
    id: text("id").primaryKey(),
    type: text("type", { enum: ["EXPENSE", "INCOME", "INVESTMENT", "TRANSFER"] }).notNull(),
    amountPaise: integer("amount_paise").notNull(),
    currency: text("currency").notNull().default("INR"),
    description: text("description").notNull(),
    categoryId: text("category_id").references(() => categories.id),
    paymentMethod: text("payment_method", { enum: ["UPI", "CARD", "CASH"] }),
    fromAccountId: text("from_account_id").references(() => accounts.id),
    toAccountId: text("to_account_id").references(() => accounts.id),
    incomeSourceId: text("income_source_id").references(() => incomeSources.id),
    frequency: text("frequency", { enum: ["DAILY", "MONTHLY"] }).notNull(),
    dayOfMonth: integer("day_of_month"),
    startOn: text("start_on").notNull(),
    endOn: text("end_on"),
    nextOccurrenceOn: text("next_occurrence_on").notNull(),
    approvalMode: text("approval_mode", { enum: ["AUTO", "REQUIRE_APPROVAL"] }).notNull(),
    isActive: integer("is_active", { mode: "boolean" }).notNull().default(true),
    ...syncColumns,
  },
  (t) => [
    check("recurring_amount", sql`${t.amountPaise} > 0`),
    check("recurring_monthly_day", sql`${t.frequency} <> 'MONTHLY' OR ${t.dayOfMonth} BETWEEN 1 AND 31`),
    statusCheck("recurring_transactions"),
  ],
);

export const transactions = sqliteTable(
  "transactions",
  {
    id: text("id").primaryKey(),
    type: text("type", { enum: ["EXPENSE", "INCOME", "TRANSFER", "INVESTMENT", "REFUND"] }).notNull(),
    status: text("status", { enum: ["POSTED", "PENDING_APPROVAL", "SKIPPED"] })
      .notNull()
      .default("POSTED"),
    amountPaise: integer("amount_paise").notNull(),
    currency: text("currency").notNull().default("INR"),
    occurredOn: text("occurred_on").notNull(),
    occurredAt: text("occurred_at"),
    description: text("description").notNull(),
    notes: text("notes"),
    categoryId: text("category_id").references(() => categories.id),
    paymentMethod: text("payment_method", { enum: ["UPI", "CARD", "CASH"] }),
    fromAccountId: text("from_account_id").references(() => accounts.id),
    toAccountId: text("to_account_id").references(() => accounts.id),
    incomeSourceId: text("income_source_id").references(() => incomeSources.id),
    tripId: text("trip_id").references(() => trips.id),
    recurringTransactionId: text("recurring_transaction_id"),
    recurrenceOccurrenceOn: text("recurrence_occurrence_on"),
    refundOfTransactionId: text("refund_of_transaction_id"),
    source: text("source", { enum: ["MANUAL", "VOICE", "RECURRING", "NOTION_IMPORT"] }).notNull(),
    ...syncColumns,
  },
  (t) => [
    index("ix_tx_date").on(t.occurredOn).where(sql`deleted_at IS NULL`),
    index("ix_tx_cat_date").on(t.categoryId, t.occurredOn),
    uniqueIndex("ux_tx_occurrence")
      .on(t.recurringTransactionId, t.recurrenceOccurrenceOn)
      .where(sql`recurring_transaction_id IS NOT NULL`),
    check("tx_amount", sql`${t.amountPaise} > 0`),
    statusCheck("transactions"),
  ],
);

// ---- local only ------------------------------------------------------------------------------

/** Changes waiting for the server. Written in the same SQLite transaction as the row itself. */
export const outbox = sqliteTable(
  "outbox",
  {
    opId: text("op_id").primaryKey(), // idempotency key on the server
    entity: text("entity").notNull(),
    entityId: text("entity_id").notNull(),
    kind: text("kind", { enum: ["upsert", "delete"] }).notNull(),
    /** The record version this change was made on top of (for conflict detection). */
    baseVersion: integer("base_version").notNull(),
    clientUpdatedAt: text("client_updated_at").notNull(),
    payload: text("payload").notNull(), // JSON snapshot of the full record
    status: text("status", { enum: ["queued", "in_flight", "failed"] })
      .notNull()
      .default("queued"),
    attempts: integer("attempts").notNull().default(0),
    nextAttemptAt: text("next_attempt_at"),
    lastError: text("last_error"),
    createdAt: text("created_at").notNull(),
  },
  (t) => [
    // At most one queued change per record: later edits replace it (coalescing).
    uniqueIndex("ux_outbox_entity_queued").on(t.entity, t.entityId).where(sql`status = 'queued'`),
    check("outbox_kind", sql`${t.kind} IN ('upsert','delete')`),
    check("outbox_status", sql`${t.status} IN ('queued','in_flight','failed')`),
  ],
);

/** pull_cursor, bound_user_id, last_sync_at, device_id. */
export const syncMeta = sqliteTable("sync_meta", {
  key: text("key").primaryKey(),
  value: text("value"),
});

export const voiceDrafts = sqliteTable("voice_drafts", {
  id: text("id").primaryKey(),
  transcript: text("transcript").notNull(),
  status: text("status", { enum: ["queued", "extracting", "ready", "done", "failed"] }).notNull(),
  proposals: text("proposals"),
  error: text("error"),
  createdAt: text("created_at").notNull(),
});

/** Device preferences and onboarding progress. Never synced. */
export const appSettings = sqliteTable("app_settings", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
});

export type Account = typeof accounts.$inferSelect;
export type Category = typeof categories.$inferSelect;
export type IncomeSource = typeof incomeSources.$inferSelect;
export type RecurringTransaction = typeof recurringTransactions.$inferSelect;
export type PaymentMethodDefault = typeof paymentMethodDefaults.$inferSelect;
export type OutboxOp = typeof outbox.$inferSelect;
export type Transaction = typeof transactions.$inferSelect;
export type Trip = typeof trips.$inferSelect;
export type VoiceDraft = typeof voiceDrafts.$inferSelect;
