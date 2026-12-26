/**
 * Insights: the month in review, opened from the spending figure on home. Every number comes
 * from the local analytics queries (features/analytics.ts), the same definitions the server
 * uses, so it works offline and matches the server once synced.
 */
import { router } from "expo-router";
import { type ReactNode, useState } from "react";
import { ScrollView, StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { addMonths, localDate, monthLabel, monthOf, monthRange } from "@/domain/dates";
import { formatBps, formatInr } from "@/domain/money";
import {
  cardSummary,
  cashSummary,
  categorySpend,
  monthSummaryFigures,
  paymentMethodSpend,
} from "@/features/analytics";
import { IconButton, Txt } from "@/ui/components";
import { ChevronIcon } from "@/ui/icons";
import { iconSize, radius, space, useTheme } from "@/ui/theme";

const METHOD_LABEL: Record<string, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash", UNKNOWN: "Not recorded" };

export function InsightsScreen() {
  const { colors } = useTheme();
  const today = localDate();
  const thisMonth = monthOf(today);
  const [month, setMonth] = useState(thisMonth);
  const tables = ["transactions", "categories", "accounts"];
  const summary = useLive(() => monthSummaryFigures(store, month), tables);
  const categories = useLive(() => {
    const { start, end } = monthRange(month);
    return categorySpend(store, start, end);
  }, tables);
  const methods = useLive(() => paymentMethodSpend(store, month), tables);
  const cash = useLive(() => cashSummary(store, month), tables);
  const cards = useLive(() => cardSummary(store, month), tables);
  const spent = categories.filter((c) => c.amountPaise > 0);
  const maxCategory = Math.max(1, ...spent.map((c) => c.amountPaise));
  const positiveMethods = methods.filter((m) => m.amountPaise > 0);
  const maxMethod = Math.max(1, ...positiveMethods.map((m) => m.amountPaise));

  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      <View style={styles.header}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          Insights
        </Txt>
      </View>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.monthRow}>
          <IconButton
            label="Previous month"
            onPress={() => setMonth((m) => addMonths(m, -1))}
            icon={<ChevronIcon direction="left" size={iconSize.sm} color={colors.text} />}
          />
          <Txt variant="bodyStrong" style={styles.monthText} accessibilityLiveRegion="polite">
            {monthLabel(month)}
          </Txt>
          {month < thisMonth ? (
            <IconButton
              label="Next month"
              onPress={() => setMonth((m) => addMonths(m, 1))}
              icon={<ChevronIcon direction="right" size={iconSize.sm} color={colors.text} />}
            />
          ) : (
            <View style={styles.spacer} />
          )}
        </View>

        <Section title="Overview">
          <View style={styles.grid}>
            <Stat label="Spent" value={formatInr(summary.expenses_paise)} hint={summary.refunds_paise ? `after ${formatInr(summary.refunds_paise)} refunds` : undefined} />
            <Stat label="Income" value={formatInr(summary.income_paise)} />
            <Stat label="Invested" value={formatInr(summary.investments_paise)} />
            <Stat
              label="Saved"
              value={formatInr(summary.savings_paise)}
              hint={summary.savings_rate_bps === null ? "no income yet" : `${formatBps(summary.savings_rate_bps)} of income`}
            />
          </View>
        </Section>

        <Section title="Where it went">
          {spent.length ? (
            spent.map((c) => (
              <Bar key={c.categoryId ?? "none"} label={c.name} value={formatInr(c.amountPaise)} share={c.shareBps} ratio={c.amountPaise / maxCategory} color={c.color ?? colors.accent} />
            ))
          ) : (
            <Txt muted>No spending this month.</Txt>
          )}
        </Section>

        {positiveMethods.length ? (
          <Section title="How you paid">
            {positiveMethods.map((m) => (
              <Bar key={m.paymentMethod} label={METHOD_LABEL[m.paymentMethod] ?? m.paymentMethod} value={formatInr(m.amountPaise)} share={m.shareBps} ratio={m.amountPaise / maxMethod} color={colors.accent} />
            ))}
          </Section>
        ) : null}

        <Section title="Cash">
          <Line label="Withdrawn" value={formatInr(cash.withdrawals_paise)} />
          <Line label="Spent in cash" value={formatInr(cash.spending_paise)} />
          <Line label="Left at month end" value={formatInr(cash.remaining_paise)} strong />
        </Section>

        <Section title="Credit card">
          <Line label="Spent on card" value={formatInr(cards.spending_paise)} />
          <Line label="Bills paid" value={formatInr(cards.bill_payments_paise)} />
          <Line label="Due at month end" value={formatInr(cards.outstanding_paise)} strong />
        </Section>

        <Txt variant="caption" muted style={styles.footnote}>
          Card bills and cash withdrawals are transfers between your own accounts, so they are never counted as spending.
        </Txt>
      </ScrollView>
    </SafeAreaView>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  const { colors } = useTheme();
  return (
    <View style={[styles.card, { backgroundColor: colors.surface }]}>
      <Txt variant="eyebrow" muted accessibilityRole="header">
        {title.toUpperCase()}
      </Txt>
      {children}
    </View>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <View style={styles.stat} accessible accessibilityLabel={`${label}: ${value}${hint ? `, ${hint}` : ""}`}>
      <Txt variant="caption" muted>
        {label}
      </Txt>
      <Txt variant="heading" numeric numberOfLines={1} adjustsFontSizeToFit>
        {value}
      </Txt>
      {hint ? (
        <Txt variant="caption" muted numberOfLines={1}>
          {hint}
        </Txt>
      ) : null}
    </View>
  );
}

function Bar({ label, value, share, ratio, color }: { label: string; value: string; share: number | null; ratio: number; color: string }) {
  const { colors } = useTheme();
  return (
    <View style={styles.bar} accessible accessibilityLabel={`${label}: ${value}${share !== null ? `, ${formatBps(share)}` : ""}`}>
      <View style={styles.barText}>
        <Txt variant="bodyStrong" numberOfLines={1} style={styles.fill}>
          {label}
        </Txt>
        {share !== null ? (
          <Txt variant="caption" muted numeric>
            {formatBps(share)}
          </Txt>
        ) : null}
        <Txt variant="bodyStrong" numeric>
          {value}
        </Txt>
      </View>
      <View style={[styles.track, { backgroundColor: colors.surfaceMuted }]}>
        <View style={[styles.fillBar, { width: `${Math.max(ratio, 0.02) * 100}%`, backgroundColor: color }]} />
      </View>
    </View>
  );
}

function Line({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <View style={styles.line} accessible accessibilityLabel={`${label}: ${value}`}>
      <Txt variant={strong ? "bodyStrong" : "body"} muted={!strong} style={styles.fill}>
        {label}
      </Txt>
      <Txt variant="bodyStrong" numeric>
        {value}
      </Txt>
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingVertical: space.sm },
  content: { paddingHorizontal: space.lg, paddingBottom: space.xxl, gap: space.md },
  monthRow: { flexDirection: "row", alignItems: "center", gap: space.md },
  monthText: { flex: 1, textAlign: "center" },
  spacer: { width: 44, height: 44 },
  card: { padding: space.lg, gap: space.md, borderRadius: radius.xl, borderCurve: "continuous" },
  grid: { flexDirection: "row", flexWrap: "wrap", rowGap: space.lg },
  stat: { width: "50%", gap: 2, paddingRight: space.md },
  bar: { gap: 6 },
  barText: { flexDirection: "row", alignItems: "center", gap: space.sm },
  track: { height: 8, borderRadius: 4, overflow: "hidden" },
  fillBar: { height: 8, borderRadius: 4 },
  line: { flexDirection: "row", alignItems: "center", minHeight: 32 },
  footnote: { paddingHorizontal: space.sm },
});
