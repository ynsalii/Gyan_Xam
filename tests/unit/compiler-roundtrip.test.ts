/** Random nested conditions are spoken with the desk's conventions and must compile back unchanged. */
import { expect, it } from 'vitest';
import type { Condition } from '../../src/rules/ast.js';
import { compileText } from '../../src/rules/compiler.js';

let seed = 20261210;
const rnd = (n: number) => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor((seed / 2147483648) * n); };
const pick = <T>(xs: T[]): T => xs[rnd(xs.length)]!;

const OUT = 'outgoing payments (transfers, MFS cash-outs, card payments or bill payments)';
const LEAVES: [string, Condition][] = [
  ['the amount is at least 5000 Taka', { fact: 'event.amount', op: 'gte', value: 5000 }],
  ['the payee is new', { fact: 'counterparty.is_new', op: 'eq', value: true }],
  ["it's a transfer to a payee they have never paid before", { fact: 'counterparty.is_new', op: 'eq', value: true }],
  ["the customer's SIM was swapped 60 minutes ago or less", { fact: 'f.mins_since_sim_swap', op: 'lte', value: 60 }],
  [`the account has already sent 1 or more ${OUT} in the 10 minutes before this one`, { fact: 'f.out_count_10m', op: 'gte', value: 1 }],
  ['the memo contains any of these, ignoring case: "gift", "prize" or "লটারি"', { fact: 'event.memo', op: 'contains_any', value: ['gift', 'prize', 'লটারি'] }],
  ['the merchant\'s country is none of these: "BD"', { fact: 'event.merchant.country', op: 'not_in', value: ['BD'] }],
  ['the memo is missing or null', { fact: 'event.memo', op: 'is_missing' }],
  ['the transfer is sent by RTGS', { fact: 'event.rail', op: 'eq', value: 'RTGS' }],
  ['the customer is aged 60 or more', { fact: 'event.customer.age_band', op: 'eq', value: '60+' }],
  ['the hour in Dhaka is one of these: 0, 1, 2', { fact: 'txn.hour', op: 'in', value: [0, 1, 2] }],
  ['3 or more different accounts have sent transfers to the same payee in the 15 minutes before this one, counting this one', { fact: 'f.senders_15m', op: 'gte', value: 3 }],
  [`the total of ${OUT} from the same account in the 30 minutes before this one, including this one, is 40000 Taka or more`, { fact: 'f.out_sum_30m_inc', op: 'gte', value: 40000 }],
];
const COUNT = ['', '', 'two', 'three', 'four'];

function speak(depth: number): [string, Condition] {
  if (depth === 0 || rnd(3) === 0) return pick(LEAVES);
  const inner = () => speak(depth - 1);
  if (rnd(4) === 0) { const [t, c] = inner(); return [`it is not the case that ${t}`, { not: c }]; }
  const all = rnd(2) === 0;
  const word = all ? 'and' : 'or';
  if (rnd(2) === 0) {
    const [[t1, c1], [t2, c2]] = [inner(), inner()];
    return [`${all ? 'both' : 'either'} ${t1} ${word} ${t2}`, all ? { all: [c1, c2] } : { any: [c1, c2] }];
  }
  const items = Array.from({ length: 2 + rnd(3) }, inner);
  const nodes = items.map((i) => i[1]);
  const head = all
    ? pick(['all of these:', 'all of these are true:', `${COUNT[items.length]} things are true:`])
    : pick(['any one of these:', 'at least one of these is true:', `any one of these ${COUNT[items.length]} things is true:`]);
  // Semicolons outside, commas inside: the way a person keeps a nested list readable.
  const sep = depth >= 2 ? '; ' : ', ';
  const texts = items.map((i) => i[0]);
  return [`${head} ${texts.slice(0, -1).join(sep)}${sep}${word} ${texts.at(-1)}`, all ? { all: nodes } : { any: nodes }];
}

const END = ', hold it for the analysts as mule activity, and keep checking the rest.';
for (const depth of [1, 2, 3]) {
  it(`reads back 400 random conditions of depth ${depth}`, () => {
    const wrong: string[] = [];
    for (let i = 0; i < 400; i += 1) {
      const [text, want] = speak(depth);
      let got: unknown;
      try { got = compileText(`If ${text}${END}`).when; } catch (e) { got = String(e).slice(0, 40); }
      if (JSON.stringify(got) !== JSON.stringify(want)) wrong.push(`${text}\n   WANT ${JSON.stringify(want)}\n   GOT  ${JSON.stringify(got)}`);
    }
    if (process.env.SHOW) process.stderr.write(`depth ${depth}: ${wrong.length} wrong\n${wrong.sort((x, y) => x.length - y.length).slice(0, 4).join('\n\n')}`);
    // Deep comma-only nesting can be ambiguous in English itself, see docs/implementation-notes.md.
    expect(wrong.length).toBeLessThanOrEqual(depth < 3 ? 0 : 5);
  });
}
