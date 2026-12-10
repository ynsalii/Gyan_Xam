/** Finds the night an event belongs to. Nights share nothing. */
import type { NightEvent } from '../api/validation.js';
import { Night } from '../banking/night.js';
import { errorReply, type Reply } from '../errors.js';
import { EventSequencer } from './event-sequencer.js';

interface Session { night: Night; sequencer: EventSequencer; lastUsed: number }

/** Idle nights are dropped after this long, so memory stays bounded for days. */
const IDLE_MS = 12 * 3600 * 1000;

export class SessionManager {
  private readonly sessions = new Map<string, Session>();

  /** `event` is validated; `payload` is the raw body it came from. */
  async submit(event: NightEvent, payload: object): Promise<Reply> {
    let session = this.sessions.get(event.session_id);
    if (!session) {
      if (event.type !== 'SESSION_START') return errorReply('UNKNOWN_SESSION');
      this.dropIdle();
      const night = new Night(event);
      const sequencer = new EventSequencer(event.config.gap_timeout_ms, (e) => night.process(e));
      session = { night, sequencer, lastUsed: 0 };
      this.sessions.set(event.session_id, session);
    }
    session.lastUsed = Date.now();
    if (!knowsAccounts(session.night, event)) return errorReply('UNKNOWN_ACCOUNT');
    return session.sequencer.submit(event, payload);
  }

  private dropIdle(): void {
    const cutoff = Date.now() - IDLE_MS;
    for (const [id, s] of this.sessions) if (s.lastUsed < cutoff) this.sessions.delete(id);
  }
}

function knowsAccounts({ ledger }: Night, event: NightEvent): boolean {
  if (!('account_id' in event)) return true;
  if (!ledger.has(event.account_id)) return false;
  return event.type !== 'TRANSFER' || event.rail !== 'INTERNAL' || ledger.has(event.counterparty.account_id);
}
