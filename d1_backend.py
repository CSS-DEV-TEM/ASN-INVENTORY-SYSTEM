"""D1 adapter using a private Worker API; never sends Cloudflare account credentials.

The compatibility layer keeps identifiers/decimal quantities as exact text.
Writes send only changed records and use revisions to reject concurrent edits.
Reads fail closed: a network error must never masquerade as an empty database.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import uuid

import pandas as pd
import streamlit as st

import schema
from parsing import clean

_state = ContextVar("d1_work", default=None)


class D1Error(RuntimeError):
    pass


class D1Conflict(D1Error):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _config():
    try:
        cfg = dict(st.secrets.get("cloudflare_d1", {}))
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        cfg = {}
    url = os.environ.get("GRN_D1_API_URL", cfg.get("api_url", "")).rstrip("/")
    token = os.environ.get("GRN_D1_API_TOKEN", cfg.get("api_token", ""))
    parsed = urlsplit(url)
    local = parsed.hostname in {"localhost", "127.0.0.1"}
    if not url or not token or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise D1Error("Configure cloudflare_d1.api_url and api_token before selecting D1.")
    if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
        raise D1Error("D1 API requires HTTPS (HTTP is allowed only on localhost).")
    return url, token


def _request(body):
    url, token = _config()
    raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > 1_800_000:
        raise D1Error("This operation exceeds the safe D1 request size. Import smaller batches.")
    req = Request(url + "/v1/rpc", data=raw, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
        "Accept": "application/json", "User-Agent": "EFL-Receiving-Control/1.0",
    }, method="POST")
    # Only reads retry automatically. An uncertain write is retried with the same
    # request ID, which the Worker records atomically with the data changes.
    for attempt in range(3):
        try:
            with build_opener(_NoRedirect()).open(req, timeout=35) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 409:
                raise D1Conflict("Another operator changed these records. Refresh and review before saving again.") from None
            if exc.code == 403 and "application/json" not in exc.headers.get("Content-Type", ""):
                raise D1Error("Cloudflare rejected the API client before it reached the Worker (HTTP 403). Check edge rules and the app's User-Agent; this is not necessarily a token mismatch.") from None
            if exc.code in {401, 403}:
                raise D1Error("D1 API authentication failed. Check the Worker secret and app token.") from None
            if exc.code not in {429, 502, 503, 504} or attempt == 2:
                raise D1Error(f"D1 API request failed (HTTP {exc.code}). No empty-data fallback was used.") from None
        except (URLError, TimeoutError, OSError):
            if attempt == 2:
                raise D1Error("D1 connection failed. A write may have committed; refresh to verify before repeating it.") from None
        time.sleep(.25 * (attempt + 1))


def _cfg(key):
    if key not in schema.SHEETS:
        raise ValueError("Unknown data table")
    return schema.SHEETS[key]


def _load(key):
    headers = _cfg(key)["headers"]
    rows, cursor, revision = [], None, None
    while True:
        result = _request({"op": "read", "table": key, "cursor": cursor, "revision": revision})
        if result.get("headers") != headers:
            raise D1Error("D1 schema differs from this app. Apply the matching migrations first.")
        revision = result["revision"]
        rows.extend(result["rows"])
        cursor = result.get("cursor")
        if cursor is None:
            break
    return pd.DataFrame(rows, columns=headers).fillna("").astype(str), revision


@contextmanager
def transaction():
    if _state.get() is not None:
        yield
        return
    work = {"base": {}, "pending": {}}
    token = _state.set(work)
    try:
        yield
        _commit(work)
    finally:
        _state.reset(token)


def get_df(key):
    work = _state.get()
    if work is None:
        frame, revision = _load(key)
    else:
        if key not in work["base"]:
            work["base"][key] = _load(key)
        frame, revision = work["base"][key]
        frame = work["pending"].get(key, frame)
    frame = frame.copy(deep=True)
    frame.attrs["d1_revision"] = revision
    return frame


def _identity(key, row):
    cfg = _cfg(key)
    if cfg.get("key"):
        value = clean(row.get(cfg["key"]))
        if not value:
            raise D1Error(f"{key} requires {cfg['key']} on every row.")
        return value
    parts = [clean(row.get(c)).upper() for c in ("PALLET", "ITEM NUMBER", "LOT NUMBER")]
    if not any(parts):
        raise D1Error("Inventory requires a pallet/item/lot key.")
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def _records(key, frame):
    records = {}
    for row in frame.reindex(columns=_cfg(key)["headers"]).astype(object).fillna("").astype(str).to_dict("records"):
        ident = _identity(key, row)
        if ident in records:
            raise D1Error(f"Duplicate key in {key}. Review the source before importing.")
        records[ident] = row
    return records


def _commit(work):
    changes = []
    for key, target in work["pending"].items():
        old, rev = work["base"][key]
        before, after = _records(key, old), _records(key, target)
        put = [{"key": k, "values": list(row.values())} for k, row in after.items() if before.get(k) != row]
        delete = [k for k in before if k not in after]
        if put or delete:
            changes.append({"table": key, "revision": rev, "put": put, "delete": delete})
    if changes:
        _request({"op": "apply", "request_id": str(uuid.uuid4()), "changes": changes,
                  "checks": [{"table": key, "revision": revision}
                             for key, (_, revision) in work["base"].items()]})


def overwrite(key, frame):
    if _state.get() is None:
        with transaction():
            overwrite(key, frame)
        return
    work = _state.get()
    if key not in work["base"]:
        work["base"][key] = _load(key)
    expected = frame.attrs.get("d1_revision")
    if expected is not None and expected != work["base"][key][1]:
        raise D1Conflict("Data changed since this screen was loaded. Refresh before saving.")
    _records(key, frame)
    work["pending"][key] = frame.reindex(columns=_cfg(key)["headers"]).astype(object).fillna("").astype(str)


def append_rows(key, rows):
    if not rows:
        return
    with transaction():
        old = get_df(key)
        new = pd.DataFrame(rows, columns=_cfg(key)["headers"]).fillna("").astype(str)
        overwrite(key, pd.concat([old, new], ignore_index=True))


def upsert(key, rows):
    if not rows:
        return 0, 0
    cfg = _cfg(key)
    if not cfg.get("key"):
        append_rows(key, [[r.get(h, "") for h in cfg["headers"]] for r in rows])
        return len(rows), 0
    with transaction():
        frame = get_df(key)
        current = _records(key, frame)
        added = updated = 0
        for row in rows:
            ident = _identity(key, row)
            new = {h: "" if row.get(h) is None else str(row.get(h, "")) for h in cfg["headers"]}
            if ident in current:
                current[ident] = {h: value if value.strip() else current[ident][h] for h, value in new.items()}
                updated += 1
            else:
                current[ident] = new
                added += 1
        overwrite(key, pd.DataFrame(current.values(), columns=cfg["headers"]))
    return added, updated


def replace_rows(key, new_df, key_values):
    with transaction():
        old = get_df(key)
        column = _cfg(key)["key"]
        if column:
            old = old[~old[column].astype(str).str.strip().isin([str(v).strip() for v in key_values])]
        overwrite(key, pd.concat([old, new_df], ignore_index=True))


def upsert_by(key, rows, key_cols, fallback_cols=None):
    def ident(row):
        parts = [clean(row.get(c)).upper() for c in key_cols]
        if not any(parts) and fallback_cols:
            parts = [clean(row.get(c)).upper() for c in fallback_cols]
        return tuple(parts)
    with transaction():
        old = get_df(key).to_dict("records")
        index = {ident(row): i for i, row in enumerate(old)}
        added = replaced = 0
        for row in rows:
            k = ident(row)
            if k in index:
                old[index[k]] = row
                replaced += 1
            else:
                index[k] = len(old)
                old.append(row)
                added += 1
        overwrite(key, pd.DataFrame(old, columns=_cfg(key)["headers"]))
    return added, replaced


def delete_where(key, column, values):
    with transaction():
        frame = get_df(key)
        mask = frame[column].str.strip().isin({str(v).strip() for v in values})
        count = int(mask.sum())
        overwrite(key, frame[~mask])
    return count


def clear_sheet(key):
    with transaction():
        count = len(get_df(key))
        overwrite(key, pd.DataFrame(columns=_cfg(key)["headers"]))
    return count


def reset_database(keys):
    with transaction():
        return {key: clear_sheet(key) for key in keys}


def ensure_all(seed_masters=True):
    # Schema changes are explicit deployment migrations, never opportunistic DDL.
    status = sheet_status()
    if (status["Exists"] != "yes").any() or (status["Missing columns"] != "-").any():
        raise D1Error("Apply D1 migrations before using this app.")
    if seed_masters:
        with transaction():
            for key, cfg in schema.SHEETS.items():
                if cfg.get("seed") and get_df(key).empty:
                    append_rows(key, cfg["seed"])
    return [], []


def ensure_missing_once():
    # Connection validation only. Seeding is a deliberate Settings action.
    result = _request({"op": "status"})
    if result.get("schema_version") != 1:
        raise D1Error("D1 schema version is unsupported.")
    return []


def has_sheet(key):
    return key in schema.SHEETS


def sheet_status():
    result = _request({"op": "status"})
    return pd.DataFrame([{
        "Sheet": key, "Type": cfg["kind"], "Exists": "yes" if key in result["tables"] else "no",
        "Data rows": result["tables"].get(key, {}).get("count", 0), "Columns": len(cfg["headers"]),
        "Missing columns": ", ".join(h for h in cfg["headers"] if h not in result["tables"].get(key, {}).get("headers", [])) or "-",
    } for key, cfg in schema.SHEETS.items()])


def missing_columns():
    return {r["Sheet"]: r["Missing columns"].split(", ") for r in sheet_status().to_dict("records") if r["Missing columns"] != "-"}


def settings_dict():
    data = {row["KEY"]: row["VALUE"] for row in get_df("SETTINGS").to_dict("records")}
    for key, value, _ in schema.DEFAULT_SETTINGS:
        data.setdefault(key, value)
    return data


def save_settings(values):
    with transaction():
        old = get_df("SETTINGS")
        desc = {r["KEY"]: r["DESCRIPTION"] for r in old.to_dict("records")}
        for key, _, text in schema.DEFAULT_SETTINGS:
            desc.setdefault(key, text)
        upsert("SETTINGS", [{"KEY": k, "VALUE": v, "DESCRIPTION": desc.get(k, "")} for k, v in values.items()])


def setting_bool(values, key, default=True):
    return str(values.get(key, "Y" if default else "N")).strip().upper() in {"Y", "YES", "TRUE", "1"}


def setting_float(values, key, default=0.0):
    try:
        return float(str(values.get(key, default)).strip() or default)
    except (TypeError, ValueError):
        return default


def refresh():
    pass  # Reads are uncached; transaction snapshots only live for one operation.


