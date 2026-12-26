/**
 * Design tokens.
 *
 * French blue marks light-mode actions. Dark mode uses frosted blue with French blue labels.
 * Fonts: Montserrat for the logo and headings, Source Sans 3 (Source Sans Pro) for body text
 * and amounts. Both include ₹. Text colours are at least 4.5:1 on their backgrounds.
 */
import { Platform, useColorScheme, type ViewStyle } from "react-native";
export const BRAND = {
  frenchBlue: "#023E8A",
  lightCyan: "#CAF0F8",
  frostedBlue: "#90E0EF",
} as const;

export type Colors = Record<
  | "background" | "surface" | "surfaceMuted" | "input" | "text" | "heading" | "textMuted"
  | "border" | "inputBorder" | "primary" | "onPrimary" | "accent" | "onAccent" | "accentSoft"
  | "onAccentSoft" | "highlight" | "onHighlight" | "danger" | "dangerSoft" | "success" | "shadow",
  string
>;

const light: Colors = {
  background: "#FFFFFF",
  surface: "#FFFFFF",
  surfaceMuted: "#F5F5F5",
  input: "#FAFAFA",
  text: "#171717",
  heading: "#171717",
  textMuted: "#5C5C5C", // 6.6:1
  border: "#E5E5E5",
  inputBorder: "rgba(0,0,0,0.08)",
  primary: BRAND.frenchBlue,
  onPrimary: "#FFFFFF",
  accent: BRAND.frenchBlue,
  onAccent: "#FFFFFF",
  accentSoft: BRAND.lightCyan,
  onAccentSoft: BRAND.frenchBlue,
  highlight: BRAND.lightCyan,
  onHighlight: BRAND.frenchBlue,
  danger: "#C62828",
  dangerSoft: "rgba(198,40,40,0.10)",
  success: "#2E7D32",
  shadow: "#000000",
};

const dark: Colors = {
  background: "#0F0F10",
  surface: "#18181A",
  surfaceMuted: "#1F2023",
  input: "#1F2023",
  text: "#F5F5F5",
  heading: "#FFFFFF",
  textMuted: "#A3A3A3", // 7.4:1
  border: "rgba(255,255,255,0.10)",
  inputBorder: "rgba(255,255,255,0.10)",
  primary: BRAND.frostedBlue,
  onPrimary: BRAND.frenchBlue,
  accent: BRAND.frostedBlue,
  onAccent: BRAND.frenchBlue,
  accentSoft: BRAND.frenchBlue,
  onAccentSoft: BRAND.lightCyan,
  highlight: BRAND.lightCyan,
  onHighlight: BRAND.frenchBlue,
  danger: "#EF9A9A",
  dangerSoft: "rgba(239,154,154,0.14)",
  success: "#81C784",
  shadow: "#000000",
};

export const fonts = {
  logo: "Montserrat-Bold",
  display: "Montserrat-ExtraBold",
  heading: "Montserrat-Bold",
  headingSemi: "Montserrat-SemiBold",
  body: "SourceSans3-Regular",
  bodyMedium: "SourceSans3-Medium",
  bodyStrong: "SourceSans3-SemiBold",
  bodyBold: "SourceSans3-Bold",
} as const;

export const space = { xs: 4, sm: 8, md: 12, lg: 16, xl: 20, xxl: 28, xxxl: 40 } as const;
export const radius = { sm: 12, md: 16, lg: 18, xl: 24, pill: 999 } as const;
export const iconSize = { sm: 20, md: 24, lg: 32, xl: 44 } as const;
/** Motion timings (ms): feedback, small transitions, screen-level changes. */
export const motion = { fast: 150, base: 200, slow: 280 } as const;
export const minTouch = 48;

// Custom fonts carry their own weight, so no fontWeight is set (Android would substitute).
export const type = {
  display: { fontFamily: fonts.display, fontSize: 32, lineHeight: 38, letterSpacing: -0.8 },
  title: { fontFamily: fonts.display, fontSize: 26, lineHeight: 32, letterSpacing: -0.5 },
  heading: { fontFamily: fonts.heading, fontSize: 18, lineHeight: 24, letterSpacing: -0.2 },
  body: { fontFamily: fonts.body, fontSize: 17, lineHeight: 24 },
  bodyStrong: { fontFamily: fonts.bodyStrong, fontSize: 17, lineHeight: 24 },
  label: { fontFamily: fonts.bodyBold, fontSize: 16, lineHeight: 21 },
  caption: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 20 },
  eyebrow: { fontFamily: fonts.headingSemi, fontSize: 12, lineHeight: 16, letterSpacing: 1.2 },
  stat: { fontFamily: fonts.display, fontSize: 28, lineHeight: 34 },
} as const;

/** Black or white, whichever reads better on `background` (hex). */
export function contrastText(background: string): "#171717" | "#FFFFFF" {
  const hex = background.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.25 ? "#171717" : "#FFFFFF";
}

/** Very soft elevation for cards in light mode; dark mode uses a hairline border. */
export function cardShadow(colors: Colors, isDark: boolean): ViewStyle {
  if (isDark) return { borderWidth: 1, borderColor: colors.border };
  return Platform.select<ViewStyle>({
    ios: { shadowColor: colors.shadow, shadowOpacity: 0.05, shadowRadius: 12, shadowOffset: { width: 0, height: 4 } },
    default: { elevation: 1, shadowColor: colors.shadow },
  })!;
}

export function useTheme(): { colors: Colors; dark: boolean } {
  const isDark = useColorScheme() === "dark";
  return { colors: isDark ? dark : light, dark: isDark };
}
