import { badRequest, notFound } from '../http/errors.js';
import { CsvError, parseCsvObjects } from '../util/csv.js';
import { newBarcode, newId } from '../util/ids.js';

const FORMATS = ['print', 'large-print', 'audio', 'ebook'];
const MAX_COPIES_PER_ROW = 50;

export function normaliseIsbn(isbn) {
  if (isbn === undefined || isbn === null || isbn === '') return null;
  const s = String(isbn).replace(/[\s-]/g, '').toUpperCase();
  if (!/^(\d{9}[\dX]|\d{13})$/.test(s)) return undefined;
  return s;
}

/** Shared validation for the API and the CSV importer. Returns [fields, problem]. */
function validateBook(input) {
  const title = typeof input.title === 'string' ? input.title.trim() : '';
  if (!title) return [null, 'title is required'];
  const author = typeof input.author === 'string' ? input.author.trim() : '';
  if (!author) return [null, 'author is required'];
  const isbn = normaliseIsbn(input.isbn);
  if (isbn === undefined) return [null, 'isbn is not a valid ISBN-10 or ISBN-13'];
  let year = null;
  if (input.year !== undefined && input.year !== null && input.year !== '') {
    year = Number(input.year);
    if (!Number.isInteger(year) || year < 1400 || year > 2100) return [null, 'year is not a plausible publication year'];
  }
  const format = input.format === undefined || input.format === '' ? 'print' : input.format;
  if (!FORMATS.includes(format)) return [null, `format must be one of ${FORMATS.join(', ')}`];
  let language = input.language === undefined || input.language === '' ? null : input.language;
  if (language !== null) {
    if (typeof language !== 'string' || !/^[a-z]{2}$/i.test(language)) return [null, 'language must be a two-letter code'];
    language = language.toLowerCase();
  }
  const tags = Array.isArray(input.tags) ? input.tags.map((t) => String(t).trim().toLowerCase()).filter(Boolean) : [];
  return [{ title, author, isbn, year, format, language, tags }, null];
}

function parseCopies(value) {
  if (value === undefined || value === '') return 1;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0 || n > MAX_COPIES_PER_ROW) return null;
  return n;
}

export function createBookService({ store, now, events }) {
  function addCopies(bookId, count) {
    const added = [];
    for (let i = 0; i < count; i++) {
      added.push(
        store.insert('copies', { id: newId('copy'), bookId, barcode: newBarcode(), status: 'available' }),
      );
    }
    return added;
  }

  function create(input = {}, actor = null) {
    const [fields, problem] = validateBook(input);
    if (problem) throw badRequest(problem);
    const copies = parseCopies(input.copies);
    if (copies === null) throw badRequest(`copies must be an integer between 0 and ${MAX_COPIES_PER_ROW}`);
    const book = { id: newId('book'), ...fields, cover: null, createdAt: now().toISOString() };
    store.insert('books', book);
    addCopies(book.id, copies);
    events.record('book.created', { actorId: actor?.id ?? null, bookId: book.id, copies });
    return withAvailability(book);
  }

  function getRaw(id) {
    const b = store.get('books', id);
    if (!b) throw notFound('book not found');
    return b;
  }

  function withAvailability(book) {
    const copies = store.filter('copies', (c) => c.bookId === book.id && c.status !== 'withdrawn');
    return {
      ...book,
      copies: copies.length,
      available: copies.filter((c) => c.status === 'available').length,
    };
  }

  const get = (id) => withAvailability(getRaw(id));

  function update(id, patch, actor) {
    const current = getRaw(id);
    const [fields, problem] = validateBook({ ...current, ...patch });
    if (problem) throw badRequest(problem);
    const updated = store.update('books', id, fields);
    events.record('book.updated', { actorId: actor?.id ?? null, bookId: id });
    return withAvailability(updated);
  }

  function copiesOf(bookId) {
    getRaw(bookId);
    return store.filter('copies', (c) => c.bookId === bookId);
  }

  function addCopy(bookId, actor) {
    getRaw(bookId);
    const [copy] = addCopies(bookId, 1);
    events.record('copy.added', { actorId: actor?.id ?? null, bookId, copyId: copy.id });
    return copy;
  }

  function findCopy({ copyId, barcode }) {
    const copy = copyId
      ? store.get('copies', copyId)
      : store.find('copies', (c) => c.barcode === String(barcode ?? ''));
    if (!copy) throw notFound('copy not found');
    return copy;
  }

  /** Case-insensitive match on title or author, sorted by title. */
  function search({ q, language, available } = {}) {
    const needle = (q ?? '').trim().toLowerCase();
    const lang = language ? String(language).toLowerCase() : null;
    return store
      .all('books')
      .filter((b) => !needle || b.title.toLowerCase().includes(needle) || b.author.toLowerCase().includes(needle))
      .filter((b) => !lang || b.language === lang)
      .map(withAvailability)
      .filter((b) => !available || b.available > 0)
      .sort((a, b) => a.title.localeCompare(b.title) || a.author.localeCompare(b.author) || a.id.localeCompare(b.id));
  }

  /**
   * Import a CSV with header `title,author,isbn,year,copies,language`
   * (isbn/year/copies/language optional). All rows are validated before
   * anything is written, so a bad file imports nothing.
   */
  function importCsv(text, actor = null) {
    const rows = parseCsvObjects(text);
    const required = ['title', 'author'];
    if (rows.length && required.some((h) => !(h in rows[0].row))) {
      throw new CsvError(1, `header must include ${required.join(' and ')}`);
    }
    const valid = rows.map(({ line, row }) => {
      const [fields, problem] = validateBook(row);
      if (problem) throw new CsvError(line, problem);
      const copies = parseCopies(row.copies);
      if (copies === null) throw new CsvError(line, `copies must be an integer between 0 and ${MAX_COPIES_PER_ROW}`);
      return { fields, copies };
    });
    const created = valid.map(({ fields, copies }) => {
      const book = { id: newId('book'), ...fields, cover: null, createdAt: now().toISOString() };
      store.insert('books', book);
      addCopies(book.id, copies);
      return book;
    });
    events.record('book.imported', { actorId: actor?.id ?? null, count: created.length });
    return created.map(withAvailability);
  }

  function setCover(bookId, filename) {
    getRaw(bookId);
    return store.update('books', bookId, { cover: filename });
  }

  return { create, get, getRaw, update, copiesOf, addCopy, findCopy, search, importCsv, setCover };
}
