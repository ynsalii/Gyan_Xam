import { describe, expect, it } from 'vitest';
import type { Condition } from '../../src/rules/ast.js';
import { FEATURES } from '../../src/features/feature-registry.js';
import { BUILT_INS } from '../../src/features/built-in-facts.js';
import { factsIn } from '../../src/rules/ast.js';
import { compileRuleset, compileText, CompilationError } from '../../src/rules/compiler.js';

const END = ', then hold it for the analysts as mule activity, and keep checking the rest.';
/** Short form: "fact op value", all(...), any(...), not(...). */
const show = (c: Condition): string => {
  if ('all' in c) return `all(${c.all.map(show).join('; ')})`;
  if ('any' in c) return `any(${c.any.map(show).join('; ')})`;
  if ('not' in c) return `not(${show(c.not)})`;
  return `${c.fact} ${c.op}${c.op === 'is_missing' ? '' : ` ${JSON.stringify(c.value)}`}`;
};
const when = (condition: string) => show(compileText(`If ${condition}${END}`).when);
const OUT = 'outgoing payments (transfers, MFS cash-outs, card payments or bill payments)';

const leaves: [string, string][] = [
  // --- counts ---
  [`the number of ${OUT} from the same account in the 10 minutes before this one is 3 or more`, 'f.out_count_10m gte 3'],
  [`the account has already sent more than 2 ${OUT} in the 15 minutes before this one`, 'f.out_count_15m gt 2'],
  [`this account made at least 4 ${OUT} in the 20 minutes before this event`, 'f.out_count_20m gte 4'],
  [`there were 4 or more ${OUT} from this account in the 25 minutes before this one, not counting this one`, 'f.out_count_25m gte 4'],
  [`the same account has sent no more than 1 ${OUT} in the 30 minutes before this payment`, 'f.out_count_30m lte 1'],
  [`5 or more ${OUT} left the same account in the 60 minutes before this one`, 'f.out_cnt_60m gte 5'],
  [`the account has made 2 or more bill payments in the 20 minutes before this one`, 'f.bills_20m gte 2'],
  [`the number of bill payments from the same account in the 20 minutes before this event is more than 1`, 'f.bills_20m gt 1'],
  [`the same card was used for 3 or more card payments in the 5 minutes before this one`, 'f.card_cnt_5m gte 3'],
  [`the same card has already made at least 4 card payments in the 10 minutes before this one`, 'f.card_count_10m gte 4'],
  [`there have been 2 or more earlier payments with this card in the 15 minutes before this one`, 'f.card_txn_15m gte 2'],
  [`the number of card payments on the same card in the 30 minutes before this one is at least 6`, 'f.card_30m gte 6'],
  [`the same card has had 3 or more card payments of 100 Taka or less in the 10 minutes before this one`, 'f.small_card_10m gte 3'],
  [`at least 2 card payments whose amount was no more than 100 Taka were made with the same card in the 10 minutes before this one`, 'f.small_card_10m gte 2'],
  [`the number of card payments of at most 100 Taka on the same card in the 10 minutes before this event is 3 or more`, 'f.small_card_10m gte 3'],
  [`the customer has made 3 or more MFS cash-outs in the 60 minutes before this one`, 'f.cash_count_60m gte 3'],
  [`the same account has made more than 1 MFS cash-out in the 10 minutes before this one`, 'f.cashouts_10m gt 1'],
  [`2 or more transfers or MFS cash-outs of at least 10000 Taka were made from the same device in the 60 minutes before this one`, 'f.dev_big_60m gte 2'],
  [`the number of transfers or MFS cash-outs from the same device with an amount of 10000 Taka or more in the 60 minutes before this one is at least 1`, 'f.dev_big_60m gte 1'],
  [`the same device has had 3 or more failed logins in the 30 minutes before this event`, 'f.dev_fail_30m gte 3'],
  [`logins failed on this device at least 2 times in the 30 minutes before this one`, 'f.dev_fail_30m gte 2'],
  [`the customer had 3 or more failed logins in the 30 minutes before this event`, 'f.failed_logins_30m gte 3'],
  [`the customer has failed to log in at least 2 times in the 20 minutes before this event`, 'f.failed_logins_20m gte 2'],
  [`the number of failed logins by the same customer in the 25 minutes before this one is 2 or more`, 'f.failed_25m gte 2'],
  [`there were more than 3 unsuccessful login attempts by this customer in the 60 minutes before this one`, 'f.failed_logins_60m gt 3'],
  // --- sums and maxima ---
  [`the total amount of ${OUT} from the same account in the 15 minutes before this one is 50000 Taka or more`, 'f.out_sum_15m gte 50000'],
  [`the same account's ${OUT} in the 30 minutes before this one add up to more than 40000 Taka`, 'f.out_sum_30m gt 40000'],
  [`the total of ${OUT} from the same account in the 30 minutes before this one, counting this one, is 40000 Taka or more`, 'f.out_sum_30m_inc gte 40000'],
  [`the account's ${OUT} in the 30 minutes before this one, this one included, total at least 60000 Taka`, 'f.out_sum_30m_inc gte 60000'],
  [`this account has sent 90000 Taka or more in ${OUT} in the 60 minutes before this one`, 'f.out_sum_60m gte 90000'],
  [`the sum of ${OUT} from this account in the 90 minutes before this event is less than 500`, 'f.out_sum_90m lt 500'],
  [`the account's transfers to payees the customer had never paid before add up to 30000 Taka or more in the 90 minutes before this one`, 'f.out_new_sum_90m gte 30000'],
  [`the total amount of transfers to new payees from the same account in the 90 minutes before this one is more than 20000 Taka`, 'f.out_new_sum_90m gt 20000'],
  [`the total amount of the same customer's transfers or logins in the 60 minutes before this one is at least 25000`, 'f.cust_amt_60m gte 25000'],
  [`the largest card payment on the same card in the 30 minutes before this one was less than 500 Taka`, 'f.card_max_30m lt 500'],
  [`the largest card payment with the same card in the 120 minutes before this one, counting this one, is 20000 Taka or more`, 'f.card_max_120m gte 20000'],
  [`the biggest MFS cash-out from the same account in the 45 minutes before this one is at least 15000 Taka`, 'f.cash_max_45m gte 15000'],
  [`the largest transfer from the same account in the 60 minutes before this one was more than 30000 Taka`, 'f.tr_max_60m gt 30000'],
  [`the largest transfer from the same account in the 60 minutes before this one is missing or null`, 'f.tr_max_60m is_missing'],
  // --- distinct ---
  [`the account has cashed out through 3 or more different MFS agents in the 90 minutes before this one, counting this one`, 'f.agents_90m gte 3'],
  [`the number of different agents used for MFS cash-outs from the same account in the 90 minutes before this one, including this one, is at least 2`, 'f.agents_90m gte 2'],
  [`3 or more different accounts have sent transfers to the same payee in the 15 minutes before this one, counting this one`, 'f.senders_15m gte 3'],
  [`the number of different accounts that sent transfers to this payee in the 30 minutes before this one, including this one, is 4 or more`, 'f.cp_senders_30m gte 4'],
  [`at least 3 different accounts sent a transfer to the same payee in the 60 minutes before this one, not counting this one`, 'f.payers_60m gte 3'],
  [`at least 3 different accounts sent a transfer to the same payee in the 60 minutes before this one, with this one also counted`, 'f.senders_to_cp_60m gte 3'],
  [`the number of different sending accounts that made transfers to the same payee account in the 60 minutes before this event, the current event included, is 3 or more`, 'f.senders_to_cp_60m gte 3'],
  [`2 or more different customers have logged in or made transfers on the same device in the 60 minutes before this one`, 'f.dev_people_60m gte 2'],
  [`the same device was used by more than 1 different customer for logins or transfers in the 60 minutes before this one`, 'f.dev_people_60m gt 1'],
  [`the customer has logged in from 2 or more different devices in the 60 minutes before this one`, 'f.devices_60m gte 2'],
  // --- minutes since ---
  [`the customer's SIM was swapped 60 minutes ago or less`, 'f.mins_since_sim_swap lte 60'],
  [`it has been less than 30 minutes since the customer's latest SIM swap`, 'f.mins_since_sim_swap lt 30'],
  [`the number of minutes since the customer's last SIM swap is missing or null`, 'f.mins_since_sim_swap is_missing'],
  [`the customer changed devices 30 minutes ago or less`, 'f.mins_since_device_change lte 30'],
  [`the customer's latest device change was no more than 45 minutes ago`, 'f.mins_since_device_change lte 45'],
  [`the customer moved the account to a new device 20 minutes ago or less`, 'f.mins_since_device_change lte 20'],
  [`the customer's last failed login was 10 minutes ago or less`, 'f.mins_since_fail lte 10'],
  [`the customer's latest successful login was more than 120 minutes ago`, 'f.mins_since_login gt 120'],
  [`the customer last logged in successfully 5 minutes ago or less`, 'f.mins_since_login lte 5'],
  [`the latest of the account's ${OUT} was 5 minutes ago or less`, 'f.mins_since_out lte 5'],
  [`the customer's password was reset 30 minutes ago or less`, 'f.mins_since_reset lte 30'],
  [`at least 15 minutes have passed since the customer's latest password reset`, 'f.mins_since_reset gte 15'],
  [`the customer added this payee as a beneficiary 10 minutes ago or less`, 'counterparty.mins_since_beneficiary_add lte 10'],
  [`less than 30 minutes have passed since the customer last saved this payee as a beneficiary`, 'counterparty.mins_since_beneficiary_add lt 30'],
  // --- latest values ---
  [`the memo of the latest earlier transfer from the same account contains any of these, ignoring case: "prize", "লটারি"`, 'f.last_memo contains_any ["prize","লটারি"]'],
  [`the memo on the account's last transfer or MFS cash-out is equal to "Cash"`, 'f.last_out_memo eq "Cash"'],
  [`the customer's latest password reset was done by "CALL_CENTER"`, 'f.last_reset_method eq "CALL_CENTER"'],
  [`the method of the customer's most recent password reset is one of these: "SMS_OTP", "CALL_CENTER"`, 'f.last_reset_method in ["SMS_OTP","CALL_CENTER"]'],
  [`the new device from the customer's latest device change is equal to "D-9"`, 'f.new_device eq "D-9"'],
  // --- built-ins ---
  [`the customer could still spend less than 1000 Taka from the account just before this event`, 'account.balance lt 1000'],
  [`the account's available balance just before this payment is at least 70000 Taka`, 'account.balance gte 70000'],
  [`the hour on a Dhaka clock is one of 0, 1, 2, 3`, 'txn.hour in [0,1,2,3]'],
  [`the hour of the day in Dhaka is 23 or more`, 'txn.hour gte 23'],
  [`the event was made in the customer's home city`, 'txn.geo_is_home eq true'],
  [`it was not made from the customer's usual city or district`, 'txn.geo_is_home eq false'],
  [`the payment was made away from the customer's home city`, 'txn.geo_is_home eq false'],
  [`whether the event was made in the customer's home city or district is false`, 'txn.geo_is_home eq false'],
  [`the amount is 300 percent or more of the customer's average monthly outgoing amount`, 'txn.amount_pct_of_monthly_avg gte 300'],
  [`the amount as a percentage of the customer's monthly average is more than 150`, 'txn.amount_pct_of_monthly_avg gt 150'],
  [`it's a transfer to a payee this customer has never paid before`, 'counterparty.is_new eq true'],
  [`the payee is new to this customer`, 'counterparty.is_new eq true'],
  [`whether the payee is new equals the number 1`, 'counterparty.is_new eq 1'],
  [`whether this is a payee the customer has never paid before is false`, 'counterparty.is_new eq false'],
  [`it's a transfer to a payee the customer has paid before`, 'counterparty.is_new eq false'],
  [`the customer first paid this payee 7 days ago or less`, 'counterparty.first_seen_days lte 7'],
  [`the number of days since the customer first paid this payee is less than 30`, 'counterparty.first_seen_days lt 30'],
  [`the bank's analysts have confirmed this payee as a fraudster`, 'counterparty.confirmed_fraud eq true'],
  [`it's a transfer to a payee the analysts have already confirmed as a fraudster`, 'counterparty.confirmed_fraud eq true'],
  [`the payee has not been confirmed as a fraudster by the analysts`, 'counterparty.confirmed_fraud eq false'],
  // --- event fields ---
  [`the amount is 50000 Taka or more`, 'event.amount gte 50000'],
  [`the amount is the string "7000"`, 'event.amount eq "7000"'],
  [`the amount is more than -5`, 'event.amount gt -5'],
  [`the memo contains any of these, ignoring case: "invest", "Bonus", "বোনাস"`, 'event.memo contains_any ["invest","Bonus","বোনাস"]'],
  [`the memo is missing or null`, 'event.memo is_missing'],
  [`the memo is equal to "Cash, and gift"`, 'event.memo eq "Cash, and gift"'],
  [`the customer is elderly`, 'event.customer.segment eq "ELDERLY"'],
  [`the customer's segment is one of these: student, elderly or expat family`, 'event.customer.segment in ["STUDENT","ELDERLY","EXPAT_FAMILY"]'],
  [`the customer is aged 60 or more`, 'event.customer.age_band eq "60+"'],
  [`the customer is aged 18 to 25`, 'event.customer.age_band eq "18-25"'],
  [`the customer's age band is something other than 60+`, 'event.customer.age_band neq "60+"'],
  [`the customer's account was opened 30 days ago or less`, 'event.customer.account_age_days lte 30'],
  [`the customer's account is less than 90 days old`, 'event.customer.account_age_days lt 90'],
  [`the customer was last active 180 days or more before tonight`, 'event.customer.last_active_days gte 180'],
  [`the customer had been inactive for at least 365 days before tonight`, 'event.customer.last_active_days gte 365'],
  [`the customer's average monthly outgoing amount is less than 10000 Taka`, 'event.customer.avg_monthly_out lt 10000'],
  [`the customer's home city is equal to "Rajshahi"`, 'event.customer.home_geo eq "Rajshahi"'],
  [`it was made from "Dhaka"`, 'event.geo eq "Dhaka"'],
  [`the place where the event was made is none of these: "Dhaka", "Khulna"`, 'event.geo not_in ["Dhaka","Khulna"]'],
  [`it's sent by RTGS`, 'event.rail eq "RTGS"'],
  [`the transfer rail is one of NPSB or BEFTN`, 'event.rail in ["NPSB","BEFTN"]'],
  [`the transfer rail is something other than INTERNAL`, 'event.rail neq "INTERNAL"'],
  [`the payee's bank is not equal to "Eastern Bank"`, 'event.counterparty.bank neq "Eastern Bank"'],
  [`the payee's name contains any of these, ignoring case: "traders"`, 'event.counterparty.name contains_any ["traders"]'],
  [`the merchant's country is none of these: "BD"`, 'event.merchant.country not_in ["BD"]'],
  [`the merchant's category is one of "GROCERY", "ELECTRONICS"`, 'event.merchant.category in ["GROCERY","ELECTRONICS"]'],
  [`what the merchant sells is equal to "GIFT_CARD"`, 'event.merchant.category eq "GIFT_CARD"'],
  [`the card was used online`, 'event.entry_mode eq "ONLINE"'],
  [`the card was used at a point of sale`, 'event.entry_mode eq "POS"'],
  [`the kind of bill is equal to "ELECTRICITY"`, 'event.biller_category eq "ELECTRICITY"'],
  [`the MFS agent is equal to "AG-7"`, 'event.agent_id eq "AG-7"'],
  [`the device used is equal to "D-1"`, 'event.device_id eq "D-1"'],
  [`it's an MFS cash-out`, 'event.type eq "MFS_CASHOUT"'],
  [`it's a transfer or an MFS cash-out`, 'event.type in ["TRANSFER","MFS_CASHOUT"]'],
  [`the date the customer first paid this payee is missing or null`, 'event.counterparty.first_seen is_missing'],
  ['the amount is one of 4999, 9999 or 49999 Taka', 'event.amount in [4999,9999,49999]'],
  ['the merchant is in a country other than "BD"', 'event.merchant.country neq "BD"'],
  ['the device the customer most recently changed to is equal to "D-5"', 'f.new_device eq "D-5"'],
  ['this payee has received transfers from 3 or more different accounts in the 60 minutes before this one, leaving the current transfer out', 'f.payers_60m gte 3'],
  // --- found by attacking the compiler with unseen wordings ---
  ['the amount is more than the string "7000"', 'event.amount gt "7000"'],
  ['the amount is at least the number 5', 'event.amount gte 5'],
  ['the amount is the string "7000" or more', 'event.amount gte "7000"'],
  ['the memo has any of these words in it, ignoring case: "loan", "fee"', 'event.memo contains_any ["loan","fee"]'],
  ['the memo, ignoring case, contains any of these: "loan", "fee"', 'event.memo contains_any ["loan","fee"]'],
  ['any of these appear in the memo, ignoring case: "loan", "fee"', 'event.memo contains_any ["loan","fee"]'],
  ['the payment is at a merchant in the category "GIFT_CARD"', 'event.merchant.category eq "GIFT_CARD"'],
  [`adding this one to the ${OUT} of the same account in the 30 minutes before it gives a total of 30000 Taka or more`, 'f.out_sum_30m_inc gte 30000'],
  ['that latest reset was made by "CALL_CENTER"', 'f.last_reset_method eq "CALL_CENTER"'],
  ['the payee banks with "City Bank"', 'event.counterparty.bank eq "City Bank"'],
  ["the payee's account is held at \"City Bank\"", 'event.counterparty.bank eq "City Bank"'],
  ['the customer has had their account for less than 60 days', 'event.customer.account_age_days lt 60'],
  ['the account has been open for less than 30 days', 'event.customer.account_age_days lt 30'],
  ['the customer joined the bank 60 days ago or less', 'event.customer.account_age_days lte 60'],
  ['the customer was away for 180 days or more before tonight', 'event.customer.last_active_days gte 180'],
  ["the customer hasn't used the account for 180 days or more before tonight", 'event.customer.last_active_days gte 180'],
  ['the account holds less than 2000 Taka of spendable money just before this event', 'account.balance lt 2000'],
  ["it's the first time the customer pays this payee", 'counterparty.is_new eq true'],
  ['the customer lives in "Rajshahi" and the payment is made from "Dhaka"', 'all(event.customer.home_geo eq "Rajshahi"; event.geo eq "Dhaka")'],
  ["it's 1 or later and 4 or earlier on the Dhaka clock", 'all(txn.hour gte 1; txn.hour lte 4)'],
  // --- empty lists and groups ---
  [`the merchant's country is one of an empty list of values, which is never true`, 'event.merchant.country in []'],
  [`the merchant's country is none of an empty list of values, which is always true when the country is present`, 'event.merchant.country not_in []'],
  [`the memo contains any of an empty list of words, which is never true`, 'event.memo contains_any []'],
  [`all of an empty list of conditions are met, which is always true`, 'all()'],
  [`any one of an empty list of conditions is met, which is never true`, 'any()'],
  // --- not in the keyword table: missing ---
  [`the customer's risk score is 80 or more`, 'undefined gte 80'],
  [`the account has sent 3 or more ${OUT} in the 45 minutes before this one`, 'undefined gte 3'],
  [`the customer had 2 or more failed logins in the 90 minutes before this one`, 'undefined gte 2'],
  [`the customer's risk score is missing or null`, 'undefined is_missing'],
  [`the same card has had 3 or more card payments of 200 Taka or less in the 10 minutes before this one`, 'undefined gte 3'],
];

const A = 'the amount is 5000 Taka or more', a = 'event.amount gte 5000';
const N = 'the payee is new', n = 'counterparty.is_new eq true';
const R = 'it is sent by RTGS', r = 'event.rail eq "RTGS"';
const S = "the customer's SIM was swapped 60 minutes ago or less", s = 'f.mins_since_sim_swap lte 60';
const C = `the account made 1 or more ${OUT} in the 10 minutes before this one`, c = 'f.out_count_10m gte 1';

const groups: [string, string][] = [
  [`${A} and ${N}`, `all(${a}; ${n})`],
  [`${A}, ${N}, and ${C}`, `all(${a}; ${n}; ${c})`],
  [`${A}, and ${N}, and ${C}`, `all(${a}; ${n}; ${c})`],
  [`both ${A} and ${N}`, `all(${a}; ${n})`],
  [`either ${A} or ${N}`, `any(${a}; ${n})`],
  [`either ${A}, ${N}, or ${C}`, `any(${a}; ${n}; ${c})`],
  [`both ${S} and either ${A} or ${N}`, `all(${s}; any(${a}; ${n}))`],
  [`either ${A} or ${N}, and ${S}`, `all(any(${a}; ${n}); ${s})`],
  [`either both ${A} and ${N} or both ${S} and ${C}`, `any(all(${a}; ${n}); all(${s}; ${c}))`],
  [`all of these: ${A}; ${N}; and ${C}`, `all(${a}; ${n}; ${c})`],
  [`all of these are true: ${A}, ${N}, and ${C}`, `all(${a}; ${n}; ${c})`],
  [`all of these hold: ${A}, ${N}, and ${C}`, `all(${a}; ${n}; ${c})`],
  [`any one of these: ${A}, ${N}, or ${C}`, `any(${a}; ${n}; ${c})`],
  [`at least one of these is true: ${A}; ${N}; or ${C}`, `any(${a}; ${n}; ${c})`],
  [`all of these: ${A}, any one of these: ${N}, ${R}, or ${C}, and ${S}`, `all(${a}; any(${n}; ${r}; ${c}); ${s})`],
  [`any one of these is true: both ${A} and ${N}, ${S}, or ${C}`, `any(all(${a}; ${n}); ${s}; ${c})`],
  [`three things are true together: ${S}, ${N}, and either ${A} or ${C}`, `all(${s}; ${n}; any(${a}; ${c}))`],
  [`two things are true: ${S}, and any one of these three: ${A}, ${N}, or ${C}`, `all(${s}; any(${a}; ${n}; ${c}))`],
  [`it is not the case that ${N}`, `not(${n})`],
  [`it is not the case that both ${A} and ${N}`, `not(all(${a}; ${n}))`],
  [`it is not the case that either ${A} or ${N}, and ${S}`, `all(not(any(${a}; ${n})); ${s})`],
  [`${S}, and it is not the case that ${N}, and ${A}`, `all(${s}; not(${n}); ${a})`],
  [`both it is not the case that ${N} and ${A}`, `all(not(${n}); ${a})`],
  [`both ${S} and it is not the case that both ${A} and ${N}`, `all(${s}; not(all(${a}; ${n})))`],
  [`it is not the case that any one of these is true: ${A}, ${N}, or ${C}`, `not(any(${a}; ${n}; ${c}))`],
  [`it is not the case that it is not the case that ${N}`, `not(not(${n}))`],
  [`the amount is at least 1000 Taka and less than 5000 Taka`, 'all(event.amount gte 1000; event.amount lt 5000)'],
  [`it's a transfer, the memo contains any of these, ignoring case: "gift", "prize", and ${A}`, `all(event.type eq "TRANSFER"; event.memo contains_any ["gift","prize"]; ${a})`],
  [`it's a transfer of 5000 Taka or more`, `all(${a}; event.type eq "TRANSFER")`],
  ['an elderly customer makes a transfer of 20000 Taka or more to a payee they have never paid', 'all(event.customer.segment eq "ELDERLY"; event.amount gte 20000; counterparty.is_new eq true)'],
  ['the card payment is made online at a merchant whose country is not equal to "BD"', 'all(event.entry_mode eq "ONLINE"; event.merchant.country neq "BD")'],
  ['the customer is a student aged 18 to 25', 'all(event.customer.age_band eq "18-25"; event.customer.segment eq "STUDENT")'],
  ['the type of event is none of these: card payment, bill payment', 'event.type not_in ["CARD_TXN","BILL_PAY"]'],
  [`(1) ${A}, (2) ${N} and (3) ${C}`, `all(${a}; ${n}; ${c})`],
  [`${A}, and all of an empty list of conditions are met, which is always true`, `all(${a}; all())`],
  [`the customer's risk score is 80 or more or ${A}`, `any(undefined gte 80; ${a})`],
];

describe('phrases', () => { it.each(leaves)('%s', (text, want) => expect(when(text)).toBe(want)); });
describe('grouping', () => { it.each(groups)('%s', (text, want) => expect(when(text)).toBe(want)); });

it('has a phrase for every feature and built-in fact of the keyword table', () => {
  const covered = new Set(leaves.flatMap(([text]) => factsIn(compileText(`If ${text}${END}`).when)));
  const missing = [...FEATURES.map((f) => f.name), ...Object.keys(BUILT_INS)].filter((f) => !covered.has(f) && f !== 'f.failed_logins_45m');
  expect(missing).toEqual([]);
});

describe('outcomes', () => {
  const cases: [string, object][] = [
    [`Approve it with no fraud reason if ${N}, and don't check any further rules.`, { then: { decision: 'APPROVE', reason: 'NONE', freeze: false }, stop: true }],
    [`When ${N}, decline it as card testing and keep checking the rest.`, { then: { decision: 'DECLINE', reason: 'CARD_TESTING', freeze: false }, stop: false }],
    [`Hold it for the analysts as a social engineering scam, and keep checking the rest, when ${N}.`, { then: { decision: 'HOLD', reason: 'SOCIAL_ENGINEERING_SCAM', freeze: false }, stop: false }],
    [`Whenever ${N}, it should be declined as a dormant reactivation, with the account frozen, without checking any further rules.`, { then: { decision: 'DECLINE', reason: 'DORMANT_REACTIVATION', freeze: true }, stop: true }],
    [`Decline it as mule activity, freeze the account, and do not check any further rules if ${N}.`, { then: { decision: 'DECLINE', reason: 'MULE_ACTIVITY', freeze: true }, stop: true }],
    [`If ${N}, hold it as an account takeover. Keep checking the rest after that.`, { then: { decision: 'HOLD', reason: 'ACCOUNT_TAKEOVER', freeze: false }, stop: false }],
    [`Decline it as an account takeover and freeze the account if ${N}. If it matches, don't check any further rules.`, { then: { decision: 'DECLINE', reason: 'ACCOUNT_TAKEOVER', freeze: true }, stop: true }],
  ];
  it.each(cases)('%s', (text, want) => {
    const { when: w, then, stop } = compileText(text);
    expect({ then, stop }).toEqual(want);
    expect(show(w)).toBe(n);
  });
  it('refuses a text without a complete outcome', () => {
    expect(() => compileText('Something suspicious is going on.')).toThrow(CompilationError);
    expect(() => compileText(`If ${N}, hold it as mule activity.`)).toThrow(CompilationError);
  });
});

it('orders by priority then id, skips disabled rules and their facts', () => {
  const rule = (id: string, priority: number, text: string, enabled = true) => ({ id, priority, enabled, text: `If ${text}${END}` });
  const set = compileRuleset({
    version: 'x', default: { decision: 'APPROVE', reason: 'NONE' },
    rules: [rule('b', 5, N), rule('a', 5, A), rule('Z', 5, C), rule('first', -1, A), rule('off', 0, S, false)],
  });
  expect(set.rules.map((x) => x.id)).toEqual(['first', 'Z', 'a', 'b']);
  expect(set.reportedFacts.sort()).toEqual(['counterparty.is_new', 'f.out_count_10m']);
});
