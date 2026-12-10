# Requirements checklist

PS = Problem Statement, RL = Rule Language.

| Requirement | Source | Code | Test |
|---|---|---|---|
| `GET /health`, `POST /decide` | PS §5 | `app.ts` | `validation` |
| 15 event types and their fields | PS §7 | `api/validation.ts` | `validation` |
| Error codes 400 / 409 / 422 | PS §8.4 | `errors.ts` | `validation`, `sequencing` |
| Order, gap timeout, stale events | PS §6 | `session/event-sequencer.ts` | `sequencing` |
| Strictest decision wins, with only its reasons | Clarifications 1, 2 | `rules/combine.ts` | `banking` |
| Duplicates repeat the first answer, `received_at` ignored | PS §6, clarification 3 | `session/event-sequencer.ts` | `sequencing` |
| Isolated nights | PS §6 | `session/session-manager.ts` | `sequencing` |
| Decision pipeline, 7 steps | PS §10.2 | `banking/night.ts` | `banking` |
| Holds, capacity, verdicts, freeze | PS §10.3-10.5 | `banking/ledger.ts`, `night.ts` | `banking` |
| Operators, missing values, strict types | RL §1.3-1.4 | `rules/evaluator.ts` | `evaluator` |
| 8 built-in facts | RL §1.5 | `features/built-in-facts.ts` | `features` |
| 49 features | RL §2 | `features/feature-registry.ts` | `features` |
| The desk's English | RL §1.7 | `rules/` | `compiler`, `compiler-roundtrip` |
| Failed compilation | RL §1.8 | `banking/night.ts` | `sequencing` |
| Night 0, field by field | PS §14 | all | `night0` |

**Event types:** ANALYST_VERDICT, BENEFICIARY_ADD, BILL_PAY, CARD_TXN, DEVICE_CHANGE, LOGIN, MFS_CASHOUT, PASSWORD_RESET,
REMITTANCE_IN, RULES_UPDATE, SALARY_CREDIT, SESSION_END, SESSION_START, SIM_SWAP, TRANSFER.

## Before submitting

- [ ] Deployed over HTTPS, one instance, `/health` answers
- [ ] Night 0 replayed against the public URL
- [ ] Repository public or shared, deployed commit hash noted
- [ ] Explanation video
- [ ] Nothing changes after 10 PM, and the service stays up until 14 December, 10 PM
