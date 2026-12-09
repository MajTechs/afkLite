// Minimal RFC 4180 CSV reader: quoted fields, doubled quotes, CRLF or LF.
// Line numbers in errors are 1-based physical lines of the input (the header
// is line 1), which is what people see in their spreadsheet.

export class CsvError extends Error {
  constructor(line, message) {
    super(`line ${line}: ${message}`);
    this.name = 'CsvError';
    this.line = line;
  }
}

/** Returns [{ line, fields: string[] }] for every non-empty record. */
export function parseCsv(text) {
  const records = [];
  let fields = [];
  let field = '';
  let inQuotes = false;
  let line = 1;
  let recordLine = 1;
  let i = 0;
  if (text.charCodeAt(0) === 0xfeff) i = 1; // BOM

  const endRecord = () => {
    fields.push(field);
    if (!(fields.length === 1 && fields[0] === '')) records.push({ line: recordLine, fields });
    fields = [];
    field = '';
  };

  for (; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        if (ch === '\n') line++;
        field += ch;
      }
      continue;
    }
    if (ch === '"') {
      if (field !== '') throw new CsvError(line, 'unexpected quote inside a field');
      inQuotes = true;
    } else if (ch === ',') {
      fields.push(field);
      field = '';
    } else if (ch === '\r' && text[i + 1] === '\n') {
      // handled by the \n branch on the next iteration
    } else if (ch === '\n') {
      endRecord();
      line++;
      recordLine = line;
    } else {
      field += ch;
    }
  }
  if (inQuotes) throw new CsvError(recordLine, 'unterminated quoted field');
  if (field !== '' || fields.length > 0) endRecord();
  return records;
}

/** Parse with a header row; returns [{ line, row: {header: value} }]. */
export function parseCsvObjects(text) {
  const records = parseCsv(text);
  if (records.length === 0) throw new CsvError(1, 'file is empty');
  const header = records[0].fields.map((h) => h.trim().toLowerCase());
  return records.slice(1).map(({ line, fields }) => {
    if (fields.length !== header.length) {
      throw new CsvError(line, `expected ${header.length} columns, found ${fields.length}`);
    }
    const row = {};
    header.forEach((h, idx) => {
      row[h] = fields[idx].trim();
    });
    return { line, row };
  });
}
