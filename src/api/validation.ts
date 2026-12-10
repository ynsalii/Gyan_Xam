/**
 * Request validation (Problem Statement §7 and §8.4).
 * Zod also drops every field the document does not list, so unlisted fields
 * can never influence a rule or a feature.
 */
import { z } from 'zod';
import { errorReply, type ErrorCode, type Reply } from '../errors.js';
import { dayNumber, toSeconds } from '../utils/timestamps.js';

const str = z.string();
const int = z.number().int();
const natural = int.min(0);
const timestamp = z.string().refine((s) => toSeconds(s) !== null);
const date = z.string().refine((s) => dayNumber(s) !== null);

const customer = z.object({
  id: str,
  segment: z.enum(['STUDENT', 'SALARIED', 'BUSINESS', 'ELDERLY', 'EXPAT_FAMILY', 'GENERAL']),
  age_band: z.enum(['18-25', '26-35', '36-45', '46-59', '60+']),
  account_age_days: natural,
  last_active_days: natural,
  avg_monthly_out: natural,
  home_geo: str,
});

const decision = z.enum(['APPROVE', 'HOLD', 'DECLINE']);
const reason = z.enum(['ACCOUNT_TAKEOVER', 'MULE_ACTIVITY', 'SOCIAL_ENGINEERING_SCAM',
  'CARD_TESTING', 'DORMANT_REACTIVATION', 'NONE']);

const ruleset = z.object({
  version: str,
  default: z.object({ decision, reason }),
  rules: z.array(z.object({ id: str, priority: int, enabled: z.boolean(), text: str })),
});

const config = z.object({
  night_start: timestamp,
  night_end: timestamp,
  hold_capacity_per_hour: natural,
  gap_timeout_ms: natural,
  accounts: z.array(z.object({ account_id: str, customer_id: str, balance: int })),
  rules: ruleset,
});

const envelope = { session_id: str, seq: int.min(1), ts: timestamp, received_at: timestamp };
const money = { customer, account_id: str, amount: int.min(1) };
const memo = str.nullish();

const event = <T extends string, S extends z.ZodRawShape>(type: T, shape: S) =>
  z.object({ ...envelope, type: z.literal(type), ...shape });

export const schemas = {
  ANALYST_VERDICT: event('ANALYST_VERDICT', { ref_seq: int.min(1), verdict: z.enum(['FRAUD', 'LEGIT']) }),
  BENEFICIARY_ADD: event('BENEFICIARY_ADD', {
    customer, beneficiary: z.object({ account_id: str, bank: str, name: str }),
  }),
  BILL_PAY: event('BILL_PAY', { ...money, biller_category: str }),
  CARD_TXN: event('CARD_TXN', {
    ...money, card_id: str, entry_mode: z.enum(['ONLINE', 'POS']),
    merchant: z.object({ id: str, category: str, country: str }),
  }),
  DEVICE_CHANGE: event('DEVICE_CHANGE', { customer, old_device_id: str, new_device_id: str }),
  LOGIN: event('LOGIN', { customer, device_id: str, geo: str, success: z.boolean() }),
  MFS_CASHOUT: event('MFS_CASHOUT', { ...money, agent_id: str, geo: str, memo }),
  PASSWORD_RESET: event('PASSWORD_RESET', { customer, device_id: str, method: str }),
  REMITTANCE_IN: event('REMITTANCE_IN', { ...money, source_country: str }),
  RULES_UPDATE: event('RULES_UPDATE', { rules: ruleset }),
  SALARY_CREDIT: event('SALARY_CREDIT', { ...money, source: str }),
  SESSION_END: event('SESSION_END', {}),
  SESSION_START: event('SESSION_START', { config }).refine((e) => e.seq === 1, { path: ['seq'] }),
  SIM_SWAP: event('SIM_SWAP', { customer }),
  TRANSFER: event('TRANSFER', {
    ...money, rail: z.enum(['NPSB', 'BEFTN', 'RTGS', 'INTERNAL']), device_id: str, geo: str, memo,
    // first_seen may be null ("never paid"), but the key itself is required.
    counterparty: z.object({ account_id: str, bank: str, name: str, first_seen: date.nullable() }),
  }),
};

type Schemas = typeof schemas;
export type EventType = keyof Schemas;
export type EventOf<T extends EventType> = z.infer<Schemas[T]>;
export type NightEvent = { [T in EventType]: EventOf<T> }[EventType];
export type MoneyOutEvent = EventOf<'TRANSFER' | 'MFS_CASHOUT' | 'CARD_TXN' | 'BILL_PAY'>;
export type MoneyInEvent = EventOf<'SALARY_CREDIT' | 'REMITTANCE_IN'>;
export type Ruleset = z.infer<typeof ruleset>;

const at = (value: unknown, path: PropertyKey[]): unknown =>
  path.reduce<unknown>((v, k) => (v as Record<PropertyKey, unknown> | null | undefined)?.[k], value);

export type Validated = { event: NightEvent } | { error: Reply };
const fail = (code: ErrorCode): Validated => ({ error: errorReply(code) });

/** Checks one parsed JSON body. It needs no session and changes nothing. */
export function validateEvent(body: unknown): Validated {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return fail('MALFORMED_JSON');
  const type = (body as { type?: unknown }).type;
  if (type === undefined || type === null) return fail('MISSING_FIELD');
  if (typeof type !== 'string') return fail('INVALID_FIELD');
  if (!Object.hasOwn(schemas, type)) return fail('UNKNOWN_TYPE');

  const result = schemas[type as EventType].safeParse(body);
  if (result.success) return { event: result.data as NightEvent };
  const missing = result.error.issues.some((i) => (at(body, i.path) ?? null) === null);
  return fail(missing ? 'MISSING_FIELD' : 'INVALID_FIELD');
}
