/** Turns a ruleset in English into exact rules. Runs once per SESSION_START / RULES_UPDATE. */
import type { Ruleset } from '../api/validation.js';
import { isReported } from '../features/facts.js';
import { factsIn, UNDEFINED_FACT, type CompiledRuleset, type Condition, type RuleMeaning } from './ast.js';
import { Lexer } from './lexer.js';
import { linkPhrase, SAME_SUBJECT } from './linker.js';
import { splitOutcome } from './outcome.js';
import { parseCondition } from './parser.js';

export class CompilationError extends Error {}

/** Gives "and less than 5000" the fact of the comparison before it. */
function fillSubjects(node: Condition, last = { fact: UNDEFINED_FACT }): Condition {
  if ('all' in node) return { all: node.all.map((c) => fillSubjects(c, last)) };
  if ('any' in node) return { any: node.any.map((c) => fillSubjects(c, last)) };
  if ('not' in node) return { not: fillSubjects(node.not, last) };
  if (node.fact === SAME_SUBJECT) return { ...node, fact: last.fact };
  last.fact = node.fact;
  return node;
}

/** `cost` is how unsure the reading is. 4 or more means that some phrase was not in the table. */
export function compileText(text: string): RuleMeaning & { cost: number } {
  const lexer = new Lexer();
  const split = splitOutcome(lexer.maskQuotes(text));
  if (!split) throw new CompilationError(`no complete outcome in: ${text}`);
  const tokens = lexer.tokenize(lexer.mask(split.condition));
  const reading = parseCondition(tokens, (phrase) => linkPhrase(phrase, lexer));
  if (!reading) throw new CompilationError(`no condition found in: ${text}`);
  return { when: fillSubjects(reading.node), then: split.then, stop: split.stop, cost: reading.cost };
}

const byCodePoint = (a: string, b: string): number => Buffer.compare(Buffer.from(a), Buffer.from(b));

export function compileRuleset(ruleset: Ruleset): CompiledRuleset {
  const rules = ruleset.rules
    .filter((r) => r.enabled)
    .sort((a, b) => a.priority - b.priority || byCodePoint(a.id, b.id))
    .map((r) => {
      const { cost, ...meaning } = compileText(r.text);
      if (cost >= 4) console.warn(`rule ${r.id}: a phrase is not in the keyword table: ${r.text}`);
      return { id: r.id, ...meaning };
    });
  const facts = new Set(rules.flatMap((r) => factsIn(r.when)));
  return { default: ruleset.default, rules, reportedFacts: [...facts].filter(isReported) };
}
