/**
 * Task 13 screens: listen, check the text, review the cards. The small parts (mic, card, card
 * editor, home chip) live here too. Speech-to-text runs on the phone; only the confirmed text
 * is sent to Spencer's server, and nothing is saved until you approve it.
 */
import * as Haptics from "expo-haptics";
import { router, useLocalSearchParams } from "expo-router";
import { requireOptionalNativeModule } from "expo";
import type {
  ExpoSpeechRecognitionModuleType,
  ExpoSpeechRecognitionNativeEvents,
} from "expo-speech-recognition/build/ExpoSpeechRecognitionModule.types";
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, View } from "react-native";
import Animated, { cubicBezier, useReducedMotion } from "react-native-reanimated";
import { store } from "@/db/client";
import { useLive } from "@/db/live";
import { dayLabel, localDate } from "@/domain/dates";
import type { PaymentMethod } from "@/domain/inference";
import { formatInr, parseAmountInput } from "@/domain/money";
import { categoryOptions } from "@/features/expenses";
import { DateField, SelectBox } from "@/features/expenses-ui";
import { ErrorText, Label, SheetFrame, TypeTile } from "@/features/sheet-ui";
import {
  approveCards,
  cardProblem,
  cardsTotal,
  discardDraft,
  queueVoiceDraft,
  removeCard,
  retryDraft,
  updateCard,
  type VoiceCard,
  voiceDraft,
} from "@/features/voice";
import { readVoiceNotes, useSyncState } from "@/sync/runtime";
import { Button, FormInput, IconBadge, IconButton, Picker, Segmented, showToast, Txt } from "@/ui/components";
import { BinIcon, EditIcon, MicIcon } from "@/ui/icons";
import { iconSize, radius, space, useTheme } from "@/ui/theme";

const METHODS: readonly { value: PaymentMethod; label: string }[] = [
  { value: "UPI", label: "UPI" },
  { value: "CARD", label: "Card" },
  { value: "CASH", label: "Cash" },
];
const METHOD_NAME: Record<PaymentMethod, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash" };
const EXAMPLE = "“450 on lunch and 200 on auto”";

/**
 * The recognizer's native module, or null in a build made before it was added (or Expo Go).
 * Loaded optionally: the package's own import throws at startup when the module is missing,
 * and Expo Router loads every screen at startup, so that would crash the whole app.
 */
const speech = requireOptionalNativeModule<ExpoSpeechRecognitionModuleType>("ExpoSpeechRecognition");

function useSpeechEvent<K extends keyof ExpoSpeechRecognitionNativeEvents>(name: K, listener: ExpoSpeechRecognitionNativeEvents[K]) {
  const latest = useRef(listener);
  useEffect(() => {
    latest.current = listener;
  });
  useEffect(() => {
    const handler = ((event: never) => (latest.current as (e: never) => void)(event)) as ExpoSpeechRecognitionNativeEvents[K];
    const sub = speech?.addListener(name, handler);
    return () => sub?.remove();
  }, [name]);
}

// ---- the screen ------------------------------------------------------------------------------

/** /voice listens straight away; /voice?draft=<id> opens a saved note. */
export function VoiceScreen() {
  const params = useLocalSearchParams<{ draft?: string }>();
  const [draftId, setDraftId] = useState<string | null>(params.draft ?? null);
  const close = () => router.back();
  return draftId ? <DraftView id={draftId} onClose={close} /> : <Capture onClose={close} onSaved={setDraftId} />;
}

type Phase = "listening" | "editing";

/** Listen, then show the text so it can be fixed before it's sent. */
function Capture({ onClose, onSaved }: { onClose: () => void; onSaved: (id: string) => void }) {
  const { colors } = useTheme();
  // Checked once: without a recognizer the screen opens on the text box.
  const [available] = useState(() => Boolean(speech?.isRecognitionAvailable()));
  const [phase, setPhase] = useState<Phase>(available ? "listening" : "editing");
  const [text, setText] = useState("");
  const [notice, setNotice] = useState<string | null>(
    available
      ? null
      : speech
        ? "Speech recognition isn't available on this phone. Type what you spent instead."
        : "Listening needs the latest version of the app. Type what you spent instead.",
  );
  const onDevice = useRef(false);
  const heard = useRef(""); // finished phrases, so a pause doesn't wipe what came before

  const start = () =>
    speech?.start({
      lang: "en-IN",
      interimResults: true,
      continuous: true,
      addsPunctuation: true,
      requiresOnDeviceRecognition: onDevice.current,
      contextualStrings: ["UPI", "GPay", "PhonePe", "Paytm", "auto", "rupees", ...categoryOptions(store).map((c) => c.name)],
    });

  const afterPermission = (permission: { granted: boolean }) => {
    if (!permission.granted) {
      setNotice("Spencer needs the microphone to listen. You can type instead, or allow it in Settings.");
      setPhase("editing");
      return;
    }
    onDevice.current = speech!.supportsOnDeviceRecognition();
    start();
  };

  const listenAgain = () => {
    if (!available) return;
    setNotice(null);
    heard.current = text.trim() ? `${text.trim()} ` : "";
    setPhase("listening");
    void speech!.requestPermissionsAsync().then(afterPermission);
  };

  useSpeechEvent("result", (event) => {
    const said = event.results[0]?.transcript ?? "";
    setText(`${heard.current}${said}`);
    if (event.isFinal) heard.current = `${heard.current}${said} `;
  });
  useSpeechEvent("end", () => setPhase("editing"));
  useSpeechEvent("error", (event) => {
    if (event.error === "aborted") return;
    // On-device models don't cover every language; fall back to the platform recognizer once.
    if (onDevice.current && event.error === "language-not-supported") {
      onDevice.current = false;
      start();
      return;
    }
    if (event.error !== "no-speech" && event.error !== "speech-timeout") {
      setNotice("Couldn't hear that clearly. Try again or type it.");
    }
    setPhase("editing");
  });

  useEffect(() => {
    if (available) void speech!.requestPermissionsAsync().then(afterPermission);
    return () => speech?.abort();
    // Start once, when the screen opens from the long press.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const send = () => {
    const transcript = text.trim();
    if (!transcript) return;
    const id = queueVoiceDraft(store, transcript);
    onSaved(id);
    void readVoiceNotes();
  };

  if (phase === "listening") {
    return (
      <SheetFrame title="Add by voice" onClose={onClose}>
        <View style={styles.listen}>
          <Listening />
          <Txt variant="heading" accessibilityLiveRegion="polite" numberOfLines={5} ellipsizeMode="head" style={[styles.center, styles.liveText]}>
            {text || "Listening…"}
          </Txt>
          {!text ? (
            <Txt muted style={styles.center}>
              Say what you spent, like {EXAMPLE}
            </Txt>
          ) : null}
        </View>
        <View style={styles.footer}>
          <Button title="Done" onPress={() => speech?.stop()} />
        </View>
      </SheetFrame>
    );
  }

  return (
    <SheetFrame title="Check what you said" onClose={onClose}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        {notice ? <Txt muted>{notice}</Txt> : null}
        <View style={styles.block}>
          <Label text="Your note" />
          <FormInput
            value={text}
            onChangeText={setText}
            multiline
            placeholder={`For example ${EXAMPLE}`}
            maxLength={2000}
            autoCapitalize="sentences"
            accessibilityLabel="Your note"
            accessibilityHint="Fix any words that came out wrong before Spencer reads it"
          />
          <Txt variant="caption" muted>
            Fix any words that came out wrong. Nothing is saved until you approve it.
          </Txt>
        </View>
      </ScrollView>
      <View style={styles.footer}>
        <Button title="Read it" onPress={send} disabled={!text.trim()} />
        {available ? (
          <Button
            title="Speak again"
            variant="text"
            leftIcon={<MicIcon size={iconSize.sm} color={colors.primary} />}
            onPress={listenAgain}
          />
        ) : null}
      </View>
    </SheetFrame>
  );
}

/** The mic with a soft ring that pulses while listening (a still ring with reduced motion). */
function Listening() {
  const { colors } = useTheme();
  const reduced = useReducedMotion();
  return (
    <View style={styles.micBox} accessible accessibilityLabel="Listening">
      <Animated.View
        style={[
          styles.ring,
          { backgroundColor: colors.accentSoft },
          reduced
            ? { opacity: 0.6 }
            : {
                animationName: { from: { transform: [{ scale: 0.9 }], opacity: 0.9 }, to: { transform: [{ scale: 1.45 }], opacity: 0 } },
                animationDuration: "1400ms",
                animationIterationCount: "infinite",
                animationTimingFunction: cubicBezier(0.23, 1, 0.32, 1),
              },
        ]}
      />
      <View style={[styles.mic, { backgroundColor: colors.primary }]}>
        <MicIcon size={36} color={colors.onPrimary} />
      </View>
    </View>
  );
}

// ---- a saved note -----------------------------------------------------------------------------

function DraftView({ id, onClose }: { id: string; onClose: () => void }) {
  const { colors } = useTheme();
  const today = localDate();
  const draft = useLive(() => voiceDraft(store, id), ["voice_drafts"]);
  const { signedIn } = useSyncState();
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [text, setText] = useState(draft?.transcript ?? "");
  const closed = !draft || draft.status === "done";
  useEffect(() => {
    if (closed) onClose();
  }, [closed, onClose]);
  if (!draft || closed) return null;

  const byHand = () => {
    discardDraft(store, id);
    router.replace("/add");
  };

  if (draft.status === "queued" || draft.status === "extracting") {
    const waiting = draft.status === "queued" && draft.error;
    return (
      <SheetFrame title="Your note" onClose={onClose}>
        <View style={styles.listen}>
          {waiting || !signedIn ? null : <ActivityIndicator size="large" color={colors.primary} />}
          <Txt variant="heading" accessibilityLiveRegion="polite" style={styles.center}>
            {!signedIn ? "Saved on this phone" : waiting ? "Saved" : "Reading your note…"}
          </Txt>
          <Txt muted style={styles.center}>
            {!signedIn
              ? "Sign in under Backup & sync and Spencer will read it. Voice notes are read on Spencer's server."
              : (draft.error ?? "This takes a few seconds.")}
          </Txt>
          <Txt muted numberOfLines={3} ellipsizeMode="tail" style={[styles.center, styles.quote]}>
            “{draft.transcript}”
          </Txt>
        </View>
        <View style={styles.footer}>
          {!signedIn ? <Button title="Sign in" onPress={() => router.replace("/account")} /> : null}
          <Button title="Add by hand instead" variant={signedIn ? "secondary" : "text"} onPress={byHand} />
        </View>
      </SheetFrame>
    );
  }

  if (draft.status === "failed") {
    return (
      <SheetFrame title="Your note" onClose={onClose}>
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <ErrorText text={draft.error ?? "Couldn't read that note."} />
          <View style={styles.block}>
            <Label text="Your note" />
            <FormInput value={text} onChangeText={setText} multiline maxLength={2000} accessibilityLabel="Your note" />
          </View>
        </ScrollView>
        <View style={styles.footer}>
          <Button
            title="Try again"
            disabled={!text.trim()}
            onPress={() => {
              retryDraft(store, id, text);
              void readVoiceNotes();
            }}
          />
          <Button title="Add by hand instead" variant="text" onPress={byHand} />
        </View>
      </SheetFrame>
    );
  }

  const approve = () => {
    const result = approveCards(store, id, today);
    setProblems(result.problems);
    const left = Object.keys(result.problems).length;
    if (result.saved.length) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
      const what = result.saved.length === 1 ? "1 entry" : `${result.saved.length} entries`;
      showToast(left ? `${what} added. ${left} still ${left === 1 ? "needs" : "need"} a look.` : `${what} added`);
    }
  };
  const count = draft.cards.length;
  return (
    <SheetFrame title={count === 1 ? "1 entry found" : `${count} entries found`} onClose={onClose}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Txt muted numberOfLines={3} ellipsizeMode="tail" style={styles.quote}>
          “{draft.transcript}”
        </Txt>
        {draft.cards.map((card) => (
          <CardView key={card.key} draftId={id} card={card} today={today} problem={problems[card.key]} />
        ))}
        {draft.unparsed.length ? (
          <View style={[styles.note, { backgroundColor: colors.surfaceMuted }]}>
            <Txt variant="bodyStrong">Not added</Txt>
            <Txt muted>{draft.unparsed.join(", ")}. Add these by hand if you need them.</Txt>
          </View>
        ) : null}
      </ScrollView>
      <View style={styles.footer}>
        <Button title={`Approve all · ${cardsTotal(draft.cards)}`} onPress={approve} />
      </View>
    </SheetFrame>
  );
}

// ---- a card ---------------------------------------------------------------------------------

function cardNotes(card: VoiceCard): string[] {
  const notes: string[] = [];
  if (card.flags.includes("possible_duplicate")) notes.push("You added one like this in the last 2 days.");
  if (card.flags.includes("date_adjusted")) notes.push("The date was unclear, so it's set to today.");
  if (card.confidence < 0.6) notes.push("Not sure about this one. Check it.");
  return notes;
}

function CardView({ draftId, card, today, problem }: { draftId: string; card: VoiceCard; today: string; problem?: string }) {
  const { colors } = useTheme();
  const [editing, setEditing] = useState(false);
  const category = card.categoryId ? store.categories({ includeInactive: true }).find((c) => c.id === card.categoryId) : undefined;
  const blocker = problem ?? cardProblem(card);
  const amount = parseAmountInput(card.amount);
  const meta = [
    card.type === "EXPENSE" ? (category?.name ?? "No category") : card.type === "INCOME" ? "Income" : "Refund",
    card.paymentMethod && card.type === "EXPENSE" ? METHOD_NAME[card.paymentMethod] : null,
    dayLabel(card.occurredOn, today),
  ].filter(Boolean);

  if (editing) {
    const done = (next: VoiceCard) => {
      updateCard(store, draftId, next);
      setEditing(false);
    };
    return <CardEditor card={card} today={today} onDone={done} onCancel={() => setEditing(false)} />;
  }
  return (
    <View style={[styles.card, { backgroundColor: colors.surface, borderColor: blocker ? colors.danger : colors.border }]}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${card.description}, ${amount === null ? "no amount" : formatInr(amount)}, ${meta.join(", ")}`}
        accessibilityHint="Edit this entry"
        onPress={() => setEditing(true)}
        style={styles.cardMain}
      >
        {category ? <IconBadge icon={category.icon} color={category.color} category size="sm" /> : <TypeTile type={card.type} />}
        <View style={styles.fill}>
          <Txt variant="bodyStrong" numberOfLines={1}>
            {card.description}
          </Txt>
          <Txt variant="caption" muted numberOfLines={1}>
            {meta.join(" · ")}
          </Txt>
        </View>
        <Txt variant="bodyStrong" numeric>
          {amount === null ? "—" : formatInr(amount)}
        </Txt>
      </Pressable>
      {blocker ? <ErrorText text={blocker} /> : null}
      {cardNotes(card).map((n) => (
        <Txt key={n} variant="caption" muted>
          {n}
        </Txt>
      ))}
      <View style={styles.cardActions}>
        <IconButton label={`Edit ${card.description}`} onPress={() => setEditing(true)} icon={<EditIcon size={iconSize.sm} color={colors.text} />} />
        <IconButton
          label={`Remove ${card.description}`}
          onPress={() => removeCard(store, draftId, card.key)}
          icon={<BinIcon size={iconSize.sm} color={colors.danger} />}
        />
      </View>
    </View>
  );
}

/** Edit in place: amount, name, category, method and date. Same fields as quick add. */
function CardEditor({ card, today, onDone, onCancel }: { card: VoiceCard; today: string; onDone: (card: VoiceCard) => void; onCancel: () => void }) {
  const { colors } = useTheme();
  const [next, setNext] = useState(card);
  const set = (patch: Partial<VoiceCard>) => setNext((c) => ({ ...c, ...patch }));
  const categories = categoryOptions(store, next.categoryId);
  const category = categories.find((c) => c.id === next.categoryId);
  const amountError = parseAmountInput(next.amount) === null ? "Enter an amount like 450" : undefined;
  return (
    <View style={[styles.card, styles.editor, { backgroundColor: colors.surface, borderColor: colors.primary }]}>
      <View style={styles.block}>
        <Label text="Amount" />
        <FormInput
          size="md"
          value={next.amount}
          onChangeText={(amount) => set({ amount })}
          keyboardType="decimal-pad"
          error={amountError}
          accessibilityLabel="Amount in rupees"
        />
      </View>
      <View style={styles.block}>
        <Label text="Name" />
        <FormInput size="md" value={next.description} onChangeText={(description) => set({ description })} maxLength={200} accessibilityLabel="Name" />
      </View>
      {next.type === "EXPENSE" ? (
        <>
          <View style={styles.block}>
            <Label text="Category" />
            <Picker
              label="Category"
              value={next.categoryId ?? ""}
              options={categories.map((c) => ({ value: c.id, label: c.name, icon: <IconBadge icon={c.icon} color={c.color} category size="xs" /> }))}
              onValueChange={(categoryId) => set({ categoryId })}
              renderTrigger={(open) => (
                <SelectBox
                  onPress={open}
                  accessibilityLabel={`Category: ${category?.name ?? "not chosen"}`}
                  left={category ? <IconBadge icon={category.icon} color={category.color} category size="xs" /> : undefined}
                  text={category?.name ?? "Choose a category"}
                  placeholder={!category}
                  error={!category}
                />
              )}
            />
          </View>
          <View style={styles.block}>
            <Label text="Paid with" />
            <Segmented
              label="Paid with"
              options={METHODS}
              value={next.paymentMethod ?? "UPI"}
              onChange={(paymentMethod) => set({ paymentMethod, accountId: null })}
            />
          </View>
        </>
      ) : null}
      <View style={styles.block}>
        <Label text="Date" />
        <DateField value={next.occurredOn} today={today} onChange={(occurredOn) => set({ occurredOn })} />
      </View>
      <View style={styles.editorActions}>
        <Button title="Cancel" variant="text" fullWidth={false} onPress={onCancel} />
        <Button title="Done" fullWidth={false} disabled={Boolean(amountError)} onPress={() => onDone(next)} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  body: { padding: space.xl, gap: space.lg },
  block: { gap: space.sm },
  footer: { paddingHorizontal: space.xl, paddingTop: space.md, paddingBottom: space.md, gap: space.sm },
  listen: { flex: 1, alignItems: "center", justifyContent: "center", paddingHorizontal: space.xl, gap: space.lg },
  liveText: { minHeight: 48 },
  quote: { fontStyle: "italic", alignSelf: "stretch" },
  micBox: { width: 160, height: 160, alignItems: "center", justifyContent: "center" },
  ring: { position: "absolute", width: 160, height: 160, borderRadius: 80 },
  mic: { width: 96, height: 96, borderRadius: 48, alignItems: "center", justifyContent: "center" },
  card: { borderWidth: 1, borderRadius: radius.lg, padding: space.md, gap: space.xs },
  cardMain: { flexDirection: "row", alignItems: "center", gap: space.md, minHeight: 48 },
  cardActions: { flexDirection: "row", justifyContent: "flex-end", gap: space.xs },
  editor: { padding: space.lg, gap: space.md },
  editorActions: { flexDirection: "row", justifyContent: "flex-end", gap: space.sm },
  note: { borderRadius: radius.lg, padding: space.md, gap: space.xs },
  center: { textAlign: "center" },
});
