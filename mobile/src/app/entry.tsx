import { useLocalSearchParams } from "expo-router";
import type { EntryKind, TransferPreset } from "@/features/entries";
import { EntryScreen } from "@/features/entries-ui";

/**
 * Income, transfer, investment or refund, new (?kind=...) or edited (?id=...).
 * Presented as a modal sheet; see _layout.tsx.
 */
export default function Entry() {
  const { id, kind, preset, refundOf } = useLocalSearchParams<{
    id?: string;
    kind?: EntryKind;
    preset?: TransferPreset;
    refundOf?: string;
  }>();
  return <EntryScreen key={id ?? `${kind}-${preset ?? ""}-${refundOf ?? ""}`} id={id} kind={kind} preset={preset} refundOf={refundOf} />;
}
