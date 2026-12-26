/**
 * CustomSwitch (ported from the supplied component; only the colour-scheme hook and the
 * default colour changed). iOS proportions, animated thumb, haptic tap.
 */
import * as Haptics from "expo-haptics";
import React, { useEffect, useState } from "react";
import { Animated, Easing, Pressable, type StyleProp, StyleSheet, View, type ViewStyle } from "react-native";

import { useTheme } from "./theme";

export interface CustomSwitchProps {
  value: boolean;
  onValueChange: (value: boolean) => void;
  activeColor?: string;
  disabled?: boolean;
  testID?: string;
  accessibilityLabel?: string;
  accessibilityHint?: string;
  style?: StyleProp<ViewStyle>;
}

const TRACK_WIDTH = 51;
const TRACK_HEIGHT = 31;
const TRACK_RADIUS = 15.5;
const THUMB_SIZE = 27;
const THUMB_OFFSET = 2;
const THUMB_TRANSLATE_X = TRACK_WIDTH - THUMB_SIZE - THUMB_OFFSET;

export function CustomSwitch({
  value,
  onValueChange,
  activeColor,
  disabled = false,
  testID,
  accessibilityLabel,
  accessibilityHint,
  style,
}: CustomSwitchProps) {
  const { colors, dark } = useTheme();
  const inactiveTrack = dark ? "#39393D" : "#E9E9EB";
  const [animated] = useState(() => new Animated.Value(value ? 1 : 0));

  useEffect(() => {
    Animated.timing(animated, {
      toValue: value ? 1 : 0,
      duration: 200,
      easing: Easing.bezier(0.2, 0.8, 0.2, 1),
      useNativeDriver: true,
    }).start();
  }, [value, animated]);

  const toggle = () => {
    if (disabled) return;
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    onValueChange(!value);
  };

  const translateX = animated.interpolate({
    inputRange: [0, 1],
    outputRange: [THUMB_OFFSET, THUMB_TRANSLATE_X],
  });

  return (
    <Pressable
      testID={testID}
      accessibilityRole="switch"
      accessibilityState={{ checked: value, disabled }}
      accessibilityLabel={accessibilityLabel ?? "Toggle switch"}
      accessibilityHint={accessibilityHint}
      hitSlop={10}
      disabled={disabled}
      onPress={toggle}
      style={[styles.container, disabled && styles.disabled, style]}
    >
      <View
        style={[
          styles.track,
          { backgroundColor: inactiveTrack, borderColor: dark ? "rgba(255,255,255,0.08)" : "rgba(0,0,0,0.06)" },
        ]}
      >
        <Animated.View
          style={[
            StyleSheet.absoluteFill,
            styles.activeOverlay,
            { backgroundColor: activeColor ?? colors.accent, opacity: animated },
          ]}
        />
      </View>
      <Animated.View style={[styles.thumb, { transform: [{ translateX }] }]} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: { width: TRACK_WIDTH, height: TRACK_HEIGHT, justifyContent: "center" },
  disabled: { opacity: 0.45 },
  track: { width: TRACK_WIDTH, height: TRACK_HEIGHT, borderRadius: TRACK_RADIUS, borderWidth: 1, overflow: "hidden" },
  activeOverlay: { borderRadius: TRACK_RADIUS },
  thumb: {
    position: "absolute",
    left: 0,
    top: THUMB_OFFSET,
    width: THUMB_SIZE,
    height: THUMB_SIZE,
    borderRadius: THUMB_SIZE / 2,
    backgroundColor: "#FFFFFF",
    shadowColor: "#000000",
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.18,
    shadowRadius: 2.5,
    elevation: 3,
  },
});
