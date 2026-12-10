import { expect, it } from 'vitest';
import { ACK, EVENT_TYPES, sleep, TestNight } from '../helpers.js';

const MONEY = ['TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY', 'SALARY_CREDIT', 'REMITTANCE_IN'];
const error = (status: number, code: string) => ({ status, body: { error: code } });

it('answers GET /health', async () => {
  const r = await new TestNight().app.inject('/health');
  expect([r.statusCode, r.json()]).toEqual([200, { status: 'ok' }]);
});

it('accepts all 15 event types', async () => {
  const night = new TestNight();
  expect(await night.start()).toEqual({ status: 200, body: ACK });
  for (const type of EVENT_TYPES) {
    const r = await night.send(type);
    expect(r.status, type).toBe(200);
    if (MONEY.includes(type)) expect(r.body.decision).toBe('APPROVE');
    else expect(r.body).toEqual(ACK);
  }
});

it('rejects bodies that are not a JSON object', async () => {
  const night = new TestNight();
  for (const body of ['{"a":', '', '[]', '"x"', '12', 'null', '{"a":NaN}']) {
    expect(await night.raw(body), body).toEqual(error(400, 'MALFORMED_JSON'));
  }
});

it('reports every absent or null required field of every type', async () => {
  const night = new TestNight();
  await night.start();
  const walk = (o: any, path: string[] = []): string[][] => Object.entries(o).flatMap(([k, v]) =>
    [[...path, k], ...(v && typeof v === 'object' && !Array.isArray(v) ? walk(v, [...path, k]) : [])]);
  for (const type of EVENT_TYPES) {
    for (const path of walk(night.event(type, { seq: 2 }))) {
      if (path.at(-1) === 'memo') continue;
      for (const value of [undefined, null]) {
        if (value === null && path.at(-1) === 'first_seen') continue;
        const e = structuredClone(night.event(type, { seq: 2 }));
        const parent = path.slice(0, -1).reduce((o, k) => o[k], e);
        if (value === undefined) delete parent[path.at(-1)!]; else parent[path.at(-1)!] = null;
        expect(await night.raw(e), `${type} ${path.join('.')} ${value}`).toEqual(error(400, 'MISSING_FIELD'));
      }
    }
  }
});

it.each([
  ['TRANSFER', { amount: 0 }], ['TRANSFER', { amount: -5 }], ['TRANSFER', { amount: 10.5 }], ['TRANSFER', { amount: '100' }],
  ['TRANSFER', { amount: true }], ['TRANSFER', { rail: 'SWIFT' }], ['TRANSFER', { rail: 'npsb' }], ['TRANSFER', { memo: 5 }],
  ['TRANSFER', { ts: '2026-12-10 23:00:00' }], ['TRANSFER', { ts: '2026-13-10T23:00:00+06:00' }],
  ['TRANSFER', { ts: '2026-02-30T23:00:00+06:00' }], ['TRANSFER', { ts: '2026-12-10T24:00:00+06:00' }],
  ['TRANSFER', { received_at: 'yesterday' }], ['TRANSFER', { ts: 5 }], ['TRANSFER', { seq: 0 }], ['TRANSFER', { seq: 2.5 }],
  ['TRANSFER', { customer: 'C-1' }], ['TRANSFER', { counterparty: { account_id: 'X', bank: 'b', name: 'n', first_seen: '2026-1-1' } }],
  ['LOGIN', { success: 'false' }], ['LOGIN', { success: 0 }], ['CARD_TXN', { entry_mode: 'CHIP' }],
  ['ANALYST_VERDICT', { verdict: 'MAYBE' }], ['ANALYST_VERDICT', { ref_seq: '2' }], ['LOGIN', { session_id: 7 }], ['RULES_UPDATE', { rules: [] }],
])('%s with %j is INVALID_FIELD', async (type, fields) => {
  const night = new TestNight();
  await night.start();
  expect(await night.raw({ ...night.event(type, { seq: 2 }), ...fields })).toEqual(error(400, 'INVALID_FIELD'));
});

it('reports unknown types, sessions and accounts', async () => {
  const night = new TestNight();
  expect(await night.send('LOGIN', { seq: 2 })).toEqual(error(400, 'UNKNOWN_SESSION'));
  await night.start();
  expect(await night.raw({ ...night.event('LOGIN', { seq: 2 }), type: 'LOGOUT' })).toEqual(error(400, 'UNKNOWN_TYPE'));
  expect(await night.raw({ ...night.event('LOGIN', { seq: 2 }), type: 'toString' })).toEqual(error(400, 'UNKNOWN_TYPE'));
  for (const type of MONEY) expect(await night.send(type, { seq: 2, account_id: 'A-9' })).toEqual(error(400, 'UNKNOWN_ACCOUNT'));
  const to = (account_id: string) => ({ account_id, bank: 'b', name: 'n', first_seen: null });
  expect(await night.send('TRANSFER', { seq: 2, rail: 'INTERNAL', counterparty: to('A-9') })).toEqual(error(400, 'UNKNOWN_ACCOUNT'));
  expect((await night.send('TRANSFER', { seq: 2, counterparty: to('A-9') })).status).toBe(200); // not INTERNAL
});

it('an invalid event neither takes its turn nor changes anything', async () => {
  const night = new TestNight();
  await night.start();
  expect((await night.send('TRANSFER', { seq: 2, amount: -1 })).status).toBe(400);
  const later = night.send('TRANSFER', { seq: 3, amount: 10 }); // must wait for a valid seq 2
  await sleep(50);
  expect((await night.send('TRANSFER', { seq: 2, amount: 5 })).body.balance_after).toBe(99995);
  expect((await later).body.balance_after).toBe(99985);
});

it('ignores unlisted fields', async () => {
  const night = new TestNight();
  await night.start();
  expect((await night.send('MFS_CASHOUT', { device_id: 42, surprise: { a: 1 } })).status).toBe(200);
});
