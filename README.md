# EFL Receiving Control

A Streamlit application for comparing ASN documents with Korber inventory,
tracking discrepancies, and recording completed AX goods receipts. Cloudflare D1
stores the records through an authenticated Worker API. Optional Cloudflare R2
storage holds original documents. See [D1 setup](cloudflare/README.md).

## Workflow

1. Upload and review an ASN Excel or PDF document.
2. Save the ASN as **Awaiting Inventory**. Inventory may arrive immediately or later.
3. Preview the inventory report, confirm it, then import. When automation is
   enabled, relevant open ASNs are compared.
4. Matched ASNs become **Korber GRN Done** and enter **AX GRN Pending**.
5. Record the actual AX reference and posting date after posting in AX.
6. Once both stages are complete, the ASN becomes **Fully Complete**.

The app records AX completion; it does not post transactions into AX itself.
Comparison previews do not save statuses, update queues, or generate email logs.

## Run locally

Python 3.12 is the supported development runtime.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .streamlit/secrets.toml.example .streamlit/secrets.toml
# Fill in the local secrets file before starting the app.
.\.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS/Linux, use `.venv/bin/python` instead of the Windows interpreter path.

## Configuration

Deploy the Worker and apply the D1 SQL migrations as described in the setup guide.
Populate `[cloudflare_d1].api_url` and `api_token` in the local secrets file. The
token must match the Worker's `API_TOKEN` secret (at least 32 random characters).
The app uses D1 only; no Google service account or Sheets connection is required.

Set `[auth].central_password` for Central System access. Alternatively, set the
`GRN_CENTRAL_PASSWORD` environment variable, which takes precedence. There is no
hardcoded Central System password. Dashboard access remains a separate mode.
Dashboard mode is read-only: it permits viewing and exports, but cannot save or
clear holds, manually close discrepancies, or run reconciliation. Use Central
System for receiving operations. Dashboard mode has no password prompt, so host
the application behind your organization's access controls when required.

On first use, review **Administration → Settings**: verify the database schema,
check matching rules, configure automation, and replace the seeded admin PIN.
Use a separate D1 database for testing.

R2 attachments are optional. To enable them, populate `[cloudflare_r2]` in the
secrets file. The configured public base URL must serve uploaded objects.
Without R2, ASN/inventory imports and reconciliation remain available.

For Streamlit hosting, configure these same secrets in the hosting dashboard;
do not upload the local secrets file to GitHub.

## Matching and inventory updates

- Inventory merge key: **Pallet + Item Number + Lot Number**.
- New combinations are added. Existing rows are replaced only when Actual Qty
  changes; unchanged rows are retained without duplication.
- Rows absent from an upload remain stored.
- ASN matching uses **HU ID ↔ Pallet**, then checks quantity, item, lot and ASN
  according to the configured rules.
- New ASNs without related inventory remain Awaiting Inventory. Previously
  checked receipts are rechecked so a disappearing HU can be detected.
- Later matching inventory resolves open discrepancies automatically.
- Completed AX receipts are not automatically requeued. Approved variance
  handling requires an explicit reason, remark and confirmation.

## Screens

Overview, ASN Register, Upload ASN, Inventory, Discrepancies, AX Posting and
Reports & Pending form the main navigation. More tools contains manual
reconciliation, attachments, discrepancy email drafts and cross-table search.
Administration contains settings, direct data editing and maintenance tools.
Data Manager opens in preview mode; enable direct editing to change a table.
Manual reconciliation separates read-only preview from the saved run and shows
the source and receipt selection belonging to the last result.

Exports include receipt summaries, line details, pending holds, discrepancies
and completed receipts. Quantities retain their units of measure.
The finalize report's **Discrepancies** sheet contains open findings only.
**Discrepancy history** includes all statuses and preserves original quantities,
action details and resolution/closure timestamps. **Line details** contains the
current saved comparison; resolved history retains the original variance.

## Project structure

| File | Responsibility |
| --- | --- |
| `app.py` | Streamlit pages, session state and user actions |
| `ui.py` | Shared styling and interface components |
| `pipeline.py` | Inventory merge, comparison preview and saved reconciliation |
| `matching.py` | Matching, receipt summaries and discrepancy calculations |
| `parsing.py` | Excel/PDF parsing and embedded image extraction |
| `data_store.py` | D1 data access and transaction boundaries |
| `d1_backend.py` | Authenticated D1 adapter, row deltas and conflict detection |
| `cloudflare/` | Worker API, SQL migrations and local integration tests |
| `schema.py` | Sheet columns, statuses and initial settings |
| `reporting.py` | Excel reports and email draft formatting |
| `storage.py` | Optional Cloudflare R2 document storage |
| `realtime.py` | Session refresh controls |
| `assets.py` | Bundled branding assets |

## Checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
node --test cloudflare/worker.test.mjs
.\.venv\Scripts\python.exe -m compileall -q .
git diff --check
```

The tests use mocked storage or a disposable in-memory SQLite-backed Worker.
They require Node 22+ for local integration tests, never use live credentials,
and do not modify cloud data. GitHub Actions runs Python and Worker checks.
Actual D1/R2 acceptance tests need configured test services.

## Files kept out of Git

Local secrets, environment files, service-account keys, virtual environments,
imported Excel/PDF reports, logs, caches and local QA captures are ignored.
Commit the placeholder secrets example and theme configuration only.
