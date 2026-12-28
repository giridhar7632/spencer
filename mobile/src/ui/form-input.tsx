/**
 * FormInput (ported from the supplied component: same props and look; NativeWind classes
 * replaced by StyleSheet and theme tokens; `className` props dropped).
 */
import React, { useState } from "react";
import {
  type StyleProp,
  StyleSheet,
  Text,
  TextInput,
  type TextInputProps,
  type TextStyle,
  View,
  type ViewStyle,
} from "react-native";

import { fonts, useTheme } from "./theme";

export type FormInputSize = "sm" | "md" | "lg" | "default";

export type FormInputProps = Omit<TextInputProps, "onChangeText" | "style"> & {
  label?: string;
  required?: boolean;
  value?: string;
  onChangeText?: (text: string) => void;
  handleBlur?: () => void;
  error?: string | null;
  helperText?: string;
  leftIcon?: React.ReactNode;
  rightIcon?: React.ReactNode;
  size?: FormInputSize;
  accentColor?: string;
  disabled?: boolean;
  /** Outer wrapper (label + box + message), e.g. `{ flex: 1 }` in a row. */
  containerStyle?: StyleProp<ViewStyle>;
  /** The bordered input box. */
  style?: StyleProp<ViewStyle>;
  inputStyle?: StyleProp<TextStyle>;
};

const HEIGHTS = { sm: 40, md: 48, lg: 64 } as const;
const RADII = { sm: 12, md: 16, lg: 18 } as const;

export default function FormInput({
  label,
  required = false,
  value,
  onChangeText,
  handleBlur,
  error,
  helperText,
  leftIcon,
  rightIcon,
  size = "default",
  accentColor,
  disabled = false,
  containerStyle,
  style,
  inputStyle,
  multiline = false,
  numberOfLines,
  placeholderTextColor,
  ...rest
}: FormInputProps) {
  const { colors, dark } = useTheme();
  const [isFocused, setIsFocused] = useState(false);
  const accent = accentColor ?? colors.accent;
  const key = size === "default" ? "lg" : size;
  const message = error || helperText;

  return (
    <View style={[styles.container, containerStyle]}>
      {label ? (
        <View style={styles.labelRow}>
          <Text textBreakStrategy="simple" style={[styles.label, { color: colors.text }]}>{label}</Text>
          {required ? <Text textBreakStrategy="simple" style={styles.required}>*</Text> : null}
        </View>
      ) : null}

      <View
        style={[
          styles.box,
          multiline
            ? { minHeight: 110, padding: 16, borderRadius: 18, alignItems: "flex-start" }
            : { height: HEIGHTS[key], paddingHorizontal: key === "sm" ? 12 : 16, borderRadius: RADII[key] },
          {
            backgroundColor: colors.input,
            borderColor: error ? colors.danger : isFocused ? accent : colors.inputBorder,
            opacity: disabled ? 0.5 : 1,
          },
          style,
        ]}
      >
        {leftIcon ? <View style={[styles.left, multiline && styles.iconTop]}>{leftIcon}</View> : null}
        <TextInput
          {...rest}
          accessibilityLabel={rest.accessibilityLabel ?? label}
          accessibilityHint={error ?? helperText ?? rest.accessibilityHint}
          selectionColor={accent}
          cursorColor={accent}
          placeholderTextColor={placeholderTextColor ?? (dark ? "rgba(255,255,255,0.35)" : "rgba(0,0,0,0.35)")}
          onFocus={(e) => {
            setIsFocused(true);
            rest.onFocus?.(e);
          }}
          onBlur={(e) => {
            setIsFocused(false);
            handleBlur?.();
            rest.onBlur?.(e);
          }}
          onChangeText={onChangeText}
          value={value}
          editable={!disabled}
          multiline={multiline}
          numberOfLines={numberOfLines}
          textAlignVertical={multiline ? "top" : "center"}
          style={[styles.input, { color: colors.text }, inputStyle]}
        />
        {rightIcon ? <View style={[styles.right, multiline && styles.iconTop]}>{rightIcon}</View> : null}
      </View>

      {message ? (
        <Text textBreakStrategy="simple"
          style={[styles.message, { color: error ? colors.danger : colors.textMuted }]}
          accessibilityLiveRegion={error ? "polite" : "none"}
        >
          {message}
        </Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { width: "100%" },
  labelRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: 6, paddingHorizontal: 2 },
  label: { fontFamily: fonts.bodyBold, fontSize: 14 },
  required: { fontFamily: fonts.bodyBold, fontSize: 14, color: "#F43F5E" },
  box: { width: "100%", borderWidth: 1.5, flexDirection: "row", alignItems: "center" },
  left: { marginRight: 10 },
  right: { marginLeft: 10 },
  iconTop: { marginTop: 4 },
  input: { flex: 1, fontFamily: fonts.bodyMedium, fontSize: 16, padding: 0 },
  message: { fontFamily: fonts.bodyMedium, fontSize: 12.5, marginTop: 4, paddingHorizontal: 4 },
});
