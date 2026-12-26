/**
 * Task 8 screens: home, the quick-add / edit sheet and the expense list. Small parts used only
 * here (keypad, category option, expense row, day header) live in this file as well.
 */
import * as Haptics from "expo-haptics";
import { router } from "expo-router";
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
import { SafeAreaView } from "react-native-safe-area-context";
import Svg, { Path } from "react-native-svg";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { addDays, addMonths, dayLabel, localDate, monthLabel, monthName, monthOf } from "@/domain/dates";
import type { ExpenseDraft, ExpenseErrors } from "@/domain/expense";
import type { PaymentMethod } from "@/domain/inference";
import { formatInr, formatTypedAmount, type KeypadKey, pressKey } from "@/domain/money";
import {
  accountOptions,
  categoryOptions,
  deleteExpense,
  draftFromTransaction,
  groupByDay,
  type ListItem,
  listExpenses,
  monthSummary,
  newExpenseDraft,
  recentExpenses,
  restoreExpense,
  saveExpense,
  spentBetween,
  undoAdd,
} from "@/features/expenses";
import { restartOnboarding } from "@/features/onboarding-logic";
import {
  Button,
  FilterChip,
  FormInput,
  Field,
  Gap,
  IconBadge,
  IconButton,
  Picker,
  Segmented,
  showToast,
  Txt,
} from "@/ui/components";
import { BinIcon, CalendarIcon, CancelIcon, ChevronIcon, PlusIcon, SearchIcon } from "@/ui/icons";
import { Logo } from "@/ui/logo";
import { fonts, iconSize, minTouch, radius, space, useTheme } from "@/ui/theme";

const METHODS: readonly { value: PaymentMethod; label: string }[] = [
  { value: "UPI", label: "UPI" },
  { value: "CARD", label: "Card" },
  { value: "CASH", label: "Cash" },
];
const METHOD_NAME: Record<PaymentMethod, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash" };

// ---- home ------------------------------------------------------------------------------------

export function HomeScreen() {
  const { colors } = useTheme();
  const today = localDate();
  const summary = useLive(() => monthSummary(store, today), ["transactions"]);
  const recent = useLive(() => recentExpenses(store, today), ["transactions", "categories"]);
  const groups = groupByDay(recent);
  return (
    <SafeAreaView edges={["top"]} style={[styles.fill, { backgroundColor: colors.background }]}>
      <ScrollView contentContainerStyle={styles.homeContent} showsVerticalScrollIndicator={false}>
        <View style={styles.homeHeader}>
          <Logo size={30} />
          <IconButton
            label="Search expenses"
            onPress={() => router.push("/transactions")}
            icon={<SearchIcon size={iconSize.sm} color={colors.text} />}
          />
        </View>

        <View style={[styles.summary, { backgroundColor: colors.primary }]} accessible accessibilityLabel={
          `Spent in ${monthName(summary.month)}: ${formatInr(summary.spentPaise)}. Today: ${formatInr(summary.todayPaise)}. ` +
          `Logged on ${summary.loggedDays} of ${summary.daysSoFar} days so far.`
        }>
          <Txt variant="label" color={colors.onPrimary} style={styles.soft}>
            Spent in {monthName(summary.month)}
          </Txt>
          <Txt variant="display" numeric color={colors.onPrimary} style={styles.big}>
            {formatInr(summary.spentPaise)}
          </Txt>
          <View style={styles.summaryRow}>
            <Txt variant="bodyStrong" numeric color={colors.onPrimary}>
              Today {formatInr(summary.todayPaise)}
            </Txt>
            <Txt variant="caption" color={colors.onPrimary} style={styles.soft}>
              Logged on {summary.loggedDays} of {summary.daysSoFar} days so far
            </Txt>
          </View>
        </View>

        <View style={styles.sectionHead}>
          <Txt variant="heading" accessibilityRole="header">
            Recent
          </Txt>
          {recent.length > 0 ? (
            <Button title="See all" variant="text" size="sm" fullWidth={false} onPress={() => router.push("/transactions")} />
          ) : null}
        </View>
        {groups.length === 0 ? (
          <View style={[styles.empty, { backgroundColor: colors.surfaceMuted }]}>
            <Txt variant="bodyStrong">No expenses yet</Txt>
            <Txt muted>Tap Add expense below. Your first one takes a few seconds.</Txt>
          </View>
        ) : (
          groups.map((group) => (
            <View key={group.day}>
              <DayHeader day={group.day} totalPaise={group.totalPaise} today={today} />
              {group.items.map((item) => (
                <ExpenseRow key={item.id} item={item} />
              ))}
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
      </ScrollView>
      <AddButton />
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
    () => listExpenses(store, { month, search, paymentMethod: method, categoryId }),
    ["transactions", "categories"],
  );
  const total = items.reduce((sum, i) => sum + i.amountPaise, 0);
  const filtered = Boolean(search.trim() || method || categoryId);
  const sections = groupByDay(items).map((g) => ({ ...g, data: g.items }));
  const isCurrent = month === monthOf(today);
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.background }]}>
      <View style={styles.listHeader}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          Expenses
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
                  {formatInr(total)} {filtered ? "matching" : "spent"}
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
        renderItem={({ item }) => <ExpenseRow item={item} />}
        ListEmptyComponent={
          <View style={[styles.empty, { backgroundColor: colors.surfaceMuted }]}>
            <Txt variant="bodyStrong">{filtered ? "Nothing matches" : `No expenses in ${monthName(month)}`}</Txt>
            <Txt muted>{filtered ? "Try another word or clear a filter." : "Expenses you add show up here, grouped by day."}</Txt>
          </View>
        }
      />
    </SafeAreaView>
  );
}

function DayHeader({ day, totalPaise, today }: { day: string; totalPaise: number; today: string }) {
  return (
    <View style={styles.dayHeader} accessibilityRole="header">
      <Txt variant="label" muted>
        {dayLabel(day, today)}
      </Txt>
      <Txt variant="caption" muted numeric>
        {formatInr(totalPaise)}
      </Txt>
    </View>
  );
}

function ExpenseRow({ item }: { item: ListItem }) {
  const { colors } = useTheme();
  const method = item.paymentMethod ? METHOD_NAME[item.paymentMethod] : null;
  const detail = [item.description !== item.categoryName ? item.categoryName : null, method, item.accountName]
    .filter(Boolean)
    .join(" · ");
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${item.description}, ${formatInr(item.amountPaise)}${detail ? `, ${detail}` : ""}`}
      accessibilityHint="Opens the expense to edit or delete it"
      onPress={() => router.push({ pathname: "/add", params: { id: item.id } })}
      style={({ pressed }) => [styles.expenseRow, pressed && { backgroundColor: colors.surfaceMuted }]}
    >
      <IconBadge icon={item.categoryIcon} color={item.categoryColor} category size="sm" />
      <View style={styles.fill}>
        <Txt variant="bodyStrong" numberOfLines={1}>
          {item.description}
        </Txt>
        {detail ? (
          <Txt variant="caption" muted numberOfLines={1}>
            {detail}
          </Txt>
        ) : null}
      </View>
      <Txt variant="bodyStrong" numeric>
        {formatInr(item.amountPaise)}
      </Txt>
    </Pressable>
  );
}

// ---- quick add / edit ------------------------------------------------------------------------

export function QuickAddScreen({ id }: { id?: string }) {
  const { colors } = useTheme();
  const today = localDate();
  const [existing] = useState(() => (id ? store.transaction(id) : undefined));
  const [draft, setDraft] = useState<ExpenseDraft>(() =>
    existing && !existing.deletedAt ? draftFromTransaction(store, existing) : newExpenseDraft(store, today),
  );
  const [errors, setErrors] = useState<ExpenseErrors>({});
  const [more, setMore] = useState(() => Boolean(draft.accountId || draft.notes || draft.description || draft.tripId));
  const [pickDay, setPickDay] = useState(() => draft.occurredOn !== today && draft.occurredOn !== addDays(today, -1));
  const categories = useMemo(() => categoryOptions(store, existing?.categoryId), [existing]);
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

  const save = () => {
    const result = saveExpense(store, draft, today, id);
    if (!result.ok) {
      setErrors(result.errors);
      if (result.errors.account || result.errors.description || result.errors.notes) setMore(true);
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
          deleteExpense(store, existing.id);
          close();
          showToast("Expense deleted", { label: "Undo", onPress: () => restoreExpense(store, snapshot) });
        },
      },
    ]);
  };

  return (
    <SheetFrame
      title={id ? "Edit expense" : "New expense"}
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
          <Label text="Category" />
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.categoryRow}
            accessibilityRole="radiogroup"
            accessibilityLabel="Category"
          >
            {categories.map((c) => (
              <CategoryOption
                key={c.id}
                name={c.name}
                icon={c.icon}
                color={c.color}
                selected={c.id === draft.categoryId}
                onPress={() => update({ categoryId: c.id }, ["category"])}
              />
            ))}
          </ScrollView>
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
          <View style={styles.chips} accessibilityRole="radiogroup" accessibilityLabel="Date">
            <FilterChip
              label="Today"
              selected={!pickDay && draft.occurredOn === today}
              onPress={() => {
                setPickDay(false);
                update({ occurredOn: today }, ["date"]);
              }}
            />
            <FilterChip
              label="Yesterday"
              selected={!pickDay && draft.occurredOn === addDays(today, -1)}
              onPress={() => {
                setPickDay(false);
                update({ occurredOn: addDays(today, -1) }, ["date"]);
              }}
            />
            <FilterChip
              label="Earlier"
              selected={pickDay}
              icon={<CalendarIcon size={16} color={pickDay ? colors.onPrimary : colors.text} />}
              onPress={() => {
                setPickDay(true);
                if (draft.occurredOn >= addDays(today, -1)) update({ occurredOn: addDays(today, -2) }, ["date"]);
              }}
            />
          </View>
          {pickDay ? (
            <View style={[styles.dayStepper, { backgroundColor: colors.surfaceMuted }]}>
              <IconButton
                label="Day before"
                onPress={() => update({ occurredOn: addDays(draft.occurredOn, -1) }, ["date"])}
                icon={<ChevronIcon direction="left" size={iconSize.sm} color={colors.text} />}
              />
              <Txt variant="bodyStrong" accessibilityLiveRegion="polite" style={styles.dayText}>
                {dayLabel(draft.occurredOn, today)}
              </Txt>
              {draft.occurredOn < today ? (
                <IconButton
                  label="Day after"
                  onPress={() => update({ occurredOn: addDays(draft.occurredOn, 1) }, ["date"])}
                  icon={<ChevronIcon direction="right" size={iconSize.sm} color={colors.text} />}
                />
              ) : (
                <View style={styles.iconSpacer} />
              )}
            </View>
          ) : null}
          {errors.date ? <ErrorText text={errors.date} /> : null}
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityState={{ expanded: more }}
          accessibilityLabel="More options"
          accessibilityHint="Account, trip, description and notes"
          onPress={() => setMore((m) => !m)}
          style={styles.moreRow}
        >
          <Txt variant="label" color={colors.accent}>
            More
          </Txt>
          <Txt variant="caption" muted style={styles.fill} numberOfLines={1}>
            Account, trip, description, notes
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
            <Field
              label="Description"
              value={draft.description}
              onChangeText={(text) => update({ description: text }, ["description"])}
              placeholder={category?.name ?? "e.g. Swiggy"}
              hint="Leave empty to use the category name"
              error={errors.description}
              maxLength={200}
              autoCapitalize="sentences"
            />
            <Field
              label="Notes"
              value={draft.notes}
              onChangeText={(text) => update({ notes: text }, ["notes"])}
              error={errors.notes}
              maxLength={2000}
              multiline
            />
          </View>
        ) : null}
      </ScrollView>

      <View style={styles.keypadArea}>
        <Keypad
          onPress={(key) => update({ amount: pressKey(draft.amount, key) }, ["amount"])}
          onClear={() => update({ amount: "" }, ["amount"])}
        />
        <Button title={id ? "Save changes" : "Save"} onPress={save} />
      </View>
    </SheetFrame>
  );
}

/** Safe areas, keyboard avoidance and the sheet's header row (close, title, optional action). */
function SheetFrame({ title, onClose, action, children }: { title: string; onClose: () => void; action?: ReactNode; children: ReactNode }) {
  const { colors } = useTheme();
  return (
    <SafeAreaView
      edges={Platform.OS === "ios" ? ["bottom"] : ["top", "bottom"]}
      style={[styles.fill, { backgroundColor: colors.background }]}
    >
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <View style={styles.sheetHeader}>
          <IconButton label="Close" onPress={onClose} icon={<CancelIcon size={iconSize.sm} color={colors.text} />} />
          <Txt variant="heading" accessibilityRole="header" style={styles.sheetTitle}>
            {title}
          </Txt>
          {action ?? <View style={styles.iconSpacer} />}
        </View>
        {children}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function Label({ text }: { text: string }) {
  return (
    <Txt variant="label" muted>
      {text}
    </Txt>
  );
}

function ErrorText({ text }: { text: string }) {
  const { colors } = useTheme();
  return (
    <Txt variant="caption" color={colors.danger} accessibilityLiveRegion="assertive">
      {text}
    </Txt>
  );
}

/** A category in the horizontal picker. Selected: tinted tile, a ring around the icon, bold name. */
function CategoryOption({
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
  return (
    <Pressable
      accessibilityRole="radio"
      accessibilityState={{ selected }}
      accessibilityLabel={name}
      onPress={() => {
        Haptics.selectionAsync().catch(() => {});
        onPress();
      }}
      style={({ pressed }) => [
        styles.categoryOption,
        { backgroundColor: selected ? colors.accentSoft : pressed ? colors.surfaceMuted : "transparent" },
      ]}
    >
      <View style={[styles.ring, { borderColor: selected ? colors.accent : "transparent" }]}>
        <IconBadge icon={icon} color={color} category size="md" />
      </View>
      <Txt
        variant="caption"
        numberOfLines={2}
        color={selected ? colors.onAccentSoft : colors.text}
        style={[styles.categoryName, selected && styles.bold]}
      >
        {name}
      </Txt>
    </Pressable>
  );
}

const KEYS: readonly KeypadKey[] = ["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "back"];
const KEY_LABEL: Partial<Record<KeypadKey, string>> = { ".": "Decimal point", back: "Delete" };

/** Number pad for the amount. No system keyboard, so it opens instantly. Hold delete to clear. */
function Keypad({ onPress, onClear }: { onPress: (key: KeypadKey) => void; onClear: () => void }) {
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
  soft: { opacity: 0.85 },
  bold: { fontFamily: fonts.bodyBold },
  homeContent: { paddingHorizontal: space.xl, paddingBottom: 128, gap: space.sm },
  homeHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: space.sm },
  summary: { borderRadius: radius.xl, borderCurve: "continuous", padding: space.xl, gap: space.xs, marginBottom: space.md },
  big: { fontSize: 40, lineHeight: 48 },
  summaryRow: { gap: 2, marginTop: space.sm },
  sectionHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", minHeight: minTouch },
  empty: { borderRadius: radius.lg, borderCurve: "continuous", padding: space.lg, gap: space.xs },
  dayHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingTop: space.md, paddingBottom: space.xs },
  expenseRow: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 60, paddingVertical: space.sm, borderRadius: radius.sm, marginHorizontal: -space.sm, paddingHorizontal: space.sm },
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
  sheetTitle: { flex: 1, textAlign: "center" },
  sheetBody: { paddingHorizontal: space.xl, paddingBottom: space.lg, gap: space.lg },
  amountBox: { alignItems: "center", paddingHorizontal: space.xl, paddingVertical: space.sm, gap: space.xs },
  amount: { fontSize: 48, lineHeight: 58 },
  block: { gap: space.sm },
  categoryRow: { gap: space.xs, paddingRight: space.xl },
  categoryOption: { width: 84, alignItems: "center", gap: space.xs, paddingVertical: space.sm, paddingHorizontal: 2, borderRadius: radius.md, borderCurve: "continuous" },
  ring: { borderWidth: 2, borderRadius: 18, padding: 2, borderCurve: "continuous" },
  categoryName: { textAlign: "center" },
  dayStepper: { flexDirection: "row", alignItems: "center", borderRadius: radius.md, padding: space.xs },
  dayText: { flex: 1, textAlign: "center" },
  moreRow: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: minTouch },
  keypadArea: { paddingHorizontal: space.xl, paddingTop: space.sm, paddingBottom: space.sm, gap: space.sm },
  keypad: { gap: space.xs },
  keyRow: { flexDirection: "row", gap: space.xs },
  key: { flex: 1, height: 50, borderRadius: radius.sm, borderCurve: "continuous", alignItems: "center", justifyContent: "center" },
  keyText: { fontSize: 24, lineHeight: 30 },
});
