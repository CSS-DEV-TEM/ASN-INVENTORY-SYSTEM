"""
app.py
======
ASN to Korber GRN Control System (Streamlit + Google Sheets).

Flow
    ASN Upload (Excel or PDF)  ->  Inventory upload
        -> reconciliation runs automatically, no further input needed
        -> tallied lines become Korber GRN Done and move to AX GRN Pending
        -> mismatches raise discrepancies and an email is generated
        -> AX GRN Done  ->  Fully Complete
"""
from __future__ import annotations

import hmac
import mimetypes
import os
import uuid
from datetime import date, datetime

import pandas as pd
import streamlit as st

import assets
import gsheets
import matching
import parsing
import pipeline
import realtime
import reporting
import schema
import storage
import ui
from matching import nkey, now_str
from parsing import clean, fmt_num, to_num
from ui import ACCENT, DANGER, INFO, INK, LINE, MUTED, OK, WARN

st.set_page_config(page_title="ASN / GRN Control System",
                   page_icon="\U0001F4E6", layout="wide")
ui.inject_css()
ui.footer()
ui.inject_enterprise_theme()
st.markdown("""
<style>
@media (min-width: 901px) {
    html { font-size: 13px !important; }
    [data-testid="stMain"] p,
    [data-testid="stMain"] label,
    [data-testid="stSidebar"] button p { font-size: 13px !important; }
    [data-testid="stMain"] input,
    [data-testid="stMain"] textarea { font-size: 13px !important; }
    [data-testid="stSidebar"] { width:242px !important; min-width:242px !important; }
    [data-testid="stSidebar"][data-collapsed="true"] { width:0 !important; min-width:0 !important; }
}
@media (max-width: 900px) { html { font-size: 16px !important; } }
</style>
""", unsafe_allow_html=True)


def attach_file_type(filename: str) -> str:
    """Classify an attachment by extension for the ATTACHMENTS sheet."""
    ext = str(filename or "").lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        return "PDF"
    if ext in ("xlsx", "xls", "xlsm"):
        return "EXCEL"
    if ext in ("jpg", "jpeg", "png", "webp", "gif", "bmp"):
        return "IMAGE"
    return "FILE"


def attachment_download(col, row, key_prefix: str):
    """
    Render a download control for one ATTACHMENTS row.

    Images were uploaded as-is, so a direct link to their R2 URL is a
    real download. PDFs and Excel files were stored gzip-compressed to
    save space, so a direct link would just hand back a raw .gz blob —
    instead this fetches it, decompresses it losslessly, and offers the
    exact original file. That takes a moment, so it's a two-step click:
    "Download" fetches it, then "Save file" is the real browser download.
    """
    aid = row["ATTACH ID"]
    url = str(row["FILE URL"])
    if not url.endswith(".gz"):
        col.link_button("⬇ Download", url, use_container_width=True,
                        key=f"{key_prefix}_{aid}")
        return

    cache_key = f"_dlbytes_{aid}"
    if SS.get(cache_key) is not None:
        mime = mimetypes.guess_type(row["FILE NAME"])[0] or "application/octet-stream"
        col.download_button("💾 Save file", SS[cache_key],
                            file_name=row["FILE NAME"], mime=mime,
                            use_container_width=True,
                            key=f"{key_prefix}_save_{aid}")
    else:
        if col.button("⬇ Download", key=f"{key_prefix}_prep_{aid}",
                      use_container_width=True):
            with st.spinner("Decompressing..."):
                try:
                    SS[cache_key] = storage.download_decompressed(url)
                except Exception as e:
                    st.error(f"Couldn't fetch that file: {e}")
                    st.stop()
            st.rerun()


def finalize_bytes(start_date=None, end_date=None) -> bytes:
    """Build the finalize summary workbook from whatever is on the sheets.

    Optionally filters by date range if start_date and end_date are provided.
    """
    st_ = gsheets.settings_dict()
    summ = gsheets.get_df("ASN_SUMMARY").copy()
    det = gsheets.get_df("ASN_DETAIL").copy()
    disc = gsheets.get_df("DISCREPANCY").copy()
    ax = gsheets.get_df("AX_GRN").copy()
    pend = gsheets.get_df("PENDING").copy()

    # Filter by date range if provided
    if start_date and end_date:
        date_col = "CREATED AT" if "CREATED AT" in summ.columns else "UPLOAD DATE" if "UPLOAD DATE" in summ.columns else None
        if date_col and date_col in summ.columns and not summ.empty:
            try:
                summ[date_col] = pd.to_datetime(summ[date_col], errors='coerce')
                mask = (summ[date_col].dt.date >= start_date) & (summ[date_col].dt.date <= end_date)
                summ = summ[mask]

                # Filter detail/discrepancy/AX GRN to the same ASN set as the
                # filtered summary — including when that set is now empty, so
                # the workbook's sheets stay consistent with each other
                # instead of the detail tabs silently keeping unrelated rows.
                asn_nos = set(summ["ASN NO"].dropna()) if "ASN NO" in summ.columns else set()
                if "ASN NO" in det.columns:
                    det = det[det["ASN NO"].isin(asn_nos)]
                if "ASN NO" in disc.columns:
                    disc = disc[disc["ASN NO"].isin(asn_nos)]
                if "ASN NO" in ax.columns:
                    ax = ax[ax["ASN NO"].isin(asn_nos)]
            except Exception:
                pass  # If date filtering fails, use all data

    return reporting.finalize_report(
        summ, det, disc, ax, pend,
        company=st_.get("COMPANY", "EFL"), site=st_.get("SITE", ""),
        client=st_.get("CLIENT_CODE", ""),
        generated_by=SS.get("user") or "")


def pick(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """
    Select only the columns that actually exist.

    A sheet created before a schema change is missing the newer columns
    until Setup rebuilds it, and a hard-coded selection would raise
    KeyError. Skipping the absent ones keeps the page usable either way.
    """
    if df is None or df.empty:
        return df
    return df[[c for c in cols if c in df.columns]]


def show(df: pd.DataFrame, height: int | None = None, n: int = 3000,
         empty_msg: str = "Nothing to show yet."):
    if df is None or df.empty:
        ui.empty("\u2014", empty_msg)
        return
    st.dataframe(df.head(n), width="stretch", hide_index=True,
                 height=height or min(60 + 34 * min(len(df), 15), 560))


def hero(title: str, sub: str = "", icon: str = "\u25A0", badges=None):
    ui.page_header(icon, title, sub, badges)


def kpi(col, value, label, color=INK, note=""):
    tone = {ACCENT: "accent", OK: "ok", WARN: "warn",
            DANGER: "danger", INFO: "info"}.get(color, "")
    c = ui.TONES.get(tone, "")
    edge = f'<div class="edge" style="background:{c}"></div>' if c else ""
    vcol = f"color:{c}" if c else ""
    col.markdown(
        f'<div class="stat">{edge}<div class="v" style="{vcol}">{ui.esc(value)}</div>'
        f'<div class="l">{ui.esc(label)}</div>'
        + (f'<div class="n">{ui.esc(note)}</div>' if note else "")
        + "</div>", unsafe_allow_html=True)


def pill(text: str) -> str:
    c = schema.STATUS_COLORS.get(text, MUTED)
    return (f'<span class="bdg" style="color:{c};border-color:{c}44;'
            f'background:{c}12">{ui.esc(text)}</span>')


# ───────────────────────────── session ─────────────────────────────
SS = st.session_state
SS.setdefault("user", "")
SS.setdefault("role", "user")
SS.setdefault("access_level", None)          # None | "dashboard" | "central"
SS.setdefault("parsed_asn", {})
SS.setdefault("inv_df", None)
SS.setdefault("inv_note", "")
SS.setdefault("auto", None)          # last automatic reconciliation result
SS.setdefault("recon", None)         # last manual reconciliation result
SS.setdefault("email", None)
SS.setdefault("backup", None)
SS.setdefault("drive_diag", None)
realtime.init()

# Pages the restricted "Dashboard" login can see. Central System sees
# everything, unrestricted.
RESTRICTED_PAGES = ["Dashboard", "Pending List", "Discrepancies",
                     "Attachments", "Search"]
def central_password() -> str:
    """Read the login password from deployment configuration, never source code."""
    configured = os.environ.get("GRN_CENTRAL_PASSWORD", "")
    if configured:
        return configured
    try:
        return str(st.secrets.get("auth", {}).get("central_password", ""))
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        return ""

# ───────────────────────────── login gate ─────────────────────────────
if SS["access_level"] is None:
    st.markdown("""
    <style>
    [data-testid="stAppViewContainer"] { isolation: isolate; }
    [data-testid="stAppViewContainer"]::before,
    [data-testid="stAppViewContainer"]::after {
        content: "";
        position: fixed;
        width: min(70vw, 920px);
        height: min(70vw, 920px);
        pointer-events: none;
        z-index: 0;
        border-radius: 50%;
        filter: blur(65px);
        opacity: .85;
        background: radial-gradient(ellipse, rgba(16,210,183,.42), rgba(10,129,154,.18) 45%, transparent 70%);
        animation: login-aurora-drift 14s ease-in-out infinite alternate;
    }
    [data-testid="stAppViewContainer"]::before { top: -28%; left: -15%; }
    [data-testid="stAppViewContainer"]::after {
        bottom: -40%; right: -15%;
        background: radial-gradient(ellipse, rgba(55,130,238,.38), rgba(23,160,175,.18) 45%, transparent 70%);
        animation-duration: 18s;
        animation-delay: -7s;
        animation-direction: alternate-reverse;
    }
    @keyframes login-aurora-drift {
        from { transform: translate3d(0,0,0) scale(1); }
        to { transform: translate3d(22vw,18vh,0) scale(1.25); }
    }
    [data-testid="stMain"] { position: relative; z-index: 1; }
    .login-network {
        position:fixed; inset:0; pointer-events:none; z-index:0; overflow:hidden;
        background-image:linear-gradient(rgba(84,188,202,.045) 1px,transparent 1px),
                         linear-gradient(90deg,rgba(84,188,202,.045) 1px,transparent 1px);
        background-size:64px 64px;
    }
    [data-testid="stElementContainer"]:has(.login-network) {
        position:absolute; height:0; min-height:0; margin:0;
    }
    .login-network svg { width:100%; height:100%; }
    .login-route { fill:none; stroke:#57b9c5; stroke-width:1; opacity:.25; }
    .login-shipment {
        fill:none; stroke:#50f0d1; stroke-width:2.5;
        stroke-linecap:round; stroke-dasharray:7 290;
        filter:drop-shadow(0 0 5px #36e7c5);
        animation:shipment-flow 16s linear infinite;
    }
    .login-shipment.blue { stroke:#70baff; animation-duration:22s; animation-delay:-9s; }
    .login-hub { fill:#092936; stroke:#68c8cd; stroke-width:1.3; }
    .login-hub-icon { fill:none; stroke:#b1e3e6; stroke-width:1.2; }
    .login-hub-ring { fill:none; stroke:#2ae0ba; transform-box:fill-box; transform-origin:center;
        animation:hub-signal 5s ease-out infinite; }
    @keyframes shipment-flow { to { stroke-dashoffset:-1188; } }
    @keyframes hub-signal { 0% { transform:scale(1); opacity:.55; } 100% { transform:scale(1.8); opacity:0; } }
    .st-key-login_shell { position:relative; z-index:1; }
    @media (prefers-reduced-motion: reduce) {
        .login-shipment, .login-hub-ring { animation:none; }
    }
    @media (max-width:600px) { .login-network { opacity:.4; } }
    @media (prefers-reduced-motion: reduce) {
    [data-testid="stAppViewContainer"]::before,
    [data-testid="stAppViewContainer"]::after { animation: none; }
    }
    @media (max-width: 600px) {
        [data-testid="stAppViewContainer"]::before,
        [data-testid="stAppViewContainer"]::after { filter: blur(35px); opacity: .35; }
    }
    [data-testid="stMainBlockContainer"] {
        padding-top: 1.5rem !important;
        padding-bottom: 4rem !important;
    }
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] {
        min-height: calc(100dvh - 5.5rem);
        display: flex;
        justify-content: center;
    }
    .st-key-login_shell {
        width: 100%; max-width: 500px; margin: 0 auto;
        padding: 2rem 2.2rem; border-radius: 22px;
        background: linear-gradient(145deg, rgba(76,142,163,.23), rgba(9,30,43,.65) 60%);
        border: 1px solid rgba(145,220,234,.46) !important;
        backdrop-filter: blur(28px) saturate(140%);
        box-shadow: inset 0 1px 0 rgba(225,252,255,.18), 0 24px 70px rgba(0,0,0,.30);
    }
    .login-brand-row { display:flex; align-items:center; gap:1rem; padding-bottom:1.4rem;
        margin-bottom:1.5rem; border-bottom:1px solid rgba(145,220,234,.20); }
    .login-company-logo { width:72px; height:72px; object-fit:contain; flex:none; }
    .login-brand-name { color:#f0fbff; font-size:1.2rem; font-weight:650; line-height:1.35; }
    .login-eyebrow { color:#9dbcc9; font-size:.7rem; letter-spacing:.10em; margin-top:.4rem; }
    .login-heading { color:#f0fbff; font-size:1.65rem; line-height:1.25; font-weight:650; margin:0 0 .5rem; }
    .login-intro { color:#aec7d2; font-size:.9rem; line-height:1.6; margin-bottom:1.2rem; }
    .st-key-login_shell [data-testid="stRadio"] [role="radiogroup"] { gap:.55rem; flex-wrap:wrap; }
    .st-key-login_shell [data-testid="stRadio"] [role="radiogroup"] label {
        flex:1; min-width:150px; margin:0;
        padding:.65rem .7rem; border:1px solid rgba(145,220,234,.25);
        border-radius:10px; background:rgba(13,37,51,.4);
    }
    .st-key-login_shell [data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) {
        background:rgba(14,184,166,.17); border-color:#27cbb9;
        box-shadow:inset 0 1px 0 rgba(173,255,236,.12);
    }
    .st-key-login_shell [data-testid="stForm"] {
        border:0; padding:0; background:transparent; box-shadow:none;
    }
    .st-key-login_shell [data-testid="stFormSubmitButton"] button {
        background:linear-gradient(180deg, #079f98, #006d70);
        border:1px solid #18d5c1; border-radius:10px; min-height:44px;
        box-shadow:inset 0 1px 12px rgba(100,255,232,.18);
        color:#efffff;
    }
    .login-footnote { border-top:1px solid rgba(145,220,234,.18); padding-top:1rem;
        margin-top:.75rem; color:#91afbd; font-size:.77rem; line-height:1.6; }
    @media(max-width:600px) {
        .st-key-login_shell { margin: .5rem auto; padding:1.25rem; border-radius:16px; }
        .login-company-logo { width:58px; height:58px; }
        .login-brand-row { gap:.8rem; padding-bottom:1rem; margin-bottom:1.1rem; }
        .login-brand-name { font-size:1.05rem; }
        .login-heading { font-size:1.45rem; }
    }
    </style>
    """, unsafe_allow_html=True)
    st.markdown('''<div class="login-network" aria-hidden="true">
    <svg viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
      <defs><path id="route-west" d="M110 210 H270 Q320 210 320 260 V590 Q320 640 370 640 H600"/>
      <path id="route-east" d="M1330 680 H1190 Q1140 680 1140 630 V270 Q1140 220 1090 220 H860"/>
      <path id="route-north" d="M180 720 V790 H1250 V140 H1080"/></defs>
      <g class="login-route"><use href="#route-west"/><use href="#route-east"/><use href="#route-north"/></g>
      <use class="login-shipment" href="#route-west"/><use class="login-shipment blue" href="#route-east"/>
      <use class="login-shipment blue" href="#route-north"/>
      <g transform="translate(110 210)"><circle class="login-hub-ring" r="25"/><circle class="login-hub" r="25"/>
      <path class="login-hub-icon" d="M-13 0 L0-10 13 0 V12 H-13 Z M-6 12 V2 H6 V12 M-13 0 H13"/></g>
      <g transform="translate(1330 680)"><circle class="login-hub-ring" r="25"/><circle class="login-hub" r="25"/>
      <path class="login-hub-icon" d="M-13-7 H5 V7 H-13 Z M5-2 H11 L15 3 V7 H5 M-7 7 A3 3 0 1 0-1 7 M7 7 A3 3 0 1 0 13 7"/></g>
      <g transform="translate(180 720)"><circle class="login-hub" r="20"/>
      <path class="login-hub-icon" d="M-9-5 L0-10 9-5 V6 L0 11-9 6 Z M-9-5 L0 0 9-5 M0 0 V11"/></g>
      <g transform="translate(1080 140)"><circle class="login-hub" r="20"/>
      <path class="login-hub-icon" d="M-10 9 V-6 H10 V9 Z M-6-6 V-11 H6 V-6 M-5 9 V1 H5 V9"/></g>
    </svg></div>''', unsafe_allow_html=True)
    with st.container(border=True, key="login_shell"):
        st.markdown(f'<div class="login-brand-row"><img class="login-company-logo" src="{assets.company_logo_data_uri()}" alt="EFL company logo">'
                    '<div><div class="login-brand-name">Receiving Control</div>'
                    '<div class="login-eyebrow">ASN · INVENTORY · GRN</div></div></div>'
                    '<div class="login-heading">Welcome back</div>'
                    '<div class="login-intro">Choose your workspace to review receipts or manage receiving operations.</div>',
                    unsafe_allow_html=True)
        choice = st.radio("Access mode", ["Dashboard", "Central System"], horizontal=True,
                          key="login_access_mode")
        if choice == "Central System":
            st.caption("Operational workspace · uploads, reconciliation and posting records.")
            with st.form("central_sign_in", border=False):
                pw = st.text_input("Password", type="password", placeholder="Enter your password")
                submitted = st.form_submit_button("Log in", type="primary", use_container_width=True,
                                                  icon=":material/login:")
            if submitted:
                configured_password = central_password()
                if not configured_password:
                    st.error("Central access is not configured. Set auth.central_password in the app secrets.")
                elif hmac.compare_digest(pw.encode("utf-8"), configured_password.encode("utf-8")):
                    SS["access_level"] = "central"
                    SS["role"] = "admin"
                    st.rerun()
                else:
                    st.error("Incorrect password.")
        else:
            st.caption("Review overview, pending holds, discrepancies, attachments and search.")
            if st.button("Log in", type="primary", use_container_width=True,
                         icon=":material/login:", key="login_dashboard"):
                SS["access_level"] = "dashboard"
                st.rerun()
        st.markdown('<div class="login-footnote">ASN → Inventory comparison → Korber GRN → AX posting → Complete</div>',
                    unsafe_allow_html=True)
    st.stop()


def cfg_recon() -> dict:
    s = gsheets.settings_dict()
    return {
        "client": s.get("CLIENT_CODE", ""),
        "strip_prefix": gsheets.setting_bool(s, "STRIP_CLIENT_PREFIX"),
        "qty_tolerance": gsheets.setting_float(s, "QTY_TOLERANCE", 0.0),
        "check_item": gsheets.setting_bool(s, "CHECK_ITEM"),
        "check_lot": gsheets.setting_bool(s, "CHECK_LOT"),
        "check_asn": gsheets.setting_bool(s, "CHECK_ASN_NO"),
        "flag_extra": gsheets.setting_bool(s, "FLAG_EXTRA"),
    }


def recheck_and_promote(asns: list[str], user: str) -> tuple[list[str], list[str]]:
    """
    Re-run reconciliation for these ASNs against the current Körber
    inventory. Whatever now tallies is cleared and pushed into the AX GRN
    queue on its own - no override recorded, because nothing was forced.
    Whatever still doesn't tally stays exactly as it was.

    Returns (moved, still_held).
    """
    inv_full = pipeline.from_sheet_rows(gsheets.get_df("INVENTORY"))
    res = pipeline.auto_reconcile(
        inv_full, cfg_recon(), user=user or "unknown",
        asns=asns, note="Re-check", push_ax=True, make_email=False)
    moved = res.get("ax_pushed") or []
    still_held = [a for a in asns if a not in moved]
    return moved, still_held


# ───────────────────────────── navigation ─────────────────────────────
try:
    _new_tabs = gsheets.ensure_missing_once()
    _users = gsheets.get_df("USER-M")
except Exception as e:
    st.error("Could not connect to Google Sheets.")
    st.error(f"**Connection error**\n\n```\n{e}\n```\n\n"
             "Check that `gcp_service_account` and `app.spreadsheet_id` are set "
             "correctly in `.streamlit/secrets.toml`.")
    st.stop()

# grouped navigation
GROUPS = [
    ("📊 Overview", ["Dashboard"]),
    ("📦 Daily Work", ["ASN Upload", "Inventory", "AX GRN"]),
    ("✅ Review", ["Reconciliation", "ASN Register", "Pending List",
                   "Discrepancies", "Attachments", "Email", "Search"]),
    ("⚙️ Admin", ["Setup", "Data Manager", "Maintenance"]),
]
if SS["access_level"] == "dashboard":
    GROUPS = [(label, [p for p in pages if p in RESTRICTED_PAGES])
              for label, pages in GROUPS]
    GROUPS = [(label, pages) for label, pages in GROUPS if pages]
CAN_MANAGE_RECEIVING = SS.get("access_level") == "central"

def require_receiving_access():
    """Re-check access at the point of mutation, independently of navigation."""
    if SS.get("access_level") != "central":
        st.error("Dashboard access is read-only. Sign in to Central System to make changes.")
        st.stop()

PAGES = [p for _, group in GROUPS for p in group]
SS.setdefault("page", "Dashboard")
if SS["page"] not in PAGES:
    SS["page"] = "Dashboard"

# ═══════════════════════════════════════════════════════════════════
#  TOP NAVIGATION BAR
# ═══════════════════════════════════════════════════════════════════
st.markdown(f"""
<style>
  .top-nav-container {{
    background: linear-gradient(90deg, {ui.BG} 0%, {ui.SURFACE} 100%);
    border-bottom: 2px solid {ACCENT};
    padding: 0.8rem 1.2rem;
    margin: -1rem -1rem 1.5rem -1rem;
    display: flex;
    align-items: center;
    gap: 1rem;
    flex-wrap: wrap;
  }}

  .top-nav-brand {{
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding-right: 1.5rem;
    border-right: 1px solid {ui.LINE};
    min-width: 200px;
  }}

  .top-nav-brand-mark {{
    width: 32px;
    height: 32px;
    border-radius: 8px;
    background: linear-gradient(135deg, {ACCENT}, {ui.ACCENT_2});
    color: #04211d;
    font-size: 0.9rem;
    font-weight: 800;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }}

  .top-nav-brand-text {{
    display: flex;
    flex-direction: column;
    gap: 0.15rem;
  }}

  .top-nav-brand-name {{
    color: {INK};
    font-size: 0.95rem;
    font-weight: 680;
    line-height: 1.2;
  }}

  .top-nav-brand-sub {{
    color: {MUTED};
    font-size: 0.7rem;
    line-height: 1;
  }}

  .top-nav-menu {{
    display: flex;
    gap: 0.2rem;
    flex: 1;
    flex-wrap: wrap;
    align-items: center;
  }}

  .top-nav-group {{
    display: flex;
    gap: 0.1rem;
    align-items: center;
  }}

  .top-nav-group-label {{
    font-size: 0.68rem;
    font-weight: 750;
    color: {ui.INK_2};
    text-transform: uppercase;
    padding: 0 0.5rem;
    margin-right: 0.3rem;
    letter-spacing: 0.07em;
  }}

  .top-nav-right {{
    display: flex;
    gap: 1.2rem;
    margin-left: auto;
    align-items: center;
    padding-left: 1.2rem;
    border-left: 1px solid {ui.LINE};
    flex-wrap: wrap;
    min-width: auto;
  }}

  .top-nav-user-info {{
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
    text-align: right;
  }}

  .top-nav-user-name {{
    color: {INK};
    font-size: 0.85rem;
    font-weight: 650;
    line-height: 1.2;
  }}

  .top-nav-user-role {{
    color: {ACCENT};
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    font-weight: 650;
  }}
</style>
""", unsafe_allow_html=True)

# Build top navigation HTML
nav_html = '<div class="top-nav-container">'

# Brand
nav_html += '''
<div class="top-nav-brand">
  <div class="top-nav-brand-mark">GRN</div>
  <div class="top-nav-brand-text">
    <div class="top-nav-brand-name">ASN / GRN Control</div>
    <div class="top-nav-brand-sub">Körber One · AX · EFL</div>
  </div>
</div>
<div class="top-nav-menu">
'''

# Menu groups with labels
group_html = []
for group_label, pages in GROUPS:
    group_html.append(f'<div class="top-nav-group"><span class="top-nav-group-label">{group_label}</span></div>')

nav_html += ''.join(group_html)

nav_html += '''
</div>
<div class="top-nav-right">
  <div class="top-nav-user-info">
    <div class="top-nav-user-name">''' + SS.get("user", "Guest") + '''</div>
    <div class="top-nav-user-role">''' + ("🔓 " + SS.get("role", "user").upper() if SS.get("user") else "Welcome") + '''</div>
  </div>
</div>
</div>
'''
# Navigation and branding are rendered once in the shared sidebar.

# ── functional controls row (popovers, right under the top bar) ──
st.markdown(f"""
<style>
  div[data-testid="stPopover"] > button {{
      background: {ui.SURFACE};
      border: 1px solid {ui.LINE};
      color: {INK} !important;
      font-weight: 620;
      font-size: 0.82rem;
      padding: 0.4rem 0.9rem;
      border-radius: 8px;
  }}
  div[data-testid="stPopover"] > button:hover {{
      border-color: {ACCENT};
      background: {ui.SURFACE_2};
      color: {ACCENT} !important;
  }}
  div[data-testid="stPopover"] > button p {{ color: inherit !important; }}
</style>
""", unsafe_allow_html=True)

ui.render_enterprise_sidebar(GROUPS, SS)

st.sidebar.divider()
pc1 = st.sidebar.container(key="sidebar_operator")
with st.sidebar.container(key="sidebar_workspace"), st.expander("Workspace controls", icon=":material/tune:"):
    pc2, pc3, pc4, pc5 = (st.container() for _ in range(4))
pc6 = st.sidebar.container(key="sidebar_logout")

with pc1:
    operator_label = SS.get("user") or "Choose operator"
    with st.popover(operator_label, icon=":material/person_outline:", use_container_width=True):
        st.markdown("**Who is recording this work?**")
        st.caption("Your selected name is recorded against uploads and receiving actions. This does not change login permissions.")
        names = sorted({clean(n) for n in _users.get("USER NAME", pd.Series(dtype=str)) if clean(n)}, key=str.casefold)
        current = SS.get("user", "")
        if current and current not in names:
            names.append(current)
        with st.form("choose_operator_form", border=False):
            who = st.selectbox("Choose an existing operator", ["Select a name"] + names,
                               index=names.index(current) + 1 if current in names else 0)
            if st.form_submit_button("Use this operator", use_container_width=True):
                if who == "Select a name":
                    st.error("Choose a name first.")
                else:
                    SS["user"] = who
                    st.rerun()
        if CAN_MANAGE_RECEIVING:
            with st.expander("Add new operator"):
                st.caption("Save a name to the shared operator list and select it for this session.")
                with st.form("add_operator_form", border=False):
                    new_name = st.text_input("Operator full name", placeholder="Enter the person's name", max_chars=100)
                    if st.form_submit_button("Save & select", type="primary", use_container_width=True):
                        require_receiving_access()
                        name = new_name.strip()
                        if not name:
                            st.error("Enter an operator name.")
                        else:
                            existing_names = gsheets.get_df("USER-M")["USER NAME"].map(clean)
                            existing = next((n for n in existing_names if n.casefold() == name.casefold()), None)
                            if existing:
                                SS["user"] = existing
                            else:
                                gsheets.append_rows("USER-M", [[f"OP-{uuid.uuid4().hex[:12]}", name, "user", "", "", "Y"]])
                                SS["user"] = name
                            st.rerun()
        else:
            st.caption("To add an operator, sign in to Central System.")

with pc2:
    with st.popover("Admin Access", icon=":material/lock_outline:", use_container_width=True):
        pin = st.text_input("Admin PIN", type="password", key="pin_in")
        if st.button("Verify", key="pin_btn", use_container_width=True):
            _s = gsheets.settings_dict()
            SS["role"] = "admin" if pin == str(_s.get("ADMIN_PIN", "1234")) else "user"
            st.success("✅ Admin access granted") if SS["role"] == "admin" else st.error("❌ Wrong PIN")

with pc3:
    realtime.render_control()

with pc4:
    if st.button("Refresh data", icon=":material/refresh:", key="refresh_btn", use_container_width=True):
        gsheets.refresh()
        st.rerun()

with pc5:
    with st.popover("Status", icon=":material/info:", use_container_width=True):
        st.markdown(f"**Login:** {'Central System' if SS['access_level'] == 'central' else 'Dashboard'}")
        st.markdown(f"**Operator:** {SS['user'] or 'not set'}")
        st.markdown(f"**Access:** {'admin' if SS['role'] == 'admin' else 'standard'}")
        _st = gsheets.api_stats()
        _bar = "red" if _st["last_minute"] > _st["limit"] * .8 else "green"
        st.markdown(f"**API / min:** :{_bar}[{_st['last_minute']}/{_st['limit']}]")
        _url = gsheets.spreadsheet_url()
        if _url:
            st.markdown(f"[Open Google Sheet]({_url})")
        if _new_tabs:
            st.info(f"✅ Created sheets: {', '.join(_new_tabs)}")

with pc6:
    if st.button("Log out", icon=":material/logout:", key="logout_btn", use_container_width=True):
        SS["access_level"] = None
        SS["role"] = "user"
        st.rerun()

# Real-time engine: animated LIVE pill + the auto-refresh ticker. The ticker
# repaints every page on the chosen interval while Live is on (see realtime.py).
realtime.live_banner()
realtime.engine()

# Navigation — 4 category buttons; clicking one drops down that category's
# pages below it, like a real dropdown menu. Picking a page closes the
# dropdown again. The category holding the current page stays highlighted
# even while closed, so it's always obvious where you are.

page = SS["page"]

# ═══════════════════════════════════════════════════════════════════
#  SCHEMA CHECK
# ═══════════════════════════════════════════════════════════════════
_expected = ["ASN_SUMMARY", "ASN_DETAIL", "INVENTORY", "DISCREPANCY", "AX_GRN",
             "PENDING", "RECON_LOG", "EMAIL_LOG", "USER-M", "SETTINGS",
             "ATTACHMENTS"]
_absent = [k for k in _expected if not gsheets.has_sheet(k)]
if _absent:
    st.error(f"⚠️ Schema mismatch - missing sheets: {', '.join(_absent)}")

# ═══════════════════════════════════════════════════════════════════
#  PAGE ROUTING
# ═══════════════════════════════════════════════════════════════════


def topbar_for(page_name: str):
    """Context strip shown above every page."""
    try:
        summ = gsheets.get_df("ASN_SUMMARY")
        disc = gsheets.get_df("DISCREPANCY")
        pend = int((summ["AX GRN"] == schema.AX_PENDING).sum()) if not summ.empty else 0
        opn = int((disc["STATUS"] == schema.D_OPEN).sum()) if not disc.empty else 0
        total = len(summ)
    except Exception:
        pend = opn = total = 0
    display_name = {"Dashboard": "Overview", "AX GRN": "AX Posting",
                    "Pending List": "Reports & Pending", "Setup": "Settings"}
    st.caption(
        f"Workspace / {display_name.get(page_name, page_name)}"
        f"  ·  {total} ASNs  ·  {pend} AX pending  ·  {opn} open issues"
    )


topbar_for(page)

# ═══════════════════════════════════════════════════════════════════
#  SETUP
# ═══════════════════════════════════════════════════════════════════
if page == "Setup":
    hero("Settings", "Connections, matching rules, automation and API limits", "")

    t_sheets, t_rules, t_auto, t_api = st.tabs(
        ["Sheets", "Matching rules", "Automation", "API & quota"])

    with t_sheets, st.container(border=True, key="settings_t_sheets"):
        ui.section("Storage & schema", "Inspect connected sheets and their required columns.")
        c1, c2 = st.columns([1, 2])
        with c1:
            if st.button("Create or update all sheets", type="primary"):
                with st.spinner("Working..."):
                    created, patched = gsheets.ensure_all()
                if created:
                    st.success("Created: " + ", ".join(created))
                if patched:
                    st.info("Headers updated: " + ", ".join(patched))
                if not created and not patched:
                    st.success("All sheets are already in place.")
        with c2:
            st.caption("Every tab is created automatically, including on first "
                       "write, so a missing sheet never causes an error.")
        status = gsheets.sheet_status()
        gaps = status[status["Missing columns"] != "-"]
        if not gaps.empty:
            ui.note(
                "These sheets were created before the current version and are "
                "missing columns: "
                + "; ".join(f"{r['Sheet']} ({r['Missing columns']})"
                            for _, r in gaps.iterrows())
                + ". Use the button above to add them — existing data is kept.",
                "Schema out of date", "warn")
        show(status)

    s = gsheets.settings_dict()

    with t_rules, st.container(border=True, key="settings_t_rules"):
        ui.section("Matching rules", "Review the fields and tolerance used for inventory comparison.")
        with st.form("settings_rules"):
            a, b, c = st.columns(3)
            s["CLIENT_CODE"] = a.text_input("Client code", s.get("CLIENT_CODE", "HIES"))
            s["SITE"] = b.text_input("Site / warehouse", s.get("SITE", "EGDC"))
            s["COMPANY"] = c.text_input("Company", s.get("COMPANY", "EFL"))

            a, b, c, d = st.columns(4)
            s["QTY_TOLERANCE"] = str(a.number_input(
                "Quantity tolerance",
                value=gsheets.setting_float(s, "QTY_TOLERANCE"), step=1.0))
            s["STRIP_CLIENT_PREFIX"] = "Y" if b.checkbox(
                "Strip client prefix",
                gsheets.setting_bool(s, "STRIP_CLIENT_PREFIX")) else "N"
            s["CHECK_ITEM"] = "Y" if c.checkbox(
                "Check item", gsheets.setting_bool(s, "CHECK_ITEM")) else "N"
            s["CHECK_LOT"] = "Y" if d.checkbox(
                "Check lot", gsheets.setting_bool(s, "CHECK_LOT")) else "N"

            a, b = st.columns(2)
            s["CHECK_ASN_NO"] = "Y" if a.checkbox(
                "Check ASN number", gsheets.setting_bool(s, "CHECK_ASN_NO")) else "N"
            s["FLAG_EXTRA"] = "Y" if b.checkbox(
                "Flag extra HUs", gsheets.setting_bool(s, "FLAG_EXTRA")) else "N"

            a, b = st.columns(2)
            s["EMAIL_TO"] = a.text_input("Email To", s.get("EMAIL_TO", ""))
            s["EMAIL_CC"] = b.text_input("Email Cc", s.get("EMAIL_CC", ""))
            s["ADMIN_PIN"] = st.text_input("Admin PIN", s.get("ADMIN_PIN", "1234"), type="password")

            if st.form_submit_button("Save", type="primary"):
                gsheets.save_settings(s)
                st.success("Saved.")

    with t_auto, st.container(border=True, key="settings_t_auto"):
        ui.section("Upload automation", "Choose which steps run after inventory is imported.")
        st.markdown("###### What happens when an inventory file is uploaded")
        st.caption("With all three enabled the upload is the only action needed: "
                   "reconciliation runs, tallied ASNs move to AX GRN Pending, and "
                   "the mismatch email is written to EMAIL_LOG.")
        with st.form("settings_auto"):
            s["AUTO_RECON"] = "Y" if st.checkbox(
                "Reconcile automatically on inventory upload",
                gsheets.setting_bool(s, "AUTO_RECON")) else "N"
            s["AUTO_PUSH_AX"] = "Y" if st.checkbox(
                "Move Korber GRN Done straight to AX GRN Pending",
                gsheets.setting_bool(s, "AUTO_PUSH_AX")) else "N"
            s["AUTO_EMAIL"] = "Y" if st.checkbox(
                "Generate the mismatch email automatically",
                gsheets.setting_bool(s, "AUTO_EMAIL")) else "N"
            if st.form_submit_button("Save", type="primary"):
                gsheets.save_settings(s)
                st.success("Saved.")

        st.markdown("###### Inventory merge rule")
        st.caption("Inventory is matched by **Pallet + Item Number + Lot Number**. "
                   "New combinations are added. Existing rows are replaced only when "
                   "Actual Qty changes; unchanged rows are retained without duplication. "
                   "Rows absent from the uploaded report remain stored.")

    with t_api, st.container(border=True, key="settings_t_api"):
        ui.section("API usage & cache", "Inspect request usage and configure refresh limits.")
        st.markdown("###### Google API usage")
        st.caption("The Sheets API allows about 60 requests per minute. The app "
                   "tracks that, waits when the limit is close, and retries quota "
                   "and server errors with exponential backoff.")

        stt = gsheets.api_stats()
        a, b, c, d = st.columns(4)
        used = stt["last_minute"]
        kpi(a, f'{used}/{stt["limit"]}', "Calls in the last minute",
            DANGER if used > stt["limit"] * .8 else ACCENT,
            f'{stt["headroom"]} remaining')
        kpi(b, stt["calls"], "Calls this session",
            note=f'last at {stt["last_call"] or "—"}')
        kpi(c, stt["retries"], "Retries", WARN if stt["retries"] else INK,
            f'{stt["throttled"]} throttled')
        kpi(d, stt["errors"], "Errors", DANGER if stt["errors"] else OK)

        if stt["last_error"]:
            st.error(f"Last error — {stt['last_error']}")

        with st.form("api_form"):
            a, b = st.columns(2)
            rate = a.number_input(
                "Rate limit — calls per minute",
                value=gsheets.setting_float(s, "API_RATE_LIMIT", 55),
                min_value=10.0, max_value=60.0, step=5.0)
            ttl = b.number_input(
                "Cache lifetime — seconds",
                value=gsheets.setting_float(s, "CACHE_TTL", 90),
                min_value=10.0, max_value=600.0, step=10.0)
            if st.form_submit_button("Save", type="primary"):
                s["API_RATE_LIMIT"] = str(int(rate))
                s["CACHE_TTL"] = str(int(ttl))
                gsheets.save_settings(s)
                gsheets.apply_api_settings(s)
                st.success("Saved.")

        c1, c2 = st.columns(2)
        if c1.button("Clear cache"):
            gsheets.refresh()
            st.success("Cache cleared.")
        if c2.button("Reset counters"):
            gsheets.api_reset_stats()
            st.rerun()


# ═══════════════════════════════════════════════════════════════════
#  ASN UPLOAD
# ═══════════════════════════════════════════════════════════════════
elif page == "ASN Upload":
    hero("Upload ASN", "Review expected goods before adding them to the register.", "")
    ui.steps(["Select files", "Review data", "Save ASN"],
             2 if SS["parsed_asn"] else 1)
    st.caption("Inventory can arrive later. New ASNs remain Awaiting Inventory "
            "until relevant inventory is compared.")

    if not SS["user"]:
        st.warning("Choose an operator in the sidebar.")

    if not parsing.pdf_available():
        st.caption("Install `pdfplumber` to enable PDF support.")

    source_col, help_col = st.columns([2.3, 1], gap="large")
    with help_col:
        with st.container(border=True, key="asn_upload_help"):
            ui.section("Before you import", "Expected goods first; inventory can follow later.")
            st.markdown("**1. Select your document**")
            st.caption("Excel or a text-based PDF. Multiple ASN files can be reviewed together.")
            st.markdown("**2. Check the preview**")
            st.caption("Review ASN numbers, handling units, quantity, unit of measure and mapped columns.")
            st.markdown("**3. Confirm and save**")
            st.caption("New receipts start as Awaiting Inventory. Saving an ASN does not complete a GRN.")
    with source_col:
        with st.container(border=True, key="asn_source"):
            with st.expander("Source files and worksheets", expanded=not bool(SS["parsed_asn"])):
                files = st.file_uploader("ASN files — Excel or PDF",
                                         type=["xlsx", "xlsm", "xls", "pdf"],
                                         accept_multiple_files=True, key="asn_up")

                if files:
                    ui.section("Choose the source",
                               "Pick the worksheet for an Excel file, or the table for a PDF.",
                               1)

                    choices = {}
                    for f in files:
                        b = f.getvalue()
                        if parsing.is_pdf(f.name, b):
                            tables = parsing.list_pdf_tables(b)
                            c1, c2 = st.columns([2, 3])
                            c1.markdown(f"**{f.name}**")
                            c1.caption(f"PDF · {parsing.pdf_page_count(b)} page(s)")
                            if not tables:
                                c2.error("No table found. This is probably a scanned PDF "
                                         "with no text layer — upload an Excel file "
                                         "instead.")
                                continue
                            labels = [t["label"] for t in tables]
                            sel = c2.selectbox(f"Table — {f.name}", labels, key=f"pt_{f.name}",
                                               label_visibility="collapsed")
                            keys = [t["key"] for t in tables if t["label"] == sel]
                            choices[f.name] = ("pdf", b, keys)
                        else:
                            sheets = parsing.list_sheets(b)
                            if not sheets:
                                st.error(f"{f.name} — could not read any worksheet.")
                                continue
                            c1, c2 = st.columns([2, 3])
                            c1.markdown(f"**{f.name}**")
                            c1.caption(f"Excel · {len(sheets)} sheet(s)")
                            sel = c2.selectbox(f"Sheet — {f.name}", sheets, key=f"sh_{f.name}",
                                               label_visibility="collapsed")
                            choices[f.name] = ("xlsx", b, sel)

                    if st.button("Review imported data", type="primary", disabled=not choices):
                        SS["parsed_asn"] = {}
                        for fname, (kind, b, sel) in choices.items():
                            if kind == "pdf":
                                df, meta = parsing.parse_asn_pdf(b, sel)
                                imgs = parsing.extract_pdf_images(b)
                                src = meta.get("sheet", "PDF")
                            else:
                                df, meta = parsing.parse_asn(b, sel)
                                imgs = parsing.extract_images(b)
                                src = sel
                            SS["parsed_asn"][fname] = {"df": df, "meta": meta, "images": imgs,
                                                       "sheet": src, "kind": kind,
                                                       "raw": b if kind == "pdf" else None}
                        st.rerun()

    if SS["parsed_asn"]:
        review_panel, guidance_panel = st.columns([2.3, 1], gap="large")
        with guidance_panel:
            with st.container(border=True):
                st.markdown("### After saving")
                st.markdown("**1. ASN recorded**")
                st.caption("Expected goods and line details are saved together.")
                st.markdown("**2. Awaiting inventory**")
                st.caption("New ASNs wait until relevant inventory arrives.")
                st.markdown("**3. Inventory comparison**")
                st.caption("HU, quantity, item, lot and ASN are compared.")
                st.markdown("**4. AX posting**")
                st.caption("Matched receipts move to the AX queue. Completion is recorded after posting in AX.")
            with st.container(border=True):
                st.markdown("**What gets saved**")
                st.write("ASN summary")
                st.write("ASN line details")
                st.caption("Existing ASN statuses are preserved when corrected files are imported.")
        with review_panel:
            ui.section("Review and confirm",
                       "Check the line count and mapped columns before saving.", 2)

            total_rows, all_ok = 0, True
            for fname, p in SS["parsed_asn"].items():
                df, meta = p["df"], p["meta"]
                with st.expander(f"{fname}  ·  {p['sheet']}  ·  {len(df)} lines  ·  "
                                 f"{len(p['images'])} image(s)", expanded=True):
                    if meta.get("error"):
                        st.error(meta["error"])
                        all_ok = False
                        continue
                    total_rows += len(df)
                    asns = sorted({clean(a) for a in df["ASN_NO"] if clean(a)})
                    ui.stats([
                        {"value": len(asns), "label": "ASNs"},
                        {"value": len(df), "label": "Lines"},
                        {"value": df["HU_ID"].map(clean).nunique(), "label": "Handling units"},
                    ], cols=3)
                    summary_tab, lines_tab, mapping_tab = st.tabs([
                        "ASN summary", "Line details", "Column mapping"
                    ])
                    with summary_tab:
                        preview = df.copy()
                        preview["QTY"] = preview["QTY"].map(to_num)
                        summary_preview = preview.groupby(
                            ["ASN_NO", "VENDOR_CODE", "UOM"], dropna=False, sort=False
                        ).agg(Lines=("ASN_NO", "size"), Expected_quantity=("QTY", "sum")).reset_index()
                        show(summary_preview.rename(columns={
                            "ASN_NO": "ASN number", "VENDOR_CODE": "Supplier",
                            "Expected_quantity": "Expected quantity"
                        }))
                        st.caption("Quantities are shown separately for each unit of measure.")
                    with lines_tab:
                        show(df.head(50))
                        if len(df) > 50:
                            st.caption(f"Previewing the first 50 of {len(df)} lines.")
                    with mapping_tab:
                        st.caption(f"Header row: {meta['header_row']}")
                        show(pd.DataFrame(meta["mapped"].items(),
                                          columns=["Excel column", "Imported field"]))
                        if meta["unmapped"]:
                            st.caption("Columns not imported: " + ", ".join(meta["unmapped"]))
                    missing_hus = df["HU_ID"].map(clean).eq("").sum()
                    if missing_hus:
                        st.warning(f"{missing_hus} line(s) have no HU. Review the source before saving.")
                    else:
                        st.success("Every imported line has a handling unit.")
                    if p["images"]:
                        st.caption(f"{len(p['images'])} embedded image(s):")
                        cols = st.columns(min(5, len(p["images"])))
                        for i, im in enumerate(p["images"][:5]):
                            cols[i].image(im["data"],
                                          caption=f"{im['name']} ({im['size_kb']} KB)",
                                          width="stretch")

            # ── attachments (images / PDFs / Excel) uploaded to Cloudflare R2 ──
            all_asns = sorted({clean(a) for p in SS["parsed_asn"].values()
                               for a in p["df"].get("ASN_NO", []) if clean(a)})
            attach_files, attach_asns, attach_invoice = [], [], ""
            if storage.enabled():
                with st.expander("📎 Attach images / PDFs / Excel for this ASN (optional)",
                                 expanded=False):
                    attach_files = st.file_uploader(
                        "Photos, scanned invoice, delivery note, packing list, etc.",
                        type=["jpg", "jpeg", "png", "webp", "pdf",
                              "xlsx", "xls", "xlsm"],
                        accept_multiple_files=True, key="asn_attach_up")
                    attach_asns = st.multiselect(
                        "Attach to ASN No", all_asns,
                        default=all_asns[:1] if len(all_asns) == 1 else [])
                    attach_invoice = st.text_input(
                        "Invoice Number (optional — lets AX GRN find these "
                        "files by invoice as well as by ASN No)",
                        key="asn_attach_inv")
                    if attach_files and not attach_asns:
                        st.warning("Pick at least one ASN No above so these "
                                   "files can be found again later.")
            else:
                st.caption("Original document storage is not connected. "
                           "ASN data can still be imported; attachments are optional.")

            # ── block duplicate ASN uploads ──
            existing_summary = gsheets.get_df("ASN_SUMMARY")
            existing_asns = set(existing_summary["ASN NO"].astype(str)) \
                if not existing_summary.empty else set()
            dup_asns = sorted(set(all_asns) & existing_asns)
            allow_dup = True
            if dup_asns:
                allow_dup = False
                ui.note(
                    f"{len(dup_asns)} ASN No already exist in the system: "
                    + ", ".join(f"{x}" for x in dup_asns[:15])
                    + (" …" if len(dup_asns) > 15 else "")
                    + ". Duplicate ASN uploads are blocked so lines are not "
                      "double-counted.",
                    "Duplicate ASN No detected", "danger")
                allow_dup = st.checkbox(
                    "These are corrected files for the same ASN — update the "
                    "existing record instead of blocking")

            ui.section("Save ASN", "Save the expected goods and their line details.", 3)
            with st.expander("Advanced import options", expanded=False):
                targets = st.multiselect("Records to save", ["ASN_SUMMARY", "ASN_DETAIL"],
                                         default=["ASN_SUMMARY", "ASN_DETAIL"])

            confirm = st.checkbox(
                f"I have reviewed {len(all_asns)} ASN(s) and {total_rows} line(s).")
            st.caption("New ASNs start as Awaiting Inventory. Existing receipt statuses are preserved.")

            cA, cB = st.columns([1, 1])
            if cA.button(f"Save {len(all_asns)} ASN(s)", type="primary",
                         disabled=not (confirm and targets and all_ok and allow_dup)):
                ts = now_str()
                user = SS["user"] or "unknown"
                det_rows = []

                for fname, p in SS["parsed_asn"].items():
                    df, sheet = p["df"], p["sheet"]
                    if df.empty:
                        continue
                    for _, r in df.iterrows():
                        asn = clean(r["ASN_NO"])
                        hu = clean(r["HU_ID"])
                        uid = f"{nkey(asn)}|{nkey(hu) or 'L' + clean(r['ASN_LINE'])}"
                        det_rows.append({
                            "LINE UID": uid,
                            "ASN NO": asn, "ASN LINE": clean(r["ASN_LINE"]),
                            "CLIENT CODE": clean(r["CLIENT_CODE"]),
                            "ITEM NUMBER": clean(r["ITEM_NUMBER"]), "HU ID": hu,
                            "SUPPLIER HU": clean(r["SUPPLIER_HU"]),
                            "LOT NUMBER": clean(r["LOT_NUMBER"]),
                            "QTY": clean(r["QTY"]), "UOM": clean(r["UOM"]),
                            "S UOM": clean(r["S_UOM"]), "S QTY": clean(r["S_QTY"]),
                            "PO NUMBER": clean(r["PO_NUMBER"]),
                            "PO LINE": clean(r["PO_LINE"]),
                            "PACKAGE TYPE": clean(r["PACKAGE_TYPE"]),
                            "VENDOR CODE": clean(r["VENDOR_CODE"]),
                            "GROSS WEIGHT": clean(r["GROSS_WEIGHT"]),
                            "NET WEIGHT": clean(r["NET_WEIGHT"]),
                            "COLOR": clean(r["COLOR"]), "TYPE QC": clean(r["TYPE_QC"]),
                            "SUPPLIER DESC": clean(r["SUPPLIER_DESC"]),
                            "UPLOAD DATE": ts, "UPLOADED BY": user,
                            "SOURCE FILE": fname, "SOURCE SHEET": sheet,
                            "MATCH STATUS": "", "KORBER GRN": schema.K_PENDING,
                            "AX GRN": schema.AX_NA, "REMARK": "",
                        })

                det = pd.DataFrame(det_rows).reindex(
                    columns=schema.ASN_DETAIL_HEADERS).fillna("")

                with st.spinner("Writing to the Google Sheet..."):
                    if "ASN_DETAIL" in targets and not det.empty:
                        a, u = gsheets.upsert("ASN_DETAIL", det.to_dict("records"))
                        st.success(f"ASN_DETAIL - {a} added, {u} updated")

                    if "ASN_SUMMARY" in targets and not det.empty:
                        summ = matching.summarise_asn(det)
                        # An ASN that has already been reconciled keeps its status;
                        # only newly seen ASNs start at NEW, otherwise re-uploading
                        # a document would reset a completed GRN back to the start.
                        known = gsheets.get_df("ASN_SUMMARY")
                        seen = set(known["ASN NO"].astype(str)) if not known.empty else set()
                        fresh = ~summ["ASN NO"].astype(str).isin(seen)
                        summ.loc[fresh, "AX GRN"] = schema.AX_NA
                        summ.loc[fresh, "OVERALL"] = schema.S_AWAITING_INVENTORY
                        summ.loc[fresh, "STATUS"] = schema.S_AWAITING_INVENTORY
                        for col in ("AX GRN", "OVERALL", "STATUS", "KORBER GRN"):
                            summ.loc[~fresh, col] = ""      # blank leaves the sheet value
                        a, u = gsheets.upsert("ASN_SUMMARY", summ.to_dict("records"))
                        st.success(f"ASN_SUMMARY - {a} added, {u} updated")
                        if (~fresh).any():
                            st.caption(f"{int((~fresh).sum())} ASN(s) already existed - "
                                       f"their GRN status was left untouched.")

                    if attach_files and attach_asns:
                        up_rows, failed = [], []
                        for f in attach_files:
                            b = f.getvalue()
                            ftype = attach_file_type(f.name)
                            for asn in attach_asns:
                                try:
                                    key = storage.object_key(asn, f.name)
                                    if ftype in ("PDF", "EXCEL"):
                                        # Lossless gzip - documents shrink well
                                        # and download_decompressed() hands
                                        # back the exact original bytes.
                                        url, _ = storage.upload_compressed(b, key, f.type)
                                    else:
                                        # Images: uploaded as-is so thumbnails
                                        # keep working straight off the URL.
                                        url = storage.upload(b, key, f.type)
                                    up_rows.append({
                                        "ATTACH ID": uuid.uuid4().hex[:10].upper(),
                                        "ASN NO": asn,
                                        "INVOICE NUMBER": clean(attach_invoice),
                                        "FILE NAME": f.name,
                                        "FILE TYPE": ftype,
                                        "FILE URL": url,
                                        "SIZE KB": round(len(b) / 1024, 1),
                                        "UPLOADED AT": ts, "UPLOADED BY": user,
                                        "NOTE": "",
                                    })
                                except Exception as e:
                                    failed.append(f"{f.name}: {e}")
                        if up_rows:
                            gsheets.upsert("ATTACHMENTS", up_rows)
                            st.success(f"📎 {len(up_rows)} attachment(s) uploaded "
                                       "to Cloudflare R2 and linked.")
                        if failed:
                            st.error("Some attachments failed to upload:\n\n"
                                     + "\n".join(f"- {x}" for x in failed))

                SS["parsed_asn"] = {}
                st.info("Next: upload the Korber inventory - reconciliation runs "
                        "automatically from there.")
                ui.celebrate(f"{total_rows} line(s) saved to Google Sheets",
                            f"{', '.join(targets)}")

            if cB.button("Clear"):
                SS["parsed_asn"] = {}
                st.rerun()


# ═══════════════════════════════════════════════════════════════════
#  INVENTORY  — upload triggers the whole automatic flow
# ═══════════════════════════════════════════════════════════════════
elif page == "Inventory":
    hero("Inventory & reconciliation",
         "Upload a report to update inventory and compare open ASNs.", "")

    s = gsheets.settings_dict()
    auto_recon = gsheets.setting_bool(s, "AUTO_RECON")
    auto_push = gsheets.setting_bool(s, "AUTO_PUSH_AX")
    auto_mail = gsheets.setting_bool(s, "AUTO_EMAIL")

    with st.expander("How inventory updates work"):
      st.caption(
        f"Merge rule: matched by **Pallet + Item Number + Lot Number**. A "
        f"pallet/item/lot not already in the sheet is added; one already "
        f"there is only updated when its **Actual Qty** in the upload has "
        f"changed - unchanged rows are left exactly as they are and are "
        f"not duplicated. "
        f"Automation — reconcile: {'on' if auto_recon else 'off'} · "
        f"AX push: {'on' if auto_push else 'off'} · "
        f"email: {'on' if auto_mail else 'off'} (Setup → Automation).")

    selected_file = SS.get("inv_up")
    previous_preview = SS.get("inventory_preview")
    current_preview = bool(
        selected_file and previous_preview
        and previous_preview[0] == (selected_file.name, SS.get("inv_sheet"), selected_file.getvalue())
        and not previous_preview[2].get("error") and not previous_preview[1].empty
    )
    ui.steps(["Select report", "Review inventory", "Confirm import"],
             3 if current_preview else 2 if selected_file else 1)
    source_col, help_col = st.columns([2.3, 1], gap="large")
    with source_col:
        with st.container(border=True, key="inventory_source"):
            ui.section("Inventory report", "Choose the file exported from Korber.")
            f = st.file_uploader("Inventory file", type=["xlsx", "xlsm", "xls"],
                                 key="inv_up")
    with help_col:
        with st.container(border=True, key="inventory_upload_help"):
            ui.section("What happens next", "Review the source before updating inventory.")
            st.markdown("**Preview**")
            st.caption("Read the selected worksheet and check the imported rows. Nothing is saved.")
            st.markdown("**Import**")
            st.caption("New pallet/item/lot rows are added; changed quantities are updated.")
            st.markdown("**Compare**")
            st.caption("When automatic reconciliation is enabled, eligible ASNs are compared and matching receipts move to the AX queue.")

    if f:
        b = f.getvalue()
        sheets = parsing.list_sheets(b)
        sheet = st.selectbox("Worksheet", sheets, key="inv_sheet")

        preview_requested = st.button("Preview report", key="inv_preview", icon=":material/preview:")
        preview_key = (f.name, sheet, b)
        if preview_requested:
            preview_df, preview_meta = parsing.parse_inventory(b, sheet)
            SS["inventory_preview"] = (preview_key, preview_df, preview_meta)
        preview = SS.get("inventory_preview")
        if preview and preview[0] == preview_key:
            preview_df, preview_meta = preview[1:]
            if preview_meta.get("error"):
                st.error(preview_meta["error"])
            else:
                ui.section("Report preview", "Review the source before updating stored inventory.")
                ui.stats([
                    {"value": f"{len(preview_df):,}", "label": "Report rows"},
                    {"value": f"{preview_df['PALLET'].nunique():,}", "label": "Unique pallets"},
                ], cols=2)
                preview_columns = ["PALLET", "DISPLAY_ITEM_NUMBER", "LOT_NUMBER", "ACTUAL_QTY", "UOM"]
                show(preview_df.reindex(columns=preview_columns).head(10).rename(columns={
                    "PALLET": "Pallet / HU", "DISPLAY_ITEM_NUMBER": "Item",
                    "LOT_NUMBER": "Lot", "ACTUAL_QTY": "Quantity"
                }), height=240)
                st.caption("First 10 rows. Preview does not save or reconcile inventory.")
                with st.expander("All inventory preview fields"):
                    show(preview_df.head(20))
                with st.expander("Imported columns"):
                    show(pd.DataFrame(preview_meta["mapped"].items(),
                                      columns=["Excel column", "Imported field"]))

        preview_valid = bool(preview and preview[0] == preview_key
                             and not preview[2].get("error") and not preview[1].empty)
        with st.container(border=True, key="inventory_confirm"):
            ui.section("Confirm import", "This updates stored inventory and uses the automation settings shown above.")
            # Binding confirmation to the exact source prevents an old approval
            # from applying after the user changes the file or worksheet.
            import hashlib
            source_id = hashlib.sha256(b + sheet.encode("utf-8")).hexdigest()[:16]
            confirmed = st.checkbox("I have reviewed this report and want to update inventory.",
                                    key=f"inv_confirm_{source_id}", disabled=not preview_valid)
            if not preview_valid:
                st.caption("Preview a valid report first to enable import.")
            upload_requested = st.button("Upload & compare" if auto_recon else "Import inventory",
                                         type="primary", icon=":material/cloud_upload:",
                                         disabled=not (preview_valid and confirmed))

        if upload_requested:
            SS.pop("inventory_comparison_preview", None)
            df, meta = parsing.parse_inventory(b, sheet)
            if meta.get("error"):
                st.error(meta["error"])
            else:
                note = f"{f.name} · {sheet} · {len(df)} rows"
                SS["inv_df"] = df
                SS["inv_note"] = f"{note} · {now_str()}"

                with st.spinner("Merging inventory..."):
                    merge = pipeline.merge_inventory(df)
                SS["inventory_import"] = {
                    "file": f.name, "sheet": sheet, "at": now_str(), **merge
                }
                st.success(
                    f"Inventory merged - {merge['uploaded']} row(s) read: "
                    f"{merge['added']} new pallet/item/lot row(s) added, "
                    f"{merge['updated']} row(s) had a changed Actual Qty "
                    f"and were updated, {merge['unchanged']} row(s) were "
                    f"already up to date and left untouched. "
                    f"{merge['total']} rows held in total.")

                if auto_recon:
                    with st.spinner("Reconciling..."):
                        full = pipeline.from_sheet_rows(gsheets.get_df("INVENTORY"))
                        res = pipeline.auto_reconcile(
                            full, cfg_recon(),
                            user=SS["user"] or "auto",
                            note=note, push_ax=auto_push,
                            make_email=auto_mail, settings=s)
                    SS["auto"] = res
                    if res.get("email"):
                        SS["email"] = res["email"]
                else:
                    SS["auto"] = None
                    st.info("Automatic reconciliation is switched off. Run it from "
                            "the Reconciliation page.")
                st.rerun()

    with st.expander("Check stored inventory without saving"):
        st.caption("Compare open ASNs against inventory already stored in the system. "
                   "This does not import the selected file, change receipt statuses, "
                   "update queues or generate email.")
        if st.button("Compare without saving", key="inventory_readonly_compare"):
            with st.spinner("Calculating comparison preview..."):
                SS["inventory_comparison_preview"] = pipeline.preview_reconcile(
                    pipeline.from_sheet_rows(gsheets.get_df("INVENTORY")), cfg_recon(),
                    gsheets.get_df("ASN_DETAIL"), gsheets.get_df("ASN_SUMMARY"),
                    note="Read-only preview against stored inventory")
        if SS.get("inventory_comparison_preview") and st.button("Dismiss comparison preview"):
            SS.pop("inventory_comparison_preview", None)
            st.rerun()

    imported = SS.get("inventory_import")
    if imported:
        st.success(f"Upload completed: {imported['file']}")
        st.caption(f"Worksheet: {imported['sheet']} · {imported['at']}"
                   f" · {imported['total']:,} inventory rows stored")
        ui.stats([
            {"value": f"{imported['uploaded']:,}", "label": "Report rows"},
            {"value": f"{imported['added']:,}", "label": "Added", "tone": "ok"},
            {"value": f"{imported['updated']:,}", "label": "Updated", "tone": "info"},
            {"value": f"{imported['unchanged']:,}", "label": "Unchanged", "tone": "muted"},
        ], cols=4)

    # ── result of the automatic run ──
    is_comparison_preview = bool(SS.get("inventory_comparison_preview"))
    R = SS.get("inventory_comparison_preview") or SS.get("auto")
    if is_comparison_preview:
        st.info("Comparison preview only. No data or receipt statuses have been saved.")
    if R and R.get("skipped"):
        st.info("No eligible ASN lines were compared in this run. "
                "ASNs without related inventory remain awaiting inventory.")
    if R and not R.get("skipped"):
        stt = R["stats"]
        st.markdown("---")
        ui.section("Comparison preview" if is_comparison_preview else "Reconciliation results",
                   f"Comparison reference: {R['run_id']}")

        a, b, c, d, e = st.columns(5)
        kpi(a, stt["lines"], "Lines checked")
        kpi(b, stt["matched"], "Tallied lines" if is_comparison_preview else "Tallied — Korber GRN Done", ACCENT)
        kpi(c, stt["missing"], "Missing inventory lines", WARN)
        kpi(d, stt["mismatch"], "Mismatched", DANGER)
        kpi(e, stt["extra"], "Extra in inventory", INFO)

        c1, c2, c3 = st.columns(3)
        kpi(c1, int(R["summary"]["KORBER GRN"].eq(schema.K_DONE).sum())
            if is_comparison_preview else len(R["ax_pushed"]),
            "ASNs tallying" if is_comparison_preview else "Moved to AX GRN Pending", INFO,
            "Calculated only; queue unchanged" if is_comparison_preview
            else ", ".join(R["ax_pushed"][:3]) or "none")
        kpi(c2, len(R["summary"]) if is_comparison_preview else len(R["resolved"]),
            "ASNs compared" if is_comparison_preview else "Discrepancies auto-resolved", OK,
            "Open receipts only" if is_comparison_preview else "previously open, now tallying")
        kpi(c3, len(R["discrepancies"]), "Discrepancies outstanding",
            DANGER if len(R["discrepancies"]) else OK)

        pc = R.get("pending") or {}
        if pc.get("opened") or pc.get("cleared"):
            st.caption(f"Pending register updated — {pc.get('opened', 0)} hold(s) "
                       f"open, {pc.get('cleared', 0)} cleared. "
                       f"Add remarks on the Pending List page.")

        if R["resolved"]:
            with st.expander(f"Auto-resolved ({len(R['resolved'])})"):
                st.write(", ".join(R["resolved"][:80]))

        tabs = st.tabs(["ASN summary", "Mismatches", "Missing", "Tallied"])
        cols = ["ASN NO", "ASN LINE", "HU ID", "ITEM NUMBER", "LOT NUMBER", "QTY",
                "INV QTY", "QTY DIFF", "MATCH STATUS", "INV GRN NO", "DISCREPANCY"]
        det, stc = R["detail"], R["detail"]["MATCH STATUS"].astype(str)
        with tabs[0]:
            summary_view = R["summary"]
            compact_results = pd.DataFrame({
                "ASN": summary_view["ASN NO"],
                "Matched lines": summary_view["MATCHED LINES"].map(str) + " / "
                                 + summary_view["TOTAL LINES"].map(str),
                "Missing": summary_view["MISSING LINES"],
                "Mismatched": summary_view["MISMATCH LINES"],
                "Result": summary_view["KORBER GRN"].map(
                    lambda value: "Tallied" if value == schema.K_DONE else "Needs attention"),
            })
            show(compact_results)
            with st.expander("Full comparison summary and quantities"):
                show(pick(R["summary"], ["ASN NO", "TOTAL LINES", "TOTAL QTY", "MATCHED LINES",
                               "MISSING LINES", "MISMATCH LINES", "EXTRA LINES",
                               "RECEIVED QTY", "QTY DIFF", "STATUS", "KORBER GRN"]))
        with tabs[1]:
            mm = pick(det[~stc.isin([schema.M_MATCHED, schema.M_MISSING])], cols)
            if not R["extra"].empty:
                mm = pd.concat([mm, pick(R["extra"], cols)], ignore_index=True)
            show(mm, empty_msg="No mismatches found in this comparison.")
        with tabs[2]:
            show(pick(det[stc == schema.M_MISSING], cols),
                 empty_msg="No inventory lines are missing in this comparison.")
        with tabs[3]:
            show(pick(det[stc == schema.M_MATCHED], cols),
                 empty_msg="No lines tally in this comparison yet.")

        if R.get("awaiting_asns"):
            st.caption(f"{len(R['awaiting_asns'])} ASN(s) have no related inventory yet "
                       "and remain awaiting inventory. No discrepancy was raised for them.")
        result_actions = st.columns(2)
        for col, destination, label in [
            (result_actions[0], "AX GRN", "View AX posting queue"),
            (result_actions[1], "Discrepancies", "Review discrepancies"),
        ]:
            if destination in PAGES and col.button(label, key=f"inventory_result_{destination}",
                                                    width="stretch"):
                SS["page"] = destination
                st.rerun()

        if is_comparison_preview:
            st.caption("Preview results are calculated from stored inventory. "
                       "No discrepancy records, queues or email logs were updated.")
        elif R.get("email"):
            st.markdown("##### Mismatch email")
            st.caption("Generated automatically and stored in EMAIL_LOG.")
            st.code(R["email"]["subject"], language="text")
            with st.expander("Markdown body", expanded=False):
                st.code(R["email"]["md"], language="markdown")
            st.download_button(
                "Download the email", R["email"]["md"].encode("utf-8"),
                file_name=f"mismatch_email_{date.today():%Y%m%d}.md",
                mime="text/markdown")
        elif not R["discrepancies"].empty:
            st.info("Discrepancies were found but the automatic email is switched "
                    "off. Generate it from the Email page.")
        else:
            st.success("Everything tallied — no mismatch email needed.")

    elif R and R.get("skipped"):
        st.info("Inventory merged. No open ASN lines were available to reconcile.")

    st.markdown("---")
    st.markdown("##### Inventory currently held")
    inv_sheet = gsheets.get_df("INVENTORY")
    if inv_sheet.empty:
        st.info("No inventory stored yet.")
    else:
        a, b, c, d = st.columns(4)
        kpi(a, len(inv_sheet), "Rows")
        kpi(b, inv_sheet["PALLET"].nunique(), "Pallets")
        kpi(c, inv_sheet["INVOICE NUMBER"].nunique(), "Invoices")
        kpi(d, inv_sheet["UOM"].replace("", pd.NA).nunique(), "Units of measure")
        st.caption("Inventory quantities remain attached to their units of measure in the table below.")
        show(inv_sheet.head(300))


# ═══════════════════════════════════════════════════════════════════
#  RECONCILIATION  (manual re-run)
# ═══════════════════════════════════════════════════════════════════
elif page == "Reconciliation":
    hero("Reconciliation",
         "Re-run the match manually — normally this happens on inventory upload",
         "⇄")

    det_all = gsheets.get_df("ASN_DETAIL")
    if det_all.empty:
        ui.empty("⇄", "No ASN lines to reconcile",
                 "Upload an ASN document first.")
        st.stop()

    controls_col, guide_col = st.columns([2, 1], gap="large")
    with guide_col, st.container(border=True, key="reconciliation_guide"):
        ui.section("Choose how to compare", "Use a preview to inspect results before saving changes.")
        st.markdown("**Preview selected ASNs**")
        st.caption("Calculates line matches against the chosen inventory. Receipt statuses, queues and logs remain unchanged.")
        st.markdown("**Run reconciliation**")
        st.caption("Saves comparison results and applies the selected queue and email options.")
        st.markdown("**Inventory can arrive later**")
        st.caption("ASNs without related inventory or a previous comparison remain Awaiting Inventory.")
    with controls_col, st.container(border=True, key="reconciliation_controls"):
        ui.section("Comparison source", "Select inventory and the receipts to check.")
        src = st.radio("Inventory source",
                       ["Stored INVENTORY sheet", "The file uploaded in this session"],
                       horizontal=True)
        if src.startswith("Stored"):
            inv = pipeline.from_sheet_rows(gsheets.get_df("INVENTORY"))
            note = f"INVENTORY sheet · {len(inv)} rows"
            if inv.empty:
                st.warning("The INVENTORY sheet is empty.")
                st.stop()
        else:
            inv = SS.get("inv_df")
            note = SS.get("inv_note", "")
            if inv is None or inv.empty:
                st.warning("No inventory uploaded in this session.")
                st.stop()
        st.caption(note)

        summ_all = gsheets.get_df("ASN_SUMMARY")
        done = set(summ_all.loc[summ_all["OVERALL"] == schema.S_COMPLETE, "ASN NO"]) \
            if not summ_all.empty else set()
        asn_opts = sorted({clean(a) for a in det_all["ASN NO"] if clean(a)})
        picked = st.multiselect("ASNs to check", asn_opts,
                                default=[a for a in asn_opts if a not in done])

        st.caption(f"{len(picked)} receipt(s) selected")
        with st.expander("Saved-run options"):
            push = st.checkbox("Move tallied ASNs to AX GRN Pending", value=True)
            mail = st.checkbox("Generate the mismatch email", value=True)
            st.caption("These options apply only to Run reconciliation. Preview does not update queues or email logs.")
        ui.section("Compare selected receipts", "Preview calculates results. Run reconciliation also saves them.")

        preview_action, save_action = st.columns(2)
        if preview_action.button("Preview selected ASNs", icon=":material/preview:", disabled=not picked, width="stretch"):
            with st.spinner("Calculating preview..."):
                SS["recon"] = pipeline.preview_reconcile(
                    inv, cfg_recon(), det_all, summ_all, asns=picked, note=note)
            SS["recon_is_preview"] = True
            st.rerun()

        if save_action.button("Run reconciliation", type="primary", icon=":material/sync:", disabled=not picked, width="stretch"):
            with st.spinner("Reconciling..."):
                res = pipeline.auto_reconcile(
                    inv, cfg_recon(), user=SS["user"] or "manual",
                    asns=picked, note=note, push_ax=push, make_email=mail)
            SS["recon"] = res
            SS["recon_is_preview"] = False
            if res.get("email"):
                SS["email"] = res["email"]
            st.rerun()

    R = SS.get("recon")
    if R:
        st.caption(f"Last result: {R.get('run_at', '')} · {R.get('note', '')}")
        st.caption("Result ASNs: " + ", ".join(str(a) for a in R.get("asns", [])))
        st.caption("Results below belong to the last comparison. Run a new preview after changing the source or selection.")
    if R and SS.get("recon_is_preview"):
        st.info("Preview only. Receipt statuses, queues, discrepancy records and email logs are unchanged.")
    if R and R.get("skipped"):
        st.info("No selected ASN has related inventory or a previous comparison. "
                "These ASNs remain awaiting inventory.")
    if R and not R.get("skipped"):
        stt = R["stats"]
        st.markdown("---")
        ui.section("Comparison preview" if SS.get("recon_is_preview") else "Reconciliation result",
                   f"Comparison reference: {R['run_id']}")
        a, b, c, d, e = st.columns(5)
        kpi(a, stt["lines"], "Lines checked")
        kpi(b, stt["matched"], "Tallied", ACCENT)
        kpi(c, stt["missing"], "GRN not done", WARN)
        kpi(d, stt["mismatch"], "Mismatched", DANGER)
        kpi(e, stt["extra"], "Extra in inventory", INFO)

        if R["resolved"]:
            st.success(f"{len(R['resolved'])} previously open discrepancy(ies) "
                       f"now tally and were closed automatically.")
        if R["ax_pushed"]:
            st.info("Moved to AX GRN Pending: " + ", ".join(R["ax_pushed"]))

        det, stc = R["detail"], R["detail"]["MATCH STATUS"].astype(str)
        cols = ["ASN NO", "ASN LINE", "HU ID", "ITEM NUMBER", "LOT NUMBER", "QTY",
                "INV QTY", "QTY DIFF", "MATCH STATUS", "INV GRN NO",
                "INV LOCATION", "DISCREPANCY"]
        tabs = st.tabs(["Tallied", "Missing", "Mismatched", "Extra", "All",
                        "ASN summary"])
        with tabs[0]:
            show(pick(det[stc == schema.M_MATCHED], cols))
        with tabs[1]:
            show(pick(det[stc == schema.M_MISSING], cols))
        with tabs[2]:
            show(pick(det[~stc.isin([schema.M_MATCHED, schema.M_MISSING])], cols))
        with tabs[3]:
            show(pick(R["extra"], cols) if not R["extra"].empty else R["extra"])
        with tabs[4]:
            show(pick(det, cols))
        with tabs[5]:
            show(pick(R["summary"], ["ASN NO", "TOTAL LINES", "TOTAL QTY", "MATCHED LINES",
                               "MISSING LINES", "MISMATCH LINES", "EXTRA LINES",
                               "RECEIVED QTY", "QTY DIFF", "STATUS", "KORBER GRN",
                               "KORBER GRN NO"]))


# ═══════════════════════════════════════════════════════════════════
#  ASN REGISTER
# ═══════════════════════════════════════════════════════════════════
elif page == "ASN Register":
    hero("ASN Register", "Summary and line details — filter, inspect, export", "☰")

    summ = gsheets.get_df("ASN_SUMMARY")
    det = gsheets.get_df("ASN_DETAIL")
    if summ.empty:
        ui.empty("☰", "No ASN records yet",
                 "Start from the ASN Upload page.")
        st.stop()

    with st.container(border=True, key="register_filters"):
        c1, c2, c3 = st.columns(3)
        f_status = c1.multiselect("Overall receipt status", sorted({s for s in summ["OVERALL"] if s}))
        f_korber = c2.multiselect("Korber GRN", sorted({s for s in summ["KORBER GRN"] if s}))
        f_asn = c3.text_input("Search ASN or supplier", key="register_search")

        v = summ.copy()
        if f_status:
            v = v[v["OVERALL"].isin(f_status)]
        if f_korber:
            v = v[v["KORBER GRN"].isin(f_korber)]
        if f_asn.strip():
            q = f_asn.strip()
            searchable = v.reindex(columns=["ASN NO", "VENDOR CODE", "SUPPLIER DESC"]).fillna("")
            v = v.loc[searchable.astype(str).apply(
                lambda col: col.str.contains(q, case=False, regex=False, na=False)).any(axis=1)]

    ui.stats([
        {"value": len(v), "label": "ASNs"},
        {"value": int(v["TOTAL LINES"].map(to_num).sum()), "label": "Expected lines"},
        {"value": int(v["MATCHED LINES"].map(to_num).sum()), "label": "Tallied lines", "tone": "accent"},
        {"value": int(v["MISSING LINES"].map(to_num).sum()
                      + v["MISMATCH LINES"].map(to_num).sum()),
         "label": "Lines with issues", "tone": "danger"},
    ], cols=4)

    if v.empty:
        st.info("No receipts match these filters. Change the status or search to see more ASNs.")
        st.stop()

    summary_col, receipt_col = st.columns([1.8, 1], gap="large")
    with summary_col:
        with st.container(border=True, key="register_summary"):
            ui.section("Receipt register", "Choose a receipt to inspect its progress and handling units.")
            st.caption(f"{len(v)} receipt(s) in view")
            selected_asn = st.selectbox("Select an ASN", list(v["ASN NO"].astype(str)), key="register_asn")
            summary_view = v.reindex(columns=["ASN NO", "VENDOR CODE", "TOTAL LINES", "MATCHED LINES", "OVERALL"])
            show(summary_view.rename(columns={"ASN NO": "ASN", "VENDOR CODE": "Supplier",
                                             "TOTAL LINES": "Expected lines", "MATCHED LINES": "Matched lines",
                                             "OVERALL": "Receipt status"}))
            with st.expander("All receipt fields"):
                show(v)
    with receipt_col:
        with st.container(border=True, key="register_receipt"):
            r = v.loc[v["ASN NO"].astype(str).eq(selected_asn)].iloc[0]
            st.markdown(f"**{ui.esc(selected_asn)}**")
            st.caption(f"Supplier: {clean(r.get('VENDOR CODE')) or 'Not recorded'}")
            ui.receipt_details(r, vertical=True)
            if r["OVERALL"] == schema.S_COMPLETE:
                st.markdown(ui.badge("Fully complete", "ok"), unsafe_allow_html=True)
            elif r["STATUS"] == schema.S_AWAITING_INVENTORY:
                st.markdown(ui.badge("Awaiting inventory", "muted"), unsafe_allow_html=True)
            elif r["KORBER GRN"] == schema.K_DONE:
                st.markdown(ui.badge("Ready for AX", "info"), unsafe_allow_html=True)
            else:
                st.markdown(ui.badge("Needs attention", "warn"), unsafe_allow_html=True)

    with st.container(border=True, key="register_lines"):
        ui.section("Handling unit details", "Quantities stay attached to their units of measure.")
        line_scope = st.radio("Lines to show", ["Selected receipt", "All filtered receipts"], horizontal=True, key="register_line_scope")
        visible_details = det.loc[det["ASN NO"].astype(str).isin(v["ASN NO"].astype(str))]
        d2 = visible_details if line_scope == "All filtered receipts" else visible_details.loc[
            visible_details["ASN NO"].astype(str).eq(selected_asn)]
        line_query = st.text_input("Search handling unit, item or lot", key="register_line_search")
        if line_query.strip():
            searchable = d2.reindex(columns=["HU ID", "ITEM NUMBER", "LOT NUMBER"]).fillna("")
            d2 = d2.loc[searchable.astype(str).apply(
                lambda col: col.str.contains(line_query.strip(), case=False, regex=False)).any(axis=1)]
        st.caption(f"{len(d2)} line(s) in view")
        show(d2.reindex(columns=["ASN NO", "HU ID", "ITEM NUMBER", "LOT NUMBER",
                                "QTY", "UOM", "MATCH STATUS"]).rename(columns={
            "ASN NO": "ASN", "HU ID": "Handling unit", "ITEM NUMBER": "Item",
            "LOT NUMBER": "Lot", "QTY": "Quantity", "MATCH STATUS": "Comparison"
        }), empty_msg="No handling units match this selection.")
        with st.expander("All line fields and audit details"):
            show(d2)
        st.caption("Export contains the filtered receipt summary and the lines currently in view.")
        st.download_button(
            "Download the register",
            reporting.build_excel({"Summary": v, "Details": d2}),
            file_name=f"ASN_Register_{date.today():%Y%m%d}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:")

    if selected_asn != "All ASNs":
        with st.expander(f"Delete {selected_asn}"):
            if SS["role"] != "admin":
                st.caption("Admin only — sign in from the sidebar. Full options "
                           "are on the Maintenance page.")
            else:
                st.caption("Removes the summary, details, discrepancies and "
                           "the AX GRN entry.")
                t = st.text_input("Type DELETE to confirm", key="reg_del")
                if st.button("Delete", disabled=t.strip().upper() != "DELETE"):
                    res = {}
                    for k in ("ASN_SUMMARY", "ASN_DETAIL", "DISCREPANCY", "AX_GRN"):
                        res[k] = gsheets.delete_where(k, "ASN NO", [selected_asn])
                    st.success("Deleted — " +
                               ", ".join(f"{k}: {n}" for k, n in res.items()))
                    st.rerun()


# ═══════════════════════════════════════════════════════════════════
#  SEARCH
# ═══════════════════════════════════════════════════════════════════
elif page == "Search":
    hero("Search", "Find any HU, ASN, item, lot, PO, GRN or vendor", "⌕")

    SEARCHABLE = ["ASN_DETAIL", "ASN_SUMMARY", "INVENTORY", "DISCREPANCY",
                  "AX_GRN", "RECON_LOG", "EMAIL_LOG", "ATTACHMENTS"]

    with st.container(border=True, key="search_controls"):
        ui.section("Find a record", "Search across receiving documents, inventory and posting history.")
        c1, c2 = st.columns([3, 2])
        term = c1.text_input("Search", placeholder="ETHT0726 · 26AUG_UPPD_40659 · GRN-40196",
                             key="q_term")
        where = c2.multiselect("Search in", SEARCHABLE,
                               format_func=lambda key: {"ASN_DETAIL": "ASN lines", "ASN_SUMMARY": "ASN receipts", "INVENTORY": "Inventory", "DISCREPANCY": "Discrepancies", "AX_GRN": "AX postings", "RECON_LOG": "Comparison history", "EMAIL_LOG": "Email history", "ATTACHMENTS": "Attachments"}[key],
                               default=["ASN_DETAIL", "ASN_SUMMARY", "INVENTORY",
                                        "ATTACHMENTS"])

        with st.expander("Search matching options"):
            c1, c2, c3 = st.columns(3)
            exact = c1.checkbox("Exact match", value=False)
            case = c2.checkbox("Case sensitive", value=False)
            limit = int(c3.number_input("Max results per sheet", value=300.0,
                                        min_value=20.0, max_value=3000.0, step=50.0))

        with st.expander("Filter by a specific column"):
            adv_sheet = st.selectbox("Sheet", ["None"] + SEARCHABLE, key="adv_sh")
            adv_col, adv_val = "None", ""
            if adv_sheet != "None":
                adv_col = st.selectbox("Column",
                                       ["None"] + schema.SHEETS[adv_sheet]["headers"],
                                       key="adv_col")
                adv_val = st.text_input("Value", key="adv_val")

    if not term.strip() and adv_sheet == "None":
        st.info("Type something to search. HU ids, ASN numbers, items, lots, GRN "
                "numbers and vendors all work.")
    else:
        q = term.strip()
        total, tabs_data = 0, []
        targets = list(where) if q else []
        if adv_sheet != "None" and adv_sheet not in targets:
            targets.append(adv_sheet)

        for key in targets:
            df = gsheets.get_df(key)
            if df.empty:
                continue
            v = df
            if q:
                sdf = v.astype(str)
                if exact:
                    m = sdf.apply(lambda col: col.str.strip().str.lower() == q.lower()
                                  if not case else col.str.strip() == q)
                else:
                    m = sdf.apply(lambda col: col.str.contains(q, case=case,
                                                               regex=False, na=False))
                v = v[m.any(axis=1)]
            if adv_sheet == key and adv_col != "None" and adv_val.strip():
                v = v[v[adv_col].astype(str).str.contains(adv_val.strip(), case=case,
                                                          regex=False, na=False)]
            if not v.empty:
                total += len(v)
                tabs_data.append((key, v.head(limit)))

        if not tabs_data:
            st.warning(f"Nothing found for `{q or adv_val}`.")
        else:
            st.success(f"{total} result(s) across {len(tabs_data)} sheet(s)")
            tabs = st.tabs([f"{k} ({len(v)})" for k, v in tabs_data])
            for t, (k, v) in zip(tabs, tabs_data):
                with t:
                    if k == "ATTACHMENTS":
                        imgs = v[v["FILE TYPE"] == "IMAGE"]
                        others = v[v["FILE TYPE"] != "IMAGE"]
                        if not imgs.empty:
                            st.caption(f"{len(imgs)} image(s)")
                            cols = st.columns(4)
                            for i, (_, r) in enumerate(imgs.iterrows()):
                                with cols[i % 4]:
                                    st.image(r["FILE URL"], width="stretch",
                                             caption=r["FILE NAME"])
                                    st.caption(f"ASN {r['ASN NO']}"
                                              + (f" · Inv {r['INVOICE NUMBER']}"
                                                 if clean(r['INVOICE NUMBER']) else ""))
                                    st.link_button("⬇ Download", r["FILE URL"],
                                                  use_container_width=True,
                                                  key=f"srch_dl_img_{r['ATTACH ID']}")
                        if not others.empty:
                            st.caption(f"{len(others)} other file(s)")
                            for _, r in others.iterrows():
                                c1_, c2_, c3_ = st.columns([3, 1.2, 1])
                                c1_.markdown(f"**{ui.esc(r['FILE NAME'])}**  "
                                            f"· ASN {ui.esc(r['ASN NO'])}")
                                c2_.markdown(ui.badge(r["FILE TYPE"], "info"),
                                            unsafe_allow_html=True)
                                attachment_download(c3_, r, "srch_dl_other")
                        continue

                    if q:
                        hit_cols = [c for c in v.columns
                                    if v[c].astype(str).str.contains(
                                        q, case=case, regex=False, na=False).any()]
                        if hit_cols:
                            st.caption("Matched in: " +
                                       ", ".join(f"`{c}`" for c in hit_cols[:10]))
                    show(v, height=460)

            st.download_button(
                "Download the results",
                reporting.build_excel({k[:31]: v for k, v in tabs_data}),
                file_name=f"Search_{date.today():%Y%m%d}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

            asn_hits = set()
            for k, v in tabs_data:
                if "ASN NO" in v.columns:
                    asn_hits |= {clean(a) for a in v["ASN NO"] if clean(a)}
            if asn_hits:
                st.caption("ASNs found: " +
                           ", ".join(f"`{a}`" for a in sorted(asn_hits)[:12]))


# ═══════════════════════════════════════════════════════════════════
#  PENDING LIST
# ═══════════════════════════════════════════════════════════════════
elif page == "Pending List":
    hero("Reports & pending",
         "Review open holds, preserve follow-up history and export the receiving position.", "")

    if not pipeline.pending_enabled():
        ui.note("This page needs the PENDING sheet, which the deployed "
                "schema.py does not define. Upload every .py file from the "
                "latest package, restart the app, then use Setup - Sheets to "
                "create it.",
                "Files are from different releases", "danger")
        st.stop()

    pend = gsheets.get_df("PENDING")
    summ = gsheets.get_df("ASN_SUMMARY")
    asn_opts = sorted({clean(a) for a in summ.loc[
        summ["OVERALL"] != schema.S_COMPLETE, "ASN NO"
    ] if clean(a)}) \
        if not summ.empty else []

    openp = pend[pend["STATUS"].astype(str).str.upper() != schema.P_CLEARED] \
        if not pend.empty else pend
    k_open = int((openp["STAGE"] == schema.STAGE_KORBER).sum()) if not openp.empty else 0
    a_open = int((openp["STAGE"] == schema.STAGE_AX).sum()) if not openp.empty else 0
    no_remark = int((openp["REMARK"].astype(str).str.strip() == "").sum()) \
        if not openp.empty else 0

    ui.stats([
        {"value": len(openp), "label": "Open holds", "tone": "warn"},
        {"value": k_open, "label": "Korber holds", "tone": "warn"},
        {"value": a_open, "label": "AX holds", "tone": "info"},
        {"value": int(summ["OVERALL"].eq(schema.S_COMPLETE).sum()) if not summ.empty else 0,
         "label": "Completed ASNs", "tone": "ok"},
    ], cols=4)
    if no_remark:
        st.caption(f"{no_remark} open hold(s) need an operator remark.")

    register_panel, followup_panel = st.columns([1.8, 1], gap="large")
    with register_panel:
        with st.container(border=True, key="pending_register"):
            ui.section("Pending register", "Filter open work or review cleared hold history.")
            c1, c2, c3 = st.columns(3)
            f_stage = c1.multiselect("Stage", [schema.STAGE_KORBER, schema.STAGE_AX])
            f_stat = c2.multiselect("Status", [schema.P_OPEN, schema.P_CLEARED],
                                    default=[schema.P_OPEN])
            f_txt = c3.text_input("Search an ASN or reason")

            v = pend.copy()
            if f_stage:
                v = v[v["STAGE"].isin(f_stage)]
            if f_stat:
                v = v[v["STATUS"].isin(f_stat)]
            if f_txt.strip():
                q = f_txt.strip()
                v = v[v.apply(lambda r: q.lower() in " ".join(
                    str(x).lower() for x in r.values), axis=1)]

            st.caption(f"{len(v)} hold(s) in view · {len(openp)} open across the register")
            if v.empty:
                st.info("No holds match these filters. Clear the search or include cleared holds to review history.")
            for idx, hold in v.head(10).iterrows():
                with st.container(border=True, key=f"pending_row_{idx}"):
                    identity, action = st.columns([1.7, 1])
                    identity.markdown(f'<div class="queue-identity"><strong>{ui.esc(hold["ASN NO"])}</strong>'
                                      f'<span>{ui.esc(hold["STAGE"])} · {ui.esc(hold["REASON"])}</span></div>',
                                      unsafe_allow_html=True)
                    identity.markdown(ui.badge(hold["STATUS"], "ok" if hold["STATUS"] == schema.P_CLEARED else "warn"), unsafe_allow_html=True)
                    st.caption(f"Remark: {clean(hold['REMARK']) or 'No remark recorded'}")
                    st.caption(f"Follow up: {clean(hold['FOLLOW UP']) or 'Unassigned'} · Priority: {hold['PRIORITY']}")
                    if hold["STATUS"] == schema.P_OPEN and str(hold["ASN NO"]) in asn_opts:
                        if action.button("Review hold", key=f"pending_select_{idx}", icon=":material/arrow_forward:", use_container_width=True):
                            SS["pending_followup_asn"] = str(hold["ASN NO"])
                            SS[f"hold_stage_{hold['ASN NO']}"] = str(hold["STAGE"])
                            st.rerun()
                    else:
                        action.caption("Retained history")
                    with st.expander("Hold audit details"):
                        st.caption(f"Raised: {hold['RAISED AT']} · {hold['RAISED BY']}")
                        if clean(hold.get("CLEARED AT")):
                            st.caption(f"Cleared: {hold['CLEARED AT']} · {hold['CLEARED BY']}")
                        st.write(clean(hold.get("NOTE")) or "No additional note.")
            if len(v) > 10:
                st.caption("Showing the first 10 holds. Narrow the filters or download the full filtered list.")

            if not v.empty:
                c1, c2 = st.columns(2)
                with c1:
                    if CAN_MANAGE_RECEIVING:
                        with st.expander("Clear a hold"):
                            ids = st.multiselect("Pending id", list(v["PENDING ID"]))
                            cnote = st.text_input("Closing note", key="clear_note")
                            if st.button("Clear", disabled=not ids):
                                require_receiving_access()
                                pipeline.clear_pending(ids, SS["user"] or "unknown", cnote)
                                st.success(f"{len(ids)} cleared.")
                                st.rerun()
                with c2:
                    st.download_button(
                        "Download the pending list",
                        reporting.build_excel({"Pending": v}),
                        file_name=f"Pending_{date.today():%Y%m%d}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        width="stretch")

            with st.expander("Complete hold history and audit fields"):
                show(pend)
    if CAN_MANAGE_RECEIVING:
        with followup_panel:
            with st.container(border=True, key="pending_followup"):
                st.markdown("### Hold details & follow-up")
                st.caption("Reconciliation maintains automatic holds. Remarks record follow-up; "
                           "they do not change receipt completion.")
                c1, c2 = st.columns(2)
                if SS.get("pending_followup_asn") not in (asn_opts or ["—"]):
                    SS["pending_followup_asn"] = (asn_opts or ["—"])[0]
                r_asn = c1.selectbox("ASN", asn_opts or ["—"], key="pending_followup_asn")
                receipt = summ.loc[summ["ASN NO"].astype(str).eq(r_asn)]
                default_ax = not receipt.empty and receipt.iloc[0]["KORBER GRN"] == schema.K_DONE
                stage_key = f"hold_stage_{r_asn}"
                if stage_key not in SS:
                    SS[stage_key] = schema.STAGE_AX if default_ax else schema.STAGE_KORBER
                r_stage = c2.selectbox("Stage", [schema.STAGE_KORBER, schema.STAGE_AX], key=stage_key)
                existing = openp.loc[openp["ASN NO"].astype(str).eq(r_asn)
                                     & openp["STAGE"].eq(r_stage)]
                saved = existing.iloc[-1] if not existing.empty else {}
                if not existing.empty:
                    st.markdown(ui.badge("Existing open hold", "warn"), unsafe_allow_html=True)
                    st.caption(f"Raised {saved.get('RAISED AT', '')} · {saved.get('RAISED BY', '')}")
                elif r_asn != "—":
                    st.caption("No open hold at this stage. Saving creates a new hold.")
                field_key = f"hold_{r_asn}_{r_stage}"
                c1, c2 = st.columns(2)
                reasons = schema.PENDING_REASONS.get(r_stage, ["Other"])
                default_reason = clean(saved.get("REASON"))
                if default_reason and default_reason not in reasons:
                    reasons = [default_reason, *reasons]
                r_reason = c1.selectbox("Reason", reasons,
                                        index=reasons.index(default_reason) if default_reason in reasons else 0,
                                        key=f"{field_key}_reason")
                default_priority = clean(saved.get("PRIORITY"))
                r_prio = c2.selectbox("Priority", schema.PRIORITIES,
                                      index=schema.PRIORITIES.index(default_priority)
                                      if default_priority in schema.PRIORITIES else 0,
                                      key=f"{field_key}_priority")
                r_remark = st.text_area("Remark", value=clean(saved.get("REMARK")),
                                        key=f"{field_key}_remark", height=80,
                                        placeholder="What is holding it up and what "
                                                    "happens next")
                c1, c2 = st.columns(2)
                r_follow = c1.text_input("Follow up with", value=clean(saved.get("FOLLOW UP")),
                                         key=f"{field_key}_follow", placeholder="Person or team")
                r_note = c2.text_input("Note", value=clean(saved.get("NOTE")), key=f"{field_key}_note")
                if st.button("Save the hold", type="primary", key="save_pending_followup"):
                    if r_asn == "—":
                        st.error("Pick an ASN first.")
                    else:
                        require_receiving_access()
                        pipeline.raise_pending(
                            r_asn, r_stage, r_reason, r_remark, r_prio,
                            SS["user"] or "unknown", r_follow, r_note)
                        st.success(f"{r_asn} recorded as pending at {r_stage}.")
                        st.rerun()

    # ── issue resolved? re-check and move it into the AX GRN queue ──
    korber_open = openp[openp["STAGE"] == schema.STAGE_KORBER] \
        if not openp.empty else openp
    if CAN_MANAGE_RECEIVING and not korber_open.empty:
        with st.expander(
            f"🔁 Re-check and move to AX GRN ({len(korber_open)} held at "
            "Körber GRN)", expanded=False):
            st.caption(
                "Re-runs reconciliation for the ASN(s) you pick against the "
                "current Körber inventory. If every line now matches, the "
                "hold is cleared and the ASN moves into the AX GRN queue "
                "on its own - nothing is forced through.")
            recheck_asns = st.multiselect(
                "ASN No", sorted(korber_open["ASN NO"].astype(str).unique()),
                key="recheck_asns")
            if st.button("Re-check selected ASN(s)", type="primary",
                        disabled=not recheck_asns, key="recheck_btn"):
                require_receiving_access()
                with st.spinner("Reconciling..."):
                    moved, still_held = recheck_and_promote(
                        recheck_asns, SS["user"] or "unknown")
                if moved:
                    ui.celebrate(f"{len(moved)} ASN(s) moved to AX GRN",
                                ", ".join(moved))
                if still_held:
                    still_reasons = pipeline.pending_remarks()
                    lines = [f"- **{a}**: {still_reasons.get(clean(a), 'still short of a full match')}"
                             for a in still_held]
                    st.warning(
                        f"**{len(still_held)} ASN(s) not moved** — still not "
                        "fully matched, so the hold stays open:\n\n"
                        + "\n".join(lines))
                if moved or still_held:
                    st.rerun()

    with st.container(border=True, key="pending_exports"):
        ui.section("Finalize summary report",
                   "Pending, discrepancies and completed ASNs in one workbook.")
        st.caption(f"Prepared by: {SS['user'] or 'Select an operator'}")
        st.caption("Includes Overview, Pending, Pending register, Discrepancies, "
                   "Discrepancy history, Completed, All ASN and Line details.")
        st.download_button(
            "Download the finalize report", finalize_bytes(),
            file_name=f"Finalize_Summary_{date.today():%Y%m%d}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary")


# ═══════════════════════════════════════════════════════════════════
#  DISCREPANCIES
# ═══════════════════════════════════════════════════════════════════
elif page == "Discrepancies":
    hero("Discrepancies", "Everything that did not tally, summarised and by line", "!")

    disc = gsheets.get_df("DISCREPANCY")
    if disc.empty:
        ui.empty("✓", "No discrepancies on record",
                 "Every reconciled line has tallied against the inventory.")
        st.stop()

    ui.stats([
        {"value": int(disc["STATUS"].eq(schema.D_OPEN).sum()), "label": "Open findings", "tone": "danger"},
        {"value": disc.loc[disc["STATUS"].eq(schema.D_OPEN), "ASN NO"].nunique(), "label": "ASNs needing review", "tone": "warn"},
        {"value": int(disc["STATUS"].eq(schema.D_RESOLVED).sum()), "label": "Auto-resolved", "tone": "ok"},
    ], cols=3)
    issue_queue, issue_detail = st.columns([1, 1.7], gap="large")
    with issue_queue:
        with st.container(border=True, key="discrepancy_queue"):
            ui.section("Issue queue", "Filter current findings or inspect retained history.")
            issue_query = st.text_input("Search ASN or handling unit", key="disc_search")
            c1, c2 = st.columns(2)
            c3, c4 = st.columns(2)
            f_run = c1.selectbox("Reconciliation run", ["All runs"] +
                                 sorted({r for r in disc["RUN ID"] if r}, reverse=True))
            f_type = c2.multiselect("Type", sorted({t for t in disc["DISCREPANCY TYPE"] if t}))
            f_sev = c3.multiselect("Severity", sorted({s for s in disc["SEVERITY"] if s}))
            statuses = sorted({s for s in disc["STATUS"] if s})
            f_st = c4.multiselect("Status", statuses,
                                  default=[schema.D_OPEN] if schema.D_OPEN in statuses else [])

            v = disc.copy()
            if f_run != "All runs":
                v = v[v["RUN ID"] == f_run]
            if f_type:
                v = v[v["DISCREPANCY TYPE"].isin(f_type)]
            if f_sev:
                v = v[v["SEVERITY"].isin(f_sev)]
            if f_st:
                v = v[v["STATUS"].isin(f_st)]

            if issue_query.strip():
                q = issue_query.strip()
                v = v.loc[v["ASN NO"].astype(str).str.contains(q, case=False, regex=False)
                          | v["HU ID"].astype(str).str.contains(q, case=False, regex=False)]

            st.caption(f"{len(v)} finding(s) in view · {v['ASN NO'].nunique()} ASN(s) · "
                       f"{int(disc['STATUS'].eq(schema.D_RESOLVED).sum())} auto-resolved to date")

            g = (v.assign(_a=pd.to_numeric(v["ASN QTY"], errors="coerce").fillna(0),
                          _i=pd.to_numeric(v["INV QTY"], errors="coerce").fillna(0))
                   .groupby(["ASN NO", "DISCREPANCY TYPE", "STATUS"])
                   .agg(Lines=("DISC ID", "count"), ASN_Qty=("_a", "sum"),
                        INV_Qty=("_i", "sum")).reset_index())
            g["Qty_Diff"] = g["INV_Qty"] - g["ASN_Qty"]

            if v.empty:
                st.info("No findings match these filters. Change the status to review history.")
            for idx, finding in v.head(12).iterrows():
                tone = "danger" if finding["STATUS"] == schema.D_OPEN else "ok" if finding["STATUS"] == schema.D_RESOLVED else "muted"
                with st.container(key=f"disc_queue_row_{idx}"):
                    st.markdown(f'<div class="queue-identity"><strong>{ui.esc(finding["ASN NO"])}</strong>'
                                f'<span>HU {ui.esc(finding["HU ID"])}</span></div>', unsafe_allow_html=True)
                    st.markdown(ui.badge(finding["STATUS"], tone) + " " + ui.badge(finding["SEVERITY"], "warn") , unsafe_allow_html=True)
                    if st.button(str(finding["DISCREPANCY TYPE"]), key=f"disc_select_{idx}",
                                 icon=":material/arrow_forward:", use_container_width=True):
                        SS["review_discrepancy"] = str(finding["DISC ID"])
                        st.rerun()
            if len(v) > 12:
                st.caption("Showing the first 12 findings. Narrow the filters or use the selector to review others.")
    with issue_detail:
        if not v.empty:
            ui.section("Review a discrepancy", "Compare the latest saved line with its inventory result.")
            selected_disc = st.selectbox(
                "Discrepancy to review", v["DISC ID"].astype(str).tolist(),
                format_func=lambda value: " · ".join(
                    v.loc[v["DISC ID"].astype(str).eq(value),
                          ["ASN NO", "HU ID", "DISCREPANCY TYPE"]].iloc[0].astype(str)
                ), key="review_discrepancy",
            )
            issue = v.loc[v["DISC ID"].astype(str).eq(selected_disc)].iloc[0]
            details = gsheets.get_df("ASN_DETAIL")
            current_line = details.loc[
                details["ASN NO"].astype(str).eq(str(issue["ASN NO"]))
                & details["HU ID"].astype(str).eq(str(issue["HU ID"]))
            ] if not details.empty else pd.DataFrame()
            with st.container(border=True, key="discrepancy_detail"):
                st.markdown(f"**ASN {ui.esc(issue['ASN NO'])} · HU {ui.esc(issue['HU ID'])}**")
                st.caption(f"Discrepancy record: {issue['STATUS']} · {issue['DISCREPANCY TYPE']}")
                if clean(issue["STATUS"]) == schema.D_RESOLVED:
                    st.success("Resolved automatically. The original finding is retained under Original issue history.")
                if not current_line.empty:
                    line = current_line.iloc[0]
                    st.markdown("**Current saved comparison**")
                    st.caption(f"Last checked: {line.get('LAST RECON', '')}"
                               f" · {line.get('MATCH STATUS', '')}")
                    ui.stats([
                        {"value": clean(line.get("QTY")) or "—", "label": "ASN expected", "note": "Current saved quantity"},
                        {"value": clean(line.get("INV QTY")) or "Not found", "label": "Inventory received", "note": "Current saved quantity", "tone": "info"},
                        {"value": clean(line.get("QTY DIFF")) or "—", "label": "Difference", "note": "Inventory minus ASN", "tone": "ok" if clean(line.get("MATCH STATUS")) == "MATCHED" else "warn"},
                    ], cols=3)
                    comparison = pd.DataFrame([
                        {"Field": "Quantity", "ASN expected": clean(line.get("QTY")),
                         "Inventory received": clean(line.get("INV QTY")) or "Not found",
                         "Difference": clean(line.get("QTY DIFF"))},
                        {"Field": "Item", "ASN expected": clean(line.get("ITEM NUMBER")),
                         "Inventory received": clean(line.get("INV ITEM")), "Difference": ""},
                        {"Field": "Lot", "ASN expected": clean(line.get("LOT NUMBER")),
                         "Inventory received": clean(line.get("INV LOT")), "Difference": ""},
                        {"Field": "ASN", "ASN expected": clean(line.get("ASN NO")),
                         "Inventory received": clean(line.get("INV ASN NO")), "Difference": ""},
                    ])
                    st.caption(f"Quantity unit: {clean(line.get('UOM')) or 'Not specified'}")
                    show(comparison, height=180)
                else:
                    st.info("No current ASN line is available. The original finding is retained in the history below.")
                with st.expander("Original issue history"):
                    st.caption("Historical quantities recorded when this issue was raised.")
                    ui.stats([
                        {"value": clean(issue["ASN QTY"]) or "—", "label": "ASN expected", "note": "Recorded at detection"},
                        {"value": clean(issue["INV QTY"]) or "0", "label": "Inventory found", "note": "Recorded at detection", "tone": "info"},
                        {"value": clean(issue["QTY DIFF"]) or "—", "label": "Difference", "note": "Recorded at detection", "tone": "warn"},
                    ], cols=3)
                    st.write(clean(issue["DETAIL"]))
                ui.section("Next action", "Choose the action that matches the finding's current state.")
                if clean(issue["STATUS"]) == schema.D_OPEN:
                    st.warning("Check the source document and the latest Korber inventory. Upload a corrected report when available, then compare again.")
                else:
                    st.info("This is retained history. Check the current comparison above before taking further action.")
                st.caption("Matching lines resolve automatically after comparison. Manual closure records a decision and does not correct inventory.")
                if "Inventory" in PAGES and st.button("Open inventory upload", icon=":material/upload_file:", key="disc_open_inventory"):
                    SS["page"] = "Inventory"
                    st.rerun()
                if "Reconciliation" in PAGES and st.button(
                    "Open reconciliation", key="disc_open_recon"
                ):
                    SS["page"] = "Reconciliation"
                    st.rerun()

    st.markdown("##### Line details")
    dcols = ["ASN NO", "ASN LINE", "HU ID", "ITEM NUMBER", "LOT NUMBER", "ASN QTY",
             "INV QTY", "QTY DIFF", "DISCREPANCY TYPE", "SEVERITY", "DETAIL",
             "STATUS", "GENERATED AT", "RUN ID"]
    with st.expander("All discrepancy fields"):
        show(pick(v, dcols))

    st.download_button(
        "Download the discrepancy report",
        reporting.build_excel({"Summary": g, "Details": pick(v, dcols)}),
        file_name=f"Discrepancy_{date.today():%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary")

    if CAN_MANAGE_RECEIVING:
        st.caption("Discrepancies close themselves when a later inventory upload makes "
                   "the line tally. Close one here only when it is settled another way.")
        with st.expander("Manual closure — reason required"):
            ids = st.multiselect("Discrepancy id", list(v["DISC ID"]))
            note = st.text_input("Closure reason")
            if st.button("Record manual closure", disabled=not (ids and note.strip())):
                require_receiving_access()
                full = gsheets.get_df("DISCREPANCY")
                m = full["DISC ID"].isin(ids)
                full.loc[m, "STATUS"] = schema.D_CLOSED
                full.loc[m, "ACTION BY"] = SS["user"] or "unknown"
                full.loc[m, "CLOSED AT"] = now_str()
                full.loc[m, "NOTE"] = note
                gsheets.overwrite("DISCREPANCY", full)
                st.success(f"{len(ids)} closed.")
                st.rerun()


# ═══════════════════════════════════════════════════════════════════
#  ATTACHMENTS  — every image / PDF uploaded against an ASN, in one
#  searchable, downloadable place (Cloudflare R2 behind the scenes)
# ═══════════════════════════════════════════════════════════════════
elif page == "Attachments":
    hero("Attachments",
         "Every photo and PDF uploaded against an ASN — find one by "
         "ASN No, Invoice Number or file name, then download it", "📎")

    if not storage.enabled():
        with st.container(border=True, key="attachments_unavailable"):
            ui.section("Document storage is not connected", "ASN and inventory processing remain available.")
            st.info("Photos, invoices and delivery documents can be linked to ASNs after document storage is connected.")
            st.markdown("**Continue working with your receipts**")
            st.caption("Review expected goods in the register, or compare an inventory report. Ask your administrator to connect document storage before uploading attachments.")
            c1, c2 = st.columns(2)
            for col, destination, label in [(c1, "ASN Register", "Open ASN register"), (c2, "Inventory", "Open inventory")]:
                if destination in PAGES and col.button(label, use_container_width=True):
                    SS["page"] = destination
                    st.rerun()
        st.stop()

    att = gsheets.get_df("ATTACHMENTS")
    summ = gsheets.get_df("ASN_SUMMARY")

    # ── ASNs with no attachment at all — add one right here ──
    att_asns = set(att["ASN NO"].astype(str).map(clean)) if not att.empty else set()
    all_asns = sorted({clean(a) for a in summ["ASN NO"].astype(str) if clean(a)}) \
        if not summ.empty else []
    missing_asns = [a for a in all_asns if a not in att_asns]

    ui.section("ASNs without an attachment",
              f"{len(missing_asns)} ASN(s) have no photo, PDF or Excel file "
              "on file yet" if missing_asns else
              "Every ASN has at least one attachment", 1)
    if missing_asns:
        with st.expander(f"⚠ {len(missing_asns)} ASN(s) missing an attachment "
                         "— add one here", expanded=att.empty):
            mc1, mc2 = st.columns([1, 2])
            with mc1:
                pick_asns = st.multiselect(
                    "ASN No — select one or more", missing_asns,
                    key="missing_asn_pick",
                    help="Pick several ASNs to link them all to the same "
                         "document(s) you upload below.")
                inv_opts = sorted({
                    clean(part)
                    for s in att["INVOICE NUMBER"].astype(str)
                    for part in s.split(",")
                    if clean(part)
                }) if not att.empty else []
                pick_inv_sel = st.multiselect(
                    "Invoice Number(s) — pick existing", inv_opts,
                    key="missing_asn_inv_sel",
                    help="Pick one or more invoices already on file to link to "
                         "this document.") if inv_opts else []
                pick_inv_new = st.text_input(
                    "Add invoice number(s)", key="missing_asn_inv_new",
                    placeholder="e.g. INV-1001, INV-1002",
                    help="Type one or more new invoice numbers separated by "
                         "commas — all of them link to this one document.")
            with mc2:
                pick_files = st.file_uploader(
                    "Photos, scanned invoice, delivery note, packing list, etc.",
                    type=["jpg", "jpeg", "png", "webp", "pdf", "xlsx", "xls", "xlsm"],
                    accept_multiple_files=True, key="missing_asn_files")
            if st.button("Upload attachment(s)", type="primary",
                        disabled=not (pick_files and pick_asns),
                        key="missing_asn_upload"):
                ts, user = now_str(), SS["user"] or "unknown"
                inv_all = list(pick_inv_sel) + \
                    pick_inv_new.replace("\n", ",").split(",")
                inv_joined = ", ".join(dict.fromkeys(
                    clean(x) for x in inv_all if clean(x)))
                up_rows, failed = [], []
                for f in pick_files:
                    b = f.getvalue()
                    ftype = attach_file_type(f.name)
                    try:
                        # Upload the file once, then link it to every ASN picked.
                        key = storage.object_key(pick_asns[0], f.name)
                        if ftype in ("PDF", "EXCEL"):
                            url, _ = storage.upload_compressed(b, key, f.type)
                        else:
                            url = storage.upload(b, key, f.type)
                    except Exception as e:
                        failed.append(f"{f.name}: {e}")
                        continue
                    for asn in pick_asns:
                        up_rows.append({
                            "ATTACH ID": uuid.uuid4().hex[:10].upper(),
                            "ASN NO": asn, "INVOICE NUMBER": inv_joined,
                            "FILE NAME": f.name, "FILE TYPE": ftype, "FILE URL": url,
                            "SIZE KB": round(len(b) / 1024, 1),
                            "UPLOADED AT": ts, "UPLOADED BY": user, "NOTE": "",
                        })
                if up_rows:
                    gsheets.upsert("ATTACHMENTS", up_rows)
                    ui.celebrate(f"{len(up_rows)} attachment link(s) added",
                                f"{len(pick_files)} file(s) × {len(pick_asns)} ASN(s)")
                if failed:
                    st.error("Some files failed to upload:\n\n"
                             + "\n".join(f"- {x}" for x in failed))
                if up_rows:
                    st.rerun()

    if att.empty:
        ui.empty("📎", "No attachments yet",
                 "Pick an ASN above to add the first one.")
        st.stop()

    ui.stats([
        {"value": len(att), "label": "Files"},
        {"value": att["ASN NO"].astype(str).str.strip().nunique(), "label": "Receipts covered", "tone": "info"},
        {"value": fmt_num(att["SIZE KB"].map(to_num).sum() / 1024), "label": "Stored MB"},
    ], cols=3)
    with st.container(border=True, key="attachment_filters"):
        ui.section("Find a file", "Search by ASN No, Invoice Number or file name.", 2)
        q1, q2, q3 = st.columns([2, 1, 1])
        q = q1.text_input("Search", placeholder="e.g. ASN-10234, INV-9981 or photo.jpg",
                          label_visibility="collapsed")
        type_f = q2.selectbox("Type", ["All types", "IMAGE", "PDF", "EXCEL"])
        sort_new = q3.selectbox("Sort", ["Newest first", "Oldest first"])

    view = att.copy()
    if q.strip():
        qn = nkey(q)
        ql = q.strip().lower()
        view = view[
            view["ASN NO"].astype(str).map(nkey).eq(qn)
            | view["INVOICE NUMBER"].astype(str).map(
                lambda s: qn in {nkey(p) for p in str(s).split(",")})
            | view["FILE NAME"].astype(str).str.lower().str.contains(ql, regex=False)
        ]
    if type_f != "All types":
        view = view[view["FILE TYPE"] == type_f]
    view = view.sort_values("UPLOADED AT", ascending=(sort_new == "Oldest first"))

    st.caption(f"{len(view)} of {len(att)} file(s)")

    if view.empty:
        st.info("No attachments match that search.")
    else:
        is_admin = SS["role"] == "admin"
        for _, r in view.head(60).iterrows():
            with st.container(border=True):
                cimg, cinfo, cdl = st.columns([1, 3, 1.1])
                with cimg:
                    if r["FILE TYPE"] == "IMAGE":
                        st.image(r["FILE URL"], width="stretch")
                    else:
                        badge_color = {"PDF": DANGER, "EXCEL": OK}.get(
                            r["FILE TYPE"], MUTED)
                        st.markdown(
                            f"<div style='background:{LINE};border-radius:8px;"
                            f"height:80px;display:flex;align-items:center;"
                            f"justify-content:center;color:{badge_color};"
                            f"font-weight:700;font-size:.75rem'>{r['FILE TYPE']}</div>",
                            unsafe_allow_html=True)
                with cinfo:
                    st.markdown(f"**{ui.esc(r['FILE NAME'])}**")
                    st.caption(
                        f"ASN {r['ASN NO']}"
                        + (f" · Invoice {r['INVOICE NUMBER']}"
                           if clean(r['INVOICE NUMBER']) else "")
                        + f" · {r['SIZE KB']} KB · {r['UPLOADED AT']}"
                        + (f" · by {r['UPLOADED BY']}" if clean(r['UPLOADED BY']) else ""))
                with cdl:
                    attachment_download(cdl, r, "attpage")
                    if is_admin:
                        if st.button("🗑 Delete", key=f"del_att_{r['ATTACH ID']}",
                                    use_container_width=True):
                            try:
                                storage.delete(storage.url_to_key(r["FILE URL"]))
                            except Exception:
                                pass
                            full = gsheets.get_df("ATTACHMENTS")
                            full = full[full["ATTACH ID"] != r["ATTACH ID"]]
                            gsheets.overwrite("ATTACHMENTS", full)
                            st.rerun()
        if len(view) > 60:
            st.caption(f"Showing the first 60 of {len(view)} — narrow your search to see more.")


# ═══════════════════════════════════════════════════════════════════
#  EMAIL
# ═══════════════════════════════════════════════════════════════════
elif page == "Email":
    hero("Discrepancy email", "Prepare and review a draft for your mail client.", "")
    st.caption("Generating a draft does not send email. Save to EMAIL_LOG records a copy in the system.")

    disc = gsheets.get_df("DISCREPANCY")
    summ = gsheets.get_df("ASN_SUMMARY")
    s = gsheets.settings_dict()

    log = gsheets.get_df("EMAIL_LOG")
    if not log.empty:
        with st.expander(f"Previously generated emails ({len(log)})"):
            show(pick(log, ["EMAIL ID", "GENERATED AT", "GENERATED BY", "ASN LIST",
                      "SUBJECT"]))
            pick_id = st.selectbox("Reopen", ["None"] + list(log["EMAIL ID"]))
            if pick_id != "None":
                row = log[log["EMAIL ID"] == pick_id].iloc[0]
                st.code(row["SUBJECT"], language="text")
                st.code(row["BODY MD"], language="markdown")

    if disc.empty:
        ui.empty("✉", "Nothing to report",
                 "No discrepancies are on record, so no email is needed.")
        st.stop()

    compose_col, preview_col = st.columns([1, 1.7], gap="large")
    with compose_col, st.container(border=True, key="email_settings"):
        ui.section("Draft settings", "Choose the findings and recipients for this draft.")
        c1, c2 = st.columns(2)
        runs = ["All runs"] + sorted({r for r in disc["RUN ID"] if r}, reverse=True)
        f_run = c1.selectbox("Reconciliation run", runs)
        only_open = c2.checkbox("Open items only", value=True)

        v = disc.copy()
        if f_run != "All runs":
            v = v[v["RUN ID"] == f_run]
        if only_open:
            v = v[v["STATUS"] == schema.D_OPEN]
            if v.empty:
                st.info("There are no open discrepancies for this selection. "
                        "Clear Open items only to review historical findings.")
        else:
            st.caption("Historical selection: resolved and manually closed findings may be included. "
                       "Review their status before using this draft.")

        asn_opts = sorted({a for a in v["ASN NO"] if a})
        picked = st.multiselect("ASNs", asn_opts, default=asn_opts)
        v = v[v["ASN NO"].isin(picked)]

        c1, c2 = st.columns(2)
        to = c1.text_input("To", s.get("EMAIL_TO", ""))
        cc = c2.text_input("Cc", s.get("EMAIL_CC", ""))

        if st.button("Generate draft", type="primary", icon=":material/draft:", disabled=v.empty):
            sm = summ[summ["ASN NO"].isin(picked)] if not summ.empty else pd.DataFrame()
            subject, md = reporting.discrepancy_email(
                sm, v, company=s.get("COMPANY", "EFL"), site=s.get("SITE", ""),
                client=s.get("CLIENT_CODE", ""), prepared_by=SS["user"] or "",
                to=to, cc=cc, run_id="" if f_run == "All runs" else f_run,
                inventory_note=SS.get("inv_note", ""))
            SS["email"] = {"subject": subject, "md": md, "asns": picked,
                           "to": to, "cc": cc}

    with preview_col, st.container(border=True, key="email_preview"):
        E = SS.get("email")
        if not E:
            ui.section("Email preview", "Generate a draft to review the subject and message here.")
            st.info("No draft selected. Generating a draft does not send email.")
        if E:
            ui.section("Email preview", "Review this draft before copying it into your mail client.")
            st.caption("Draft ASNs: " + ", ".join(str(a) for a in E.get("asns", [])))
            st.caption(f"To: {E.get('to') or 'Not specified'} · Cc: {E.get('cc') or 'Not specified'}")
            st.caption("This preview is the last generated draft. Generate again after changing filters or recipients.")
            st.markdown("##### Subject")
            st.code(E["subject"], language="text")
            st.markdown("##### Body")
            rendered, source = st.tabs(["Email preview", "Copy Markdown"])
            with rendered:
                with st.container(border=True):
                    st.markdown(E["md"])
            with source:
                st.code(E["md"], language="markdown")

            c1, c2 = st.columns(2)
            c1.download_button("Download as .md", E["md"].encode("utf-8"),
                               file_name=f"discrepancy_email_{date.today():%Y%m%d}.md",
                               mime="text/markdown")
            if c2.button("Save to EMAIL_LOG"):
                gsheets.append_rows("EMAIL_LOG", [[
                    uuid.uuid4().hex[:10].upper(), now_str(), SS["user"] or "unknown",
                    ", ".join(E["asns"][:20]), E["subject"], E.get("to", ""),
                    E.get("cc", ""), E["md"][:45000]]])
                st.success("Saved.")


# ═══════════════════════════════════════════════════════════════════
#  AX GRN
# ═══════════════════════════════════════════════════════════════════
elif page == "AX GRN":
    hero("AX Posting",
         "Review the posting queue and record completed AX receipts.", "")

    # ── attachments — quick pointer to the dedicated page ──
    if storage.enabled():
        att_all = gsheets.get_df("ATTACHMENTS")
        n_att = len(att_all)
        st.caption(f"📎 Looking for a photo or scanned document? "
                   f"{n_att} file(s) are on the **Attachments** page "
                   "(Review group) — searchable by ASN No or Invoice Number.")

    ax = gsheets.get_df("AX_GRN")
    if ax.empty:
        ui.empty("✓", "The AX queue is empty",
                 "ASNs arrive here automatically once every line tallies "
                 "against the Korber inventory.")
        st.stop()

    pend = ax[ax["AX GRN"] != schema.AX_DONE]
    done = ax[ax["AX GRN"] == schema.AX_DONE]

    ui.stats([
        {"value": len(pend), "label": "Awaiting AX posting", "tone": "info"},
        {"value": len(done), "label": "AX postings recorded", "tone": "ok"},
        {"value": int(pd.to_numeric(pend["TOTAL LINES"], errors="coerce").fillna(0).sum()), "label": "Lines pending"},
    ], cols=3)
    queue_col, posting_col = st.columns([1.3, 1], gap="large")
    if pend.empty:
        st.success("Nothing pending.")
    else:
        with queue_col:
            remarks = pipeline.pending_remarks()
            att_all = gsheets.get_df("ATTACHMENTS") if storage.enabled() else pd.DataFrame()
            att_counts = ({} if att_all.empty else
                          att_all.groupby(att_all["ASN NO"].astype(str).map(clean))
                                 .size().to_dict())
            view = pend.copy()
            view["HOLD REASON"] = view["ASN NO"].astype(str).map(
                lambda a_: remarks.get(clean(a_), ""))
            if storage.enabled():
                view["📎 FILES"] = view["ASN NO"].astype(str).map(
                    lambda a_: att_counts.get(clean(a_), 0))
            cols = ["ASN NO", "CLIENT CODE", "KORBER GRN NO",
                    "KORBER GRN DATE", "TOTAL LINES", "TOTAL QTY",
                    "OVERRIDE", "HOLD REASON", "OVERRIDE REASON", "REMARK",
                    "PUSHED AT", "PUSHED BY"]
            if storage.enabled():
                cols.insert(1, "📎 FILES")
            with st.container(border=True, key="ax_queue_panel"):
                ui.section("Posting queue", "Select a receipt to prepare its completion record.")
                search_col, route_col = st.columns([1.4, 1])
                queue_query = search_col.text_input("Search ASN or Korber reference", key="ax_queue_search")
                route = route_col.selectbox("Posting route", ["All receipts", "Matched receipt", "Approved variance"], key="ax_queue_route")
                view["Posting route"] = view.get("OVERRIDE", pd.Series("", index=view.index)).map(
                    lambda value: "Approved variance" if clean(value).upper() == "Y" else "Matched receipt")
                filtered = view.copy()
                if queue_query.strip():
                    q = queue_query.strip()
                    filtered = filtered.loc[
                        filtered["ASN NO"].astype(str).str.contains(q, case=False, regex=False)
                        | filtered["KORBER GRN NO"].astype(str).str.contains(q, case=False, regex=False)]
                if route != "All receipts":
                    filtered = filtered.loc[filtered["Posting route"].eq(route)]
                st.caption(f"{len(filtered)} receipt(s) in view · {len(pend)} awaiting AX posting")
                if filtered.empty:
                    st.info("No receipts match these filters.")
                for idx, receipt in filtered.head(12).iterrows():
                    with st.container(border=True, key=f"ax_queue_receipt_{idx}"):
                        identity, action_col = st.columns([1.7, 1])
                        identity.markdown(
                            f'<div class="queue-identity"><strong>{ui.esc(receipt["ASN NO"])}</strong>'
                            f'<span>Korber {ui.esc(receipt["KORBER GRN NO"])} · {ui.esc(receipt["TOTAL LINES"])} lines</span></div>',
                            unsafe_allow_html=True)
                        identity.markdown(ui.badge(receipt["Posting route"], "warn" if receipt["Posting route"] == "Approved variance" else "info"), unsafe_allow_html=True)
                        if action_col.button("Select receipt", key=f"ax_select_{idx}", icon=":material/arrow_forward:", use_container_width=True):
                            SS["ax_posting_asns"] = [str(receipt["ASN NO"])]
                            SS["ax_completion_confirm"] = False
                            st.rerun()
                if len(filtered) > 12:
                    st.caption("Showing 12 receipts. Narrow the filters or choose ASNs in the completion form.")
            with st.expander("Queue references, remarks and attachments"):
                show(pick(view, cols))

            if pipeline.pending_enabled():
                with st.expander("🚩 Flag an AX System issue", expanded=False):
                    st.caption(
                        "For an ASN stuck here because of a problem on the AX "
                        "side (interface error, master data, approval, etc.) "
                        "rather than a data issue. It shows up as the Hold "
                        "Reason above, and clears itself the moment you mark "
                        "that ASN's AX GRN done below — no separate step needed.")
                    ax_reasons = schema.PENDING_REASONS[schema.STAGE_AX]
                    fc1, fc2 = st.columns([1.3, 2])
                    flag_asns = fc1.multiselect(
                        "ASN No", list(pend["ASN NO"].astype(str)), key="ax_flag_asns")
                    flag_reason = fc1.selectbox(
                        "Reason", ax_reasons,
                        index=ax_reasons.index("Interface error"), key="ax_flag_reason")
                    flag_remark = fc2.text_area(
                        "Remark", height=80, key="ax_flag_remark",
                        placeholder="What's wrong on the AX side, and who's fixing it")
                    if st.button("Flag selected ASN(s)", disabled=not flag_asns,
                                key="ax_flag_btn"):
                        for a in flag_asns:
                            pipeline.raise_pending(
                                a, schema.STAGE_AX, flag_reason, flag_remark,
                                "High", SS["user"] or "unknown")
                        st.success(f"{len(flag_asns)} ASN(s) flagged with an AX "
                                  "System issue.")
                        st.rerun()

        with posting_col, st.container(border=True, key="ax_posting_panel"):
            ui.section("Record completed AX posting",
                       "Use the actual reference after posting has been completed in AX.")
            eligible_asns = list(pend["ASN NO"].astype(str))
            if "ax_posting_asns" in SS:
                SS["ax_posting_asns"] = [a for a in SS["ax_posting_asns"] if a in eligible_asns]
            sel = st.multiselect(
                "ASNs", eligible_asns, key="ax_posting_asns",
                on_change=lambda: SS.__setitem__("ax_completion_confirm", False),
            )
            if sel:
                selected_receipts = view.loc[view["ASN NO"].astype(str).isin(sel)]
                st.caption(f"{len(sel)} receipt(s) selected · "
                           f"{int(selected_receipts['TOTAL LINES'].map(to_num).sum())} lines")
                for _, receipt in selected_receipts.iterrows():
                    st.markdown(f"**{ui.esc(receipt['ASN NO'])}**")
                    st.caption(f"Korber reference: {receipt['KORBER GRN NO']} · {receipt['KORBER GRN DATE']}")
                    if clean(receipt.get("OVERRIDE")).upper() == "Y":
                        st.warning(f"Approved variance: {clean(receipt.get('OVERRIDE REASON'))}")
                    if clean(receipt.get("HOLD REASON")):
                        st.caption(f"Hold: {clean(receipt['HOLD REASON'])}")
            else:
                st.info("Select a receipt from the queue or choose ASNs above to prepare a completion record.")
            c2, c3 = st.columns(2)
            ax_no = c2.text_input("AX GRN reference *", "", placeholder="Actual AX reference")
            ax_dt = c3.date_input("Posting date", value=date.today())
            st.info("This records a completed AX posting. It does not post to AX automatically.")
            ax_confirm = st.checkbox("I confirm the selected ASNs have been posted in AX.",
                                     key="ax_completion_confirm")
            st.caption(f"Recorded by: {SS['user'] or 'Select an operator in the sidebar'}")

            # ── the invoice attachment(s) for whichever ASN(s) are picked
            #    above, right where the AX GRN is actually being updated ──
            if sel and storage.enabled():
                sel_set = {clean(s) for s in sel}
                hit = (att_all[att_all["ASN NO"].astype(str).map(clean).isin(sel_set)]
                      if not att_all.empty else att_all)
                with st.expander(
                    f"📎 {len(hit)} attachment(s) for the selected ASN(s)",
                    expanded=bool(len(hit))):
                    if hit.empty:
                        st.caption("No photos, PDFs or Excel files on file for "
                                   "these ASN(s) — see the Attachments page to upload one.")
                    else:
                        for _, r in hit.iterrows():
                            ca, cb, cc = st.columns([2.6, 1, 1])
                            ca.markdown(
                                f"**{ui.esc(r['FILE NAME'])}**  \n"
                                f"<span style='color:{MUTED};font-size:.78rem'>"
                                f"ASN {ui.esc(r['ASN NO'])}"
                                + (f" · Invoice {ui.esc(r['INVOICE NUMBER'])}"
                                   if clean(r['INVOICE NUMBER']) else "")
                                + f" · {ui.esc(r['SIZE KB'])} KB</span>",
                                unsafe_allow_html=True)
                            cb.markdown(ui.badge(r["FILE TYPE"], "info"),
                                       unsafe_allow_html=True)
                            attachment_download(cc, r, "ax_att_dl")

            if st.button("Record AX completion", type="primary",
                         disabled=not (sel and ax_no.strip() and ax_confirm and SS["user"])):
                # Validate current Korber state before completing AX.
                latest_summary = gsheets.get_df("ASN_SUMMARY")
                blocked_asns = []

                for selected_asn in sel:
                    current = latest_summary[
                        latest_summary["ASN NO"].astype(str) == str(selected_asn)
                    ]
                    queued = ax[
                        ax["ASN NO"].astype(str) == str(selected_asn)
                    ]

                    korber_done = (
                        not current.empty
                        and clean(current.iloc[0].get("KORBER GRN")) == schema.K_DONE
                    )

                    approved_override = (
                        not queued.empty
                        and clean(queued.iloc[0].get("OVERRIDE")).upper() == "Y"
                        and bool(clean(queued.iloc[0].get("OVERRIDE REASON")))
                        and bool(clean(queued.iloc[0].get("REMARK")))
                    )

                    if not korber_done and not approved_override:
                        blocked_asns.append(str(selected_asn))

                if blocked_asns:
                    st.error(
                        "AX completion blocked. Resolve the Korber discrepancy "
                        "or record an approved override first: "
                        + ", ".join(blocked_asns)
                    )
                    st.stop()
                ts, user = now_str(), SS["user"] or "unknown"
                m = ax["ASN NO"].astype(str).isin(sel)
                ax.loc[m, "AX GRN"] = schema.AX_DONE
                ax.loc[m, "AX GRN NO"] = ax_no
                ax.loc[m, "AX GRN DATE"] = str(ax_dt)
                ax.loc[m, "AX GRN BY"] = user
                ax.loc[m, "OVERALL"] = schema.S_COMPLETE
                gsheets.overwrite("AX_GRN", ax)

                summ = gsheets.get_df("ASN_SUMMARY")
                ms = summ["ASN NO"].astype(str).isin(sel)
                summ.loc[ms, "AX GRN"] = schema.AX_DONE
                summ.loc[ms, "AX GRN NO"] = ax_no
                summ.loc[ms, "AX GRN DATE"] = str(ax_dt)
                summ.loc[ms, "AX GRN BY"] = user
                summ.loc[ms, "OVERALL"] = schema.S_COMPLETE
                summ.loc[ms, "STATUS"] = schema.S_COMPLETE
                gsheets.overwrite("ASN_SUMMARY", summ)

                det = gsheets.get_df("ASN_DETAIL")
                md = det["ASN NO"].astype(str).isin(sel)
                det.loc[md, "AX GRN"] = schema.AX_DONE
                det.loc[md, "REMARK"] = f"AX GRN done {ts}"
                gsheets.overwrite("ASN_DETAIL", det)

                pipeline.clear_stage(sel, schema.STAGE_AX, user)

                st.success(f"{len(sel)} ASN(s) are now fully complete.")
                ui.celebrate(f"{len(sel)} ASN(s) completed", "Fully reconciled and posted to AX")
                st.rerun()

    with st.expander("Post with an approved variance — reason and remark required"):
        ui.section("Send to AX despite a discrepancy",
                   "For ASNs that still carry a discrepancy but have to be posted. "
                   "The override, the reason and your remark are all recorded.")

        if not pipeline.pending_enabled():
            ui.note("This needs the PENDING sheet from the latest schema.py. "
                    "Upload every .py file from the package and restart.",
                    "Not available in this build", "warn")
            blocked = []
            summ_all = pd.DataFrame()
        else:
            summ_all = gsheets.get_df("ASN_SUMMARY")
        already = set(ax["ASN NO"].astype(str)) if not ax.empty else set()
        if not summ_all.empty:
            m = ((summ_all["OVERALL"] != schema.S_COMPLETE)
                 & (~summ_all["ASN NO"].astype(str).isin(already)))
            blocked = sorted({clean(a) for a in summ_all.loc[m, "ASN NO"] if clean(a)})

        if not blocked:
            st.caption("No additional receipts are eligible for a variance override.")
        else:
            disc_all = gsheets.get_df("DISCREPANCY")
            open_counts = {}
            if not disc_all.empty:
                o = disc_all[disc_all["STATUS"].astype(str).str.upper() == schema.D_OPEN]
                open_counts = o.groupby(o["ASN NO"].astype(str)).size().to_dict()

            with st.expander(f"🔁 Re-check first ({len(blocked)} blocked) — "
                             "no override needed if it now tallies", expanded=True):
                st.caption(
                    "Re-runs reconciliation against the current Körber inventory. "
                    "Whatever now matches is pushed to AX GRN on its own, with no "
                    "override recorded. Only what's still short needs the form below.")
                recheck_sel = st.multiselect(
                    "ASNs to re-check", blocked, key="ax_recheck_asns",
                    format_func=lambda a: (f"{a} — {open_counts.get(a, 0)} open "
                                           f"discrepancy line(s)"))
                if st.button("Re-check selected ASN(s)", key="ax_recheck_btn",
                            disabled=not recheck_sel):
                    with st.spinner("Reconciling..."):
                        moved, still_held = recheck_and_promote(
                            recheck_sel, SS["user"] or "unknown")
                    if moved:
                        ui.celebrate(f"{len(moved)} ASN(s) moved to AX GRN",
                                    ", ".join(moved))
                    if still_held:
                        st.warning(f"**{len(still_held)} ASN(s) still blocked** — "
                                  "use the form below to send with an override, "
                                  "or resolve the discrepancy first.")
                    if moved or still_held:
                        st.rerun()

            with st.form("override_push"):
                sel_o = st.multiselect(
                    "ASNs to send", blocked, key="ov_asns",
                    format_func=lambda a: (f"{a} — {open_counts.get(a, 0)} open "
                                           f"discrepancy line(s)"))
                c1, c2 = st.columns([1, 2])
                o_reason = c1.selectbox("Reason",
                                        schema.PENDING_REASONS[schema.STAGE_AX],
                                        key="ov_reason")
                o_remark = c2.text_area(
                    "Remark (required)", height=80, key="ov_remark",
                    placeholder="Why this is being posted with the variance, and "
                                "who approved it")
                ack = st.checkbox("I confirm this ASN may be posted with its "
                                  "discrepancy outstanding.", key="ov_ack")
                submit_override = st.form_submit_button("Send to AX GRN Pending", type="primary")

            if submit_override:
                if not sel_o:
                    st.error("Pick at least one ASN.")
                elif not o_remark.strip():
                    st.error("A remark is required for an override.")
                elif not ack:
                    st.error("Tick the confirmation first.")
                else:
                    res = pipeline.push_to_ax(sel_o, SS["user"] or "unknown",
                                              o_reason, o_remark.strip(), True)
                    st.success(f"{res['pushed']} ASN(s) sent to AX GRN Pending with "
                               f"an override, and added to the pending list.")
                    st.rerun()

    ui.section("Fully complete")
    completed_columns = [c for c in ["ASN NO", "AX GRN NO", "AX GRN DATE", "TOTAL LINES"]
                         if c in done.columns]
    show(done[completed_columns])
    with st.expander("Completed receipt details"):
        show(done)

    c1, c2 = st.columns(2)
    c1.download_button(
        "Download the AX queue",
        reporting.build_excel({"Pending": pend, "Completed": done}),
        file_name=f"AX_GRN_{date.today():%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch")
    c2.download_button(
        "Download the finalize report", finalize_bytes(),
        file_name=f"Finalize_Summary_{date.today():%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch")


# ═══════════════════════════════════════════════════════════════════
#  DASHBOARD
# ═══════════════════════════════════════════════════════════════════
elif page == "Dashboard":
    summ = gsheets.get_df("ASN_SUMMARY")
    log = gsheets.get_df("RECON_LOG")

    last = clean(log["RUN AT"].iloc[-1]) if not log.empty else "not yet run"
    heading, actions = st.columns([1.5, 1])
    with heading:
        hero("Receiving overview", "Track every ASN from upload to AX completion.", "")
    with actions:
        quick_actions = st.columns(2)
    for col, destination, label in [
        (quick_actions[0], "ASN Upload", "Upload ASN"),
        (quick_actions[1], "Inventory", "Upload inventory"),
    ]:
        if destination in PAGES and col.button(label, use_container_width=True,
                                               type="primary" if destination == "ASN Upload" else "secondary",
                                               icon=":material/upload:"):
            SS["page"] = destination
            st.rerun()
    st.caption(f"Last comparison: {last}")

    if summ.empty:
        ui.empty("◧", "Nothing to show yet",
                 "Upload an ASN document, then upload the Korber inventory. "
                 "Reconciliation runs on its own from there.")
        st.stop()

    holds = pipeline.open_pending()

    complete_mask = summ["OVERALL"].eq(schema.S_COMPLETE)
    waiting_mask = (~complete_mask) & summ["STATUS"].eq(schema.S_AWAITING_INVENTORY)
    ready_mask = (~complete_mask) & summ["KORBER GRN"].eq(schema.K_DONE)
    attention_mask = ~(complete_mask | waiting_mask | ready_mask)
    queue_col, detail_col = st.columns([2.1, 1], gap="large")
    with queue_col:
        ui.stats([
            {"value": int(waiting_mask.sum()), "label": "Awaiting inventory",
             "note": "Waiting for related inventory", "tone": "muted"},
            {"value": int(attention_mask.sum()), "label": "Needs attention",
             "note": "Review incomplete or differing lines", "tone": "warn"},
            {"value": int(ready_mask.sum()), "label": "Ready for AX",
             "note": "Inventory matched; AX posting pending", "tone": "info"},
            {"value": int(complete_mask.sum()), "label": "Fully complete",
             "note": "Korber and AX complete", "tone": "ok"},
        ], cols=4)

        with st.container(border=True, key="overview_queue"):
            ui.section("ASN work queue", "Find a receipt and review its next action.")
            filters = st.columns([1, 1.4])
            queue_filter = filters[0].selectbox("Receipt status", [
                "All", "Awaiting inventory", "Needs attention", "Ready for AX", "Fully complete"
            ], key="overview_status")
            query = filters[1].text_input("Search ASN or supplier", key="overview_search").strip()
            masks = {"All": summ.index.to_series().notna(),
                     "Awaiting inventory": waiting_mask, "Needs attention": attention_mask,
                     "Ready for AX": ready_mask, "Fully complete": complete_mask}
            need = summ.loc[masks[queue_filter]].copy()
            if query:
                searchable = need.reindex(columns=["ASN NO", "SUPPLIER DESC", "VENDOR CODE"]).fillna("")
                need = need.loc[searchable.astype(str).apply(
                    lambda column: column.str.contains(query, case=False, regex=False)
                ).any(axis=1)]
            if need.empty:
                st.info("No ASNs match these filters.")
            else:
                compact = pd.DataFrame(index=need.index)
                compact["ASN"] = need["ASN NO"]
                compact["Supplier"] = need["VENDOR CODE"]
                compact["Matched"] = need["MATCHED LINES"].map(
                    lambda value: str(int(to_num(value)))
                ) + " / " + need["TOTAL LINES"].map(lambda value: str(int(to_num(value))))
                compact["Receipt status"] = need.apply(
                    lambda row: (
                        "Fully complete" if row["OVERALL"] == schema.S_COMPLETE else
                        "Awaiting inventory" if row["STATUS"] == schema.S_AWAITING_INVENTORY else
                        "Ready for AX" if row["KORBER GRN"] == schema.K_DONE else
                        "Needs attention"
                    ), axis=1,
                )
                page_size = 8
                page_count = max(1, (len(compact) + page_size - 1) // page_size)
                queue_page = st.selectbox("Queue page", range(1, page_count + 1),
                                          key="overview_queue_page") if page_count > 1 else 1
                st.caption(f"{len(compact)} receipts · select an ASN to view its timeline")
                for idx, receipt in compact.iloc[(queue_page - 1) * page_size:queue_page * page_size].iterrows():
                    status = receipt["Receipt status"]
                    tone = {"Fully complete": "ok", "Ready for AX": "info",
                            "Needs attention": "warn"}.get(status, "muted")
                    with st.container(key=f"overview_receipt_{idx}"):
                        identity, progress, action_col = st.columns([1.5, 1, 1.1], gap="small")
                        identity.markdown(
                            f'<div class="queue-identity"><strong>{ui.esc(receipt["ASN"])}</strong>'
                            f'<span>{ui.esc(receipt["Supplier"] or "Supplier not recorded")}</span></div>',
                            unsafe_allow_html=True)
                        progress.markdown(
                            ui.badge(status, tone) + f'<div class="queue-match">{ui.esc(receipt["Matched"])} lines matched</div>',
                            unsafe_allow_html=True)
                        if action_col.button("View timeline", key=f"queue_view_{idx}",
                                             icon=":material/arrow_forward:", use_container_width=True):
                            SS["overview_asn"] = str(receipt["ASN"])
                            st.rerun()
                        destination, action = {
                            "Fully complete": ("ASN Register", "View receipt"),
                            "Ready for AX": ("AX GRN", "Open AX queue"),
                            "Awaiting inventory": ("Inventory", "Upload inventory"),
                            "Needs attention": ("Discrepancies", "Review issues"),
                        }[status]
                        if destination in PAGES and action_col.button(
                            action, key=f"queue_action_{idx}", use_container_width=True,
                        ):
                            SS["page"] = destination
                            st.rerun()
    with detail_col:
        if not need.empty:
            selected_asn = st.selectbox("View ASN details", need["ASN NO"].astype(str).tolist(),
                                        key="overview_asn")
            selected = need.loc[need["ASN NO"].astype(str).eq(selected_asn)].iloc[0]
            with st.container(border=True, key="overview_details"):
                st.markdown(f"**{ui.esc(selected_asn)}**")
                ui.receipt_details(selected, vertical=True)
                st.caption(f"Korber: {selected['KORBER GRN']} · AX: {selected['AX GRN']}"
                           f" · Overall: {selected['OVERALL']}")
                if selected["OVERALL"] == schema.S_COMPLETE:
                    destination, action = "ASN Register", "View completed receipt"
                elif selected["STATUS"] == schema.S_AWAITING_INVENTORY:
                    destination, action = "Inventory", "Upload related inventory"
                elif selected["KORBER GRN"] == schema.K_DONE:
                    destination, action = "AX GRN", "Open AX posting queue"
                else:
                    destination, action = "Discrepancies", "Review discrepancies"
                if destination in PAGES and st.button(action, key="overview_next", type="primary"):
                    SS["page"] = destination
                    st.rerun()
    if not holds.empty:
        st.caption(f"⚠ {len(holds)} open hold(s) in the pending register — "
                   "see the Pending List page.")
    ax_all = gsheets.get_df("AX_GRN")
    overridden = (ax_all[(ax_all["OVERRIDE"] == "Y") & (ax_all["AX GRN"] != schema.AX_DONE)]
                 if not ax_all.empty and "OVERRIDE" in ax_all.columns else pd.DataFrame())
    if not overridden.empty:
        st.caption(f"⚠ {len(overridden)} ASN(s) sent to AX GRN with an "
                   "outstanding discrepancy (override) — see the AX GRN page.")

    # ── report export — a utility, tucked away so it doesn't compete
    #    with the numbers above for attention ──
    with st.expander("📥 Export a summary report", expanded=False):
        c1, c2, c3, c4 = st.columns([1.4, 1.4, 1, 1.6])
        start_date = c1.date_input("From", value=date.today().replace(day=1),
                                   key="report_start_date")
        end_date = c2.date_input("To", value=date.today(),
                                 key="report_end_date")
        c3.write("")
        c3.write("")
        if c3.button("Reset", key="reset_dates", use_container_width=True):
            st.session_state.report_start_date = date.today().replace(day=1)
            st.session_state.report_end_date = date.today()
            st.rerun()
        c4.write("")
        c4.write("")
        if start_date <= end_date:
            c4.download_button(
                "Download report", finalize_bytes(start_date, end_date),
                file_name=f"Finalize_Summary_{start_date:%Y%m%d}_{end_date:%Y%m%d}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary", use_container_width=True)
        else:
            c4.error("From date is after To date")


# ═══════════════════════════════════════════════════════════════════
#  DATA MANAGER
# ═══════════════════════════════════════════════════════════════════
elif page == "Data Manager":
    hero("Data Manager", "Edit any sheet directly (admin only)", "▦")

    if SS["role"] != "admin":
        with st.container(border=True):
            ui.section("Administrator access required", "Use Admin Access in the sidebar to open these tools.")
            st.info("Your receiving workspace remains available from the main navigation.")
        st.stop()

    with st.container(border=True, key="data_manager_source"):
        ui.section("Select a data source", "Inspect stored records before enabling direct editing.")
        key = st.selectbox("Sheet", list(schema.SHEETS), key="data_manager_sheet")
        df = gsheets.get_df(key)
        ui.stats([
            {"value": len(df), "label": "Stored rows"},
            {"value": len(schema.SHEETS[key]["headers"]), "label": "Columns", "tone": "info"},
        ], cols=2)
        st.download_button(f"Download {key}",
                           reporting.build_excel({key[:31]: df}),
                           file_name=f"{key}_{date.today():%Y%m%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:")

    with st.container(border=True, key="data_manager_editor"):
        ui.section("Records", "Preview the selected sheet or enable direct editing.")
        editing = st.checkbox("Enable direct editing", key=f"enable_edit_{key}")
        if editing:
            st.caption("Saving replaces the entire selected sheet with the editor contents. Download a copy above before making changes.")
            ed = st.data_editor(df, num_rows="dynamic", width="stretch",
                               height=520, key=f"ed_{key}")
            if st.button("Save sheet changes", type="primary", key="data_manager_save"):
                gsheets.overwrite(key, ed)
                st.success("Saved.")
                st.rerun()
        else:
            show(df, height=420, empty_msg="This sheet has no stored rows.")
            st.caption("Preview mode · editing is disabled.")



# ═══════════════════════════════════════════════════════════════════
#  MAINTENANCE
# ═══════════════════════════════════════════════════════════════════
elif page == "Maintenance":
    hero("Maintenance", "Delete an ASN · clear a sheet · reset the database", "⚑")

    if SS["role"] != "admin":
        with st.container(border=True):
            ui.section("Administrator access required", "Use Admin Access in the sidebar to open these tools.")
            st.info("Your receiving workspace remains available from the main navigation.")
        st.stop()

    ASN_SHEETS = {"ASN_SUMMARY": "ASN NO", "ASN_DETAIL": "ASN NO",
                  "DISCREPANCY": "ASN NO", "AX_GRN": "ASN NO",
                  "ATTACHMENTS": "ASN NO"}

    t1, t2, t3 = st.tabs(["Delete an ASN", "Clear a sheet", "Reset the database"])

    with t1, st.container(border=True, key="maintenance_t1"):
        ui.section("Remove selected receipts", "Choose ASNs, review affected rows and download a backup before confirming.")
        st.caption("Removes the summary, line details, discrepancies, AX GRN entry "
                   "for the selected ASNs. This cannot be undone.")

        summ = gsheets.get_df("ASN_SUMMARY")
        det = gsheets.get_df("ASN_DETAIL")
        opts = sorted({clean(a) for a in summ["ASN NO"] if clean(a)}) \
            if not summ.empty else []
        if not opts and not det.empty:
            opts = sorted({clean(a) for a in det["ASN NO"] if clean(a)})

        if not opts:
            st.info("No ASN records.")
        else:
            sel = st.multiselect("ASNs to delete", opts, key="del_asn")
            if sel:
                counts = {}
                for k, col in ASN_SHEETS.items():
                    d = gsheets.get_df(k)
                    counts[k] = 0 if d.empty or col not in d.columns else int(
                        d[col].astype(str).str.strip().isin(sel).sum())

                st.markdown("###### What will be removed")
                show(pd.DataFrame([{"Sheet": k, "Rows": v} for k, v in counts.items()]))

                prev = det[det["ASN NO"].astype(str).isin(sel)] \
                    if not det.empty else pd.DataFrame()
                with st.expander(f"Lines to be deleted ({len(prev)})"):
                    show(pick(prev, ["ASN NO", "ASN LINE", "HU ID",
                                     "ITEM NUMBER", "QTY", "MATCH STATUS",
                                     "KORBER GRN", "AX GRN"])
                         if not prev.empty else prev)

                st.download_button(
                    "Back these up first",
                    reporting.build_excel({
                        "Summary": summ[summ["ASN NO"].astype(str).isin(sel)],
                        "Details": prev}),
                    file_name=f"ASN_backup_{date.today():%Y%m%d}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

                typed = st.text_input("Type DELETE to confirm", key="del_confirm")

                if st.button("Delete", type="primary",
                             disabled=typed.strip().upper() != "DELETE"):
                    with st.spinner("Deleting..."):
                        if storage.enabled():
                            att = gsheets.get_df("ATTACHMENTS")
                            if not att.empty:
                                gone = att[att["ASN NO"].astype(str).isin(sel)]
                                for u in gone["FILE URL"]:
                                    try:
                                        storage.delete(storage.url_to_key(u))
                                    except Exception:
                                        pass
                        res = {k: gsheets.delete_where(k, col, sel)
                               for k, col in ASN_SHEETS.items()}
                    st.success("Deleted — " +
                               ", ".join(f"{k}: {v}" for k, v in res.items()))
                    st.rerun()

    with t2, st.container(border=True, key="maintenance_t2"):
        ui.section("Clear one sheet", "Review the selected sheet and its backup before clearing data rows.")
        st.caption("Removes every data row and keeps the header. The sheet itself "
                   "stays in place.")
        show(gsheets.sheet_status())

        k = st.selectbox("Sheet", list(schema.SHEETS), key="clr_sheet")
        cur = gsheets.get_df(k)
        st.caption(f"{len(cur)} rows at the moment.")

        st.download_button(
            f"Back up {k}", reporting.build_excel({k[:31]: cur}),
            file_name=f"{k}_backup_{date.today():%Y%m%d}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        typed2 = st.text_input(f"Type {k} to confirm", key="clr_confirm")
        if st.button("Clear", disabled=typed2.strip() != k, type="primary"):
            n = gsheets.clear_sheet(k)
            st.success(f"{k} — {n} rows cleared.")
            st.rerun()

    with t3, st.container(border=True, key="maintenance_t3"):
        ui.section("Database reset", "Review the scope and backup before confirming the reset.")
        st.error("This removes every record in the selected sheets and cannot be "
                 "undone. Take a backup first.")

        DATA_SHEETS = ["ASN_SUMMARY", "ASN_DETAIL", "INVENTORY", "DISCREPANCY",
                       "AX_GRN", "PENDING", "ATTACHMENTS", "RECON_LOG",
                       "EMAIL_LOG"]
        MASTERS = ["USER-M", "SETTINGS"]

        scope = st.radio(
            "Scope",
            ["Transaction data only — keeps users and settings",
             "Choose the sheets myself",
             "Everything, including users and settings"],
            key="reset_scope")

        if scope.startswith("Transaction"):
            targets = DATA_SHEETS
        elif scope.startswith("Everything"):
            targets = DATA_SHEETS + MASTERS
        else:
            targets = st.multiselect("Sheets", list(schema.SHEETS),
                                     default=DATA_SHEETS, key="reset_pick")

        rows_now = {}
        for k in targets:
            try:
                rows_now[k] = len(gsheets.get_df(k))
            except Exception:
                rows_now[k] = 0
        st.markdown(f"**{len(targets)} sheet(s) · {sum(rows_now.values())} rows** "
                    f"will be removed")
        show(pd.DataFrame([{"Sheet": k, "Rows": v} for k, v in rows_now.items()]))

        if st.button("Build a backup file", key="mk_backup"):
            SS["backup"] = reporting.build_excel(
                {k[:31]: gsheets.get_df(k) for k in targets})
        if SS.get("backup"):
            st.download_button(
                "Download the backup", SS["backup"],
                file_name=f"FULL_BACKUP_{datetime.now():%Y%m%d_%H%M}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        c1, c2 = st.columns(2)
        pin2 = c1.text_input("Admin PIN again", type="password", key="reset_pin")
        typed3 = c2.text_input("Type RESET to confirm", key="reset_confirm")
        ack = st.checkbox("I understand this data cannot be recovered.",
                          key="reset_ack")

        good_pin = pin2 == str(gsheets.settings_dict().get("ADMIN_PIN", "1234"))
        ready = bool(targets) and good_pin and typed3.strip().upper() == "RESET" and ack
        if pin2 and not good_pin:
            st.warning("Wrong PIN.")

        if st.button("Reset the database", type="primary", disabled=not ready):
            with st.spinner("Resetting..."):
                res = gsheets.reset_database(targets)
                if "SETTINGS" in targets or "USER-M" in targets:
                    gsheets.ensure_all()
            st.success("Reset — " + ", ".join(f"{k}: {v}" for k, v in res.items()))
            SS["auto"] = SS["recon"] = SS["email"] = None
            SS["parsed_asn"] = {}
            SS["inv_df"] = None
            SS["backup"] = None
            st.rerun()


# ───────────────────────────── footer ─────────────────────────────
st.markdown(
    f"<div style='text-align:center;color:{MUTED};font-size:.73rem;"
    f"margin-top:2.4rem;padding-top:1rem;border-top:1px solid {LINE}'>"
    "ASN / GRN Control System · Korber One and AX · EFL Warehouse Operations"
    "</div>", unsafe_allow_html=True)
