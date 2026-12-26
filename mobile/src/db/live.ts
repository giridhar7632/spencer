/**
 * Live queries over the Store's synchronous reads. The screen re-renders whenever SQLite
 * reports a change to one of `tables` (the database is opened with enableChangeListener), and
 * `read` runs on every render. The reads are small indexed queries on the local database, so
 * this is cheaper than keeping a cache in sync. Same mechanism as Drizzle's useLiveQuery, but it
 * reuses the tested read functions in features/*.
 */
import { addDatabaseChangeListener } from "expo-sqlite";
import { useEffect, useState } from "react";

export function useLive<T>(read: () => T, tables: readonly string[]): T {
  const [, setChanges] = useState(0);
  const watched = tables.join(",");
  useEffect(() => {
    const names = watched.split(",");
    const subscription = addDatabaseChangeListener(({ tableName }) => {
      if (names.includes(tableName)) setChanges((n) => n + 1);
    });
    return () => subscription.remove();
  }, [watched]);
  return read();
}
