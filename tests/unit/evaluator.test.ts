import { expect, it } from 'vitest';
import type { Condition, Operator, Scalar } from '../../src/rules/ast.js';
import { evaluate } from '../../src/rules/evaluator.js';

const test = (fact: Scalar | undefined, op: Operator, value?: Scalar | Scalar[]) => evaluate({ fact: 'x', op, value }, () => fact);

it.each<[Scalar | undefined, Operator, Scalar | Scalar[] | undefined, boolean]>([
  [5, 'eq', 5, true], [5, 'eq', '5', false], [true, 'eq', 1, false], ['a', 'eq', 'A', false], ['a ', 'eq', 'a', false],
  [5, 'neq', 6, true], [5, 'neq', '6', false], [true, 'neq', 1, false], [null, 'neq', 5, false], [undefined, 'neq', 5, false],
  [5, 'gt', 5, false], [5, 'gte', 5, true], [5, 'lt', 5, false], [5, 'lte', 5, true], ['5', 'gte', 1, false], [true, 'gte', 0, false],
  [9e12, 'gt', 8999999999999, true], [5, 'in', [5], true], [5, 'in', ['5'], false], [5, 'in', [], false],
  [5, 'not_in', ['5'], true], [5, 'not_in', [], true], [null, 'not_in', [], false], [null, 'not_in', [1], false],
  ['My BONUS', 'contains_any', ['bonus'], true], ['café', 'contains_any', ['CAFÉ'], true], ['x', 'contains_any', [], false],
  ['', 'contains_any', [''], true], [null, 'contains_any', [''], false], [5, 'contains_any', ['5'], false],
  [null, 'is_missing', undefined, true], [undefined, 'is_missing', undefined, true], ['', 'is_missing', undefined, false], [false, 'is_missing', undefined, false],
])('%j %s %j is %s', (fact, op, value, want) => expect(test(fact, op, value)).toBe(want));

it('evaluates groups, including empty ones, and not over a missing fact', () => {
  const run = (c: Condition) => evaluate(c, () => null);
  expect(run({ all: [] })).toBe(true);
  expect(run({ any: [] })).toBe(false);
  expect(run({ not: { fact: 'x', op: 'neq', value: 1 } })).toBe(true);
});
