import { expect, it } from 'vitest';
import { buildApp } from '../../src/app.js';
import { ACK, at, rule, ruleset, sleep, TestNight } from '../helpers.js';

const STALE = { status: 409, body: { error: 'STALE_SEQ' } };
const MISMATCH = { status: 409, body: { error: 'PAYLOAD_MISMATCH' } };

it('reorders a shuffled wave', async () => {
  const night = new TestNight();
  await night.start();
  const events = Array.from({ length: 10 }, (_, i) => night.event('TRANSFER', { amount: i + 1 }));
  const order = [7, 2, 9, 0, 5, 1, 8, 3, 6, 4];
  const replies = new Map(await Promise.all(order.map(async (i) => [i, await night.raw(events[i])] as const)));
  let balance = 100000;
  events.forEach((e, i) => expect(replies.get(i)!.body.balance_after).toBe(balance -= e.amount));
});

it('gives up a lost event after the gap timeout, and calls its late copy stale', async () => {
  const night = new TestNight();
  await night.start({ gap_timeout_ms: 300 });
  const lost = night.event('TRANSFER', { amount: 500 });
  const t0 = performance.now();
  expect((await night.send('TRANSFER', { amount: 10 })).body.balance_after).toBe(99990);
  expect(performance.now() - t0).toBeGreaterThanOrEqual(295);
  expect(performance.now() - t0).toBeLessThan(600);
  expect(await night.raw(lost)).toEqual(STALE);
  expect((await night.send('TRANSFER', { amount: 10 })).body.balance_after).toBe(99980);
});

it('several lost events in one wave cost one timeout, not one each', async () => {
  const night = new TestNight();
  await night.start({ gap_timeout_ms: 300 });
  const t0 = performance.now();
  const r = await Promise.all([3, 5, 7, 9, 12].map((seq) => night.send('TRANSFER', { seq, amount: 1 })));
  expect(r.map((x) => x.body.balance_after)).toEqual([99999, 99998, 99997, 99996, 99995]);
  expect(performance.now() - t0).toBeLessThan(600);
});

it('repeats the first answer for a duplicate, whatever its key order or the rules since', async () => {
  const night = new TestNight();
  await night.start();
  const event = night.event('TRANSFER', { amount: 700 });
  const first = await night.raw(event);
  await night.send('RULES_UPDATE', { rules: ruleset([rule('R', 'If the amount is 1 or more, decline it as mule activity and keep checking the rest.')]) });
  const reordered = Object.fromEntries(Object.entries(event).reverse());
  expect(await night.raw(reordered)).toEqual(first);
  expect(await night.raw({ ...event, amount: 701 })).toEqual(MISMATCH);
  expect((await night.send('SALARY_CREDIT', { amount: 1 })).body.balance_after).toBe(99301);
});

it('handles duplicates and mismatches of an event that is still waiting', async () => {
  const night = new TestNight();
  await night.start();
  const [two, three] = [night.event('TRANSFER', { amount: 1 }), night.event('TRANSFER', { amount: 2 })];
  const waiting = [night.raw(three), night.raw(three)];
  await sleep(30);
  expect(await night.raw({ ...three, amount: 3 })).toEqual(MISMATCH);
  await night.raw(two);
  const [a, b] = await Promise.all(waiting);
  expect(a).toEqual(b);
  expect(a!.body.balance_after).toBe(99997);
});

it('a 422 takes its turn, repeats itself, and keeps the older rules', async () => {
  const night = new TestNight();
  const bad = ruleset([rule('B', 'gibberish')], { decision: 'HOLD', reason: 'CARD_TESTING' });
  const failed = { status: 422, body: { error: 'COMPILATION_FAILED' } };
  expect(await night.start({ rules: bad })).toEqual(failed);
  expect(await night.start({ rules: bad })).toEqual(failed);
  expect((await night.send('TRANSFER')).body).toMatchObject({ decision: 'HOLD', reason_codes: ['CARD_TESTING'], matched_rules: [], facts: {} });
  const good = ruleset([rule('G', 'If the amount is 1 or more, decline it as mule activity and keep checking the rest.')]);
  expect(await night.send('RULES_UPDATE', { rules: good })).toEqual({ status: 200, body: ACK });
  expect(await night.send('RULES_UPDATE', { rules: bad })).toEqual(failed);
  expect((await night.send('TRANSFER')).body.matched_rules).toEqual(['G']);
});

it('a burst of 30 can never overdraw, and nights stay isolated while one waits', async () => {
  const app = buildApp();
  const nights = Array.from({ length: 6 }, () => new TestNight(app));
  await Promise.all(nights.map((n) => n.start()));
  const blocked = new TestNight(app);
  await blocked.start();
  const slow = blocked.send('TRANSFER', { seq: 3 });
  const t0 = performance.now();
  await Promise.all(nights.map(async (night) => {
    const events = Array.from({ length: 30 }, () => night.event('MFS_CASHOUT', { amount: 9000 }));
    const replies = await Promise.all(events.map((e) => night.raw(e)).reverse());
    expect(replies.filter((r) => r.body.decision === 'APPROVE')).toHaveLength(11);
    expect(replies.filter((r) => r.body.reason_codes[0] === 'INSUFFICIENT_FUNDS')).toHaveLength(19);
    expect(Math.min(...replies.map((r) => r.body.balance_after))).toBe(1000);
  }));
  expect(performance.now() - t0).toBeLessThan(1200);
  expect((await slow).status).toBe(200);
});

it('a copy with another received_at is a duplicate, processed or still waiting', async () => {
  const night = new TestNight();
  await night.start();
  const [two, three] = [night.event('TRANSFER', { amount: 100 }), night.event('TRANSFER', { amount: 200 })];
  const again = (e: object) => ({ ...e, received_at: at(90) });
  const waiting = [night.raw(three), night.raw(again(three))];
  await sleep(30);
  const first = await night.raw(two);
  expect(await night.raw(again(two))).toEqual(first);
  const [a, b] = await Promise.all(waiting);
  expect(a!.body.balance_after).toBe(99700);
  expect(b).toEqual(a);
  // Any other difference, ts included, is still a mismatch.
  expect(await night.raw({ ...again(two), ts: at(1, 30) })).toEqual(MISMATCH);
  expect(await night.raw({ ...again(two), amount: 101 })).toEqual(MISMATCH);
  // Nothing was debited twice.
  expect((await night.send('SALARY_CREDIT', { amount: 1 })).body.balance_after).toBe(99701);
});
