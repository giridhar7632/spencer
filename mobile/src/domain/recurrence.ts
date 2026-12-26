/**
 * Recurrence math. Mirrors backend/app/modules/recurring/schedule.py; both run the shared
 * fixtures in shared/fixtures/recurrence, so the phone and the server agree on every date and id.
 *
 * Monthly rules keep a day-of-month anchor and clamp it to the month: day 31 gives Jan 31,
 * Feb 28 (29 in a leap year), Mar 31. Dates come from the anchor, never from the previous date.
 * Occurrence ids are uuid5(NAMESPACE, "<rule id>:<YYYY-MM-DD>").
 */

/** Fixed forever: changing it would give existing occurrences new ids and duplicate them. */
export const OCCURRENCE_NAMESPACE = "ef5eacaf-edb0-567e-8134-aac55f73cf2e";
/** A rule left alone for years creates at most this many (the most recent ones). */
export const CATCH_UP_CAP = 400;

export interface Schedule {
  frequency: "DAILY" | "MONTHLY";
  startOn: string;
  dayOfMonth?: number | null;
  endOn?: string | null;
}

function parse(iso: string): [number, number, number] {
  return iso.split("-").map(Number) as [number, number, number];
}

function iso(y: number, m: number, d: number): string {
  return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function shift(isoDate: string, days: number): string {
  const [y, m, d] = parse(isoDate);
  const t = new Date(Date.UTC(y, m - 1, d + days));
  return iso(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate());
}

function monthly(y: number, m: number, anchor: number): string {
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return iso(y, m, Math.min(anchor, last));
}

function anchorOf(s: Schedule): number {
  const day = s.dayOfMonth;
  if (day == null || !Number.isInteger(day) || day < 1 || day > 31) {
    throw new RangeError("a monthly schedule needs dayOfMonth between 1 and 31");
  }
  return day;
}

/** The first occurrence strictly after `after`, never before startOn (may be past endOn). */
export function nextOccurrence(s: Schedule, after: string): string {
  const next = shift(after, 1);
  const floor = next > s.startOn ? next : s.startOn;
  if (s.frequency === "DAILY") return floor;
  const anchor = anchorOf(s);
  const [y, m] = parse(floor);
  const candidate = monthly(y, m, anchor);
  if (candidate >= floor) return candidate;
  return m === 12 ? monthly(y + 1, 1, anchor) : monthly(y, m + 1, anchor);
}

export function firstOnOrAfter(s: Schedule, on: string): string {
  return nextOccurrence(s, shift(on, -1));
}

/** Every occurrence in [from, to] within startOn/endOn, oldest first; more than `cap` keeps the latest. */
export function occurrences(s: Schedule, from: string, to: string, cap = CATCH_UP_CAP): string[] {
  const last = s.endOn && s.endOn < to ? s.endOn : to;
  const found: string[] = [];
  for (let day = firstOnOrAfter(s, from); day <= last; day = nextOccurrence(s, day)) found.push(day);
  return cap > 0 ? found.slice(-cap) : [];
}

// ---- uuid5 (RFC 9562) with a small SHA-1, so this stays synchronous and dependency-free ----

function sha1(bytes: Uint8Array): Uint8Array {
  const length = bytes.length;
  const blocks = ((length + 8) >> 6) + 1;
  const words = new Uint32Array(blocks * 16);
  for (let i = 0; i < length; i++) words[i >> 2]! |= bytes[i]! << (24 - (i % 4) * 8);
  words[length >> 2]! |= 0x80 << (24 - (length % 4) * 8);
  words[blocks * 16 - 1] = length * 8;
  let [h0, h1, h2, h3, h4] = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0];
  const w = new Uint32Array(80);
  const rotl = (x: number, n: number) => (x << n) | (x >>> (32 - n));
  for (let b = 0; b < blocks; b++) {
    for (let t = 0; t < 16; t++) w[t] = words[b * 16 + t]!;
    for (let t = 16; t < 80; t++) w[t] = rotl(w[t - 3]! ^ w[t - 8]! ^ w[t - 14]! ^ w[t - 16]!, 1);
    let [a, bb, c, d, e] = [h0, h1, h2, h3, h4];
    for (let t = 0; t < 80; t++) {
      const [f, k] =
        t < 20 ? [(bb & c) | (~bb & d), 0x5a827999] : t < 40 ? [bb ^ c ^ d, 0x6ed9eba1] : t < 60 ? [(bb & c) | (bb & d) | (c & d), 0x8f1bbcdc] : [bb ^ c ^ d, 0xca62c1d6];
      const temp = (rotl(a, 5) + f + e + k + w[t]!) >>> 0;
      e = d;
      d = c;
      c = rotl(bb, 30) >>> 0;
      bb = a;
      a = temp;
    }
    h0 = (h0 + a) >>> 0;
    h1 = (h1 + bb) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
  }
  const out = new Uint8Array(20);
  [h0, h1, h2, h3, h4].forEach((h, i) => {
    out[i * 4] = h >>> 24;
    out[i * 4 + 1] = (h >>> 16) & 255;
    out[i * 4 + 2] = (h >>> 8) & 255;
    out[i * 4 + 3] = h & 255;
  });
  return out;
}

function uuidBytes(uuid: string): number[] {
  const hex = uuid.replace(/-/g, "");
  return Array.from({ length: 16 }, (_, i) => parseInt(hex.slice(i * 2, i * 2 + 2), 16));
}

function ascii(text: string): number[] {
  // Rule ids and ISO dates are plain ASCII.
  return Array.from(text, (c) => c.charCodeAt(0));
}

export function uuid5(namespace: string, name: string): string {
  const hash = sha1(Uint8Array.from([...uuidBytes(namespace), ...ascii(name)]));
  hash[6] = (hash[6]! & 0x0f) | 0x50;
  hash[8] = (hash[8]! & 0x3f) | 0x80;
  const h = Array.from(hash.slice(0, 16), (b) => b.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function occurrenceId(ruleId: string, on: string): string {
  return uuid5(OCCURRENCE_NAMESPACE, `${ruleId.toLowerCase()}:${on}`);
}
