/**
 * Small shared components, kept in one file. Buttons, text inputs, switches and pickers live
 * in their own files (button.tsx, form-input.tsx, switch.tsx, picker.tsx) and are re-exported
 * here, so screens import everything from "@/ui/components".
 */
import * as Haptics from "expo-haptics";
import { type ReactNode, useEffect, useState } from "react";
import {
  AccessibilityInfo,
  Animated,
  Easing,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  type TextProps,
  useWindowDimensions,
  View,
  type ViewStyle,
} from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";

import { CATEGORY_INK } from "@/domain/seed";

import { KeyboardAvoidingView, KeyboardEvents } from "react-native-keyboard-controller";
import Button from "./button";
import FormInput, { type FormInputProps } from "./form-input";
import { CategoryIcon, TickIcon } from "./icons";
import { CustomSwitch } from "./switch";
import { cardShadow, fonts, iconSize, minTouch, motion, radius, space, type, useTheme } from "./theme";

export { default as Button, Spinner } from "./button";
export { default as FormInput } from "./form-input";
export { BottomSheet, CalendarSheet, CustomActionSheetPicker as Picker, OptionList } from "./picker";
export { CustomSwitch as Switch } from "./switch";

const TRACK_PAD = 3;

// ---- text ----------------------------------------------------------------------------------------

type Variant = keyof typeof type;

export function Txt({
  variant = "body",
  muted,
  color,
  style,
  numeric,
  ...props
}: TextProps & { variant?: Variant; muted?: boolean; color?: string; numeric?: boolean }) {
  const { colors } = useTheme();
  const isHeading = variant === "display" || variant === "title" || variant === "heading";
  return (
    <Text
      textBreakStrategy="simple"
      {...props}
      style={[
        type[variant],
        { color: color ?? (muted ? colors.textMuted : isHeading ? colors.heading : colors.text) },
        numeric && { fontVariant: ["tabular-nums"] },
        style,
      ]}
    />
  );
}

// ---- layout ----------------------------------------------------------------------------------

/** A screen with safe areas, keyboard avoidance and an optional pinned footer (CTA bar). */
export function Screen({
  children,
  header,
  footer,
  scroll = true,
}: {
  children: ReactNode;
  header?: ReactNode;
  footer?: ReactNode;
  /** false = a fixed one-screen layout (content fills the space between header and footer). */
  scroll?: boolean;
}) {
  const { colors } = useTheme();
  return (
    <SafeAreaView style={[styles.fill, { backgroundColor: colors.background }]} edges={["top", "bottom"]}>
      <KeyboardAvoidingView style={styles.fill} behavior="padding">
        {header}
        {scroll ? (
          <ScrollView
            style={styles.fill}
            contentContainerStyle={styles.content}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            {children}
          </ScrollView>
        ) : (
          <View style={[styles.fill, styles.content]}>{children}</View>
        )}
        {footer ? <View style={[styles.footer, { backgroundColor: colors.background }]}>{footer}</View> : null}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

/** A grouped surface: neutral-100 fill in light mode, a raised surface in dark mode. */
export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  const { colors, dark } = useTheme();
  return (
    <View style={[styles.card, { backgroundColor: dark ? colors.surface : colors.surfaceMuted }, dark && cardShadow(colors, dark), style]}>
      {children}
    </View>
  );
}

export function Gap({ size = "lg" }: { size?: keyof typeof space }) {
  return <View style={{ height: space[size] }} />;
}

// ---- inputs --------------------------------------------------------------------------------

/** FormInput with this app's defaults: medium height, label above, hint below. */
export function Field({
  hint,
  prefix,
  style,
  ...props
}: Omit<FormInputProps, "style" | "containerStyle" | "helperText"> & {
  label: string;
  hint?: string;
  prefix?: string;
  style?: ViewStyle;
}) {
  const { colors } = useTheme();
  return (
    <FormInput
      size="md"
      {...props}
      helperText={hint}
      containerStyle={style}
      leftIcon={
        prefix ? (
          <Text textBreakStrategy="simple" style={[styles.prefix, { color: colors.textMuted }]} accessibilityElementsHidden importantForAccessibility="no">
            {prefix}
          </Text>
        ) : undefined
      }
    />
  );
}

/** Rupee amount input: decimal keypad, ₹ prefix, tabular digits. The caller parses the text. */
export function AmountField(props: Omit<Parameters<typeof Field>[0], "keyboardType" | "prefix">) {
  return <Field {...props} prefix="₹" keyboardType="decimal-pad" inputMode="decimal" />;
}

export function SwitchRow({
  label,
  description,
  value,
  onValueChange,
}: {
  label: string;
  description?: string;
  value: boolean;
  onValueChange: (next: boolean) => void;
}) {
  return (
    <View style={styles.switchRow}>
      <View style={styles.fill}>
        <Txt variant="bodyStrong">{label}</Txt>
        {description ? (
          <Txt variant="caption" muted>
            {description}
          </Txt>
        ) : null}
      </View>
      <CustomSwitch accessibilityLabel={label} value={value} onValueChange={onValueChange} />
    </View>
  );
}

// ---- small controls --------------------------------------------------------------------------

/** A round icon button with a 48pt hit area. `label` is announced by screen readers. */
export function IconButton({ icon, label, onPress }: { icon: ReactNode; label: string; onPress: () => void }) {
  const { colors } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={({ pressed }) => [
        styles.iconButton,
        { backgroundColor: colors.surfaceMuted, opacity: pressed ? 0.7 : 1 },
      ]}
    >
      {icon}
    </Pressable>
  );
}

/**
 * Two or three mutually exclusive options (radio semantics). A white thumb slides to the
 * selected option (spring, about 250 ms); with reduced motion it moves without animating.
 */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: readonly { value: T; label: string }[];
  value: T;
  onChange: (next: T) => void;
  label: string;
}) {
  const { colors, dark } = useTheme();
  const [width, setWidth] = useState(0);
  const index = Math.max(0, options.findIndex((o) => o.value === value));
  const [position] = useState(() => new Animated.Value(index));
  const segment = width > 0 ? (width - TRACK_PAD * 2) / options.length : 0;

  useEffect(() => {
    let cancelled = false;
    void AccessibilityInfo.isReduceMotionEnabled().then((reduce) => {
      if (cancelled) return;
      if (reduce) position.setValue(index);
      else Animated.spring(position, { toValue: index, useNativeDriver: true, speed: 18, bounciness: 4 }).start();
    });
    return () => {
      cancelled = true;
    };
  }, [index, position]);

  return (
    <View
      accessibilityRole="radiogroup"
      accessibilityLabel={label}
      onLayout={(e) => setWidth(e.nativeEvent.layout.width)}
      style={[styles.segmented, { backgroundColor: dark ? colors.surfaceMuted : "#EBEBEB" }]}
    >
      {segment > 0 ? (
        <Animated.View
          pointerEvents="none"
          style={[
            styles.thumb,
            { width: segment, backgroundColor: dark ? "#2C2C2F" : "#FFFFFF" },
            !dark && cardShadow(colors, false),
            { transform: [{ translateX: Animated.multiply(position, segment) }] },
          ]}
        />
      ) : null}
      {options.map((option) => {
        const selected = option.value === value;
        return (
          <Pressable
            key={option.value}
            accessibilityRole="radio"
            accessibilityState={{ selected }}
            onPress={() => {
              if (selected) return;
              Haptics.selectionAsync().catch(() => {});
              onChange(option.value);
            }}
            style={styles.segment}
          >
            <Txt variant="label" color={selected ? colors.text : colors.textMuted}>
              {option.label}
            </Txt>
          </Pressable>
        );
      })}
    </View>
  );
}

/** Category color identifies the label; the checkbox indicates inclusion. */
export function CategoryChip({
  name,
  icon,
  color,
  selected,
  onPress,
}: {
  name: string;
  icon: string | null;
  color: string | null;
  selected: boolean;
  onPress: () => void;
}) {
  const { colors } = useTheme();
  const { width, fontScale } = useWindowDimensions();
  return (
    <Pressable
      accessibilityRole="checkbox"
      accessibilityState={{ checked: selected }}
      accessibilityLabel={name}
      onPress={() => {
        Haptics.selectionAsync().catch(() => {});
        onPress();
      }}
      style={({ pressed }) => [
        styles.chip,
        {
          width: width < 350 || fontScale > 1.3 ? "100%" : "48.5%",
          backgroundColor: pressed ? colors.border : colors.surfaceMuted,
        },
      ]}
    >
      <View style={styles.chipTop}>
        <IconBadge icon={icon} color={color} category size="xs" />
        <View
          style={[
            styles.chipCheck,
            { borderColor: selected ? colors.accent : colors.textMuted, backgroundColor: selected ? colors.accent : "transparent" },
          ]}
        >
          {selected && <TickIcon size={14} color={colors.onAccent} />}
        </View>
      </View>
      <Txt variant="label" numberOfLines={2}>
        {name}
      </Txt>
    </Pressable>
  );
}

/**
 * A rounded-square tile holding an icon. Decorative: hidden from screen readers.
 * `category` = solid category colour with the dark icon on top (category tiles and every
 * transaction row). Otherwise a soft tint of `color`.
 */
export function IconBadge({
  icon,
  color,
  category,
  size = "md",
  children,
}: {
  icon?: string | null;
  color?: string | null;
  category?: boolean;
  size?: "xs" | "sm" | "md" | "lg";
  children?: ReactNode;
}) {
  const { colors } = useTheme();
  const box = { xs: 28, sm: 36, md: 44, lg: 72 }[size];
  const glyph = { xs: 16, sm: iconSize.sm, md: iconSize.md, lg: iconSize.xl }[size];
  const tint = color ?? colors.accent;
  return (
    <View
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={{
        width: box,
        height: box,
        borderRadius: Math.round(box * 0.3),
        borderCurve: "continuous",
        backgroundColor: category ? tint : `${tint}1F`,
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      {children ?? <CategoryIcon name={icon} color={category ? CATEGORY_INK : tint} size={glyph} />}
    </View>
  );
}

/** Segmented progress bar for multi-step flows. */
export function StepBar({ count, index }: { count: number; index: number }) {
  const { colors, dark } = useTheme();
  return (
    <View
      accessible
      accessibilityRole="progressbar"
      accessibilityLabel="Onboarding progress"
      accessibilityValue={{ min: 1, max: count, now: index + 1, text: `Step ${index + 1} of ${count}` }}
      style={styles.stepBar}
    >
      {Array.from({ length: count }, (_, i) => (
        <View
          key={i}
          style={[styles.stepSegment, { backgroundColor: i <= index ? colors.accent : dark ? "#2A2A2E" : "#E5E5E5" }]}
        />
      ))}
    </View>
  );
}
/** A filter or shortcut pill. Selected = solid primary with white text, so it never relies on a thin border. */
export function FilterChip({ label, selected, onPress, icon }: { label: string; selected: boolean; onPress: () => void; icon?: ReactNode }) {
  const { colors } = useTheme();
  return (
    <Pressable
      accessibilityRole="radio"
      accessibilityState={{ selected }}
      accessibilityLabel={label}
      hitSlop={{ top: 4, bottom: 4 }}
      onPress={onPress}
      style={({ pressed }) => [
        styles.filterChip,
        { backgroundColor: selected ? colors.primary : pressed ? colors.border : colors.surfaceMuted },
      ]}
    >
      {icon}
      <Txt variant="label" color={selected ? colors.onPrimary : colors.text}>
        {label}
      </Txt>
    </Pressable>
  );
}

/** Whether the on-screen keyboard is showing (iOS reports it before it moves, Android after). */
export function useKeyboardVisible(): boolean {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    // "Will" events on both platforms (keyboard-controller adds them on Android), so the number
    // pad steps aside as the keyboard starts to rise instead of after it has covered the pad.
    const a = KeyboardEvents.addListener("keyboardWillShow", () => setVisible(true));
    const b = KeyboardEvents.addListener("keyboardWillHide", () => setVisible(false));
    return () => {
      a.remove();
      b.remove();
    };
  }, []);
  return visible;
}

// ---- toast -------------------------------------------------------------------------------------

interface ToastMessage {
  id: number;
  text: string;
  action?: { label: string; onPress: () => void };
}
let toastListener: ((toast: ToastMessage) => void) | null = null;
let toastId = 0;
const TOAST_MS = 5000;

/** Show a short message at the bottom of the screen, optionally with one action (Undo). */
export function showToast(text: string, action?: ToastMessage["action"]): void {
  toastListener?.({ id: ++toastId, text, action });
}

/** Mounted once in the root layout. Fades in and out (no movement), stays for 5 seconds. */
export function ToastHost() {
  const { dark } = useTheme();
  const insets = useSafeAreaInsets();
  const [toast, setToast] = useState<ToastMessage | null>(null);
  const [opacity] = useState(() => new Animated.Value(0));
  useEffect(() => {
    toastListener = setToast;
    return () => {
      toastListener = null;
    };
  }, []);
  useEffect(() => {
    if (!toast) return;
    AccessibilityInfo.announceForAccessibility(toast.action ? `${toast.text} ${toast.action.label} available.` : toast.text);
    Animated.timing(opacity, { toValue: 1, duration: motion.base, useNativeDriver: true }).start();
    const timer = setTimeout(() => {
      Animated.timing(opacity, { toValue: 0, duration: motion.fast, useNativeDriver: true }).start(() =>
        setToast((current) => (current?.id === toast.id ? null : current)),
      );
    }, TOAST_MS);
    return () => clearTimeout(timer);
  }, [toast, opacity]);
  if (!toast) return null;
  return (
    <Animated.View pointerEvents="box-none" style={[styles.toastWrap, { bottom: insets.bottom + 96, opacity }]}>
      <View style={[styles.toast, { backgroundColor: dark ? "#2C2C2F" : "#171717" }]}>
        <Txt variant="bodyStrong" color="#FFFFFF" style={styles.fill}>
          {toast.text}
        </Txt>
        {toast.action ? (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={toast.action.label}
            hitSlop={8}
            onPress={() => {
              toast.action?.onPress();
              setToast(null);
              opacity.setValue(0);
            }}
            style={styles.toastAction}
          >
            <Txt variant="label" color="#90E0EF">
              {toast.action.label}
            </Txt>
          </Pressable>
        ) : null}
      </View>
    </Animated.View>
  );
}

// ---- dialog ------------------------------------------------------------------------------------

export interface DialogAction {
  label: string;
  /** "cancel" closes and sits on the left; "destructive" is red. */
  style?: "default" | "cancel" | "destructive";
  onPress?: () => void;
}

interface DialogMessage {
  id: number;
  title: string;
  message?: string;
  actions: DialogAction[];
}

let dialogListener: ((dialog: DialogMessage | null) => void) | null = null;
let dialogId = 0;

/**
 * A themed confirmation, the same on iOS and Android (instead of the system Alert). With no
 * actions it shows a single OK. Back (Android) and tapping outside count as Cancel.
 */
export function showDialog(title: string, message?: string, actions: DialogAction[] = [{ label: "OK" }]): void {
  dialogListener?.({ id: ++dialogId, title, message, actions });
}

/** Mounted once in the root layout, next to ToastHost. */
export function DialogHost() {
  const { colors, dark } = useTheme();
  const [dialog, setDialog] = useState<DialogMessage | null>(null);
  const [progress] = useState(() => new Animated.Value(0));
  useEffect(() => {
    dialogListener = setDialog;
    return () => {
      dialogListener = null;
    };
  }, []);
  useEffect(() => {
    if (!dialog) return;
    progress.setValue(0);
    Animated.timing(progress, { toValue: 1, duration: motion.base, easing: Easing.out(Easing.cubic), useNativeDriver: true }).start();
  }, [dialog, progress]);
  const finish = (action?: DialogAction) => {
    Animated.timing(progress, { toValue: 0, duration: motion.fast, useNativeDriver: true }).start(() => {
      setDialog((current) => (current?.id === dialog?.id ? null : current));
      action?.onPress?.();
    });
  };
  if (!dialog) return null;
  const cancel = dialog.actions.find((a) => a.style === "cancel");
  const ordered = [...dialog.actions.filter((a) => a.style === "cancel"), ...dialog.actions.filter((a) => a.style !== "cancel")];
  const stacked = ordered.length > 2;
  return (
    <Modal visible transparent animationType="none" statusBarTranslucent onRequestClose={() => finish(cancel)}>
      <Animated.View style={[styles.dialogScrim, { opacity: progress }]}>
        <Pressable style={StyleSheet.absoluteFill} accessibilityLabel="Close" onPress={() => finish(cancel)} />
        <Animated.View
          accessibilityViewIsModal
          accessibilityRole="alert"
          style={[
            styles.dialog,
            { backgroundColor: dark ? colors.surfaceMuted : colors.surface },
            { opacity: progress, transform: [{ scale: progress.interpolate({ inputRange: [0, 1], outputRange: [0.96, 1] }) }] },
          ]}
        >
          <Txt variant="heading" accessibilityRole="header">
            {dialog.title}
          </Txt>
          {dialog.message ? <Txt muted>{dialog.message}</Txt> : null}
          <View style={[styles.dialogActions, stacked && styles.dialogActionsStacked]}>
            {ordered.map((a) => (
              <Button
                key={a.label}
                title={a.label}
                size="md"
                fullWidth={stacked}
                variant={a.style === "destructive" ? "danger" : a.style === "cancel" ? "ghost" : "primary"}
                onPress={() => finish(a)}
                style={stacked ? undefined : styles.dialogButton}
              />
            ))}
          </View>
        </Animated.View>
      </Animated.View>
    </Modal>
  );
}

/** A label/value line inside a card, with an optional leading element. */
export function Row({ label, value, left, divider }: { label: string; value?: string; left?: ReactNode; divider?: boolean }) {
  const { colors } = useTheme();
  return (
    <View style={[styles.row, divider && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border }]}>
      {left}
      <Txt variant="bodyStrong" style={styles.fill}>
        {label}
      </Txt>
      {value ? (
        <Txt muted numeric variant="bodyStrong">
          {value}
        </Txt>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  dialogScrim: { flex: 1, alignItems: "center", justifyContent: "center", padding: space.xl, backgroundColor: "rgba(3, 4, 94, 0.45)" },
  dialog: { width: "100%", maxWidth: 400, gap: space.md, padding: space.xl, borderRadius: radius.xl, borderCurve: "continuous" },
  dialogActions: { flexDirection: "row", justifyContent: "flex-end", gap: space.sm, marginTop: space.sm },
  dialogActionsStacked: { flexDirection: "column-reverse", alignItems: "stretch" },
  dialogButton: { minWidth: 96 },
  fill: { flex: 1 },
  content: { paddingHorizontal: space.xl, paddingTop: space.sm, paddingBottom: space.xxl },
  footer: { paddingHorizontal: space.xl, paddingTop: space.sm, paddingBottom: space.md, gap: space.sm },
  card: { borderRadius: radius.xl, padding: space.lg, gap: space.md },
  prefix: { fontFamily: fonts.bodyBold, fontSize: 16 },
  switchRow: { flexDirection: "row", alignItems: "center", gap: space.lg, minHeight: minTouch },
  iconButton: { width: 44, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center" },
  segmented: { flexDirection: "row", borderRadius: 14, padding: TRACK_PAD },
  thumb: { position: "absolute", top: TRACK_PAD, bottom: TRACK_PAD, left: TRACK_PAD, borderRadius: 11 },
  segment: { flex: 1, minHeight: 44, alignItems: "center", justifyContent: "center", paddingHorizontal: space.sm },
  chip: {
    gap: space.sm,
    minHeight: minTouch,
    padding: space.md,
    borderRadius: radius.md,
    borderCurve: "continuous",
  },
  chipTop: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  chipCheck: { width: 18, height: 18, borderWidth: 1.5, borderRadius: 5, alignItems: "center", justifyContent: "center" },
  stepBar: { flexDirection: "row", gap: 4, flex: 1 },
  stepSegment: { flex: 1, height: 5, borderRadius: 3 },
  row: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 52 },
  filterChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.xs,
    minHeight: 40,
    paddingHorizontal: space.lg,
    borderRadius: radius.pill,
  },
  toastWrap: { position: "absolute", left: space.lg, right: space.lg },
  toast: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    minHeight: 56,
    paddingLeft: space.lg,
    paddingRight: space.sm,
    borderRadius: radius.md,
    borderCurve: "continuous",
  },
  toastAction: { minHeight: 44, minWidth: 64, alignItems: "center", justifyContent: "center", paddingHorizontal: space.md },
});
