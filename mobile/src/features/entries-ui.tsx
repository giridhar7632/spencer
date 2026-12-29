/**
 * One sheet for income, transfers (cash withdrawal, card bill), investments and refunds.
 * Same layout as quick add: the amount and keypad, a few fields for the kind, the date, and
 * "More" for description and notes.
 */
import * as Haptics from "expo-haptics";
import { router } from "expo-router";
import { useMemo, useRef, useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { store } from "@/db/client";
import { localDate } from "@/domain/dates";
import { formatInr, pressKey } from "@/domain/money";
import {
  defaultDescription,
  deleteTransaction,
  draftFromEntry,
  type EntryDraft,
  type EntryErrors,
  type EntryKind,
  HasRefundsError,
  kindOf,
  newEntryDraft,
  refundableAmount,
  saveEntry,
  type TransferPreset,
} from "@/features/entries";
import { AmountDisplay, DateField, Keypad, QuickAddScreen } from "@/features/expenses-ui";
import { ErrorText, Label, SheetFrame, TYPE_LOOK, TypeTile } from "@/features/sheet-ui";
import { restoreExpense, undoAdd } from "@/features/expenses";
import { BottomSheet, Button, FormInput, IconButton, OptionList, Picker, showDialog, showToast, Txt, useKeyboardVisible } from "@/ui/components";
import { BinIcon, ChevronIcon } from "@/ui/icons";
import { iconSize, minTouch, radius, space, useTheme } from "@/ui/theme";

const TITLES: Record<EntryKind, string> = {
  income: "Add income",
  transfer: "Transfer",
  investment: "Invest",
  refund: "Refund",
};
const PRESET_TITLES: Record<TransferPreset, string> = { withdraw: "Withdraw cash", cardBill: "Pay card bill" };
const EDIT_TITLES: Record<EntryKind, string> = {
  income: "Edit income",
  transfer: "Edit transfer",
  investment: "Edit investment",
  refund: "Edit refund",
};
const NOUN: Record<EntryKind, string> = { income: "Income", transfer: "Transfer", investment: "Investment", refund: "Refund" };
const TYPE_OF = { income: "INCOME", transfer: "TRANSFER", investment: "INVESTMENT", refund: "REFUND" } as const;

export function EntryScreen({
  id,
  kind: requestedKind,
  preset,
  refundOf,
  onTitlePress,
  initialAmount = "",
  onAmountChange,
}: {
  id?: string;
  kind?: EntryKind;
  preset?: TransferPreset;
  refundOf?: string;
  /** Opens the type menu (Expense / Income / Transfer / Invest); only when adding. */
  onTitlePress?: () => void;
  /** An amount typed before switching type; a preset's amount (card due) wins when nothing was typed. */
  initialAmount?: string;
  onAmountChange?: (amount: string) => void;
}) {
  const { colors } = useTheme();
  const today = localDate();
  const [existing] = useState(() => (id ? store.transaction(id) : undefined));
  const kind: EntryKind = (existing && kindOf(existing.type)) || requestedKind || "income";
  const [draft, setDraft] = useState<EntryDraft>(() =>
    existing && !existing.deletedAt
      ? draftFromEntry(store, existing)
      : (() => {
          const fresh = newEntryDraft(store, kind, today, { preset, refundOfId: refundOf });
          return initialAmount ? { ...fresh, amount: initialAmount } : fresh;
        })(),
  );
  const [errors, setErrors] = useState<EntryErrors>({});
  const typing = useKeyboardVisible();
  const [footer, setFooter] = useState(0); // the number pad steps aside while the text keyboard is up
  const [more, setMore] = useState(() => Boolean(draft.description || draft.notes));
  const accounts = useMemo(() => store.accounts().filter((a) => !a.isArchived || a.id === draft.fromAccountId || a.id === draft.toAccountId), [draft.fromAccountId, draft.toAccountId]);
  const sources = useMemo(() => store.incomeSources().filter((s) => s.isActive), []);
  const investCategories = useMemo(() => store.categories().filter((c) => c.kind === "INVESTMENT"), []);
  const original = useMemo(() => (draft.refundOfId ? store.transaction(draft.refundOfId) : undefined), [draft.refundOfId]);
  const close = () => (router.canGoBack() ? router.back() : router.replace("/home"));

  if (id && (!existing || existing.deletedAt || !kindOf(existing.type))) {
    return (
      <SheetFrame title="Entry" onClose={close}>
        <View style={styles.body}>
          <Txt variant="bodyStrong">This entry no longer exists</Txt>
          <Txt muted>It may have been deleted on this phone or another device.</Txt>
        </View>
      </SheetFrame>
    );
  }

  const update = (patch: Partial<EntryDraft>, fields: (keyof EntryErrors)[]) => {
    setDraft((d) => ({ ...d, ...patch }));
    setErrors((e) => {
      if (!fields.some((f) => e[f])) return e;
      const next = { ...e };
      for (const f of fields) delete next[f];
      return next;
    });
  };

  const title = id ? EDIT_TITLES[kind] : preset ? PRESET_TITLES[preset] : TITLES[kind];
  const options = (filter: (type: string) => boolean) => accounts.filter((a) => filter(a.type)).map((a) => ({ value: a.id, label: a.name }));
  const notInvestment = (t: string) => t !== "INVESTMENT";

  const save = () => {
    const result = saveEntry(store, draft, today, id, preset);
    if (!result.ok) {
      setErrors(result.errors);
      if (result.errors.notes) setMore(true);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => {});
      return;
    }
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    const tx = result.transaction;
    close();
    if (id) showToast("Changes saved");
    else showToast(`${tx.description} ${formatInr(tx.amountPaise)} saved`, { label: "Undo", onPress: () => undoAdd(store, tx.id) });
  };

  const remove = () => {
    if (!existing) return;
    showDialog(`Delete this ${NOUN[kind].toLowerCase()}?`, `${existing.description}, ${formatInr(existing.amountPaise)}`, [
      { label: "Cancel", style: "cancel" },
      {
        label: "Delete",
        style: "destructive",
        onPress: () => {
          const snapshot = store.transaction(existing.id)!;
          try {
            deleteTransaction(store, existing.id);
          } catch (error) {
            if (error instanceof HasRefundsError) return showDialog("Can't delete yet", error.message);
            throw error;
          }
          close();
          showToast(`${NOUN[kind]} deleted`, { label: "Undo", onPress: () => restoreExpense(store, snapshot) });
        },
      },
    ]);
  };

  const accountPicker = (label: string, value: string | null, list: { value: string; label: string }[], field: "from" | "to") => (
    <View style={styles.block}>
      <Label text={label} />
      {list.length ? (
        <Picker
          label={label}
          value={value ?? ""}
          options={value ? list : [{ value: "", label: "Choose an account" }, ...list]}
          onValueChange={(v) => update(field === "from" ? { fromAccountId: v || null } : { toAccountId: v || null }, [field])}
        />
      ) : (
        <Txt muted>No account of this kind yet. You can add one later in Accounts.</Txt>
      )}
      {errors[field] ? <ErrorText text={errors[field]!} /> : null}
    </View>
  );

  return (
    <SheetFrame
      title={title}
      onTitlePress={id ? undefined : onTitlePress}
      titleIcon={id ? undefined : <TypeTile type={TYPE_OF[kind]} size="xs" />}
      onClose={close}
      action={existing ? <IconButton label={`Delete ${NOUN[kind].toLowerCase()}`} onPress={remove} icon={<BinIcon size={iconSize.sm} color={colors.danger} />} /> : undefined}
    >
      <AmountDisplay amount={draft.amount} typing={typing} error={errors.amount} />

      <KeyboardAwareScrollView
        style={styles.fill}
        contentContainerStyle={styles.body}
        keyboardShouldPersistTaps="handled"
        // Keep the field being typed in above the Save button, which rides on the keyboard.
        bottomOffset={footer + space.md}
      >
        <View style={styles.block}>
          <Label text="Name" />
          <FormInput
            size="md"
            value={draft.description}
            onChangeText={(text) => update({ description: text }, ["description"])}
            placeholder={defaultDescription(store, draft, preset)}
            error={errors.description}
            maxLength={200}
            autoCapitalize="sentences"
            returnKeyType="done"
            submitBehavior="blurAndSubmit"
            accessibilityLabel="Name"
            accessibilityHint="Optional. Leave empty to use the suggestion."
          />
        </View>
        {kind === "refund" ? (
          <View style={[styles.note, { backgroundColor: colors.surfaceMuted }]}>
            {original ? (
              <>
                <Txt variant="bodyStrong">
                  {original.description}, {formatInr(original.amountPaise)}
                </Txt>
                <Txt variant="caption" muted>
                  Up to {formatInr(refundableAmount(store, original.id, id))} can come back. It reduces this month&apos;s spending.
                </Txt>
              </>
            ) : (
              <Txt muted>Open an expense and tap Add refund to record money coming back.</Txt>
            )}
            {errors.refundOf ? <ErrorText text={errors.refundOf} /> : null}
          </View>
        ) : null}

        {kind === "income" ? accountPicker("Paid into", draft.toAccountId, options(notInvestment), "to") : null}
        {kind === "income" && sources.length > 0 ? (
          <View style={styles.block}>
            <Label text="Source" />
            <Picker
              label="Source"
              value={draft.incomeSourceId ?? "none"}
              options={[{ value: "none", label: "No source" }, ...sources.map((s) => ({ value: s.id, label: s.name }))]}
              onValueChange={(v) => update({ incomeSourceId: v === "none" ? null : v }, ["incomeSource"])}
            />
          </View>
        ) : null}

        {kind === "transfer" ? (
          <>
            {accountPicker("From", draft.fromAccountId, options(notInvestment), "from")}
            {accountPicker("To", draft.toAccountId, options(notInvestment), "to")}
          </>
        ) : null}

        {kind === "investment" ? (
          <>
            {accountPicker("Paid from", draft.fromAccountId, options(notInvestment), "from")}
            {accountPicker("Into", draft.toAccountId, options((t) => t === "INVESTMENT"), "to")}
            {investCategories.length > 0 ? (
              <View style={styles.block}>
                <Label text="Category" />
                <Picker
                  label="Category"
                  value={draft.categoryId ?? "none"}
                  options={[{ value: "none", label: "No category" }, ...investCategories.map((c) => ({ value: c.id, label: c.name }))]}
                  onValueChange={(v) => update({ categoryId: v === "none" ? null : v }, ["category"])}
                />
                {errors.category ? <ErrorText text={errors.category} /> : null}
              </View>
            ) : null}
          </>
        ) : null}

        {kind === "refund" ? accountPicker("Back to", draft.toAccountId, options(notInvestment), "to") : null}

        <View style={styles.block}>
          <Label text="Date" />
          <DateField value={draft.occurredOn} today={today} error={errors.date} onChange={(day) => update({ occurredOn: day }, ["date"])} />
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityState={{ expanded: more }}
          accessibilityLabel="More options"
          accessibilityHint="Notes"
          onPress={() => setMore((m) => !m)}
          style={styles.moreRow}
        >
          <Txt variant="label" color={colors.accent}>
            More
          </Txt>
          <Txt variant="caption" muted style={styles.fill} numberOfLines={1}>
            Notes
          </Txt>
          <ChevronIcon direction={more ? "up" : "down"} size={iconSize.sm} color={colors.textMuted} />
        </Pressable>
        {more ? (
          <View style={styles.block}>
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
      </KeyboardAwareScrollView>

      <View style={styles.keypadArea} onLayout={(e) => setFooter(e.nativeEvent.layout.height)}>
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

type AddKind = "expense" | Exclude<EntryKind, "refund">;
const ADD_KINDS: readonly { value: AddKind; label: string; hint: string; type: keyof typeof TYPE_LOOK }[] = [
  { value: "expense", label: "Expense", hint: "Something you paid for", type: "EXPENSE" },
  { value: "income", label: "Income", hint: "Salary or money you received", type: "INCOME" },
  { value: "transfer", label: "Transfer", hint: "Between your accounts: ATM, card bill", type: "TRANSFER" },
  { value: "investment", label: "Invest", hint: "SIP or stocks. Counts as saved", type: "INVESTMENT" },
];

/**
 * The Add sheet. Opens on Expense, the everyday case (still 3 taps). The title ("New expense ▾")
 * opens a short menu for the monthly types, so they stay one tap away without a control that
 * takes space on every expense. Switching keeps the amount already typed. Refunds start from an
 * expense, and Withdraw / Pay sit on the home balance tiles.
 */
export function AddFlow({ initialKind = "expense", preset }: { initialKind?: AddKind; preset?: TransferPreset }) {
  const [kind, setKind] = useState<AddKind>(initialKind);
  const [carried, setCarried] = useState("");
  const [usePreset, setUsePreset] = useState(Boolean(preset));
  const [menu, setMenu] = useState(false);
  const latest = useRef("");
  const switchTo = (next: AddKind) => {
    if (next === kind) return;
    setCarried(latest.current);
    setUsePreset(false); // a preset (withdraw, card bill) applies only to how the sheet opened
    setKind(next);
  };
  const track = (amount: string) => {
    latest.current = amount;
  };
  const openMenu = () => {
    Haptics.selectionAsync().catch(() => {});
    setMenu(true);
  };
  const screen =
    kind === "expense" ? (
      <QuickAddScreen key={`expense-${carried}`} onTitlePress={openMenu} initialAmount={carried} onAmountChange={track} />
    ) : (
      <EntryScreen
        key={`${kind}-${carried}-${usePreset}`}
        kind={kind}
        preset={usePreset ? preset : undefined}
        onTitlePress={openMenu}
        initialAmount={carried}
        onAmountChange={track}
      />
    );
  return (
    <>
      {screen}
      <BottomSheet visible={menu} onClose={() => setMenu(false)} title="What are you adding?">
        {(close) => (
          <OptionList
            sections={[
              {
                options: ADD_KINDS.map((k) => ({
                  value: k.value,
                  label: k.label,
                  hint: k.hint,
                  icon: <TypeTile type={k.type} />,
                })),
              },
            ]}
            value={kind}
            onSelect={(next) => {
              Haptics.selectionAsync().catch(() => {});
              switchTo(next as AddKind);
              close();
            }}
          />
        )}
      </BottomSheet>
    </>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  body: { paddingHorizontal: space.xl, paddingBottom: space.lg, gap: space.lg },
  amountBox: { alignItems: "center", paddingHorizontal: space.xl, paddingVertical: space.sm, gap: space.xs },
  amount: { fontSize: 48, lineHeight: 58 },
  block: { gap: space.sm },
  note: { gap: space.xs, padding: space.lg, borderRadius: radius.md, borderCurve: "continuous" },
  moreRow: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: minTouch },
  keypadArea: { paddingHorizontal: space.xl, paddingTop: space.sm, paddingBottom: space.sm, gap: space.sm },
});
