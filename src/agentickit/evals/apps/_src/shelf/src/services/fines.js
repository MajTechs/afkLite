// Overdue fines. A loan is due by the end of its due date (a calendar day in
// the library's timezone); every calendar day after that costs
// config.finePerDayCents.
import { daysBetween, localDay } from '../util/dates.js';

export function createFineService({ config }) {
  /** Whole days late if the copy comes back at instant `returnedAt`. */
  function daysLate(loan, returnedAt) {
    const returnedDay = returnedAt.toISOString().slice(0, 10); // YYYY-MM-DD
    return Math.max(0, daysBetween(loan.dueDate, returnedDay));
  }

  function fineFor(loan, returnedAt) {
    return daysLate(loan, returnedAt) * config.finePerDayCents;
  }

  /** Is the loan past due as of `at`? (Used for listings and renewals.) */
  function isOverdue(loan, at) {
    return !loan.returnedAt && localDay(at, config.timezone) > loan.dueDate;
  }

  return { daysLate, fineFor, isOverdue };
}
