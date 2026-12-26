import { drizzle } from "drizzle-orm/expo-sqlite";
import { getRandomBytes } from "expo-crypto";
import { openDatabaseSync } from "expo-sqlite";

import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { type Clock, type Database, Store } from "@/repositories";

// enableChangeListener lets screens re-render when rows change (Drizzle's useLiveQuery).
const sqlite = openDatabaseSync("spencer.db", { enableChangeListener: true });
sqlite.execSync("PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;");

export const db = drizzle(sqlite, { schema });

export const systemClock: Clock = {
  now: () => new Date().toISOString(),
  newId: () => uuid7(getRandomBytes),
};

export const store = new Store(db as unknown as Database, systemClock);
