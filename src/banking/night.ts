/**
 * The bank's state for one session, and what each event does to it.
 * Everything here is synchronous, and the sequencer calls it in seq order,
 * so two requests can never spend the same money.
 */
import type { EventOf, MoneyInEvent, MoneyOutEvent, NightEvent, Ruleset } from '../api/validation.js';
import { errorReply, type Reply } from '../errors.js';
import { EventHistory } from '../features/event-history.js';
import { createFactReader } from '../features/facts.js';
import type { CompiledRuleset, Decision, Scalar } from '../rules/ast.js';
import { combine } from '../rules/combine.js';
import { CompilationError, compileRuleset } from '../rules/compiler.js';
import { matchRules } from '../rules/evaluator.js';
import { Ledger } from './ledger.js';

const ack = (): Reply =>
  ({ status: 200, body: { decision: 'ACK', reason_codes: ['NONE'], matched_rules: [], actions: [] } });

interface MoneyResult {
  decision: Decision;
  reasons: string[];
  matched?: string[];
  freeze?: boolean;
  facts?: Record<string, Scalar>;
}

export class Night {
  readonly ledger: Ledger;
  private readonly history = new EventHistory();
  private readonly confirmedFraud = new Set<string>();
  private ruleset: CompiledRuleset;

  constructor(start: EventOf<'SESSION_START'>) {
    const { accounts, hold_capacity_per_hour, rules } = start.config;
    this.ledger = new Ledger(accounts, hold_capacity_per_hour);
    // In force if the opening ruleset does not compile: no rules, only its default.
    this.ruleset = { default: rules.default, rules: [], reportedFacts: [] };
  }

  /** Processes one valid, new event and records it in the history. */
  process(event: NightEvent): Reply {
    const reply = this.handle(event);
    this.history.add(event);
    return reply;
  }

  private handle(event: NightEvent): Reply {
    switch (event.type) {
      case 'SESSION_START': return this.useRules(event.config.rules);
      case 'RULES_UPDATE': return this.useRules(event.rules);
      case 'ANALYST_VERDICT': return this.applyVerdict(event);
      case 'SALARY_CREDIT':
      case 'REMITTANCE_IN': return this.moneyIn(event);
      case 'TRANSFER':
      case 'MFS_CASHOUT':
      case 'CARD_TXN':
      case 'BILL_PAY': return this.moneyOut(event);
      default: return ack();
    }
  }

  private useRules(rules: Ruleset): Reply {
    try {
      this.ruleset = compileRuleset(rules);
      return ack();
    } catch (e) {
      if (!(e instanceof CompilationError)) throw e;
      console.error(`ruleset ${rules.version} not compiled: ${e.message}`);
      return errorReply('COMPILATION_FAILED');
    }
  }

  private applyVerdict({ ref_seq, verdict }: EventOf<'ANALYST_VERDICT'>): Reply {
    this.ledger.resolve(ref_seq, verdict);
    const target = this.history.get(ref_seq);
    if (verdict === 'FRAUD' && target?.type === 'TRANSFER') {
      this.confirmedFraud.add(target.counterparty.account_id);
    }
    return ack();
  }

  // ----- Decision pipeline, Problem Statement §10.2 -----

  private moneyIn(event: MoneyInEvent): Reply {
    this.ledger.credit(event.account_id, event.amount); // step 1
    return this.respond(event, { decision: 'APPROVE', reasons: ['NONE'] });
  }

  private moneyOut(event: MoneyOutEvent): Reply {
    const { account_id: account, amount } = event;
    const ledger = this.ledger;

    // Steps 2 and 3: frozen account, then funds.
    if (ledger.isFrozen(account)) return this.respond(event, { decision: 'DECLINE', reasons: ['ACCOUNT_FROZEN'] });
    if (ledger.balance(account) < amount) {
      return this.respond(event, { decision: 'DECLINE', reasons: ['INSUFFICIENT_FUNDS'] });
    }

    // Step 4: rules. Facts are read before any money moves.
    const read = createFactReader({
      event, history: this.history, balance: ledger.balance(account), confirmedFraud: this.confirmedFraud,
    });
    const matched = matchRules(this.ruleset.rules, read);
    const facts = Object.fromEntries(this.ruleset.reportedFacts.map((f) => [f, read(f) ?? null]));
    let { decision, reasons } = combine(matched, this.ruleset.default);

    // Step 5: hold capacity.
    if (decision === 'HOLD' && !ledger.hasHoldCapacity(event.ts)) {
      decision = 'APPROVE';
      reasons = ['HOLD_CAPACITY_EXCEEDED'];
    }

    // Step 6: freeze.
    const freeze = decision === 'DECLINE'
      && matched.some((r) => r.then.decision === 'DECLINE' && r.then.freeze);
    if (freeze) ledger.freeze(account);

    // Step 7: money effect. The caller stores the response.
    const creditTo = event.type === 'TRANSFER' && event.rail === 'INTERNAL' ? event.counterparty.account_id : null;
    if (decision === 'APPROVE') ledger.pay(account, amount, creditTo);
    if (decision === 'HOLD') ledger.reserve(event.seq, event.ts, { from: account, amount, creditTo });

    return this.respond(event, { decision, reasons, matched: matched.map((r) => r.id), freeze, facts });
  }

  private respond(event: MoneyInEvent | MoneyOutEvent, r: MoneyResult): Reply {
    const matched = r.matched ?? [];
    const by = matched.length > 0 ? ` by ${matched.join(', ')}` : r.facts ? ' by the default' : '';
    const facts = Object.entries(r.facts ?? {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ');
    return {
      status: 200,
      body: {
        decision: r.decision,
        reason_codes: r.reasons,
        matched_rules: matched,
        actions: r.freeze ? [{ type: 'FREEZE', account_id: event.account_id }] : [],
        balance_after: this.ledger.balance(event.account_id),
        ...(r.facts && { facts: r.facts }),
        explanation: `${r.decision}${by} (${r.reasons.join(', ')})${facts && `; facts: ${facts}`}.`,
      },
    };
  }
}
