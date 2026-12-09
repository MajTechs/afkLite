// Calendar helpers. A "day" (YYYY-MM-DD) is always a date in the library's
// timezone (config.timezone); timestamps are always full ISO strings in UTC.

const DAY_MS = 24 * 60 * 60 * 1000;
const formatters = new Map();

function formatterFor(timeZone) {
  let f = formatters.get(timeZone);
  if (!f) {
    f = new Intl.DateTimeFormat('en-CA', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    });
    formatters.set(timeZone, f);
  }
  return f;
}

/** The calendar day (YYYY-MM-DD) that instant `date` falls on in `timeZone`. */
export function localDay(date, timeZone) {
  const d = date instanceof Date ? date : new Date(date);
  const parts = formatterFor(timeZone).formatToParts(d);
  const get = (type) => parts.find((p) => p.type === type).value;
  return `${get('year')}-${get('month')}-${get('day')}`;
}

export function isDay(s) {
  return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(`${s}T00:00:00Z`));
}

function dayToUtcMs(day) {
  if (!isDay(day)) throw new Error(`not a calendar day: ${day}`);
  const [y, m, d] = day.split('-').map(Number);
  return Date.UTC(y, m - 1, d);
}

export function addDays(day, n) {
  return new Date(dayToUtcMs(day) + n * DAY_MS).toISOString().slice(0, 10);
}

/** Whole calendar days from `fromDay` to `toDay` (negative if toDay is earlier). */
export function daysBetween(fromDay, toDay) {
  return Math.round((dayToUtcMs(toDay) - dayToUtcMs(fromDay)) / DAY_MS);
}

export function addDaysToInstant(date, n) {
  return new Date(date.getTime() + n * DAY_MS);
}
