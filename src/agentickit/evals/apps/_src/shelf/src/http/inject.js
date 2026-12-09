// Call a request handler in-process, without opening a socket. Used by the
// tests and by `shelf call` for poking at a data dir from the shell.
import { Readable } from 'node:stream';

export async function inject(handler, { method = 'GET', url = '/', headers = {}, body, token } = {}) {
  let payload = Buffer.alloc(0);
  const hdrs = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
  if (body !== undefined) {
    if (Buffer.isBuffer(body)) {
      payload = body;
    } else if (typeof body === 'string') {
      payload = Buffer.from(body);
    } else {
      payload = Buffer.from(JSON.stringify(body));
      hdrs['content-type'] ??= 'application/json';
    }
  }
  if (token) hdrs.authorization = `Bearer ${token}`;
  hdrs['content-length'] = String(payload.length);

  const req = Readable.from(payload.length ? [payload] : []);
  req.method = method;
  req.url = url;
  req.headers = hdrs;
  req.socket = { remoteAddress: '127.0.0.1' };

  return new Promise((resolve, reject) => {
    const outHeaders = {};
    const res = {
      statusCode: 200,
      setHeader(k, v) {
        outHeaders[k.toLowerCase()] = v;
      },
      getHeader(k) {
        return outHeaders[k.toLowerCase()];
      },
      end(chunk) {
        const raw = chunk === undefined ? Buffer.alloc(0) : Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        const text = raw.toString('utf8');
        let parsed;
        if (String(outHeaders['content-type'] ?? '').startsWith('application/json')) {
          try {
            parsed = JSON.parse(text);
          } catch {
            parsed = undefined;
          }
        }
        resolve({ status: this.statusCode, headers: outHeaders, raw, text, body: parsed });
      },
    };
    Promise.resolve(handler(req, res)).catch(reject);
  });
}
