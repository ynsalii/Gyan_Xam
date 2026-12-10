# Architecture

```
POST /decide
  app.ts                  parse the body
  api/validation.ts       check fields, drop unlisted ones                  400
  session/session-manager find the night, check accounts                    400
  session/event-sequencer order, duplicates, gap timeout                    409
  banking/night.ts        the decision pipeline                             200 / 422
     ├─ banking/ledger.ts     balances, holds, freezes, hourly capacity
     ├─ features/*            facts computed from the night's history
     └─ rules/*               compile English once, evaluate per event
```

## One event, step by step

1. **Validation** rejects a bad event before any state is touched, so it cannot take its `seq`'s turn.
2. **The sequencer** processes the next expected `seq` at once. A later one waits, with its HTTP request open. If the
   missing event has not come 1500 ms after a later one arrived, its slot is given up.
3. **The night** runs the seven pipeline steps of Problem Statement §10.2 and returns the response.
4. The sequencer keeps that response, and a duplicate gets the same one.

**Why there are no locks.** Node runs our code on one thread, and processing an event never pauses halfway. Thirty
simultaneous withdrawals are handled one after another, so the same money cannot be spent twice.

## From English to a rule (`src/rules`)

| Stage | File | Job | Example |
|---|---|---|---|
| 1 | `outcome.ts` | cut out decision, reason, freeze, stop | "hold it … as mule activity" |
| 2 | `lexer.ts` | hide connectors inside phrases | "1 **or** more" becomes one atom |
| 3 | `parser.ts` | find the grouping | both / either / all of these / not |
| 4 | `linker.ts` | link each phrase to one keyword | "SIM was swapped 60 minutes ago or less" → `f.mins_since_sim_swap lte 60` |

A sentence can often be split in several ways. The parser gives every reading a cost (known phrases are free, unknown
ones are expensive) and keeps the cheapest reading that uses the whole text.

`evaluator.ts` runs the compiled rules, and `combine.ts` merges the outcomes of several matching rules.

## Features (`src/features`)

`feature-registry.ts` is the keyword table as data: what to count, the key, the window, the filter, and whether the
current event counts. `feature-engine.ts` is one small function that computes any row. The compiler links phrases to
the same table, so a feature is defined in one place only.
