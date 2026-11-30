/**
 * Example only. Marks applications that have had no update for 14 days.
 *
 * Paste this into the Apps Script editor of a spreadsheet laid out like this:
 *   Column A: Company   Column B: Role   Column C: Status   Column D: Last update (a date)
 *
 * It contains no sheet IDs, email addresses or account details, and it only changes
 * rows whose status is exactly "Applied". It has not been run by this repository's tests,
 * so try it on a copy of a sheet first.
 */
const STALE_AFTER_DAYS = 14;
const HEADER_ROWS = 1;

function markStaleApplications() {
  const sheet = SpreadsheetApp.getActiveSheet();
  const lastRow = sheet.getLastRow();
  if (lastRow <= HEADER_ROWS) return;

  const rows = sheet.getRange(HEADER_ROWS + 1, 1, lastRow - HEADER_ROWS, 4).getValues();
  const now = new Date();
  let marked = 0;

  rows.forEach(function (row, i) {
    const status = String(row[2]).trim();
    const updated = row[3];
    if (status !== 'Applied' || !(updated instanceof Date)) return;

    const ageDays = Math.floor((now - updated) / 86400000);
    if (ageDays >= STALE_AFTER_DAYS) {
      const sheetRow = HEADER_ROWS + 1 + i;
      sheet.getRange(sheetRow, 3).setValue('Follow up due');
      sheet.getRange(sheetRow, 1, 1, 4).setBackground('#FEF3C7');
      marked++;
    }
  });

  SpreadsheetApp.getActive().toast(marked + ' row(s) marked for follow-up.');
}
