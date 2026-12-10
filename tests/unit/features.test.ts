/** Every feature: exact window edges, key, event types, filter, and whether the current event counts. */
import { describe, expect, it } from 'vitest';
import { EventHistory } from '../../src/features/event-history.js';
import { BUILT_INS } from '../../src/features/built-in-facts.js';
import { computeFeature } from '../../src/features/feature-engine.js';
import { FEATURE_BY_NAME, FEATURES, type Feature } from '../../src/features/feature-registry.js';
import { EVENT_TYPES, TestNight } from '../helpers.js';

const night = new TestNight();
const NOW = 300;
/** An event that satisfies the feature's filter and key, `min` minutes into the night. */
const matching = (f: Feature, min: number, over: object = {}, sec = 0) => {
  const filter = { failed: { success: false }, succeeded: { success: true }, 'amount>=10000': { amount: 10000 }, 'amount<=100': { amount: 100 } };
  const extra = f.filter && f.filter !== 'new_payee' ? filter[f.filter] : {};
  const payee = f.filter === 'new_payee' ? { counterparty: { account_id: 'X-1', bank: 'b', name: 'n', first_seen: null } } : {};
  return night.event(f.types[0]!, { min, sec, ...extra, ...payee, ...over });
};
const run = (f: Feature, current: any, past: any[]) => {
  const history = new EventHistory();
  past.forEach((e) => history.add(e));
  return computeFeature(f, current, history);
};
/** A current event that has the key but is of no counted type, when one exists. */
const bystander = (f: Feature) => {
  const type = { account: 'SALARY_CREDIT', customer: 'SIM_SWAP', device: 'PASSWORD_RESET', card: 'CARD_TXN', payee: 'TRANSFER' }[f.key];
  return night.event(f.types.includes(type as never) ? 'SALARY_CREDIT' : type, { min: NOW, device_id: 'D-1' });
};

it('has the 49 features of the keyword table', () => {
  expect(FEATURES).toHaveLength(49);
  expect(FEATURE_BY_NAME.size).toBe(49);
});

describe.each(FEATURES.filter((f) => f.window !== undefined).map((f) => [f.name, f] as const))('%s', (_name, f) => {
  const current = matching(f, NOW);
  const empty = run(f, current, []);
  const ones = (past: any[]) => run(f, current, past);

  it('has the right value with no history', () => {
    const want = { count: 0, sum: 0, distinct: 0, max: null }[f.agg as 'count'];
    const own = { count: 1, sum: 1000, distinct: 1, max: 1000 }[f.agg as 'count'];
    expect(empty).toBe(f.includesCurrent ? own : want);
  });
  it('includes both window ends and nothing beyond', () => {
    const field = f.agg === 'distinct' ? { agent_id: { agent_id: 'AG-2' }, account_id: { account_id: 'A-2' }, 'customer.id': {}, device_id: { device_id: 'D-2' } }[f.field!] : {};
    const big = f.agg === 'max' || f.agg === 'sum' ? { amount: 5000 } : {};
    const type = f.name === 'f.cust_amt_60m' ? 'TRANSFER' : f.types[0]!;
    const e = (min: number, sec = 0) => ({ ...matching(f, min, { ...field, ...big }, sec), type });
    expect(ones([e(NOW - f.window!)])).not.toBe(empty);
    expect(ones([e(NOW - f.window! - 1, 59)])).toBe(empty);
  });
  it('is missing when the current event has no key', () => {
    const none = f.key === 'card' || f.key === 'payee' ? night.event('BILL_PAY') : f.key === 'device' ? night.event('CARD_TXN') : f.key === 'account' ? night.event('LOGIN') : night.event('SESSION_END');
    expect(run(f, none, [matching(f, NOW - 1)])).toBeNull();
  });
  it('ignores other event types', () => {
    const others = EVENT_TYPES.filter((t) => !f.types.includes(t as never)).map((t) => night.event(t, { min: NOW - 1 }));
    expect(ones(others)).toBe(empty);
  });
});

describe('details', () => {
  const f = (name: string) => FEATURE_BY_NAME.get(name)!;
  const pay = (over: object) => night.event('TRANSFER', { min: NOW - 1, ...over });

  it('filters by success, size and new payee', () => {
    expect(run(f('f.failed_logins_30m'), pay({ min: NOW }), [matching(f('f.failed_logins_30m'), NOW - 1), night.event('LOGIN', { min: NOW - 1 })])).toBe(1);
    expect(run(f('f.dev_big_60m'), pay({ min: NOW }), [pay({ amount: 9999 }), pay({ amount: 10000 })])).toBe(1);
    const card = (amount: number, min = NOW - 1) => night.event('CARD_TXN', { amount, min });
    expect(run(f('f.small_card_10m'), card(5, NOW), [card(100), card(101)])).toBe(1);
    const fresh = { counterparty: { account_id: 'X-2', bank: 'b', name: 'n', first_seen: null } };
    expect(run(f('f.out_new_sum_90m'), pay({ min: NOW }), [pay({ amount: 7, ...fresh }), pay({ amount: 5 })])).toBe(7);
  });
  it('separates keys', () => {
    expect(run(f('f.out_count_10m'), pay({ min: NOW }), [pay({ n: 2 }), pay({ n: 1 })])).toBe(1);
    expect(run(f('f.dev_people_60m'), pay({ min: NOW }), [pay({ n: 2, device_id: 'D-1' }), pay({ n: 3, device_id: 'D-1' }), pay({ n: 1, device_id: 'D-7' })])).toBe(2);
    expect(run(f('f.senders_to_cp_60m'), pay({ min: NOW }), [pay({ n: 2 }), pay({ n: 2 })])).toBe(2);
    expect(run(f('f.payers_60m'), pay({ min: NOW }), [pay({ n: 2 }), pay({ n: 2 })])).toBe(1);
  });
  it('rounds minutes down and uses the latest event', () => {
    const swap = (min: number, sec = 0) => night.event('SIM_SWAP', { min, sec });
    expect(run(f('f.mins_since_sim_swap'), pay({ min: NOW }), [swap(10), swap(NOW - 15, 1)])).toBe(14);
    expect(run(f('f.mins_since_sim_swap'), pay({ min: NOW }), [])).toBeNull();
    const login = (success: boolean, min: number) => night.event('LOGIN', { success, min });
    const logins = [login(true, NOW - 9), login(false, NOW - 4)];
    expect(run(f('f.mins_since_login'), pay({ min: NOW }), logins)).toBe(9);
    expect(run(f('f.mins_since_fail'), pay({ min: NOW }), logins)).toBe(4);
  });
  it('reads the latest value, missing if that one event has none', () => {
    expect(run(f('f.last_memo'), pay({ min: NOW }), [pay({ memo: 'a' }), pay({ memo: null })])).toBeNull();
    const cash = night.event('MFS_CASHOUT', { memo: 'b', min: NOW - 1 });
    expect(run(f('f.last_memo'), pay({ min: NOW }), [pay({ memo: 'a' }), cash])).toBe('a');
    expect(run(f('f.last_out_memo'), pay({ min: NOW }), [pay({ memo: 'a' }), cash])).toBe('b');
    expect(run(f('f.last_reset_method'), pay({ min: NOW }), [night.event('PASSWORD_RESET')])).toBe('SMS_OTP');
    expect(run(f('f.new_device'), pay({ min: NOW }), [night.event('DEVICE_CHANGE')])).toBe('D-new');
  });
  it('works for current events of another type', () => {
    expect(run(f('f.agents_90m'), bystander(f('f.agents_90m')), [night.event('MFS_CASHOUT', { min: NOW - 1 })])).toBe(1);
  });
});

it('computes built-in facts', () => {
  const history = new EventHistory();
  history.add(night.event('BENEFICIARY_ADD', { min: 100 }));
  history.add(night.event('BENEFICIARY_ADD', { min: 110, n: 2 }));
  const facts = (event: any) => Object.fromEntries(Object.entries(BUILT_INS).map(([k, fn]) => [k, fn({ event, history, balance: 77, confirmedFraud: new Set(['X-1']) })]));
  const customer = night.event('LOGIN').customer;
  expect(facts(night.event('TRANSFER', { min: 125, sec: 59, amount: 999, customer: { ...customer, avg_monthly_out: 0 } }))).toEqual({
    'account.balance': 77, 'txn.hour': 0, 'txn.geo_is_home': true, 'txn.amount_pct_of_monthly_avg': 99900,
    'counterparty.is_new': false, 'counterparty.first_seen_days': 344, 'counterparty.confirmed_fraud': true,
    'counterparty.mins_since_beneficiary_add': 25,
  });
  expect(facts(night.event('CARD_TXN', { min: 10 }))).toMatchObject({
    'txn.hour': 22, 'txn.geo_is_home': null, 'txn.amount_pct_of_monthly_avg': 3, 'counterparty.is_new': null,
    'counterparty.first_seen_days': null, 'counterparty.confirmed_fraud': null, 'counterparty.mins_since_beneficiary_add': null,
  });
});
