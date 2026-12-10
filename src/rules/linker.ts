/**
 * Stage 4: links one phrase to one comparison on one keyword of the table.
 * A phrase that names something the table does not define reads a missing fact (§1.6, item 5).
 */
import type { EventType } from '../api/validation.js';
import { FEATURES, type Aggregate, type Filter, type Key } from '../features/feature-registry.js';
import { UNDEFINED_FACT, type Condition, type Leaf, type Scalar } from './ast.js';
import { KIND_PATTERNS, kindsIn, type Atom, type Lexer } from './lexer.js';

type Op = Extract<Atom, { t: 'op' }>;
type Linked = { node: Condition; cost: number } | null;

/** A phrase with only a comparison ("and less than 5000") repeats the previous subject. */
export const SAME_SUBJECT = 'same-subject';

const OUT: EventType[] = ['TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY'];
const sameSet = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((x) => b.includes(x));
const NEGATIVE = /\bnot\b|n't\b|\bnever\b|\bno\b/;
const PAYEE = '(?:payee|recipient|receiver|beneficiary|counterparty)';

interface Phrase {
  /** The words, without atoms. */
  s: string;
  ops: Op[];
  values: Extract<Atom, { t: 'value' }>[];
  types: EventType[];
  window?: number;
  current?: boolean;
}

function read(text: string, lexer: Lexer): Phrase {
  const atoms = lexer.atomsIn(text);
  const of = <T extends Atom['t']>(t: T) => atoms.filter((a): a is Extract<Atom, { t: T }> => a.t === t);
  const s = text.replace(/⟦\d+⟧/g, ' ').replace(/\s+/g, ' ').replace(/\s+([,.])/g, '$1').trim();
  return {
    s, ops: of('op'), values: of('value'),
    types: [...new Set([...of('kinds').flatMap((k) => k.types), ...kindsIn(s)])],
    window: of('window')[0]?.minutes, current: of('current')[0]?.included,
  };
}

// ---------- Features ----------

const LOGIN_WORDS = /\blog(?:ged|ging|s)?[ -]?(?:in|on)s?\b|\blogins?\b|\bsign(?:ed)?[ -]?ins?\b/;
const FAILED = /\bfail|unsuccessful|did(?: not|n't) (?:work|succeed)/;
const SUCCEEDED = /\bsuccess(?:ful)?|\bsucceed|\bworked\b|\blogged in\b/;
const NEW_PAYEE = /never (?:been )?(?:paid|sent)|\bfirst time\b.*\b(?:pay(?:s|ing)?|paid|sends?|sending)\b(?!.*\bago\b)|\bnew (?:payee|recipient|beneficiar)|(?:not|n't|never) (?:been )?paid|first[- ]time payee|payees? (?:who|that) (?:is|are|was|were) new/;
const DEVICE_CHANGE = /\bdevice (?:change|switch|was changed|has changed)|\b(?:changed|switched|moved|replaced)\b.*\b(?:device|phone|handset)s?\b|\b(?:device|phone)\b.*\b(?:changed|switched|moved) to\b/;

function typesOf(p: Phrase): EventType[] {
  const types = new Set(p.types);
  if (/\boutgoing payments?\b|\bpayments? out\b|\boutgoing\b/.test(p.s) && types.size < 2) return OUT;
  if (LOGIN_WORDS.test(p.s)) types.add('LOGIN');
  if (/\bcash(?:ed)? out\b/.test(p.s)) types.add('MFS_CASHOUT');
  if (/\bbills\b|\bpaid (?:a )?bills?\b/.test(p.s)) types.add('BILL_PAY');
  if (types.size === 0 && /\bcard\b/.test(p.s)) types.add('CARD_TXN');
  return [...types];
}

function keyOf(s: string): Key | undefined {
  if (new RegExp(`\\b(?:same|this|that|the|one) ${PAYEE}\\b(?!'s bank)|\\b${PAYEE} account`).test(s)) return 'payee';
  if (/\b(?:same|this|that|the|its|one) (?:device|phone|handset)\b/.test(s)) return 'device';
  if (/\b(?:same|this|that|the) card\b(?! (?:payment|transaction|purchase))/.test(s)) return 'card';
  if (/\baccount\b/.test(s)) return 'account';
  if (/\bcustomer\b|\bthey\b|\btheir\b/.test(s)) return 'customer';
  return undefined;
}

/** Same customer and same account select the same events: each customer owns exactly one account. */
const keysAgree = (a: Key, b: Key) => a === b || (['account', 'customer'].includes(a) && ['account', 'customer'].includes(b));

function windowFeature(p: Phrase, main: Op, filterOp: Op | undefined): string {
  const { s } = p;
  let field: string | undefined;
  let agg: Aggregate;
  const different = /\b(?:different|distinct|unique|separate)\s+((?:[\w'-]+\s*){1,4})/.exec(s)?.[1];
  if (different !== undefined || /\b(?:senders|payers)\b/.test(s)) {
    agg = 'distinct';
    const what = different ?? 'senders';
    if (/\bagents?\b/.test(what)) field = 'agent_id';
    else if (/^(?:login |log-in )?(?:devices?|phones?|handsets?)\b/.test(what)) field = 'device_id';
    else if (/\b(?:customers?|people|persons?|users?)\b/.test(what) && !/accounts?/.test(what)) {
      field = /\b(?:device|phone|handset)\b/.test(s) ? 'customer.id' : 'account_id';
    } else field = 'account_id';
  } else if (/\b(?:largest|biggest|highest|maximum|greatest|max)\b/.test(s)) agg = 'max';
  else if (/\b(?:total(?:s|led|ling|ed)?|sum|combined|altogether|add(?:s|ed|ing)? up|together|in all)\b/.test(s)
    && !/\btotal number\b|\bnumber\b/.test(s)) agg = 'sum';
  else if (main.unit === 'taka' && !filterOp) agg = 'sum';
  else agg = 'count';

  const types = typesOf(p);
  let filter: Filter | undefined;
  if (filterOp) {
    const { op, value } = filterOp;
    if (op === 'gte' && value === 10000) filter = 'amount>=10000';
    else if (op === 'lte' && value === 100) filter = 'amount<=100';
    else return UNDEFINED_FACT;
  } else if (types.includes('LOGIN') && FAILED.test(s)) filter = 'failed';
  else if (NEW_PAYEE.test(s)) filter = 'new_payee';

  const key = keyOf(s);
  const deviceKey = /\b(?:same|this|that|the|one) (?:device|phone|handset)\b/.test(s);
  const fits = FEATURES.filter((f) => f.agg === agg && f.window === p.window && f.filter === filter
    && (agg === 'distinct' ? f.field === field : sameSet(f.types, types)));
  const score = (f: (typeof FEATURES)[number]) =>
    (key && keysAgree(f.key, key) ? 2 : 0) + (deviceKey === (f.key === 'device') ? 4 : 0)
    + ((f.includesCurrent ?? false) === (p.current ?? false) ? 1 : 0);
  return fits.sort((a, b) => score(b) - score(a))[0]?.name ?? UNDEFINED_FACT;
}

/** "SIM was swapped 60 minutes ago", "minutes since the last login". */
function sinceFeature(p: Phrase): string | null {
  const { s } = p;
  if (/\bsim\b/.test(s)) return 'f.mins_since_sim_swap';
  if (/\bpassword\b/.test(s)) return 'f.mins_since_reset';
  if (/\bbeneficiar(?:y|ies)\b|\b(?:added|saved|adding|saving)\b/.test(s)) return 'counterparty.mins_since_beneficiary_add';
  if (DEVICE_CHANGE.test(s)) return 'f.mins_since_device_change';
  const types = typesOf(p);
  if (types.includes('LOGIN') && types.length === 1) {
    if (FAILED.test(s)) return 'f.mins_since_fail';
    return SUCCEEDED.test(s) || LOGIN_WORDS.test(s) ? 'f.mins_since_login' : null;
  }
  return sameSet(types, OUT) ? 'f.mins_since_out' : null;
}

// ---------- Built-in facts and event fields ----------

const isText = (v: Scalar | Scalar[] | undefined) => (Array.isArray(v) ? v.some((x) => typeof x === 'string') : typeof v === 'string');

/** First match wins, so specific phrases stand before general ones. */
const FIELDS: [RegExp, string][] = [
  [/\bpercent(?:age)?\b|\bper cent\b|%/, 'txn.amount_pct_of_monthly_avg'],
  [/\baverage\b.*\bmonth|\bmonth\w*\b.*\baverage\b/, 'event.customer.avg_monthly_out'],
  [/\bbalance\b|\b(?:could|can|able to) (?:still )?spend\b|\bleft to spend\b|\bavailable (?:funds|money)\b|\bstill (?:had|has|have) (?:available|left)\b|\bspendable\b|\baccount (?:holds|held|contains)\b/, 'account.balance'],
  [/\bhours?\b|\bclock\b/, 'txn.hour'],
  [/\b(?:account|it) (?:was |is |has been )?(?:first )?open(?:ed)?\b|\bopen(?:ed|ing)\b.*\baccount\b|\baccount\b.*\b(?:old|age|opened|open)\b|\bage of\b.*\baccount\b|\b(?:had|held) (?:their|the|an|this) account\b|\bjoined\b|\bcustomer (?:of|with|at) (?:the|this) bank\b/, 'event.customer.account_age_days'],
  [/\b(?:in)?activ(?:e|ity)\b|\bdormant\b|\b(?:customer|they) (?:was|were|had been|has been) (?:away|gone|silent|quiet)\b|(?:not|n't) (?:been )?(?:used|touched)\b/, 'event.customer.last_active_days'],
  [/\bmemo\b|\bnote\b|\bfree text\b/, 'event.memo'],
  [/\bage(?:d| band| group| range)?\b|\byears old\b/, 'event.customer.age_band'],
  [/\bsegment\b|\bkind of customer\b|\bcustomer type\b/, 'event.customer.segment'],
  [new RegExp(`\\b${PAYEE}'?s?'?s? bank\\b|\\bbank\\b.*\\b${PAYEE}|\\b${PAYEE}\\b.*\\bbank\\b`), 'event.counterparty.bank'],
  [new RegExp(`\\b${PAYEE}\\b.*\\b(?:banks? with|held (?:at|with|by)|is (?:at|with))(?! *[a-z])`), 'event.counterparty.bank'],
  [new RegExp(`\\b${PAYEE}(?:'s)? name\\b|\\bname\\b.*\\b${PAYEE}|\\b${PAYEE}\\b.*\\b(?:named|called|name)\\b`), 'event.counterparty.name'],
  [new RegExp(`\\b${PAYEE}(?:'s)? account\\b|\\baccount\\b.*\\b${PAYEE}|\\b${PAYEE}\\b.*\\baccount\\b`), 'event.counterparty.account_id'],
  [/\bmerchant\b.*\b(?:countr\w*|based|located)\b|\bcountry\b.*\bmerchant\b|\bshop\b.*\bcountry\b/, 'event.merchant.country'],
  [/\bmerchant\b.*\b(?:categor\w*|sells?|kind|type)\b|\b(?:categor\w*|sells?|kind|type)\b.*\bmerchant\b/, 'event.merchant.category'],
  [/\bbiller\b|\b(?:kind|type|category|sort) of (?:the )?bill\b|\bbill\b.*\b(?:kind|type|category|for)\b|\bbill\b/, 'event.biller_category'],
  [/\bmerchant\b/, 'event.merchant.id'],
  [/\bremittance\b|\bsource country\b/, 'event.source_country'],
  [/\bsalary\b/, 'event.source'],
  [/\brail\b/, 'event.rail'],
  [/\bagent\b/, 'event.agent_id'],
  [/\bentry mode\b|\bhow the card was used\b|\bcard was used\b/, 'event.entry_mode'],
  [/\breset\b|\bmethod\b/, 'event.method'],
  [/\bverdict\b/, 'event.verdict'],
  [/\blogin\b.*\b(?:work|success|succeed|fail)/, 'event.success'],
  [/\bcard\b(?! (?:payment|transaction|purchase))/, 'event.card_id'],
  [/\b(?:old|previous) device\b|\bdevice before\b/, 'event.old_device_id'],
  [/\bnew device\b|\bdevice after\b/, 'event.new_device_id'],
  [/\bdevice\b/, 'event.device_id'],
  [/\b(?:type|kind) of (?:event|payment|transaction)\b|\bevent type\b/, 'event.type'],
  [/\bamount\b|\bworth\b|\bvalue\b|\btaka\b/, 'event.amount'],
  [/\b(?:city|district|place|location|made (?:in|from)|geo|where)\b/, 'event.geo'],
  [/\bcustomer(?:'s)? (?:id|identifier)\b/, 'event.customer.id'],
  [/\b(?:own|customer's|source|sending) account\b/, 'event.account_id'],
];

const NUMERIC = new Set(['txn.amount_pct_of_monthly_avg', 'txn.hour', 'account.balance', 'event.amount',
  'event.customer.avg_monthly_out', 'event.customer.account_age_days', 'event.customer.last_active_days']);

const HOME = /\b(?:home|usual|normal|regular)\b(?: \w+){0,2} ?(?:city|district|place|area|town|location|base)?\b|\baway from home\b|\bhome\b/;
const AWAY = /\baway\b|\boutside\b|\b(?:different|other) (?:from|than)\b|\bsomewhere (?:else|other)\b|\bdiffers?\b/;
const CONFIRMED = /\bconfirmed\b|\bfraudster\b/;
const PAID_BEFORE = /\b(?:paid|sent)\b.*\b(?:before|earlier|already|previously|in the past)\b|\balready paid\b/;

const KIND_WORDS = KIND_PATTERNS.map(([, w]) => w).join('|');
const TYPE_ONLY = new RegExp(`^(?:(?:if )?(?:it|this|that|the (?:event|payment|transaction|current event|event type|type of (?:the )?event)|this (?:event|payment|transaction|one))(?:'s| is| was| being)?)?(?: (?:not|something other than|equal to|is|one of these:?|one of|any of|either))*\\s*(?:(?:an?|the)\\b)?\\s*(?:${KIND_WORDS})?[.,]?$`);
const TYPE_PREFIX = new RegExp(`^(?:it|this|the (?:event|payment|transaction))(?:'s| is| was) (?:an? )?(?:${KIND_WORDS})\\b`);

const leaf = (fact: string, op: Op): Condition => {
  const node: Leaf = op.op === 'is_missing' ? { fact, op: 'is_missing' } : { fact, op: op.op, value: op.value };
  return op.negated ? { not: node } : node;
};

/** A yes/no meaning: uses the stated comparison, or else true/false from the wording. */
const yesNo = (fact: string, op: Op | undefined, said: boolean): Linked =>
  ({ node: op ? leaf(fact, op) : { fact, op: 'eq', value: said }, cost: 0 });

const allOf = (a: Condition, b: Condition): Condition =>
  ({ all: [...('all' in a && a.all.length ? a.all : [a]), ...('all' in b && b.all.length ? b.all : [b])] });

/**
 * One phrase can hold several facts: "an elderly customer sends 20000 Taka or more online".
 * Enum words next to a comparison are separate facts, so they are split off first.
 */
export function linkPhrase(raw: string, lexer: Lexer): Linked {
  const refs = [...raw.matchAll(/\u27e6(\d+)\u27e7/g)].map((m) => ({ ref: m[0], atom: lexer.atoms[Number(m[1])]! }));
  const enums = refs.flatMap(({ ref, atom }) => (atom.t === 'value' && atom.enumOf ? [{ ref, value: atom.value, fact: atom.enumOf }] : []));
  const hasOp = refs.some(({ atom }) => atom.t === 'op');
  const distinct = new Set(enums.map((e) => e.fact)).size;
  if (enums.length > 0 && distinct === enums.length && (hasOp || distinct > 1)) {
    const extra = hasOp ? enums : enums.slice(0, -1);
    const rest = linkOne(extra.reduce((t, e) => t.replace(e.ref, ' '), raw), lexer);
    if (!rest) return null;
    const nodes: Condition[] = extra.map((e) => ({ fact: e.fact, op: 'eq', value: e.value }));
    return { node: allOf({ all: nodes }, rest.node), cost: rest.cost + 0.3 };
  }
  return linkOne(raw, lexer);
}

function linkOne(raw: string, lexer: Lexer): Linked {
  const text = raw.replace(/^(?:[\s,.:;]|(?:also|that|then|if|when|there|here)\b(?! (?:is|was|are|were|has|have)\b))+/, '').replace(/[\s,.:;]+$/, '');
  const constant = lexer.atomsIn(text).find((a) => a.t === 'constant');
  const p = read(text, lexer);
  const { s } = p;
  if (constant) return p.ops.length ? null : { node: constant.value ? { all: [] } : { any: [] }, cost: s.length > 25 ? 3 : 0 };

  // A loose value acts as "equal to", except the 3 in "after 3 logins", which is the same thing.
  let ops = p.ops;
  if (ops.length === 0 && p.values.length === 1) {
    const v = p.values[0]!;
    ops = [{ t: 'op', op: /\bnot\b|n't\b/.test(s) && !/\bnot paid\b/.test(s) ? 'neq' : 'eq', value: v.value, unit: v.unit, enumOf: v.enumOf }];
  } else if (ops.length === 0 && p.values.length > 1) {
    // "lives in "A" and pays from "B"" is two facts, not a list.
    if (/\u27e7 (?:and|,)(?: [a-z'-]+){2,} \u27e6/.test(text)) return null;
    ops = [{ t: 'op', op: 'in', value: p.values.map((v) => v.value), enumOf: p.values[0]!.enumOf }];
  }

  // "3 or more card payments of 100 Taka or less": one comparison counts, the other filters.
  let filterOp: Op | undefined;
  if (ops.length === 2 && p.window !== undefined) {
    const at = [...text.matchAll(/⟦(\d+)⟧/g)].filter((m) => ops.includes(lexer.atoms[Number(m[1])] as Op));
    const filters = at.map((m) => /\b(?:of|for|worth|each|amounts?|amounts? (?:is|was|of)|whose amount|that (?:is|was|were)|was|were)\s*$/.test(text.slice(0, m.index))
      && !/\bnumber of\s*$/.test(text.slice(0, m.index)));
    const i = filters[0] !== filters[1] ? filters.indexOf(true) : ops.findIndex((o) => o.unit === 'taka');
    if (i < 0) return null;
    filterOp = ops[i];
    ops = [ops[1 - i]!];
  }
  if (ops.length > 1) return null;
  const op = ops[0];
  // A quoted value that no comparison uses means that this is not one single fact.
  const loose = p.ops.length > 0 ? p.values.filter((v) => typeof v.value === 'string') : [];

  // ----- Phrases about the night's history -----
  if (p.window !== undefined) {
    return op ? { node: leaf(windowFeature(p, op, filterOp), op), cost: 0 } : null;
  }
  const latest = /\b(?:latest|last|most recent|previous|newest)\b/.test(s);
  if (op && latest && /\bmemo\b/.test(s)) {
    return { node: leaf(p.types.includes('MFS_CASHOUT') ? 'f.last_out_memo' : 'f.last_memo', op), cost: 0 };
  }
  if (op && (/\bpassword\b/.test(s) || (latest && /\breset\b/.test(s))) && (/\bmethod\b|\bhow\b|\bway\b/.test(s) || isText(op.value))) {
    return { node: leaf(latest || !/\bthis\b/.test(s) ? 'f.last_reset_method' : 'event.method', op), cost: 0 };
  }
  const minutes = op?.unit === 'minute' || /\bminutes?\b/.test(s);
  if (op && (minutes || (/\bsince\b|\bago\b/.test(s) && !/\bdays?\b/.test(s) && op.unit !== 'day'))) {
    const fact = sinceFeature(p);
    if (fact === 'f.mins_since_reset' && loose.length === 1) {
      return { node: { all: [leaf(fact, op), { fact: 'f.last_reset_method', op: 'eq', value: loose[0]!.value }] }, cost: 0.5 };
    }
    if (fact) return { node: leaf(fact, op), cost: loose.length * 4 };
    if (minutes) return { node: leaf(UNDEFINED_FACT, op), cost: 4 };
  }
  if (op && (isText(op.value) || /\bdevice\b/.test(s)) && (DEVICE_CHANGE.test(s) || /\bnew device\b/.test(s))) {
    return { node: leaf('f.new_device', op), cost: 0 };
  }
  // "the payee was never added as a beneficiary" / "has never swapped their SIM": no number at all
  if (op?.op === 'is_missing' && !/\bmemo\b|\bname\b|\bbank\b/.test(s) && /\bsim\b|\bsince\b/.test(s)) {
    const fact = sinceFeature(p);
    if (fact) return { node: leaf(fact, op), cost: 0 };
  }

  // ----- Phrases about the current event -----
  const own = (fact: string): Linked => {
    const node = leaf(fact, op!);
    // "it's a transfer of 50000 Taka or more" also says the event type.
    const alsoType = TYPE_PREFIX.test(s) && (op!.op === 'is_missing' || !/^event\.(?:counterparty|merchant|rail|card|entry|biller|agent)/.test(fact));
    // "... to a payee they have never paid before" says one more fact.
    const newPayee = !fact.startsWith('counterparty.') && NEW_PAYEE.test(s);
    const extra: Condition[] = [];
    if (newPayee) extra.push({ fact: 'counterparty.is_new', op: 'eq', value: true });
    else if (alsoType) extra.push({ fact: 'event.type', op: 'eq', value: p.types[0]! });
    return { node: extra.length ? allOf(node, extra[0]!) : node, cost: loose.length * 4 + extra.length * 0.2 };
  };
  const amountToNewPayee = op && typeof op.value === 'number' && op.unit === 'taka' && NEW_PAYEE.test(s);
  if (amountToNewPayee) return own('event.amount');

  // "the payee is 5000 or more" is nonsense unless the desk says "whether" to test the type.
  const yesNoOp = !op || /\bwhether\b/.test(s) || !['gt', 'gte', 'lt', 'lte'].includes(op.op);
  if (yesNoOp && CONFIRMED.test(s) && new RegExp(`\\b${PAYEE}\\b|fraudster|\\baccount\\b`).test(s)) {
    return yesNo('counterparty.confirmed_fraud', op, !NEGATIVE.test(s));
  }
  if (op?.unit === 'day' || /\bdays?\b/.test(s)) {
    if (/\bfirst\b|\bpaid\b|\bpaying\b/.test(s) && !/\bopen/.test(s)) return op ? own('counterparty.first_seen_days') : null;
  }
  if (op && /\bdate\b.*\bfirst\b|\bfirst\b.*\bdate\b/.test(s)) return own('event.counterparty.first_seen');
  if (yesNoOp && (NEW_PAYEE.test(s) || new RegExp(`\\b${PAYEE}\\b.*\\bnew\\b`).test(s))) {
    const notNew = /\bnot (?:an? )?new\b|n't (?:an? )?new\b/.test(s);
    if (!op || typeof op.value !== 'string') return yesNo('counterparty.is_new', op, !notNew);
  }
  if (PAID_BEFORE.test(s) && (!op || typeof op.value === 'boolean')) {
    // "whether the customer has paid this payee before is false" means the payee is new.
    if (op && typeof op.value === 'boolean') return yesNo('counterparty.is_new', { ...op, value: !op.value }, false);
    return yesNo('counterparty.is_new', undefined, false);
  }
  if (yesNoOp && HOME.test(s) && !isText(op?.value) && !/\bmissing\b/.test(s)) {
    const about = /\bwhether\b|\b(?:made|sent|done|from|in|place|happen\w*|match\w*|is|was|same|event)\b/.test(s);
    const homeItself = op?.op === 'is_missing' && !/\bwhether\b/.test(s) && /^(?:the |their )?(?:customer's )?(?:home|usual)/.test(s);
    if (homeItself) return own('event.customer.home_geo');
    if (about) {
      const away = AWAY.test(s);
      if (op && away && typeof op.value === 'boolean') return yesNo('txn.geo_is_home', { ...op, value: !op.value }, false);
      return yesNo('txn.geo_is_home', op, NEGATIVE.test(s) === away);
    }
  }
  if (op && (HOME.test(s) || /\b(?:customer|they) lives?\b/.test(s)) && isText(op.value)) return own('event.customer.home_geo');
  if (op?.enumOf) return own(op.enumOf);

  if (TYPE_ONLY.test(s) && p.types.length > 0 && !op) {
    const negative = /\bnot\b|other than/.test(s);
    const value = p.types.length === 1 ? p.types[0]! : p.types;
    const ops2 = p.types.length === 1 ? (negative ? 'neq' : 'eq') : (negative ? 'not_in' : 'in');
    return { node: { fact: 'event.type', op: ops2, value }, cost: 0 };
  }

  if (op) {
    if (op.unit === 'hour') return own('txn.hour');
    if (op.unit === 'percent') return own('txn.amount_pct_of_monthly_avg');
    const bare = s.replace(/\b(?:it|is|are|was|also|and|but|that|the|taka|minutes?|still|yet)\b|[^a-z]/g, '');
    if (bare === '') return { node: leaf(SAME_SUBJECT, op), cost: 0.2 };
    if (!/\b(?:score|rating|level|limit|count|number of|how many)\b/.test(s) || /\bnumber of days\b/.test(s)) {
      const numeric = ['gt', 'gte', 'lt', 'lte'].includes(op.op);
      const fact = FIELDS.find(([re, f]) => re.test(s) && (!numeric || NUMERIC.has(f)))?.[1];
      if (fact) return own(fact);
      if (op.unit === 'taka') return own('event.amount');
    }
    return { node: leaf(UNDEFINED_FACT, op), cost: 4 };
  }
  // A statement the table does not define, without any comparison: last resort.
  return s.split(' ').length >= 3 ? { node: { fact: UNDEFINED_FACT, op: 'eq', value: true }, cost: 12 } : null;
}
