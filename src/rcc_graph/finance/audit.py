"""The standalone DIT revenue audit: one expandable line per month, every session traceable to a row."""

from __future__ import annotations

import calendar
from datetime import date
from html import escape
from importlib.resources import files
from typing import Any

from rcc_graph.core.graph import KnowledgeGraph
from rcc_graph.core.text import money
from rcc_graph.finance.calculator import Calculation, calculate

_DOCUMENT = (
    '<!doctype html><html lang="en"><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>DIT webinar revenue audit</title>'
    '<body style="margin:0;background:#f2f5f7">{body}</body></html>'
)


def render_audit(graph: KnowledgeGraph, as_of: date) -> str:
    result = calculate(graph, Calculation(metric="ytd_return", product="DIT", as_of=as_of))
    css = files("rcc_graph.finance").joinpath("templates/audit.css").read_text(encoding="utf-8")
    body = f"<style>\n{css}    </style>" + _main(graph, as_of, result)
    return _DOCUMENT.format(body=body)


def _usd(amount: int | None) -> str:
    return "—" if amount is None else money(amount)


def _months(graph: KnowledgeGraph, result: dict[str, Any]) -> str:
    peak = max([1] + [bucket["combined_cents"] or 0 for bucket in result["months"].values()])
    lines = []
    for month, bucket in result["months"].items():
        sessions = sorted(
            (s for s in result["sessions"] if s["day"].startswith(month)),
            key=lambda s: graph.nodes[s["event_key"]]["name"],
            reverse=True,
        )
        reported, provisional = (
            max((bucket[key] or 0) / peak * 100, 0) for key in ("reported_cents", "provisional_cents")
        )
        rows = "".join(_session_row(graph, s) for s in sessions)
        lines.append(
            f"<details><summary><strong>{calendar.month_name[int(month[-2:])]}</strong>"
            f'<span class="meter"><i style="width:{reported:.3f}%"></i>'
            f'<b style="width:{provisional:.3f}%"></b></span><span>{_usd(bucket["reported_cents"])}</span>'
            f'<span class="pending">{_usd(bucket["provisional_cents"])}</span>'
            f"<strong>{_usd(bucket['combined_cents'])}</strong></summary>"
            f'<div class="more"><p>{bucket["reported_sessions"]} reported sessions · '
            f"{bucket['provisional_sessions']} provisional sessions</p>"
            "<table><thead><tr><th>Session · ET</th><th>Selection</th><th>Sheet and reference</th><th>Amount</th></tr>"
            f"</thead><tbody>{rows}</tbody></table></div></details>"
        )
    return "".join(lines)


def _session_row(graph: KnowledgeGraph, session: dict[str, Any]) -> str:
    when = graph.nodes[session["event_key"]]["name"].split(" · ")[-1]
    tab = graph.tabs.get(session["evidence"].split(".R")[0], {})
    style = "pending" if session["provisional"] else "done"
    return (
        f'<tr><td>{escape(when)}</td><td class="{style}">{escape(session["selection"].capitalize())}</td>'
        f"<td>{escape(tab.get('name', ''))} · {escape(session['evidence'])}</td>"
        f"<td>{_usd(session['amount_cents'])}</td></tr>"
    )


def _disagreements(graph: KnowledgeGraph, as_of: date) -> str:
    alerts = [
        c
        for c in graph.conflicts
        if c.get("product") == "DIT"
        and c["reason"] == "reported vs tracker"
        and str(as_of.year) <= c["day"] <= str(as_of)
    ]
    return "".join(
        f"<tr><td>{escape(c['day'])}</td><td>{escape(c['ref'])}</td><td>{_usd(c['reported'])}</td>"
        f"<td>{escape(c['other'])}</td><td>{_usd(c['estimated'])}</td></tr>"
        for c in sorted(alerts, key=lambda c: c["day"])
    )


def _main(graph: KnowledgeGraph, as_of: date, result: dict[str, Any]) -> str:
    t, v = result["total"], result["returns"]
    coverage = " ".join(w for w in v["warnings"] if not w.startswith("Missing"))
    gaps = " ".join(w for w in v["warnings"] if w.startswith("Missing"))
    return f"""<main class="rcca"><div class="row cap top"><span>RCC &nbsp; / &nbsp; DIT &nbsp; / &nbsp; Internal</span><span>As of {as_of}</span></div>
    <h1>Daily Income Trader webinar revenue</h1>
    <p>Reported gross covers sessions through {t["last_reported"] or "—"}. The latest selected session is {t["last_available"] or "—"}. Dates refer to webinars, not purchases.</p>
    <div class="cards">
    <div class="box dark"><div class="cap">Reported gross</div><div class="amount">{_usd(t["reported_cents"])}</div><p>{t["reported_sessions"]:,} supported reports</p></div>
    <div class="box"><div class="cap pending">Provisional only</div><div class="amount pending">{_usd(t["provisional_cents"])}</div><p>{t["provisional_sessions"]:,} sessions pending confirmation</p></div>
    <div class="box"><div class="cap">Combined view</div><div class="amount">{_usd(t["combined_cents"])}</div><p>Includes provisional values</p></div></div>
    <div class="box"><h2>Monthly breakdown · USD</h2><p>Select a month to inspect every contributing session and its source row. A dash means no selected values in that category.</p>
    <div class="scroll"><div class="months"><div class="head"><span>Month</span><span>Relative to peak</span><span class="done">Reported</span><span class="pending">Provisional</span><span>Combined</span></div>
    {_months(graph, result)}</div></div></div>
    <div class="twos"><div class="box"><h2>Year-to-date ROI</h2>
    <p><b>{v["roi_ytd"] or "Unavailable"}</b> · {v["matched_days"]} of {v["expected_days"]} dates have both inputs.</p>
    <p>Matched dates only · {_usd(v["matched_net_cents"])} net revenue and {_usd(v["matched_spend_cents"])} spend. Subtracting spend before dividing by spend gives <b>{v["matched_roi"] or "—"}</b>. The workbook's net-to-spend ratio is {v["matched_sheet_ratio"] or "—"}.</p></div>
    <div class="box"><h2>Year-over-year gross growth</h2><p><b>{v["gross_growth_ytd"] or "Unavailable"}</b> · Comparison through {v["prior_window_end"]}.</p>
    <p>{escape(coverage or "Both periods passed the coverage checks.")}</p><p>{escape(gaps)}</p></div></div>
    <div class="box"><h2>Reported and estimated amounts that disagree</h2><p>Each product, webinar date and local time contributes once. Expand a month above to see the selected value.</p>
    <div class="scroll"><table><thead><tr><th>Session date</th><th>Reporting row</th><th>Reported</th><th>Tracking row</th><th>Estimate</th></tr></thead><tbody>{_disagreements(graph, as_of)}</tbody></table></div></div>
    <div class="box notes"><h2>How to trace a figure</h2>
    <p>B01 is DIT Live Webinars. Its Summary Webinar Stats tab adds Cart and Phone amounts from Breakdown Sales, matched by webinar date, session and speaker. The latest attributed sales cover {graph.latest.get("attribution_inputs", "—")}. Latest ledger purchase date · {graph.latest.get("ledger", "—")}.</p>
    <p>B05 is 2026 Webinar Tracking. Its monthly tabs supply estimated cart and telesales revenue. The DIT import repeats {graph.logs["identical DIT mirror sessions"]:,} matching reports. These copies add no extra revenue.</p>
    <p>Use locate("B01.T003.R1026") in the companion notebook to open a source. This export is static. Run refresh() and rebuild the audit to include late updates. DIT UNL and non-webinar sales are outside this view.</p></div></main>"""
