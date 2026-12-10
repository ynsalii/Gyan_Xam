/** Computes one feature for the current event: Rule Language §1.6. */
import type { NightEvent } from '../api/validation.js';
import type { Scalar } from '../rules/ast.js';
import { toSeconds } from '../utils/timestamps.js';
import { field, type EventHistory, type PastEvent } from './event-history.js';
import { KEY_PATH, type Feature, type Filter } from './feature-registry.js';

const FILTERS: Record<Filter, (e: NightEvent) => boolean> = {
  failed: (e) => field(e, 'success') === false,
  succeeded: (e) => field(e, 'success') === true,
  'amount>=10000': (e) => Number(field(e, 'amount') ?? 0) >= 10000,
  'amount<=100': (e) => Number(field(e, 'amount') ?? Infinity) <= 100,
  new_payee: (e) => field(e, 'counterparty.first_seen') === null,
};

export function computeFeature(f: Feature, current: NightEvent, history: EventHistory): Scalar {
  const keyPath = KEY_PATH[f.key];
  const key = field(current, keyPath);
  if (key === null) return null; // the current event has no such key: missing
  const now = toSeconds(current.ts)!;

  const qualifies = ({ event, time }: PastEvent): boolean =>
    f.types.includes(event.type)
    && field(event, keyPath) === key
    && (!f.filter || FILTERS[f.filter](event))
    && (f.window === undefined || (time >= now - f.window * 60 && time <= now));

  if (f.agg === 'minutes_since' || f.agg === 'latest') {
    const last = history.items.findLast(qualifies);
    if (!last) return null;
    return f.agg === 'latest' ? field(last.event, f.field!) : Math.floor((now - last.time) / 60);
  }

  const candidates = f.includesCurrent ? [...history.items, { event: current, time: now }] : history.items;
  const events = candidates.filter(qualifies).map((p) => p.event);
  if (f.agg === 'count') return events.length;
  if (f.agg === 'distinct') {
    return new Set(events.map((e) => field(e, f.field!)).filter((v) => v !== null)).size;
  }
  const amounts = events.map((e) => field(e, 'amount')).filter((a) => typeof a === 'number');
  if (f.agg === 'sum') return amounts.reduce((a, b) => a + b, 0);
  return amounts.length > 0 ? amounts.reduce((a, b) => Math.max(a, b)) : null;
}
