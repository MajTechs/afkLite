// Catalogue: search, book records, copies, CSV import, covers.
import { requireRole } from '../http/auth.js';
import { unsupportedMediaType } from '../http/errors.js';
import { contentTypeOf, created, fileResponse, ok } from '../http/respond.js';
import { pageParams, paginate } from '../util/paginate.js';

export function bookRoutes(router) {
  // GET /books?q=&language=&available=1&page=&pageSize=
  router.get('/books', requireRole('member'), async (ctx) => {
    const results = ctx.services.books.search({
      q: ctx.query.get('q'),
      language: ctx.query.get('language'),
      available: ctx.query.get('available') === '1',
    });
    return ok(paginate(results, pageParams(ctx.query)));
  });

  router.post('/books', requireRole('librarian'), async (ctx) => {
    const book = ctx.services.books.create(await ctx.json(), ctx.member);
    return created({ book });
  });

  // TODO: report which rows failed instead of rejecting the whole file?
  router.post('/books/import', requireRole('librarian'), async (ctx) => {
    const type = contentTypeOf(ctx.req);
    if (type !== 'text/csv') throw unsupportedMediaType('expected text/csv');
    const text = (await ctx.raw()).toString('utf8');
    const books = ctx.services.books.importCsv(text, ctx.member);
    return created({ imported: books.length, books });
  });

  router.get('/books/:id', requireRole('member'), async (ctx) => ok({ book: ctx.services.books.get(ctx.params.id) }));

  router.patch('/books/:id', requireRole('librarian'), async (ctx) => {
    const book = ctx.services.books.update(ctx.params.id, await ctx.json(), ctx.member);
    return ok({ book });
  });

  router.get('/books/:id/copies', requireRole('librarian'), async (ctx) =>
    ok({ copies: ctx.services.books.copiesOf(ctx.params.id) }),
  );

  router.post('/books/:id/copies', requireRole('librarian'), async (ctx) => {
    const copy = ctx.services.books.addCopy(ctx.params.id, ctx.member);
    return created({ copy });
  });

  router.get('/books/:id/cover', requireRole('member'), async (ctx) => {
    const { buffer, contentType } = ctx.services.uploads.readCover(ctx.params.id);
    return fileResponse(buffer, contentType);
  });

  router.put('/books/:id/cover', requireRole('librarian'), async (ctx) => {
    const buffer = await ctx.raw();
    const cover = ctx.services.uploads.saveCover(ctx.params.id, buffer, contentTypeOf(ctx.req), ctx.member);
    return ok({ cover });
  });
}
