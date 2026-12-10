/** Balances, reservations, freezes and hourly hold capacity of one night (§10). */
import { hourBucket } from '../utils/timestamps.js';

interface Hold { from: string; amount: number; creditTo: string | null }

export class Ledger {
  private readonly available = new Map<string, number>();
  private readonly openHolds = new Map<number, Hold>();
  private readonly frozen = new Set<string>();
  private readonly holdsPerHour = new Map<string, number>();

  constructor(accounts: { account_id: string; balance: number }[], private readonly holdCapacity: number) {
    for (const a of accounts) this.available.set(a.account_id, a.balance);
  }

  has(account: string): boolean { return this.available.has(account); }
  balance(account: string): number { return this.available.get(account)!; }
  credit(account: string, amount: number): void { this.available.set(account, this.balance(account) + amount); }

  isFrozen(account: string): boolean { return this.frozen.has(account); }
  freeze(account: string): void { this.frozen.add(account); }

  hasHoldCapacity(ts: string): boolean {
    return (this.holdsPerHour.get(hourBucket(ts)) ?? 0) < this.holdCapacity;
  }

  /** Approved payment: debit now, and credit the receiver of an INTERNAL transfer. */
  pay(from: string, amount: number, creditTo: string | null): void {
    this.credit(from, -amount);
    if (creditTo !== null) this.credit(creditTo, amount);
  }

  /** Held payment: the money leaves the available balance and uses one unit of capacity. */
  reserve(seq: number, ts: string, hold: Hold): void {
    this.credit(hold.from, -hold.amount);
    this.openHolds.set(seq, hold);
    const hour = hourBucket(ts);
    this.holdsPerHour.set(hour, (this.holdsPerHour.get(hour) ?? 0) + 1);
  }

  /** Resolves an open hold once. Anything that is not an open hold is left alone. */
  resolve(seq: number, verdict: 'FRAUD' | 'LEGIT'): void {
    const hold = this.openHolds.get(seq);
    if (!hold) return;
    this.openHolds.delete(seq);
    if (verdict === 'FRAUD') this.credit(hold.from, hold.amount);
    else if (hold.creditTo !== null) this.credit(hold.creditTo, hold.amount);
  }
}
