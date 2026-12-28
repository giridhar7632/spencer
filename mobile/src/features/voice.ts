/**
 * Voice entry on the phone. No React here, so all of it runs in Jest.
 *
 * A spoken note becomes a `voice_drafts` row (status queued) the moment you confirm the text,
 * online or not. `processVoiceDrafts` sends queued notes to POST /voice/extract when there is a
 * connection and a signed-in account, and stores the answer as review cards (status ready).
 * Approving saves each card through the normal save functions with source VOICE, so it syncs
 * like any other entry. Drafts never leave the phone except as that one request.
 */
import { asc, desc, eq, inArray, ne } from "drizzle-orm";
import { voiceDrafts } from "@/db/schema";
import type { Transaction, VoiceDraft } from "@/db/schema";
import { addDays, localDate } from "@/domain/dates";
import { type PaymentMethod, PAYMENT_METHODS } from "@/domain/inference";
import { amountInputText, formatInr, parseAmountInput } from "@/domain/money";
import { newEntryDraft, saveEntry } from "@/features/entries";
import { lastPaymentMethod, saveExpense } from "@/features/expenses";
import type { Store } from "@/repositories";
import { ApiError, type Proposal, type VoiceApi, type VoiceFlagName } from "@/sync/api";

export type VoiceFlag = VoiceFlagName;
export type CardType = Proposal["type"];

/** One proposal as the review screen edits it. */
export interface VoiceCard {
  key: string;
  type: CardType;
  /** Keypad text, e.g. "450". */
  amount: string;
  description: string;
  categoryId: string | null;
  /** Expenses and refunds. */
  paymentMethod: PaymentMethod | null;
  /** An account other than the method's default (expenses), or where income lands. */
  accountId: string | null;
  occurredOn: string;
  refundOfId: string | null;
  duplicateOf: string | null;
  flags: VoiceFlag[];
  confidence: number;
  /** A series: every day this card is for (occurredOn is the first). null = one entry. */
  dates: string[] | null;
  /** Days of a series left out: already recorded, or untapped by you. */
  skipDates: string[];
  /** "Every day · 1 Dec to 25 Dec, except 20 Dec" */
  repeatLabel: string | null;
}

/** Days of a series that will be saved. */
export function cardDays(card: VoiceCard): string[] {
  return card.dates ? card.dates.filter((d) => !card.skipDates.includes(d)) : [card.occurredOn];
}

export interface DraftContent {
  cards: VoiceCard[];
  unparsed: string[];
}

export type DraftView = Omit<VoiceDraft, "proposals"> & DraftContent;

/** How far back the server accepts the day a note was spoken. */
const MAX_DRAFT_AGE_DAYS = 7;

// ---- the queue -------------------------------------------------------------------------------

/** Save the confirmed text. Returns the draft id. Works offline. */
export function queueVoiceDraft(store: Store, transcript: string, now: Date = new Date()): string {
  const id = store.newId();
  store.db
    .insert(voiceDrafts)
    .values({ id, transcript: transcript.trim(), status: "queued", createdAt: now.toISOString() })
    .run();
  return id;
}

function parse(row: VoiceDraft): DraftView {
  const content: DraftContent = row.proposals ? JSON.parse(row.proposals) : { cards: [], unparsed: [] };
  // Drafts saved before series existed have no series fields.
  content.cards = content.cards.map((c) => ({ ...c, dates: c.dates ?? null, skipDates: c.skipDates ?? [], repeatLabel: c.repeatLabel ?? null }));
  const { proposals: _, ...rest } = row;
  return { ...rest, ...content };
}

/** Drafts still to be read or reviewed, newest first. */
export function openDrafts(store: Store): DraftView[] {
  return store.db
    .select()
    .from(voiceDrafts)
    .where(ne(voiceDrafts.status, "done"))
    .orderBy(desc(voiceDrafts.createdAt))
    .all()
    .map(parse);
}

export function voiceDraft(store: Store, id: string): DraftView | null {
  const row = store.db.select().from(voiceDrafts).where(eq(voiceDrafts.id, id)).get();
  return row ? parse(row) : null;
}

function patch(store: Store, id: string, values: Partial<VoiceDraft>): void {
  store.db.update(voiceDrafts).set(values).where(eq(voiceDrafts.id, id)).run();
}

export function discardDraft(store: Store, id: string): void {
  store.db.delete(voiceDrafts).where(eq(voiceDrafts.id, id)).run();
}

/** Send a failed (or edited) note again. */
export function retryDraft(store: Store, id: string, transcript: string): void {
  patch(store, id, { transcript: transcript.trim(), status: "queued", error: null, proposals: null });
}

export interface VoiceDeps {
  api: VoiceApi;
  token: () => Promise<string | null>;
  timezone: string;
  today?: string;
}

export type ProcessResult = { read: number; stopped?: "signed-out" | "offline" | "quota" | "unavailable" };

let processing: Promise<ProcessResult> | null = null;

/**
 * Reads every queued note, oldest first. Stops at the first error that would also hit the next
 * note (no connection, outage, quota, sign-in), leaving it queued for the next trigger.
 * Concurrent calls share one run.
 */
export function processVoiceDrafts(store: Store, deps: VoiceDeps): Promise<ProcessResult> {
  processing ??= run(store, deps).finally(() => {
    processing = null;
  });
  return processing;
}

async function run(store: Store, deps: VoiceDeps): Promise<ProcessResult> {
  // A read the app was killed during goes back in the queue.
  store.db.update(voiceDrafts).set({ status: "queued" }).where(eq(voiceDrafts.status, "extracting")).run();
  const queued = store.db
    .select()
    .from(voiceDrafts)
    .where(eq(voiceDrafts.status, "queued"))
    .orderBy(asc(voiceDrafts.createdAt))
    .all();
  if (!queued.length) return { read: 0 };
  const token = await deps.token();
  if (!token) return { read: 0, stopped: "signed-out" };
  const today = deps.today ?? localDate();
  let read = 0;
  for (const draft of queued) {
    patch(store, draft.id, { status: "extracting" });
    // "Today" in the note means the day it was spoken (bounded by what the server accepts).
    const spoken = localDate(new Date(draft.createdAt));
    const day = spoken < addDays(today, -MAX_DRAFT_AGE_DAYS) ? addDays(today, -MAX_DRAFT_AGE_DAYS) : spoken > today ? today : spoken;
    try {
      const out = await deps.api.extract(token, { transcript: draft.transcript, today: day, timezone: deps.timezone });
      const content: DraftContent = { cards: cardsFrom(store, out.proposals, draft.id), unparsed: out.unparsed_fragments };
      const empty = !content.cards.length;
      patch(store, draft.id, {
        status: empty ? "failed" : "ready",
        proposals: JSON.stringify(content),
        error: empty ? "No amounts found in that note. Edit the text and try again, or add it by hand." : null,
      });
      read += 1;
    } catch (error) {
      const outcome = classify(error);
      patch(store, draft.id, { status: outcome.status, error: outcome.message });
      if (outcome.stop) return { read, stopped: outcome.stop };
    }
  }
  return { read };
}

function classify(error: unknown): { status: "queued" | "failed"; message: string; stop?: ProcessResult["stopped"] } {
  if (!(error instanceof ApiError)) {
    return { status: "failed", message: "Something went wrong reading this note. Try again." };
  }
  if (error.code === "VOICE_QUOTA_EXCEEDED") {
    return { status: "queued", message: "You've used today's voice notes. This one will be read tomorrow.", stop: "quota" };
  }
  if (error.code === "VOICE_BAD_OUTPUT") {
    return { status: "failed", message: "Couldn't make sense of that note. Edit the text and try again, or add it by hand." };
  }
  if (error.code === "VOICE_NOT_CONFIGURED") {
    return { status: "failed", message: "Voice entry isn't switched on for your account yet. Add it by hand for now." };
  }
  if (error.kind === "network") {
    return { status: "queued", message: "Saved. It will be read when you're online.", stop: "offline" };
  }
  if (error.kind === "auth") {
    return { status: "queued", message: "Sign in again to read this note.", stop: "signed-out" };
  }
  if (error.retryable) {
    return { status: "queued", message: "Spencer's server is busy. It will try again shortly.", stop: "unavailable" };
  }
  return { status: "failed", message: "This note couldn't be sent. Edit the text and try again." };
}

// ---- proposals -> cards ----------------------------------------------------------------------

/** Server ids are trusted only if this phone has the same record; otherwise the card asks. */
export function cardsFrom(store: Store, proposals: readonly Proposal[], seed: string): VoiceCard[] {
  const categories = store.categories().filter((c) => c.kind === "EXPENSE");
  const investmentCategories = store.categories().filter((c) => c.kind === "INVESTMENT");
  const accounts = store.accounts().filter((a) => !a.isArchived);
  const defaults = store.paymentDefaults();
  return proposals.map((p, i) => {
    const flags = new Set<VoiceFlag>(p.flags ?? []);
    const pool = p.type === "INVESTMENT" ? investmentCategories : categories;
    const category =
      pool.find((c) => c.id === p.category_id) ??
      (p.category_name ? pool.find((c) => c.name.toLowerCase() === p.category_name!.toLowerCase()) : undefined) ??
      (p.type === "INVESTMENT" ? investmentCategories[0] : undefined);
    if (p.type === "EXPENSE" && !category) flags.add("needs_category");
    if (p.type === "INVESTMENT") flags.delete("needs_category");
    const method = p.payment_method && PAYMENT_METHODS.includes(p.payment_method) ? p.payment_method : null;
    const account = accounts.find((a) => a.id === p.account_id) ?? null;
    let accountId: string | null = null;
    if (p.type === "INCOME" || p.type === "INVESTMENT") accountId = null;
    else if (account && method && defaults[method] !== account.id) accountId = account.id;
    let refundOfId: string | null = null;
    if (p.type === "REFUND") {
      const original = p.refund_of_transaction_id ? store.transaction(p.refund_of_transaction_id) : undefined;
      if (original && !original.deletedAt && original.type === "EXPENSE") {
        refundOfId = original.id;
        flags.delete("needs_refund_target");
      } else flags.add("needs_refund_target");
    }
    return {
      key: `${seed}:${i}`,
      type: p.type,
      amount: amountInputText(p.amount_paise),
      description: p.description,
      categoryId: p.type === "INCOME" ? null : (category?.id ?? null),
      paymentMethod: p.type === "INCOME" || p.type === "INVESTMENT" ? null : (method ?? lastPaymentMethod(store)),
      accountId,
      occurredOn: p.occurred_on,
      refundOfId,
      duplicateOf: p.duplicate_of ?? null,
      flags: [...flags],
      confidence: p.confidence,
      dates: p.dates?.length ? p.dates : null,
      skipDates: p.skipped_dates ?? [],
      repeatLabel: p.repeat_label ?? null,
    };
  });
}

// ---- review ----------------------------------------------------------------------------------

function setCards(store: Store, draft: DraftView, cards: VoiceCard[]): void {
  const content: DraftContent = { cards, unparsed: draft.unparsed };
  patch(store, draft.id, { proposals: JSON.stringify(content), status: cards.length ? draft.status : "done" });
}

/** Replace one card after an edit. Fixing what a flag pointed at clears the flag. */
export function updateCard(store: Store, draftId: string, card: VoiceCard): void {
  const draft = voiceDraft(store, draftId);
  if (!draft) return;
  const flags = card.flags.filter((f) => !(f === "needs_category" && card.categoryId) && !(f === "needs_refund_target" && card.refundOfId));
  setCards(store, draft, draft.cards.map((c) => (c.key === card.key ? { ...card, flags } : c)));
}

/** Remove one card. Removing the last one closes the draft. */
export function removeCard(store: Store, draftId: string, key: string): void {
  const draft = voiceDraft(store, draftId);
  if (draft) setCards(store, draft, draft.cards.filter((c) => c.key !== key));
}

/** Why a card can't be saved yet, or null. Same rules as the save functions, checked up front. */
// (An investment with no investments account is reported when saving.)
export function cardProblem(card: VoiceCard): string | null {
  if (card.type === "EXPENSE" && !card.categoryId) return "Pick a category";
  if (card.dates && !cardDays(card).length) return "Every day is left out. Tap a day to add it back, or remove this card.";
  if (card.type === "REFUND" && !card.refundOfId) return "Refunds need the expense they're for. Add this one from that expense.";
  return null;
}

/** Saves one entry for `day` (the card's date, or one day of a series). */
function saveCard(store: Store, card: VoiceCard, today: string, day: string = card.occurredOn): { ok: true; tx: Transaction } | { ok: false; message: string } {
  const problem = cardProblem(card);
  if (problem) return { ok: false, message: problem };
  card = { ...card, occurredOn: day };
  if (card.type === "INVESTMENT") {
    const base = newEntryDraft(store, "investment", today);
    if (!base.toAccountId) return { ok: false, message: "Add an investments account first (Accounts screen), then approve this." };
    const result = saveEntry(
      store,
      { ...base, amount: card.amount, occurredOn: day, description: card.description, categoryId: card.categoryId ?? base.categoryId },
      today,
      undefined,
      undefined,
      "VOICE",
    );
    return result.ok ? { ok: true, tx: result.transaction } : { ok: false, message: firstError(result.errors) };
  }
  if (card.type === "EXPENSE") {
    const result = saveExpense(
      store,
      {
        amount: card.amount,
        categoryId: card.categoryId,
        paymentMethod: card.paymentMethod ?? lastPaymentMethod(store),
        occurredOn: card.occurredOn,
        accountId: card.accountId,
        description: card.description,
        notes: "",
        tripId: null,
      },
      today,
      undefined,
      "VOICE",
    );
    return result.ok ? { ok: true, tx: result.transaction } : { ok: false, message: firstError(result.errors) };
  }
  const kind = card.type === "INCOME" ? "income" : "refund";
  const base = newEntryDraft(store, kind, today, { refundOfId: card.refundOfId ?? undefined });
  const draft = {
    ...base,
    amount: card.amount,
    occurredOn: card.occurredOn,
    description: card.description,
    toAccountId: kind === "income" ? (card.accountId ?? base.toAccountId) : base.toAccountId,
  };
  const result = saveEntry(store, draft, today, undefined, undefined, "VOICE");
  return result.ok ? { ok: true, tx: result.transaction } : { ok: false, message: firstError(result.errors) };
}

function firstError(errors: Partial<Record<string, string>>): string {
  return Object.values(errors).find(Boolean) ?? "Check this entry";
}

export interface ApproveResult {
  saved: Transaction[];
  /** Cards left on the draft, by key, with what stops them. */
  problems: Record<string, string>;
}

/**
 * Approve some cards (default: all). Each valid card is saved; the others stay on the draft with
 * the reason, so one bad card never blocks the rest. The draft closes when no cards are left.
 */
export function approveCards(store: Store, draftId: string, today: string, keys?: readonly string[]): ApproveResult {
  const draft = voiceDraft(store, draftId);
  if (!draft) return { saved: [], problems: {} };
  const chosen = new Set(keys ?? draft.cards.map((c) => c.key));
  const saved: Transaction[] = [];
  const problems: Record<string, string> = {};
  const left: VoiceCard[] = [];
  for (const card of draft.cards) {
    if (!chosen.has(card.key)) {
      left.push(card);
      continue;
    }
    // A series saves one entry per day. If a day fails, that day and the rest stay on the card.
    const days = cardDays(card);
    let failed: { at: number; message: string } | null = null;
    for (let i = 0; i < days.length; i++) {
      const result = saveCard(store, card, today, days[i]);
      if (result.ok) saved.push(result.tx);
      else {
        failed = { at: i, message: result.message };
        break;
      }
    }
    if (failed) {
      problems[card.key] = failed.message;
      const rest = days.slice(failed.at);
      left.push(card.dates ? { ...card, dates: rest, skipDates: [], occurredOn: rest[0]! } : card);
    }
  }
  setCards(store, draft, left);
  return { saved, problems };
}

/** The total of the cards, for the approve button. */
export function cardsTotal(cards: readonly VoiceCard[]): string {
  const paise = cards.reduce((sum, c) => sum + (parseAmountInput(c.amount) ?? 0) * cardDays(c).length, 0);
  return formatInr(paise);
}

/** Drafts waiting on the network or ready to review, for the home screen. */
export function draftCounts(store: Store): { waiting: number; ready: number } {
  const rows = store.db
    .select({ status: voiceDrafts.status })
    .from(voiceDrafts)
    .where(inArray(voiceDrafts.status, ["queued", "extracting", "ready", "failed"]))
    .all();
  return {
    waiting: rows.filter((r) => r.status === "queued" || r.status === "extracting").length,
    ready: rows.filter((r) => r.status === "ready" || r.status === "failed").length,
  };
}
