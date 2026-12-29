/**
 * Pieces shared by every entry sheet (quick add, income/transfer/invest, regular payments):
 * the sheet frame with its title menu, field labels, inline errors and transaction-type tiles.
 */
import type { ReactNode } from "react";
import { Platform, Pressable, StyleSheet, View } from "react-native";
import { KeyboardAvoidingView } from "react-native-keyboard-controller";
import { SafeAreaView } from "react-native-safe-area-context";
import Svg, { Path } from "react-native-svg";
import type { Transaction } from "@/db/schema";
import { CATEGORY_COLORS, CATEGORY_INK } from "@/domain/seed";
import { IconBadge, IconButton, Txt } from "@/ui/components";
import { CancelIcon, ChevronIcon } from "@/ui/icons";
import { iconSize, radius, space, useTheme } from "@/ui/theme";

export const TYPE_LOOK: Record<Transaction["type"], { label: string; color: string; path: string }> = {
  EXPENSE: { label: "Expense", color: CATEGORY_COLORS.orange, path: "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6" },
  INCOME: { label: "Income", color: CATEGORY_COLORS.green, path: "M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5M5 19h14" },
  TRANSFER: { label: "Transfer", color: CATEGORY_COLORS.cyan, path: "M5 8h13m0 0l-3.5-3.5M18 8l-3.5 3.5M19 16H6m0 0l3.5-3.5M6 16l3.5 3.5" },
  INVESTMENT: { label: "Investment", color: CATEGORY_COLORS.yellow, path: "M4 17l5-5 4 4 7-7m0 0h-5m5 0v5" },
  REFUND: { label: "Refund", color: CATEGORY_COLORS.blue, path: "M9 7L5 11l4 4M5 11h9a5 5 0 0 1 0 10h-2" },
};

/** A tile for a transaction type (icon on its pastel colour), used in menus and on entry sheets. */
export function TypeTile({ type, size = "sm" }: { type: Transaction["type"]; size?: "xs" | "sm" }) {
  const look = TYPE_LOOK[type];
  const glyph = size === "xs" ? 16 : 20;
  return (
    <IconBadge color={look.color} category size={size}>
      <Svg width={glyph} height={glyph} viewBox="0 0 24 24" fill="none">
        <Path d={look.path} stroke={CATEGORY_INK} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
      </Svg>
    </IconBadge>
  );
}

/**
 * Safe areas, keyboard avoidance and the sheet's header row (close, title, optional action).
 * With `onTitlePress` the title becomes a menu button ("New expense ▾") for changing the type.
 */
export function SheetFrame({
  title,
  onClose,
  action,
  onTitlePress,
  titleIcon,
  children,
}: {
  title: string;
  onClose: () => void;
  action?: ReactNode;
  onTitlePress?: () => void;
  /** The type's tile, shown inside the title so the type is stated once. */
  titleIcon?: ReactNode;
  children: ReactNode;
}) {
  const { colors } = useTheme();
  return (
    <SafeAreaView
      edges={Platform.OS === "ios" ? ["bottom"] : ["top", "bottom"]}
      style={[styles.fill, { backgroundColor: colors.background }]}
    >
      {/* The same on both platforms: the sheet shrinks above the keyboard (Android is edge-to-edge,
          so the window no longer resizes for it). */}
      <KeyboardAvoidingView style={styles.fill} behavior="padding">
        <View style={styles.sheetHeader}>
          <IconButton label="Close" onPress={onClose} icon={<CancelIcon size={iconSize.sm} color={colors.text} />} />
          <View style={styles.sheetTitleBox}>
            {onTitlePress ? (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={`${title}. Change type`}
                accessibilityHint="Choose expense, income, transfer or invest"
                onPress={onTitlePress}
                hitSlop={8}
                style={({ pressed }) => [styles.titleMenu, titleIcon ? styles.titleMenuIcon : null, { backgroundColor: pressed ? colors.border : colors.surfaceMuted }]}
              >
                {titleIcon}
                <Txt variant="heading" accessibilityRole="header" numberOfLines={1}>
                  {title}
                </Txt>
                <ChevronIcon direction="down" size={18} color={colors.text} />
              </Pressable>
            ) : (
              <View style={styles.titlePlain}>
                {titleIcon}
                <Txt variant="heading" accessibilityRole="header" numberOfLines={1} style={styles.sheetTitle}>
                  {title}
                </Txt>
              </View>
            )}
          </View>
          {action ?? <View style={styles.iconSpacer} />}
        </View>
        {children}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

export function Label({ text }: { text: string }) {
  return (
    <Txt variant="label" muted>
      {text}
    </Txt>
  );
}

export function ErrorText({ text }: { text: string }) {
  const { colors } = useTheme();
  return (
    <Txt variant="caption" color={colors.danger} accessibilityLiveRegion="assertive">
      {text}
    </Txt>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  sheetHeader: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingTop: space.md, paddingBottom: space.xs },
  sheetTitle: { textAlign: "center" },
  sheetTitleBox: { flex: 1, alignItems: "center" },
  titleMenu: { flexDirection: "row", alignItems: "center", gap: 4, minHeight: 40, paddingLeft: space.md, paddingRight: space.sm, borderRadius: radius.pill },
  titleMenuIcon: { gap: space.sm, paddingLeft: 6 },
  titlePlain: { flexDirection: "row", alignItems: "center", gap: space.sm },
  iconSpacer: { width: 44, height: 44 },
});
