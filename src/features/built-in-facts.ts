/** Built-in facts: Rule Language §1.5. They are only read for money-out events. */
import type { MoneyOutEvent } from '../api/validation.js';
import type { Scalar } from '../rules/ast.js';
import { dayNumber, dhakaDate, dhakaHour, toSeconds } from '../utils/timestamps.js';
import type { EventHistory } from './event-history.js';

export interface FactContext {
  event: MoneyOutEvent;
  history: EventHistory;
  balance: number;
  confirmedFraud: ReadonlySet<string>;
}

export const BUILT_INS: Record<string, (c: FactContext) => Scalar> = {
  'account.balance': (c) => c.balance,
  'txn.hour': (c) => dhakaHour(c.event.ts),
  'txn.geo_is_home': ({ event }) => ('geo' in event ? event.geo === event.customer.home_geo : null),
  // BigInt keeps the result exact when amount * 100 no longer fits a double.
  'txn.amount_pct_of_monthly_avg': ({ event }) =>
    Number(BigInt(event.amount) * 100n / BigInt(Math.max(1, event.customer.avg_monthly_out))),
  'counterparty.is_new': ({ event }) =>
    (event.type === 'TRANSFER' ? event.counterparty.first_seen === null : null),
  'counterparty.first_seen_days': ({ event }) =>
    (event.type === 'TRANSFER' && event.counterparty.first_seen !== null
      ? dayNumber(dhakaDate(event.ts))! - dayNumber(event.counterparty.first_seen)! : null),
  'counterparty.confirmed_fraud': ({ event, confirmedFraud }) =>
    (event.type === 'TRANSFER' ? confirmedFraud.has(event.counterparty.account_id) : null),
  'counterparty.mins_since_beneficiary_add': ({ event, history }) => {
    if (event.type !== 'TRANSFER') return null;
    const added = history.items.findLast(({ event: e }) => e.type === 'BENEFICIARY_ADD'
      && e.customer.id === event.customer.id
      && e.beneficiary.account_id === event.counterparty.account_id);
    return added ? Math.floor((toSeconds(event.ts)! - added.time) / 60) : null;
  },
};
