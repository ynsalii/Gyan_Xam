/** Condition evaluation: Rule Language §1.3 and §1.4. Never throws. */
import type { CompiledRule, Condition, Leaf, Scalar } from './ast.js';

export type FactReader = (fact: string) => Scalar | undefined;

const fold = (s: string): string => s.normalize('NFC').toLowerCase().normalize('NFC');

function evalLeaf({ op, value }: Leaf, fact: Scalar | undefined): boolean {
  const missing = fact === undefined || fact === null;
  if (op === 'is_missing') return missing;
  // Missing facts and type mismatches make every other operator false, even neq and not_in.
  if (missing) return false;
  switch (op) {
    case 'eq': return fact === value;
    case 'neq': return typeof fact === typeof value && fact !== value;
    case 'in': return Array.isArray(value) && value.includes(fact);
    case 'not_in': return Array.isArray(value) && !value.includes(fact);
    case 'contains_any':
      return typeof fact === 'string' && Array.isArray(value)
        && value.some((v) => typeof v === 'string' && fold(fact).includes(fold(v)));
  }
  if (typeof fact !== 'number' || typeof value !== 'number') return false;
  switch (op) {
    case 'gt': return fact > value;
    case 'gte': return fact >= value;
    case 'lt': return fact < value;
    case 'lte': return fact <= value;
  }
}

export function evaluate(c: Condition, read: FactReader): boolean {
  if ('all' in c) return c.all.every((x) => evaluate(x, read));
  if ('any' in c) return c.any.some((x) => evaluate(x, read));
  if ('not' in c) return !evaluate(c.not, read);
  return evalLeaf(c, read(c.fact));
}

/** Rules that match, in evaluation order, honouring stop flags. */
export function matchRules(rules: CompiledRule[], read: FactReader): CompiledRule[] {
  const matched: CompiledRule[] = [];
  for (const rule of rules) {
    if (!evaluate(rule.when, read)) continue;
    matched.push(rule);
    if (rule.stop) break;
  }
  return matched;
}
