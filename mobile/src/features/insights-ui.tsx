/**
 * Insights (the month in charts) and the monthly report. Every number comes from the local
 * analytics queries (features/analytics.ts), which use the server's definitions and pass the
 * same golden fixtures, so it all works offline. The report also asks the server when the
 * phone is online and fully synced. Charts are drawn with react-native-svg and plain views;
 * the small parts (section card, stat, bars, donut, trend line, insight card) live here too.
 */
import { router, useLocalSearchParams } from "expo-router";
import { type ReactNode, useEffect, useState } from "react";
import { ActivityIndicator, type LayoutChangeEvent, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import Svg, { Circle, Line as SvgLine, Path } from "react-native-svg";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import {
  arcPath,
  type DeltaTone,
  deltaLabel,
  donutSlices,
  incomeExpenseBars,
  linePoints,
  methodLabel,
  rateLabel,
  shortMonth,
} from "@/domain/charts";
import { addMonths, localDate, monthLabel, monthName, monthOf, monthRange } from "@/domain/dates";
import type { Insight } from "@/domain/insights";
import { formatBps, formatInr } from "@/domain/money";
import { CATEGORY_COLORS } from "@/domain/seed";
import {
  accountSpend,
  cardSummary,
  cashSummary,
  categorySpend,
  isEmptyMonth,
  type MonthlyReport,
  monthReport,
  paymentMethodSpend,
  trends,
} from "@/features/analytics";
import { serverReport } from "@/sync/runtime";
import { Button, IconBadge, IconButton, Txt } from "@/ui/components";
import { ChevronIcon, SparklesIcon, TrendDownIcon, TrendUpIcon } from "@/ui/icons";
import { fonts, iconSize, radius, space, useTheme } from "@/ui/theme";

const TABLES = ["transactions", "categories", "accounts"];
const BAR_MONTHS = 6;
const TREND_MONTHS = 12;
const PALETTE = Object.values(CATEGORY_COLORS);

// ---- insights ---------------------------------------------------------------------------------

export function InsightsScreen() {
  const { colors } = useTheme();
  const thisMonth = monthOf(localDate());
  const [month, setMonth] = useState(thisMonth);
  const report = useLive(() => monthReport(store, month, localDate()), TABLES);
  const empty = useLive(() => isEmptyMonth(store, month), TABLES);
  const history = useLive(() => trends(store, month, TREND_MONTHS), TABLES);
  // The bars stay put while you tap through recent months; older months move the window.
  const barEnd = month > addMonths(thisMonth, -BAR_MONTHS) ? thisMonth : month;
  const bars = useLive(() => trends(store, barEnd, BAR_MONTHS), TABLES);
  const categories = useLive(() => {
    const { start, end } = monthRange(month);
    return categorySpend(store, start, end);
  }, TABLES);
  const methods = useLive(() => paymentMethodSpend(store, month), TABLES);
  const accounts = useLive(() => accountSpend(store, month), TABLES);
  const cash = useLive(() => cashSummary(store, month), TABLES);
  const cards = useLive(() => cardSummary(store, month), TABLES);
  // The latest month before this one that has anything, for the empty state's shortcut.
  const earlier = [...history].reverse().find((p) => p.month < month && (p.income_paise || p.expenses_paise || p.investments_paise));

  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      <Header title="Insights" />
      <ScrollView contentContainerStyle={styles.content}>
        <MonthSwitcher month={month} max={thisMonth} onChange={setMonth} />
        {empty ? (
          <View style={[styles.card, styles.empty, { backgroundColor: colors.surface }]}>
            <Txt variant="heading">Nothing recorded in {monthLabel(month)}</Txt>
            <Txt muted>Expenses, income and investments you add for this month show up here.</Txt>
            {earlier ? (
              <Button title={`See ${monthLabel(earlier.month)}`} variant="secondary" onPress={() => setMonth(earlier.month)} />
            ) : (
              <Button title="Add expense" variant="secondary" onPress={() => router.push("/add")} />
            )}
          </View>
        ) : (
          <>
            <Overview report={report} />
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={`${report.title} report`}
              accessibilityHint="Opens the monthly summary with insights"
              onPress={() => router.push({ pathname: "/report", params: { month } })}
              style={({ pressed }) => [styles.reportLink, { backgroundColor: colors.accentSoft, opacity: pressed ? 0.85 : 1 }]}
            >
              <SparklesIcon size={iconSize.sm} color={colors.onAccentSoft} />
              <View style={styles.fill}>
                <Txt variant="label" color={colors.onAccentSoft}>
                  {monthName(month)} report
                </Txt>
                <Txt variant="caption" color={colors.onAccentSoft}>
                  {report.insights.length ? report.insights[0]!.text : "Your month in a few lines"}
                </Txt>
              </View>
              <ChevronIcon direction="right" size={16} color={colors.onAccentSoft} />
            </Pressable>
            <Section title="Income vs spending">
              <IncomeSpendBars points={bars} selected={month} onSelect={setMonth} />
            </Section>
            <Section title="Where it went">
              <CategoryDonut categories={categories} total={report.summary.expenses_paise} />
            </Section>
            {methods.some((m) => m.amountPaise > 0) ? (
              <Section title="How you paid">
                <Bars items={methods.map((m) => ({ key: m.paymentMethod, label: methodLabel(m.paymentMethod), amount: m.amountPaise, share: m.shareBps }))} />
              </Section>
            ) : null}
            {accounts.some((a) => a.amountPaise > 0) ? (
              <Section title="Paid from">
                <Bars items={accounts.map((a) => ({ key: a.accountId ?? "none", label: a.name, amount: a.amountPaise, share: a.shareBps }))} />
              </Section>
            ) : null}
            <Section title={`Saved, last ${TREND_MONTHS} months`}>
              <SavingsTrend points={history} selected={month} />
            </Section>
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
              Card bills and cash withdrawals move money between your own accounts, so they never count as spending.
            </Txt>
          </>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

/** The four headline figures, each against last month. */
function Overview({ report }: { report: MonthlyReport }) {
  const { summary, changes } = report;
  const before = monthName(changes.previous_month);
  return (
    <Section title={report.is_partial ? `So far, ${report.days_counted} ${report.days_counted === 1 ? "day" : "days"}` : "Overview"}>
      <View style={styles.grid}>
        <Stat
          label="Spent"
          value={formatInr(summary.expenses_paise)}
          hint={summary.refunds_paise ? `after ${formatInr(summary.refunds_paise)} refunds` : undefined}
          delta={deltaLabel(changes.expenses, before, false)}
        />
        <Stat label="Income" value={formatInr(summary.income_paise)} delta={deltaLabel(changes.income, before, true)} />
        <Stat label="Invested" value={formatInr(summary.investments_paise)} delta={deltaLabel(changes.investments, before, true)} />
        <Stat
          label="Saved"
          value={formatInr(summary.savings_paise)}
          hint={summary.savings_rate_bps === null ? "no income yet" : `${rateLabel(summary.savings_rate_bps)} of income`}
          delta={deltaLabel(changes.savings, before, true)}
        />
      </View>
    </Section>
  );
}

// ---- charts -----------------------------------------------------------------------------------

const BAR_HEIGHT = 120;

/** Paired monthly bars. Tapping a month opens it. */
function IncomeSpendBars({ points, selected, onSelect }: { points: Parameters<typeof incomeExpenseBars>[0]; selected: string; onSelect: (m: string) => void }) {
  const { colors } = useTheme();
  const bars = incomeExpenseBars(points);
  const income = colors.success;
  const spent = colors.primary;
  return (
    <View style={styles.block}>
      <View style={styles.legend}>
        <Dot color={income} label="Income" />
        <Dot color={spent} label="Spent" />
      </View>
      <View style={[styles.barChart, { height: BAR_HEIGHT + 28 }]}>
        {bars.map((b) => {
          const on = b.month === selected;
          return (
            <Pressable
              key={b.month}
              accessibilityRole="button"
              accessibilityState={{ selected: on }}
              accessibilityLabel={`${monthLabel(b.month)}: income ${formatInr(b.income)}, spent ${formatInr(b.expenses)}`}
              onPress={() => onSelect(b.month)}
              style={styles.barColumn}
            >
              <View style={[styles.barPair, { height: BAR_HEIGHT }]}>
                <View style={[styles.barStick, { height: Math.max(2, b.incomeRatio * BAR_HEIGHT), backgroundColor: income, opacity: on ? 1 : 0.45 }]} />
                <View style={[styles.barStick, { height: Math.max(2, b.expensesRatio * BAR_HEIGHT), backgroundColor: spent, opacity: on ? 1 : 0.45 }]} />
              </View>
              <Txt variant="caption" color={on ? colors.text : colors.textMuted} style={on ? styles.bold : undefined}>
                {b.label}
              </Txt>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const DONUT = 168;
const RING = 22;

/** Spending by category as a ring, total in the middle, legend below. */
function CategoryDonut({ categories, total }: { categories: ReturnType<typeof categorySpend>; total: number }) {
  const { colors } = useTheme();
  const slices = donutSlices(
    categories.map((c, i) => ({ key: c.categoryId ?? "none", label: c.name, amountPaise: c.amountPaise, color: c.color ?? PALETTE[i % PALETTE.length]! })),
    6,
    colors.border,
  );
  if (!slices.length) return <Txt muted>No spending this month.</Txt>;
  const summary = slices.map((s) => `${s.label} ${formatBps(Math.round(s.fraction * 10_000))}`).join(", ");
  return (
    <View style={styles.donutWrap}>
      <View style={styles.donutBox} accessible accessibilityLabel={`Spent ${formatInr(total)}: ${summary}`}>
        <Svg width={DONUT} height={DONUT}>
          {slices.map((s) => (
            <Path key={s.key} d={arcPath(DONUT, DONUT / 2, RING, s.start, s.end)} fill={s.color ?? colors.border} stroke={colors.surface} strokeWidth={2} />
          ))}
        </Svg>
        <View style={styles.donutCenter} pointerEvents="none">
          <Txt variant="caption" muted>
            Spent
          </Txt>
          <Txt variant="heading" numeric numberOfLines={1} adjustsFontSizeToFit>
            {formatInr(total)}
          </Txt>
        </View>
      </View>
      <View style={styles.block}>
        {slices.map((s) => (
          <View key={s.key} style={styles.legendRow} accessible accessibilityLabel={`${s.label}: ${formatInr(s.amountPaise)}`}>
            <View style={[styles.swatch, { backgroundColor: s.color ?? colors.border }]} />
            <Txt numberOfLines={1} style={styles.fill}>
              {s.label}
            </Txt>
            <Txt variant="caption" muted numeric>
              {formatBps(Math.round(s.fraction * 10_000))}
            </Txt>
            <Txt variant="bodyStrong" numeric style={styles.legendAmount}>
              {formatInr(s.amountPaise)}
            </Txt>
          </View>
        ))}
      </View>
    </View>
  );
}

const TREND_HEIGHT = 120;

/** Monthly savings as a line, zero as a dashed baseline; the chosen month is marked. */
function SavingsTrend({ points, selected }: { points: ReturnType<typeof trends>; selected: string }) {
  const { colors } = useTheme();
  const [width, setWidth] = useState(0);
  const onLayout = (e: LayoutChangeEvent) => setWidth(e.nativeEvent.layout.width);
  const line = linePoints(points.map((p) => ({ month: p.month, value: p.savings_paise })), width, TREND_HEIGHT, 8);
  const current = points.find((p) => p.month === selected);
  const marker = line.points.find((p) => p.month === selected);
  const best = points.reduce((a, b) => (b.savings_paise > a.savings_paise ? b : a), points[0]!);
  return (
    <View style={styles.block}>
      <View style={styles.trendHead}>
        <Txt variant="heading" numeric>
          {formatInr(current?.savings_paise ?? 0)}
        </Txt>
        <Txt variant="caption" muted>
          in {monthName(selected)}, {rateLabel(current?.savings_rate_bps)} of income
        </Txt>
      </View>
      <View
        onLayout={onLayout}
        style={{ height: TREND_HEIGHT }}
        accessible
        accessibilityLabel={`Savings over ${points.length} months. Best: ${monthLabel(best.month)}, ${formatInr(best.savings_paise)}.`}
      >
        {width > 0 ? (
          <Svg width={width} height={TREND_HEIGHT}>
            <SvgLine x1={0} x2={width} y1={line.baseline} y2={line.baseline} stroke={colors.border} strokeWidth={1} strokeDasharray="4 4" />
            <Path d={line.path} stroke={colors.primary} strokeWidth={2.5} fill="none" strokeLinejoin="round" strokeLinecap="round" />
            {marker ? <Circle cx={marker.x} cy={marker.y} r={5} fill={colors.surface} stroke={colors.primary} strokeWidth={2.5} /> : null}
          </Svg>
        ) : null}
      </View>
      <View style={styles.trendAxis}>
        <Txt variant="caption" muted>
          {shortMonth(points[0]!.month)}
        </Txt>
        <Txt variant="caption" muted>
          {shortMonth(points.at(-1)!.month)}
        </Txt>
      </View>
    </View>
  );
}

function Bars({ items }: { items: { key: string; label: string; amount: number; share: number | null }[] }) {
  const { colors } = useTheme();
  const shown = items.filter((i) => i.amount > 0);
  const max = Math.max(1, ...shown.map((i) => i.amount));
  return (
    <>
      {shown.map((i) => (
        <View key={i.key} style={styles.bar} accessible accessibilityLabel={`${i.label}: ${formatInr(i.amount)}${i.share !== null ? `, ${formatBps(i.share)}` : ""}`}>
          <View style={styles.barText}>
            <Txt variant="bodyStrong" numberOfLines={1} style={styles.fill}>
              {i.label}
            </Txt>
            {i.share !== null ? (
              <Txt variant="caption" muted numeric>
                {formatBps(i.share)}
              </Txt>
            ) : null}
            <Txt variant="bodyStrong" numeric>
              {formatInr(i.amount)}
            </Txt>
          </View>
          <View style={[styles.track, { backgroundColor: colors.surfaceMuted }]}>
            <View style={[styles.fillBar, { width: `${Math.max(i.amount / max, 0.02) * 100}%`, backgroundColor: colors.primary }]} />
          </View>
        </View>
      ))}
    </>
  );
}

// ---- the monthly report -----------------------------------------------------------------------

/** The phone's report at once; the server's replaces it when online and fully synced. */
function useMonthlyReport(month: string): { report: MonthlyReport; checking: boolean } {
  const local = useLive(() => monthReport(store, month, localDate()), TABLES);
  const version = JSON.stringify(local.summary);
  const [fetched, setFetched] = useState<{ key: string; report: MonthlyReport | null } | null>(null);
  const key = `${month}|${version}`;
  useEffect(() => {
    let live = true;
    void serverReport(month).then((report) => {
      if (live) setFetched({ key: `${month}|${version}`, report });
    });
    return () => {
      live = false;
    };
  }, [month, version]);
  const current = fetched?.key === key ? fetched.report : null;
  return { report: current ?? local, checking: fetched?.key !== key };
}

export function ReportScreen() {
  const { colors } = useTheme();
  const params = useLocalSearchParams<{ month?: string }>();
  const month = /^\d{4}-\d{2}$/.test(params.month ?? "") ? params.month! : addMonths(monthOf(localDate()), -1);
  const { report, checking } = useMonthlyReport(month);
  const { summary, changes } = report;
  const before = monthName(changes.previous_month);
  const empty = useLive(() => isEmptyMonth(store, month), TABLES);
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      <Header title={report.title} right={checking ? <ActivityIndicator color={colors.textMuted} accessibilityLabel="Checking with the server" /> : null} />
      <ScrollView contentContainerStyle={styles.content}>
        {empty ? (
          <View style={[styles.card, styles.empty, { backgroundColor: colors.surface }]}>
            <Txt variant="heading">No report for {report.title}</Txt>
            <Txt muted>Nothing was recorded this month, so there is nothing to sum up yet.</Txt>
          </View>
        ) : (
          <ReportBody report={report} before={before} summary={summary} />
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

function ReportBody({ report, before, summary }: { report: MonthlyReport; before: string; summary: MonthlyReport["summary"] }) {
  const { colors } = useTheme();
  const { changes } = report;
  const rate = summary.savings_rate_bps;
  return (
    <>
      <View style={[styles.card, styles.hero, { backgroundColor: colors.surface }]}>
        {report.is_partial ? (
          <Txt variant="eyebrow" muted>
            SO FAR · {report.days_counted} {report.days_counted === 1 ? "DAY" : "DAYS"}
          </Txt>
        ) : null}
        <Txt variant="caption" muted>
          {summary.savings_paise >= 0 ? "You saved" : "You spent more than you earned by"}
        </Txt>
        <Txt variant="display" numeric numberOfLines={1} adjustsFontSizeToFit>
          {formatInr(Math.abs(summary.savings_paise))}
        </Txt>
        <Txt muted>
          {rate === null ? "No income recorded this month" : `${rateLabel(rate)} of your income`}
          {changes.savings_rate.previous_bps !== null && rate !== null ? ` · ${rateLabel(changes.savings_rate.previous_bps)} in ${before}` : ""}
        </Txt>
        <View style={[styles.divider, { backgroundColor: colors.border }]} />
        <DeltaLine label="Income" value={summary.income_paise} delta={deltaLabel(changes.income, before, true)} />
        <DeltaLine label="Spent" value={summary.expenses_paise} delta={deltaLabel(changes.expenses, before, false)} />
        <DeltaLine label="Invested" value={summary.investments_paise} delta={deltaLabel(changes.investments, before, true)} />
      </View>
      {report.insights.length ? (
        <View style={styles.block}>
          <Txt variant="eyebrow" muted accessibilityRole="header" style={styles.eyebrowPad}>
            WHAT STOOD OUT
          </Txt>
          {report.insights.map((i) => (
            <InsightCard key={`${i.code}:${i.text}`} insight={i} />
          ))}
        </View>
      ) : null}
      {report.top_categories.length ? (
        <Section title="Top categories">
          {report.top_categories.map((c, i) => (
            <View key={c.category_id ?? "none"} style={styles.legendRow} accessible accessibilityLabel={`${c.name}: ${formatInr(c.amount_paise)}`}>
              <IconBadge icon={c.icon} color={c.color ?? PALETTE[i % PALETTE.length]} category size="xs" />
              <Txt numberOfLines={1} style={styles.fill}>
                {c.name}
              </Txt>
              <Txt variant="caption" muted numeric>
                {c.share_bps === null ? "" : formatBps(c.share_bps)}
              </Txt>
              <Txt variant="bodyStrong" numeric style={styles.legendAmount}>
                {formatInr(c.amount_paise)}
              </Txt>
            </View>
          ))}
        </Section>
      ) : null}
      {report.payment_methods.some((m) => m.amount_paise > 0) ? (
        <Section title="How you paid">
          <Bars items={report.payment_methods.map((m) => ({ key: m.payment_method, label: methodLabel(m.payment_method), amount: m.amount_paise, share: m.share_bps }))} />
        </Section>
      ) : null}
      <Section title="Cash and card">
        <Line label="Cash withdrawn" value={formatInr(report.cash.withdrawals_paise)} />
        <Line label="Spent in cash" value={formatInr(report.cash.spending_paise)} />
        <Line label="Spent on card" value={formatInr(report.credit_cards.spending_paise)} />
        <Line label="Card due at month end" value={formatInr(report.credit_cards.outstanding_paise)} strong />
      </Section>
    </>
  );
}

const TONE_ICON = { positive: TrendUpIcon, attention: TrendDownIcon, neutral: SparklesIcon } as const;

/** One insight: an icon for its tone and the sentence. The tone is also stated for screen readers. */
export function InsightCard({ insight }: { insight: Insight }) {
  const { colors } = useTheme();
  const look = {
    positive: { bg: colors.surface, ink: colors.success, label: "Good news" },
    attention: { bg: colors.surface, ink: colors.danger, label: "Worth a look" },
    neutral: { bg: colors.surface, ink: colors.primary, label: "Note" },
  }[insight.tone];
  const Icon = TONE_ICON[insight.tone];
  return (
    <View style={[styles.insight, { backgroundColor: look.bg }]} accessible accessibilityLabel={`${look.label}. ${insight.text}`}>
      <View style={[styles.insightIcon, { backgroundColor: colors.surfaceMuted }]}>
        <Icon size={18} color={look.ink} />
      </View>
      <Txt style={styles.fill}>{insight.text}</Txt>
    </View>
  );
}

// ---- small parts ------------------------------------------------------------------------------

function Header({ title, right }: { title: string; right?: ReactNode }) {
  const { colors } = useTheme();
  return (
    <View style={styles.header}>
      <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
      <Txt variant="heading" accessibilityRole="header" numberOfLines={1} style={styles.fill}>
        {title}
      </Txt>
      {right}
    </View>
  );
}

function MonthSwitcher({ month, max, onChange }: { month: string; max: string; onChange: (m: string) => void }) {
  const { colors } = useTheme();
  return (
    <View style={styles.monthRow}>
      <IconButton label="Previous month" onPress={() => onChange(addMonths(month, -1))} icon={<ChevronIcon direction="left" size={iconSize.sm} color={colors.text} />} />
      <Txt variant="bodyStrong" style={styles.monthText} accessibilityLiveRegion="polite">
        {monthLabel(month)}
      </Txt>
      {month < max ? (
        <IconButton label="Next month" onPress={() => onChange(addMonths(month, 1))} icon={<ChevronIcon direction="right" size={iconSize.sm} color={colors.text} />} />
      ) : (
        <View style={styles.spacer} />
      )}
    </View>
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

function useToneColor(tone: DeltaTone): string {
  const { colors } = useTheme();
  return tone === "good" ? colors.success : tone === "bad" ? colors.danger : colors.textMuted;
}

function Stat({ label, value, hint, delta }: { label: string; value: string; hint?: string; delta: { text: string; tone: DeltaTone } }) {
  const color = useToneColor(delta.tone);
  return (
    <View style={styles.stat} accessible accessibilityLabel={`${label}: ${value}${hint ? `, ${hint}` : ""}. ${delta.text}`}>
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
      <Txt variant="caption" color={color} numberOfLines={1}>
        {delta.text}
      </Txt>
    </View>
  );
}

function DeltaLine({ label, value, delta }: { label: string; value: number; delta: { text: string; tone: DeltaTone } }) {
  const color = useToneColor(delta.tone);
  return (
    <View style={styles.line} accessible accessibilityLabel={`${label}: ${formatInr(value)}. ${delta.text}`}>
      <View style={styles.fill}>
        <Txt>{label}</Txt>
        <Txt variant="caption" color={color}>
          {delta.text}
        </Txt>
      </View>
      <Txt variant="bodyStrong" numeric>
        {formatInr(value)}
      </Txt>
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

function Dot({ color, label }: { color: string; label: string }) {
  return (
    <View style={styles.dotRow}>
      <View style={[styles.swatch, { backgroundColor: color }]} />
      <Txt variant="caption" muted>
        {label}
      </Txt>
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  bold: { fontFamily: fonts.bodyBold },
  header: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingVertical: space.sm },
  content: { paddingHorizontal: space.lg, paddingBottom: space.xxl, gap: space.md },
  monthRow: { flexDirection: "row", alignItems: "center", gap: space.md },
  monthText: { flex: 1, textAlign: "center" },
  spacer: { width: 44, height: 44 },
  card: { padding: space.lg, gap: space.md, borderRadius: radius.xl, borderCurve: "continuous" },
  empty: { gap: space.sm, paddingVertical: space.xl },
  block: { gap: space.sm },
  grid: { flexDirection: "row", flexWrap: "wrap", rowGap: space.lg },
  stat: { width: "50%", gap: 2, paddingRight: space.md },
  reportLink: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, borderRadius: radius.lg, borderCurve: "continuous" },
  legend: { flexDirection: "row", gap: space.lg },
  dotRow: { flexDirection: "row", alignItems: "center", gap: 6 },
  swatch: { width: 10, height: 10, borderRadius: 5 },
  barChart: { flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between" },
  barColumn: { flex: 1, alignItems: "center", gap: space.xs, minHeight: 44 },
  barPair: { flexDirection: "row", alignItems: "flex-end", gap: 3 },
  barStick: { width: 12, borderRadius: 4 },
  donutWrap: { gap: space.lg },
  donutBox: { alignSelf: "center", width: DONUT, height: DONUT },
  donutCenter: { position: "absolute", top: 0, right: 0, bottom: 0, left: 0, alignItems: "center", justifyContent: "center", paddingHorizontal: RING + space.sm },
  legendRow: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: 32 },
  legendAmount: { minWidth: 72, textAlign: "right" },
  trendHead: { gap: 2 },
  trendAxis: { flexDirection: "row", justifyContent: "space-between" },
  bar: { gap: 6 },
  barText: { flexDirection: "row", alignItems: "center", gap: space.sm },
  track: { height: 8, borderRadius: 4, overflow: "hidden" },
  fillBar: { height: 8, borderRadius: 4 },
  line: { flexDirection: "row", alignItems: "center", minHeight: 32, gap: space.md },
  footnote: { paddingHorizontal: space.sm },
  hero: { gap: space.xs },
  divider: { height: StyleSheet.hairlineWidth, marginVertical: space.sm },
  eyebrowPad: { paddingHorizontal: space.sm },
  insight: { flexDirection: "row", alignItems: "flex-start", gap: space.md, padding: space.lg, borderRadius: radius.lg, borderCurve: "continuous" },
  insightIcon: { width: 32, height: 32, borderRadius: 16, alignItems: "center", justifyContent: "center" },
});
