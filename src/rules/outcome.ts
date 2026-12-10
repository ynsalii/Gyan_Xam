/**
 * Stage 1: separates "what to do" from "what to look for".
 * The outcome always uses published words (Rule Language §1.7) but may stand first,
 * last, or be split over sentences. We cut those phrases out; what is left is the condition.
 */
import type { Decision, Outcome } from './ast.js';

const CUT = '\u0001';

const DECISIONS: [RegExp, Decision][] = [
  [/^approv/, 'APPROVE'], [/^h[oe]ld/, 'HOLD'], [/^declin/, 'DECLINE'],
];
const REASONS: [RegExp, string][] = [
  [/account takeover/, 'ACCOUNT_TAKEOVER'], [/mule activity/, 'MULE_ACTIVITY'],
  [/social engineering scam/, 'SOCIAL_ENGINEERING_SCAM'], [/card testing/, 'CARD_TESTING'],
  [/dormant reactivation/, 'DORMANT_REACTIVATION'], [/no fraud reason/, 'NONE'],
];

const DECISION = /\b(approv(?:e|ed|ing)|hold(?:ing)?|held|declin(?:e|ed|ing))\b/g;
const DECISION_TAIL = /^(?:\s+(?:it|them|this|that|any such|the|such)\b(?:\s+(?:one|event|payment|transaction|transfer|money|cash-out|card payment|bill payment)s?\b)?)?(?:\s+for (?:the |our |an )?analysts?(?: to (?:review|check|look at)(?: it)?)?)?/;
const REASON = /(?:\b(?:treat|mark|report|record|log|label|class|classify)(?:ing|ed)?(?: it| this)?\s+)?(?:\b(?:as|with|for|under|giving|the reason(?: is|:)?)\s+)*(?:\b(?:an?|the)\s+)?\b(?:account takeover|mule activity|social engineering scam|card testing|dormant reactivation|no fraud reason)\b/g;
const FREEZE = /\b(?:freez(?:e|es|ing)\s+(?:(?:the|that|this|their|its)\s+)?(?:(?:customer's|sender's|source|sending)\s+)?account|(?:with )?(?:the|their) account (?:is |gets |should be )?frozen)\b(?: too| as well)?/g;
const STOP = /\b(?:(?:do not|don't|never|not|without|no need to|stop)\s+(?:to\s+)?(?:check|checking|go on to check|bother checking)|check(?:ing)?\s+no)\s+(?:any\s+|the\s+)?(?:(?:further|other|more|later|remaining)\s+)?(?:rules?|rest|further)\b(?: (?:after|beyond) (?:this|that|it)(?: one)?)?/g;
const CONTINUE = /\b(?:keep(?:ing)?(?: on)?|continu(?:e|ing)(?: to)?|carry(?:ing)? on|go(?:ing)? on) check(?:ing)?\s+(?:the |all the |any )?(?:rest|remaining|others?|further|next)(?: of)?(?: the| our)?(?: rules?)?(?: (?:after|too|as well)(?: this| that)?)?/g;

/** Words that may remain around a cut without carrying any condition. */
const FILLER = new Set(('and or then if when whenever once that this it its is are so do does in case either way after '
  + 'afterwards afterward also but still the rule one matches match matched matching happens happen applies apply met true '
  + 'please you should must we be to just simply true for such a an event payment transaction these those all of them '
  + 'conditions condition here what hit hits fires triggered holds now always will with as has been there').split(' '));

export const isFiller = (s: string): boolean => s.split(/[^\p{L}\p{N}⟦⟧]+/u).every((w) => w === '' || FILLER.has(w));

export interface SplitRule { condition: string; then: Outcome; stop: boolean }

/** `text` is lower case with quoted values masked. Returns null if the outcome is not complete. */
export function splitOutcome(text: string): SplitRule | null {
  const reason = REASONS.find(([re]) => re.test(text))?.[1];
  const stops = text.search(STOP) >= 0;
  const continues = text.search(CONTINUE) >= 0;
  if (stops === continues) return null; // not said, or contradictory

  // "if all of these hold: ..." is not an outcome, so prefer the verb with an object or a reason.
  const verbs = [...text.matchAll(DECISION)].map((m) => {
    const after = text.slice(m.index + m[0].length);
    const tail = DECISION_TAIL.exec(after)![0];
    const score = (tail ? 2 : 0) + (/^\s*,?\s*(?:as|with|and freeze)\b/.test(after.slice(tail.length)) ? 2 : 0)
      - (/^\s*(?:true\s*)?:/.test(after) ? 5 : 0);
    return { start: m.index, end: m.index + m[0].length + tail.length, word: m[0], score };
  });
  const verb = verbs.sort((a, b) => b.score - a.score || a.start - b.start)[0];
  if (!verb) return null;
  const decision = DECISIONS.find(([re]) => re.test(verb.word))![1];

  const rest = `${text.slice(0, verb.start)}${CUT}${text.slice(verb.end)}`;
  const freeze = rest.search(FREEZE) >= 0;
  const parts = [STOP, CONTINUE, FREEZE, REASON].reduce((t, re) => t.replace(re, CUT), rest)
    .split(CUT).map((p) => p.trim()).filter((p) => !isFiller(p));
  if (parts.length === 0) return null;

  return {
    condition: parts.map(trimConnectors).join(' , and '),
    then: { decision, reason: reason ?? 'NONE', freeze: decision === 'DECLINE' && freeze },
    stop: stops,
  };
}

const LEAD = /^(?:[\s,.;:—-]+|(?:and|then|if|when|whenever|where|once|provided(?: that)?|as long as|as soon as|in case|in cases where|in the case that|every time|any time|anytime|should it be that|for any event where|for events where|for any payment where|for payments where|if it is the case that)\b(?!\s+of\b))+/;
const TAIL = /(?:[\s,.;:—-]+|\b(?:and|then|please|so|you should|we should|you must|we must|must|should|should be|must be|we|you|just|simply|in that case|if so|it should be|it must be|when that happens|once that matches|when this matches|if that matches|when it matches|if it matches|if this matches|once this matches|once it matches|when that matches|once that happens|if that happens|after that|either way))+$/;
function trimConnectors(s: string): string {
  return s.replace(LEAD, '').replace(TAIL, '').trim();
}
