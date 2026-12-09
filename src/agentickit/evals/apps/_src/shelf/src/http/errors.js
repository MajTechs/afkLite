// Errors that are safe to show to API clients, and the single translation
// point from "anything that was thrown" to an HTTP response body.
import { PathError } from '../util/safePath.js';

export class HttpError extends Error {
  constructor(status, code, message, details) {
    super(message);
    this.name = 'HttpError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.expose = true;
  }
}

export const badRequest = (message, details) => new HttpError(400, 'bad_request', message, details);
export const unauthorized = (message = 'authentication required') => new HttpError(401, 'unauthorized', message);
export const forbidden = (message = 'not allowed') => new HttpError(403, 'forbidden', message);
export const notFound = (message = 'not found') => new HttpError(404, 'not_found', message);
export const methodNotAllowed = () => new HttpError(405, 'method_not_allowed', 'method not allowed');
export const conflict = (message, details) => new HttpError(409, 'conflict', message, details);
export const payloadTooLarge = () => new HttpError(413, 'payload_too_large', 'request body too large');
export const unsupportedMediaType = (message = 'unsupported content type') =>
  new HttpError(415, 'unsupported_media_type', message);

/**
 * Map any thrown value to { status, body } for the client. Only HttpErrors
 * (which we construct deliberately) carry their message through; everything
 * else is reported as a generic 500 and logged server-side by the caller.
 */
export function publicError(err) {
  if (err instanceof HttpError && err.expose) {
    const body = { error: { code: err.code, message: err.message } };
    if (err.details !== undefined) body.error.details = err.details;
    return { status: err.status, body };
  }
  if (err instanceof PathError) {
    return { status: 400, body: { error: { code: 'bad_request', message: 'invalid file name' } } };
  }
  return { status: 500, body: { error: { code: 'internal', message: 'Internal server error' } } };
}
