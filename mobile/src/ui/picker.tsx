/**
 * Bottom sheets and the pickers built on them, in the app's own style.
 *
 * BottomSheet: the dimmed backdrop fades in while only the sheet slides up (a Modal with
 * animationType="slide" would slide the dark backdrop up with it). With Reduce Motion on, the
 * sheet fades instead of sliding.
 *
 * CustomActionSheetPicker keeps the props of the supplied component; options may now carry an
 * icon and be split into titled sections. CalendarSheet is a month calendar for picking a day.
 */
import * as Haptics from "expo-haptics";
import { type ReactNode, useState } from "react";
import {
  AccessibilityInfo,
  Animated,
  Easing,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import {
  addMonths,
  calendarWeeks,
  longDateLabel,
  monthLabel,
  monthOf,
} from "@/domain/dates";
import { CancelIcon, ChevronIcon, TickIcon } from "./icons";
import { fonts, motion, radius, space, useTheme } from "./theme";

// ---- bottom sheet ----------------------------------------------------------------------------

export function BottomSheet({
  visible,
  onClose,
  title,
  children,
}: {
  visible: boolean;
  onClose: () => void;
  title: string;
  /** Content, or a function that gets `close` (animates out, then calls onClose). */
  children: ReactNode | ((close: () => void) => ReactNode);
}) {
  const { colors, dark } = useTheme();
  const insets = useSafeAreaInsets();
  const { height } = useWindowDimensions();
  const [progress] = useState(() => new Animated.Value(0));
  const [slide, setSlide] = useState(true);

  const open = () => {
    progress.setValue(0);
    void AccessibilityInfo.isReduceMotionEnabled().then((reduce) => {
      setSlide(!reduce);
      Animated.timing(progress, {
        toValue: 1,
        duration: motion.slow,
        easing: Easing.bezier(0.32, 0.72, 0, 1), // iOS sheet curve
        useNativeDriver: true,
      }).start();
    });
  };
  const close = () => {
    Animated.timing(progress, {
      toValue: 0,
      duration: motion.base,
      easing: Easing.out(Easing.cubic),
      useNativeDriver: true,
    }).start(() => onClose());
  };

  return (
    <Modal visible={visible} transparent animationType="none" statusBarTranslucent onShow={open} onRequestClose={close}>
      <Animated.View style={[StyleSheet.absoluteFill, { backgroundColor: dark ? "rgba(0,0,0,0.6)" : "rgba(0,0,0,0.35)", opacity: progress }]}>
        <Pressable style={styles.fill} accessibilityRole="button" accessibilityLabel="Close" onPress={close} />
      </Animated.View>
      <View style={styles.anchor} pointerEvents="box-none">
        <Animated.View
          accessibilityViewIsModal
          style={[
            styles.sheet,
            {
              backgroundColor: dark ? colors.surface : colors.background,
              maxHeight: height * 0.85,
              paddingBottom: Math.max(insets.bottom, 12) + 8,
              opacity: slide ? 1 : progress,
              transform: slide
                ? [{ translateY: progress.interpolate({ inputRange: [0, 1], outputRange: [height * 0.6, 0] }) }]
                : [],
            },
          ]}
        >
          <View style={[styles.grabber, { backgroundColor: colors.border }]} />
          <View style={styles.sheetHeader}>
            <Text textBreakStrategy="simple" style={[styles.sheetTitle, { color: colors.heading }]} accessibilityRole="header" numberOfLines={1}>
              {title}
            </Text>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Close"
              onPress={close}
              style={({ pressed }) => [styles.roundButton, { backgroundColor: colors.surfaceMuted, opacity: pressed ? 0.7 : 1 }]}
            >
              <CancelIcon size={18} color={colors.text} />
            </Pressable>
          </View>
          {typeof children === "function" ? children(close) : children}
        </Animated.View>
      </View>
    </Modal>
  );
}

// ---- option list -----------------------------------------------------------------------------

export interface Option {
  label: string;
  value: string;
  icon?: ReactNode;
  /** One line under the label explaining the choice. */
  hint?: string;
}

export interface OptionSection {
  title?: string;
  options: Option[];
}

/** A rounded list of choices with a checkmark on the selected one. */
export function OptionList({
  sections,
  value,
  onSelect,
}: {
  sections: OptionSection[];
  value: string;
  onSelect: (value: string) => void;
}) {
  const { colors } = useTheme();
  return (
    <ScrollView contentContainerStyle={styles.listContent} showsVerticalScrollIndicator={false}>
      {sections.map((section, s) => (
        <View key={section.title ?? s} style={styles.section}>
          {section.title ? (
            <Text textBreakStrategy="simple" style={[styles.sectionTitle, { color: colors.textMuted }]} accessibilityRole="header">
              {section.title.toUpperCase()}
            </Text>
          ) : null}
          <View style={[styles.group, { backgroundColor: colors.surfaceMuted }]} accessibilityRole="radiogroup">
            {section.options.map((option, i) => {
              const selected = option.value === value;
              return (
                <Pressable
                  key={option.value}
                  accessibilityRole="radio"
                  accessibilityState={{ selected }}
                  accessibilityLabel={option.hint ? `${option.label}. ${option.hint}` : option.label}
                  onPress={() => onSelect(option.value)}
                  style={({ pressed }) => [styles.option, (pressed || selected) && { backgroundColor: selected ? colors.accentSoft : colors.border }]}
                >
                  {option.icon}
                  <View
                    style={[
                      styles.optionBody,
                      i < section.options.length - 1 && { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.border },
                    ]}
                  >
                    <View style={styles.fill}>
                      <Text textBreakStrategy="simple" style={[styles.optionLabel, { color: selected ? colors.onAccentSoft : colors.text }, selected && styles.optionStrong]} numberOfLines={1}>
                        {option.label}
                      </Text>
                      {option.hint ? (
                        <Text textBreakStrategy="simple" style={[styles.optionHint, { color: colors.textMuted }]} numberOfLines={2}>
                          {option.hint}
                        </Text>
                      ) : null}
                    </View>
                    {selected ? <TickIcon size={18} color={colors.accent} /> : null}
                  </View>
                </Pressable>
              );
            })}
          </View>
        </View>
      ))}
    </ScrollView>
  );
}

// ---- picker ----------------------------------------------------------------------------------

interface CustomPickerProps {
  label: string;
  value: string;
  options: Option[];
  onValueChange: (value: string) => void;
  accentColor?: string;
  /** Show the options in titled groups instead of one list (e.g. Recent / All). */
  sections?: OptionSection[];
  /** Replace the default trigger (a bordered row) with your own, e.g. a field with an icon. */
  renderTrigger?: (open: () => void, selectedLabel: string) => ReactNode;
}

export function CustomActionSheetPicker({ label, value, options, onValueChange, sections, renderTrigger }: CustomPickerProps) {
  const { colors } = useTheme();
  const [visible, setVisible] = useState(false);
  const all = sections ? sections.flatMap((s) => s.options) : options;
  const selectedLabel = all.find((o) => o.value === value)?.label ?? "Select...";
  const open = () => {
    Haptics.selectionAsync().catch(() => {});
    setVisible(true);
  };
  return (
    <>
      {renderTrigger ? (
        renderTrigger(open, selectedLabel)
      ) : (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`${label}: ${selectedLabel}`}
          accessibilityHint="Opens a list to choose from"
          onPress={open}
          style={({ pressed }) => [styles.trigger, { backgroundColor: pressed ? colors.surfaceMuted : colors.input, borderColor: colors.inputBorder }]}
        >
          <Text textBreakStrategy="simple" style={[styles.optionText, styles.optionStrong, { color: colors.text }]} numberOfLines={1}>
            {selectedLabel}
          </Text>
          <ChevronIcon direction="down" size={18} color={colors.textMuted} />
        </Pressable>
      )}
      <BottomSheet visible={visible} onClose={() => setVisible(false)} title={label}>
        {(close) => (
          <OptionList
            sections={sections ?? [{ options }]}
            value={value}
            onSelect={(next) => {
              Haptics.selectionAsync().catch(() => {});
              onValueChange(next);
              close();
            }}
          />
        )}
      </BottomSheet>
    </>
  );
}

// ---- calendar --------------------------------------------------------------------------------

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/**
 * A month calendar in a bottom sheet. Days after `maxDate` are disabled and the month arrows
 * stop at `maxDate`'s month. Tapping a day picks it and closes the sheet.
 */
export function CalendarSheet({
  visible,
  value,
  maxDate,
  today,
  onSelect,
  onClose,
}: {
  visible: boolean;
  value: string;
  maxDate: string;
  today: string;
  onSelect: (isoDate: string) => void;
  onClose: () => void;
}) {
  const { colors } = useTheme();
  const [month, setMonth] = useState(monthOf(value));
  const lastMonth = monthOf(maxDate);
  const canGoForward = month < lastMonth;
  const canGoBack = month > "1990-01";
  return (
    <BottomSheet visible={visible} onClose={onClose} title="Date">
      {(close) => (
        <View style={styles.calendar}>
          <View style={styles.monthRow}>
            <Text textBreakStrategy="simple" style={[styles.monthTitle, { color: colors.text }]} accessibilityRole="header" accessibilityLiveRegion="polite">
              {monthLabel(month)}
            </Text>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Previous month"
              accessibilityState={{ disabled: !canGoBack }}
              disabled={!canGoBack}
              onPress={() => setMonth((m) => addMonths(m, -1))}
              style={({ pressed }) => [styles.roundButton, { backgroundColor: colors.surfaceMuted, opacity: !canGoBack ? 0.4 : pressed ? 0.7 : 1 }]}
            >
              <ChevronIcon direction="left" size={20} color={colors.text} />
            </Pressable>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Next month"
              accessibilityState={{ disabled: !canGoForward }}
              disabled={!canGoForward}
              onPress={() => setMonth((m) => addMonths(m, 1))}
              style={({ pressed }) => [styles.roundButton, { backgroundColor: colors.surfaceMuted, opacity: !canGoForward ? 0.4 : pressed ? 0.7 : 1 }]}
            >
              <ChevronIcon direction="right" size={20} color={colors.text} />
            </Pressable>
          </View>
          <View style={styles.week}>
            {WEEKDAYS.map((d) => (
              <Text textBreakStrategy="simple" key={d} style={[styles.weekday, { color: colors.textMuted }]} importantForAccessibility="no" accessibilityElementsHidden>
                {d}
              </Text>
            ))}
          </View>
          {calendarWeeks(month).map((week, w) => (
            <View key={w} style={styles.week}>
              {week.map((day, d) => {
                if (!day) return <View key={d} style={styles.dayCell} />;
                const selected = day === value;
                const disabled = day > maxDate;
                const isToday = day === today;
                return (
                  <Pressable
                    key={day}
                    accessibilityRole="button"
                    accessibilityLabel={`${longDateLabel(day)}${isToday ? ", today" : ""}`}
                    accessibilityState={{ selected, disabled }}
                    disabled={disabled}
                    onPress={() => {
                      Haptics.selectionAsync().catch(() => {});
                      onSelect(day);
                      close();
                    }}
                    style={styles.dayCell}
                  >
                    <View style={[styles.dayCircle, selected && { backgroundColor: colors.primary }, !selected && isToday && { backgroundColor: colors.accentSoft }]}>
                      <Text textBreakStrategy="simple"
                        style={[
                          styles.dayText,
                          { color: selected ? colors.onPrimary : isToday ? colors.onAccentSoft : colors.text },
                          (selected || isToday) && styles.dayStrong,
                          disabled && { opacity: 0.3 },
                        ]}
                      >
                        {Number(day.slice(8, 10))}
                      </Text>
                    </View>
                  </Pressable>
                );
              })}
            </View>
          ))}
        </View>
      )}
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  anchor: { flex: 1, justifyContent: "flex-end" },
  sheet: { width: "100%", borderTopLeftRadius: radius.xl, borderTopRightRadius: radius.xl, borderCurve: "continuous" },
  grabber: { alignSelf: "center", width: 40, height: 5, borderRadius: 3, marginTop: space.sm },
  sheetHeader: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingTop: space.md, paddingBottom: space.md },
  sheetTitle: { flex: 1, fontFamily: fonts.heading, fontSize: 18, lineHeight: 24 },
  roundButton: { width: 40, height: 40, borderRadius: 20, alignItems: "center", justifyContent: "center" },
  listContent: { paddingHorizontal: space.xl, paddingBottom: space.sm, gap: space.lg },
  section: { gap: space.sm },
  sectionTitle: { fontFamily: fonts.headingSemi, fontSize: 12, letterSpacing: 1.2 },
  group: { borderRadius: radius.md, borderCurve: "continuous", overflow: "hidden" },
  option: { flexDirection: "row", alignItems: "center", gap: space.md, paddingLeft: space.md },
  optionBody: { flex: 1, flexDirection: "row", alignItems: "center", minHeight: 52, paddingRight: space.lg, gap: space.sm },
  optionText: { flex: 1, fontFamily: fonts.body, fontSize: 17 },
  optionLabel: { fontFamily: fonts.body, fontSize: 17 },
  optionStrong: { fontFamily: fonts.bodyStrong },
  optionHint: { fontFamily: fonts.body, fontSize: 14, lineHeight: 19, marginTop: 1 },
  trigger: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: 52, paddingHorizontal: space.lg, borderRadius: radius.md, borderCurve: "continuous", borderWidth: 1 },
  calendar: { paddingHorizontal: space.md, paddingBottom: space.sm },
  monthRow: { flexDirection: "row", alignItems: "center", gap: space.sm, paddingHorizontal: space.sm, paddingBottom: space.md },
  monthTitle: { flex: 1, fontFamily: fonts.heading, fontSize: 17 },
  week: { flexDirection: "row" },
  weekday: { flex: 1, textAlign: "center", fontFamily: fonts.bodyStrong, fontSize: 13, paddingVertical: space.xs },
  dayCell: { flex: 1, height: 46, alignItems: "center", justifyContent: "center" },
  dayCircle: { width: 40, height: 40, borderRadius: 20, alignItems: "center", justifyContent: "center" },
  dayText: { fontFamily: fonts.body, fontSize: 18 },
  dayStrong: { fontFamily: fonts.bodyBold },
});
