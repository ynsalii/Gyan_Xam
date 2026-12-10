// Replays Night 0 against a running service: node tests/replay-night0.mjs https://your-url
import { readFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

const base = (process.argv[2] ?? 'http://localhost:8000').replace(/\/$/, '');
const { deliveries } = JSON.parse(readFileSync(new URL('./fixtures/night0.json', import.meta.url), 'utf8'));
const session = `S-replay-${Date.now()}`; // a new night every time
const send = async ({ event, status, body }) => {
  const r = await fetch(`${base}/decide`, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ ...event, session_id: session }),
  });
  const got = await r.json();
  const ok = r.status === status && isDeepStrictEqual(got, body);
  console.log(`seq ${event.seq} ${event.type}: ${ok ? 'OK' : `WRONG ${r.status} ${JSON.stringify(got)}`}`);
  if (!ok) process.exitCode = 1;
};
const [d1, d2, d3, d4, ...rest] = deliveries;
await send(d1);
await send(d2);
const four = send(d4); // out-of-order wave: 4 first, then 3
await new Promise((r) => setTimeout(r, 80));
await Promise.all([send(d3), four]);
for (const d of rest) await send(d);
