"""
ui.py
=====
The presentation layer: one stylesheet plus a set of small HTML component
helpers. Keeping it here means app.py stays about behaviour, and every
page gets the same cards, badges, headers and empty states.

Everything renders through st.markdown(..., unsafe_allow_html=True).
Native Streamlit widgets are styled by the same stylesheet, so buttons,
inputs, tabs and tables match the custom blocks.
"""
from __future__ import annotations

import html

import streamlit as st

import assets

# ───────────────────────────── tokens (dark theme) ─────────────────────────────
# Every colour the app uses lives here. app.py imports these same names for
# the top nav bar and popovers, so nothing is ever hardcoded twice with a
# chance of drifting out of sync.
INK = "#eef2f7"        # primary text - near white
INK_2 = "#c7d2dd"       # secondary text
MUTED = "#93a1af"       # muted labels
FAINT = "#91a3b6"       # secondary labels remain readable on dark surfaces
LINE = "#2a3644"        # card / control borders
LINE_2 = "#202a37"      # subtle dividers

BG = "#0b1220"          # page background
SURFACE = "#131b28"     # card background
SURFACE_2 = "#1a2331"   # hover / raised surface

ACCENT = "#14b8a6"
ACCENT_2 = "#0d9488"
OK = "#34d399"
WARN = "#f59e0b"
DANGER = "#f87171"
INFO = "#60a5fa"


TONES = {
    "ok": OK, "warn": WARN, "danger": DANGER, "info": INFO,
    "accent": ACCENT, "muted": MUTED, "neutral": INK_2,
}


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


# ───────────────────────────── stylesheet ─────────────────────────────
def inject_css():
    st.markdown(f"""
<style>
  /* ── base ─────────────────────────────────────────────── */
  .stApp {{ background:{BG}; }}

  /* Streamlit's toolbar floats over the page, so clear room for it and
     let the page scroll underneath instead of being hidden by it. */
  header[data-testid="stHeader"] {{ background:transparent; height:2.5rem;
      z-index:9; }}
  header[data-testid="stHeader"]::before {{ content:none; }}
  .block-container {{ padding-top:3.4rem; padding-bottom:3.5rem;
      padding-left:2rem; padding-right:2rem; max-width:1500px; }}
  @media (max-width:1200px) {{
    .block-container {{ padding-left:1.1rem; padding-right:1.1rem; }}
  }}

  h1,h2,h3,h4,h5 {{ color:{INK}; letter-spacing:-.015em; font-weight:640; }}
  p, span, label, div {{ color:{INK_2}; }}
  a {{ color:{ACCENT}; text-decoration:none; }}
  a:hover {{ text-decoration:underline; }}
  #MainMenu, footer {{ visibility:hidden; }}

  /* default vertical rhythm is very loose for a dense operations screen */
  section.main div[data-testid="stVerticalBlock"] {{ gap:.62rem; }}
  section.main div[data-testid="stHorizontalBlock"] {{ gap:.7rem; }}

  /* ── page header ──────────────────────────────────────── */
  .ph {{ margin:0 0 1.8rem 0; padding-bottom:.8rem; }}
  .ph .row {{ display:flex; align-items:flex-start; gap:1rem; }}
  .ph .ic {{ font-size:1.6rem; line-height:1.5; }}
  .ph .t {{ font-size:1.75rem; font-weight:720; color:{INK}; line-height:1.25; letter-spacing:-.02em; }}
  .ph .s {{ font-size:.92rem; color:{MUTED}; margin-top:.4rem; max-width:85ch; line-height:1.45; }}
  .ph .rule {{ height:2px; background:linear-gradient(90deg, {ACCENT}, {ACCENT}00); margin-top:1rem; }}

  /* ── section heading ──────────────────────────────────── */
  .sec {{ margin:2rem 0 1rem 0; padding-left:.8rem; border-left:3px solid {ACCENT}; }}
  .sec .t {{ font-size:1.02rem; font-weight:680; color:{INK};
             display:flex; align-items:center; gap:.55rem; letter-spacing:-.01em; }}
  .sec .t .n {{ width:24px; height:24px; border-radius:6px; flex:none;
                background:{ACCENT}; color:#fff; font-size:.75rem;
                font-weight:700; display:flex; align-items:center;
                justify-content:center; }}
  .sec .d {{ font-size:.85rem; color:{MUTED}; margin-top:.25rem; line-height:1.4; }}

  /* ── stat cards ───────────────────────────────────────── */
  /* auto-fit keeps the cards on screen at any width instead of overflowing */
  .grid {{ display:grid; gap:.7rem; margin:.15rem 0 .35rem 0;
           grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); }}
  .g2 {{ grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); }}
  .g3 {{ grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); }}
  .g4 {{ grid-template-columns:repeat(auto-fit,minmax(195px,1fr)); }}
  .g5 {{ grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); }}
  .stat {{ background:{SURFACE}; border:1px solid {LINE}; border-radius:12px;
           padding:1.15rem 1.25rem; position:relative; overflow:hidden;
           transition:all .2s ease; box-shadow:0 1px 3px rgba(0,0,0,.35); }}
  .stat:hover {{ border-color:{ACCENT}60; box-shadow:0 6px 16px rgba(0,0,0,.4);
                 transform:translateY(-2px); }}
  .stat .edge {{ position:absolute; left:0; top:0; bottom:0; width:4px; border-radius:12px 0 0 12px; }}
  .stat .v {{ font-size:1.85rem; font-weight:720; line-height:1.1; color:{INK};
              font-variant-numeric:tabular-nums; letter-spacing:-.025em; }}
  .stat .l {{ font-size:.82rem; color:{MUTED}; margin-top:.35rem; font-weight:550; }}
  .stat .n {{ font-size:.765rem; color:{FAINT}; margin-top:.5rem; }}

  /* ── badges ───────────────────────────────────────────── */
  .bdg {{ display:inline-block; padding:.15rem .55rem; border-radius:6px;
          font-size:.735rem; font-weight:620; border:1px solid;
          white-space:nowrap; }}
  .bdg + .bdg {{ margin-left:.3rem; }}

  /* ── stepper ──────────────────────────────────────────── */
  .steps {{ display:flex; gap:.45rem; margin:.2rem 0 1rem 0; flex-wrap:wrap; }}
  .steps .s {{ min-width:150px; }}
  .steps .s {{ flex:1; background:{SURFACE}; border:1px solid {LINE};
               border-radius:10px; padding:.6rem .8rem; }}
  .steps .s .k {{ display:flex; align-items:center; gap:.45rem;
                  font-size:.79rem; font-weight:600; color:{FAINT}; }}
  .steps .s .k b {{ width:18px; height:18px; border-radius:50%; flex:none;
                    background:{LINE_2}; color:{FAINT}; font-size:.68rem;
                    display:flex; align-items:center; justify-content:center; }}
  .steps .s.on {{ border-color:{ACCENT}55; background:{ACCENT}0a; }}
  .steps .s.on .k {{ color:{ACCENT}; }}
  .steps .s.on .k b {{ background:{ACCENT}; color:#fff; }}
  .steps .s.done .k {{ color:{INK_2}; }}
  .steps .s.done .k b {{ background:{OK}; color:#fff; }}

  /* ── callouts ─────────────────────────────────────────── */
  .note {{ border:1px solid; border-radius:10px; padding:.7rem .9rem;
           font-size:.83rem; margin:.35rem 0 .8rem 0; }}
  .note .t {{ font-weight:640; margin-bottom:.14rem; }}
  .note .b {{ opacity:.92; }}

  /* ── empty state ──────────────────────────────────────── */
  .empty {{ background:{SURFACE}; border:1px dashed {LINE}; border-radius:12px;
            padding:2.1rem 1.4rem; text-align:center; margin:.4rem 0 1rem 0; }}
  .empty .ic {{ font-size:1.6rem; opacity:.6; }}
  .empty .t {{ font-size:.98rem; font-weight:620; color:{INK}; margin-top:.5rem; }}
  .empty .s {{ font-size:.83rem; color:{MUTED}; margin-top:.3rem;
               max-width:52ch; margin-left:auto; margin-right:auto; }}

  /* ── native widgets ──────────────────────────────────────
     Button label text sits in a nested <p>. The global `p{{color}}`
     rule above would otherwise win over the button's own color, which
     is exactly what made button text unreadable — every button's
     words rendered in the muted body-text colour instead of the
     button's own colour. Forcing `p{{color:inherit}}` here fixes it
     for every button on every page, not just the top nav. */
  .stButton>button, .stDownloadButton>button {{
      border-radius:8px; font-weight:600; font-size:.845rem;
      border:1px solid {LINE}; background:{SURFACE}; color:{INK_2};
      padding:.38rem .9rem; transition:all .13s ease; }}
  .stButton>button p, .stDownloadButton>button p,
  .stButton>button div, .stDownloadButton>button div {{
      color:inherit !important; }}
  .stButton>button:hover, .stDownloadButton>button:hover {{
      border-color:{ACCENT}; color:{ACCENT}; background:{SURFACE_2}; }}
  .stButton>button[kind="primary"] {{
      background:{ACCENT}; border-color:{ACCENT}; color:#04211d; font-weight:700; }}
  .stButton>button[kind="primary"]:hover {{
      background:{ACCENT_2}; border-color:{ACCENT_2}; color:#04211d; }}
  .stButton>button:disabled, .stDownloadButton>button:disabled {{
      opacity:.45; color:{FAINT}; }}

  div[data-testid="stDataFrame"] {{ border:1px solid {LINE}; border-radius:10px;
      overflow:hidden; background:{SURFACE}; }}
  div[data-testid="stDataFrame"] * {{ font-size:.825rem; }}
  .stDataFrame {{ font-size:.825rem; }}

  div[data-testid="stExpander"] {{ border:1px solid {LINE}; border-radius:10px;
                                   background:{SURFACE}; }}
  div[data-testid="stExpander"] summary {{ font-size:.85rem; font-weight:580;
                                           color:{INK_2}; }}

  div[data-testid="stFileUploader"] {{ background:{SURFACE};
      border:1px dashed {LINE}; border-radius:11px; padding:.55rem .75rem; }}
  div[data-testid="stFileUploader"] section {{ padding:.35rem 0; }}
  div[data-testid="stFileUploader"] small {{ color:{MUTED}; }}

  .stTabs [data-baseweb="tab-list"] {{ gap:.15rem; border-bottom:1px solid {LINE}; }}
  .stTabs [data-baseweb="tab"] {{ font-size:.855rem; font-weight:560;
      padding:.5rem .85rem; color:{MUTED}; }}
  .stTabs [data-baseweb="tab"] p {{ color:inherit !important; }}
  .stTabs [aria-selected="true"] {{ color:{ACCENT}; }}

  .stTextInput input, .stNumberInput input, .stTextArea textarea,
  div[data-baseweb="select"]>div {{ border-radius:8px; font-size:.85rem;
      background:{SURFACE}; color:{INK}; border-color:{LINE}; }}
  .stTextInput input::placeholder, .stTextArea textarea::placeholder {{
      color:{FAINT}; }}

  div[data-testid="stMetric"] {{ background:{SURFACE}; border:1px solid {LINE};
      border-radius:10px; padding:.7rem .9rem; }}
  div[data-testid="stMetric"] label {{ color:{MUTED} !important; }}
  div[data-testid="stMetricValue"] {{ color:{INK} !important; }}

  /* Popovers (Operator / Admin / Status) inherit the same card colours */
  div[data-testid="stPopoverBody"] {{ background:{SURFACE};
      border:1px solid {LINE}; }}

  /* Alerts (st.info / st.success / st.warning / st.error) keep readable
     text against their tinted dark backgrounds */
  div[data-testid="stAlert"] p {{ color:inherit !important; }}

</style>
""", unsafe_allow_html=True)

    # ── smart UI: motion layer ──────────────────────────────────────
    # A single, global animation pass. Because it rides on the shared
    # stylesheet, every page inherits the same entrance and hover feel
    # with no per-page code. Kept subtle and GPU-cheap (opacity/transform
    # only), and fully disabled for users who prefer reduced motion.
    st.markdown(f"""
<style>
  @keyframes riseIn {{
    from {{ opacity:0; transform:translateY(10px); }}
    to   {{ opacity:1; transform:translateY(0); }}
  }}
  @keyframes ruleGrow {{ from {{ transform:scaleX(0); }} to {{ transform:scaleX(1); }} }}
  @keyframes popIn {{
    0%   {{ opacity:0; transform:scale(.8); }}
    60%  {{ opacity:1; transform:scale(1.08); }}
    100% {{ transform:scale(1); }}
  }}

  /* page header + section headings animate in */
  .ph {{ animation:riseIn .4s ease both; }}
  .ph .rule {{ transform-origin:left center; animation:ruleGrow .55s .12s ease both; }}
  .sec {{ animation:riseIn .38s ease both; }}
  .sec .t .n {{ animation:popIn .5s .05s ease both; }}

  /* content blocks rise into place */
  .grid, .note, .empty {{ animation:riseIn .42s ease both; }}
  .stat {{ animation:riseIn .46s ease both; }}
  /* a gentle stagger across a KPI row so cards cascade */
  .grid .stat:nth-child(2) {{ animation-delay:.05s; }}
  .grid .stat:nth-child(3) {{ animation-delay:.10s; }}
  .grid .stat:nth-child(4) {{ animation-delay:.15s; }}
  .grid .stat:nth-child(5) {{ animation-delay:.20s; }}

  /* native bordered containers (st.container(border=True)) + tables lift */
  div[data-testid="stVerticalBlockBorderWrapper"] {{
      border-radius:12px; transition:border-color .18s ease,
      box-shadow .18s ease, transform .18s ease; }}
  div[data-testid="stVerticalBlockBorderWrapper"]:hover {{
      border-color:{ACCENT}45; box-shadow:0 6px 18px rgba(0,0,0,.38);
      transform:translateY(-2px); }}
  div[data-testid="stDataFrame"] {{ animation:riseIn .42s ease both;
      transition:border-color .18s ease, box-shadow .18s ease; }}
  div[data-testid="stDataFrame"]:hover {{ border-color:{ACCENT}45;
      box-shadow:0 6px 18px rgba(0,0,0,.35); }}
  div[data-testid="stMetric"] {{ animation:riseIn .42s ease both;
      transition:border-color .18s ease, transform .18s ease; }}
  div[data-testid="stMetric"]:hover {{ border-color:{ACCENT}45;
      transform:translateY(-2px); }}

  /* buttons gain a tactile press + crisper hover lift */
  .stButton>button, .stDownloadButton>button {{
      transition:all .15s cubic-bezier(.2,.7,.3,1) !important; }}
  .stButton>button:hover, .stDownloadButton>button:hover {{
      transform:translateY(-1px); box-shadow:0 4px 12px rgba(0,0,0,.28); }}
  .stButton>button:active, .stDownloadButton>button:active {{
      transform:translateY(0) scale(.98); }}

  /* progress-bar fills glide instead of snapping */

  @media (prefers-reduced-motion: reduce) {{
    *, *::before, *::after {{
      animation-duration:.001ms !important; animation-iteration-count:1 !important;
      transition-duration:.001ms !important; }}
  }}
</style>
""", unsafe_allow_html=True)


def footer():
    """A fixed brand footer pinned to the bottom of every page.

    Injected once, right after the stylesheet, so it rides above page code
    and shows even on screens that end early with st.stop() (login, the
    attachments gate, …). The 3PL | efl logo is an embedded data URI, so it
    needs no external hosting; the author credit is highlighted in brand
    colour with a soft shimmer.
    """
    st.markdown(f"""
<style>
  @keyframes footShimmer {{ to {{ background-position:200% center; }} }}
  /* leave room so the fixed bar never covers page content */
  .block-container {{ padding-bottom:4.4rem !important; }}
  .appfoot {{ position:fixed; left:0; right:0; bottom:0; z-index:60;
      display:flex; align-items:center; justify-content:center;
      gap:.7rem; flex-wrap:wrap; padding:.34rem .9rem;
      background:rgba(9,14,24,.86); backdrop-filter:blur(9px);
      border-top:1px solid {LINE};
      font-size:.73rem; color:{MUTED}; }}
  .appfoot img {{ height:19px; display:block; background:#fff;
      padding:2px 6px; border-radius:5px;
      box-shadow:0 1px 4px rgba(0,0,0,.35); }}
  .appfoot .sep {{ color:{FAINT}; }}
  .appfoot .by {{ color:{INK_2}; font-weight:560; letter-spacing:.01em; }}
  .appfoot .by b {{ font-weight:800;
      background:linear-gradient(90deg,{ACCENT} 10%,{INK} 45%,{ACCENT} 80%);
      background-size:200% auto; -webkit-background-clip:text;
      background-clip:text; -webkit-text-fill-color:transparent;
      animation:footShimmer 4.5s linear infinite;
      padding:0 .05rem; }}
  @media (max-width:640px) {{ .appfoot {{ font-size:.68rem; gap:.5rem; }}
      .appfoot img {{ height:16px; }} }}
  @media (prefers-reduced-motion: reduce) {{
      .appfoot .by b {{ animation:none; }} }}
</style>
<div class="appfoot">
  <img src="{assets.LOGO_DATA_URI}" alt="3PL | efl"/>
  <span class="sep">•</span>
  <span class="by">Developed by <b>Kaveesha(KP)</b></span>
</div>
""", unsafe_allow_html=True)


# ───────────────────────────── components ─────────────────────────────


def page_header(icon: str, title: str, subtitle: str = "", badges: list = None):
    b = " ".join(badges or [])
    st.markdown(
        f'<div class="ph"><div class="row">'
        f'<div><div class="t">{esc(title)} {b}</div>'
        f'<div class="s">{esc(subtitle)}</div></div></div>'
        f'<div class="rule"></div></div>', unsafe_allow_html=True)


def section(title: str, desc: str = "", number: str | int | None = None):
    n = f'<span class="n">{esc(number)}</span>' if number is not None else ""
    st.markdown(f'<div class="sec"><div class="t">{n}{esc(title)}</div>'
                + (f'<div class="d">{esc(desc)}</div>' if desc else "")
                + '</div>', unsafe_allow_html=True)


def badge(text: str, tone: str = "muted") -> str:
    c = TONES.get(tone, MUTED)
    return (f'<span class="bdg" style="color:{c};border-color:{c}44;'
            f'background:{c}12">{esc(text)}</span>')


def stats(items: list[dict], cols: int | None = None):
    """items: [{value, label, note?, tone?}]"""
    n = cols or min(max(len(items), 2), 5)
    cells = ""
    for it in items:
        c = TONES.get(it.get("tone", ""), "")
        edge = f'<div class="edge" style="background:{c}"></div>' if c else ""
        vcol = f'color:{c}' if c else ""
        cells += (f'<div class="stat" style="--stat-tone:{c or INK_2}">{edge}'
                  f'<div class="l">{esc(it["label"])}</div>'
                  f'<div class="v" style="{vcol}">{esc(it["value"])}</div>'
                  + (f'<div class="n">{esc(it["note"])}</div>' if it.get("note") else "")
                  + '</div>')
    st.markdown(f'<div class="grid g{n}">{cells}</div>', unsafe_allow_html=True)


def receipt_details(row, vertical=False):
    """Read-only receipt state shared by the overview and register."""
    import schema

    overall = str(row.get("OVERALL", ""))
    korber_done = str(row.get("KORBER GRN", "")) == schema.K_DONE
    ax_done = str(row.get("AX GRN", "")) == schema.AX_DONE
    waiting = (str(row.get("STATUS", "")) == schema.S_AWAITING_INVENTORY
               or not str(row.get("LAST RECON", "")).strip())
    stages = [
        ("ASN", "Saved", "ok"),
        ("Inventory", "Awaiting inventory" if waiting else "Compared", "muted" if waiting else "info"),
        ("Korber GRN", "Done" if korber_done else "Pending", "ok" if korber_done else "warn"),
        ("AX posting", "Done" if ax_done else "Pending", "ok" if ax_done else "info"),
    ]
    if vertical:
        timeline = [
            ("ASN saved", True, "Expected goods recorded"),
            ("Inventory compared", not waiting, str(row.get("LAST RECON", "")) if not waiting else "Waiting for related inventory"),
            ("Korber GRN", korber_done, "Verified" if korber_done else "Waiting for inventory" if waiting else "Review discrepancies"),
            ("AX posting", ax_done, str(row.get("AX GRN DATE", "")) if ax_done else "Awaiting AX posting" if korber_done else "Korber verification pending"),
            ("Fully complete", overall == schema.S_COMPLETE, "Receipt complete" if overall == schema.S_COMPLETE else "Both GRNs must be complete"),
        ]
        active = next((i for i, (_, done, _) in enumerate(timeline) if not done), -1)
        body = "".join(
            f'<li class="{"done" if done else "current" if i == active else "pending"}">'
            f'<div class="timeline-label">{esc(label)}</div>'
            f'<div class="timeline-detail">{esc(detail)}</div></li>'
            for i, (label, done, detail) in enumerate(timeline)
        )
        st.markdown('<h3 class="timeline-title">Process timeline</h3>'
                    f'<ol class="receipt-progress">{body}</ol>', unsafe_allow_html=True)
    else:
        body = "".join(
        f'<div class="s"><div class="k">{esc(label)}</div>'
        f'<div style="margin-top:8px">{badge(value, tone)}</div></div>'
        for label, value, tone in stages
        )
        st.markdown(f'<div class="steps">{body}</div>', unsafe_allow_html=True)
    refs = st.columns(2)
    for col, title, field, date_field in [
        (refs[0], "Korber reference", "KORBER GRN NO", "KORBER GRN DATE"),
        (refs[1], "AX reference", "AX GRN NO", "AX GRN DATE"),
    ]:
        col.caption(title)
        col.text(str(row.get(field, "")) or "Not recorded")
        if row.get(date_field):
            col.caption(str(row[date_field]))
    if waiting:
        st.info("Relevant inventory has not arrived yet. No missing discrepancy is raised for this state.")
    elif overall == schema.S_COMPLETE:
        st.success("Receipt marked fully complete. Posting references are retained above.")
    elif korber_done:
        st.info("Inventory matches. Record the AX reference after posting is completed in AX.")
    else:
        st.warning("Korber verification is pending. Review the line results before normal AX completion.")


def steps(labels: list[str], current: int):
    """current is a 1-based index; earlier steps render as done."""
    out = ""
    for i, lab in enumerate(labels, start=1):
        cls = "done" if i < current else ("on" if i == current else "")
        mark = "✓" if i < current else str(i)
        out += (f'<div class="s {cls}"><div class="k"><b>{mark}</b>'
                f'{esc(lab)}</div></div>')
    st.markdown(f'<div class="steps">{out}</div>', unsafe_allow_html=True)


def note(body: str, title: str = "", tone: str = "info"):
    c = TONES.get(tone, INFO)
    t = f'<div class="t">{esc(title)}</div>' if title else ""
    st.markdown(f'<div class="note" style="color:{c};border-color:{c}3d;'
                f'background:{c}0d">{t}<div class="b">{esc(body)}</div></div>',
                unsafe_allow_html=True)


def celebrate(message: str = "Saved", sub: str = ""):
    """A calmer stand-in for st.balloons() - a checkmark that pops in with
    a soft ring pulse in the app's own accent colour, then settles, instead
    of confetti drifting up the whole screen."""
    st.markdown(f"""
    <div class="celebrate">
      <div class="celebrate-ring"></div>
      <div class="celebrate-check">
        <svg viewBox="0 0 52 52" width="22" height="22">
          <path fill="none" d="M14 27l7 7 16-16"/>
        </svg>
      </div>
      <div class="celebrate-text">
        <div class="celebrate-title">{esc(message)}</div>
        {f'<div class="celebrate-sub">{esc(sub)}</div>' if sub else ""}
      </div>
    </div>
    <style>
      .celebrate {{
          display:flex; align-items:center; gap:.85rem; position:relative;
          background:{SURFACE}; border:1px solid {ACCENT}4d;
          border-left:3px solid {ACCENT}; border-radius:10px;
          padding:.75rem 1.1rem; margin:.5rem 0 .9rem 0; overflow:hidden;
          animation: celebrate-in .5s cubic-bezier(.34,1.56,.64,1) both;
      }}
      .celebrate-ring {{
          position:absolute; left:1.32rem; top:50%; width:30px; height:30px;
          margin-top:-15px; border-radius:50%; border:2px solid {ACCENT};
          animation: celebrate-ring 1s ease-out .12s both;
      }}
      .celebrate-check {{
          flex:none; width:30px; height:30px; border-radius:50%;
          background:{ACCENT}; display:flex; align-items:center;
          justify-content:center; box-shadow:0 0 0 4px {ACCENT}1f;
      }}
      .celebrate-check svg path {{
          stroke:#04211d; stroke-width:5; stroke-linecap:round;
          stroke-linejoin:round; stroke-dasharray:36; stroke-dashoffset:36;
          animation: celebrate-draw .4s ease .28s forwards;
      }}
      .celebrate-title {{
          font-weight:660; font-size:.92rem; color:{INK}; line-height:1.3;
          opacity:0; animation: celebrate-text .35s ease .32s forwards;
      }}
      .celebrate-sub {{
          font-size:.78rem; color:{MUTED}; margin-top:.1rem;
          opacity:0; animation: celebrate-text .35s ease .4s forwards;
      }}
      @keyframes celebrate-in {{
          0% {{ opacity:0; transform:translateY(8px) scale(.96); }}
          100% {{ opacity:1; transform:translateY(0) scale(1); }}
      }}
      @keyframes celebrate-ring {{
          0% {{ transform:scale(.6); opacity:.9; }}
          100% {{ transform:scale(2.1); opacity:0; }}
      }}
      @keyframes celebrate-draw {{ to {{ stroke-dashoffset:0; }} }}
      @keyframes celebrate-text {{ to {{ opacity:1; }} }}
    </style>
    """, unsafe_allow_html=True)


def empty(icon: str, title: str, subtitle: str = ""):
    st.markdown(f'<div class="empty"><div class="ic">{icon}</div>'
                f'<div class="t">{esc(title)}</div>'
                + (f'<div class="s">{esc(subtitle)}</div>' if subtitle else "")
                + '</div>', unsafe_allow_html=True)


def inject_enterprise_theme():
    st.markdown("""
    <style>
    :root {
        --efl-bg: #06131d;
        --efl-panel: #102837;
        --efl-text: #eef4fa;
        --efl-muted: #a8b8ca;
        --efl-accent: #18d5c1;
        --efl-border: rgba(135, 208, 222, 0.27);
    }

    .stApp {
        background:
            radial-gradient(
                ellipse at top left,
                rgba(13, 148, 136, 0.16),
                transparent 48%
            ),
            var(--efl-bg);
        color: var(--efl-text);
    }

    [data-testid="stMainBlockContainer"] {
        padding-top: 1.5rem !important;
    }

    /* Style-only markdown blocks should not create blank layout rows. */
    [data-testid="stElementContainer"]:has([data-testid="stMarkdown"] style):not(:has(.appfoot)):not(:has(.login-card-wrap)) {
        display: none !important;
    }

    /* Keep the fixed footer visible without reserving a flex row for it. */
    [data-testid="stElementContainer"]:has(.appfoot) {
        position: absolute;
        height: 0;
        min-height: 0;
        margin: 0;
    }

    .ph { padding-top: 0; margin-bottom: 1rem; }
    .ph .t { font-size: clamp(1.6rem, 2.6vw, 2.25rem); font-weight: 650; }
    .ph .s { font-size: 1rem; color: #aabfc9; }
    .ph .rule { display: none; }
    .stat .l { font-size: 0.9rem; color: var(--efl-muted); }
    .stat .n { font-size: 0.8rem; line-height: 1.45; color: var(--efl-muted); }
    .stButton > button p, .stDownloadButton > button p { font-size: 0.95rem; }
    [data-baseweb="select"] > div { font-size: 0.95rem; }
    .sec { margin-top: 1rem; }
    .sec .t { font-size: 1.2rem; }
    .receipt-timeline { display: grid; gap: 10px; margin: 16px 0; }
    .receipt-timeline .s { display: flex; justify-content: space-between;
        align-items: center; padding: 9px 0; border-bottom: 1px solid var(--efl-border); }
    .receipt-timeline .k { color: var(--efl-text); font-weight: 600; }
    .st-key-overview_details {
        background: rgba(18, 39, 53, 0.72);
        border: 1px solid rgba(125, 197, 214, 0.34) !important;
        border-radius: 14px;
        backdrop-filter: blur(18px);
    }
    .st-key-overview_details .receipt-timeline { margin: 8px 0; gap: 4px; }
    .st-key-overview_details .receipt-timeline .s { padding: 7px 0; }
    .st-key-overview_details [data-testid="stAlert"] { font-size: 0.85rem; }
    [data-testid="stDataFrame"] { color-scheme: dark; }

    [data-testid="stVerticalBlockBorderWrapper"] {
        border-color: var(--efl-border);
        border-radius: 12px;
        background: rgba(17, 44, 59, 0.60);
        backdrop-filter: blur(24px) saturate(125%);
        box-shadow: inset 0 1px 0 rgba(203, 246, 255, .06), 0 12px 36px rgba(0, 0, 0, .12);
    }

    @media (max-width: 1100px) {
        [data-testid="stMain"] [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap;
        }
        [data-testid="stMain"] [data-testid="stColumn"] {
            min-width: min(280px, 100%);
        }
    }

    @media (prefers-reduced-motion: reduce) {
        .stat { transition: none !important; }
        .stat:hover { transform: none; }
    }

    .grid {
        grid-template-columns: repeat(auto-fit, minmax(min(130px, 100%), 1fr)) !important;
        align-items: stretch;
    }

    @media (max-width: 600px) {
        [data-testid="stMainBlockContainer"] {
            padding-left: 1rem !important;
            padding-right: 1rem !important;
            padding-top: 3rem !important;
        }
        .grid {
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            gap: 0.65rem;
        }
        .stat { padding: 0.85rem; }
        .stat .v { font-size: 1.5rem; }
        .ph .row > div { min-width: 0; }
        .stButton > button, .stDownloadButton > button { min-height: 44px; }
        section[data-testid="stSidebar"] .stButton > button { min-height: 44px !important; }
    }

    .stat {
        min-width: 0;
        padding: 1rem;
        background: rgba(17, 44, 59, 0.65);
        border-color: var(--efl-border);
        backdrop-filter: blur(24px) saturate(125%);
        box-shadow: inset 0 1px 0 rgba(203, 246, 255, .07), 0 8px 28px rgba(0, 0, 0, .16);
        border-radius: 14px;
    }

    .stat .v {
        white-space: nowrap;
        font-size: clamp(1.4rem, 2.4vw, 1.85rem);
    }

    .steps {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(135px, 100%), 1fr));
    }

    .steps .s { min-width: 0; }

    [data-testid="stSidebar"] {
        background: rgba(14, 32, 47, 0.92);
        border-right: 1px solid var(--efl-border);
        backdrop-filter: blur(18px);
    }

    [data-testid="stMetric"] {
        background: rgba(22, 43, 59, 0.76);
        border: 1px solid var(--efl-border);
        border-radius: 12px;
        padding: 18px;
        backdrop-filter: blur(12px);
    }

    [data-testid="stDataFrame"] {
        border: 1px solid var(--efl-border);
        border-radius: 12px;
        overflow: hidden;
        background: var(--efl-panel);
    }

    .stButton > button,
    .stDownloadButton > button {
        border-radius: 9px;
        min-height: 42px;
        font-weight: 600;
    }

    .stButton > button[kind="primary"] {
        background: #0d9488;
        border: 1px solid #24caba;
        color: #ffffff;
    }

    .stButton > button[kind="primary"]:hover {
        background: #0f766e;
        border-color: var(--efl-accent);
    }

    /* Glass surfaces need reflected light as well as transparency. Keep the
       table body opaque enough for long operational reads. */
    .stApp {
        background: radial-gradient(ellipse at 8% 0%, #123b48 0%, transparent 42%),
                    radial-gradient(ellipse at 95% 65%, #102d40 0%, transparent 48%), #04121c;
        background-attachment: fixed;
    }
    .stat, .steps .s,
    [data-testid="stVerticalBlockBorderWrapper"],
    .st-key-overview_details, .st-key-ax_posting_panel {
        background: linear-gradient(135deg, rgba(111,182,201,.19), rgba(16,43,58,.35) 48%, rgba(32,78,91,.25)) !important;
        border: 1px solid rgba(145,220,234,.48) !important;
        border-radius: 16px;
        backdrop-filter: blur(28px) saturate(145%);
        box-shadow: inset 0 1px 0 rgba(225,252,255,.2), inset 0 -1px 0 rgba(100,197,213,.08), 0 16px 40px rgba(0,0,0,.22);
    }
    .stat { border-color: color-mix(in srgb, var(--stat-tone) 55%, transparent) !important; }
    .stat .edge { display: none; }
    .stat .l { margin: 0 0 .65rem; color: #d3e6ee; font-weight: 500; }
    .stat .v { font-size: 2rem; color: #effbff; }
    .stat .n { color: #adc6d1; }
    [data-testid="stSidebar"] .stButton > button > div {
        justify-content: flex-start; width: 100%;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: linear-gradient(180deg, rgba(0,206,187,.42), rgba(0,119,116,.35)) !important;
        border-color: #1ed8c6 !important;
        box-shadow: inset 0 1px 12px rgba(100,255,232,.2), 0 0 20px rgba(0,204,183,.12) !important;
    }
    .stButton > button, .stDownloadButton > button {
        background: linear-gradient(180deg, rgba(113,173,190,.16), rgba(14,37,51,.55));
        border-color: rgba(150,215,230,.48);
        box-shadow: inset 0 1px 0 rgba(215,249,255,.1);
    }
    .stButton > button[kind="primary"] {
        background: linear-gradient(180deg, #079f98, #006d70);
        border-color: #18d5c1; box-shadow: inset 0 1px 12px rgba(100,255,232,.18);
    }
    [data-baseweb="select"] > div, [data-baseweb="input"],
    [data-testid="stTextArea"] textarea {
        background: rgba(14,37,51,.65) !important;
        border-color: rgba(150,215,230,.42) !important;
        box-shadow: inset 0 1px 5px rgba(0,0,0,.15);
        border-radius: 10px;
    }
    [data-testid="stExpander"] {
        background: rgba(25,58,72,.28); border-color: rgba(145,220,234,.3);
    }

    .st-key-overview_queue {
        background: linear-gradient(135deg, rgba(70,125,145,.16), rgba(6,22,33,.6));
        border: 1px solid rgba(145,220,234,.45) !important;
        border-radius: 16px; padding: 1.1rem;
        box-shadow: inset 0 1px 0 rgba(225,252,255,.12), 0 16px 40px rgba(0,0,0,.18);
    }
    .st-key-overview_queue .sec { margin-top: 0; border: 0; padding-left: 0; }
    .st-key-overview_queue .sec .t { font-size: 1.55rem; }
    [class*="st-key-overview_receipt_"] {
        padding: .85rem .25rem;
        border-bottom: 1px solid rgba(145,220,234,.16);
    }
    [class*="st-key-overview_receipt_"]:hover { background: rgba(18,170,159,.07); }
    .queue-identity strong { display:block; color:#edfaff; font-size:.93rem; overflow-wrap:anywhere; }
    .queue-identity span, .queue-match { display:block; color:#abc4d0; font-size:.8rem; margin-top:.35rem; }
    [data-testid="stMarkdownContainer"] h3.timeline-title {
        font-size: 1.05rem; line-height: 1.4; margin: .8rem 0 1rem;
        padding: 0; letter-spacing: 0;
    }
    .st-key-register_summary, .st-key-register_receipt, .st-key-register_lines,
    .st-key-register_filters, .st-key-pending_register, .st-key-pending_followup,
    .st-key-pending_exports, .st-key-discrepancy_queue, .st-key-discrepancy_detail,
    .st-key-ax_queue_panel, .st-key-asn_source, .st-key-asn_upload_help,
    .st-key-inventory_source, .st-key-inventory_upload_help, .st-key-inventory_confirm {
        background: linear-gradient(135deg, rgba(88,157,177,.16), rgba(9,29,42,.46));
        border: 1px solid rgba(145,220,234,.36) !important;
        border-radius: 16px;
        backdrop-filter: blur(24px) saturate(130%);
        box-shadow: inset 0 1px 0 rgba(220,250,255,.10), 0 12px 32px rgba(0,0,0,.12);
    }
    [class*="st-key-ax_queue_receipt_"], [class*="st-key-pending_row_"] {
        background: rgba(15,43,57,.35);
        border-color: rgba(145,220,234,.24);
    }
    .empty .ic { display: none; }
    .empty .t { margin-top: 0; }
    @media (max-width: 600px) {
        [data-testid="stMain"] [data-testid="stHorizontalBlock"] { gap: .75rem; }
        [data-testid="stMain"] [data-testid="stColumn"] {
            min-width: 100%; flex-basis: 100%;
        }
        .stat .l { font-size: .82rem; overflow-wrap: anywhere; }
        .stat .n { font-size: .75rem; }
        .queue-identity strong { font-size: .9rem; }
        .sec { margin-top: .75rem; }
        .sec .t, .st-key-overview_queue .sec .t { font-size: 1.15rem; }
        .receipt-progress { padding-left: 1rem; }
        [data-testid="stMain"] .stButton > button,
        [data-testid="stMain"] .stDownloadButton > button { width: 100%; }
    }
    .receipt-progress { list-style: none; padding: 0 0 0 1.5rem; margin: 0 0 1rem; }
    .receipt-progress li { position:relative; padding: 0 0 1.35rem 1rem; border-left:1px solid #315466; }
    .receipt-progress li:last-child { border-left-color:transparent; padding-bottom:.25rem; }
    .receipt-progress li::before {
        content:""; position:absolute; left:-7px; top:4px; width:13px; height:13px;
        border-radius:50%; background:#142d3b; border:2px solid #557280;
    }
    .receipt-progress li.done { border-left-color:#20bca2; }
    .receipt-progress li.done::before { background:#24cfa3; border-color:#57e8c4; }
    .receipt-progress li.current::before { background:#0c8f98; border-color:#42e6e2; box-shadow:0 0 0 4px #14b8a622, 0 0 14px #14b8a655; }
    .timeline-label { color:#edfaff; font-weight:600; font-size:.93rem; }
    .timeline-detail { color:#aec6d0; font-size:.8rem; margin-top:.25rem; }
    .receipt-progress li.pending .timeline-label { color:#90aab8; }

    button:focus-visible,
    input:focus-visible,
    textarea:focus-visible {
        outline: 2px solid var(--efl-accent);
        outline-offset: 3px;
    }
    </style>
    """, unsafe_allow_html=True)

def render_enterprise_sidebar(groups, session):
    st.markdown("""
    <style>
    section[data-testid="stSidebar"] {
        display: block !important;
        width: 248px !important;
        min-width: 248px !important;
        background: rgba(13, 34, 47, 0.78) !important;
        border-right: 1px solid rgba(135, 208, 222, 0.28);
        backdrop-filter: blur(28px) saturate(135%);
        box-shadow: inset -1px 0 0 rgba(200, 245, 255, .04), 12px 0 40px rgba(0, 0, 0, .16);
    }

    section[data-testid="stSidebar"] .stButton {
        display: block !important;
    }

    section[data-testid="stSidebar"][data-collapsed="true"] {
        width: 0 !important;
        min-width: 0 !important;
        overflow: hidden;
    }

    section[data-testid="stSidebar"] .stButton > button {
        width: 100%;
        justify-content: flex-start;
        min-height: 46px;
        padding: 0.65rem 0.85rem;
        border-radius: 11px;
        background: transparent;
        border: 1px solid transparent;
        color: #b9cbd5;
        box-shadow: none;
        gap: .75rem;
        font-weight: 500;
    }

    section[data-testid="stSidebar"] .stButton > button:hover {
        background: rgba(87, 167, 183, .09);
        border-color: rgba(135, 208, 222, .18);
        color: #f0fcff;
    }
    section[data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: rgba(22, 181, 166, .19);
        border: 1px solid rgba(43, 221, 199, .65);
        box-shadow: inset 0 1px 0 rgba(181, 255, 243, .10), 0 0 22px rgba(14, 184, 166, .08);
        color: #e6fffa;
    }

    section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
        padding-top: 4px;
    }

    /* The native header reserves 60px plus a 16px margin even when its
       only control is the collapse arrow. Keep the control, remove the gap. */
    section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] {
        height: 32px;
        min-height: 32px;
        margin-bottom: 0;
        padding: 0;
    }

    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        padding-top: 0 !important;
    }

    section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
        gap: 0.35rem;
    }

    /* Nested navigation uses the same glass language without a second
       boxed panel shrinking its buttons and wrapping their labels. */
    section[data-testid="stSidebar"] [data-testid="stExpander"] {
        border: 0 !important;
        background: transparent !important;
        box-shadow: none;
        border-radius: 11px;
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] > details {
        border: 0 !important;
        background: transparent;
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] summary {
        min-height: 42px;
        padding: .55rem .7rem;
        border: 1px solid transparent;
        border-radius: 10px;
        background: transparent;
        transition: background .15s ease, border-color .15s ease;
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] summary p {
        color: #a9c3d0; font-size: .85rem; font-weight: 600;
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] summary:hover {
        background: rgba(90,173,191,.09);
        border-color: rgba(145,220,234,.20);
    }
    section[data-testid="stSidebar"] details[open] > summary {
        background: rgba(63,133,153,.09);
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"]:has(button[kind="primary"]) summary {
        background: rgba(14,184,166,.10);
        border-color: rgba(36,212,190,.25);
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"]:has(button[kind="primary"]) summary p {
        color: #83e7da;
    }
    section[data-testid="stSidebar"] [data-testid="stExpanderDetails"] {
        padding: .3rem 0 .3rem .45rem;
        margin: .15rem 0 .25rem .5rem;
        border-left: 1px solid rgba(125,199,215,.23);
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] .stButton > button {
        min-height: 42px;
        padding: .55rem .6rem;
        gap: .55rem;
    }
    section[data-testid="stSidebar"] [data-testid="stExpander"] .stButton > button p {
        font-size: .85rem;
        text-align: left;
        line-height: 1.35;
    }
    section[data-testid="stSidebar"] .stPopover > button {
        background: rgba(33,74,91,.28);
        border: 1px solid rgba(145,220,234,.25);
        border-radius: 11px;
        color: #d8ebf3;
        box-shadow: inset 0 1px 0 rgba(225,252,255,.06);
    }
    section[data-testid="stSidebar"] .st-key-sidebar_operator button,
    section[data-testid="stSidebar"] .st-key-sidebar_logout button,
    section[data-testid="stSidebar"] .st-key-sidebar_workspace [data-testid="stExpander"] > details > summary {
        min-height: 44px;
        padding: .6rem .75rem;
        border: 1px solid rgba(145,220,234,.30);
        border-radius: 11px;
        background: linear-gradient(135deg, rgba(88,157,177,.18), rgba(9,29,42,.5));
        box-shadow: inset 0 1px 0 rgba(220,250,255,.09);
        color: #d8ebf3;
        justify-content: flex-start;
    }
    section[data-testid="stSidebar"] .st-key-sidebar_operator button:hover,
    section[data-testid="stSidebar"] .st-key-sidebar_logout button:hover {
        background: rgba(14,184,166,.15);
        border-color: rgba(36,212,190,.55);
    }

    .efl-sidebar-brand {
        padding: 0 0 10px;
        margin-bottom: 4px;
        border-bottom: 1px solid rgba(150, 190, 210, 0.18);
        display: flex;
        align-items: center;
        gap: .75rem;
    }
    .efl-sidebar-brand img { width: 48px; height: 48px; object-fit: contain; flex: none; }
    .efl-sidebar-brand .brand-title { color:#eef4fa; font-size:1rem; font-weight:650; line-height:1.35; }
    .efl-sidebar-brand .brand-caption { display:block; color:#a8b8ca; font-size:.7rem; margin-top:.2rem; }

    .efl-sidebar-brand strong {
        display: block;
        color: #eef4fa;
        font-size: 38px;
        letter-spacing: 2px;
    }

    .efl-sidebar-brand span {
        color: #a8b8ca;
        font-size: 16px;
    }

    /* Compact desktop density at normal browser zoom. Keep mobile text larger. */
    @media (min-width: 901px) {
        html { font-size: 13px !important; }
        section[data-testid="stSidebar"] {
            width: 242px !important;
            min-width: 242px !important;
        }
        section[data-testid="stSidebar"] .stButton > button {
            min-height: 42px;
        }
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary {
            min-height: 40px;
        }
        .efl-sidebar-brand img { width: 48px; height: 48px; }
        .efl-sidebar-brand .brand-title { font-size: 14px; }
        .efl-sidebar-brand .brand-caption { font-size: 10px; }
        [data-testid="stMain"] .stButton > button,
        [data-testid="stMain"] .stDownloadButton > button {
            min-height: 40px;
        }
    }
    @media (max-width: 900px) {
        html { font-size: 16px !important; }
    }
    </style>
    """, unsafe_allow_html=True)

    allowed_pages = {page for _, pages in groups for page in pages}

    def nav_button(page_name, label):
        if page_name not in allowed_pages:
            return
        if st.button(
            label,
            icon=":material/" + {
                "Dashboard": "space_dashboard", "ASN Register": "list_alt",
                "ASN Upload": "upload_file", "Inventory": "inventory_2",
                "Discrepancies": "error_outline", "AX GRN": "task_alt",
                "Pending List": "assessment", "Reconciliation": "compare_arrows",
                "Attachments": "attach_file", "Email": "mail",
                "Search": "search", "Setup": "settings",
                "Data Manager": "database", "Maintenance": "build",
            }.get(page_name, "apps") + ":",
            key=f"sidebar_nav_{page_name}",
            use_container_width=True,
            type="primary" if session["page"] == page_name else "secondary",
        ):
            session["page"] = page_name
            st.rerun()

    with st.sidebar:
        st.markdown(f"""
        <div class="efl-sidebar-brand">
            <img src="{assets.company_logo_data_uri()}" alt="EFL company logo">
            <div><div class="brand-title">Receiving Control</div>
            <span class="brand-caption">ASN &amp; GRN workspace</span></div>
        </div>
        """, unsafe_allow_html=True)

        primary = [
            ("Dashboard", "Overview"),
            ("ASN Register", "ASN Register"),
            ("ASN Upload", "Upload ASN"),
            ("Inventory", "Inventory"),
            ("Discrepancies", "Discrepancies"),
            ("AX GRN", "AX Posting"),
            ("Pending List", "Reports & Pending"),
        ]
        for page_name, label in primary:
            nav_button(page_name, label)

        sections = [
            ("More tools", [
                ("Reconciliation", "Manual reconciliation"),
                ("Attachments", "Attachments"),
                ("Email", "Discrepancy email"),
                ("Search", "Search"),
            ]),
            ("Administration", [
                ("Setup", "Settings"),
                ("Data Manager", "Data Manager"),
                ("Maintenance", "Maintenance"),
            ]),
        ]
        for title, entries in sections:
            visible = [(p, label) for p, label in entries if p in allowed_pages]
            if visible:
                with st.expander(title, expanded=any(
                    session["page"] == p for p, _ in visible
                )):
                    for page_name, label in visible:
                        nav_button(page_name, label)
