/** Task 16 on the phone: the offline data export. */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import { strFromU8, unzipSync } from "fflate";
import * as schema from "@/db/schema";
import { uuid7 } from "@/domain/ids";
import { escapeCell, exportFileName, exportFiles, exportZip, toCsv } from "@/features/export";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import { type Database, Store } from "@/repositories";

const TODAY = "2026-08-17";

function onboarded(): Store {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = Date.parse(`${TODAY}T06:00:00Z`);
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  saveCategories(store, saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY));
  return store;
}

const ENTITY_FILES = [
  "accounts.csv",
  "payment_method_defaults.csv",
  "categories.csv",
  "trips.csv",
  "income_sources.csv",
  "recurring_transactions.csv",
  "transactions.csv",
];

test("cells a spreadsheet would run are escaped, like the server does", () => {
  for (const risky of ["=SUM(A1)", "+1", "-9000", "@cmd", "\tx", "\rx"]) expect(escapeCell(risky)).toBe(`'${risky}`);
  expect(escapeCell("Lunch")).toBe("Lunch");
  expect(toCsv([{ name: 'He said "hi", ok', id: "1", n: null, on: true }])).toBe('id,n,name,on\n1,,"He said ""hi"", ok",true\n');
});

test("the zip holds every entity, without deleted records, and the exact values in JSON", () => {
  const store = onboarded();
  const food = store.categories().find((c) => c.name === "Food")!;
  const bank = store.paymentDefaults().UPI!;
  const lunch = store.save("transaction", {
    type: "EXPENSE",
    status: "POSTED",
    amountPaise: 45_000,
    occurredOn: TODAY,
    description: "=HYPERLINK(evil)",
    categoryId: food.id,
    paymentMethod: "UPI",
    fromAccountId: bank,
    source: "MANUAL",
  });
  const gone = store.save("transaction", {
    type: "EXPENSE",
    status: "POSTED",
    amountPaise: 1_000,
    occurredOn: TODAY,
    description: "gone",
    categoryId: food.id,
    paymentMethod: "UPI",
    fromAccountId: bank,
    source: "MANUAL",
  });
  store.remove("transaction", gone.id);
  store.save("trip", { name: "Goa" });

  const zip = unzipSync(exportZip(store, new Date("2026-08-17T10:00:00Z")));
  expect(Object.keys(zip).sort()).toEqual(["README.txt", "data.json", "profile.json", ...ENTITY_FILES].sort());
  expect(strFromU8(zip["README.txt"]!)).toContain("Generated 2026-08-17T10:00:00Z.");

  const data = JSON.parse(strFromU8(zip["data.json"]!));
  expect(Object.keys(data)).toEqual([
    "account",
    "payment_method_default",
    "category",
    "trip",
    "income_source",
    "recurring_transaction",
    "transaction",
  ]);
  expect(data.account).toHaveLength(4);
  expect(data.payment_method_default).toHaveLength(3);
  expect(data.trip).toHaveLength(1);
  expect(data.transaction).toEqual([
    expect.objectContaining({ id: lunch.id, amount_paise: 45_000, description: "=HYPERLINK(evil)", category_id: food.id }),
  ]);
  const csv = strFromU8(zip["transactions.csv"]!).split("\n");
  expect(csv[0]!.startsWith("id,")).toBe(true);
  expect(csv[1]).toContain("'=HYPERLINK(evil)");
  expect(csv.filter(Boolean)).toHaveLength(2); // header + the one live row
});

test("an empty phone still exports every file", () => {
  const sqlite = new BetterSqlite3(":memory:");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  const store = new Store(db as unknown as Database, { now: () => new Date().toISOString(), newId: () => uuid7((n) => randomBytes(n)) });
  const files = exportFiles(store);
  for (const f of ENTITY_FILES) expect(files[f]).toBe("\n");
  expect(exportFileName("2026-08-17")).toBe("spencer-export-2026-08-17.zip");
});
