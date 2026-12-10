/**
 * Stage 3: finds the grouping of a condition (Rule Language §1.7, "Grouping").
 *
 *   chain  := unit (separator unit)*            joined by "and", or by "or"
 *   unit   := NOT unit | "both" unit "and" unit | "either" unit ("or" unit)+
 *           | HEADER list | "(" chain ")" | leaf
 *
 * English lets one sentence split in several ways, so every reading gets a cost and
 * the cheapest one that uses the whole text wins. Phrases that link to a keyword are
 * free and unknown phrases are expensive. That is what finds the right split.
 */
import type { Condition } from './ast.js';
import type { Token } from './lexer.js';

type Group = 'all' | 'any';
interface Reading { node: Condition; cost: number }
type Readings = Map<number, Reading>; // end position -> cheapest reading
export type LeafLinker = (phrase: string) => Reading | null;

interface Separator { next: number; conj: 'and' | 'or' | null; comma: boolean; semi: boolean; soft: boolean }

const make = (group: Group, items: Condition[]): Condition =>
  (items.length === 1 ? items[0]! : group === 'all' ? { all: items } : { any: items });

const keep = (out: Readings, end: number, r: Reading): void => {
  const old = out.get(end);
  if (!old || r.cost < old.cost - 1e-9) out.set(end, r);
};

export function parseCondition(tokens: Token[], link: LeafLinker): Reading | null {
  const units = new Map<number, Readings>();
  const leaves = new Map<string, Reading | null>();

  const separator = (i: number): Separator | null => {
    const sep: Separator = { next: i, conj: null, comma: false, semi: false, soft: false };
    for (; sep.next < tokens.length; sep.next += 1) {
      const k = tokens[sep.next]!.k;
      if (k === 'comma') sep.comma = true;
      else if (k === 'semi') sep.semi = true;
      else if ((k === 'and' || k === 'or') && sep.conj === null) sep.conj = k;
      else if (k === 'soft' && sep.next === i) { sep.soft = true; sep.next += 1; break; }
      else if (k !== 'item') break;
    }
    return sep.next === i ? null : sep;
  };

  const leaf = (i: number, out: Readings): void => {
    const words: string[] = [];
    let cost = 0;
    let depth = 0;
    for (let j = i; j < tokens.length; j += 1) {
      const t = tokens[j]!;
      if (t.k === 'not' || t.k === 'header' || t.k === 'semi' || t.k === 'item') break;
      if (t.k === 'open') depth += 1;
      if (t.k === 'close' && (depth -= 1) < 0) break;
      words.push(t.s);
      if (depth === 0 && t.k === 'comma') cost += 1.5;
      if (depth === 0 && (t.k === 'and' || t.k === 'or')) cost += 2.5;
      if (t.k === 'both' || t.k === 'either') cost += 4;
      if (depth > 0 || t.k === 'comma' || t.k === 'and' || t.k === 'or') continue;
      const phrase = words.join(' ');
      if (!leaves.has(phrase)) leaves.set(phrase, link(phrase));
      const r = leaves.get(phrase);
      // "the hour is 3, the payee is new": nothing after the connector belongs to the comparison.
      const tail = phrase.split(/ (?:,|and|or|but|while) /);
      const loose = cost > 0 && !tail.at(-1)!.includes('\u27e6') ? 3 : 0;
      if (r) keep(out, j + 1, { node: r.node, cost: r.cost + cost + loose });
    }
  };

  /** Items joined by one group word. `count` is the number of items announced, if any. */
  const list = (start: number, group: Group, o: { count?: number; tight?: boolean; min: number; join: number }): Readings => {
    const conj = group === 'all' ? 'and' : 'or';
    const out: Readings = new Map();
    interface State { i: number; items: Condition[]; cost: number; closed: boolean; commas: boolean; semis: boolean }
    let states: State[] = [];
    const first = separator(start);
    for (const [end, r] of unit(first && !first.soft && !first.conj ? first.next : start)) {
      states.push({ i: end, items: [r.node], cost: r.cost, closed: false, commas: false, semis: false });
    }
    while (states.length > 0) {
      const next = new Map<string, State>();
      for (const s of states) {
        const n = s.items.length;
        if (n >= o.min) {
          let cost = s.cost;
          if (n > 1 && !s.closed) cost += 2;
          if (s.commas && s.semis) cost += 1.5;
          if (o.count !== undefined && o.count !== n) cost += 5 * Math.abs(o.count - n);
          keep(out, s.i, { node: make(group, s.items), cost });
        }
        const sep = separator(s.i);
        if (!sep || sep.next >= tokens.length || (sep.conj && sep.conj !== conj)) continue;
        if (o.tight && (sep.conj === null || sep.comma || sep.semi)) continue;
        if (sep.soft && group === 'any') continue;
        for (const [end, r] of unit(sep.next)) {
          const state: State = {
            i: end, items: [...s.items, r.node],
            cost: s.cost + r.cost + (o.join && !sep.comma && !sep.semi ? o.join + 0.5 : o.join) + (sep.soft ? 1 : 0) + (s.closed && !sep.soft ? 0.05 : 0),
            closed: s.closed || sep.conj !== null || sep.soft,
            commas: s.commas || (sep.comma && !sep.semi), semis: s.semis || sep.semi,
          };
          const key = `${end}|${state.items.length}|${state.closed}|${state.commas}|${state.semis}`;
          const old = next.get(key);
          if (!old || state.cost < old.cost) next.set(key, state);
        }
      }
      states = [...next.values()];
    }
    return out;
  };

  const unit = (i: number): Readings => {
    const known = units.get(i);
    if (known) return known;
    const out: Readings = new Map();
    units.set(i, out);
    const t = tokens[i];
    if (!t) return out;
    const add = (rs: Readings, extra = 0, wrap = (n: Condition) => n) => {
      for (const [end, r] of rs) keep(out, end, { node: wrap(r.node), cost: r.cost + extra });
    };
    if (t.k === 'not') {
      const skip = tokens[i + 1]?.k === 'comma' ? i + 2 : i + 1;
      const not = (n: Condition): Condition => ({ not: n });
      add(unit(skip), 0, not);
      // "it is not the case that A and B": with no comma, the group belongs to the "not",
      // unless a surrounding both/either needs B for itself.
      add(list(skip, 'all', { tight: true, min: 2, join: 0 }), 0.4, not);
      add(list(skip, 'any', { tight: true, min: 2, join: 0 }), 0.4, not);
    } else if (t.k === 'both') {
      add(list(i + 1, 'all', { count: 2, min: 2, join: 0 }));
    } else if (t.k === 'either') {
      add(list(i + 1, 'any', { min: 2, join: 0 }));
      add(unit(i + 1), 0.5); // "either a transfer or a card payment" is already one phrase
    } else if (t.k === 'header') {
      add(list(i + 1, t.group, { count: t.count, min: 1, join: 0 }));
    } else {
      if (t.k === 'open') {
        for (const [end, r] of chain(i + 1)) if (tokens[end]?.k === 'close') keep(out, end + 1, r);
      }
      leaf(i, out);
    }
    return out;
  };

  const chain = (i: number): Readings => {
    const out = new Map(list(i, 'all', { min: 1, join: 0.1 }));
    for (const [end, r] of list(i, 'any', { min: 2, join: 0.3 })) keep(out, end, r);
    return out;
  };

  while (tokens.length > 0 && ['comma', 'semi', 'and', 'soft'].includes(tokens.at(-1)!.k)) tokens.pop();
  return chain(0).get(tokens.length) ?? null;
}
