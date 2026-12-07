"""Builds daily / weekly / monthly report messages: text, chart image and AI advice.

Layout follows a corporate financial report: title block, key figures against the
previous period, highlights, category breakdown, largest items, balance sheet
(monthly), work summary, analyst commentary. Tables are monospaced (<pre>) so the
columns line up in Telegram on a phone."""
from __future__ import annotations

import calendar
import html
import logging
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from . import ai, forecast as fc, services as sv
from .charts import delta_text, forecast_chart, pct_change, report_chart, work_chart
from .charts import _headline as headline, _short as short
from .models import AiInsight, User

log = logging.getLogger(__name__)
LABELS = {"day": "Daily", "week": "Weekly", "month": "Monthly", "year": "Annual"}
RULE = "━━━━━━━━━━━━━━━━━━━━"


@dataclass
class Report:
    text: str
    chart: bytes | None
    work_chart: bytes | None = None
    forecast_chart: bytes | None = None


# ---------- text helpers ----------

def num(v) -> str:
    """Report figure: thousands separators, decimals only for small amounts."""
    v = float(v)
    s = f"{abs(v):,.0f}" if abs(v) >= 1000 or v == int(v) else f"{abs(v):,.2f}"
    return ("-" if v < 0 else "") + s


def chg(cur, prev) -> str:
    ch = pct_change(float(cur), float(prev))
    if ch is None:
        return "new" if cur else "–"
    if abs(ch) < 0.05:
        return "0%"
    return f"{ch:+.1f}%" if abs(ch) < 10 else f"{ch:+.0f}%"


def table(rows: list[list[str]], align: str) -> str:
    """Monospaced table; align is one char per column: l or r."""
    widths = [max(len(r[i]) for r in rows) for i in range(len(align))]
    out = []
    for r in rows:
        cells = [c.ljust(w) if a == "l" else c.rjust(w) for c, w, a in zip(r, widths, align)]
        out.append("  ".join(cells).rstrip())
    return "<pre>" + html.escape("\n".join(out)) + "</pre>"


def cut(s: str, n: int) -> str:
    s = s or "—"
    return s if len(s) <= n else s[:n - 1] + "…"


def heading(n: int, title: str) -> str:
    return f"<b>{n} · {title}</b>"


def _month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _bounds(kind: str, today: date):
    """(start, end, prev_start, prev_end, complete). The previous period covers the same number of
    days when the current one is still running, so the comparison is like for like."""
    if kind == "month" and today.day == 1:
        today = today - timedelta(days=1)   # sent on the 1st: the whole month that just ended
    start, end, pstart, pend = sv.period_bounds(kind, today)
    complete = {"day": True, "week": (end - start).days == 6, "month": end == _month_end(end),
                "year": (end.month, end.day) == (12, 31)}[kind]
    if not complete:
        pend = min(pend, pstart + (end - start))
    return start, end, pstart, pend, complete


def _labels(kind: str, start: date, end: date, pstart: date, complete: bool):
    if kind == "day":
        return end.strftime("%A, %d %B %Y"), end.strftime("%d %b %Y"), "yesterday", "Yesterday"
    if kind == "week":
        return (f"Week {start.isocalendar()[1]}, {start.year}", f"{start:%d %b} – {end:%d %b %Y}",
                "last wk", "Previous week")
    if kind == "month":
        return (f"{start:%B %Y}" + ("" if complete else " (to date)"), f"{start:%d %b} – {end:%d %b %Y}",
                f"{pstart:%b}", f"{pstart:%B}" + ("" if complete else f" (1–{(end - start).days + 1})"))
    return (f"{start.year}" + ("" if complete else " (year to date)"), f"{start:%d %b} – {end:%d %b %Y}",
            f"{pstart.year}", f"{pstart.year}")


def _highlights(kind, cur, prev, prev_long, c) -> list[str]:
    """Plain-language headline points, computed (no AI needed)."""
    out = []
    e, pe = float(cur["expense"]), float(prev["expense"])
    ch = pct_change(e, pe)
    if kind == "day":
        if ch is not None and e:
            out.append(f"Spending {'up' if ch > 0 else 'down'} {abs(ch):.0f}% vs yesterday.")
    elif ch is not None and abs(ch) >= 1:
        moves = sorted(((float(cur["by_category"].get(k, 0)) - float(prev["by_category"].get(k, 0)), k)
                        for k in set(cur["by_category"]) | set(prev["by_category"])), reverse=ch > 0)
        drivers = [f"{html.escape(k)} ({'+' if d > 0 else '−'}{short(abs(d))})" for d, k in moves[:2]
                   if (d > 0) == (ch > 0) and abs(d) > 0]
        out.append(f"Spending {'up' if ch > 0 else 'down'} <b>{abs(ch):.0f}%</b> vs {prev_long}"
                   + (f", driven by {' and '.join(drivers)}." if drivers else "."))
    if kind != "day" and cur["income"]:
        if cur["net"] >= 0:
            out.append(f"Net savings of <b>{num(cur['net'])} {c}</b>, a savings rate of {cur['savings_rate']:.0f}%.")
        else:
            out.append(f"Expenses exceeded income by <b>{num(-cur['net'])} {c}</b>.")
    elif kind != "day" and e:
        out.append("No income recorded in this period.")
    if cur["by_category"] and e:
        name, amt = next(iter(cur["by_category"].items()))
        out.append(f"Largest category: {html.escape(name)}, {float(amt) / e * 100:.0f}% of spending.")
    return out


# ---------- report ----------

async def build_report(s: AsyncSession, user: User, kind: str, today: date | None = None,
                       with_ai: bool = True) -> Report:
    today = today or sv.local_today(user)
    kind = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}.get(kind, kind)
    start, end, pstart, pend, complete = _bounds(kind, today)
    cur = await sv.stats(s, user, start, end)
    prev = await sv.stats(s, user, pstart, pend)
    c = user.base_currency
    label = LABELS[kind]
    period, range_text, prev_short, prev_long = _labels(kind, start, end, pstart, complete)
    hdr_vs = {"day": "Yesterday", "week": "Prev wk"}.get(kind, prev_short)
    what = {"day": "today" if end == sv.local_today(user) else f"on {end:%d %b}", "week": "this week",
            "month": f"in {start:%B}", "year": f"in {start.year}"}[kind]

    lines = [f"📊 <b>{label.upper()} FINANCIAL REPORT</b>", f"<b>{period}</b>",
             f"<i>{range_text} · amounts in {c}</i>", RULE]
    sec = 0

    # 1 · Key figures
    sec += 1
    lines += ["", heading(sec, "Key figures")]
    if kind == "day":
        m_start = end.replace(day=1)
        mtd = await sv.stats(s, user, m_start, end)
        pm_start = (m_start - timedelta(days=1)).replace(day=1)
        pmtd = await sv.stats(s, user, pm_start, min(m_start - timedelta(days=1), pm_start + (end - m_start)))
        rows = [["", "Amount", "Change"],
                ["Spent", num(cur["expense"]), chg(cur["expense"], prev["expense"])],
                ["Income", num(cur["income"]), chg(cur["income"], prev["income"]) if cur["income"] else ""],
                ["Month to date", num(mtd["expense"]), chg(mtd["expense"], pmtd["expense"])],
                ["Daily average", num(float(mtd["expense"]) / mtd["days"]), ""]]
        lines.append(table(rows, "lrr"))
        lines.append(f"<i>Change: vs yesterday; month to date vs the same days of {pm_start:%B}.</i>")
    else:
        sr, psr = cur["savings_rate"], prev["savings_rate"]
        rows = [["", "Current", f"vs {hdr_vs}"],
                ["Income", num(cur["income"]), chg(cur["income"], prev["income"])],
                ["Expenses", num(cur["expense"]), chg(cur["expense"], prev["expense"])],
                ["Net savings", num(cur["net"]), chg(cur["net"], prev["net"]) if prev["net"] > 0 and cur["net"] > 0 else "–"],
                ["Savings rate", f"{sr:.1f}%" if sr is not None else "–",
                 f"{sr - psr:+.1f}pp" if sr is not None and psr is not None else "–"]]
        lines.append(table(rows, "lrr"))
        if not complete:
            lines.append(f"<i>Compared with the same number of days of {prev_long.split(' (')[0]}.</i>")

    # 2 · Highlights
    hl = _highlights(kind, cur, prev, prev_long.split(" (")[0].lower() if kind == "week" else prev_long.split(" (")[0], c)
    if hl and cur["count"]:
        sec += 1
        lines += ["", heading(sec, "Highlights")] + [f"• {h}" for h in hl]

    # 3 · Spending by category
    if cur["by_category"]:
        sec += 1
        lines += ["", heading(sec, "Spending by category")]
        items = list(cur["by_category"].items())
        if len(items) > 8:
            items = items[:7] + [("All other", sum(v for _, v in items[7:]))]
        total = float(cur["expense"]) or 1
        if kind == "day":
            rows = [["Category", "Amount", "Share"]] + [
                [cut(n, 14), num(a), f"{float(a) / total * 100:.0f}%"] for n, a in items]
            rows.append(["Total", num(cur["expense"]), "100%"])
            lines.append(table(rows, "lrr"))
        else:
            shown = {n for n, _ in items}
            rest = sum(v for n, v in prev["by_category"].items() if n not in shown)
            rows = [["Category", "Amount", f"vs {hdr_vs}"]] + [
                [cut(n, 14), num(a), chg(a, rest if n == "All other" else prev["by_category"].get(n, 0))]
                for n, a in items]
            rows.append(["Total", num(cur["expense"]), chg(cur["expense"], prev["expense"])])
            lines.append(table(rows, "lrr"))

    # 4 · Largest expenses
    if kind != "day" and cur["top"]:
        sec += 1
        lines += ["", heading(sec, "Largest expenses")]
        rows = [[d.strftime("%d %b"), cut(w, 16), num(a)] for a, w, d in cur["top"][:5]]
        lines.append(table(rows, "llr"))

    # 5 · Balance sheet (month / year)
    nw = None
    balance_tiles = None
    if kind in ("month", "year"):
        nw = await sv.net_worth(s, user)
        opening = await sv.snapshot_on_or_before(s, user, start - timedelta(days=1))
        sec += 1
        lines += ["", heading(sec, "Balance sheet")]
        rows = [["Total assets", num(nw.assets)], ["Liabilities", num(-nw.liabilities) if nw.liabilities else "0"],
                ["Net worth", num(nw.net)]]
        if opening:
            delta = nw.net - opening.net_worth
            rows.append([f"Change since {opening.day:%d %b}", f"{'+' if delta >= 0 else ''}{num(delta)}"])
        lines.append(table(rows, "lr"))
        lines.append("<i>Net worth as of today.</i>")
        balance_tiles = [
            {"label": "Total assets", "value": headline(float(nw.assets)), "bar": NAVY_BAR, "note": "As of today"},
            {"label": "Liabilities", "value": headline(float(nw.liabilities)), "bar": NAVY_BAR, "note": "Loans and cards"},
            {"label": "Net worth", "value": headline(float(nw.net)), "bar": NAVY_BAR,
             "delta": delta_text(float(nw.net), float(opening.net_worth), higher_is_better=True,
                                 vs=f"{opening.day:%d %b}", absolute=True) if opening else None,
             "note": None if opening else "No earlier record yet"},
        ]

    # 6 · Work
    work = pw = None
    if kind in ("week", "month"):
        work = await sv.work_stats(s, user, start, end)
        if work["days"]:
            pw = await sv.work_stats(s, user, pstart, pend)
            sec += 1
            lines += ["", heading(sec, "Work")]
            rows = [["Days worked", str(work["days"]), chg(work["days"], pw["days"]) if pw["days"] else ""],
                    ["Hours", sv.fmt_hours(work["minutes"]), chg(work["minutes"], pw["minutes"]) if pw["minutes"] else ""]]
            if work["earned"]:
                rows.append(["Earned", num(work["earned"]), chg(work["earned"], pw["earned"]) if pw["earned"] else ""])
                if work["extra_pay"]:
                    rows.append(["  of which extra", num(work["extra_pay"]), ""])
                if work["minutes"]:
                    rows.append(["Per hour", num(work["earned"] * 60 / work["minutes"]), ""])
            rows.append(["Received", num(work["received_pay"]) if work["received_pay"] else f"{work['paid_days']} d", ""])
            rows.append(["Outstanding", num(work["waiting_pay"]) if work["waiting_pay"] else f"{work['waiting_days']} d", ""])
            lines.append(table(rows, "lrr"))
            if work["default_hours_days"]:
                n = work["default_hours_days"]
                lines.append(f"<i>{n} day{'s' if n != 1 else ''} without hours counted as 07:00–17:00.</i>")
            if work["by_client"]:
                rows = [["Person", "Days", "Earned", "Unpaid"]] + [
                    [cut(cl["client"] or "No person", 12), str(cl["days"]),
                     num(cl["earned"]) if cl["earned"] else sv.fmt_hours(cl["minutes"]),
                     num(cl["waiting_pay"]) if cl.get("waiting_pay") else (f"{cl['waiting_days']} d" if cl["waiting_days"] else "–")]
                    for cl in work["by_client"][:6]]
                lines.append(table(rows, "lrrr"))
    if cur["count"] == 0:
        lines += ["", f"No transactions recorded {what}. Send something like <code>12 coffee</code>."]

    # 7 · Forecast: what the records say comes next
    fcast = None
    try:
        fcast = await fc.build_forecast(s, user, max(today, end))
    except Exception:  # a forecast must never stop the report itself
        log.exception("forecast failed")
    if fcast and fcast.get("has_data") and fcast.get("month"):
        rows, points, note = fc.report_rows(fcast, kind)
        sec += 1
        lines += ["", heading(sec, "Forecast"), table([["", f"Expected ({c})"]] + rows, "lr")]
        if points:
            lines += ["", "<b>What the data says</b>"] + [f"• {html.escape(p)}" for p in points]
        lines.append(f"<i>{html.escape(note)} More: /forecast</i>")

    # 8 · Analyst commentary (AI)
    if with_ai and ai.enabled() and cur["count"] > 0:
        try:
            extra = {}
            if nw is not None:
                extra = {"net_worth": float(nw.net), "assets": float(nw.assets),
                         "liabilities": float(nw.liabilities)}
            if fcast and fcast.get("has_data"):
                extra["forecast"] = fcast["conclusions"]
            ins = await ai.insights(sv.stats_for_ai(cur, prev, extra), f"{label} ({range_text})")
            sec += 1
            lines += ["", heading(sec, "Analyst commentary"), html.escape(ins.summary)]
            if ins.observations:
                lines += ["", "<b>Observations</b>"] + [f"• {html.escape(o)}" for o in ins.observations[:4]]
            if ins.suggestions:
                lines += ["", "<b>Recommendations</b>"] + [f"{i}. {html.escape(x)}" for i, x in
                                                          enumerate(ins.suggestions[:3], 1)]
            s.add(AiInsight(user_id=user.id, period_start=start, period_end=end, summary=ins.summary,
                            details=ins.model_dump()))
        except ai.AiError as e:
            log.warning("AI insight failed: %s", e)
            lines += ["", f"<i>Commentary unavailable: {html.escape(str(e))}</i>"]

    generated = f"Prepared {sv.local_today(user):%d %b %Y}"
    lines += ["", RULE, f"<i>{generated} · Charts above · Open the dashboard for detail.</i>"]

    # ---------- chart page ----------
    if kind == "day":
        trend, trend_prev = mtd, pmtd
        trend_label, trend_prev_label = f"{m_start:%B} to date", f"{pm_start:%B}, same days"
        trend_caption = f"{m_start:%d %b} – {end:%d %b}"
    elif kind == "week":
        trend, trend_prev, trend_label, trend_prev_label, trend_caption = cur, prev, "", "", ""
    else:
        trend, trend_prev = cur, prev
        trend_label, trend_prev_label = period.replace(" (to date)", "").replace(" (year to date)", ""), prev_long
        trend_caption = f"{start:%d %b} – {end:%d %b}"
    if kind == "day":
        tiles = [
            {"label": "Spent today", "value": headline(float(cur["expense"])),
             "delta": delta_text(float(cur["expense"]), float(prev["expense"]), higher_is_better=False, vs="yesterday")},
            {"label": "Income today", "value": headline(float(cur["income"])), "bar": GOOD_BAR,
             "note": f"{headline(float(mtd['income']))} this month"},
            {"label": "Month to date", "value": headline(float(mtd["expense"])),
             "delta": delta_text(float(mtd["expense"]), float(pmtd["expense"]), higher_is_better=False,
                                 vs=f"{pm_start:%b}")},
            {"label": "Daily average", "value": headline(float(mtd["expense"]) / mtd["days"]),
             "note": f"over {mtd['days']} day{'s' if mtd['days'] != 1 else ''}"},
        ]
    else:
        sr, psr = cur["savings_rate"], prev["savings_rate"]
        tiles = [
            {"label": "Income", "value": headline(float(cur["income"])), "bar": GOOD_BAR,
             "delta": delta_text(float(cur["income"]), float(prev["income"]), higher_is_better=True, vs=prev_short)},
            {"label": "Expenses", "value": headline(float(cur["expense"])),
             "delta": delta_text(float(cur["expense"]), float(prev["expense"]), higher_is_better=False, vs=prev_short)},
            {"label": "Net savings", "value": headline(float(cur["net"])),
             "bar": GOOD_BAR if cur["net"] >= 0 else BAD_BAR,
             "delta": delta_text(float(cur["net"]), float(prev["net"]), higher_is_better=True, vs=prev_short,
                                 absolute=True)},
            {"label": "Savings rate", "value": f"{sr:.1f}%" if sr is not None else "–",
             "bar": GOOD_BAR if (sr or 0) >= 0 else BAD_BAR,
             "delta": delta_text(sr, psr, higher_is_better=True, vs=prev_short, points=True)},
        ]
    spec = {
        "kind": kind, "title": f"{label} financial report", "period": period, "range": range_text, "currency": c,
        "cur": cur, "prev": prev, "trend": trend, "trend_prev": trend_prev,
        "trend_label": trend_label, "trend_prev_label": trend_prev_label, "trend_caption": trend_caption,
        "cur_label": {"day": "Today", "week": "This week"}.get(kind, trend_label),
        "prev_label": {"day": "Yesterday", "week": "Previous week"}.get(kind, prev_long),
        "prev_short": prev_short, "what": what, "tiles": tiles, "balance": balance_tiles,
        "category_caption": (f"{num(cur['expense'])} {c} total" if kind == "day"
                             else f"{num(cur['expense'])} {c} total · tick = {prev_long}"),
        "footer": f"{generated} · Personal finance report",
    }
    chart = report_chart(spec)
    wchart = None
    if work and work["days"]:
        wchart = work_chart(work, {"period": period, "range": range_text, "currency": c, "prev_work": pw,
                                   "prev_short": prev_short, "prev_label": spec["prev_label"], "footer": spec["footer"]})
    fchart = None
    if fcast and fcast.get("has_data") and fcast.get("month"):
        try:
            fchart = forecast_chart(fcast, spec["footer"])
        except Exception:
            log.exception("forecast chart failed")
    return Report("\n".join(lines), chart, wchart, fchart)


GOOD_BAR, BAD_BAR, NAVY_BAR = "#1aab40", "#d64554", "#12239e"  # Power BI theme accents
