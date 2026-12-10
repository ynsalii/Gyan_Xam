import { buildApp } from '../src/app.js';

export const ACK = { decision: 'ACK', reason_codes: ['NONE'], matched_rules: [], actions: [] };
export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Timestamp `minutes` (and seconds) after 22:00 on 10 December, Dhaka time. */
export function at(minutes: number, seconds = 0): string {
  const d = new Date(Date.UTC(2026, 11, 10, 22, minutes, seconds));
  return `${d.toISOString().slice(0, 19)}+06:00`;
}
export const customer = (n: number, over: object = {}) => ({
  id: `C-${n}`, segment: 'SALARIED', age_band: '26-35', avg_monthly_out: 30000, home_geo: 'Rajshahi',
  account_age_days: 1460, last_active_days: 1, ...over,
});
export const rule = (id: string, text: string, priority = 10, enabled = true) => ({ id, priority, enabled, text });
export const ruleset = (rules: object[] = [], def: object = { decision: 'APPROVE', reason: 'NONE' }) =>
  ({ version: 'R', default: def, rules });

type Fields = Record<string, unknown>;
const FIELDS: Record<string, (n: number) => Fields> = {
  TRANSFER: (n) => ({
    customer: customer(n), account_id: `A-${n}`, amount: 1000, rail: 'NPSB', device_id: `D-${n}`, geo: 'Rajshahi',
    counterparty: { account_id: 'X-1', bank: 'Eastern Bank', name: 'Rakib', first_seen: '2026-01-01' }, memo: null,
  }),
  MFS_CASHOUT: (n) => ({ customer: customer(n), account_id: `A-${n}`, amount: 1000, agent_id: 'AG-1', geo: 'Rajshahi' }),
  CARD_TXN: (n) => ({
    customer: customer(n), account_id: `A-${n}`, amount: 1000, card_id: `K-${n}`, entry_mode: 'ONLINE',
    merchant: { id: 'M-1', category: 'GROCERY', country: 'BD' },
  }),
  BILL_PAY: (n) => ({ customer: customer(n), account_id: `A-${n}`, amount: 1000, biller_category: 'GAS' }),
  SALARY_CREDIT: (n) => ({ customer: customer(n), account_id: `A-${n}`, amount: 1000, source: 'RUET' }),
  REMITTANCE_IN: (n) => ({ customer: customer(n), account_id: `A-${n}`, amount: 1000, source_country: 'SA' }),
  LOGIN: (n) => ({ customer: customer(n), device_id: `D-${n}`, geo: 'Rajshahi', success: true }),
  SIM_SWAP: (n) => ({ customer: customer(n) }),
  DEVICE_CHANGE: (n) => ({ customer: customer(n), old_device_id: 'D-old', new_device_id: 'D-new' }),
  PASSWORD_RESET: (n) => ({ customer: customer(n), device_id: `D-${n}`, method: 'SMS_OTP' }),
  BENEFICIARY_ADD: (n) => ({ customer: customer(n), beneficiary: { account_id: 'X-1', bank: 'Eastern Bank', name: 'Rakib' } }),
  ANALYST_VERDICT: () => ({ ref_seq: 2, verdict: 'FRAUD' }),
  RULES_UPDATE: () => ({ rules: ruleset() }),
  SESSION_END: () => ({}),
};
export const EVENT_TYPES = Object.keys(FIELDS);

let nights = 0;
/** One simulated night against a real app instance. Events are numbered automatically. */
export class TestNight {
  readonly id = `S-${(nights += 1)}`;
  seq = 1;
  constructor(readonly app = buildApp()) {}

  async raw(payload: unknown) {
    const r = await this.app.inject({
      method: 'POST', url: '/decide', headers: { 'content-type': 'application/json' },
      payload: typeof payload === 'string' ? payload : JSON.stringify(payload),
    });
    return { status: r.statusCode, body: r.json() as any };
  }

  start(config: Fields = {}) {
    return this.raw({
      session_id: this.id, seq: 1, type: 'SESSION_START', ts: at(0), received_at: at(0),
      config: {
        night_start: at(0), night_end: at(360), hold_capacity_per_hour: 5, gap_timeout_ms: 1500,
        accounts: [1, 2, 3].map((n) => ({ account_id: `A-${n}`, customer_id: `C-${n}`, balance: 100000 })),
        rules: ruleset(), ...config,
      },
    });
  }

  /** Builds an event. `n` selects customer C-n with account A-n. */
  event(type: string, fields: Fields & { n?: number; min?: number; sec?: number } = {}) {
    const { n = 1, min, sec = 0, ...over } = fields;
    const seq = (over.seq as number | undefined) ?? (this.seq += 1);
    const ts = min === undefined ? at(seq) : at(min, sec);
    return { session_id: this.id, seq, type, ts, received_at: ts, ...FIELDS[type]!(n), ...over } as any;
  }

  send(type: string, fields: Parameters<TestNight['event']>[1] = {}) { return this.raw(this.event(type, fields)); }
}
