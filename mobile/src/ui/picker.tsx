/**
 * CustomActionSheetPicker (ported from the supplied component: same props and iOS-style
 * bottom sheet; NativeWind classes replaced by StyleSheet and theme tokens).
 */
import * as Haptics from "expo-haptics";
import React, { useState } from "react";
import { Modal, Pressable, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { ChevronIcon, TickIcon } from "./icons";
import { fonts, useTheme } from "./theme";

interface Option {
  label: string;
  value: string;
}

interface CustomPickerProps {
  label: string;
  value: string;
  options: Option[];
  onValueChange: (value: string) => void;
  accentColor?: string;
}

export function CustomActionSheetPicker({ label, value, options, onValueChange, accentColor }: CustomPickerProps) {
  const { colors, dark } = useTheme();
  const insets = useSafeAreaInsets();
  const [visible, setVisible] = useState(false);
  const accent = accentColor ?? colors.accent;
  const selectedLabel = options.find((o) => o.value === value)?.label ?? "Select...";
  const sheet = dark ? "#1C1C1E" : "#F2F2F7"; // iOS grouped backgrounds
  const card = dark ? "#2C2C2E" : "#FFFFFF";
  const divider = dark ? "#38383A" : "#E5E5E5";
  const text = dark ? "#FFFFFF" : "#000000";

  const select = (next: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    onValueChange(next);
    setVisible(false);
  };

  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${label}: ${selectedLabel}`}
        accessibilityHint="Opens a list to choose from"
        onPress={() => {
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
          setVisible(true);
        }}
        style={({ pressed }) => [styles.trigger, { backgroundColor: card, borderColor: divider, opacity: pressed ? 0.7 : 1 }]}
      >
        <Text style={[styles.value, { color: text }]}>{selectedLabel}</Text>
        <ChevronIcon direction="down" size={20} color={dark ? "#A3A3A3" : "#737373"} />
      </Pressable>

      <Modal visible={visible} transparent animationType="slide" onRequestClose={() => setVisible(false)}>
        <View style={[styles.backdrop, { backgroundColor: dark ? "rgba(0,0,0,0.6)" : "rgba(0,0,0,0.4)" }]}>
          <Pressable style={styles.fill} accessibilityLabel="Close" onPress={() => setVisible(false)} />
          <View style={[styles.sheet, { backgroundColor: sheet, paddingBottom: Math.max(insets.bottom, 16) + 16 }]}>
            <View style={styles.grabber} />
            <View style={styles.sheetHeader}>
              <Text style={[styles.sheetTitle, { color: text }]} accessibilityRole="header">
                Select {label}
              </Text>
              <Pressable accessibilityRole="button" hitSlop={10} onPress={() => setVisible(false)}>
                <Text style={[styles.done, { color: accent }]}>Done</Text>
              </Pressable>
            </View>
            <View style={[styles.list, { backgroundColor: card }]}>
              {options.map((option, i) => {
                const selected = option.value === value;
                return (
                  <Pressable
                    key={option.value}
                    accessibilityRole="radio"
                    accessibilityState={{ selected }}
                    onPress={() => select(option.value)}
                    style={({ pressed }) => [
                      styles.option,
                      i < options.length - 1 && { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: divider },
                      { opacity: pressed ? 0.7 : 1 },
                    ]}
                  >
                    <Text style={[styles.value, { color: selected ? accent : text }]}>{option.label}</Text>
                    {selected ? <TickIcon size={20} color={accent} /> : null}
                  </Pressable>
                );
              })}
            </View>
          </View>
        </View>
      </Modal>
    </>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  trigger: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", padding: 16, borderRadius: 12, borderWidth: 1 },
  value: { fontFamily: fonts.bodyMedium, fontSize: 16 },
  backdrop: { flex: 1, justifyContent: "flex-end" },
  sheet: { width: "100%", borderTopLeftRadius: 24, borderTopRightRadius: 24, paddingTop: 8, paddingHorizontal: 16 },
  grabber: { alignSelf: "center", width: 48, height: 6, borderRadius: 3, backgroundColor: "#A3A3A3", opacity: 0.5, marginVertical: 8 },
  sheetHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: 16, paddingHorizontal: 8 },
  sheetTitle: { fontFamily: fonts.heading, fontSize: 20 },
  done: { fontFamily: fonts.bodyStrong, fontSize: 16 },
  list: { borderRadius: 16, overflow: "hidden" },
  option: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", padding: 16 },
});
