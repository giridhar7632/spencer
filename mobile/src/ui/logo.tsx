/**
 * Spencer logo: a light-cyan squircle with a French-blue sprout (two rounded leaves and a stem), and
 * the lowercase wordmark in Montserrat Bold. Source artwork: assets/logo.svg; the app icon,
 * Android icon layers and splash image are rendered from it.
 */
import { StyleSheet, Text, View } from "react-native";
import Svg, { G, Path, Rect, Text as SvgText } from "react-native-svg";



import { CATEGORY_COLORS, CATEGORY_INK } from "@/domain/seed";
import { CompassIcon, MugIcon } from "./icons";
import { BRAND, fonts, useTheme } from "./theme";

/** Superellipse (n = 5) outline in a 100x100 box, the same squircle as assets/logo.svg. */
const SQUIRCLE =
  "M100.00 50.00 L99.96 66.80 L99.83 72.14 L99.61 76.01 L99.31 79.12 L98.92 81.75 L98.44 84.05 L97.87 86.08 L97.20 87.89 L96.44 89.52 L95.58 91.00 L94.61 92.33 L93.53 93.53 L92.33 94.61 L91.00 95.58 L89.52 96.44 L87.89 97.20 L86.08 97.87 L84.05 98.44 L81.75 98.92 L79.12 99.31 L76.01 99.61 L72.14 99.83 L66.80 99.96 L50.00 100.00 L33.20 99.96 L27.86 99.83 L23.99 99.61 L20.88 99.31 L18.25 98.92 L15.95 98.44 L13.92 97.87 L12.11 97.20 L10.48 96.44 L9.00 95.58 L7.67 94.61 L6.47 93.53 L5.39 92.33 L4.42 91.00 L3.56 89.52 L2.80 87.89 L2.13 86.08 L1.56 84.05 L1.08 81.75 L0.69 79.12 L0.39 76.01 L0.17 72.14 L0.04 66.80 L0.00 50.00 L0.04 33.20 L0.17 27.86 L0.39 23.99 L0.69 20.88 L1.08 18.25 L1.56 15.95 L2.13 13.92 L2.80 12.11 L3.56 10.48 L4.42 9.00 L5.39 7.67 L6.47 6.47 L7.67 5.39 L9.00 4.42 L10.48 3.56 L12.11 2.80 L13.92 2.13 L15.95 1.56 L18.25 1.08 L20.88 0.69 L23.99 0.39 L27.86 0.17 L33.20 0.04 L50.00 0.00 L66.80 0.04 L72.14 0.17 L76.01 0.39 L79.12 0.69 L81.75 1.08 L84.05 1.56 L86.08 2.13 L87.89 2.80 L89.52 3.56 L91.00 4.42 L92.33 5.39 L93.53 6.47 L94.61 7.67 L95.58 9.00 L96.44 10.48 L97.20 12.11 L97.87 13.92 L98.44 15.95 L98.92 18.25 L99.31 20.88 L99.61 23.99 L99.83 27.86 L99.96 33.20 Z";

export function LogoMark({ size = 48 }: { size?: number }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 100 100" accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      <Path d={SQUIRCLE} fill={BRAND.lightCyan} />
      <Path d="M29.75 39.6 L42.15 48.3 M70.25 39.6 L57.85 48.3" stroke={BRAND.frenchBlue} strokeWidth={15.2} strokeLinecap="round" fill="none" />
      <Path d="M50 58.4 L50 79.6" stroke={BRAND.frenchBlue} strokeWidth={5.2} strokeLinecap="round" fill="none" />
    </Svg>
  );
}

/** Mark + "spencer". `stacked` puts the wordmark under the mark, as in the brand artwork. */
export function Logo({ size = 40, stacked = false, wordColor }: { size?: number; stacked?: boolean; wordColor?: string }) {
  const { colors } = useTheme();
  return (
    <View
      style={[styles.base, stacked ? styles.stacked : styles.row]}
      accessible
      accessibilityRole="image"
      accessibilityLabel="Spencer"
    >
      <LogoMark size={size} />
      <Text textBreakStrategy="simple" style={[styles.word, { fontSize: stacked ? size * 0.36 : size * 0.7, color: wordColor ?? colors.heading }]}>spencer</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  base: { alignItems: "center" },
  row: { flexDirection: "row", gap: 10 },
  stacked: { gap: 12 },
  word: { fontFamily: fonts.logo, letterSpacing: -0.3 },
});

/** Static sample data, independent of the user's transactions. */
const entries = [
  { label: "Coffee", method: "UPI", amount: 120, color: CATEGORY_COLORS.orange, Icon: MugIcon },
  { label: "Bus fare", method: "Cash", amount: 40, color: CATEGORY_COLORS.blue, Icon: CompassIcon },
] as const;
const total = entries.reduce((sum, entry) => sum + entry.amount, 0);

/** Daily spending slip and its itemized receipt. The bar uses the same amounts as the receipt. */
export function WelcomeArt() {
  const foodWidth = 110 * entries[0].amount / total;
  return (
    <Svg width="100%" height="100%" viewBox="0 0 340 230" accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      <G transform="rotate(-5 108 103)">
        <Rect x={19} y={40} width={171} height={149} rx={16} fill={BRAND.frenchBlue} />
        <SvgText x={35} y={67} fontSize={15} fontFamily={fonts.bodyStrong} fill="#FFFFFF">Spent today</SvgText>
        <SvgText x={35} y={111} fontSize={25} fontFamily={fonts.bodyStrong} fill="#FFFFFF">₹</SvgText>
        <SvgText x={58} y={111} fontSize={38} fontFamily={fonts.display} fill="#FFFFFF">{total}</SvgText>
        <Rect x={35} y={128} width={foodWidth} height={9} rx={3} fill={entries[0].color} />
        <Rect x={37 + foodWidth} y={128} width={110 - foodWidth} height={9} rx={3} fill={entries[1].color} />
        <SvgText x={35} y={164} fontSize={14} fontFamily={fonts.body} fill={BRAND.lightCyan}>{entries.length} transactions</SvgText>
      </G>
      <G transform="rotate(4 239 126)">
        <Path d="M166 49 H308 Q315 49 315 56 V200 l-8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -8 -5 -8 5 -12 -5 V56 Q159 49 166 49Z" fill="#FFFFFF" stroke="#CFD6DC" />
        <SvgText x={174} y={75} fontSize={17} fontFamily={fonts.heading} fill={CATEGORY_INK}>Daily log</SvgText>
        <Path d="M174 86h126 M174 138h126" stroke="#D5DBE0" strokeDasharray="3 3" />
        {entries.map(({ label, method, amount, color, Icon }, index) => (
          <G key={label} transform={`translate(174 ${98 + index * 52})`}>
            <Rect width={27} height={27} rx={8} fill={color} />
            <G transform="translate(5 5)"><Icon size={17} color={CATEGORY_INK} /></G>
            <SvgText x={34} y={12} fontSize={14} fontFamily={fonts.bodyStrong} fill={CATEGORY_INK}>{label}</SvgText>
            <SvgText x={34} y={28} fontSize={12} fontFamily={fonts.body} fill="#53606D">{method}</SvgText>
            <SvgText x={128} y={12} textAnchor="end" fontSize={14} fontFamily={fonts.bodyStrong} fill={CATEGORY_INK}>{`₹\u00a0${amount}`}</SvgText>
          </G>
        ))}
      </G>
    </Svg>
  );
}
