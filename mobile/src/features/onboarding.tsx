/**
 * The six onboarding steps (plan section 11). Data and writes live in onboarding-logic.ts;
 * this file only renders. Nothing here needs the network.
 */
import { useEffect, useState } from "react";
import { AccessibilityInfo, Animated, BackHandler, Easing, StyleSheet, View } from "react-native";

import { localDate } from "@/domain/dates";
import { ACCOUNT_SUGGESTIONS, CATEGORY_COLORS, CATEGORY_INK } from "@/domain/seed";
import {
  accountErrors,
  addCustomCategory,
  type Draft,
  type Errors,
  finish,
  goTo,
  loadDraft,
  type Role,
  ruleBlocker,
  ruleErrors,
  type RuleKey,
  STEPS,
  saveAccounts,
  saveCategories,
  saveRules,
} from "@/features/onboarding-logic";
import type { Store } from "@/repositories";
import {
  AmountField,
  Button,
  Card,
  CategoryChip,
  Field,
  Gap,
  IconBadge,
  IconButton,
  Row,
  Screen,
  Segmented,
  StepBar,
  SwitchRow,
  Txt,
} from "@/ui/components";
import {
  CardViewIcon,
  ChevronIcon,
  ClipboardIcon,
  BellIcon,
  CloudSyncIcon,
  HomeIcon,
  ShieldIcon,
  SproutIcon,
  TickIcon,
  TrendUpIcon,
} from "@/ui/icons";
import { Logo, WelcomeArt } from "@/ui/logo";
import { BRAND, iconSize, motion, radius, space, useTheme } from "@/ui/theme";

const ROLE_LOOK: Record<Role, { Icon: typeof ShieldIcon; color: string; title: string; note: string }> = {
  bank: { Icon: ShieldIcon, color: CATEGORY_COLORS.blue, title: "Bank account", note: "Used for UPI" },
  card: { Icon: CardViewIcon, color: CATEGORY_COLORS.pink, title: "Credit card", note: "Used for card payments" },
  cash: { Icon: ClipboardIcon, color: CATEGORY_COLORS.green, title: "Cash", note: "Your wallet" },
  investments: { Icon: TrendUpIcon, color: CATEGORY_COLORS.yellow, title: "Investments", note: "SIPs and funds" },
};

export function OnboardingFlow({ store, onDone }: { store: Store; onDone: () => void }) {
  const { colors } = useTheme();
  const [draft, setDraft] = useState<Draft>(() => loadDraft(store));
  const [errors, setErrors] = useState<Errors>({});
  const [problem, setProblem] = useState<string | null>(null);
  const step = STEPS[draft.step]!;
  const fade = useStepTransition(draft.step);

  const back = () => {
    setErrors({});
    setProblem(null);
    setDraft(goTo(store, draft, draft.step - 1));
  };

  // Android back button goes to the previous step rather than leaving the app.
  useEffect(() => {
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      if (draft.step === 0) return false;
      back();
      return true;
    });
    return () => sub.remove();
  });

  /** Validate, then save the step. Errors stay next to their fields. */
  const attempt = (validate: () => Errors, save: () => Draft) => {
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length > 0) {
      AccessibilityInfo.announceForAccessibility("Some fields need attention");
      return;
    }
    try {
      setProblem(null);
      setDraft(save());
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Something went wrong. Try again.");
    }
  };

  const today = localDate();
  const next = () => {
    switch (step) {
      case "welcome":
      case "payments":
        setDraft(goTo(store, draft, draft.step + 1));
        return;
      case "accounts":
        attempt(() => accountErrors(draft), () => saveAccounts(store, draft, today));
        return;
      case "categories":
        attempt(() => ({}), () => saveCategories(store, draft));
        return;
      case "recurring":
        attempt(() => ruleErrors(draft), () => saveRules(store, draft, today));
        return;
      case "finish":
        finish(store, draft);
        onDone();
    }
  };

  // With no amounts entered, continuing saves no rules, so the one button doubles as "skip".
  const anyRule = (Object.keys(draft.rules) as RuleKey[]).some(
    (key) => draft.rules[key].amount.trim() !== "" && !ruleBlocker(draft, key),
  );
  const header =
    step === "welcome" ? null : (
      <View style={styles.header}>
        <IconButton
          label="Back"
          onPress={back}
          icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />}
        />
        <StepBar count={STEPS.length - 1} index={draft.step - 1} />
        <View style={styles.headerEnd} />
      </View>
    );

  const selected = draft.categories.filter((c) => c.selected).length;
  const cta = {
    welcome: "Get started",
    accounts: "Continue",
    payments: "Looks right",
    categories: `Continue with ${selected} ${selected === 1 ? "category" : "categories"}`,
    recurring: anyRule ? "Continue" : "Skip for now",
    finish: "Start tracking",
  }[step];

  return (
    <Screen
      scroll={step !== "welcome"}
      header={header}
      footer={
        <>
          {problem ? (
            <Txt variant="caption" color={colors.danger} accessibilityLiveRegion="assertive">
              {problem}
            </Txt>
          ) : null}
          <Button title={cta} onPress={next} />
        </>
      }
    >
      <Animated.View style={[step === "welcome" && styles.fill, fade]}>
        {step === "welcome" && <Welcome />}
        {step === "accounts" && <Accounts draft={draft} errors={errors} onChange={setDraft} />}
        {step === "payments" && <Payments draft={draft} />}
        {step === "categories" && <Categories draft={draft} onChange={setDraft} />}
        {step === "recurring" && <Recurring draft={draft} errors={errors} onChange={setDraft} />}
        {step === "finish" && <Finish draft={draft} />}
      </Animated.View>
    </Screen>
  );
}

/** A short fade and rise between steps; skipped when the user prefers reduced motion. */
function useStepTransition(step: number) {
  const [progress] = useState(() => new Animated.Value(1));
  useEffect(() => {
    let cancelled = false;
    void AccessibilityInfo.isReduceMotionEnabled().then((reduce) => {
      if (cancelled || reduce) return;
      progress.setValue(0);
      Animated.timing(progress, {
        toValue: 1,
        duration: motion.slow,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }).start();
    });
    return () => {
      cancelled = true;
    };
  }, [step, progress]);
  return {
    opacity: progress,
    transform: [{ translateY: progress.interpolate({ inputRange: [0, 1], outputRange: [16, 0] }) }],
  };
}

/** Step title and one line of help. The progress bar above already shows the step number. */
function Heading({ title, body }: { title: string; body: string }) {
  return (
    <View style={styles.heading}>
      <Txt variant="title" accessibilityRole="header">
        {title}
      </Txt>
      <Txt muted>{body}</Txt>
    </View>
  );
}
/** A coloured icon tile used as a card's leading visual. */
function Tile({ Icon, color, size = "md" }: { Icon: typeof ShieldIcon; color: string; size?: "md" | "lg" }) {
  return (
    <IconBadge color={color} category size={size}>
      <Icon size={size === "lg" ? iconSize.xl : iconSize.md} color={CATEGORY_INK} />
    </IconBadge>
  );
}

// ---- steps ---------------------------------------------------------------------------------

/** One screen, no scrolling: logo, the illustration panel, then a left-aligned promise. */
function Welcome() {
  const { colors } = useTheme();
  return (
    <View style={styles.welcome}>
      <Logo size={36} />
      <View style={styles.hero}>
        <WelcomeArt />
      </View>
      <View style={styles.welcomeText}>
        <View accessible accessibilityRole="header" accessibilityLabel="Track money in seconds">
        <Txt variant="display">Track money</Txt>
        <View style={styles.line}>
          <Txt variant="display">in</Txt>
          <View style={[styles.mark, { backgroundColor: colors.highlight }]}>
            <Txt variant="display" color={colors.onHighlight}>
              seconds
            </Txt>
          </View>
        </View>
        </View>
        <Txt muted style={styles.subtitle}>
          Log income and expenses across your accounts.
        </Txt>
      </View>
    </View>
  );
}
/**
 * One compact card: a name per account and an Investments switch. Opening balances are
 * optional, so they stay behind a switch.
 */
function Accounts({
  draft,
  errors,
  onChange,
}: {
  draft: Draft;
  errors: Errors;
  onChange: (d: Draft) => void;
}) {
  const [showBalances, setShowBalances] = useState(
    () => ACCOUNT_SUGGESTIONS.some((s) => draft.accounts[s.role].balance.trim() !== ""),
  );
  const set = (role: Role, patch: Partial<Draft["accounts"][Role]>) =>
    onChange({ ...draft, accounts: { ...draft.accounts, [role]: { ...draft.accounts[role], ...patch } } });
  const enabled = ACCOUNT_SUGGESTIONS.filter((s) => draft.accounts[s.role].enabled);
  return (
    <View>
      <Heading
        title="Your accounts"
        body="Rename them if you like. Expenses go to the right one automatically."
      />
      <Card>
        {ACCOUNT_SUGGESTIONS.filter((s) => s.role !== "investments").map((s) => (
          <Field
            key={s.role}
            label={ROLE_LOOK[s.role].title}
            value={draft.accounts[s.role].name}
            onChangeText={(name) => set(s.role, { name })}
            error={errors[`${s.role}.name`]}
            autoCapitalize="words"
            maxLength={60}
            returnKeyType="next"
          />
        ))}
        <SwitchRow
          label="Track investments"
          description="For SIPs and funds. Counted as savings, not spending."
          value={draft.accounts.investments.enabled}
          onValueChange={(on) => set("investments", { enabled: on })}
        />
        {draft.accounts.investments.enabled ? (
          <Field
            label="Investments"
            value={draft.accounts.investments.name}
            onChangeText={(name) => set("investments", { name })}
            error={errors["investments.name"]}
            autoCapitalize="words"
            maxLength={60}
          />
        ) : null}
      </Card>
      <Gap size="md" />
      <Card>
        <SwitchRow
          label="Add current balances"
          description="Optional. Without them, balances start from zero today."
          value={showBalances}
          onValueChange={(on) => {
            setShowBalances(on);
            if (!on) {
              // Hidden balances must not be saved: switching off means "start from zero".
              const accounts = { ...draft.accounts };
              for (const s of ACCOUNT_SUGGESTIONS) accounts[s.role] = { ...accounts[s.role], balance: "" };
              onChange({ ...draft, accounts });
            }
          }}
        />
        {showBalances
          ? enabled.map((s) => (
              <AmountField
                key={s.role}
                label={`${draft.accounts[s.role].name || ROLE_LOOK[s.role].title}: ${s.balanceLabel.toLowerCase()}`}
                value={draft.accounts[s.role].balance}
                onChangeText={(balance) => set(s.role, { balance })}
                error={errors[`${s.role}.balance`]}
                placeholder="0"
              />
            ))
          : null}
      </Card>
    </View>
  );
}

function Payments({ draft }: { draft: Draft }) {
  const { colors } = useTheme();
  const lines = [
    { method: "UPI", role: "bank" as const },
    { method: "Card", role: "card" as const },
    { method: "Cash", role: "cash" as const },
  ];
  return (
    <View>
      <Heading
        title="How you pay"
        body="When you add an expense you only choose UPI, Card or Cash. These accounts are used for each."
      />
      <Card style={styles.tightCard}>
        {lines.map(({ method, role }, i) => {
          const look = ROLE_LOOK[role];
          return (
            <View key={method} style={[styles.payLine, i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border }]}>
              <View style={[styles.methodPill, { backgroundColor: look.color }]}>
                <Txt variant="label" color={CATEGORY_INK}>
                  {method}
                </Txt>
              </View>
              <ChevronIcon direction="right" size={iconSize.sm} color={colors.textMuted} />
              <Txt variant="bodyStrong" numberOfLines={1} style={styles.fill}>
                {draft.accounts[role].name}
              </Txt>
            </View>
          );
        })}
      </Card>
      <Gap size="lg" />
      <View style={[styles.note, { backgroundColor: colors.accentSoft }]}>
        <Txt variant="caption" color={colors.onAccentSoft}>
          Paid one expense from a different account? Change it under More while adding that
          expense.
        </Txt>
      </View>
    </View>
  );
}

function Categories({ draft, onChange }: { draft: Draft; onChange: (d: Draft) => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | undefined>();
  const toggle = (key: string) =>
    onChange({
      ...draft,
      categories: draft.categories.map((c) => (c.key === key ? { ...c, selected: !c.selected } : c)),
    });
  const add = () => {
    const result = addCustomCategory(draft, name);
    if (typeof result === "string") {
      setError(result);
      return;
    }
    setError(undefined);
    setName("");
    onChange(result);
  };
  const grid = (list: typeof draft.categories) => (
    <View style={styles.grid}>
      {list.map((c) => (
        <CategoryChip
          key={c.key}
          name={c.name}
          icon={c.icon}
          color={c.color}
          selected={c.selected}
          onPress={() => toggle(c.key)}
        />
      ))}
    </View>
  );
  return (
    <View>
      <Heading
        title="Categories"
        body="Keep the categories you want for new expenses. Tap a checked category to remove it."
      />
      {grid(draft.categories.filter((c) => c.isActive))}
      <Gap size="lg" />
      <View style={styles.addRow}>
        <Field
          label="Add your own"
          value={name}
          onChangeText={setName}
          error={error}
          placeholder="e.g. Gifts"
          autoCapitalize="words"
          maxLength={60}
          returnKeyType="done"
          onSubmitEditing={add}
          style={styles.fill}
        />
        <View style={styles.addButton}>
          <Button title="Add" variant="secondary" size="md" fullWidth={false} onPress={add} />
        </View>
      </View>
      <Gap size="xl" />
      <Txt variant="heading">For history only</Txt>
      <Gap size="xs" />
      <Txt variant="caption" muted>
        Old Notion entries keep these categories. They stay hidden when you add new expenses.
      </Txt>
      <Gap size="lg" />
      {grid(draft.categories.filter((c) => !c.isActive))}
    </View>
  );
}

const RULES: { key: RuleKey; title: string; body: string; Icon: typeof ShieldIcon; color: string }[] = [
  { key: "salary", title: "Salary", body: "Arrives in your bank account each month.", Icon: TrendUpIcon, color: CATEGORY_COLORS.green },
  { key: "sip", title: "Monthly SIP", body: "Moves from your bank to Investments.", Icon: SproutIcon, color: CATEGORY_COLORS.cyan },
  { key: "emi", title: "Mom Home Loan EMI", body: "Paid by UPI from your bank account.", Icon: HomeIcon, color: CATEGORY_COLORS.yellow },
];

function Recurring({
  draft,
  errors,
  onChange,
}: {
  draft: Draft;
  errors: Errors;
  onChange: (d: Draft) => void;
}) {
  const set = (key: RuleKey, patch: Partial<Draft["rules"][RuleKey]>) =>
    onChange({ ...draft, rules: { ...draft.rules, [key]: { ...draft.rules[key], ...patch } } });
  return (
    <View>
      <Heading
        title="Regular money"
        body="Add what repeats every month and it gets recorded for you. Leave an amount empty to skip it."
      />
      <View style={styles.stack}>
        {RULES.map(({ key, title, body, Icon, color }) => {
          const rule = draft.rules[key];
          const blocker = ruleBlocker(draft, key);
          return (
            <Card key={key}>
              <View style={styles.cardHead}>
                <Tile Icon={Icon} color={color} />
                <View style={styles.fill}>
                  <Txt variant="heading">{title}</Txt>
                  <Txt variant="caption" muted>
                    {blocker ?? body}
                  </Txt>
                </View>
              </View>
              {blocker ? null : (
                <>
                  <View style={styles.ruleRow}>
                    <AmountField
                      label="Amount"
                      value={rule.amount}
                      onChangeText={(amount) => set(key, { amount })}
                      error={errors[`${key}.amount`]}
                      placeholder="0"
                      style={styles.fill}
                    />
                    <Field
                      label="Day"
                      value={rule.day}
                      onChangeText={(day) => set(key, { day: day.replace(/\D/g, "") })}
                      error={errors[`${key}.day`]}
                      keyboardType="number-pad"
                      maxLength={2}
                      style={styles.dayField}
                    />
                  </View>
                  <Segmented
                    label={`${title}: how to record it`}
                    value={rule.mode}
                    onChange={(mode) => set(key, { mode })}
                    options={[
                      { value: "AUTO", label: "Automatically" },
                      { value: "REQUIRE_APPROVAL", label: "Ask me first" },
                    ]}
                  />
                </>
              )}
            </Card>
          );
        })}
      </View>
    </View>
  );
}

function Finish({ draft }: { draft: Draft }) {
  const stats = [
    { label: "Accounts", value: Object.values(draft.accounts).filter((a) => a.enabled).length, color: CATEGORY_COLORS.blue },
    { label: "Categories", value: draft.categories.filter((c) => c.selected).length, color: CATEGORY_COLORS.pink },
    { label: "Regular", value: Object.values(draft.rules).filter((r) => r.id).length, color: CATEGORY_COLORS.green },
  ];
  return (
    <View>
      <View style={[styles.doneMark, { backgroundColor: BRAND.lightCyan }]}>
        <TickIcon size={iconSize.lg} color={BRAND.frenchBlue} />
      </View>
      <Gap size="lg" />
      <Heading title="You're all set" body="This is what Spencer will use. You can change it later in Settings." />
      <View style={styles.stats}>
        {stats.map((s) => (
          <View key={s.label} style={[styles.stat, { backgroundColor: s.color }]} accessible accessibilityLabel={`${s.label}: ${s.value}`}>
            <Txt variant="stat" color={CATEGORY_INK}>
              {s.value}
            </Txt>
            <Txt variant="label" color={CATEGORY_INK} numberOfLines={1} adjustsFontSizeToFit>
              {s.label}
            </Txt>
          </View>
        ))}
      </View>
      <Gap size="lg" />
      <Card>
        <Row
          label="Works offline"
          left={<Tile Icon={CloudSyncIcon} color={CATEGORY_COLORS.green} />}
        />
        <Txt variant="caption" muted>
          Create an account any time later to back up your data and use it on other devices.
        </Txt>
        <Row label="Monthly summary" left={<Tile Icon={BellIcon} color={CATEGORY_COLORS.yellow} />} divider />
        <Txt variant="caption" muted>
          On the 1st, a note that last month&apos;s summary is ready. Your phone will ask to allow notifications.
        </Txt>
      </Card>
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  header: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    paddingHorizontal: space.xl,
    paddingTop: space.xs,
    paddingBottom: space.sm,
  },
  headerEnd: { width: 44 },
  heading: { gap: space.xs, marginBottom: space.xl },
  welcome: { flex: 1, gap: space.lg, paddingTop: space.md, paddingBottom: space.lg },
  hero: { flex: 1, alignSelf: "center", width: "100%", maxWidth: 380, justifyContent: "center", alignItems: "center" },
  welcomeText: { gap: space.xs },
  line: { flexDirection: "row", alignItems: "center", gap: space.sm },
  mark: { borderRadius: radius.sm, borderCurve: "continuous", paddingHorizontal: space.sm },
  subtitle: { marginTop: space.sm },
  stack: { gap: space.md },
  cardHead: { flexDirection: "row", alignItems: "center", gap: space.md },
  tightCard: { paddingVertical: space.sm, gap: 0 },
  payLine: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 60 },
  methodPill: { borderRadius: radius.pill, paddingHorizontal: space.lg, paddingVertical: space.sm, minWidth: 76, alignItems: "center" },
  note: { borderRadius: radius.md, padding: space.lg },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  addRow: { flexDirection: "row", alignItems: "flex-start", gap: space.md },
  addButton: { paddingTop: 22 },
  ruleRow: { flexDirection: "row", gap: space.md },
  dayField: { width: 96 },
  doneMark: { width: 64, height: 64, borderRadius: 20, alignItems: "center", justifyContent: "center", marginTop: space.lg },
  stats: { flexDirection: "row", gap: space.md },
  stat: { flex: 1, borderRadius: radius.lg, padding: space.md, gap: 2, minHeight: 92, justifyContent: "flex-end" },
});
