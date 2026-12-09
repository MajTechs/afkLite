// v2 -> v3
// Catalogue fields added in 0.7: format, language, tags. Older records get
// explicit defaults so the rest of the code never has to guess. ISBNs are
// stored without dashes or spaces from now on.
export default {
  version: 3,
  name: 'book-defaults',
  up(data, { now }) {
    const books = data.books.map((book) => ({
      ...book,
      isbn: book.isbn ? String(book.isbn).replace(/[\s-]/g, '') : null,
      format: book.format ?? 'print',
      language: book.language ?? null,
      tags: Array.isArray(book.tags) ? book.tags : [],
      createdAt: book.createdAt ?? now,
    }));
    return { ...data, books };
  },
};
