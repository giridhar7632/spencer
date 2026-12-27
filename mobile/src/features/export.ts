/**
 * "Export your data" on the phone: everything in the local database as a zip, made offline.
 * Same layout as the server's GET /me/export (backend/app/modules/privacy/export.py):
 *   README.txt, profile.json, data.json (every record, exact values) and one CSV per entity.
 * CSV cells a spreadsheet would run as a formula are escaped, like the server does.
 * The builder is pure and tested; `shareExport` writes the file and opens the share sheet.
 */
import { strToU8, zipSync } from "fflate";
import { isNull } from "drizzle-orm";
import type { SQLiteTable } from "drizzle-orm/sqlite-core";
import * as schema from "@/db/schema";
import type { Store } from "@/repositories";

/** Entity name -> table and file name (the server's entity names). */
const ENTITIES: readonly { entity: string; file: string; table: SQLiteTable & { deletedAt: unknown } }[] = [
  { entity: "account", file: "accounts", table: schema.accounts },
  { entity: "payment_method_default", file: "payment_method_defaults", table: schema.paymentMethodDefaults },
  { entity: "category", file: "categories", table: schema.categories },
  { entity: "trip", file: "trips", table: schema.trips },
  { entity: "income_source", file: "income_sources", table: schema.incomeSources },
  { entity: "recurring_transaction", file: "recurring_transactions", table: schema.recurringTransactions },
  { entity: "transaction", file: "transactions", table: schema.transactions },
];

// Same prefixes as backend/app/modules/imports/csv_io.py.
const FORMULA_PREFIXES = ["=", "+", "-", "@", "\t", "\r"];

/** Stop spreadsheets from treating a cell as a formula (CSV injection). */
export function escapeCell(value: string): string {
  return FORMULA_PREFIXES.some((p) => value.startsWith(p)) ? `'${value}` : value;
}

function cellText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/** RFC 4180: quote cells with commas, quotes or line breaks; double the quotes inside. */
function csvField(value: string): string {
  return /[",\n\r]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

export function toCsv(records: readonly Record<string, unknown>[]): string {
  const keys = [...new Set(records.flatMap((r) => Object.keys(r)))].sort();
  const columns = keys.includes("id") ? ["id", ...keys.filter((k) => k !== "id")] : keys;
  const lines = [columns.map(csvField).join(",")];
  for (const r of records) lines.push(columns.map((c) => csvField(escapeCell(cellText(r[c])))).join(","));
  return `${lines.join("\n")}\n`;
}

const snake = (key: string) => key.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);

function snakeKeys(row: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(row).map(([k, v]) => [snake(k), v]));
}

const README = (generated: string) => `Spencer data export (made on this phone)
Generated ${generated}.

profile.json   where this export came from
data.json      every record exactly as stored (amounts are in paise: 45000 = Rs 450)
*.csv          the same records as spreadsheets, one file per kind of record

Cells starting with = + - @ are prefixed with ' so spreadsheets don't run them as formulas.
`;

/** The export's files as text, keyed by path inside the zip. Deleted records are left out. */
export function exportFiles(store: Store, generated: Date = new Date()): Record<string, string> {
  const data: Record<string, Record<string, unknown>[]> = {};
  const files: Record<string, string> = {};
  for (const { entity, file, table } of ENTITIES) {
    const rows = store.db
      .select()
      .from(table)
      .where(isNull((table as unknown as typeof schema.accounts).deletedAt))
      .all() as Record<string, unknown>[];
    data[entity] = rows.map(snakeKeys);
    files[`${file}.csv`] = toCsv(data[entity]);
  }
  const at = generated.toISOString().replace(/\.\d{3}Z$/, "Z");
  return {
    "README.txt": README(at),
    "profile.json": JSON.stringify({ source: "phone", generated_at: at }, null, 2),
    "data.json": JSON.stringify(data, null, 2),
    ...files,
  };
}

export function exportZip(store: Store, generated: Date = new Date()): Uint8Array {
  const files = exportFiles(store, generated);
  return zipSync(Object.fromEntries(Object.entries(files).map(([name, text]) => [name, strToU8(text)])), { level: 6 });
}

export function exportFileName(today: string): string {
  return `spencer-export-${today}.zip`;
}
