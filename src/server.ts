import { buildApp } from './app.js';

const port = Number(process.env.PORT ?? 8000);
await buildApp().listen({ port, host: '0.0.0.0' });
console.log(`Night Watch is listening on port ${port}`);
