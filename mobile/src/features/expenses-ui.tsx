/**
 * Task 8 screens: home, the quick-add / edit sheet and the expense list. Small parts used only
 * here (keypad, category option, expense row, day header) live in this file as well.
 */
import * as Haptics from "expo-haptics";
import { router, useIsFocused } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { type ReactNode, useMemo, useState } from "react";
import {
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  SectionList,
  StyleSheet,
  View,
} from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import Svg, { Defs, G, LinearGradient, Mask, Path, RadialGradient, Rect, Stop } from "react-native-svg";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { addDays, addMonths, dayLabel, localDate, monthLabel, monthName, monthOf } from "@/domain/dates";
import { CATEGORY_COLORS, CATEGORY_INK } from "@/domain/seed";
import { HasRefundsError, refundableAmount } from "@/features/entries";
import { failedOps } from "@/sync/local";
import { useSyncState } from "@/sync/runtime";
import type { ExpenseDraft, ExpenseErrors } from "@/domain/expense";
import type { PaymentMethod } from "@/domain/inference";
import { formatInr, formatTypedAmount, type KeypadKey, pressKey } from "@/domain/money";
import {
  type AccountBalance,
  accountBalances,
  accountOptions,
  categoryOptions,
  deleteExpense,
  draftFromTransaction,
  groupByDay,
  type ListItem,
  listTransactions,
  type MethodBalance,
  methodBalances,
  monthSummary,
  newExpenseDraft,
  recentCategoryIds,
  recentTransactions,
  restoreExpense,
  saveExpense,
  spentBetween,
  undoAdd,
} from "@/features/expenses";
import { restartOnboarding } from "@/features/onboarding-logic";
import {
  Button,
  CalendarSheet,
  FilterChip,
  FormInput,
  Gap,
  useKeyboardVisible,
  IconBadge,
  IconButton,
  Picker,
  Segmented,
  showToast,
  Txt,
} from "@/ui/components";
import { BinIcon, CalendarIcon, CancelIcon, ChevronIcon, CloudSyncIcon, PlusIcon, SearchIcon } from "@/ui/icons";
import { Logo } from "@/ui/logo";
import { fonts, iconSize, minTouch, radius, space, useTheme } from "@/ui/theme";

const METHODS: readonly { value: PaymentMethod; label: string }[] = [
  { value: "UPI", label: "UPI" },
  { value: "CARD", label: "Card" },
  { value: "CASH", label: "Cash" },
];
const METHOD_NAME: Record<PaymentMethod, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash" };

// ---- home ------------------------------------------------------------------------------------

/** Ocean palette. The header uses the darker stops so white text stays at 4.9:1 or better. */
const OCEAN = {
  deep: "#03045E",
  french: "#023E8A",
  teal: "#0077B6",
  blueGreen: "#0096C7",
  surf: "#00B4D8",
  aqua: "#48CAE4",
  cyan: "#CAF0F8",
} as const;

export function HomeScreen() {
  const { colors } = useTheme();
  const focused = useIsFocused();
  const today = localDate();
  const summary = useLive(() => monthSummary(store, today), ["transactions"]);
  const balances = useLive(() => methodBalances(store), ["transactions", "accounts", "payment_method_defaults"]);
  const recent = useLive(() => recentTransactions(store, today), ["transactions", "categories"]);
  const groups = groupByDay(recent);
  return (
    <View style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      {focused ? <StatusBar style="light" /> : null}
      <ScrollView contentContainerStyle={styles.homeContent} showsVerticalScrollIndicator={false}>
        {/* Fills the space revealed when the list is pulled down past the top. */}
        <View style={[styles.overscroll, { backgroundColor: OCEAN.deep }]} />
        <HomeHeader spentPaise={summary.spentPaise} month={summary.month} />
        <BalanceCard balances={balances} />

        <View style={styles.homeBody}>
          <View style={styles.sectionHead}>
            <Txt variant="heading" accessibilityRole="header">
              Recent
            </Txt>
            {recent.length > 0 ? (
              <Button title="See all" variant="text" size="sm" fullWidth={false} onPress={() => router.push("/transactions")} />
            ) : null}
          </View>
          {groups.length === 0 ? (
            <View style={[styles.empty, { backgroundColor: colors.surface }]}>
              <Txt variant="bodyStrong">No expenses yet</Txt>
              <Txt muted>Tap Add expense below. Your first one takes a few seconds.</Txt>
            </View>
          ) : (
            groups.map((group) => (
              <View key={group.day}>
                <DayHeader day={group.day} totalPaise={group.totalPaise} today={today} />
                <View style={[styles.dayCard, { backgroundColor: colors.surface }]}>
                  {group.items.map((item, i) => (
                    <ExpenseRow key={item.id} item={item} divider={i > 0} />
                  ))}
                </View>
              </View>
            ))
          )}

          {__DEV__ ? (
            <>
              <Gap size="xxl" />
              {/* Testing aid: development builds only. Keeps your data; finishing updates it. */}
              <Button
                title="Replay onboarding"
                variant="text"
                size="sm"
                onPress={() => {
                  restartOnboarding(store);
                  router.replace("/onboarding");
                }}
              />
            </>
          ) : null}
        </View>
      </ScrollView>
      <AddButton />
    </View>
  );
}

/**
 * How far the gradient reaches below the header before it is gone: just past the bottom of the
 * balance card (which overlaps the header by 56pt and is about 120pt tall), so the "Recent"
 * heading sits on the plain page.
 */
const HERO_TAIL = 80;
/** The header's bottom padding; the gradient stays opaque down to just below the month total. */
const HERO_PAD = 84;

/**
 * Full-width header from the top edge on a glassy ocean mesh gradient: soft teal, turquoise
 * and blue-green glows over deep twilight and a diagonal white sheen. The gradient reaches
 * HERO_TAIL below the header and turns transparent through an alpha mask, so the blue itself
 * dissolves into the page (instead of the page colour washing over it). The SVG is sized from
 * onLayout in pixels; percentage sizes resolved before layout and left part unpainted.
 */
function HomeHeader({ spentPaise, month }: { spentPaise: number; month: string }) {
  const insets = useSafeAreaInsets();
  const [size, setSize] = useState({ width: 0, height: 0 });
  const w = size.width;
  const h = size.height + HERO_TAIL;
  // Opaque behind the logo and month total, then eased out to transparent at the very end.
  const solid = h > HERO_TAIL ? (size.height - HERO_PAD + 8) / h : 0.5;
  const at = (t: number) => solid + (1 - solid) * t;
  return (
    <View
      style={[styles.hero, { paddingTop: insets.top + space.sm }]}
      onLayout={(e) => setSize({ width: e.nativeEvent.layout.width, height: e.nativeEvent.layout.height })}
    >
      {w > 0 ? (
        <Svg style={[styles.heroArt, { height: h }]} width={w} height={h} pointerEvents="none">
          <Defs>
            <LinearGradient id="base" x1="0" y1="0" x2="0.3" y2="1">
              <Stop offset="0" stopColor={OCEAN.deep} />
              <Stop offset="1" stopColor={OCEAN.french} />
            </LinearGradient>
            <RadialGradient id="teal" cx={w * 0.8} cy={h * 0.17} r={w * 0.64} gradientUnits="userSpaceOnUse">
              <Stop offset="0" stopColor={OCEAN.teal} />
              <Stop offset="1" stopColor={OCEAN.teal} stopOpacity={0} />
            </RadialGradient>
            <RadialGradient id="surf" cx={w * 1.03} cy={h * 0.7} r={w * 0.59} gradientUnits="userSpaceOnUse">
              <Stop offset="0" stopColor={OCEAN.surf} stopOpacity={0.85} />
              <Stop offset="1" stopColor={OCEAN.surf} stopOpacity={0} />
            </RadialGradient>
            <RadialGradient id="green" cx={w * 0.05} cy={h * 0.77} r={w * 0.5} gradientUnits="userSpaceOnUse">
              <Stop offset="0" stopColor={OCEAN.blueGreen} stopOpacity={0.6} />
              <Stop offset="1" stopColor={OCEAN.blueGreen} stopOpacity={0} />
            </RadialGradient>
            <RadialGradient id="aqua" cx={w * 0.62} cy={h * 0.05} r={w * 0.3} gradientUnits="userSpaceOnUse">
              <Stop offset="0" stopColor={OCEAN.aqua} stopOpacity={0.35} />
              <Stop offset="1" stopColor={OCEAN.aqua} stopOpacity={0} />
            </RadialGradient>
            <LinearGradient id="sheen" x1="0" y1="0" x2="1" y2="1">
              <Stop offset="0" stopColor="#FFFFFF" stopOpacity={0.16} />
              <Stop offset="0.45" stopColor="#FFFFFF" stopOpacity={0} />
              <Stop offset="1" stopColor="#FFFFFF" stopOpacity={0.06} />
            </LinearGradient>
            <LinearGradient id="shade" x1="0" y1="0" x2="0" y2="1">
              <Stop offset="0" stopColor={OCEAN.deep} stopOpacity={0.35} />
              <Stop offset="0.25" stopColor={OCEAN.deep} stopOpacity={0} />
            </LinearGradient>
            {/* Fully opaque behind the month total, then eased out to transparent. */}
            <LinearGradient id="alpha" x1="0" y1="0" x2="0" y2="1">
              <Stop offset={solid} stopColor="#FFFFFF" stopOpacity={1} />
              <Stop offset={at(0.3)} stopColor="#FFFFFF" stopOpacity={0.82} />
              <Stop offset={at(0.6)} stopColor="#FFFFFF" stopOpacity={0.45} />
              <Stop offset={at(0.85)} stopColor="#FFFFFF" stopOpacity={0.14} />
              <Stop offset={1} stopColor="#FFFFFF" stopOpacity={0} />
            </LinearGradient>
            <Mask id="dissolve" maskUnits="userSpaceOnUse" x={0} y={0} width={w} height={h}>
              <Rect x={0} y={0} width={w} height={h} fill="url(#alpha)" />
            </Mask>
          </Defs>
          <G mask="url(#dissolve)">
            {["base", "teal", "surf", "green", "aqua", "sheen", "shade"].map((id) => (
              <Rect key={id} x={0} y={0} width={w} height={h} fill={`url(#${id})`} />
            ))}
          </G>
        </Svg>
      ) : null}

      <View style={styles.heroTop}>
        <Logo size={28} wordColor="#FFFFFF" />
        <View style={styles.heroActions}>
          <SyncButton />
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Search expenses"
            onPress={() => router.push("/transactions")}
            style={({ pressed }) => [styles.heroButton, { opacity: pressed ? 0.7 : 1 }]}
          >
            <SearchIcon size={iconSize.sm} color="#FFFFFF" />
          </Pressable>
        </View>
      </View>

      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${monthName(month)} spending: ${formatInr(spentPaise)}`}
        accessibilityHint="Opens insights for the month"
        onPress={() => router.push("/insights")}
        style={({ pressed }) => [styles.heroTotal, { opacity: pressed ? 0.8 : 1 }]}
      >
        <View style={styles.heroEyebrow}>
          <Txt variant="eyebrow" color={OCEAN.cyan}>
            {monthName(month).toUpperCase()} SPENDING
          </Txt>
          <ChevronIcon direction="right" size={14} color={OCEAN.cyan} />
        </View>
        <Txt variant="display" numeric color="#FFFFFF" style={styles.big} numberOfLines={1} adjustsFontSizeToFit>
          {formatInr(spentPaise)}
        </Txt>
      </Pressable>
    </View>
  );
}

/** Backup & sync. A red dot when changes need attention or the sign-in expired. */
function SyncButton() {
  const sync = useSyncState();
  const failed = useLive(() => failedOps(store).length, ["outbox"]);
  const alert = sync.signedIn && (failed > 0 || sync.last === "auth_required");
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={sync.signedIn ? `Backup and sync${alert ? ", needs attention" : ""}` : "Back up your data"}
      onPress={() => router.push("/account")}
      style={({ pressed }) => [styles.heroButton, { opacity: pressed ? 0.7 : 1 }]}
    >
      <CloudSyncIcon size={iconSize.sm} color="#FFFFFF" />
      {alert ? <View style={styles.alertDot} /> : null}
    </Pressable>
  );
}

/** Solid white card overlapping the header's bottom edge: Cash, UPI, Card and a link to all accounts. */
function BalanceCard({ balances }: { balances: MethodBalance[] }) {
  const { colors } = useTheme();
  return (
    <View style={[styles.balanceCard, { backgroundColor: colors.surface }]}>
      {balances.length > 0 ? (
        <View style={styles.balances}>
          {balances.map(({ method, label, account }, i) => {
            const owed = account.type === "CREDIT_CARD" && account.balancePaise < 0;
            const value = formatInr(owed ? -account.balancePaise : account.balancePaise);
            // Shown only where it applies: withdraw into cash, pay a card that has something due.
            const action =
              method === "CASH"
                ? { label: "Withdraw", params: { kind: "transfer", preset: "withdraw" } }
                : method === "CARD" && owed
                  ? { label: "Pay", params: { kind: "transfer", preset: "cardBill" } }
                  : null;
            return (
              <View key={method} style={[styles.balance, i > 0 && [styles.balanceDivider, { borderLeftColor: colors.border }]]}>
                <View accessible accessibilityLabel={`${label}, ${account.name}: ${value}${owed ? " due" : ""}`}>
                  <Txt variant="caption" muted numberOfLines={1}>
                    {owed ? `${label} due` : label}
                  </Txt>
                  <Txt variant="heading" numeric numberOfLines={1} adjustsFontSizeToFit>
                    {value}
                  </Txt>
                </View>
                {action ? (
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel={method === "CASH" ? "Withdraw cash" : "Pay card bill"}
                    hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                    onPress={() => router.push({ pathname: "/add", params: action.params })}
                    style={({ pressed }) => [styles.tileAction, { backgroundColor: colors.accentSoft, opacity: pressed ? 0.7 : 1 }]}
                  >
                    <Txt variant="caption" color={colors.onAccentSoft} style={styles.tileActionText}>
                      {action.label}
                    </Txt>
                  </Pressable>
                ) : null}
              </View>
            );
          })}
        </View>
      ) : null}
      <Pressable
        accessibilityRole="link"
        onPress={() => router.push("/accounts")}
        style={({ pressed }) => [styles.cardLink, { borderTopColor: colors.border, opacity: pressed ? 0.7 : 1 }]}
      >
        <Txt variant="label" color={colors.accent}>
          All accounts
        </Txt>
        <ChevronIcon direction="right" size={16} color={colors.accent} />
      </Pressable>
    </View>
  );
}

// ---- accounts --------------------------------------------------------------------------------

const ACCOUNT_KIND: Record<AccountBalance["type"], string> = {
  BANK: "Bank account",
  CREDIT_CARD: "Credit card",
  CASH: "Cash",
  INVESTMENT: "Investments",
  OTHER: "Other",
};

export function AccountsScreen() {
  const { colors } = useTheme();
  const balances = useLive(() => accountBalances(store), ["transactions", "accounts"]);
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.background }]}>
      <View style={styles.listHeader}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          Accounts
        </Txt>
      </View>
      <ScrollView contentContainerStyle={styles.listContent}>
        {balances.map((a) => {
          const owed = a.type === "CREDIT_CARD" && a.balancePaise < 0;
          return (
            <View key={a.id} style={[styles.accountRow, { borderBottomColor: colors.border }]} accessible>
              <View style={styles.fill}>
                <Txt variant="bodyStrong" numberOfLines={1}>
                  {a.name}
                </Txt>
                <Txt variant="caption" muted>
                  {ACCOUNT_KIND[a.type]}
                </Txt>
              </View>
              <View style={styles.accountValue}>
                <Txt variant="bodyStrong" numeric color={a.balancePaise < 0 && !owed ? colors.danger : colors.text}>
                  {formatInr(owed ? -a.balancePaise : a.balancePaise)}
                </Txt>
                {owed ? (
                  <Txt variant="caption" muted>
                    due
                  </Txt>
                ) : null}
              </View>
            </View>
          );
        })}
        <Gap size="lg" />
        <Txt variant="caption" muted>
          Balances start from the amounts you entered during setup and change with every expense you add.
        </Txt>
      </ScrollView>
    </SafeAreaView>
  );
}

/** The large Add button, bottom center, in the thumb zone. */
function AddButton() {
  const { colors } = useTheme();
  return (
    <SafeAreaView edges={["bottom"]} style={styles.fabWrap} pointerEvents="box-none">
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Add expense"
        onPress={() => router.push("/add")}
        style={({ pressed }) => [
          styles.fab,
          { backgroundColor: colors.primary, transform: [{ scale: pressed ? 0.97 : 1 }] },
        ]}
      >
        <PlusIcon size={iconSize.sm} color={colors.onPrimary} />
        <Txt variant="label" color={colors.onPrimary} style={styles.fabLabel}>
          Add expense
        </Txt>
      </Pressable>
    </SafeAreaView>
  );
}

// ---- list ------------------------------------------------------------------------------------

export function TransactionsScreen() {
  const { colors } = useTheme();
  const today = localDate();
  const [month, setMonth] = useState(monthOf(today));
  const [search, setSearch] = useState("");
  const [method, setMethod] = useState<PaymentMethod | null>(null);
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const categories = useMemo(() => store.categories({ includeInactive: true }).filter((c) => c.kind === "EXPENSE"), []);
  const items = useLive(
    () => listTransactions(store, { month, search, paymentMethod: method, categoryId }),
    ["transactions", "categories"],
  );
  const spent = groupByDay(items).reduce((sum, g) => sum + g.totalPaise, 0);
  const filtered = Boolean(search.trim() || method || categoryId);
  const sections = groupByDay(items).map((g) => ({ ...g, data: g.items }));
  const isCurrent = month === monthOf(today);
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      <View style={styles.listHeader}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          Transactions
        </Txt>
      </View>
      <SectionList
        sections={sections}
        keyExtractor={(item) => item.id}
        keyboardShouldPersistTaps="handled"
        stickySectionHeadersEnabled={false}
        contentContainerStyle={styles.listContent}
        ListHeaderComponent={
          <View style={styles.filters}>
            <View style={styles.monthRow}>
              <IconButton
                label="Previous month"
                onPress={() => setMonth((m) => addMonths(m, -1))}
                icon={<ChevronIcon direction="left" size={iconSize.sm} color={colors.text} />}
              />
              <View style={styles.monthText} accessible accessibilityLiveRegion="polite">
                <Txt variant="bodyStrong">{monthLabel(month)}</Txt>
                <Txt variant="caption" muted numeric>
                  {formatInr(spent)} {filtered ? "spent, matching" : "spent"}
                </Txt>
              </View>
              {isCurrent ? (
                <View style={styles.iconSpacer} />
              ) : (
                <IconButton
                  label="Next month"
                  onPress={() => setMonth((m) => addMonths(m, 1))}
                  icon={<ChevronIcon direction="right" size={iconSize.sm} color={colors.text} />}
                />
              )}
            </View>
            <FormInput
              size="md"
              value={search}
              onChangeText={setSearch}
              placeholder="Search description, notes or category"
              accessibilityLabel="Search expenses"
              returnKeyType="search"
              autoCorrect={false}
              leftIcon={<SearchIcon size={iconSize.sm} color={colors.textMuted} />}
            />
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips} accessibilityRole="radiogroup" accessibilityLabel="Payment method">
              <FilterChip label="All" selected={method === null} onPress={() => setMethod(null)} />
              {METHODS.map((m) => (
                <FilterChip key={m.value} label={m.label} selected={method === m.value} onPress={() => setMethod(m.value)} />
              ))}
            </ScrollView>
            <Picker
              label="Category"
              value={categoryId ?? "all"}
              options={[{ value: "all", label: "All categories" }, ...categories.map((c) => ({ value: c.id, label: c.name }))]}
              onValueChange={(v) => setCategoryId(v === "all" ? null : v)}
            />
          </View>
        }
        renderSectionHeader={({ section }) => <DayHeader day={section.day} totalPaise={section.totalPaise} today={today} />}
        renderItem={({ item, index, section }) => (
          <View
            style={[
              { backgroundColor: colors.surface },
              index === 0 && styles.groupTop,
              index === section.data.length - 1 && styles.groupBottom,
            ]}
          >
            <ExpenseRow item={item} divider={index > 0} />
          </View>
        )}
        ListEmptyComponent={
          <View style={[styles.empty, { backgroundColor: colors.surface }]}>
            <Txt variant="bodyStrong">{filtered ? "Nothing matches" : `Nothing in ${monthName(month)} yet`}</Txt>
            <Txt muted>{filtered ? "Try another word or clear a filter." : "Everything you add shows up here, grouped by day."}</Txt>
          </View>
        }
      />
    </SafeAreaView>
  );
}

function DayHeader({ day, totalPaise, today }: { day: string; totalPaise: number; today: string }) {
  return (
    <View style={styles.dayHeader} accessibilityRole="header">
      <Txt variant="eyebrow" muted>
        {dayLabel(day, today).toUpperCase()}
      </Txt>
      <Txt variant="caption" muted numeric>
        {formatInr(totalPaise)}
      </Txt>
    </View>
  );
}

export const TYPE_LOOK: Record<ListItem["type"], { label: string; color: string; path: string }> = {
  EXPENSE: { label: "Expense", color: CATEGORY_COLORS.orange, path: "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6" },
  INCOME: { label: "Income", color: CATEGORY_COLORS.green, path: "M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5M5 19h14" },
  TRANSFER: { label: "Transfer", color: CATEGORY_COLORS.cyan, path: "M5 8h13m0 0l-3.5-3.5M18 8l-3.5 3.5M19 16H6m0 0l3.5-3.5M6 16l3.5 3.5" },
  INVESTMENT: { label: "Investment", color: CATEGORY_COLORS.yellow, path: "M4 17l5-5 4 4 7-7m0 0h-5m5 0v5" },
  REFUND: { label: "Refund", color: CATEGORY_COLORS.blue, path: "M9 7L5 11l4 4M5 11h9a5 5 0 0 1 0 10h-2" },
};

/** A tile for a transaction type (icon on its pastel colour), used in menus and on entry sheets. */
export function TypeTile({ type, size = "sm" }: { type: ListItem["type"]; size?: "xs" | "sm" }) {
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

/** Expenses show their category tile; other types a tile for the type (income, transfer...). */
function TypeBadge({ item }: { item: ListItem }) {
  if (item.type === "EXPENSE") return <IconBadge icon={item.categoryIcon} color={item.categoryColor} category size="sm" />;
  return <TypeTile type={item.type} />;
}

function rowDetail(item: ListItem): string {
  const method = item.paymentMethod ? METHOD_NAME[item.paymentMethod] : null;
  const parts = (...p: (string | null)[]) => p.filter(Boolean).join(" · ");
  switch (item.type) {
    case "EXPENSE":
      return parts(item.description !== item.categoryName ? item.categoryName : null, method, item.accountName);
    case "INCOME":
      return parts("Income", item.toAccountName);
    case "TRANSFER":
      return `${item.accountName ?? "?"} → ${item.toAccountName ?? "?"}`;
    case "INVESTMENT":
      return parts("Investment", item.accountName && item.toAccountName ? `${item.accountName} → ${item.toAccountName}` : item.toAccountName);
    case "REFUND":
      return parts("Refund", item.categoryName, item.toAccountName);
  }
}

/** One transaction in a day group. `divider` draws the inset hairline above it. */
function ExpenseRow({ item, divider }: { item: ListItem; divider?: boolean }) {
  const { colors } = useTheme();
  const { signedIn } = useSyncState();
  const detail = rowDetail(item);
  // Only once there is an account to sync to; before that every row would be "not synced".
  const sync = signedIn && item.syncStatus !== "synced" ? item.syncStatus : null;
  const incoming = item.type === "INCOME" || item.type === "REFUND";
  const pending = item.status !== "POSTED";
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${item.description}, ${formatInr(item.amountPaise)}, ${detail}${pending ? ", not counted" : ""}${
        sync === "failed" ? ", couldn't sync" : sync === "pending" ? ", not synced yet" : ""
      }`}
      accessibilityHint="Opens it to edit or delete"
      onPress={() =>
        router.push(item.type === "EXPENSE" ? { pathname: "/add", params: { id: item.id } } : { pathname: "/entry", params: { id: item.id } })
      }
      style={({ pressed }) => [styles.expenseRow, pressed && { backgroundColor: colors.surfaceMuted }]}
    >
      {divider ? <View style={[styles.rowDivider, { backgroundColor: colors.border }]} /> : null}
      <TypeBadge item={item} />
      <View style={styles.fill}>
        <Txt variant="bodyStrong" numberOfLines={1}>
          {item.description}
        </Txt>
        <Txt variant="caption" muted numberOfLines={1}>
          {pending ? `${item.status === "SKIPPED" ? "Skipped" : "Waiting for approval"} · ${detail}` : detail}
        </Txt>
      </View>
      <Txt
        variant="bodyStrong"
        numeric
        color={pending ? colors.textMuted : incoming ? colors.success : colors.text}
        style={item.status === "SKIPPED" ? styles.struck : undefined}
      >
        {formatInr(item.amountPaise)}
      </Txt>
      {sync ? (
        <View
          style={[
            styles.syncDot,
            sync === "failed" ? { backgroundColor: colors.danger } : { borderWidth: 1.5, borderColor: colors.textMuted },
          ]}
        />
      ) : null}
    </Pressable>
  );
}

// ---- quick add / edit ------------------------------------------------------------------------

/** Examples for the Name field, matched to the chosen category. Empty name = the category name. */
const NAME_EXAMPLES: Record<string, string> = {
  Food: "e.g. Lunch, dinner, noodles",
  Transport: "e.g. Auto, metro, petrol",
  Shopping: "e.g. Groceries, shoes",
  "Bills & Utilities": "e.g. Electricity, Wi-Fi",
  "Health & Wellness": "e.g. Medicines, gym",
  Education: "e.g. Course, books",
  Entertainment: "e.g. Movie, concert",
  Travel: "e.g. Hotel, train ticket",
};

function namePlaceholder(category: string | undefined): string {
  return (category && NAME_EXAMPLES[category]) || "What was it for? (optional)";
}

export function QuickAddScreen({
  id,
  onTitlePress,
  initialAmount = "",
  onAmountChange,
}: {
  id?: string;
  /** Opens the type menu (Expense / Income / Transfer / Invest); only when adding. */
  onTitlePress?: () => void;
  /** An amount typed before switching type, so it isn't lost. */
  initialAmount?: string;
  onAmountChange?: (amount: string) => void;
}) {
  const { colors } = useTheme();
  const today = localDate();
  const [existing] = useState(() => (id ? store.transaction(id) : undefined));
  const [draft, setDraft] = useState<ExpenseDraft>(() =>
    existing && !existing.deletedAt
      ? draftFromTransaction(store, existing)
      : { ...newExpenseDraft(store, today), amount: initialAmount },
  );
  const [errors, setErrors] = useState<ExpenseErrors>({});
  // While the text keyboard is up the number pad steps aside, so the form keeps its room.
  const typing = useKeyboardVisible();
  const [more, setMore] = useState(() => Boolean(draft.accountId || draft.notes || draft.tripId));
  const categories = useMemo(() => categoryOptions(store, existing?.categoryId), [existing]);
  const recentIds = useMemo(() => new Set(recentCategoryIds(store).slice(0, 4)), []);
  const accounts = useMemo(() => accountOptions(store), []);
  const trips = useMemo(() => store.trips(), []);
  const defaults = useMemo(() => store.paymentDefaults(), []);
  const close = () => (router.canGoBack() ? router.back() : router.replace("/home"));

  if (id && (!existing || existing.deletedAt)) {
    return (
      <SheetFrame title="Expense" onClose={close}>
        <View style={styles.sheetBody}>
          <Txt variant="bodyStrong">This expense no longer exists</Txt>
          <Txt muted>It may have been deleted on this phone or another device.</Txt>
        </View>
      </SheetFrame>
    );
  }

  const update = (patch: Partial<ExpenseDraft>, fields: (keyof ExpenseErrors)[]) => {
    setDraft((d) => ({ ...d, ...patch }));
    setErrors((e) => {
      if (!fields.some((f) => e[f])) return e;
      const next = { ...e };
      for (const f of fields) delete next[f];
      return next;
    });
  };

  const category = categories.find((c) => c.id === draft.categoryId);
  const defaultAccount = accounts.find((a) => a.id === defaults[draft.paymentMethod]);

  const badge = (c: (typeof categories)[number]) => <IconBadge icon={c.icon} color={c.color} category size="xs" />;
  const toOption = (c: (typeof categories)[number]) => ({ value: c.id, label: c.name, icon: badge(c) });
  const recent = categories.filter((c) => recentIds.has(c.id));
  const others = categories.filter((c) => !recentIds.has(c.id));
  const categorySections = recent.length
    ? [{ title: "Recent", options: recent.map(toOption) }, { title: "More categories", options: others.map(toOption) }]
    : [{ options: others.map(toOption) }];

  const save = () => {
    const result = saveExpense(store, draft, today, id);
    if (!result.ok) {
      setErrors(result.errors);
      if (result.errors.account || result.errors.notes) setMore(true);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => {});
      return;
    }
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    const tx = result.transaction;
    close();
    if (id) {
      showToast("Changes saved");
    } else {
      const todayTotal = formatInr(spentBetween(store, today, today));
      showToast(`${category?.name ?? tx.description} ${formatInr(tx.amountPaise)} saved. Today: ${todayTotal}`, {
        label: "Undo",
        onPress: () => undoAdd(store, tx.id),
      });
    }
  };

  const remove = () => {
    if (!existing) return;
    Alert.alert("Delete this expense?", `${existing.description}, ${formatInr(existing.amountPaise)}`, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: () => {
          const snapshot = store.transaction(existing.id)!;
          try {
            deleteExpense(store, existing.id);
          } catch (error) {
            if (error instanceof HasRefundsError) return Alert.alert("Can't delete yet", error.message);
            throw error;
          }
          close();
          showToast("Expense deleted", { label: "Undo", onPress: () => restoreExpense(store, snapshot) });
        },
      },
    ]);
  };

  return (
    <SheetFrame
      title={id ? "Edit expense" : "New expense"}
      onTitlePress={id ? undefined : onTitlePress}
      titleIcon={id ? undefined : <TypeTile type="EXPENSE" size="xs" />}
      onClose={close}
      action={
        existing ? (
          <IconButton label="Delete expense" onPress={remove} icon={<BinIcon size={iconSize.sm} color={colors.danger} />} />
        ) : undefined
      }
    >
      <View style={styles.amountBox} accessible accessibilityLabel={`Amount ${formatTypedAmount(draft.amount)}`} accessibilityLiveRegion="polite">
        <Txt
          variant="display"
          numeric
          numberOfLines={1}
          adjustsFontSizeToFit
          color={draft.amount ? colors.heading : colors.textMuted}
          style={styles.amount}
        >
          {formatTypedAmount(draft.amount)}
        </Txt>
        {errors.amount ? <ErrorText text={errors.amount} /> : null}
      </View>

      <ScrollView style={styles.fill} contentContainerStyle={styles.sheetBody} keyboardShouldPersistTaps="handled">
        <View style={styles.block}>
          <Label text="Name" />
          <FormInput
            size="md"
            value={draft.description}
            onChangeText={(text) => update({ description: text }, ["description"])}
            placeholder={namePlaceholder(category?.name)}
            error={errors.description}
            maxLength={200}
            autoCapitalize="sentences"
            returnKeyType="done"
            submitBehavior="blurAndSubmit"
            accessibilityLabel="Name"
            accessibilityHint="Optional. Leave empty to use the category name."
          />
        </View>

        <View style={styles.block}>
          <Label text="Category" />
          <Picker
            label="Category"
            value={draft.categoryId ?? ""}
            options={[]}
            sections={categorySections}
            onValueChange={(v) => update({ categoryId: v }, ["category"])}
            renderTrigger={(open) => (
              <SelectBox
                onPress={open}
                accessibilityLabel={`Category: ${category?.name ?? "not chosen"}`}
                error={Boolean(errors.category)}
                left={category ? badge(category) : <View style={[styles.badgePlaceholder, { backgroundColor: colors.border }]} />}
                text={category?.name ?? "Choose a category"}
                placeholder={!category}
              />
            )}
          />
          {errors.category ? <ErrorText text={errors.category} /> : null}
        </View>

        <View style={styles.block}>
          <Label text="Paid with" />
          <Segmented
            label="Payment method"
            options={METHODS}
            value={draft.paymentMethod}
            onChange={(m) => update({ paymentMethod: m }, ["account"])}
          />
          {errors.account ? <ErrorText text={errors.account} /> : null}
        </View>

        <View style={styles.block}>
          <Label text="Date" />
          <DateField value={draft.occurredOn} today={today} error={errors.date} onChange={(day) => update({ occurredOn: day }, ["date"])} />
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityState={{ expanded: more }}
          accessibilityLabel="More options"
          accessibilityHint="Account, trip and notes"
          onPress={() => setMore((m) => !m)}
          style={styles.moreRow}
        >
          <Txt variant="label" color={colors.accent}>
            More
          </Txt>
          <Txt variant="caption" muted style={styles.fill} numberOfLines={1}>
            Account, trip, notes
          </Txt>
          <ChevronIcon direction={more ? "up" : "down"} size={iconSize.sm} color={colors.textMuted} />
        </Pressable>
        {more ? (
          <View style={styles.block}>
            <Label text="Paid from" />
            <Picker
              label="Paid from"
              value={draft.accountId ?? "auto"}
              options={[
                { value: "auto", label: `${METHOD_NAME[draft.paymentMethod]} default (${defaultAccount?.name ?? "not set"})` },
                ...accounts.map((a) => ({ value: a.id, label: a.name })),
              ]}
              onValueChange={(v) => update({ accountId: v === "auto" ? null : v }, ["account"])}
            />
            {trips.length > 0 ? (
              <>
                <Label text="Trip" />
                <Picker
                  label="Trip"
                  value={draft.tripId ?? "none"}
                  options={[{ value: "none", label: "No trip" }, ...trips.map((t) => ({ value: t.id, label: t.name }))]}
                  onValueChange={(v) => update({ tripId: v === "none" ? null : v }, [])}
                />
              </>
            ) : null}
            <Label text="Notes" />
            <FormInput
              size="md"
              value={draft.notes}
              onChangeText={(text) => update({ notes: text }, ["notes"])}
              error={errors.notes}
              maxLength={2000}
              multiline
              accessibilityLabel="Notes"
            />
          </View>
        ) : null}
        {existing && existing.type === "EXPENSE" ? (
          <RefundLink expenseId={existing.id} onOpen={() => router.replace({ pathname: "/entry", params: { kind: "refund", refundOf: existing.id } })} />
        ) : null}
      </ScrollView>

      <View style={styles.keypadArea}>
        {typing ? null : <Keypad
          onPress={(key) => {
            const amount = pressKey(draft.amount, key);
            update({ amount }, ["amount"]);
            onAmountChange?.(amount);
          }}
          onClear={() => {
            update({ amount: "" }, ["amount"]);
            onAmountChange?.("");
          }}
        />}
        <Button title={id ? "Save changes" : "Save"} onPress={save} />
      </View>

    </SheetFrame>
  );
}

/** Safe areas, keyboard avoidance and the sheet's header row (close, title, optional action). */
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
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === "ios" ? "padding" : undefined}>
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

/** A dropdown field in the app's input style: optional leading icon, text, chevron. */
export function SelectBox({
  onPress,
  accessibilityLabel,
  left,
  text,
  placeholder,
  error,
}: {
  onPress: () => void;
  accessibilityLabel: string;
  left?: ReactNode;
  text: string;
  placeholder?: boolean;
  error?: boolean;
}) {
  const { colors } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityHint="Opens a list to choose from"
      onPress={onPress}
      style={({ pressed }) => [
        styles.selectBox,
        {
          backgroundColor: pressed ? colors.surfaceMuted : colors.input,
          borderColor: error ? colors.danger : colors.inputBorder,
        },
      ]}
    >
      {left}
      <Txt variant="bodyStrong" numberOfLines={1} color={placeholder ? colors.textMuted : colors.text} style={styles.fill}>
        {text}
      </Txt>
      <ChevronIcon direction="down" size={iconSize.sm} color={colors.textMuted} />
    </Pressable>
  );
}

/** On an expense: how much has come back, and a way to record a refund. */
function RefundLink({ expenseId, onOpen }: { expenseId: string; onOpen: () => void }) {
  const { colors } = useTheme();
  const original = store.transaction(expenseId);
  const remaining = refundableAmount(store, expenseId);
  const refunded = original ? original.amountPaise - remaining : 0;
  return (
    <View style={[styles.refundBox, { backgroundColor: colors.surfaceMuted }]}>
      <View style={styles.fill}>
        <Txt variant="bodyStrong">Got money back?</Txt>
        <Txt variant="caption" muted>
          {refunded > 0 ? `${formatInr(refunded)} refunded so far. ${formatInr(remaining)} left.` : "Record a refund for this expense."}
        </Txt>
      </View>
      {remaining > 0 ? <Button title="Add refund" variant="secondary" size="sm" fullWidth={false} onPress={onOpen} /> : null}
    </View>
  );
}

/** Today / Yesterday / Earlier. Earlier opens the calendar; future days can't be picked. */
export function DateField({ value, today, onChange, error }: { value: string; today: string; onChange: (day: string) => void; error?: string }) {
  const { colors } = useTheme();
  const [open, setOpen] = useState(false);
  const yesterday = addDays(today, -1);
  const earlier = value !== today && value !== yesterday;
  return (
    <>
      <View style={styles.chips} accessibilityRole="radiogroup" accessibilityLabel="Date">
        <FilterChip label="Today" selected={value === today} onPress={() => onChange(today)} />
        <FilterChip label="Yesterday" selected={value === yesterday} onPress={() => onChange(yesterday)} />
        <FilterChip
          label={earlier ? dayLabel(value, today) : "Earlier"}
          selected={earlier}
          icon={<CalendarIcon size={16} color={earlier ? colors.onPrimary : colors.text} />}
          onPress={() => setOpen(true)}
        />
      </View>
      {error ? <ErrorText text={error} /> : null}
      <CalendarSheet
        key={open ? "open" : "closed"}
        visible={open}
        value={earlier ? value : addDays(today, -2)}
        maxDate={today}
        today={today}
        onSelect={onChange}
        onClose={() => setOpen(false)}
      />
    </>
  );
}

const KEYS: readonly KeypadKey[] = ["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "back"];
const KEY_LABEL: Partial<Record<KeypadKey, string>> = { ".": "Decimal point", back: "Delete" };

/** Number pad for the amount. No system keyboard, so it opens instantly. Hold delete to clear. */
export function Keypad({ onPress, onClear }: { onPress: (key: KeypadKey) => void; onClear: () => void }) {
  const { colors } = useTheme();
  return (
    <View style={styles.keypad}>
      {[0, 3, 6, 9].map((start) => (
        <View key={start} style={styles.keyRow}>
          {KEYS.slice(start, start + 3).map((key) => (
            <Pressable
              key={key}
              accessibilityRole="button"
              accessibilityLabel={KEY_LABEL[key] ?? key}
              accessibilityHint={key === "back" ? "Hold to clear the amount" : undefined}
              onPress={() => onPress(key)}
              onLongPress={key === "back" ? onClear : undefined}
              style={({ pressed }) => [styles.key, { backgroundColor: pressed ? colors.border : colors.surfaceMuted }]}
            >
              {key === "back" ? (
                <Svg width={26} height={26} viewBox="0 0 24 24" fill="none">
                  <Path d="M9 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6-7z" stroke={colors.text} strokeWidth={1.8} strokeLinejoin="round" />
                  <Path d="M12.5 9.5l5 5M17.5 9.5l-5 5" stroke={colors.text} strokeWidth={1.8} strokeLinecap="round" />
                </Svg>
              ) : (
                <Txt variant="title" style={styles.keyText}>
                  {key}
                </Txt>
              )}
            </Pressable>
          ))}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  homeContent: { paddingBottom: 128 },
  overscroll: { position: "absolute", top: -1000, left: 0, right: 0, height: 1000 },
  hero: { paddingHorizontal: space.xl, paddingBottom: HERO_PAD, gap: space.xxl },
  heroArt: { position: "absolute", top: 0, left: 0, right: 0 },
  heroTop: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  heroActions: { flexDirection: "row", gap: space.sm },
  alertDot: { position: "absolute", top: 9, right: 9, width: 10, height: 10, borderRadius: 5, backgroundColor: "#FF7979", borderWidth: 2, borderColor: "#023E8A" },
  heroButton: { width: 44, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center", backgroundColor: "rgba(255,255,255,0.16)" },
  heroTotal: { gap: space.xs, alignSelf: "flex-start" },
  heroEyebrow: { flexDirection: "row", alignItems: "center", gap: 4 },
  tileAction: { alignSelf: "flex-start", marginTop: space.sm, paddingHorizontal: space.md, paddingVertical: 4, borderRadius: 999 },
  tileActionText: { fontFamily: fonts.bodyBold },
  big: { fontSize: 46, lineHeight: 54 },
  balanceCard: {
    marginTop: -56,
    marginHorizontal: space.lg,
    borderRadius: radius.xl,
    borderCurve: "continuous",
    boxShadow: "0 8px 20px rgba(3, 4, 94, 0.14)",
  },
  balances: { flexDirection: "row", paddingHorizontal: space.lg, paddingTop: space.lg, paddingBottom: space.md },
  balance: { flex: 1, gap: 2, paddingRight: space.sm },
  balanceDivider: { borderLeftWidth: StyleSheet.hairlineWidth, paddingLeft: space.md },
  cardLink: {
    flexDirection: "row",
    alignItems: "center",
    gap: 2,
    minHeight: minTouch,
    paddingHorizontal: space.lg,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  homeBody: { paddingHorizontal: space.lg, paddingTop: space.lg, gap: space.xs },
  dayCard: { borderRadius: radius.lg, borderCurve: "continuous", overflow: "hidden" },
  groupTop: { borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, overflow: "hidden" },
  groupBottom: { borderBottomLeftRadius: radius.lg, borderBottomRightRadius: radius.lg, overflow: "hidden" },
  struck: { textDecorationLine: "line-through" },
  syncDot: { width: 8, height: 8, borderRadius: 4 },
  refundBox: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, borderRadius: radius.md, borderCurve: "continuous" },
  rowDivider: { position: "absolute", top: 0, left: 68, right: 0, height: StyleSheet.hairlineWidth },
  accountRow: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 64, borderBottomWidth: StyleSheet.hairlineWidth },
  accountValue: { alignItems: "flex-end" },
  sectionHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", minHeight: minTouch },
  empty: { borderRadius: radius.lg, borderCurve: "continuous", padding: space.lg, gap: space.xs },
  dayHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingTop: space.lg, paddingBottom: space.sm, paddingHorizontal: space.xs },
  expenseRow: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 64, paddingVertical: space.md, paddingHorizontal: space.lg },
  fabWrap: { position: "absolute", left: 0, right: 0, bottom: 0, alignItems: "center", paddingBottom: space.lg },
  fab: { flexDirection: "row", alignItems: "center", gap: space.sm, height: 60, paddingHorizontal: space.xxl, borderRadius: radius.pill, boxShadow: "0 6px 16px rgba(2, 62, 138, 0.28)" },
  fabLabel: { fontSize: 18 },
  listHeader: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingVertical: space.sm },
  listContent: { paddingHorizontal: space.xl, paddingBottom: space.xxl },
  filters: { gap: space.md, paddingBottom: space.sm },
  monthRow: { flexDirection: "row", alignItems: "center", gap: space.md },
  monthText: { flex: 1, alignItems: "center" },
  iconSpacer: { width: 44, height: 44 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  sheetHeader: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingTop: space.md, paddingBottom: space.xs },
  sheetTitle: { textAlign: "center" },
  sheetTitleBox: { flex: 1, alignItems: "center" },
  titleMenu: { flexDirection: "row", alignItems: "center", gap: 4, minHeight: 40, paddingLeft: space.md, paddingRight: space.sm, borderRadius: radius.pill },
  titleMenuIcon: { gap: space.sm, paddingLeft: 6 },
  titlePlain: { flexDirection: "row", alignItems: "center", gap: space.sm },
  sheetBody: { paddingHorizontal: space.xl, paddingBottom: space.lg, gap: space.lg },
  amountBox: { alignItems: "center", paddingHorizontal: space.xl, paddingVertical: space.sm, gap: space.xs },
  amount: { fontSize: 48, lineHeight: 58 },
  block: { gap: space.sm },
  selectBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    minHeight: 52,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    borderCurve: "continuous",
    borderWidth: 1,
  },
  badgePlaceholder: { width: 28, height: 28, borderRadius: 8 },
  moreRow: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: minTouch },
  keypadArea: { paddingHorizontal: space.xl, paddingTop: space.sm, paddingBottom: space.sm, gap: space.sm },
  keypad: { gap: space.xs },
  keyRow: { flexDirection: "row", gap: space.xs },
  key: { flex: 1, height: 50, borderRadius: radius.sm, borderCurve: "continuous", alignItems: "center", justifyContent: "center" },
  keyText: { fontSize: 24, lineHeight: 30 },
});
