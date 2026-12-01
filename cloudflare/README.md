# D1 setup

The app uses D1 only through an authenticated Worker. The earlier Google Sheets
migration is complete; the original source and local snapshot are retained as
historical backups. R2 is optional.

## Local verification

Use Python 3.12 with the project's dependencies and Node 22 or newer:

```powershell
..\.venv\Scripts\python.exe -m unittest discover -v
node --test cloudflare/worker.test.mjs
```

The integration tests start a temporary localhost Worker backed by an in-memory
SQLite database. They do not call Google or Cloudflare, and discard test records
when finished. This is not a deployed D1 performance or quota benchmark.

## Create a Cloudflare test backend

Run the following from this `cloudflare` folder. Wrangler is Cloudflare's official
CLI; authenticate with the company-approved Cloudflare account.

```powershell
npx wrangler login
npx wrangler d1 create efl-receiving-test
```

Copy the returned database ID into `wrangler.jsonc`. Keep `ENVIRONMENT="test"`
and `DATABASE_LABEL="efl-receiving-test"` for the initial migration.

```powershell
npx wrangler d1 migrations apply efl-receiving-test --remote
npx wrangler secret put API_TOKEN
npx wrangler deploy
```

Enter a new random secret of at least 32 characters at the secret prompt. Use the
same value in the app's private `[cloudflare_d1].api_token`; never commit it, put
it in a URL, or send it to a browser. The deployed API rejects unauthenticated
requests. Only the Streamlit server uses this token. Do not expose a generic SQL
endpoint. The account API token and the Worker API_TOKEN are different secrets.

In the app's ignored `.streamlit/secrets.toml`, add:

```toml
[database]
backend = "d1"

[cloudflare_d1]
api_url = "https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev"
api_token = "YOUR_RANDOM_WORKER_SECRET"
```

Environment equivalents are
`GRN_DATA_BACKEND`, `GRN_D1_API_URL`, and `GRN_D1_API_TOKEN`.

## Separate production backend

`wrangler.jsonc` targets the test backend. `wrangler.production.jsonc` targets
the separate `efl-receiving-prod` database and `efl-receiving-api-prod` Worker.
Always pass the production config explicitly, from this folder:

```powershell
npx.cmd wrangler d1 migrations apply efl-receiving-prod --remote --config wrangler.production.jsonc
npx.cmd wrangler secret put API_TOKEN --config wrangler.production.jsonc
npx.cmd wrangler deploy --config wrangler.production.jsonc
```

Use a separate production secret of at least 32 random characters. Keep it in a
password manager and the ignored app secrets file, never this repository.
Set the app's private D1 URL to the deployed production Worker URL and its token
to that same production secret, then restart Streamlit. Verify status reports
`environment=production` and `database_label=efl-receiving-prod` before writing.
For a fresh database, initialize defaults in Settings and configure operators,
matching rules and automation. Change the seeded admin PIN before real use.
Preview version URLs are deliberately disabled; the normal authenticated
workers.dev endpoint remains enabled.

Transaction-only reset in Maintenance retains users and settings but permanently
removes operational records. Use it only for a database containing disposable test
data, with other operators' writes paused. Never reset mixed real and test data.

## Back up and restore records

Pause all app writes while taking a backup: the export reads tables in sequence,
not one atomic snapshot. Run these from the project root. `export` now reads D1;
it does not access Google Sheets. Previously saved snapshots remain compatible.

```powershell
..\.venv\Scripts\python.exe tools/migrate_d1.py export migration-backups/d1-backup.json
..\.venv\Scripts\python.exe tools/migrate_d1.py import-test migration-backups/d1-backup.json --expected-target efl-receiving-test
..\.venv\Scripts\python.exe tools/migrate_d1.py verify-test migration-backups/d1-backup.json --expected-target efl-receiving-test
```

Import requires an empty test database and validates every key before writing.
It commits all tables together, or fails without importing. Oversized operations
are rejected rather than partially imported. If the backup exceeds the request
or batch limit, do not split production writes manually: implement staged import
and verification before proceeding. A verification-only run can be repeated.

Settings → Storage & schema verifies migrations and can seed default masters
when starting a new empty test database instead of importing. Do not seed before
importing an existing snapshot. Original Google Sheets records remain untouched.

## What is implemented

- Native SQL tables and indexes generated from `schema.py`; stable IDs and decimal
  quantity strings are preserved exactly. Numeric calculations remain in the
  existing tested Python matcher, avoiding floating-point conversion on import.
- Only changed rows are written. All tables read during a transaction have their
  revisions checked at commit; stale edits are rejected with HTTP 409.
- Inventory import plus comparison, saved reconciliation, ASN detail/summary save,
  AX completion and pending updates use transaction boundaries on D1.
- Worker write request IDs are recorded in the same transaction. Transport retries
  replay the same request ID instead of repeating mutations.
- Reads use the primary database, revision-checked pagination and no cross-session
  cache. A failed read raises an error rather than displaying a false empty table.
- Existing Dashboard restrictions and Central login remain in the Streamlit app.

## Limits and remaining acceptance work

The compatibility layer still reads complete tables for matching/reports. It does
not yet move filtering or reconciliation into SQL. Do not claim faster imports
without a real D1 benchmark. Requests are limited to 1.8 MB, records/chunks to
100 KB, and writes to 45 statements; these guards avoid oversized atomic writes.
Historical tables continue to grow; archive policies and request-log retention
must be agreed before sustained production use.

Before production: repeat UI acceptance tests on the deployed test Worker, compare
report values, benchmark realistic inventory sizes and simultaneous operators,
check D1/Worker usage, test network retries and backup restore, and arrange company
access and credential ownership. Maintenance actions should be performed only
while other writes are paused. File uploads are parsed; originals are not kept
unless R2 is configured separately.

An old backup is not a current rollback target after new writes. Restore only
after reconciling newer records. The supplied import tool intentionally refuses
production targets; production cutover is a separate reviewed step after testing.

When changing `schema.py`, regenerate the allowlist with `tools/generate_d1.py`
and review a new SQL migration for existing databases. Do not reapply or rewrite
the initial migration on a populated database.

References: [D1 transaction batches](https://developers.cloudflare.com/d1/worker-api/d1-database/),
[D1 limits](https://developers.cloudflare.com/d1/platform/limits/),
[Wrangler configuration](https://developers.cloudflare.com/workers/wrangler/configuration/).
