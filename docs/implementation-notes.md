# Implementation notes

## Clarifications from the organisers (10 December 2026)

1. When several rules match, the strictest decision wins: DECLINE > HOLD > APPROVE.
2. `reason_codes` come only from matched rules whose decision is the winning one. `matched_rules` still lists them all.
3. A delivery is a duplicate if `session_id`, `seq` and payload are the same, even if `received_at` differs.

## Assumptions where the documents are silent

1. **Reason list details.** Reasons keep evaluation order, are not repeated, and `NONE` is left out next to a real
   reason (`src/rules/combine.ts`).
2. **Gap timeout.** The wait for a missing event counts from the arrival of the first later event. Several lost events
   in one wave therefore cost one timeout, not one each.
3. **Unlisted fields** are ignored completely. For example, a `device_id` on an MFS cash-out never counts for a device feature.
4. **Duplicates** are compared as JSON values over the whole body except `received_at`, so key order does not matter.
5. **Customer and account keys.** Each customer owns exactly one account, so a phrase that says "customer" where the
   table says "account" still links to that feature.
6. **Unknown phrases** read a missing fact (Rule Language §1.6, item 5). The service logs them. It answers 422 only if a
   text has no complete outcome or no readable condition.
7. **Whole numbers written as `100.0`** are accepted, because JSON in JavaScript cannot tell them from `100`.

## Differences between the documents

- The Problem Statement asks for uptime until 12 December, 10 PM. The rulebook says 14 December, 10 PM. Follow the later date.
- The Problem Statement asks for an explanation video. The rulebook asks for the commit hash. Prepare both.
- The Problem Statement refers to "Night Watch Participant Guidelines", a document we were not given.

## Known limits

- State is in memory. A restart loses the nights in progress. Run one instance.
- Nights idle for 12 hours are forgotten.
- English is open-ended. A wording we did not foresee can be misread. Random nested conditions are compiled back in the
  tests: all are right at 1 and 2 levels of grouping, and at least 395 of 400 at 3 levels.
