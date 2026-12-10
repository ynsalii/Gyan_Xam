/**
 * How several matched rules become ONE decision and ONE reason list
 * (organisers' clarification, 10 December 2026):
 *   - decision: the strictest one wins, DECLINE > HOLD > APPROVE;
 *   - reasons: only from matched rules whose own decision is the winning one.
 * matched_rules is not affected: it still lists every rule that matched.
 *
 * ASSUMPTION, not covered by the clarification: reasons keep evaluation order, are
 * not repeated, and NONE is left out when there is a real reason next to it.
 */
import type { CompiledRule, CompiledRuleset, Decision } from './ast.js';

const STRICTNESS: Record<Decision, number> = { APPROVE: 0, HOLD: 1, DECLINE: 2 };

export function combine(matched: CompiledRule[], fallback: CompiledRuleset['default']) {
  if (matched.length === 0) return { decision: fallback.decision, reasons: [fallback.reason] };
  const decision = matched.map((r) => r.then.decision)
    .reduce((a, b) => (STRICTNESS[b] > STRICTNESS[a] ? b : a));
  const winners = matched.filter((r) => r.then.decision === decision);
  const reasons = [...new Set(winners.map((r) => r.then.reason))].filter((r) => r !== 'NONE');
  return { decision, reasons: reasons.length > 0 ? reasons : ['NONE'] };
}
