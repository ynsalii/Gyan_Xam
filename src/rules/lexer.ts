/**
 * Stage 2: hides the "and", "or" and "," that belong INSIDE a phrase
 * ("1 or more", "missing or null", a list of values, the four payment kinds).
 * Each such phrase becomes one atom ⟦n⟧, so the connectors that remain are the
 * ones that build the condition.
 */
import type { EventType } from '../api/validation.js';
import type { Operator, Scalar } from './ast.js';

export type Atom =
  | { t: 'value'; value: Scalar; unit?: string; enumOf?: string }
  | { t: 'op'; op: Operator; value?: Scalar | Scalar[]; unit?: string; enumOf?: string; negated?: boolean }
  | { t: 'kinds'; types: EventType[] }
  | { t: 'window'; minutes: number }
  | { t: 'current'; included: boolean }
  | { t: 'constant'; value: boolean }
  | { t: 'not' }
  | { t: 'header'; group: 'all' | 'any'; count?: number };

export type Token =
  | { k: 'text'; s: string }
  | { k: 'comma' | 'semi' | 'and' | 'or' | 'both' | 'either' | 'item' | 'open' | 'close' | 'soft'; s: string }
  | { k: 'not' } | { k: 'header'; group: 'all' | 'any'; count?: number };

export const KIND_PATTERNS: [EventType, string][] = [
  ['TRANSFER', '(?:money |bank )?transfers?'],
  ['MFS_CASHOUT', '(?:mfs |mobile financial services? )?cash[- ]?outs?'],
  ['CARD_TXN', 'card (?:payment|transaction|purchase)s?'],
  ['BILL_PAY', 'bill payments?'],
  ['LOGIN', '(?:login|log-in)(?: attempt)?s?'],
  ['SALARY_CREDIT', 'salary credits?'],
  ['REMITTANCE_IN', '(?:incoming )?remittances?'],
  ['SIM_SWAP', 'sim swaps?'],
  ['DEVICE_CHANGE', 'device changes?'],
  ['PASSWORD_RESET', 'password resets?'],
  ['BENEFICIARY_ADD', 'beneficiary adds?'],
  ['ANALYST_VERDICT', 'analyst verdicts?'],
];
const KIND = `(?:${KIND_PATTERNS.map(([, p]) => p).join('|')})`;

/** Event types named in a phrase. */
export function kindsIn(s: string): EventType[] {
  return KIND_PATTERNS.filter(([, p]) => new RegExp(`\\b${p}\\b`).test(s)).map(([t]) => t);
}

const NUMBER_WORDS: Record<string, number> = { two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8 };
const A = '⟦\\d+⟧'; // one atom
const THIS = '(?:this|the current|the present|it\\b)(?: (?:very )?(?:one|event|payment|transaction|login|card payment|bill payment|mfs cash-out|cash-out|transfer|cashout))?';

/** The same, as the subject of a sentence. "it" is left out: "it is not the case that ...". */
const THIS_ONE = THIS.replace('|it\\b', '');

const ENUMS: [RegExp, string, string][] = [
  [/\bnpsb\b/g, 'event.rail', 'NPSB'], [/\bbeftn\b/g, 'event.rail', 'BEFTN'], [/\brtgs\b/g, 'event.rail', 'RTGS'],
  [/\b(?:the )?internal(?: rail)?\b/g, 'event.rail', 'INTERNAL'],
  [/\b(?:an? )?students?\b/g, 'event.customer.segment', 'STUDENT'],
  [/\bsalaried\b/g, 'event.customer.segment', 'SALARIED'],
  [/\b(?:an? )?business(?:es)?\b/g, 'event.customer.segment', 'BUSINESS'],
  [/\belderly\b/g, 'event.customer.segment', 'ELDERLY'],
  [/\b(?:an? )?(?:expat(?:riate)?)[ -_]?famil(?:y|ies)\b/g, 'event.customer.segment', 'EXPAT_FAMILY'],
  [/\b(?:the )?general(?= (?:segment|customer|public|group)|$|[ ,.;](?!public))/g, 'event.customer.segment', 'GENERAL'],
  [/\b18(?:-| to | through )25\b/g, 'event.customer.age_band', '18-25'],
  [/\b26(?:-| to | through )35\b/g, 'event.customer.age_band', '26-35'],
  [/\b36(?:-| to | through )45\b/g, 'event.customer.age_band', '36-45'],
  [/\b46(?:-| to | through )59\b/g, 'event.customer.age_band', '46-59'],
  [/\b60\+|\b60 (?:years )?(?:or|and) (?:older|over|above)\b|(?<=\b(?:aged?|age band(?: is| of)?|age is|old) )(?:at least 60|60(?: years)? or more)\b|\b60 (?:years )?or more(?= years old| in age)/g, 'event.customer.age_band', '60+'],
  [/\bonline\b/g, 'event.entry_mode', 'ONLINE'],
  [/\b(?:pos\b|(?:an? |the )?(?:physical )?point[- ]of[- ]sale)(?: terminal| machine)?/g, 'event.entry_mode', 'POS'],
];

export class Lexer {
  readonly atoms: Atom[] = [];

  add(atom: Atom): string { this.atoms.push(atom); return `⟦${this.atoms.length - 1}⟧`; }

  atomsIn(s: string): Atom[] {
    return [...s.matchAll(/⟦(\d+)⟧/g)].map((m) => this.atoms[Number(m[1])]!);
  }

  /** Quoted values are kept exactly. Everything else is compared in lower case. */
  maskQuotes(text: string): string {
    return text.replace(/["“”„«»]([^"“”„«»]*)["“”„«»]/g, (_m, value: string) => ` ${this.add({ t: 'value', value })} `)
      .toLowerCase().replace(/[’‘`]/g, "'").replace(/[‐‑–−](?=\d)/g, '-').replace(/[‐‑]/g, '-')
      .replace(/\s+/g, ' ').trim();
  }

  private values(list: string): { value: Scalar[]; enumOf?: string } {
    const atoms = this.atomsIn(list).filter((a) => a.t === 'value');
    return { value: atoms.map((a) => a.value), enumOf: atoms.find((a) => a.enumOf)?.enumOf };
  }

  /** Rewrites a condition until every inner connector is inside an atom. */
  mask(condition: string): string {
    let s = ` ${condition} `;
    const sub = (re: RegExp, fn: (...g: string[]) => string) => { s = s.replace(re, (...a) => fn(...(a as string[]))); };
    const op = (o: Operator, value?: Scalar | Scalar[], more: object = {}) => ` ${this.add({ t: 'op', op: o, value, ...more })} `;

    // Phrases that only link sentences.
    sub(/\b(?:and )?on top of (?:(?:both|all|either|any) (?:of )?)?(?:those|that|this|these|it|them)\b,?/g, (m) => (m.startsWith('and') ? 'and ' : ''));
    sub(/\bin addition(?: to (?:(?:both|all) (?:of )?)?(?:those|that|this|these))?,?|\bat the same time,?|\bfurthermore,?|\badditionally,?|\bbesides(?: that)?,/g, () => '');
    sub(/\(?,?\s*\b(?:with )?both ends (?:of (?:the|that) window )?(?:are |being )?(?:included|count(?:ed|ing)?)\)?/g, () => '');
    // contains_any always ignores case, so the remark can go, wherever it stands.
    sub(/\s*[,(]?\s*\b(?:ignoring|regardless of|whatever the|no matter the)(?: upper(?: and|\/| or) lower)?(?: the)?(?: letter)? case\b\)?/g, () => '');
    // "any of these appears in the memo: ..." is "the memo contains any of these: ..."
    sub(/\b(?:any|any one|at least one|one) of (?:these|the following)(?: \w+)? (?:(?:is|are) (?:found |present )?|appears? |occurs? |shows? up )(?:in|inside|within) ((?:the|that|its|their) [^:\u27e6]{3,80}?)\s*:/g, (_m, where) => `${where} contains any of these:`);
    sub(/\bat least 1 of\b|\b1 or more of\b|\bany 1 of\b/g, () => 'at least one of');
    sub(/\b(city|town|place) or (?:district|city|area)\b/g, (_m, w) => w);
    sub(/\bas well as\b|\btogether with\b|\balong with\b|\bplus\b/g, () => 'and');

    // Does the current event count?
    const cur = (included: boolean) => () => ` ${this.add({ t: 'current', included })} `;
    // The closing comma goes too when the sentence continues: "..., counting this one, is 3 or more".
    const end = '\\)?(?:\\s*,(?=\\s*(?:is|are|was|were|has|have|had|adds?|totals?|comes?|amounts?|equals?|reach\\w*|sums?)\\b))?';
    sub(new RegExp(`\\s*,?\\s*\\(?(?:and |but )?(?:(?:not|without) (?:counting|including|count)|excluding|leaving out|leaving aside|leaving|ignoring|apart from|aside from|other than|does not include|not) ${THIS}(?: itself| out| aside)?${end}`, 'g'), cur(false));
    sub(new RegExp(`\\s*,?\\s*\\(?(?:and |but |with |where )?${THIS_ONE}(?: itself)? (?:(?:does|do|is|should) not|doesn't|isn't|not|left out|excluded)(?: be)?(?: counted| count| included| counting)?${end}`, 'g'), cur(false));
    sub(new RegExp(`\\s*,?\\s*\\(?(?:and |but )?(?:also |even )?(?:counting|including|adding|inclusive of|together with|and including) ${THIS}(?: itself)?(?: too| as well)?${end}`, 'g'), cur(true));
    sub(new RegExp(`\\s*,?\\s*\\(?(?:and |but |with |where )?${THIS_ONE}(?: itself)? (?:(?:also |is |being |is also )*(?:counts|counted|included|counting))(?: too| as well| if it qualifies)*${end}`, 'g'), cur(true));

    // Time windows: "in the 45 minutes before this event".
    sub(new RegExp(`(?:\\b(?:in|over|during|within|across|for|from|inside) )?\\b(?:the|a|any|these|those)(?: same)?(?: last| past| previous| preceding| prior)? (\\d+)[ -]minutes?(?: window| period| stretch)?(?: (?:just |right |immediately |directly )?(?:before|leading up to|preceding|prior to|ending (?:at|with|in)|up to|running up to|until)( and including)?(?: ${THIS})?)?`, 'g'),
      (_m, n, inc) => ` ${this.add({ t: 'window', minutes: Number(n) })} ${inc ? this.add({ t: 'current', included: true }) : ''} `);
    sub(/\b(?:in|during|over) (?:last|past|previous) (\d+) minutes?\b/g, (_m, n) => ` ${this.add({ t: 'window', minutes: Number(n) })} `);

    // Lists of event kinds, with or without parentheses.
    const kindList = `((?:an? )?${KIND}(?:\\s*(?:,|\\bor\\b|\\band\\b)+\\s*(?:an? )?${KIND})*)`;
    const kindOp = (o: Operator) => (_m: string, list: string) => op(o, kindsIn(list), { enumOf: 'event.type' });
    sub(new RegExp(`\\b(?:is|was) none of(?: these| the following)?(?: \\w+)?:?\\s*${kindList}`, 'g'), kindOp('not_in'));
    sub(new RegExp(`\\b(?:is|was) (?:any )?(?:one|any) of(?: these| the following)?(?: \\w+)?:?\\s*${kindList}`, 'g'), kindOp('in'));
    const item = `(?:(?:an?|the|any|or|and) )?${KIND}`;
    sub(new RegExp(`\\(\\s*(?:that is,? |i\\.e\\.,? |meaning |any of |either |whether |counting |including )*(${item}(?:\\s*(?:,|/|\\bor\\b|\\band\\b)+\\s*${item})*)\\s*\\)`, 'g'),
      (_m, list) => ` ${this.add({ t: 'kinds', types: kindsIn(list) })} `);
    sub(new RegExp(`\\b(?:either )?(${KIND}(?:\\s*,\\s*(?:(?:an?|the) )?${KIND})*\\s*,?\\s*(?:and|or|and/or)\\s+(?:(?:an?|the) )?${KIND})\\b`, 'g'),
      (_m, list) => ` ${this.add({ t: 'kinds', types: kindsIn(list) })} `);

    // Single values.
    for (const [re, enumOf, value] of ENUMS) sub(re, () => ` ${this.add({ t: 'value', value, enumOf })} `);
    sub(new RegExp(`\\bthe (?:exact )?(?:string|text|word|value|boolean)(?: value)? (${A}|true|false|null)`, 'g'), (_m, v) => v);
    sub(/\bthe (?:whole |plain )?number (-?\d+)\b/g, (_m, n) => ` ${this.add({ t: 'value', value: Number(n) })} `);
    sub(/\b(?:the (?:boolean|value) )?(true|false)\b(?! that)(?!\s*:)/g, (_m, b) => ` ${this.add({ t: 'value', value: b === 'true' })} `);

    // Empty lists and groups, before their parts are read as values.
    const TRUTH = `(?:\\s*,?\\s*\\(?(?:which|and that|that) (?:is|are) (?:always|never) (?:true|met|${A})\\)?)?`;
    const COND = '(?:conditions?|checks?|things?|requirements?)';
    const MET = `(?:\\s+(?:is|are|being|hold|holds)(?: all)?(?: met| ${A}| satisfied| true)?)?`;
    sub(new RegExp(`\\b(?:all|every one|each)(?: \\w+)? of an empty (?:list|group|set) of ${COND}${MET}${TRUTH}`, 'g'), () => ` ${this.add({ t: 'constant', value: true })} `);
    sub(new RegExp(`\\b(?:at least one|any one|any|one|either)(?: \\w+)? of an empty (?:list|group|set) of ${COND}${MET}${TRUTH}`, 'g'), () => ` ${this.add({ t: 'constant', value: false })} `);
    const EMPTY = `an empty (?:list|set)(?: of [\\w ]+?)?(?=\\s*(?:[,.;:)]|$|which|and\\b|or\\b))${TRUTH}`;
    const IGNORING = '(?:\\s*[,(]?\\s*(?:ignoring|regardless of|whatever the)(?: upper(?: and|/| or) lower)?(?: the)?(?: letter)? case\\)?)?';
    const CONTAINS = '\\b(?:contains?|containing|includes?|including|has|mentions?)\\s+(?:any|at least one|one)(?: one)? of';
    sub(new RegExp(`${CONTAINS}${IGNORING}[\\s,]*${EMPTY}${IGNORING}`, 'g'), () => op('contains_any', []));
    const BE = '(?:\\b(?:is|are|was|were|be|being)\\s+|\'s\\s+)?';
    sub(new RegExp(`${BE}\\bnone of ${EMPTY}`, 'g'), () => op('not_in', []));
    sub(new RegExp(`${BE}\\b(?:any )?(?:one|any) of ${EMPTY}`, 'g'), () => op('in', []));

    // Lists of values.
    // A number belongs to a list only if the list goes on or ends after it: not "and 3 or more ...".
    const NUM = "-?\\d+(?!\\d)(?=\\s*(?:[,;.:)]|$|and\\b|or\\b(?! (?:more|less|fewer|later|earlier|older)\\b)|taka\\b(?! or)))";
    const VAL = `(?:(?:by |via |aged |at |the number |an? )?(?:${A}|${NUM}|null\\b)(?:\\s(?:customers?|segment|years old|taka|minutes|payments?|transfers?)\\b)?)`;
    const LIST = `(${VAL}(?:\\s*(?:,\\s*(?:or|and)?|\\bor\\b|\\band\\b|/|;)\\s*${VAL})*)`;
    const THESE = '(?:\\s+(?:these|the following|the|those))?(?:\\s+(?:\\d+(?=\\s+(?!or\\b|and\\b|taka\\b|minutes?\\b)[a-z])|two|three|four|five|six|one))?(?:\\s+(?:values?|words?|strings?|texts?|terms?|phrases?|pieces of text|places?|names?|categories|countries|cities|methods|rails?|segments?|age bands?|hours?|numbers?|banks?|merchants?|accounts?|devices?|agents?))?';
    const listOp = (o: Operator) => (m: string, list: string) => {
      // Bare numbers in a list become values first.
      const masked = list.replace(/⟦\d+⟧|-?\d+|null/g, (x) =>
        (x.startsWith('⟦') ? x : this.add({ t: 'value', value: x === 'null' ? null : Number(x) })));
      if (this.atomsIn(masked).some((a) => a.t !== 'value')) return m;
      const { value, enumOf } = this.values(masked);
      return op(o, value, { enumOf });
    };
    sub(new RegExp(`${CONTAINS}${THESE}(?: (?:in|inside) it)?${IGNORING}\\s*:?\\s*${LIST}${IGNORING}`, 'g'), listOp('contains_any'));
    sub(new RegExp(`\\b(?:contains?|containing)(?: the)?(?: words?| text)?${IGNORING}\\s*:?\\s*${LIST}${IGNORING}`, 'g'), listOp('contains_any'));
    sub(new RegExp(`${BE}\\b(?:none of|not (?:any |one )?(?:one )?of|not in)${THESE}\\s*:?\\s*${LIST}`, 'g'), listOp('not_in'));
    sub(new RegExp(`${BE}\\b(?:any one of|one of|any of|either of|in the list)${THESE}\\s*:?\\s*${LIST}`, 'g'), listOp('in'));

    sub(/(?:\b(?:is|are|was)\s+)?\bnot (?:either )?(?:missing or null|null or missing)\b/g, () => op('is_missing', undefined, { negated: true }));
    sub(/(?:\b(?:is|are|was)\s+)?(?:either )?\b(?:missing or null|null or missing|missing|absent)\b/g, () => op('is_missing'));

    // Numeric boundaries.
    const UNIT = '(?:\\s*(taka|minutes?|percent|per cent|%|days?|times?|hours?|o\'clock)(?![a-z]))?';
    const AGO = '(?:\\s+(ago|old|earlier|before))?';
    const cmp = (o: Operator) => (_m: string, n: string, unit?: string, ago?: string) =>
      `${op(o, Number(n), { unit: unit?.replace(/s$/, '') })}${ago ?? ''} `;
    const N = '(-?\\d+)';
    const BE2 = '(?:\\b(?:is|are|was|were)\\s+)?';
    sub(new RegExp(`${BE2}(?:\\bat least|\\bno less than|\\bno fewer than|\\bnot less than|\\bgreater than or equal to)\\s+${N}${UNIT}${AGO}`, 'g'), cmp('gte'));
    sub(new RegExp(`${BE2}(?:\\bno more than|\\bat most|\\bnot more than|\\bless than or equal to)\\s+${N}${UNIT}${AGO}`, 'g'), cmp('lte'));
    sub(new RegExp(`${BE2}(?:\\bmore than|\\bgreater than|\\blarger than|\\bhigher than)\\s+${N}${UNIT}${AGO}`, 'g'), cmp('gt'));
    sub(new RegExp(`${BE2}(?:\\bless than|\\bfewer than|\\bsmaller than|\\blower than)\\s+${N}${UNIT}${AGO}`, 'g'), cmp('lt'));
    // Without a unit, only a clock hour is "later" or "earlier".
    sub(new RegExp(`(?<![\\w-])${N}\\s+or\\s+(later|earlier)\\b`, 'g'), (_m, n, w) => op(w === 'later' ? 'gte' : 'lte', Number(n), { unit: 'hour' }));
    sub(new RegExp(`${BE2}(?<![\\w-])${N}${UNIT}${AGO}\\s+or\\s+(?:more|later|older|longer|higher|greater)\\b`, 'g'), cmp('gte'));
    sub(new RegExp(`${BE2}(?<![\\w-])${N}${UNIT}${AGO}\\s+or\\s+(?:less|fewer|earlier|lower|smaller)\\b`, 'g'), cmp('lte'));
    // "more than the string "7000"": the type is wrong on purpose, and the operator must stay.
    const typed = (o: Operator) => (m: string, ref: string) => {
      const a = this.atomsIn(ref)[0]!;
      return a.t === 'value' && !a.enumOf ? op(o, a.value) : m;
    };
    sub(new RegExp(`${BE2}\\bat least\\s+(${A})`, 'g'), typed('gte'));
    sub(new RegExp(`${BE2}\\b(?:no more than|at most)\\s+(${A})`, 'g'), typed('lte'));
    sub(new RegExp(`${BE2}\\bmore than\\s+(${A})`, 'g'), typed('gt'));
    sub(new RegExp(`${BE2}\\bless than\\s+(${A})`, 'g'), typed('lt'));
    sub(new RegExp(`${BE2}(${A})\\s+or\\s+more\\b`, 'g'), typed('gte'));
    sub(new RegExp(`${BE2}(${A})\\s+or\\s+less\\b`, 'g'), typed('lte'));
    // "2 failed logins or more"
    const wordy = (o: Operator) => (_m: string, n: string, words: string) => `${op(o, Number(n))}${words} `;
    sub(new RegExp(`(?<![\\w-])${N}((?: (?!and\\b|or\\b)[a-z-]+){1,5}) or more\\b`, 'g'), wordy('gte'));
    sub(new RegExp(`(?<![\\w-])${N}((?: (?!and\\b|or\\b)[a-z-]+){1,5}) or (?:less|fewer)\\b`, 'g'), wordy('lte'));

    // Equality. Any other number or null is a plain value.
    sub(/(?<![\w⟦-])(-?\d+)(?![\d⟧)])(?:\s*(taka|minutes?|percent|%|days?|times?)(?![a-z]))?/g, (_m, n, unit) =>
      ` ${this.add({ t: 'value', value: Number(n), unit: unit?.replace(/s$/, '') })} `);
    sub(/\bnull\b/g, () => ` ${this.add({ t: 'value', value: null })} `);
    const single = (o: Operator) => (m: string, ref: string) => {
      const a = this.atomsIn(ref)[0]!;
      return a.t === 'value' ? op(o, a.value, { unit: a.unit, enumOf: a.enumOf }) : m;
    };
    sub(new RegExp(`(?:\\b(?:is|are|was|were|has|does)\\s+)?(?:\\bnot (?:exactly )?equal(?: to)?|\\b(?:something |anything |someone |somewhere )?other than|\\b(?:is|was|are)n't(?: equal to)?|\\bdoesn't equal|\\b(?:is|was|are) not(?: exactly)?|\\bdiffer(?:s|ent)? from)(?: an?| the| by| in)?\\s+(${A})`, 'g'), single('neq'));
    sub(new RegExp(`(?:\\b(?:is|are|was|were|be)\\s+)?(?:\\bequal to|\\bequals?|\\bexactly(?: equal to)?|\\bthe same as)(?: an?| the)?\\s+(${A})`, 'g'), single('eq'));
    sub(new RegExp(`\\b(?:is|are|was|were)\\s+(${A})`, 'g'), single('eq'));

    // Structure words.
    sub(/\b(?:it is|it's|it isn't|it must|that is)?\s*(?:not )?(?:be )?(?:the case|true) that\b/g, (m) => (/not|n't/.test(m) ? ` ${this.add({ t: 'not' })} ` : ' '));
    const header = (group: 'all' | 'any') => (m: string) => {
      const word = /\b(two|three|four|five|six|seven|eight)\b/.exec(m)?.[1];
      const digit = this.atomsIn(m).find((a) => a.t === 'value' && typeof a.value === 'number');
      const count = word ? NUMBER_WORDS[word] : digit?.t === 'value' ? Number(digit.value) : /\bboth\b/.test(m) ? 2 : undefined;
      return ` ${this.add({ t: 'header', group, count })} `;
    };
    const HEAD = `(?:[a-z' -]|${A}|,(?= ))`;
    sub(new RegExp(`\\b(?:at least one|any one|any|either one|either|one)\\b(?: or more)? of (?!an empty)(?:${HEAD}){0,90}?:`, 'g'), header('any'));
    sub(new RegExp(`\\b(?:all|each|every one|every|both)\\b(?: (?:two|three|four|five|six|seven|eight|${A}))? of (?!an empty)(?:${HEAD}){0,90}?:`, 'g'), header('all'));
    sub(new RegExp(`\\b(?:(?:all|these|the|the following|both) )*(?:two|three|four|five|six|seven|eight|${A}|all|both|these|the following) (?:things|conditions|signs|facts|checks|points|circumstances|statements|requirements|are|hold|apply)\\b(?:${HEAD}){0,90}?:`, 'g'), header('all'));
    return s.replace(/\s+/g, ' ').trim();
  }

  tokenize(masked: string): Token[] {
    const out: Token[] = [];
    const re = /⟦\d+⟧|\(\s*(?:⟦\d+⟧|[a-h]|i{1,3}|iv|v)\s*\)(?=\s)|\bfirst(?:ly)?,|\bsecond(?:ly)?,|\bthird(?:ly)?,|\bfinally,|[(),;:.—–•]|\s-\s|[^\s(),;:.—–•⟦]+/g;
    const push = (k: Exclude<Token['k'], 'text' | 'not' | 'header'>, s: string) => out.push({ k, s });
    for (const [s] of masked.matchAll(re)) {
      const atom = /^⟦\d+⟧$/.test(s) ? this.atomsIn(s)[0] : undefined;
      if (atom?.t === 'not') out.push({ k: 'not' });
      else if (atom?.t === 'header') out.push({ k: 'header', group: atom.group, count: atom.count });
      else if (s === ';') push('semi', s);
      else if (/^[,:.—–]$|^\s-\s$/.test(s)) push('comma', s);
      else if (/^\(.+\)$/.test(s) || /^(?:first|second|third|finally)/.test(s) && s.endsWith(',') || s === '•') push('item', s);
      else if (s === '(') push('open', s);
      else if (s === ')') push('close', s);
      else if (s === 'and' || s === 'but' || s === 'while') push('and', s);
      else if (s === 'or') push('or', s);
      else if (s === 'both') push('both', s);
      else if (s === 'either') push('either', s);
      else if (['with', 'whose', 'where', 'when', 'who', 'that', 'made', 'sent'].includes(s)) push('soft', s);
      else {
        const last = out.at(-1);
        if (last?.k === 'text') last.s += ` ${s}`;
        else out.push({ k: 'text', s });
      }
    }
    return out;
  }
}
