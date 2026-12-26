import { useLocalSearchParams } from "expo-router";
import { RuleEditorScreen } from "@/features/recurring-ui";

/** New regular payment, or edit one (?id=...). Presented as a modal sheet; see _layout.tsx. */
export default function Recurring() {
  const { id } = useLocalSearchParams<{ id?: string }>();
  return <RuleEditorScreen key={id ?? "new"} id={id} />;
}
