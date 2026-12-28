/**
 * Settings: Backup & sync (email sign-in with a 6-digit code, sync status, "Needs attention",
 * sign-out), Notifications (local reminders) and Your data (export, works offline; delete).
 * Spencer works fully without an account; signing in only adds the cloud copy.
 */
import { File as FsFile, Paths } from "expo-file-system";
import { router } from "expo-router";
import * as Sharing from "expo-sharing";
import { useEffect, useState } from "react";
import { Alert, AppState, Linking, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import type { OutboxOp } from "@/db/schema";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { localDate } from "@/domain/dates";
import { formatInr } from "@/domain/money";
import { exportFileName, exportZip } from "@/features/export";
import { askForNotifications, notificationsAllowed, syncReminders } from "@/features/notifications";
import { DAILY_TIMES, loadReminderSettings, type ReminderSettings, saveReminderSettings, timeLabel } from "@/features/reminders";
import { failedOps, pendingCount, retryFailed } from "@/sync/local";
import { authConfigured, bindAccount, deleteAccount, signOutKeep, signOutRemove, syncNow, useSyncState } from "@/sync/runtime";
import { sendCode, verifyCode } from "@/sync/session";
import { Button, Card, FormInput, Gap, IconButton, Picker, SwitchRow, Txt } from "@/ui/components";
import { ChevronIcon, CloudSyncIcon } from "@/ui/icons";
import { iconSize, radius, space, useTheme } from "@/ui/theme";

export function AccountScreen() {
  const { colors } = useTheme();
  const sync = useSyncState();
  return (
    <SafeAreaView edges={["top", "bottom"]} style={[styles.fill, { backgroundColor: colors.background }]}>
      <View style={styles.header}>
        <IconButton label="Back" onPress={() => router.back()} icon={<ChevronIcon direction="left" size={iconSize.md} color={colors.text} />} />
        <Txt variant="heading" accessibilityRole="header" style={styles.fill}>
          Settings
        </Txt>
      </View>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Txt variant="heading" accessibilityRole="header">
          Backup & sync
        </Txt>
        <Gap size="sm" />
        {sync.signedIn ? <SignedIn /> : <SignIn />}
        <NotificationSettings />
        <YourData signedIn={sync.signedIn} />
      </ScrollView>
    </SafeAreaView>
  );
}

// ---- notifications --------------------------------------------------------------------------

function NotificationSettings() {
  const [settings, setSettings] = useState<ReminderSettings>(() => loadReminderSettings(store));
  const [allowed, setAllowed] = useState<boolean | null>(null);

  useEffect(() => {
    const check = () => void notificationsAllowed().then(setAllowed);
    check();
    const sub = AppState.addEventListener("change", (s) => s === "active" && check()); // back from Settings
    return () => sub.remove();
  }, []);

  const change = async (patch: Partial<ReminderSettings>) => {
    const turningOn = Object.entries(patch).some(([k, v]) => k !== "dailyTime" && v === true);
    setSettings(saveReminderSettings(store, patch));
    if (turningOn && !allowed) setAllowed(await askForNotifications());
    else await syncReminders();
  };

  const anyOn = settings.monthly || settings.approvals || settings.daily;
  return (
    <>
      <Gap size="xxl" />
      <Txt variant="heading" accessibilityRole="header">
        Notifications
      </Txt>
      <Gap size="sm" />
      <Card>
        <SwitchRow
          label="Monthly summary"
          description="9:00 AM on the 1st: last month's report is ready."
          value={settings.monthly}
          onValueChange={(monthly) => void change({ monthly })}
        />
        <SwitchRow
          label="Payments to review"
          description="On the day a regular payment that needs your OK is due."
          value={settings.approvals}
          onValueChange={(approvals) => void change({ approvals })}
        />
        <SwitchRow
          label="Daily reminder"
          description="A nudge to add the day's spending."
          value={settings.daily}
          onValueChange={(daily) => void change({ daily })}
        />
        {settings.daily ? (
          <Picker
            label="Remind me at"
            value={settings.dailyTime}
            options={DAILY_TIMES.map((t) => ({ value: t, label: timeLabel(t) }))}
            onValueChange={(dailyTime) => void change({ dailyTime })}
          />
        ) : null}
        {anyOn && allowed === false ? (
          <>
            <Txt variant="caption" muted>
              Notifications are turned off for Spencer in your phone&apos;s settings, so these won&apos;t appear.
            </Txt>
            <Button title="Open phone settings" variant="secondary" size="md" onPress={() => void Linking.openSettings()} />
          </>
        ) : null}
        <Txt variant="caption" muted>
          Made on this phone, so they work offline. Nothing about your money leaves the phone.
        </Txt>
      </Card>
    </>
  );
}

// ---- your data ------------------------------------------------------------------------------

function YourData({ signedIn }: { signedIn: boolean }) {
  const { colors } = useTheme();
  const [busy, setBusy] = useState(false);

  const exportNow = async () => {
    setBusy(true);
    try {
      const file = new FsFile(Paths.cache, exportFileName(localDate()));
      if (file.exists) file.delete();
      file.create();
      await file.write(exportZip(store));
      if (!(await Sharing.isAvailableAsync())) {
        Alert.alert("Couldn't share", "This phone has no app to share the file with.");
        return;
      }
      await Sharing.shareAsync(file.uri, { mimeType: "application/zip", UTI: "public.zip-archive", dialogTitle: "Export your data" });
    } catch {
      Alert.alert("Couldn't export", "Something went wrong making the file. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const confirmDelete = () => {
    Alert.alert(
      "Delete your account?",
      "This permanently deletes your Spencer account, everything backed up in it, and the data on this phone. It can't be undone. Export your data first if you want a copy.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Delete account",
          style: "destructive",
          onPress: async () => {
            const problem = await deleteAccount();
            if (problem) Alert.alert("Account not deleted", problem);
            else router.replace("/onboarding");
          },
        },
      ],
    );
  };

  return (
    <>
      <Gap size="xxl" />
      <Txt variant="heading" accessibilityRole="header">
        Your data
      </Txt>
      <Gap size="sm" />
      <Card>
        <Txt variant="bodyStrong">Export your data</Txt>
        <Txt variant="caption" muted>
          Everything on this phone as a zip: spreadsheets (CSV) plus a complete JSON copy. Works offline.
        </Txt>
        <Button title={busy ? "Preparing…" : "Export"} variant="secondary" size="md" onPress={() => void exportNow()} disabled={busy} />
      </Card>
      {signedIn ? (
        <>
          <Gap size="md" />
          <Card>
            <Txt variant="bodyStrong">Delete account</Txt>
            <Txt variant="caption" muted>
              Removes your account and its backup from Spencer&apos;s server, then clears this phone.
            </Txt>
            <Button title="Delete account" variant="text" size="md" textStyle={{ color: colors.danger }} onPress={confirmDelete} />
          </Card>
        </>
      ) : null}
    </>
  );
}

// ---- signed out ----------------------------------------------------------------------------

const RESEND_SECONDS = 30;

function SignIn() {
  const { colors } = useTheme();
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [wait, setWait] = useState(0);

  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  const send = async () => {
    const address = email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address)) return setError("Enter an email like you@example.com");
    setBusy(true);
    const problem = await sendCode(address);
    setBusy(false);
    if (problem) return setError(problem);
    setError(null);
    setSentTo(address);
    setCode("");
    setWait(RESEND_SECONDS);
  };

  const verify = async () => {
    if (!sentTo) return;
    if (!/^\d{6}$/.test(code)) return setError("Enter the 6-digit code from the email");
    setBusy(true);
    const problem = (await verifyCode(sentTo, code)) ?? (await bindAccount());
    setBusy(false);
    setError(problem);
  };

  return (
    <>
      <View style={[styles.intro, { backgroundColor: colors.accentSoft }]}>
        <CloudSyncIcon size={28} color={colors.onAccentSoft} />
        <View style={styles.fill}>
          <Txt variant="bodyStrong" color={colors.onAccentSoft}>
            Back up your data
          </Txt>
          <Txt variant="caption" color={colors.onAccentSoft}>
            Spencer works fully offline. Sign in to keep a copy in the cloud and use it on another phone. Everything you
            added so far is uploaded.
          </Txt>
        </View>
      </View>
      <Gap size="xl" />
      {!authConfigured ? (
        <Txt muted>
          Sign-in isn&apos;t set up in this build. Set EXPO_PUBLIC_SUPABASE_URL and EXPO_PUBLIC_SUPABASE_PUBLISHABLE_KEY
          (plus EXPO_PUBLIC_API_URL when EXPO_PUBLIC_BACKEND=server), then rebuild.
        </Txt>
      ) : sentTo === null ? (
        <View style={styles.form}>
          <Txt variant="label" muted>
            Email
          </Txt>
          <FormInput
            size="md"
            value={email}
            onChangeText={(t) => {
              setEmail(t);
              setError(null);
            }}
            placeholder="you@example.com"
            keyboardType="email-address"
            autoCapitalize="none"
            autoComplete="email"
            textContentType="emailAddress"
            autoCorrect={false}
            returnKeyType="send"
            onSubmitEditing={send}
            error={error}
            accessibilityLabel="Email"
          />
          <Button title={busy ? "Sending…" : "Send code"} onPress={send} disabled={busy} />
          <Txt variant="caption" muted>
            We email you a 6-digit code. No password needed.
          </Txt>
        </View>
      ) : (
        <View style={styles.form}>
          <Txt muted>
            We sent a 6-digit code to <Txt variant="bodyStrong">{sentTo}</Txt>.
          </Txt>
          <Txt variant="label" muted>
            Code
          </Txt>
          <FormInput
            size="md"
            value={code}
            onChangeText={(t) => {
              setCode(t.replace(/\D/g, "").slice(0, 6));
              setError(null);
            }}
            placeholder="123456"
            keyboardType="number-pad"
            textContentType="oneTimeCode"
            autoComplete="one-time-code"
            maxLength={6}
            returnKeyType="done"
            onSubmitEditing={verify}
            error={error}
            accessibilityLabel="Code from the email"
          />
          <Button title={busy ? "Signing in…" : "Sign in"} onPress={verify} disabled={busy} />
          <View style={styles.row}>
            <Button title="Use a different email" variant="text" size="sm" fullWidth={false} onPress={() => setSentTo(null)} />
            <Button
              title={wait > 0 ? `Send again in ${wait}s` : "Send a new code"}
              variant="text"
              size="sm"
              fullWidth={false}
              disabled={wait > 0 || busy}
              onPress={send}
            />
          </View>
        </View>
      )}
    </>
  );
}

// ---- signed in -----------------------------------------------------------------------------

function ago(iso: string | null): string {
  if (!iso) return "not yet";
  const minutes = Math.round((Date.now() - Date.parse(iso)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.round(hours / 24)} d ago`;
}

function SignedIn() {
  const { colors } = useTheme();
  const sync = useSyncState();
  const pending = useLive(() => pendingCount(store), ["outbox"]);
  const failed = useLive(() => failedOps(store), ["outbox", "transactions", "categories", "accounts"]);
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 30_000); // keep "2 min ago" fresh
    return () => clearInterval(t);
  }, []);

  const status = (() => {
    if (sync.running) return { text: "Syncing…", tone: colors.textMuted };
    if (sync.last === "auth_required") return { text: "Your sign-in expired. Sign in again to keep syncing.", tone: colors.danger };
    if (sync.last === "offline") return { text: "Offline. Your changes are saved here and sync when you're back online.", tone: colors.textMuted };
    if (sync.last === "error") return { text: "Couldn't reach the server. Spencer will try again shortly.", tone: colors.textMuted };
    if (pending > 0) return { text: `${pending} ${pending === 1 ? "change" : "changes"} waiting to sync`, tone: colors.textMuted };
    return { text: `Up to date · synced ${ago(sync.lastSyncAt)}`, tone: colors.success };
  })();

  const signOut = () => {
    Alert.alert("Sign out", "Your data is backed up in your account. What should happen to the copy on this phone?", [
      { text: "Cancel", style: "cancel" },
      { text: "Keep data on this phone", onPress: () => void signOutKeep() },
      {
        text: "Remove data from this phone",
        style: "destructive",
        onPress: () => {
          const unsynced = pendingCount(store) + failedOps(store).length;
          const remove = async () => {
            await signOutRemove();
            router.replace("/onboarding");
          };
          if (!unsynced) return void remove();
          Alert.alert(
            "Some changes aren't backed up",
            `${unsynced} ${unsynced === 1 ? "change hasn't" : "changes haven't"} reached your account yet and will be lost.`,
            [
              { text: "Cancel", style: "cancel" },
              { text: "Discard and remove", style: "destructive", onPress: () => void remove() },
            ],
          );
        },
      },
    ]);
  };

  return (
    <>
      <Card>
        <Txt variant="caption" muted>
          Signed in as
        </Txt>
        <Txt variant="bodyStrong">{sync.email ?? "your account"}</Txt>
        <Txt variant="caption" color={status.tone} accessibilityLiveRegion="polite">
          {status.text}
        </Txt>
        {sync.last === "auth_required" ? (
          <Button title="Sign in again" onPress={() => void signOutKeep()} />
        ) : (
          <Button title="Sync now" variant="secondary" size="md" onPress={() => void syncNow()} disabled={sync.running} />
        )}
      </Card>

      {failed.length ? (
        <>
          <Gap size="xl" />
          <Txt variant="heading" accessibilityRole="header">
            Needs attention
          </Txt>
          <Gap size="xs" />
          <Txt variant="caption" muted>
            The server couldn&apos;t accept these changes. They stay on this phone until you fix or retry them.
          </Txt>
          <Gap size="md" />
          {failed.map((op) => (
            <AttentionRow key={op.opId} op={op} />
          ))}
        </>
      ) : null}

      <Gap size="xxl" />
      <Button title="Sign out" variant="text" onPress={signOut} />
    </>
  );
}

const ENTITY_LABEL: Record<string, string> = {
  account: "Account",
  payment_method_default: "Payment default",
  category: "Category",
  trip: "Trip",
  income_source: "Income source",
  recurring_transaction: "Regular payment",
  transaction: "Entry",
};

/** Plain-language reasons for the server's error codes. */
const REASONS: Record<string, string> = {
  CATEGORY_IN_USE: "This category is still used by entries.",
  CATEGORY_KIND_IMMUTABLE: "A category can't switch between expense and investment.",
  ACCOUNT_ARCHIVED: "The account is archived.",
  ACCOUNT_IS_PAYMENT_DEFAULT: "The account is still the default for a payment method.",
  ACCOUNT_TYPE_IN_USE: "Changing the account type would break a payment default.",
  PAYMENT_DEFAULT_TYPE_MISMATCH: "That payment method can't use this kind of account.",
  REFUND_EXCEEDS_ORIGINAL: "The refunds add up to more than the expense.",
  REFUND_TARGET_INVALID: "The expense this refund belongs to no longer exists.",
  TRANSACTION_HAS_REFUNDS: "The expense has refunds; change or delete them first.",
  INVESTMENT_ACCOUNT_REQUIRED: "An investment must go into an investments account.",
  DUPLICATE_NAME: "Something with this name already exists.",
  VALIDATION_ERROR: "Some details aren't valid.",
};

function reasonOf(lastError: string | null): string {
  const [code = "", detail] = (lastError ?? "").split("|");
  if (REASONS[code]) return REASONS[code]!;
  if (code.startsWith("LEDGER_")) return detail ? `This entry doesn't add up: ${detail}.` : "This entry doesn't add up.";
  return detail ?? "The server refused this change.";
}

function AttentionRow({ op }: { op: OutboxOp }) {
  const { colors } = useTheme();
  const tx = op.entity === "transaction" ? store.transaction(op.entityId) : undefined;
  const payload = JSON.parse(op.payload) as { name?: string; description?: string };
  const title = tx ? `${tx.description}, ${formatInr(tx.amountPaise)}` : (payload.name ?? payload.description ?? ENTITY_LABEL[op.entity] ?? op.entity);
  const open = tx
    ? () => router.push(tx.type === "EXPENSE" ? { pathname: "/add", params: { id: tx.id } } : { pathname: "/entry", params: { id: tx.id } })
    : undefined;
  return (
    <View style={[styles.attention, { backgroundColor: colors.dangerSoft }]}>
      <Pressable accessibilityRole={open ? "button" : undefined} onPress={open} style={styles.fill} disabled={!open}>
        <Txt variant="caption" muted>
          {ENTITY_LABEL[op.entity] ?? op.entity}
        </Txt>
        <Txt variant="bodyStrong" numberOfLines={1}>
          {title}
        </Txt>
        <Txt variant="caption" color={colors.danger}>
          {reasonOf(op.lastError)}
        </Txt>
        {open ? (
          <Txt variant="caption" color={colors.accent}>
            Open to fix
          </Txt>
        ) : null}
      </Pressable>
      <Button
        title="Retry"
        variant="secondary"
        size="sm"
        fullWidth={false}
        onPress={() => {
          retryFailed(store, op.opId);
          void syncNow();
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", gap: space.md, paddingHorizontal: space.xl, paddingVertical: space.sm },
  content: { paddingHorizontal: space.xl, paddingBottom: space.xxl },
  intro: { flexDirection: "row", gap: space.md, padding: space.lg, borderRadius: radius.lg, borderCurve: "continuous" },
  form: { gap: space.md },
  row: { flexDirection: "row", justifyContent: "space-between", flexWrap: "wrap" },
  attention: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, borderRadius: radius.md, borderCurve: "continuous", marginBottom: space.sm },
});
