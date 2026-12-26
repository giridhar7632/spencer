CREATE TABLE `accounts` (
	`id` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`type` text NOT NULL,
	`institution` text,
	`opening_balance_paise` integer DEFAULT 0 NOT NULL,
	`opening_balance_on` text,
	`is_archived` integer DEFAULT false NOT NULL,
	`sort_order` integer DEFAULT 0 NOT NULL,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	CONSTRAINT "accounts_type" CHECK("accounts"."type" IN ('BANK','CREDIT_CARD','CASH','INVESTMENT','OTHER')),
	CONSTRAINT "accounts_name" CHECK(length("accounts"."name") BETWEEN 1 AND 60),
	CONSTRAINT "accounts_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_accounts_name` ON `accounts` (lower("name")) WHERE deleted_at IS NULL;--> statement-breakpoint
CREATE TABLE `app_settings` (
	`key` text PRIMARY KEY NOT NULL,
	`value` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `categories` (
	`id` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`kind` text NOT NULL,
	`parent_id` text,
	`icon` text,
	`color` text,
	`is_active` integer DEFAULT true NOT NULL,
	`sort_order` integer,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	CONSTRAINT "categories_kind" CHECK("categories"."kind" IN ('EXPENSE','INVESTMENT')),
	CONSTRAINT "categories_name" CHECK(length("categories"."name") BETWEEN 1 AND 60),
	CONSTRAINT "categories_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_categories_name` ON `categories` (lower("name")) WHERE deleted_at IS NULL;--> statement-breakpoint
CREATE TABLE `income_sources` (
	`id` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`default_account_id` text,
	`is_active` integer DEFAULT true NOT NULL,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	FOREIGN KEY (`default_account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "income_sources_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_income_sources_name` ON `income_sources` (lower("name")) WHERE deleted_at IS NULL;--> statement-breakpoint
CREATE TABLE `outbox` (
	`op_id` text PRIMARY KEY NOT NULL,
	`entity` text NOT NULL,
	`entity_id` text NOT NULL,
	`kind` text NOT NULL,
	`base_version` integer NOT NULL,
	`client_updated_at` text NOT NULL,
	`payload` text NOT NULL,
	`status` text DEFAULT 'queued' NOT NULL,
	`attempts` integer DEFAULT 0 NOT NULL,
	`next_attempt_at` text,
	`last_error` text,
	`created_at` text NOT NULL,
	CONSTRAINT "outbox_kind" CHECK("outbox"."kind" IN ('upsert','delete')),
	CONSTRAINT "outbox_status" CHECK("outbox"."status" IN ('queued','in_flight','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_outbox_entity_queued` ON `outbox` (`entity`,`entity_id`) WHERE status = 'queued';--> statement-breakpoint
CREATE TABLE `payment_method_defaults` (
	`id` text PRIMARY KEY NOT NULL,
	`payment_method` text NOT NULL,
	`account_id` text NOT NULL,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	FOREIGN KEY (`account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "payment_method_defaults_method" CHECK("payment_method_defaults"."payment_method" IN ('UPI','CARD','CASH')),
	CONSTRAINT "payment_method_defaults_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_payment_method_defaults_method` ON `payment_method_defaults` (`payment_method`);--> statement-breakpoint
CREATE TABLE `recurring_transactions` (
	`id` text PRIMARY KEY NOT NULL,
	`type` text NOT NULL,
	`amount_paise` integer NOT NULL,
	`currency` text DEFAULT 'INR' NOT NULL,
	`description` text NOT NULL,
	`category_id` text,
	`payment_method` text,
	`from_account_id` text,
	`to_account_id` text,
	`income_source_id` text,
	`frequency` text NOT NULL,
	`day_of_month` integer,
	`start_on` text NOT NULL,
	`end_on` text,
	`next_occurrence_on` text NOT NULL,
	`approval_mode` text NOT NULL,
	`is_active` integer DEFAULT true NOT NULL,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	FOREIGN KEY (`category_id`) REFERENCES `categories`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`from_account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`to_account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`income_source_id`) REFERENCES `income_sources`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "recurring_amount" CHECK("recurring_transactions"."amount_paise" > 0),
	CONSTRAINT "recurring_monthly_day" CHECK("recurring_transactions"."frequency" <> 'MONTHLY' OR "recurring_transactions"."day_of_month" BETWEEN 1 AND 31),
	CONSTRAINT "recurring_transactions_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE TABLE `sync_meta` (
	`key` text PRIMARY KEY NOT NULL,
	`value` text
);
--> statement-breakpoint
CREATE TABLE `transactions` (
	`id` text PRIMARY KEY NOT NULL,
	`type` text NOT NULL,
	`status` text DEFAULT 'POSTED' NOT NULL,
	`amount_paise` integer NOT NULL,
	`currency` text DEFAULT 'INR' NOT NULL,
	`occurred_on` text NOT NULL,
	`occurred_at` text,
	`description` text NOT NULL,
	`notes` text,
	`category_id` text,
	`payment_method` text,
	`from_account_id` text,
	`to_account_id` text,
	`income_source_id` text,
	`trip_id` text,
	`recurring_transaction_id` text,
	`recurrence_occurrence_on` text,
	`refund_of_transaction_id` text,
	`source` text NOT NULL,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	FOREIGN KEY (`category_id`) REFERENCES `categories`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`from_account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`to_account_id`) REFERENCES `accounts`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`income_source_id`) REFERENCES `income_sources`(`id`) ON UPDATE no action ON DELETE no action,
	FOREIGN KEY (`trip_id`) REFERENCES `trips`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "tx_amount" CHECK("transactions"."amount_paise" > 0),
	CONSTRAINT "transactions_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE INDEX `ix_tx_date` ON `transactions` (`occurred_on`) WHERE deleted_at IS NULL;--> statement-breakpoint
CREATE INDEX `ix_tx_cat_date` ON `transactions` (`category_id`,`occurred_on`);--> statement-breakpoint
CREATE UNIQUE INDEX `ux_tx_occurrence` ON `transactions` (`recurring_transaction_id`,`recurrence_occurrence_on`) WHERE recurring_transaction_id IS NOT NULL;--> statement-breakpoint
CREATE TABLE `trips` (
	`id` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`start_on` text,
	`end_on` text,
	`notes` text,
	`version` integer DEFAULT 0 NOT NULL,
	`server_seq` integer,
	`sync_status` text DEFAULT 'pending' NOT NULL,
	`created_at` text NOT NULL,
	`updated_at` text NOT NULL,
	`deleted_at` text,
	CONSTRAINT "trips_sync_status" CHECK(sync_status IN ('pending','synced','failed'))
);
--> statement-breakpoint
CREATE UNIQUE INDEX `ux_trips_name` ON `trips` (lower("name")) WHERE deleted_at IS NULL;--> statement-breakpoint
CREATE TABLE `voice_drafts` (
	`id` text PRIMARY KEY NOT NULL,
	`transcript` text NOT NULL,
	`status` text NOT NULL,
	`proposals` text,
	`error` text,
	`created_at` text NOT NULL
);
