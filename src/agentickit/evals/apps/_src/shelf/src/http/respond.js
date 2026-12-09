// Request body readers and response builders shared by all routes.
import { badRequest, payloadTooLarge, unsupportedMediaType } from './errors.js';

export async function readBody(req, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) throw payloadTooLarge();
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

export function contentTypeOf(req) {
  return String(req.headers['content-type'] ?? '').split(';')[0].trim().toLowerCase();
}

export async function readJson(req, limit) {
  const type = contentTypeOf(req);
  if (type && type !== 'application/json') throw unsupportedMediaType('expected application/json');
  const buf = await readBody(req, limit);
  if (buf.length === 0) return {};
  let value;
  try {
    value = JSON.parse(buf.toString('utf8'));
  } catch {
    throw badRequest('request body is not valid JSON');
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw badRequest('request body must be a JSON object');
  }
  return value;
}

/** A JSON response. Route handlers return these. */
export function json(status, body) {
  return { status, headers: { 'content-type': 'application/json; charset=utf-8' }, body: JSON.stringify(body) };
}

export const ok = (body) => json(200, body);
export const created = (body) => json(201, body);

export function fileResponse(buffer, contentType) {
  return {
    status: 200,
    headers: {
      'content-type': contentType,
      'content-length': String(buffer.length),
      'x-content-type-options': 'nosniff',
      'cache-control': 'private, max-age=300',
    },
    body: buffer,
  };
}

export function send(res, { status, headers = {}, body }, { head = false } = {}) {
  res.statusCode = status;
  for (const [k, v] of Object.entries(headers)) res.setHeader(k, v);
  res.end(head ? undefined : body);
}
