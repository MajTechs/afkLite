// Avatar and cover images, stored under config.uploadsDir:
//   <uploads>/avatars/<memberId>-<random>.<ext>
//   <uploads>/covers/<bookId>.<ext>
// Every path is built with resolveInside() (CONTRIBUTING.md).
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { badRequest, notFound, unsupportedMediaType } from '../http/errors.js';
import { resolveInside } from '../util/safePath.js';

const TYPES = {
  'image/png': { ext: 'png', magic: [0x89, 0x50, 0x4e, 0x47] },
  'image/jpeg': { ext: 'jpg', magic: [0xff, 0xd8, 0xff] },
  'image/webp': { ext: 'webp', magic: [0x52, 0x49, 0x46, 0x46] },
};

const BY_EXT = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp' };
export const MAX_IMAGE_BYTES = 1024 * 1024;

export function contentTypeFor(filename) {
  return BY_EXT[path.extname(filename).slice(1).toLowerCase()] ?? 'application/octet-stream';
}

function checkImage(buffer, contentType) {
  const type = TYPES[contentType];
  if (!type) throw unsupportedMediaType('images must be png, jpeg or webp');
  if (buffer.length === 0) throw badRequest('image is empty');
  if (buffer.length > MAX_IMAGE_BYTES) throw badRequest('image is larger than 1 MB');
  if (!type.magic.every((b, i) => buffer[i] === b)) throw badRequest('file content does not match its content type');
  return type.ext;
}

export function createUploadService({ config, members, books, events }) {
  const avatarsDir = path.join(config.uploadsDir, 'avatars');
  const coversDir = path.join(config.uploadsDir, 'covers');

  function saveAvatar(memberId, buffer, contentType) {
    const member = members.getRaw(memberId);
    const ext = checkImage(buffer, contentType);
    const filename = `${member.id}-${crypto.randomBytes(4).toString('hex')}.${ext}`;
    fs.mkdirSync(avatarsDir, { recursive: true });
    fs.writeFileSync(resolveInside(avatarsDir, filename), buffer);
    if (member.avatar) fs.rmSync(resolveInside(avatarsDir, member.avatar), { force: true });
    members.setAvatar(member.id, filename);
    events.record('member.avatar_changed', { actorId: member.id, memberId: member.id });
    return filename;
  }

  function saveCover(bookId, buffer, contentType, actor) {
    const book = books.getRaw(bookId);
    const ext = checkImage(buffer, contentType);
    const filename = `${book.id}.${ext}`;
    fs.mkdirSync(coversDir, { recursive: true });
    if (book.cover && book.cover !== filename) fs.rmSync(resolveInside(coversDir, book.cover), { force: true });
    fs.writeFileSync(resolveInside(coversDir, filename), buffer);
    books.setCover(book.id, filename);
    events.record('book.cover_changed', { actorId: actor?.id ?? null, bookId: book.id });
    return filename;
  }

  function readCover(bookId) {
    const book = books.getRaw(bookId);
    if (!book.cover) throw notFound('book has no cover');
    const file = resolveInside(coversDir, book.cover);
    if (!fs.existsSync(file)) throw notFound('book has no cover');
    return { buffer: fs.readFileSync(file), contentType: contentTypeFor(book.cover) };
  }

  return { saveAvatar, saveCover, readCover, avatarsDir, coversDir };
}
