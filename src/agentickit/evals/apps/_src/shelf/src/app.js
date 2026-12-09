// HTTP application. createApp() returns a plain (req, res) handler, so it can
// be mounted on node:http, or driven in-process with app.inject() in tests.
import http from 'node:http';
import { loadConfig } from './config.js';
import { methodNotAllowed, notFound, publicError } from './http/errors.js';
import { inject } from './http/inject.js';
import { readBody, readJson, send } from './http/respond.js';
import { createRouter } from './http/router.js';
import { accountRoutes } from './routes/account.js';
import { adminRoutes } from './routes/admin.js';
import { bookRoutes } from './routes/books.js';
import { loanRoutes } from './routes/loans.js';
import { memberRoutes } from './routes/members.js';
import { createServices } from './services/index.js';
import { createLogger } from './util/log.js';

export function buildRouter() {
  const router = createRouter();
  adminRoutes(router);
  accountRoutes(router);
  memberRoutes(router);
  bookRoutes(router);
  loanRoutes(router);
  return router;
}

/**
 * Options:
 *   config  result of loadConfig()                  (default: from process.env)
 *   now     () => Date, the clock                    (default: real time)
 *   log     logger from createLogger()               (default: JSON lines to stderr)
 */
export function createApp({ config = loadConfig(), now = () => new Date(), log } = {}) {
  const logger = log ?? createLogger({ level: config.logLevel, now });
  const services = createServices({ config, now, log: logger });
  const router = buildRouter();

  async function handler(req, res) {
    const started = Date.now();
    const url = new URL(req.url, 'http://shelf.invalid');
    let result;
    try {
      const found = router.match(req.method, url.pathname);
      if (!found) throw notFound();
      if (found.allowed) throw methodNotAllowed();
      const ctx = {
        req,
        params: found.params,
        query: url.searchParams,
        services,
        config,
        log: logger,
        now,
        member: null,
        json: () => readJson(req, config.maxBodyBytes),
        raw: () => readBody(req, config.maxBodyBytes),
      };
      for (const step of found.route.handlers) {
        result = await step(ctx);
      }
      if (!result) throw new Error(`route ${found.route.method} ${found.route.pattern} returned nothing`);
    } catch (err) {
      const { status, body } = publicError(err);
      if (status >= 500) {
        logger.error('request failed', { method: req.method, path: url.pathname, error: err.message, stack: err.stack });
      }
      result = { status, headers: { 'content-type': 'application/json; charset=utf-8' }, body: JSON.stringify(body) };
    }
    send(res, result, { head: req.method === 'HEAD' });
    logger.info('request', { method: req.method, path: url.pathname, status: result.status, ms: Date.now() - started });
  }

  handler.services = services;
  handler.config = config;
  handler.inject = (opts) => inject(handler, opts);
  return handler;
}

export function createServer(options) {
  const app = createApp(options);
  const server = http.createServer(app);
  server.app = app;
  return server;
}
