import { toSeconds } from '../utils/timestamps.js';
import type { NightEvent } from '../api/validation.js';
import type { Scalar } from '../rules/ast.js';

/** Reads a dotted path ("customer.id"). Absent, null and non-scalar values are all null. */
export function field(event: NightEvent, path: string): Scalar {
  let v: unknown = event;
  for (const part of path.split('.')) {
    if (typeof v !== 'object' || v === null || Array.isArray(v) || !Object.hasOwn(v, part)) return null;
    v = (v as Record<string, unknown>)[part];
  }
  return typeof v === 'object' || v === undefined ? null : (v as Scalar);
}

export interface PastEvent { event: NightEvent; time: number }

/** Every valid, non-duplicate event of one night, in seq order, whatever its decision. */
export class EventHistory {
  private readonly bySeq = new Map<number, NightEvent>();
  readonly items: PastEvent[] = [];

  add(event: NightEvent): void {
    this.items.push({ event, time: toSeconds(event.ts)! });
    this.bySeq.set(event.seq, event);
  }

  get(seq: number): NightEvent | undefined { return this.bySeq.get(seq); }
}
