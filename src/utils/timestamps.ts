/**
 * Time helpers. Every timestamp in the contest is YYYY-MM-DDTHH:MM:SS+06:00,
 * so the Dhaka date and hour can be read straight from the text.
 */
const TS = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$/;
const DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Days since 1970-01-01 for a calendar date, or null if the date does not exist. */
export function dayNumber(date: string): number | null {
  const m = DATE.exec(date);
  if (!m) return null;
  const ms = Date.parse(`${date}T00:00:00Z`);
  // Re-printing catches dates such as 2026-02-30 that JavaScript would roll over.
  if (Number.isNaN(ms) || new Date(ms).toISOString().slice(0, 10) !== date) return null;
  return ms / 86_400_000;
}

/** Seconds on a common scale, or null if the timestamp is malformed. */
export function toSeconds(ts: string): number | null {
  const m = TS.exec(ts);
  if (!m) return null;
  const day = dayNumber(ts.slice(0, 10));
  const [h, min, s] = [Number(m[4]), Number(m[5]), Number(m[6])];
  if (day === null || h > 23 || min > 59 || s > 59) return null;
  return day * 86_400 + h * 3600 + min * 60 + s;
}

export const dhakaHour = (ts: string): number => Number(ts.slice(11, 13));
export const dhakaDate = (ts: string): string => ts.slice(0, 10);
/** One bucket per clock hour of one date: "2026-12-10T23". */
export const hourBucket = (ts: string): string => ts.slice(0, 13);
