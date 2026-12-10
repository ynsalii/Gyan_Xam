/**
 * The feature half of the keyword table (Rule Language §2), as data.
 * The engine computes values from it and the compiler links phrases to it,
 * so a feature is defined in exactly one place.
 */
import type { EventType } from '../api/validation.js';

export type Key = 'account' | 'customer' | 'card' | 'device' | 'payee';
export const KEY_PATH: Record<Key, string> = {
  account: 'account_id', customer: 'customer.id', card: 'card_id',
  device: 'device_id', payee: 'counterparty.account_id',
};

export type Filter = 'failed' | 'succeeded' | 'amount>=10000' | 'amount<=100' | 'new_payee';
export type Aggregate = 'count' | 'sum' | 'max' | 'distinct' | 'minutes_since' | 'latest';

export interface Feature {
  name: string;
  agg: Aggregate;
  types: EventType[];
  key: Key;
  /** Window in minutes. Absent for "latest event" features, which look at the whole night. */
  window?: number;
  filter?: Filter;
  /** Field that is counted (distinct) or returned (latest). */
  field?: string;
  includesCurrent?: boolean;
}

const OUT: EventType[] = ['TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY'];
const T: EventType[] = ['TRANSFER'];
const CASH: EventType[] = ['MFS_CASHOUT'];
const CARD: EventType[] = ['CARD_TXN'];
const LOGIN: EventType[] = ['LOGIN'];

const count = (name: string, types: EventType[], key: Key, window: number, filter?: Filter): Feature =>
  ({ name, agg: 'count', types, key, window, filter });
const sum = (name: string, types: EventType[], key: Key, window: number, extra: Partial<Feature> = {}): Feature =>
  ({ name, agg: 'sum', types, key, window, ...extra });
const max = (name: string, types: EventType[], key: Key, window: number, includesCurrent = false): Feature =>
  ({ name, agg: 'max', types, key, window, includesCurrent });
const distinct = (name: string, field: string, types: EventType[], key: Key, window: number, includesCurrent = false): Feature =>
  ({ name, agg: 'distinct', field, types, key, window, includesCurrent });
const since = (name: string, types: EventType[], key: Key, filter?: Filter): Feature =>
  ({ name, agg: 'minutes_since', types, key, filter });
const latest = (name: string, field: string, types: EventType[], key: Key): Feature =>
  ({ name, agg: 'latest', field, types, key });

export const FEATURES: Feature[] = [
  distinct('f.agents_90m', 'agent_id', CASH, 'account', 90, true),
  count('f.bills_20m', ['BILL_PAY'], 'account', 20),
  count('f.card_30m', CARD, 'card', 30),
  count('f.card_cnt_5m', CARD, 'card', 5),
  count('f.card_count_10m', CARD, 'card', 10),
  max('f.card_max_120m', CARD, 'card', 120, true),
  max('f.card_max_30m', CARD, 'card', 30),
  count('f.card_txn_15m', CARD, 'card', 15),
  count('f.cash_count_60m', CASH, 'customer', 60),
  max('f.cash_max_45m', CASH, 'account', 45),
  count('f.cashouts_10m', CASH, 'account', 10),
  distinct('f.cp_senders_30m', 'account_id', T, 'payee', 30, true),
  sum('f.cust_amt_60m', ['TRANSFER', 'LOGIN'], 'customer', 60),
  count('f.dev_big_60m', ['TRANSFER', 'MFS_CASHOUT'], 'device', 60, 'amount>=10000'),
  count('f.dev_fail_30m', LOGIN, 'device', 30, 'failed'),
  distinct('f.dev_people_60m', 'customer.id', ['LOGIN', 'TRANSFER'], 'device', 60),
  distinct('f.devices_60m', 'device_id', LOGIN, 'customer', 60),
  count('f.failed_25m', LOGIN, 'customer', 25, 'failed'),
  ...[20, 30, 45, 60].map((n) => count(`f.failed_logins_${n}m`, LOGIN, 'customer', n, 'failed')),
  latest('f.last_memo', 'memo', T, 'account'),
  latest('f.last_out_memo', 'memo', ['TRANSFER', 'MFS_CASHOUT'], 'account'),
  latest('f.last_reset_method', 'method', ['PASSWORD_RESET'], 'customer'),
  since('f.mins_since_device_change', ['DEVICE_CHANGE'], 'customer'),
  since('f.mins_since_fail', LOGIN, 'customer', 'failed'),
  since('f.mins_since_login', LOGIN, 'customer', 'succeeded'),
  since('f.mins_since_out', OUT, 'account'),
  since('f.mins_since_reset', ['PASSWORD_RESET'], 'customer'),
  since('f.mins_since_sim_swap', ['SIM_SWAP'], 'customer'),
  latest('f.new_device', 'new_device_id', ['DEVICE_CHANGE'], 'customer'),
  count('f.out_cnt_60m', OUT, 'account', 60),
  ...[10, 15, 20, 25, 30].map((n) => count(`f.out_count_${n}m`, OUT, 'account', n)),
  sum('f.out_new_sum_90m', T, 'account', 90, { filter: 'new_payee' }),
  sum('f.out_sum_30m_inc', OUT, 'account', 30, { includesCurrent: true }),
  ...[15, 30, 60, 90].map((n) => sum(`f.out_sum_${n}m`, OUT, 'account', n)),
  distinct('f.payers_60m', 'account_id', T, 'payee', 60),
  distinct('f.senders_15m', 'account_id', T, 'payee', 15, true),
  distinct('f.senders_to_cp_60m', 'account_id', T, 'payee', 60, true),
  count('f.small_card_10m', CARD, 'card', 10, 'amount<=100'),
  max('f.tr_max_60m', T, 'account', 60),
];

export const FEATURE_BY_NAME = new Map(FEATURES.map((f) => [f.name, f]));
