# Changelog

## 0.9.2
- Fix: deactivating a member now revokes all their tokens.
- `shelf events --type` filter.

## 0.9.0
- Holds queue: members can place holds on books with no copy on the shelf.
- `shelf expire-holds` for uncollected holds (run daily from cron).
- Book covers (`PUT/GET /books/:id/cover`).

## 0.8.0
- Member avatars (`PUT /me/avatar`).
- CSV import (`POST /books/import`, `shelf import-books`).
- Fines are blocked at a $5 balance.

## 0.7.0
- Catalogue fields: format, language, tags (data format v3).
- Library timezone setting (`SHELF_TIMEZONE`).

## 0.5.0
- Physical copies with barcodes (data format v2).
