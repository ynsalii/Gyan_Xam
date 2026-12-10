import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { buildApp } from '../../src/app.js';

const night = JSON.parse(readFileSync(new URL('../fixtures/night0.json', import.meta.url), 'utf8'));

it('answers every Night 0 delivery exactly, including the out-of-order wave', async () => {
  const app = buildApp();
  const send = (d: any) => app.inject({ method: 'POST', url: '/decide', payload: d.event });
  const check = (r: any, d: any) => {
    expect(r.statusCode).toBe(d.status);
    expect(r.json(), `seq ${d.event.seq}`).toEqual(d.body);
  };
  const [d1, d2, d3, d4, ...rest] = night.deliveries;
  check(await send(d1), d1);
  check(await send(d2), d2);
  const four = send(d4); // the wave sends 4 before 3
  await new Promise((r) => setTimeout(r, 50));
  check(await send(d3), d3);
  check(await four, d4);
  for (const d of rest) check(await send(d), d);
});
