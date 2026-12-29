/**
 * Regular payments: the "to review" chip on home, the review screen (approve or skip), the list
 * on the Accounts screen, and the rule editor.
 */
import * as Haptics from "expo-haptics";
import { router } from "expo-router";
import { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { dayLabel, localDate, monthName, monthOf } from "@/domain/dates";
import { formatInr } from "@/domain/money";
import { ErrorText, Label, SheetFrame, TYPE_LOOK, TypeTile } from "@/features/sheet-ui";
import {
  decide,
  deleteRule,
  describeSchedule,
  draftFromRule,
  listRules,
  newRuleDraft,
  pendingOccurrences,
  previewDates,
  type RuleDraft,
  type RuleErrors,
  type RuleType,
  saveRule,
} from "@/features/recurring";
import { AmountField, Button, FormInput, Gap, IconButton, Picker, Segmented, showDialog, showToast, SwitchRow, Txt } from "@/ui/components";
import { BellIcon, BinIcon, ChevronIcon, PlusIcon } from "@/ui/icons";
import { iconSize, minTouch, radius, space, useTheme } from "@/ui/theme";

// ---- home chip ------------------------------------------------------------------------------

/** "2 to review". Shown only when something waits for approval. */
export function ReviewChip() {
  const { colors } = useTheme();
  const count = useLive(() => pendingOccurrences(store).length, ["transactions"]);
  if (!count) return null;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${count} regular ${count === 1 ? "payment" : "payments"} to review`}
      onPress={() => router.push("/review")}
      style={({ pressed }) => [styles.chip, { backgroundColor: colors.accentSoft, opacity: pressed ? 0.8 : 1 }]}
    >
      <BellIcon size={18} color={colors.onAccentSoft} />
      <Txt variant="label" color={colors.onAccentSoft} style={styles.fill}>
        {count} to review
      </Txt>
      <ChevronIcon direction="right" size={16} color={colors.onAccentSoft} />
    </Pressable>
  );
}

// ---- review ---------------------------------------------------------------------------------

export function ReviewScreen() {
  const { colors } = useTheme();
  const today = localDate();
  const pending = useLive(() => pendingOccurrences(store), ["transactions"]);
  const accounts = useMemo(() => new Map(store.accounts().map((a) => [a.id, a.name])), []);
  const act = (id: string, approve: boolean, description: string, on: string) => {
    if (!decide(store, id, approve)) return;
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    showToast(approve ? `${description} counted in ${monthName(monthOf(on))}` : `${description} skipped`);
  };
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.surfaceMuted }]}>
      <View style={styles.header}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          To review
        </Txt>
      </View>
      <ScrollView contentContainerStyle={styles.content}>
        <Txt muted>These regular payments ask before they count. Approve the ones that happened; skip the rest.</Txt>
        <Gap size="lg" />
        {pending.length === 0 ? (
          <View style={[styles.empty, { backgroundColor: colors.surface }]}>
            <Txt variant="bodyStrong">All caught up</Txt>
            <Txt muted>Nothing is waiting for you.</Txt>
          </View>
        ) : (
          pending.map((tx) => (
            <View key={tx.id} style={[styles.card, { backgroundColor: colors.surface }]}>
              <View style={styles.cardTop}>
                <TypeTile type={tx.type} />
                <View style={styles.fill}>
                  <Txt variant="bodyStrong" numberOfLines={1}>
                    {tx.description}
                  </Txt>
                  <Txt variant="caption" muted numberOfLines={1}>
                    {dayLabel(tx.occurredOn, today)} · {accounts.get(tx.fromAccountId ?? tx.toAccountId ?? "") ?? TYPE_LOOK[tx.type].label}
                  </Txt>
                </View>
                <Txt variant="heading" numeric>
                  {formatInr(tx.amountPaise)}
                </Txt>
              </View>
              <View style={styles.actions}>
                <View style={styles.fill}>
                  <Button title="Skip" variant="secondary" size="md" onPress={() => act(tx.id, false, tx.description, tx.occurredOn)} />
                </View>
                <View style={styles.fill}>
                  <Button title="Approve" size="md" onPress={() => act(tx.id, true, tx.description, tx.occurredOn)} />
                </View>
              </View>
            </View>
          ))
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

// ---- list (on the Accounts screen) ----------------------------------------------------------

export function RulesSection() {
  const { colors } = useTheme();
  const today = localDate();
  const rules = useLive(() => listRules(store), ["recurring_transactions"]);
  return (
    <View>
      <Txt variant="heading" accessibilityRole="header">
        Regular payments
      </Txt>
      <Gap size="xs" />
      <Txt variant="caption" muted>
        Salary, SIPs, EMIs and bills that repeat. Spencer adds them on their day.
      </Txt>
      <Gap size="md" />
      {rules.map((rule) => (
        <Pressable
          key={rule.id}
          accessibilityRole="button"
          accessibilityLabel={`${rule.description}, ${formatInr(rule.amountPaise)}, ${describeSchedule(rule)}${rule.isActive ? "" : ", paused"}`}
          onPress={() => router.push({ pathname: "/recurring", params: { id: rule.id } })}
          style={({ pressed }) => [styles.ruleRow, { borderBottomColor: colors.border }, pressed && { backgroundColor: colors.surfaceMuted }]}
        >
          <TypeTile type={rule.type} />
          <View style={styles.fill}>
            <Txt variant="bodyStrong" numberOfLines={1} color={rule.isActive ? colors.text : colors.textMuted}>
              {rule.description}
            </Txt>
            <Txt variant="caption" muted numberOfLines={1}>
              {rule.isActive ? `${describeSchedule(rule)} · next ${dayLabel(rule.nextOccurrenceOn, today)}` : "Paused"}
              {rule.approvalMode === "REQUIRE_APPROVAL" ? " · asks first" : ""}
            </Txt>
          </View>
          <Txt variant="bodyStrong" numeric color={rule.isActive ? colors.text : colors.textMuted}>
            {formatInr(rule.amountPaise)}
          </Txt>
        </Pressable>
      ))}
      <Gap size="md" />
      <Pressable
        accessibilityRole="button"
        onPress={() => router.push("/recurring")}
        style={({ pressed }) => [styles.addRow, { opacity: pressed ? 0.7 : 1 }]}
      >
        <PlusIcon size={iconSize.sm} color={colors.accent} />
        <Txt variant="label" color={colors.accent}>
          Add a regular payment
        </Txt>
      </Pressable>
    </View>
  );
}

// ---- editor ---------------------------------------------------------------------------------

const TYPES: readonly { value: RuleType; label: string }[] = [
  { value: "EXPENSE", label: "Expense" },
  { value: "INCOME", label: "Income" },
  { value: "INVESTMENT", label: "Invest" },
];

export function RuleEditorScreen({ id }: { id?: string }) {
  const { colors } = useTheme();
  const today = localDate();
  const [existing] = useState(() => (id ? store.recurring().find((r) => r.id === id) : undefined));
  const [draft, setDraft] = useState<RuleDraft>(() => (existing ? draftFromRule(existing) : newRuleDraft(store, today)));
  const [errors, setErrors] = useState<RuleErrors>({});
  const accounts = useMemo(() => store.accounts().filter((a) => !a.isArchived), []);
  const categories = useMemo(() => store.categories(), []);
  const close = () => (router.canGoBack() ? router.back() : router.replace("/home"));

  if (id && !existing) {
    return (
      <SheetFrame title="Regular payment" onClose={close}>
        <View style={styles.form}>
          <Txt variant="bodyStrong">This regular payment no longer exists</Txt>
        </View>
      </SheetFrame>
    );
  }

  const update = (patch: Partial<RuleDraft>, fields: (keyof RuleErrors)[] = []) => {
    setDraft((d) => ({ ...d, ...patch }));
    setErrors((e) => {
      const next = { ...e };
      for (const f of fields) delete next[f];
      return next;
    });
  };
  const payFrom = accounts.filter((a) => a.type !== "INVESTMENT").map((a) => ({ value: a.id, label: a.name }));
  const investInto = accounts.filter((a) => a.type === "INVESTMENT").map((a) => ({ value: a.id, label: a.name }));
  const kindCategories = categories
    .filter((c) => c.kind === (draft.type === "INVESTMENT" ? "INVESTMENT" : "EXPENSE"))
    .map((c) => ({ value: c.id, label: c.name }));
  const preview = draft.isActive ? previewDates(draft, today, 3, existing?.startOn ?? today) : [];

  const save = () => {
    const result = saveRule(store, draft, today, id);
    if (!result.ok) {
      setErrors(result.errors);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => {});
      return;
    }
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    close();
    showToast(id ? "Regular payment updated" : `${result.rule.description} added`);
  };

  const remove = () => {
    if (!existing) return;
    showDialog(`Stop “${existing.description}”?`, "Entries it already added stay. It won't add new ones.", [
      { label: "Cancel", style: "cancel" },
      {
        label: "Delete",
        style: "destructive",
        onPress: () => {
          deleteRule(store, existing.id);
          close();
          showToast("Regular payment deleted");
        },
      },
    ]);
  };

  const picker = (label: string, value: string | null, options: { value: string; label: string }[], onChange: (v: string | null) => void, error?: string, optional = false) => (
    <View style={styles.block}>
      <Label text={label} />
      <Picker
        label={label}
        value={value ?? ""}
        options={optional || !value ? [{ value: "", label: optional ? "None" : "Choose" }, ...options] : options}
        onValueChange={(v) => onChange(v || null)}
      />
      {error ? <ErrorText text={error} /> : null}
    </View>
  );

  return (
    <SheetFrame
      title={id ? "Edit regular payment" : "New regular payment"}
      onClose={close}
      action={existing ? <IconButton label="Delete regular payment" onPress={remove} icon={<BinIcon size={iconSize.sm} color={colors.danger} />} /> : undefined}
    >
      <ScrollView contentContainerStyle={styles.form} keyboardShouldPersistTaps="handled">
        <Segmented
          label="Type"
          options={TYPES}
          value={draft.type}
          onChange={(type) => update({ type, categoryId: null }, ["category", "account", "investAccount"])}
        />
        <View style={styles.block}>
          <Label text="Name" />
          <FormInput
            size="md"
            value={draft.description}
            onChangeText={(t) => update({ description: t }, ["description"])}
            placeholder={draft.type === "INCOME" ? "e.g. Salary" : draft.type === "INVESTMENT" ? "e.g. Index fund SIP" : "e.g. Rent, Wi-Fi, home loan EMI"}
            error={errors.description}
            maxLength={200}
            accessibilityLabel="Name"
          />
        </View>
        <View style={styles.block}>
          <Label text="Amount" />
          <AmountField label="" value={draft.amount} onChangeText={(t) => update({ amount: t }, ["amount"])} error={errors.amount} accessibilityLabel="Amount" />
        </View>
        {draft.type !== "INCOME"
          ? picker(
              draft.type === "INVESTMENT" ? "Category (optional)" : "Category",
              draft.categoryId,
              kindCategories,
              (v) => update({ categoryId: v }, ["category"]),
              errors.category,
              draft.type === "INVESTMENT",
            )
          : null}
        {picker(draft.type === "INCOME" ? "Paid into" : "Paid from", draft.accountId, payFrom, (v) => update({ accountId: v }, ["account"]), errors.account)}
        {draft.type === "INVESTMENT"
          ? picker("Invested into", draft.investAccountId, investInto, (v) => update({ investAccountId: v }, ["investAccount"]), errors.investAccount)
          : null}

        <View style={styles.block}>
          <Label text="Repeats" />
          <Segmented
            label="Repeats"
            options={[
              { value: "MONTHLY", label: "Monthly" },
              { value: "DAILY", label: "Daily" },
            ]}
            value={draft.frequency}
            onChange={(frequency) => update({ frequency }, ["day"])}
          />
        </View>
        {draft.frequency === "MONTHLY" ? (
          <View style={styles.block}>
            <Label text="Day of the month" />
            <FormInput
              size="md"
              value={draft.day}
              onChangeText={(t) => update({ day: t.replace(/\D/g, "").slice(0, 2) }, ["day"])}
              keyboardType="number-pad"
              maxLength={2}
              error={errors.day}
              helperText={Number(draft.day) >= 29 ? "Shorter months use their last day." : undefined}
              accessibilityLabel="Day of the month"
            />
          </View>
        ) : null}

        <View style={styles.block}>
          <Label text="When it's due" />
          <Segmented
            label="When it's due"
            options={[
              { value: "AUTO", label: "Automatically" },
              { value: "REQUIRE_APPROVAL", label: "Ask me first" },
            ]}
            value={draft.approvalMode}
            onChange={(approvalMode) => update({ approvalMode })}
          />
          <Txt variant="caption" muted>
            {draft.approvalMode === "AUTO" ? "Added and counted on its day." : "Waits in “To review” until you approve it. Good for amounts that vary."}
          </Txt>
        </View>

        {existing ? (
          <SwitchRow
            label="Active"
            description={draft.isActive ? "Adds entries on its day." : "Paused. Resuming starts from today; paused months aren't added."}
            value={draft.isActive}
            onValueChange={(isActive) => update({ isActive })}
          />
        ) : null}

        {preview.length ? (
          <View style={[styles.preview, { backgroundColor: colors.surfaceMuted }]} accessible>
            <Txt variant="caption" muted>
              Next
            </Txt>
            <Txt variant="bodyStrong">{preview.map((d) => dayLabel(d, today)).join(" · ")}</Txt>
          </View>
        ) : null}
        <Gap size="sm" />
        <Button title={id ? "Save changes" : "Save"} onPress={save} />
      </ScrollView>
    </SheetFrame>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingVertical: space.sm },
  content: { paddingHorizontal: space.lg, paddingBottom: space.xxl },
  chip: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.sm,
    minHeight: minTouch,
    marginHorizontal: space.lg,
    marginTop: space.md,
    paddingHorizontal: space.lg,
    borderRadius: radius.md,
    borderCurve: "continuous",
  },
  empty: { padding: space.lg, gap: space.xs, borderRadius: radius.lg, borderCurve: "continuous" },
  card: { padding: space.lg, gap: space.md, borderRadius: radius.lg, borderCurve: "continuous", marginBottom: space.md },
  cardTop: { flexDirection: "row", alignItems: "center", gap: space.md },
  actions: { flexDirection: "row", gap: space.sm },
  ruleRow: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 64, borderBottomWidth: StyleSheet.hairlineWidth },
  addRow: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: minTouch },
  form: { paddingHorizontal: space.xl, paddingBottom: space.xxl, gap: space.lg },
  block: { gap: space.sm },
  preview: { padding: space.lg, gap: 2, borderRadius: radius.md, borderCurve: "continuous" },
});
