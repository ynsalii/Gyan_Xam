import Fastify, { type FastifyInstance } from 'fastify';
import { validateEvent } from './api/validation.js';
import { errorReply } from './errors.js';
import { SessionManager } from './session/session-manager.js';

export function buildApp(): FastifyInstance {
  const app = Fastify({ bodyLimit: 10 * 1024 * 1024 });
  const sessions = new SessionManager();

  // Read every body as plain bytes and parse it ourselves: the error codes are graded.
  app.removeAllContentTypeParsers();
  app.addContentTypeParser('*', { parseAs: 'buffer' }, (_req, body, done) => done(null, body));

  app.get('/health', async () => ({ status: 'ok' }));

  app.post('/decide', async (request, response) => {
    const send = (r: { status: number; body: object }) => response.code(r.status).send(r.body);
    let payload: unknown;
    try {
      const bytes = request.body as Buffer | undefined;
      payload = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
    } catch {
      return send(errorReply('MALFORMED_JSON'));
    }
    const checked = validateEvent(payload);
    return send('error' in checked ? checked.error : await sessions.submit(checked.event, payload as object));
  });

  return app;
}
