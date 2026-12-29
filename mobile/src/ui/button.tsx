/**
 * Button (ported from the supplied component: same variants, sizes and props; NativeWind
 * classes replaced by StyleSheet and theme tokens; `className` props dropped).
 */
import * as Haptics from "expo-haptics";
import React, { useEffect, useState } from "react";
import {
  Animated,
  Easing,
  type Insets,
  Pressable,
  type StyleProp,
  StyleSheet,
  Text,
  type TextStyle,
  type ViewStyle,
} from "react-native";

import { contrastText, fonts, useTheme } from "./theme";

export type ButtonVariant = "primary" | "secondary" | "accent" | "outline" | "text" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg" | "default";

export interface ButtonProps {
  title?: string;
  onPress?: () => void;
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Background for the `accent` variant; defaults to the brand green. */
  accentColor?: string;
  leftIcon?: React.ReactNode;
  rightIcon?: React.ReactNode;
  loading?: boolean;
  disabled?: boolean;
  /** Stretch to the container's width (default) or hug the content. */
  fullWidth?: boolean;
  style?: StyleProp<ViewStyle>;
  textStyle?: StyleProp<TextStyle>;
  children?: React.ReactNode;
  enableHaptics?: boolean;
  hitSlop?: Insets | number;
  accessibilityHint?: string;
}

const SIZES = {
  sm: { height: 38, paddingHorizontal: 14, borderRadius: 12, gap: 6, fontSize: 15 },
  md: { height: 50, paddingHorizontal: 20, borderRadius: 16, gap: 8, fontSize: 17 },
  lg: { height: 60, paddingHorizontal: 24, borderRadius: 18, gap: 10, fontSize: 19 },
} as const;

export default function Button({
  title,
  onPress,
  variant = "primary",
  size = "default",
  accentColor,
  leftIcon,
  rightIcon,
  loading = false,
  disabled = false,
  fullWidth = true,
  style,
  textStyle,
  children,
  enableHaptics = true,
  hitSlop = 10,
  accessibilityHint,
}: ButtonProps) {
  const { colors, dark } = useTheme();
  const s = SIZES[size === "default" ? "lg" : size];
  const isDisabled = disabled || loading;

  const look = ((): { bg: string; fg: string; border?: string } => {
    switch (variant) {
      case "accent": {
        const bg = accentColor ?? colors.accent;
        return { bg, fg: contrastText(bg) };
      }
      case "secondary":
        return dark
          ? { bg: "#262626", fg: "#F5F5F5", border: "#404040" }
          : { bg: "#E5E5E5", fg: "#171717", border: "#D4D4D4" };
      case "outline":
        return { bg: "transparent", fg: colors.text, border: dark ? "#404040" : "#D4D4D4" };
      case "ghost":
      case "text":
        return { bg: "transparent", fg: dark ? "#D4D4D4" : "#525252" };
      case "danger":
        return { bg: colors.dangerSoft, fg: colors.danger, border: "rgba(239,68,68,0.3)" };
      case "primary":
      default:
        return { bg: colors.primary, fg: colors.onPrimary };
    }
  })();

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: isDisabled, busy: loading }}
      accessibilityLabel={title}
      accessibilityHint={accessibilityHint}
      disabled={isDisabled}
      hitSlop={hitSlop}
      onPress={() => {
        if (isDisabled) return;
        if (enableHaptics) Haptics.selectionAsync().catch(() => {});
        onPress?.();
      }}
      style={({ pressed }) => [
        styles.base,
        {
          height: s.height,
          paddingHorizontal: s.paddingHorizontal,
          borderRadius: s.borderRadius,
          gap: s.gap,
          backgroundColor: look.bg,
          borderWidth: look.border ? 1 : 0,
          borderColor: look.border,
          alignSelf: fullWidth ? "stretch" : "flex-start",
          opacity: isDisabled ? 0.5 : pressed ? 0.82 : 1,
          // Transforms do not affect layout, so neighbours never move.
          transform: [{ scale: pressed && !isDisabled ? 0.985 : 1 }],
        },
        style,
      ]}
    >
      {loading ? (
        <Spinner color={look.fg} size={18} />
      ) : (
        <>
          {leftIcon}
          {children}
          {title ? (
            <Text textBreakStrategy="simple" style={[styles.text, { color: look.fg, fontSize: s.fontSize }, textStyle]}>{title}</Text>
          ) : null}
          {rightIcon}
        </>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  base: { flexDirection: "row", alignItems: "center", justifyContent: "center" },
  text: { fontFamily: fonts.bodyBold },
});


/** A small ring that turns, drawn the same way on every platform (instead of ActivityIndicator). */
export function Spinner({ color, size = 20, label = "Loading" }: { color?: string; size?: number; label?: string }) {
  const { colors } = useTheme();
  const [turn] = useState(() => new Animated.Value(0));
  useEffect(() => {
    const loop = Animated.loop(Animated.timing(turn, { toValue: 1, duration: 800, easing: Easing.linear, useNativeDriver: true }));
    loop.start();
    return () => loop.stop();
  }, [turn]);
  const ink = color ?? colors.primary;
  const border = Math.max(2, Math.round(size / 9));
  return (
    <Animated.View
      accessible
      accessibilityRole="progressbar"
      accessibilityLabel={label}
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        borderWidth: border,
        borderColor: ink,
        borderTopColor: "transparent",
        opacity: 0.9,
        transform: [{ rotate: turn.interpolate({ inputRange: [0, 1], outputRange: ["0deg", "360deg"] }) }],
      }}
    />
  );
}
