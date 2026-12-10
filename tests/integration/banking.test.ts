import { expect, it } from 'vitest';
import { rule, ruleset, TestNight } from '../helpers.js';

const HOLD = rule('H', 'If the amount is 5000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.', 10);
const DECLINE = rule('D', 'If the amount is more than 50000 Taka, decline it as an account takeover, freeze the account, and keep checking the rest.', 20);
const internal = { rail: 'INTERNAL', counterparty: { account_id: 'A-2', bank: 'Byte City Bank', name: 'B', first_seen: null } };
const open = async (rules: object[], config = {}) => {
  const night = new TestNight();
  await night.start({ rules: ruleset(rules), ...config });
  return { night, balance: async (n: number) => (await night.send('SALARY_CREDIT', { n, amount: 1 })).body.balance_after - 1 };
};

it('credits, debits, reserves and declines', async () => {
  const { night } = await open([HOLD, DECLINE]);
  expect((await night.send('REMITTANCE_IN', { amount: 500 })).body).toMatchObject({ decision: 'APPROVE', reason_codes: ['NONE'], balance_after: 100500 });
  expect((await night.send('TRANSFER', { amount: 500 })).body).toMatchObject({ decision: 'APPROVE', balance_after: 100000 });
  expect((await night.send('TRANSFER', { amount: 5000 })).body).toMatchObject({ decision: 'HOLD', matched_rules: ['H'], balance_after: 95000 });
  expect((await night.send('TRANSFER', { amount: 95001 })).body).toMatchObject({ decision: 'DECLINE', reason_codes: ['INSUFFICIENT_FUNDS'], matched_rules: [], balance_after: 95000 });
});

it('freezes for the rest of the night, but still accepts credits', async () => {
  const { night } = await open([HOLD, DECLINE]);
  expect((await night.send('TRANSFER', { amount: 60000 })).body).toMatchObject({
    decision: 'DECLINE', reason_codes: ['ACCOUNT_TAKEOVER'], matched_rules: ['H', 'D'],
    actions: [{ type: 'FREEZE', account_id: 'A-1' }], balance_after: 100000,
  });
  // Frozen is checked before funds.
  expect((await night.send('BILL_PAY', { amount: 999999 })).body).toMatchObject({ decision: 'DECLINE', reason_codes: ['ACCOUNT_FROZEN'], actions: [] });
  expect((await night.send('SALARY_CREDIT', { amount: 5 })).body.balance_after).toBe(100005);
  expect((await night.send('BILL_PAY', { n: 2, amount: 5 })).body.decision).toBe('APPROVE');
});

it('resolves a hold once: FRAUD releases it, LEGIT captures it', async () => {
  const { night, balance } = await open([HOLD]);
  await night.send('TRANSFER', { amount: 10000, seq: 2 }); night.seq = 2;
  await night.send('TRANSFER', { amount: 20000, ...internal }); // seq 3
  expect(await balance(2)).toBe(100000);
  await night.send('ANALYST_VERDICT', { ref_seq: 2, verdict: 'FRAUD' });
  await night.send('ANALYST_VERDICT', { ref_seq: 2, verdict: 'FRAUD' });
  await night.send('ANALYST_VERDICT', { ref_seq: 3, verdict: 'LEGIT' });
  await night.send('ANALYST_VERDICT', { ref_seq: 3, verdict: 'FRAUD' });
  await night.send('ANALYST_VERDICT', { ref_seq: 999, verdict: 'LEGIT' });
  expect(await balance(1)).toBe(80000);
  expect(await balance(2)).toBe(120001);
});

it('credits an approved INTERNAL transfer at once', async () => {
  const { night, balance } = await open([]);
  await night.send('TRANSFER', { amount: 40000, ...internal });
  expect(await balance(2)).toBe(140000);
});

it('limits holds per Dhaka clock hour and never gives capacity back', async () => {
  const { night } = await open([HOLD], { hold_capacity_per_hour: 1 });
  expect((await night.send('TRANSFER', { amount: 5000, min: 10 })).body.decision).toBe('HOLD');
  await night.send('ANALYST_VERDICT', { ref_seq: 2, verdict: 'FRAUD', min: 11 });
  expect((await night.send('TRANSFER', { amount: 5000, min: 59, sec: 59 })).body).toMatchObject({
    decision: 'APPROVE', reason_codes: ['HOLD_CAPACITY_EXCEEDED'], matched_rules: ['H'], balance_after: 95000,
  });
  expect((await night.send('TRANSFER', { amount: 5000, min: 60 })).body.decision).toBe('HOLD');
});

it('a FRAUD verdict marks the payee, whatever was decided about the transfer', async () => {
  const { night } = await open([rule('F', "If the bank's analysts have confirmed this payee as a fraudster, decline it as mule activity, and don't check any further rules.")]);
  expect((await night.send('TRANSFER')).body).toMatchObject({ decision: 'APPROVE', facts: { 'counterparty.confirmed_fraud': false } });
  await night.send('ANALYST_VERDICT', { ref_seq: 2, verdict: 'FRAUD' });
  expect((await night.send('TRANSFER', { n: 2 })).body).toMatchObject({ decision: 'DECLINE', facts: { 'counterparty.confirmed_fraud': true } });
  expect((await night.send('CARD_TXN')).body.facts).toEqual({ 'counterparty.confirmed_fraud': null });
});

it('stop ends evaluation, yet facts of later rules are still reported', async () => {
  const { night } = await open([
    rule('S', "If the amount is 1 or more, approve it with no fraud reason, and don't check any further rules.", 1),
    rule('T', "If the customer's SIM was swapped 60 minutes ago or less, hold it as an account takeover, and keep checking the rest.", 2),
  ]);
  expect((await night.send('TRANSFER')).body).toMatchObject({ matched_rules: ['S'], facts: { 'f.mins_since_sim_swap': null } });
});

it('reports all matched rules, but only the reasons behind the winning decision', async () => {
  const says = (id: string, priority: number, from: number, outcome: string) =>
    rule(id, `If the amount is ${from} Taka or more, ${outcome}, and keep checking the rest.`, priority);
  const { night } = await open([
    says('A', 1, 1, 'approve it with no fraud reason'),
    says('D1', 2, 300, 'decline it as card testing'),
    says('H1', 3, 200, 'hold it for the analysts as mule activity'),
    says('D2', 4, 300, 'decline it as an account takeover'),
    says('H2', 5, 200, 'hold it for the analysts as a social engineering scam'),
  ], { hold_capacity_per_hour: 1 });
  const pay = async (amount: number) => (await night.send('TRANSFER', { amount, min: night.seq })).body;
  expect(await pay(100)).toMatchObject({ decision: 'APPROVE', reason_codes: ['NONE'], matched_rules: ['A'] });
  expect(await pay(200)).toMatchObject({
    decision: 'HOLD', reason_codes: ['MULE_ACTIVITY', 'SOCIAL_ENGINEERING_SCAM'], matched_rules: ['A', 'H1', 'H2'], balance_after: 99700,
  });
  // Neither the first nor the last matched rule decides.
  expect(await pay(300)).toMatchObject({
    decision: 'DECLINE', reason_codes: ['CARD_TESTING', 'ACCOUNT_TAKEOVER'], matched_rules: ['A', 'D1', 'H1', 'D2', 'H2'], balance_after: 99700,
  });
  // The pipeline still replaces the reasons when hold capacity is used up.
  expect(await pay(200)).toMatchObject({ decision: 'APPROVE', reason_codes: ['HOLD_CAPACITY_EXCEEDED'], matched_rules: ['A', 'H1', 'H2'] });
});
