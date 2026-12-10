/** The exact rule language of Rule Language §1.1. */
export type Scalar = string | number | boolean | null;
export type Operator =
  | 'eq' | 'neq' | 'gt' | 'gte' | 'lt' | 'lte' | 'in' | 'not_in' | 'contains_any' | 'is_missing';

export interface Leaf { fact: string; op: Operator; value?: Scalar | Scalar[] }
export type Condition = Leaf | { all: Condition[] } | { any: Condition[] } | { not: Condition };

export type Decision = 'APPROVE' | 'HOLD' | 'DECLINE';
export interface Outcome { decision: Decision; reason: string; freeze: boolean }
export interface RuleMeaning { when: Condition; then: Outcome; stop: boolean }
export interface CompiledRule extends RuleMeaning { id: string }

export interface CompiledRuleset {
  default: { decision: Decision; reason: string };
  /** Enabled rules only, already in evaluation order. */
  rules: CompiledRule[];
  /** Every built-in fact and feature the enabled rules read. */
  reportedFacts: string[];
}

/** Stands for anything the keyword table does not define. It is always missing. */
export const UNDEFINED_FACT = 'undefined';

export function factsIn(c: Condition): string[] {
  if ('all' in c) return c.all.flatMap(factsIn);
  if ('any' in c) return c.any.flatMap(factsIn);
  if ('not' in c) return factsIn(c.not);
  return [c.fact];
}
