/**
 * Voice notes in direct Supabase mode: the text goes to the LLM function (EXPO_PUBLIC_LLM_URL,
 * e.g. on Vercel), which holds the OpenAI key, checks the sign-in and the daily quota, and
 * returns the model's raw answer. The checks the Python server ran happen here instead, against
 * this phone's own categories, payment defaults and recent entries. Same VoiceApi contract, so
 * the draft queue and review cards don't know which backend answered.
 *
 * Only the transcript text and your category names leave the phone. Never audio.
 */
import { and, desc, eq, gte, inArray, isNotNull, isNull, ne } from "drizzle-orm";
import { transactions } from "@/db/schema";
import { addDays } from "@/domain/dates";
import { DATE_WINDOW_DAYS, type EnrichContext, enrich, parseExtraction } from "@/domain/voice-enrich";
import type { Store } from "@/repositories";
import { ApiError, type ApiErrorKind, type VoiceApi } from "@/sync/api";

const TIMEOUT_MS = 25_000; // the function allows the model 15 s, plus one retry on a dropped connection

/** What the phone knows that the checks need. */
export function enrichContext(store: Store, today: string): EnrichContext {
  const t = transactions;
  const recent = store.db
    .select({ id: t.id, type: t.type, amountPaise: t.amountPaise, description: t.description, occurredOn: t.occurredOn, categoryId: t.categoryId })
    .from(t)
    .where(
      and(
        isNull(t.deletedAt),
        ne(t.status, "SKIPPED"),
        inArray(t.type, ["EXPENSE", "INCOME", "REFUND", "INVESTMENT"]),
        gte(t.occurredOn, addDays(today, -DATE_WINDOW_DAYS)),
      ),
    )
    .orderBy(desc(t.occurredOn), desc(t.createdAt))
    .limit(5000) // a year of entries, for duplicate checks when filling in old months
    .all();
  const last = store.db
    .select({ method: t.paymentMethod })
    .from(t)
    .where(and(isNull(t.deletedAt), eq(t.type, "EXPENSE"), isNotNull(t.paymentMethod)))
    .orderBy(desc(t.createdAt))
    .limit(1)
    .get();
  return {
    today,
    categories: store
      .categories()
      .filter((c) => c.kind === "EXPENSE" && c.isActive)
      .map((c) => ({ id: c.id, name: c.name })),
    investmentCategories: store
      .categories()
      .filter((c) => c.kind === "INVESTMENT" && c.isActive)
      .map((c) => ({ id: c.id, name: c.name })),
    defaults: store.paymentDefaults(),
    lastMethod: last?.method ?? null,
    recent,
  };
}

function kindOf(status: number): ApiErrorKind {
  if (status === 401) return "auth";
  if (status === 429) return "rate";
  return status >= 500 ? "server" : "client";
}

export function createDirectVoiceApi(store: Store, llmUrl: string, fetchImpl: typeof fetch = (...a) => fetch(...a)): VoiceApi {
  return {
    async extract(token, body) {
      if (!llmUrl) throw new ApiError("client", "no LLM function configured", 503, undefined, "VOICE_NOT_CONFIGURED");
      const ctx = enrichContext(store, body.today);
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
      let response: Response;
      try {
        response = await fetchImpl(llmUrl, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
          body: JSON.stringify({
            transcript: body.transcript,
            today: body.today,
            categories: [...ctx.categories, ...(ctx.investmentCategories ?? [])].map((c) => c.name),
          }),
          signal: controller.signal,
        });
      } catch (error) {
        throw new ApiError("network", error instanceof Error ? error.message : "network error");
      } finally {
        clearTimeout(timer);
      }
      const payload = (await response.json().catch(() => null)) as Record<string, unknown> | null;
      if (!response.ok) {
        const code = typeof payload?.code === "string" ? payload.code : undefined;
        const wait = typeof payload?.retry_after_seconds === "number" ? payload.retry_after_seconds * 1000 : undefined;
        throw new ApiError(kindOf(response.status), `LLM function error ${response.status}`, response.status, wait, code);
      }
      const extraction = parseExtraction(payload?.extraction);
      if (!extraction) throw new ApiError("server", "unusable model output", 502, undefined, "VOICE_BAD_OUTPUT");
      const { proposals, unparsed } = enrich(extraction, ctx);
      const remaining = typeof payload?.quota_remaining === "number" ? payload.quota_remaining : 0;
      return { proposals, unparsed_fragments: unparsed, quota_remaining: remaining };
    },
  };
}
