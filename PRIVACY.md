# Privacy

Analytics report is a personal command line tool. It runs only on its author's own computer and
is used only by its author. It is not a hosted service and has no other users.

## What it accesses

The author signs in twice, once for each permission, possibly with different Google accounts:

- **AdMob reports** (`admob.report`): to read the author's own ad performance and earnings.
- **Send email** (`gmail.send`): to email the weekly report to the author. It cannot read, change
  or delete any email.

With its own read only service account it also reads the author's own Google Play Console
reports, Firebase Crashlytics data, Firestore feedback and Google Analytics numbers for the author's
apps. For new user charts it queries the daily Google Analytics export in the author's own BigQuery.
The query returns one row per new user with the day, the days until they came back, the first
session's length and the steps taken in it. It returns no user ID, device, country or time of day.

The report shows totals from these rows, and as examples the first session of six new users picked
at random: the steps in order, rounded minutes, and whether and after how many days they came back.
No example carries a date or anything that says who it was. Like the rest of the report they are
in the report's files on the author's computer and in the email.

## What it does with the data

It builds one weekly report and emails it to the author. Nothing is sold, shared with anyone else,
or sent anywhere except the author's own inbox. Weekly totals are kept as numbers on the author's
computer to show trends; review and feedback text is never stored.

## Removing access

The author can revoke the tool's access at any time from their Google Account's
[third-party connections](https://myaccount.google.com/connections) page.

## Contact

Questions go to the [issue tracker](https://github.com/MantasDemenius/analytics-dashboard/issues)
of this repository.
