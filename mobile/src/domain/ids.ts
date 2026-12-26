/** RFC 9562 UUIDv7: a 48-bit millisecond timestamp followed by random bits. Time-ordered, so
 * records created offline sort by creation time and the server's B-tree stays append-mostly. */

export type RandomBytes = (length: number) => Uint8Array;

const HEX = Array.from({ length: 256 }, (_, i) => i.toString(16).padStart(2, "0"));

export function uuid7(randomBytes: RandomBytes, nowMs: number = Date.now()): string {
  const bytes = randomBytes(16);
  if (bytes.length !== 16) throw new Error("randomBytes must return 16 bytes");
  let ms = Math.floor(nowMs);
  for (let i = 5; i >= 0; i--) {
    bytes[i] = ms % 256;
    ms = Math.floor(ms / 256);
  }
  bytes[6] = (bytes[6]! & 0x0f) | 0x70; // version 7
  bytes[8] = (bytes[8]! & 0x3f) | 0x80; // RFC variant
  const h = Array.from(bytes, (b) => HEX[b]!).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
