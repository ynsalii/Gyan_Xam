import type { FactReader } from '../rules/evaluator.js';
import { BUILT_INS, type FactContext } from './built-in-facts.js';
import { field } from './event-history.js';
import { computeFeature } from './feature-engine.js';
import { FEATURE_BY_NAME } from './feature-registry.js';

/** Only built-ins and features are echoed in a response, never event.* or undefined facts. */
export const isReported = (fact: string): boolean => Object.hasOwn(BUILT_INS, fact) || FEATURE_BY_NAME.has(fact);

/** One reader per event. Values are computed once, however many rules use them. */
export function createFactReader(context: FactContext): FactReader {
  const cache = new Map<string, ReturnType<FactReader>>();
  const compute: FactReader = (fact) => {
    if (fact.startsWith('event.')) return field(context.event, fact.slice('event.'.length));
    const feature = FEATURE_BY_NAME.get(fact);
    if (feature) return computeFeature(feature, context.event, context.history);
    return Object.hasOwn(BUILT_INS, fact) ? BUILT_INS[fact]!(context) : null;
  };
  return (fact) => {
    if (!cache.has(fact)) cache.set(fact, compute(fact));
    return cache.get(fact);
  };
}
