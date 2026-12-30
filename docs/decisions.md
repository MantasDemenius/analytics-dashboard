# Decisions so far

Outcome of a grilling session held on 2026-10-27, before this project had any code, and later
changes made in this repo (the language moved from Dart to Python on the same day), plus the phase 1
grilling session of 2026-11-03 ("Phase 1 design" below). Phase 1 is specced as GitHub issue #9
and its tickets. No unverified fact is open now, and everything not yet specced is on the pinned
Roadmap issue.

App-specific details (which apps, their package names, Firebase projects, AdMob IDs, where their
own repos and docs live) are not in this repo. They are in the gitignored `config/apps.md` on the
author's PC.

## The problem

The author ships Android apps with data spread over Play Console, Firebase (Crashlytics, Firestore)
and AdMob. Each has its own console, so nobody looks at all of them regularly. The goal is one
weekly report covering every app, built so later apps plug in through config.

## What the report is

- A Python command line tool in this repo, managed by uv (it pins the Python version, owns the
  project environment and the lockfile; the system Python is not used). It pulls every source,
  writes one self-contained HTML file with charts (Chart.js inside the HTML) and opens it in the
  browser.
- The same HTML is printed to PDF with headless Chrome (`chrome --headless --print-to-pdf`) and
  emailed to the author through the Gmail API. Email clients strip JavaScript and SVG, which is why
  the email carries a PDF and not the HTML.
- Runs every Monday morning on the author's **PC** through Windows Task Scheduler, with "run task
  as soon as possible after a scheduled start is missed" so it catches up at the next logon. It can
  also be run by hand any time, for any date range.
- The author cares how it looks. The HTML design is decided on a throwaway prototype first, so the
  layout is picked on real output, not described in prose.
- Every number shows its change against the previous period of the same length.

## Hard constraints

- **Public repo, private files local.** The repo is public on GitHub
  (`MantasDemenius/analytics-dashboard`). Code, HTML template and docs are public. Everything
  private lives inside the local repo but gitignored: `config/` (the real config, service account
  keys, the OAuth client file, saved refresh token and the app notes), `out/` (the latest
  generated HTML and PDF report, which carry feedback text and users' emails) and `logs/`. The `config.example/` pair (`report.toml`, `apps/myapp.toml`) with placeholder values is what gets committed. GitHub secret
  scanning and push protection are on by default for public repos and are a safety net, not the
  plan.
- **Nothing app-specific in the repo**, docs included: no app names, package names, Firebase
  project IDs, AdMob app, publisher or ad unit IDs, or paths into the apps' own repos. Most of these
  are technically public (they ship in the APK), but the author does not want them published. Code,
  tests and docs stay generic; `config.example/` and test fixtures use made-up values.
- **Free.** No paid service, no billing account turned on, no Claude tokens on the weekly path.
- **Text is never stored.** Review text and feedback text are fetched fresh each run and live only
  in the one latest report in `out/`, overwritten every run. The apps promise users their feedback
  can be deleted on request; a stored copy would break that promise.
- **No history in phase 1** (2026-11-03): every number and trend is recomputed from the sources on
  each run, since every chart fits inside the sources' own windows. If history is ever added (for
  trends past Crashlytics' 90 days), it holds numbers only.
- **Read only credentials.** Every key, role and scope this tool holds only reads. Two exceptions,
  both agreed with the author on 2026-10-30: `gmail.send`, because the report has to be emailed (it
  can send mail but not read the inbox), and Play Console's "Reply to reviews", because the Reviews
  API refuses service accounts without it. Never the publishing key an app uses for releases.
- **One config file per app** (agreed 2026-10-30): `config/apps/<app>.toml` names that app's
  Firebase project and app ID, package, Play report bucket, feedback collection and its own
  service account key (`config/apps/<app>-service-account.json`), and optionally its Google Analytics
  property. Each app's service account lives in that app's own Firebase project, so no extra Cloud
  project exists. AdMob and Gmail belong to
  the author's Google accounts, not to an app, so every app shares two sign-ins through one OAuth
  client (`config/oauth-client.json`): `config/admob-token.json` (`admob.report` only) and
  `config/gmail-token.json` (`gmail.send` only), and `config/report.toml` holds the
  recipient. One run covers every app config, all in one weekly email with a section per app.
  `scripts/setup_app.sh <app>` creates all of it, and `scripts/smoke_check.py <app>` proves it.
  Build only for one app until a second arrives.
- New packages are a joint decision with the author. Agreed so far: `google-api-python-client`
  (Play reviews and reporting, AdMob, Gmail), `google-auth-oauthlib` (the one time login as the
  author), `google-cloud-storage` (Play report bucket), `google-cloud-firestore` (feedback) and
  `jinja2` (HTML template), and `uv_build` as the build backend (agreed 2026-11-03, it is uv's
  own and installs nothing at run time); `pytest` and `ruff` for development only. Deferred until needed:
  `google-cloud-bigquery` (only if the Crashlytics API turns out unreadable with a service
  account and the BigQuery export becomes the fallback) and
  `google-analytics-data` (phase 2). Not added directly: `requests` (the Google clients pull it in
  anyway), `pandas`, chart libraries. The author agreed to both deferred packages on 2026-12-28, but
  users and retention didn't need one: `google-api-python-client` already calls the GA4 Data API.
- **Config is TOML**, read with the standard library's `tomllib`, so it needs no package.

## Phasing

1. **Phase 1:** Play, Crashlytics, Firestore feedback and AdMob. All of it works today with no app
   release.
2. **Phase 2:** the Analytics section, after the first app ships `firebase_analytics`. That is its
   own effort in the app's repo, and its data only starts from the release that adds it. Started
   2026-12-28 with users and retention.

## Metrics, and where each comes from

| Section | Metrics | Source |
|---|---|---|
| Play: growth | new installs, uninstalls, net growth | Play Console's Cloud Storage report bucket (daily updated monthly CSVs), the installs overview file. No API exposes these. See "Play report bucket" below |
| Play: listing | store listing visitors and install conversion % | Same bucket, the store performance file |
| Play: ratings | average rating, and the **full text of every new review, all star levels** | Review text: Reviews API first, merged with the bucket's reviews CSV. Average rating: the reviews CSV's 28 day average. See "Play reviews and rating source" below |
| Play: vitals | crash rate and ANR rate against Play's bad behaviour threshold | Play Developer Reporting API |
| Crashlytics | crash free users %, **every issue** (not a top N), new and regressed issues called out | Crashlytics REST API (`firebasecrashlytics` `v1alpha`), read with a service account. See "Crashlytics source" below |
| Feedback | count and **full text of every new report**, both kinds (bug and feedback) | The app's Firestore feedback collection, read with a service account (client rules allow no reads) |
| AdMob | how the ads are doing: earnings, impressions, eCPM, **per ad unit**, plus earnings growth over time | AdMob API. Needs a one time OAuth login as the author; AdMob does not accept service accounts |
| Analytics (phase 2) | active and new users, retention, minutes per user, funnels, feature usage, time per screen, empty searches, counts by parameter, a new user's first session and last step | GA4 Data API and the BigQuery export. See "Google Analytics" below |

Not wanted: % of users on the latest version.

## Crashlytics source

Settled on 2026-10-30: the Crashlytics REST API at `firebasecrashlytics.googleapis.com`, version
`v1alpha`, the same API the Firebase MCP server calls. It is documented publicly under Firebase's
`reference/crashlytics/rest`, and Firebase states that fetching Crashlytics data from it costs
nothing.

- **Every issue:** the `topIssues` report (`projects/{project}/apps/{app_id}/reports/topIssues`)
  returns one group per issue and pages with `pageSize` (100 is accepted) and `nextPageToken`, so the
  report reads every page rather than a top N. Real responses carry no `totalSize`. Its `interval` filter accepts anything from 90 days
  ago to now and defaults to the last 7 days.
- **Users affected:** each group's metrics carry `eventsCount` and `impactedUsersCount`.
- **New and regressed:** each issue carries `signals` set by Crashlytics (`SIGNAL_FRESH` for newly
  detected, `SIGNAL_REGRESSED` for closed issues seen again), plus `firstSeenTime`,
  `firstSeenVersion` and `state`. The report can also filter by signal.
- **Crash free users:** the app-wide figure comes from the `appSummary` report filtered to fatal
  errors (`filter.issue.errorTypes=FATAL`), one call per period. The `topIssues` percentages are per
  issue, so they cannot give it. A group's metrics carry `totalUsersCount` and
  `crashFreeUsersPercentage` only for periods the crash free SDKs cover, so older periods can come
  back without them; the report shows those as none, "nothing to compare", and leaves them out of
  the trend.
- **Intervals:** whole UTC days, start inclusive and end exclusive (the end is the next midnight).
  A start 90 days before today is accepted; 91 days gives HTTP 400. A range starting earlier shows
  "not available for this range". A real response carried no `firstSeenTime` or `lastSeenTime`, and
  `signals` is absent when an issue has none.
- **From a script:** OAuth scope `cloud-platform` or `firebase`. A service account needs the
  Firebase Crashlytics Viewer role (`roles/firebasecrashlytics.viewer`), and the Firebase
  Crashlytics API must be enabled on the project. No console linking is needed.
- **No new package:** `google-api-python-client` builds the client from the public discovery
  document (`https://firebasecrashlytics.googleapis.com/$discovery/rest?version=v1alpha`).

Proven on 2026-10-30 by `scripts/smoke_check.py`: a service account holding only the viewer role
reads the `topIssues` report. The BigQuery export stays the fallback if that ever stops working.

Risk accepted: `v1alpha` has no deprecation promise. The report uses one call, so a change costs
little to follow.

## Play reviews and rating source

Settled on 2026-10-30 from Google's docs (`developers.google.com/android-publisher/reply-to-reviews`,
the `reviews` REST reference, and Play Console help article 6135870 on monthly report exports).

- **Reviews API window:** it returns only reviews "created or modified within the last week". The
  docs do not define the edge (7 days rolling is assumed). It returns **only reviews with text**;
  star-only ratings never come from it. Pages hold up to 100 reviews (`maxResults`, `token`); the
  quota is 200 reads per hour per app.
- **Edited reviews:** an edit puts a review back inside the window. The API returns only the latest
  text and stars, and its one user timestamp, `userComment.lastModified`, cannot tell an edit from
  a new review. The reviews CSV can: it has both "Review Submit Date and Time" and "Review Last
  Update Date and Time".
- **Developer replies:** replied reviews are still returned; the user comment is `comments[0]` and
  the reply `comments[1]`, each with its own `lastModified`. Always read the user comment's time.
- **Reviews CSV:** `reviews/reviews_<package>_<YYYYMM>.csv` in the report bucket, one file per
  month. The docs say 3 to 7 days late, but on the real bucket it held a review from the day
  before. Dates are ISO 8601 UTC. Review text has its line breaks stripped (per the docs). A week
  can straddle two monthly files. File layout, encoding and the merge key are under "Play report
  bucket" below.
- **Store rating:** neither reviews source can give it, because star-only ratings are missing
  from the API and averaging only text reviews would skew it. It is the reviews CSV's 28 day
  average, because the bucket's ratings overview CSV lags about 7 days, has glitches and did not
  match Play Console (see "Play report bucket").
- **New ratings in a range:** the reviews CSV carries every rating, star-only ones included, so
  the average of a range's new ratings is computed from its "Star Rating" column. Checked on
  2026-11-03: Play Console's "Average rating (last 28 days)" read 3.667, exactly the reviews CSV's
  last 28 days (one 1 star and two 5 star ratings).

Decision: review text comes from the Reviews API, which has no posting lag, merged by review with
the reviews CSV, which covers the days the API window has already dropped when a run is late. A
review written 8 days before a run is gone from the API unless edited, but should be in the CSV by
then. When a run is so late that neither source can be trusted for the whole week, the report says
so. The store rating is the reviews CSV's 28 day average.

Built in `sources/play_reviews.py` (2026-11-03):

- **Ratings** come from the reviews CSV alone, counted by `Review Submit Date and Time` (UTC day):
  the range's new ratings average and count, the star breakdown, and the store rating, the average
  of the 28 days ending on a day. A stretch of 28 days with no rating carries the average of the
  newest 28 days that had one, and the card shows "none" before any rating exists.
- **Cards** are the reviews with a title or text whose submit or last update day falls in the
  range. Matched by `reviewId`, the API's newer text, stars, translation and reply win; the
  label comes from the CSV's submit day (new, else edited). A review only the API has is "new or
  edited". Only a review the API does not return shows its CSV language tag.
- **Too late:** the API is trusted for days after today minus 7, the CSV for older days. A day
  older than that whose month has no CSV file is listed in the section's "may be missing" notice;
  a range with no such day covered at all, however many months that spans, is "not available for
  this range". The API is not asked when the range ended before its window.
- **Lagging reviews CSV:** its star-only ratings come from no other source, so the section shows
  "data to <date>" like the bucket sections do. The CSV is trusted for days older than the API's
  window; for newer days it reaches the later of the newest submit or last update day any of its
  rows names and the day before the file's own last write (the GCS object's `updated` time, read
  in the thin fetch), and the comparison is cut to the same days. The write time is what stops a
  quiet app, with no rating for days, from showing "data to" every week: a quiet day and a late
  file look the same in the rows alone. A range starting after that day is "not available for
  this range".

## Play vitals source

Built in `sources/play_vitals.py` (2026-11-03), from the Play Developer Reporting API
(`playdeveloperreporting` `v1beta1`, scope `playdeveloperreporting`, read by the app's service
account like the other Play sources) and checked against its discovery document and a real call:

- **Two metric sets, one query each:** `crashRateMetricSet` and `anrRateMetricSet`, asking for
  `userPerceivedCrashRate28dUserWeighted` and `userPerceivedAnrRate28dUserWeighted` with DAILY
  aggregation and a `timelineSpec` in `America/Los_Angeles`, from the first day of the 12 period
  trend to the last covered day (`endTime` is exclusive). About 90 rows, one page.
- **A rolling metric alone returns no rows.** A real call for only the 28 day metric came back
  empty, and the same call with the plain daily metric beside it (`userPerceivedCrashRate`)
  returned every day, so the query always asks for both and reads only the 28 day one.
- **Freshness comes from a `get` on each metric set:** `freshnessInfo` lists the newest end per
  aggregation period, exclusive and in Pacific Time. The real value had a time of day (23:00 on
  the day it named), so the last data day is always the date it names minus one, whatever the time.
  The older of the two sets decides the period, so both bars always share one.
- **The value** is the rate on the period's last covered day; a day with no row carries the
  newest row before it. A range where no rows come back is "not available for this range".
- **Bad behaviour:** Play's page says "at least 1.09%" and "at least 0.47%" of daily active users,
  so a rate equal to the threshold counts as over it.
- **Unverified:** the API documents these values as percentages, and the code reads "1.09" as
  1.09%. The first app has no crashes yet, so every value seen so far was 0. Check the unit the
  first time a real value is above zero.

## Play report bucket

Mapped on 2026-10-31 by reading the first app's bucket with its report service account (holding
only the read only Play permission). The bucket name lives in the app's config, never here.

- **Files:** monthly CSVs named `<prefix>_<package>_<YYYYMM>_<dimension>.csv`. The report reads
  three families, each from its `overview` (or `country`) file:
  - `stats/installs/installs_<package>_<YYYYMM>_overview.csv`
  - `stats/store_performance/store_performance_<package>_<YYYYMM>_country.csv`
  - `stats/ratings/ratings_<package>_<YYYYMM>_overview.csv` (the overview file does exist, though
    the help article lists only per-dimension ones)
  - and `reviews/reviews_<package>_<YYYYMM>.csv`, which has no dimension.

  Per-dimension files (app version, carrier, country, device, language, OS version, traffic
  source) exist too and are not needed. `stats/crashes/` stopped in 2024-11 and
  `total_store_performance` in 2026-08; neither is used (vitals come from the Reporting API).
- **Encoding:** every file is UTF-16LE with a byte order mark (`FF FE`), served with
  `text/csv; charset=utf-16le`. Python reads them with `bytes.decode("utf-16")` and the standard
  `csv` module; no package needed.
- **Dates:** stats files carry one row per day as `YYYY-MM-DD` in a `Date` column; the docs do not
  name a time zone. Reviews carry ISO 8601 UTC (`2026-10-19T12:35:08Z`) plus epoch milliseconds.
  **Days can be missing**: a day with no data has no row (the ratings file skipped 3 of 23 days in
  October), so the report treats a missing day as zero for counts and carries the last value for
  the rating.
- **Installs overview columns:** `Date`, `Package name`, `Daily Device Installs`, `Daily Device
  Uninstalls`, `Daily Device Upgrades`, `Total User Installs`, `Daily User Installs`, `Daily User
  Uninstalls`, `Active Device Installs`, `Install events`, `Update events`, `Uninstall events`.
  `Daily Device Uninstalls`, `Daily Device Upgrades` and `Total User Installs` are zero in every
  month back to 2024-02, so they are dead. Google publishes no definition of the rest. The report
  uses **`Daily User Installs` and `Daily User Uninstalls`**: the only live pair counted at the
  same level (users), so net growth is their difference. `Daily Device Installs` would pair with
  no live uninstall column, and the event columns count reinstalls.
- **Store performance columns:** `Date`, `Package name`, `Country / region`, `Store listing
  acquisitions`, `Store listing visitors`, `Store listing conversion rate`. Per the help article,
  visitors and acquisitions count only users who had the app on no device. A small app gets one
  `Other` row per day; a bigger one gets a row per country, so the report sums rows per day. The
  rate column carries noise in its last digits, so weekly conversion is summed acquisitions over
  summed visitors, never an average of the daily rates.
- **Ratings overview columns:** `Date`, `Package Name`, `Daily Average Rating` (0.0 on a day with
  no ratings), `Total Average Rating`. In October the total fits a lifetime average (3.7727 is
  83 / 22, and 3.6521 is 84 / 23 after one 1 star rating), but single rows jump to 1.0 or 0.0 and
  September wandered between 2.5 and 4.0 in a way no lifetime average could. A lifetime average
  rebuilt from every reviews CSV does not match it either (3.80 to 3.89 over the same days), so it
  cannot stand in.
- **The ratings CSV's total does not match Play Console** (checked 2026-11-03, no match). On the
  file updated 2026-11-02 the last row (2026-10-29) has `Total Average Rating` 3.7599 and its
  counts imply 25 ratings, while Play Console's "Default Google Play rating" read 3.750 from 24
  users on 2026-11-03. The 2026-10-27 row is a glitch with a total of 0.0. The ratings CSV is
  therefore not the source of the store rating card; the reviews CSV's 28 day average is (see
  "Phase 1 design").
- **Reviews CSV columns:** `Package Name`, `App Version Code`, `App Version Name`, `Reviewer
  Language`, `Device`, `Review Submit Date and Time`, `Review Submit Millis Since Epoch`, `Review
  Last Update Date and Time`, `Review Last Update Millis Since Epoch`, `Star Rating`, `Review
  Title`, `Review Text`, `Developer Reply Date and Time`, `Developer Reply Millis Since Epoch`,
  `Developer Reply Text`, `Review Link`. **Star-only ratings are rows** with empty text and an
  empty `Review Link`.
- **Merge key:** the `reviewId` query parameter of `Review Link` (a UUID) equals the Reviews API's
  `reviewId`, and `Review Last Update Millis Since Epoch` equals the API's
  `userComment.lastModified` to the millisecond; checked on a review present in both. Star-only
  rows have no id, but the API never returns them, so nothing needs merging for them. `Review Link`
  also carries the Play Console developer and app ids, so the report never prints the link.
- **Posting lag**, measured on files updated 2026-10-30: reviews held a review from 10-29, the
  installs overview ran to 10-26 (4 days), store performance to 10-24 (6 days), ratings to 10-23
  (7 days). So a Monday run cannot have the week that just ended from the bucket; see the open
  questions.

## Credentials (one time, by the author)

All of it is walked through by `scripts/setup_app.sh <app>`.

- Per app, a new service account `analytics-report` in the app's Firebase project, with the
  Cloud roles Cloud Datastore Viewer (`roles/datastore.viewer`) and Firebase Crashlytics Viewer
  (`roles/firebasecrashlytics.viewer`), and the Crashlytics, Play Developer Reporting, Play Android
  Developer, Firestore and Cloud Storage APIs enabled. It is not the publishing service account.
- Play Console invites that service account with the account wide permission "View app information
  and download bulk reports (read only)" (Play's help says bulk reports need it set globally) and,
  for the app only, "Reply to reviews". Access to the report bucket can take up to a day to start.
- AdMob and Gmail: one OAuth client (Desktop app) in the first app's project, with the scopes
  `admob.report` (the narrowest that reads reports) and `gmail.send`. Its consent screen must be
  **In production**: in Testing, Google expires refresh tokens after 7 days and the weekly run would
  fail. Unverified is fine for personal use. Changing the Google password also revokes a token
  that holds Gmail scopes. Publishing needs a home page and privacy policy link on the Branding
  page: the repo and its `PRIVACY.md`, with `github.com` as the authorized domain.
- **Two sign-ins, one scope each** (2026-10-30): `google_login.py admob` signs in as the account
  that owns AdMob, `google_login.py gmail` as the account the report is sent from. They may be
  different accounts, and a leaked AdMob token cannot send mail. Inviting the sending account to
  AdMob as a Reporter was tried and failed: AdMob refused the email as "already associated with an
  AdSense account", since a Google account can belong to only one AdSense or AdMob account.
- GA4: the service account is a Viewer on the property, and the project has the Google Analytics Data
  API enabled. For the export charts it also has BigQuery Job User on the project and BigQuery
  Data Viewer on the export's dataset, and the BigQuery API is enabled.

## AdMob report

Confirmed on 2026-10-30 with one real `accounts.networkReport:generate` call (AdMob API `v1`,
scope `admob.report`), for the last 7 days:

- **Dimensions** `DATE`, `AD_UNIT`, `FORMAT` give one row per ad unit per day. `AD_UNIT` carries
  the unit's ID as `value` and its name as `displayLabel`, so the report needs no unit list (which
  `admob.report` cannot read anyway: listing apps and ad units is refused).
- **Metrics** `ESTIMATED_EARNINGS` (`microsValue`, millionths of the account currency),
  `IMPRESSIONS`, `AD_REQUESTS`, `CLICKS` (`integerValue`), `IMPRESSION_RPM` (eCPM) and
  `MATCH_RATE` (`doubleValue`). The header's `localizationSettings.currencyCode` gives the
  currency; the report shows it rather than assuming one.
- **Days with no traffic have no row**: 7 days by 2 units came back as 9 rows. The report fills
  missing unit days with zero.
- **Earnings growth over time needs no history of our own:** grouped by `MONTH`, the API returned
  27 months back.
- **Built as** (2026-11-03, `sources/admob.py`, checked with real calls): the metrics asked for are
  `ESTIMATED_EARNINGS` and `IMPRESSIONS` only; eCPM is earnings over impressions times 1000 from
  the sums of the period, so it also holds for a unit and for the 12 period trend. One daily call
  covers the 12 periods of the trend (305 days by 2 units came back as 308 rows in one response,
  no paging), and one monthly call the 24 complete calendar months up to the covered end: the
  month the range ends in counts only when the range ends on its last day, and a month with no row
  is left out rather than shown as zero. Ad units with no row in the 12 periods do not appear.
- **Response shape:** `networkReport.generate` returns a list of messages: one `header` (it holds
  `localizationSettings.currencyCode` even when there are no rows), the `row`s, and a `footer`
  (`{}` when empty). `DATE` values are `YYYYMMDD` and `MONTH` values `YYYYMM`. A daily row also
  carries an `APP` dimension (value and `displayLabel`) that was not asked for. `MONTH` accepts
  mid month dates.
- **The report is the whole AdMob account, not one app:** it is read once and every app shows the
  same section. With one app that is right. When a second app joins, each needs its own filter:
  the `APP` value is AdMob's app id, not the package, so it would be a new key in the app config.
- **Run time (settled):** days are Pacific, but "yesterday" is the local date minus one. A
  Monday 08:00 run in Vilnius reaches a Pacific Sunday that is still running, so its last day
  would be partial. Pacific midnight is at most 10:00 Vilnius all year, so the Monday **11:00**
  start leaves an hour's margin and the Sunday is complete. Separately, AdMob revises estimated
  earnings later, so a number can still move after the report.

## Google Analytics

Built 2026-12-28 (`sources/analytics.py`), checked with real calls to the GA4 Data API (`v1beta`, scope
`analytics.readonly`; the service account is a Viewer on the property).

- **Config:** the app's `[analytics]` table turns the section on: `property`, and `since`, the day
  its first version with Analytics came out. An app without the table has no section, no cards and no
  failure. Every chart below the first two has its own table under it, with its titles, labels, event
  names, parameters and user property; a chart without one is left out, and an incomplete one is a
  config error naming the file and the key. So is an unknown top level key, and a screen, feature
  event or label used twice within a chart, which would count twice or look like one.
- **Only real users of the released app count** (the author, 2026-12-30). Every report and funnel leaves
  out emulators, told by a `deviceModel` starting with `sdk_`, and, when `stream` is configured, every other data
  stream of the property, such as a debug app's. The filter is added in the two readers, so no chart can
  forget it. On the first app's data it took out about a fifth of the events. The export query
  leaves out emulators too, by `device.mobile_os_hardware_model`, the only model column of the export that
  names them. Google's own test phones look like real ones and still count.
- **A failing chart costs only its own card.** The card shows the error, the problems box names the
  chart, it is logged and the run exits non-zero. The users and retention reports failing still fail
  the whole section.
- **Active users are asked for per period,** never added up from days: a user active on three days is
  one user. A report takes four date ranges at most, so 12 periods are three calls. With several
  ranges the API adds the range's name to each row by itself; asking for `dateRange` is refused.
- **Retention comes from one report of users by `firstSessionDate` and `date`,** not from the API's
  cohort reports, where the same people gave a different count in a one week cohort than in a four
  week one. From the one report every window adds up.
- **Only new users whose day is over count:** day 7 looks at users who came at least 7 days before the
  range's last day. Each bar says how many users it is of, or "too early".
- **"Came back next day" covers 28 days of new users,** as the store rating does. With a few dozen new
  users a week, one person moves a weekly number by two or three points.
- **Existing users look new.** Whoever had the app before logs a first open when they update to the
  first version with Analytics, and this API cannot tell them apart. For 28 days after
  `since` the New users card says so. The next day card and the retention chart look further
  back, so they say so for longer. The 28 days are a guess at how long most take to update.
- **Before the first version with Analytics nothing is zero, it is unknown.** Periods before
  `since` (or before the first active day, when it is not set) are left out of the trends,
  and a period is compared only when the one before it was measured from its first day. "Came back
  next day" shows no number while there is nobody to count.
- **The API refuses days before 2015-08-14,** which 12 periods of a year reach, so ranges start there
  at the earliest.
- **Freshness is not settled.** A Monday run shows the week that just ended, like the other fast
  sources. Phones that were offline send their events late, so its last days may still rise.
- Days are in the property's own time zone.
- **Funnels** come from `runFunnelReport`, which only `v1alpha` has and the bundled API
  descriptions lack, so that client is built with `static_discovery=False`. Each funnel is one call
  over the last 28 days of the range, and its card gives those dates. A step nobody reached has no
  row and counts as 0. A screen step
  filters on `unifiedScreenName`. The API cannot leave out users who updated, so a funnel marked
  `from_new_users` carries the same note as the New users card.
- **Rounding never hides or invents people.** In the funnels and shares anything above 0 shows at
  least as "<1%", and anything short of everyone never shows as 100%. Every funnel step but the last
  says how many stop there, also when that is 0%.
- **Features** are each event's users over the period's active users. **Screens** are shares of
  engagement time. Time on "(not set)" is left out of the shares and of their total, because it is a
  large part of the time and says nothing. Screens not in the config are summed as Other. Changes are
  in points, between the rounded numbers shown, and only when the period before was measured from its
  first day.
- **Searches that find nothing** splits users by a number held in a user property: those at the
  configured `baseline` against those above it. A period in which a group made no search is a gap,
  not zero. A search whose result count is "(not set)" or "(other)" is in neither number.
- **Counts by parameter** cover 84 days, give those dates and leave out "(not set)" and "(other)".
  `split_values` in the config fixes the order and colour of the layers, so they stay the same from
  week to week. Other values are summed as Other, in grey. Values with the same label add up.
- Each of these charts is one report. Custom parameters and user properties must be registered as
  custom dimensions in Analytics first.

### New users, from the BigQuery export

Built 2026-12-28 (`sources/analytics_export.py`, `sankey.py`). `scripts/check_export_query.py`
runs the query over made up events, one user per edge case, and compares it with a separate
calculation in Python on Google's public Firebase sample. Run it after any change to the query.

- **Why the export:** the Data API cannot follow one person through their first session.
- **Config:** `[analytics.export]` and `[[analytics.steps]]`, both or neither. Steps sharing a name
  are one step in the first session chart and stay apart in "last thing they did". Tables of one
  name may share a `done`, so a step can be split finer for journeys without changing either
  chart. `journey` words a journey entry, `journey_count` and `journey_one` word it with a count,
  `trouble` marks it. A wording holds no braces, except `{count}` in the two count wordings.
- **One row per new user, with nothing that says who.** First day, days until the next session, the
  first session's seconds and its configured steps with an optional number each. No ID, device,
  country or time of day is selected.
- **New user:** has a first open in the days read, without `update_with_analytics` = 1 (Google's help
  writes `updated_with_analytics`, so both are accepted).
- **A reinstall counts as new,** as it does in Analytics, although the export could tell it apart by
  `previous_first_open_count` above 0.
- **Session:** ends after 30 minutes without an event. The public sample has no `ga_session_id`.
  Automatic events that fire after someone has left neither extend a session nor count.
- **Came back:** a later `session_start` at most 14 table days after the first day. A second session
  on the same day counts.
- **Order:** by event time, then bundle number, event name, step and count.
- **Days are the export's table days**, the property's own, as in the rest of the section. The charts
  end with the newest table in the report's range, as Google publishes a table a day or two late.
- **No table is not an error:** all four cards say there is no data yet. A missing dataset in a project
  that is there is named on every one of them, so a typo shows, and becomes an error once `since` is more
  than 7 days past. BigQuery tells it apart from a missing project only by the message of its 404
  ("Not found: Dataset"). Any other error costs these four cards only.
- **Tables expire and can be missing.** The oldest table is therefore worded "there is data from",
  never as the export's start. A report range older than every table says the export does not hold
  those days. A date for the last step card is promised only when it is still to come.
- **A missing day is not a day nobody came back.** Cards say how many days have no table, and the
  last step card leaves out every new user with one among their 14 days.
- **The day after the last covered one is read too,** when it has a table, only to finish a first
  session that runs past midnight. Nobody new and no return is counted from it.
- **Windows:** first session, new users of 28 days. Last step, 35 days of new users whose 14 days are
  over. A window without all its days says so.
- **Stayed or left** compares the same users as the last step card: came back against never. The
  first table of a name counts everybody who did any table of that name, another `done` only its
  own. Rows go by the biggest difference between the two shares, ties in config order, at most 8,
  and the card names those left out. Under 10 users in either group it says they are only a few.
  An empty group has no bars and no percent. It says that this is what goes together with
  staying, not what causes it.
- **Example journeys** are 6 users picked at random from those first seen in the report's own
  days. The seed is the app's name and the report's period, and users are sorted before the pick,
  so the same data gives the same people. Late data that changes a user's row can change the
  pick when the report is built again, which is accepted. Repeated steps count once and their
  counts add up. "steps" is the number of entries after that. 8 are drawn, the rest are counted. Time is rounded
  minutes. No day reaches the page.
- **A journey ends** with the day they came back, or "Left" only once all 14 days are read without
  a new session. While those days are running it is "Not back yet", as that is what is known, and
  once they are over with one missing "Can't tell, days are missing". In a normal weekly run
  nobody from the report's days has 14 days over, so "Left" shows only for an older period.
- **Journeys read returns past the report:** up to 14 days after its last day, where there are
  tables, so an older week built again shows who came back and who left. The other three charts
  keep their windows and numbers, which the export check proves.
- **A single day of journeys is never dated as such.** The card then shows the report's week and
  says how many of its days have no data.
- **A journey is one person's steps,** so it is in the report and nowhere else: not in the logs,
  not in the command line's output, and there is no history file. A row that cannot be read is
  reported without quoting it.
- **Drawing:** every percent is of all new users. Nobody who did a fourth step is shown leaving. The
  SVG is laid out in Python and written by the template. A long name takes two lines, and the
  labels are larger in print and on narrow screens so that paper stays at 8.5 pt or more. The four
  cards are never split across pages. With a first session drawn it and the journeys take the full
  width and the other two share a row, otherwise all four sit two by two.

## Report layout

Picked by the author on 2026-10-30 from three rendered prototypes: **the dashboard layout**. It
reads fastest, which is what a weekly glance needs.

- Top: week range, generated time, and an "at a glance" table with one row per app (net growth,
  store rating, crash free users, crash rate, new feedback, ad earnings, each with its change).
- Per app: eight number cards with a 12 week sparkline each (installs, uninstalls, net growth,
  listing conversion, store rating, crash free users, Play crash rate, ad earnings), four more for an
  app with Analytics (active users, new users, came back next day, minutes per user), then cards
  per section: daily installs and uninstalls, a 12 week trend, vitals bars against Play's bad
  behaviour thresholds with last week's tick, rating breakdown with every review, a table of every
  Crashlytics issue (new and regressed first), feedback cards, and AdMob per ad unit with stacked
  12 week earnings.
- Every number shows its change against last week with an arrow, coloured by better or worse
  (a rise in uninstalls, crash rate, ANR rate or bug reports is worse).
- In the PDF each app starts on a new page; about 5 A4 pages per app.
- Built on top of that, kept with the author's agreement on 2026-11-03: Crashlytics issue
  labels for early and repetitive signals, kind and state tags and console links on issue rows, a
  navigation bar per app, a phone width layout, Chart.js at device pixel ratio 2 with a redraw
  before printing, and `logs/` in the secrets check.
- Every number card and at a glance cell shows its own range in the page, since a bucket or
  vitals figure covers an older week than a fast source and the PDF has no hover.
- Rejected: a one column "newsletter" (nicest for long text, but longest and hardest to compare)
  and a dense "ledger" of tables (most compact, least friendly). Known weakness of the pick:
  review and feedback text is squeezed into two columns, so the build may give those a full width.

The prototype (`out/prototype/`, gitignored, made-up data) stays on the author's PC as the visual
reference until the real template replaces it, then gets deleted.

## Printing the PDF

Settled on 2026-10-30 by printing a test page of 8 Chart.js 4.4.1 charts (inlined, 3 A4 pages)
with Chrome 156 on the author's PC, 5 runs per variant, each checked on the rendered PDF.

- **Charts must not animate.** With Chart.js' default animation every run printed flat or
  half-drawn charts, and `--virtual-time-budget` did not fix it (one run came out blank). With
  `animation: false` (set `Chart.defaults.animation = false` before any chart is created) every
  run printed every chart fully, byte-identical run to run.
- **Chart size when printing:** Chart.js draws at the browser window's width and headless Chrome
  does not redraw on print. The 8 chart test page printed at the right size, but the fuller layout
  prototypes came out with charts clipped (x axis cut off) at Chrome's default window. What fixed
  it there: print with `--window-size=794,1123` (A4 at 96 dpi) plus a print-only CSS rule that
  scales each chart canvas to its box. Grid columns holding charts need `minmax(0, 1fr)`, or
  charts push them wider than the page. Never force canvas width and height in screen CSS: it
  makes Chart.js resize in a loop and Chrome hangs.
- **Command:** `chrome.exe --headless --disable-gpu --user-data-dir=<dedicated dir>
  --window-size=794,1123 --no-pdf-header-footer --print-to-pdf=<out.pdf> file:///<report.html>`. It exits in under a
  second and leaves no process behind.
- **`--no-pdf-header-footer` is required:** by default Chrome prints the date, title and the file's
  local path on every page, which would leak a private path into the emailed PDF.
- **A dedicated `--user-data-dir`:** without it Chrome may hand the job to the author's open
  browser session.
- **Page CSS:** Chrome defaults to US Letter, so the template sets `@page { size: A4; margin: 12mm }`,
  and `break-inside: avoid` on each section keeps a heading with its chart.
- **Exit code says nothing about the render:** Chrome returned 0 for blank PDFs too, so the run
  checks the output another way (page count or size), not the exit code.

## Phase 1 design

Grilled with the author on 2026-11-03. Sources lag differently: reviews, feedback, Crashlytics
and AdMob are current to yesterday, Play vitals about 3 days behind (its API reports a freshness
date), the bucket 4 to 7 days.

**Running it**

- `uv run weekly-report [--from YYYY-MM-DD --to YYYY-MM-DD] [--email]`, dates inclusive. Every run
  builds the HTML and opens it. `--email` also prints the PDF and sends it; the scheduled task
  passes `--email`, so a run by hand never mails by accident. The run keeps no state, so it cannot
  know whether it already sent.
- **With no dates:** periods are Monday to Sunday. Fast sources report the week that just ended;
  each lagging source reports its newest Monday to Sunday week that is complete in its data
  (normally the week before), and each section header shows its own range. So the scheduled run
  always carries complete numbers, and if a lag shrinks the report catches up by itself.
- **With dates:** one range for every section, and each source gives what it has: missing days
  show "data to <date>", a source whose window does not reach shows "not available for this
  range" (Crashlytics reaches back 90 days, the Reviews API 7, so older reviews come from the CSV
  only).
- **Comparisons:** every change is against the period of the same length just before. Where a
  source has only part of the range, the previous period is cut to the same days, so 3 days are
  never set against 7. Sparklines and trend charts show 12 periods of the range's length.
  Levels (store rating, vitals) show the value at the end of the range.
- **Days** are each source's own: Pacific Time for vitals and AdMob (their only supported zone),
  UTC for Crashlytics, undocumented (likely Pacific) for the bucket. No conversion.
- `scripts/schedule_task.ps1` registers the Task Scheduler task: Monday 11:00 (see "AdMob report" for
  why not 08:00), only when the author is logged on, catch up after a missed start, `--email`,
  output appended to `logs/scheduled-run.log` (gitignored). Running it again replaces the task.
  The author registers it with `powershell -ExecutionPolicy Bypass -File scripts\schedule_task.ps1`
  from the repo; the script does not run on import, so its trigger, settings and action can be
  built without registering.
- Output is UTF-8 whatever it is redirected to (the scheduled run redirects to a file, and the
  Windows legacy codepage cannot encode the minus sign in the summary).

**Section rules**

- Installs: `Daily User Installs` and `Daily User Uninstalls` (see "Play report bucket").
- Store rating card: the 28 day average computed from the reviews CSV (it matched Play Console's
  3.667 on 2026-11-03; the ratings CSV's total did not match Console, see "Play report bucket"),
  labelled to say so, as "28 day average rating, as of <date>". The ratings section always shows
  the range's new ratings (average and count).
- Reviews: Reviews API requested with `translationLanguage` English; a translated review shows the
  translation in `text` with `originalText` below in smaller type. A review only in the CSV shows
  its original with a language tag. A review the CSV already holds is labelled new or edited by
  its submit date; one only the API has is labelled "new or edited". Review ids are not
  remembered. A review card marks "replied"; the reply text is in the HTML only.
- Vitals: user-perceived crash and ANR rate, 28 day user weighted
  (`userPerceivedCrashRate28dUserWeighted`, `userPerceivedAnrRate28dUserWeighted`), labelled "28
  days", against Play's bad behaviour thresholds of 1.09% and 0.47%. Google's API docs do not tie a
  metric to the threshold in words; Play judges on a 28 day average, which this is. The change is
  against the value one period earlier; the sparkline samples it per period.
- Crashlytics: every issue, new and regressed first, then by users affected, events breaking ties.
- Feedback: reports whose `createdAt` falls in the range, as cards (kind, stars, liked items, app
  and Android version, message, error), plus the current count of reports not yet `handled`. The
  tool only reads and never sets `handled`.
- AdMob: as under "AdMob report".

**Output and failure**

- `out/` keeps only the latest report, overwritten every run; the author's inbox keeps the PDFs.
- The emailed PDF carries feedback text but never a bug report's `email` or `appId`; the local HTML
  shows everything. The app's deletion procedure gains a step to search Gmail for report emails
  quoting the user (a ticket in the app's repo).
- Email subject "Weekly app report, <range>"; the body is the at-a-glance table as plain text, with
  the PDF attached.
- A source that fails (expired token, outage, missing files) does not stop the report: its section
  shows the error, a problems box at the top lists every failure, and the run exits non-zero. If
  Gmail fails or Chrome prints a blank PDF, the run logs to `logs/` and exits non-zero. No other
  alerts.
- Chrome is found at its standard install paths, with an optional override in `config/report.toml`.

**Code**

```
src/weekly_report/
  __main__.py        command line, runs everything
  config.py          reads config/apps/*.toml and config/report.toml
  periods.py         picks each source's period
  model.py           plain dataclasses: Metric(value, previous, series), sections, AppReport
  sources/
    shared.py        SourceError, how far a source reaches, service account sign in
    play_bucket.py   Play Console exports: installs, uninstalls, listing
    play_reviews.py  Play reviews CSV and the reviews API
    play_vitals.py   Play Developer Reporting: crash and ANR rates
    crashlytics.py   Crashlytics reports
    feedback.py      Firestore user feedback
    admob.py         AdMob network reports
    analytics.py     Google Analytics users, retention, funnels and what people do
    analytics_export.py  new users' first sessions, from the BigQuery export
  formatting.py      how numbers and changes are written, and the texts that stand in
  headlines.py       Headline, the CARDS, GLANCE and SECTIONS registries, cells and figures
  charts.py          Chart.js configurations as plain dicts
  sankey.py          the first session flow laid out as SVG shapes
  render.py          Jinja2 template to one HTML file, Chart.js inlined, and the text summary
  pdf.py             headless Chrome, then a page count check
  mail.py            Gmail send
  templates/report.html.j2, macros.html.j2, sections/*.html.j2 (one per section)
  vendor/chart.umd.min.js   Chart.js 4.4.1, MIT, vendored (agreed 2026-11-03)
```

- Each source splits into a thin `fetch` (network calls only) and pure parse and summarise
  functions (bytes or dicts in, dataclasses out). Tests cover the pure functions with made-up
  fixtures and never call Google; `scripts/smoke_check.py` and real runs prove `fetch`.
- The code loops over every app config but is built and tested with one app. How a second app
  with less data shows is left until one joins.
- First slice (tracer bullet): Play new installs for the default period, from config through
  HTML, PDF and email. It proves UTF-16 parsing, the lag aware period picker and the comparison
  first; every other section is its own ticket on top.

**Running it remotely**

- From the phone through Remote Control into any Claude session open on the PC, whatever project
  it is in. The PC is always on, and the keys never leave it.
- A global skill in the author's Claude config folder (not committed, since it holds a local
  path), `/run-report [from] [to]`, runs `uv run --directory <repo> weekly-report --email
  --no-open` with the dates given or the default period. `--no-open` keeps an unattended PC from
  showing the report on screen. The repo's README documents what it runs.
- **The command line never prints review or feedback text**, only the period, counts, the
  problems list and where the files went. The skill passes on only that and never opens the
  report files, so no user-written text reaches a Claude transcript. The author reads the report,
  feedback included, in the emailed PDF.
- A remote run costs a few thousand Claude tokens; the weekly run stays on Task Scheduler with
  none.
- **A skill can be invoked over Remote Control** (settled 2026-11-03): the author typed
  `/run-report` on the phone into a desktop app session on the PC, it ran the command with no
  permission prompt, and the PDF arrived. That session was in this repo; the skill is global and
  passes `--directory`, so the session's project does not change what runs.

## Outside this project

Urgent problems are not this tool's job. Crashlytics' own new, regressed and trending issue emails
and Play Console's vitals threshold emails cover them; turning those on is a ticket in each app's
repo. This tool sends no alerts of its own.

## Rejected, and why

- **Firebase console as the hub** (linking AdMob and Play to Firebase): Play reviews, ratings and
  vitals still stay in Play Console, so it is never one place.
- **Looker Studio over BigQuery:** the only real live dashboard, but long history needs billing on
  (sandbox tables expire after 60 days), Play and AdMob have no native connectors, and feedback text
  has no connector at all. Rejected for the "free" constraint.
- **Paid aggregators** (Appfigures, AppFollow and similar): monthly fee, weak on Crashlytics and
  Firestore.
- **A weekly Claude routine publishing a claude.ai artifact:** pretty and could interpret, but costs
  Claude budget every week (reading a 30 to 60 KB report is roughly a short chat), needs Google
  credentials in a cloud agent, and drifts run to run. An on demand artifact was then offered
  and declined on 2026-11-03: Claude must read a page to publish it, so a full report would put
  feedback text in a transcript, and a numbers only one leaves out the feedback the author mostly
  cares about. Email is the remote path.
- **Running remotely from a Claude cloud session** (2026-11-03): it would work with the PC off,
  but the service account key and both OAuth tokens would sit in the cloud environment's plain
  environment variables, which Claude Code's docs warn against for secrets (its network secrets
  only attach header keys, and Google's keys must be exchanged by the tool itself), and report
  text would be built next to an agent holding `gmail.send`. A cloud session also cannot reach
  the PC. The one workable bridge, a PC task polling GitHub for a trigger from the author's
  account, is kept as an option if Remote Control proves annoying: it costs a poller, `gh`
  signed in on the PC, an author-only filter and a public trace unless a private repo is used.
- **Crashlytics BigQuery export** (sandbox, as the Crashlytics source): free, but the export has
  no issue signals or state, so new and regressed issues cannot be told apart once its 60 day
  tables expire. It also needs a console link by the author, the sessions export for crash free
  users, a daily batch lag, and `google-cloud-bigquery`. Kept only as the fallback named under
  "Crashlytics source".
- **A GitHub issue per week:** cannot show charts.
- **A weekly history snapshot** (planned until 2026-11-03): every chart fits in the sources' own
  windows, so it only added state, an empty first run and a gap after a missed week.
- **Mocking the Google clients in tests:** such tests mostly test the mocks.
- **Chart.js from a CDN:** printing would depend on the network and its timing.
- **Living inside the first app's repo:** the author wants it for later apps too.
- **Dart** (the first choice, dropped the same day): the author knows it and `dart compile exe`
  gives Task Scheduler one native binary, but the work is mostly Google API glue, CSV parsing and
  HTML templating, where Python is stronger. Google ships first-party Python clients for Firestore,
  Cloud Storage, BigQuery and GA4 (Dart's `googleapis` is generated REST, and Firestore comes back
  as hand-unwrapped typed values); Dart has no built-in CSV parser or UTF-16 decoder for Play's
  report files; Jinja2 is a mature template engine with no settled Dart equivalent.

## Unverified, check before the spec rests on it

Nothing is open.

## Open questions for the spec

None open. Phase 1 is grilled and specced as issue #9.
