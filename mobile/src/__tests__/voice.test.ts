/** Task 13 on the phone: the offline voice-draft queue, review cards and approval. */
import { randomBytes } from "node:crypto";
import path from "node:path";
import BetterSqlite3 from "better-sqlite3";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/better-sqlite3";
import { migrate } from "drizzle-orm/better-sqlite3/migrator";
import * as schema from "@/db/schema";
import { addDays, localDate } from "@/domain/dates";
import { uuid7 } from "@/domain/ids";
import { goTo, loadDraft, saveAccounts, saveCategories } from "@/features/onboarding-logic";
import {
  approveCards,
  cardProblem,
  cardsTotal,
  draftCounts,
  openDrafts,
  processVoiceDrafts,
  queueVoiceDraft,
  removeCard,
  retryDraft,
  updateCard,
  type VoiceCard,
  voiceDraft,
} from "@/features/voice";
import { type Database, Store } from "@/repositories";
import { ApiError, type Proposal, type VoiceApi, type VoiceExtractIn, type VoiceResult } from "@/sync/api";

const NOW = new Date();
const TODAY = localDate(NOW);

function onboarded() {
  const sqlite = new BetterSqlite3(":memory:");
  sqlite.pragma("foreign_keys = ON");
  const db = drizzle(sqlite, { schema });
  migrate(db, { migrationsFolder: path.join(__dirname, "../db/migrations") });
  let ms = NOW.getTime();
  const store = new Store(db as unknown as Database, {
    now: () => new Date((ms += 1000)).toISOString(),
    newId: () => uuid7((n) => randomBytes(n), ms),
  });
  saveCategories(store, saveAccounts(store, goTo(store, loadDraft(store), 1), TODAY));
  return store;
}

const category = (store: Store, name: string) => store.categories().find((c) => c.name === name)!;
const cardAt = (store: Store, id: string, i: number): VoiceCard => voiceDraft(store, id)!.cards[i]!;

function proposal(p: Partial<Proposal>): Proposal {
  return {
    type: "EXPENSE",
    amount_paise: 45_000,
    description: "Lunch",
    category_id: null,
    category_name: null,
    payment_method: "UPI",
    account_id: null,
    occurred_on: TODAY,
    confidence: 0.9,
    flags: [],
    ...p,
  };
}

/** A server that is unreachable until `online` is set, then answers with `answer`. */
function fakeServer(answer: (body: VoiceExtractIn) => VoiceResult) {
  const calls: VoiceExtractIn[] = [];
  const server = {
    online: false,
    calls,
    api: {
      async extract(_token: string, body: VoiceExtractIn) {
        calls.push(body);
        if (!server.online) throw new ApiError("network", "offline");
        return answer(body);
      },
    } satisfies VoiceApi,
  };
  return server;
}

const deps = (api: VoiceApi) => ({ api, token: async () => "token", timezone: "Asia/Kolkata", today: TODAY });

describe("the offline queue", () => {
  test("a draft is queued offline, then read when the connection returns", async () => {
    const store = onboarded();
    const food = category(store, "Food");
    const transport = category(store, "Transport");
    const server = fakeServer(() => ({
      proposals: [
        proposal({ category_id: food.id, category_name: "Food", flags: ["method_inferred"] }),
        proposal({ amount_paise: 20_000, description: "Auto", category_id: transport.id, category_name: "Transport" }),
      ],
      unparsed_fragments: [],
      quota_remaining: 49,
    }));

    const id = queueVoiceDraft(store, "  I spent 450 on lunch and 200 on auto today ", NOW);
    expect(await processVoiceDrafts(store, deps(server.api))).toEqual({ read: 0, stopped: "offline" });
    expect(voiceDraft(store, id)).toMatchObject({ status: "queued", error: "Saved. It will be read when you're online." });
    expect(draftCounts(store)).toEqual({ waiting: 1, ready: 0 });

    server.online = true;
    expect(await processVoiceDrafts(store, deps(server.api))).toEqual({ read: 1 });
    expect(server.calls.at(-1)).toEqual({
      transcript: "I spent 450 on lunch and 200 on auto today",
      today: TODAY,
      timezone: "Asia/Kolkata",
    });
    const draft = voiceDraft(store, id)!;
    expect(draft.status).toBe("ready");
    expect(draft.cards.map((c) => [c.amount, c.categoryId, c.paymentMethod, c.occurredOn])).toEqual([
      ["450", food.id, "UPI", TODAY],
      ["200", transport.id, "UPI", TODAY],
    ]);
    expect(draftCounts(store)).toEqual({ waiting: 0, ready: 1 });

    // Approve all: both saved as VOICE entries, the draft closes, and they go to the outbox.
    const { saved, problems } = approveCards(store, id, TODAY);
    expect(problems).toEqual({});
    expect(saved.map((t) => [t.type, t.amountPaise, t.categoryId, t.paymentMethod, t.source, t.fromAccountId])).toEqual([
      ["EXPENSE", 45_000, food.id, "UPI", "VOICE", store.paymentDefaults().UPI],
      ["EXPENSE", 20_000, transport.id, "UPI", "VOICE", store.paymentDefaults().UPI],
    ]);
    expect(voiceDraft(store, id)!.status).toBe("done");
    expect(openDrafts(store)).toEqual([]);
    expect(store.outbox().filter((o) => o.entity === "transaction")).toHaveLength(2);
  });

  test("notes are read oldest first; a note spoken days ago uses that day as today", async () => {
    const store = onboarded();
    const server = fakeServer(() => ({ proposals: [proposal({})], unparsed_fragments: [], quota_remaining: 1 }));
    server.online = true;
    const old = queueVoiceDraft(store, "lunch 450", new Date(NOW.getTime() - 3 * 86_400_000));
    const ancient = queueVoiceDraft(store, "lunch 100", new Date(NOW.getTime() - 30 * 86_400_000));
    queueVoiceDraft(store, "lunch 200", NOW);
    await processVoiceDrafts(store, deps(server.api));
    expect(server.calls.map((c) => [c.transcript, c.today])).toEqual([
      ["lunch 100", addDays(TODAY, -7)], // the oldest day the server accepts
      ["lunch 450", addDays(TODAY, -3)],
      ["lunch 200", TODAY],
    ]);
    expect([voiceDraft(store, old)!.status, voiceDraft(store, ancient)!.status]).toEqual(["ready", "ready"]);
  });

  test("quota and outages keep the note queued and stop; bad output fails just that note", async () => {
    const store = onboarded();
    let error: ApiError | null = new ApiError("rate", "quota", 429, 3_600_000, "VOICE_QUOTA_EXCEEDED");
    const api: VoiceApi = {
      async extract() {
        if (error) throw error;
        return { proposals: [proposal({})], unparsed_fragments: [], quota_remaining: 1 };
      },
    };
    const a = queueVoiceDraft(store, "first", new Date(NOW.getTime() - 2000));
    const b = queueVoiceDraft(store, "second", NOW);
    expect(await processVoiceDrafts(store, deps(api))).toEqual({ read: 0, stopped: "quota" });
    expect([voiceDraft(store, a)!.status, voiceDraft(store, b)!.status]).toEqual(["queued", "queued"]);

    error = new ApiError("server", "busy", 503, undefined, "VOICE_UNAVAILABLE");
    expect(await processVoiceDrafts(store, deps(api))).toEqual({ read: 0, stopped: "unavailable" });

    error = new ApiError("server", "bad", 502, undefined, "VOICE_BAD_OUTPUT");
    expect(await processVoiceDrafts(store, deps(api))).toEqual({ read: 0 });
    expect(voiceDraft(store, a)).toMatchObject({ status: "failed", error: expect.stringContaining("Edit the text") });

    // Fixing the text sends it again.
    error = null;
    retryDraft(store, a, "first, but clearer");
    expect(await processVoiceDrafts(store, deps(api))).toEqual({ read: 1 });
    expect(voiceDraft(store, a)!.status).toBe("ready");
  });

  test("signed out: nothing is sent", async () => {
    const store = onboarded();
    const server = fakeServer(() => ({ proposals: [], unparsed_fragments: [], quota_remaining: 0 }));
    queueVoiceDraft(store, "lunch 450", NOW);
    const result = await processVoiceDrafts(store, { ...deps(server.api), token: async () => null });
    expect(result).toEqual({ read: 0, stopped: "signed-out" });
    expect(server.calls).toEqual([]);
  });

  test("an app killed mid-read puts the note back in the queue", async () => {
    const store = onboarded();
    const id = queueVoiceDraft(store, "lunch 450", NOW);
    store.db.update(schema.voiceDrafts).set({ status: "extracting" }).where(eq(schema.voiceDrafts.id, id)).run();
    const server = fakeServer(() => ({ proposals: [proposal({})], unparsed_fragments: [], quota_remaining: 1 }));
    server.online = true;
    await processVoiceDrafts(store, deps(server.api));
    expect(voiceDraft(store, id)!.status).toBe("ready");
  });
});

describe("review cards", () => {
  async function readyDraft(store: Store, proposals: Proposal[]) {
    const api: VoiceApi = { extract: async () => ({ proposals, unparsed_fragments: ["maid"], quota_remaining: 1 }) };
    const id = queueVoiceDraft(store, "note", NOW);
    await processVoiceDrafts(store, deps(api));
    return id;
  }

  test("ids this phone doesn't have fall back to names, else the card asks", async () => {
    const store = onboarded();
    const id = await readyDraft(store, [
      proposal({ category_id: "00000000-0000-0000-0000-000000000000", category_name: "transport" }),
      proposal({ category_id: null, category_name: null, flags: ["needs_category"] }),
      proposal({ type: "REFUND", refund_of_transaction_id: "00000000-0000-0000-0000-000000000001" }),
    ]);
    const [byName, none, refund] = [0, 1, 2].map((i) => cardAt(store, id, i)) as [VoiceCard, VoiceCard, VoiceCard];
    expect(byName.categoryId).toBe(category(store, "Transport").id);
    expect(cardProblem(none)).toBe("Pick a category");
    expect(refund.flags).toContain("needs_refund_target");
    expect(voiceDraft(store, id)!.unparsed).toEqual(["maid"]);
  });

  test("approve saves the good cards and leaves the rest with a reason", async () => {
    const store = onboarded();
    const food = category(store, "Food");
    const id = await readyDraft(store, [
      proposal({ category_id: food.id }),
      proposal({ description: "Groceries", flags: ["needs_category"] }),
      proposal({ type: "INCOME", amount_paise: 5_000_000, description: "Salary", payment_method: null, account_id: store.paymentDefaults().UPI }),
    ]);
    const first = approveCards(store, id, TODAY);
    expect(first.saved.map((t) => [t.type, t.source])).toEqual([
      ["EXPENSE", "VOICE"],
      ["INCOME", "VOICE"],
    ]);
    expect(first.saved[1]!.toAccountId).toBe(store.paymentDefaults().UPI);
    const left = cardAt(store, id, 0);
    expect(first.problems).toEqual({ [left.key]: "Pick a category" });

    // Picking a category clears the flag; approving closes the draft.
    updateCard(store, id, { ...left, categoryId: food.id, amount: "1200" });
    expect(cardAt(store, id, 0).flags).toEqual([]);
    const second = approveCards(store, id, TODAY);
    expect(second.saved.map((t) => [t.amountPaise, t.description])).toEqual([[120_000, "Groceries"]]);
    expect(voiceDraft(store, id)!.status).toBe("done");
  });

  test("an invalid edit is reported, not saved", async () => {
    const store = onboarded();
    const id = await readyDraft(store, [proposal({ category_id: category(store, "Food").id })]);
    const card = cardAt(store, id, 0);
    updateCard(store, id, { ...card, occurredOn: addDays(TODAY, 1) });
    const result = approveCards(store, id, TODAY);
    expect(result.saved).toEqual([]);
    expect(result.problems[card.key]).toBe("Pick today or an earlier day");
  });

  test("a series saves one entry per chosen day; an investment goes from the bank into investments", async () => {
    const store = onboarded();
    store.save("account", { name: "Mutual Funds", type: "INVESTMENT" });
    const sip = store.save("category", { name: "Gold SIP", kind: "INVESTMENT" });
    const dates = [addDays(TODAY, -4), addDays(TODAY, -3), addDays(TODAY, -2), addDays(TODAY, -1)];
    const id = await readyDraft(store, [
      proposal({
        type: "INVESTMENT",
        amount_paise: 60_000,
        description: "Gold SIP",
        category_id: sip.id,
        payment_method: null,
        occurred_on: dates[0]!,
        dates,
        skipped_dates: [dates[1]!],
        repeat_label: "Every day",
      }),
    ]);
    const card = cardAt(store, id, 0);
    expect(cardsTotal([card])).toBe("₹1,800"); // 3 of the 4 days
    const { saved, problems } = approveCards(store, id, TODAY);
    expect(problems).toEqual({});
    expect(saved.map((t) => [t.type, t.occurredOn, t.amountPaise, t.categoryId, t.source])).toEqual([
      ["INVESTMENT", dates[0], 60_000, sip.id, "VOICE"],
      ["INVESTMENT", dates[2], 60_000, sip.id, "VOICE"],
      ["INVESTMENT", dates[3], 60_000, sip.id, "VOICE"],
    ]);
    const into = store.accounts().find((a) => a.type === "INVESTMENT")!;
    expect(saved.every((t) => t.toAccountId === into.id && t.fromAccountId === store.paymentDefaults().UPI)).toBe(true);
    expect(voiceDraft(store, id)!.status).toBe("done");
  });

  test("an investment with no investments account stays on the card with the reason", async () => {
    const store = onboarded();
    for (const a of store.accounts().filter((x) => x.type === "INVESTMENT")) store.remove("account", a.id);
    const id = await readyDraft(store, [proposal({ type: "INVESTMENT", description: "Gold SIP", payment_method: null })]);
    const result = approveCards(store, id, TODAY);
    expect(result.saved).toEqual([]);
    expect(Object.values(result.problems)[0]).toMatch(/investments account/);
  });

  test("removing the last card closes the draft", async () => {
    const store = onboarded();
    const id = await readyDraft(store, [proposal({})]);
    removeCard(store, id, cardAt(store, id, 0).key);
    expect(voiceDraft(store, id)!.status).toBe("done");
  });
});
