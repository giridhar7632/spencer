import { useLocalSearchParams } from "expo-router";
import type { TransferPreset } from "@/features/entries";
import { AddFlow } from "@/features/entries-ui";
import { QuickAddScreen } from "@/features/expenses-ui";

/**
 * Add anything (Expense by default; ?kind=transfer&preset=withdraw opens a pre-filled transfer)
 * or edit an expense (?id=...). Presented as a modal sheet; see _layout.tsx.
 */
export default function AddScreen() {
  const { id, kind, preset } = useLocalSearchParams<{
    id?: string;
    kind?: "expense" | "income" | "transfer" | "investment";
    preset?: TransferPreset;
  }>();
  if (id) return <QuickAddScreen key={id} id={id} />;
  return <AddFlow key={`${kind ?? "expense"}-${preset ?? ""}`} initialKind={kind} preset={preset} />;
}
