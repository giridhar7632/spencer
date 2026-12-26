import { useLocalSearchParams } from "expo-router";
import { QuickAddScreen } from "@/features/expenses-ui";

/** Quick add (no id) or edit (?id=...). Presented as a modal sheet; see _layout.tsx. */
export default function AddScreen() {
  const { id } = useLocalSearchParams<{ id?: string }>();
  return <QuickAddScreen key={id ?? "new"} id={id} />;
}
