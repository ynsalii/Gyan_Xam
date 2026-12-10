/**
 * Puts the events of one night back in seq order, whatever order they arrive in.
 *
 * - The expected seq is processed at once, followed by everything buffered behind it.
 * - A later seq waits in the buffer. Its HTTP request stays open meanwhile.
 * - If the missing seq has not come gap_timeout_ms after a later one arrived, it is
 *   given up. Deadlines count from arrival, so several lost events do not add up
 *   and no request waits longer than one gap timeout.
 *
 * Node runs this code on one thread and nothing here awaits while it changes state,
 * so each step is atomic without locks, and sessions never block each other.
 */
import { isDeepStrictEqual } from 'node:util';
import type { NightEvent } from '../api/validation.js';
import { errorReply, type Reply } from '../errors.js';

interface Slot {
  content: object; // what was sent, to tell a duplicate from a mismatch
  reply: Promise<Reply>;
}
interface Waiting { event: NightEvent; arrivedAt: number; resolve: (r: Reply) => void }

/** The body without received_at: a repeated delivery may have been received at another time. */
function contentOf(payload: object): object {
  const { received_at: _ignored, ...content } = payload as Record<string, unknown>;
  return content;
}

export class EventSequencer {
  private nextSeq = 1;
  private readonly slots = new Map<number, Slot>();
  private readonly buffer = new Map<number, Waiting>();
  private timer: NodeJS.Timeout | undefined;

  constructor(
    private readonly gapTimeoutMs: number,
    private readonly process: (e: NightEvent) => Reply,
  ) {}

  submit(event: NightEvent, payload: object): Promise<Reply> {
    const content = contentOf(payload);
    const known = this.slots.get(event.seq);
    if (known) {
      // A duplicate shares the first delivery's reply, even while that one still waits.
      return isDeepStrictEqual(known.content, content)
        ? known.reply : Promise.resolve(errorReply('PAYLOAD_MISMATCH'));
    }
    if (event.seq < this.nextSeq) return Promise.resolve(errorReply('STALE_SEQ'));

    let resolve!: (r: Reply) => void;
    const reply = new Promise<Reply>((r) => { resolve = r; });
    this.slots.set(event.seq, { content, reply });
    this.buffer.set(event.seq, { event, arrivedAt: performance.now(), resolve });
    this.drain();
    return reply;
  }

  private drain(): void {
    for (let w = this.buffer.get(this.nextSeq); w; w = this.buffer.get(this.nextSeq)) {
      this.buffer.delete(this.nextSeq);
      this.nextSeq += 1;
      w.resolve(this.process(w.event));
    }
    this.scheduleGiveUp();
  }

  private scheduleGiveUp(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (this.buffer.size === 0) return;
    const oldest = Math.min(...[...this.buffer.values()].map((w) => w.arrivedAt));
    const delay = Math.max(0, Math.ceil(oldest + this.gapTimeoutMs - performance.now()));
    // setImmediate lets requests that already reached the socket be read first.
    this.timer = setTimeout(() => setImmediate(() => this.giveUp()), delay);
  }

  /** Skips the missing seqs in front of the first buffered event whose wait is over. */
  private giveUp(): void {
    const cutoff = performance.now() - this.gapTimeoutMs;
    const overdue = [...this.buffer.values()].some((w) => w.arrivedAt <= cutoff);
    if (overdue) this.nextSeq = Math.min(...this.buffer.keys());
    this.drain();
  }
}
