# Spreadsheet automation example

A short Google Apps Script that flags applications with no update for 14 days. It shows the idea of letting a spreadsheet do the nagging so a person does the deciding.

- **What it changes:** only rows whose status is exactly "Applied" and whose last update is 14 or more days old. It sets the status to "Follow up due" and colours the row.
- **What it does not do:** send email, read other sheets, or touch rows with any other status.
- **What it does not contain:** sheet IDs, email addresses, account names or any real data.
- **Status:** written for illustration and **not run by this repository's tests**. Try it on a copy of a sheet first.

To use it, open a spreadsheet, choose Extensions, then Apps Script, paste [stale-applications.gs](stale-applications.gs), and run `markStaleApplications`.
