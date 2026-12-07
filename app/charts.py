"""Report images laid out like a Power BI dashboard: a report canvas with a title bar and
slicer chips, KPI cards, and white visual tiles (line, donut, clustered bars, columns, matrix).
The interactive version lives in the Mini App."""
from __future__ import annotations

import io
import logging
from datetime import date, timedelta
from itertools import accumulate

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Rectangle  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)  # "no bold weight" notes for fallback fonts

# ---------- design tokens (Power BI default theme) ----------
CANVAS = "#f3f2f1"      # report page background
CARD = "#ffffff"        # visual background
BORDER = "#e1dfdd"
SHADOW = "#d6d4d2"
INK = "#252423"         # titles and values
MUTED = "#605e5c"       # labels, axis ticks
GRID = "#edebe9"
BRAND = "#118dff"       # current period
PREV_C = "#12239e"      # previous period
GOOD, BAD = "#1aab40", "#d64554"
PALETTE = ["#118dff", "#12239e", "#e66c37", "#6b007b", "#e044a7", "#744ec2", "#d9b300", "#d64550",
           "#197278", "#1aab40"]

W = 13.33        # canvas width, inches (16:9 like a Power BI page)
DPI = 150        # 2000 px wide
M = 0.22         # outer margin
G = 0.16         # gap between visuals


def _pick_fonts() -> list[str]:
    """Main typeface first, then fonts that cover Korean, Chinese and Japanese names
    (matplotlib falls back glyph by glyph through this list), then DejaVu Sans."""
    have = {f.name for f in font_manager.fontManager.ttflist}
    main = next((n for n in ("Segoe UI", "Inter", "Helvetica Neue", "Arial", "Liberation Sans") if n in have), None)
    cjk = [n for n in ("NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic", "Apple SD Gothic Neo",
                       "WenQuanYi Zen Hei", "Droid Sans Fallback") if n in have]
    return ([main] if main else []) + cjk + ["DejaVu Sans"]


plt.rcParams.update({
    "font.family": _pick_fonts(),
    "font.size": 9,
    "axes.edgecolor": BORDER,
    "axes.labelcolor": MUTED,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.unicode_minus": True,
})


# ---------- number formatting ----------

def _short(v: float) -> str:
    """Axis / label style: 1.2M, 640k, 85."""
    a = abs(v)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if a >= div:
            return f"{v / div:.1f}".rstrip("0").rstrip(".") + suf
    return f"{v:,.0f}" if a >= 100 or v == int(v) else f"{v:,.2f}"


def _headline(v: float) -> str:
    """KPI tile style: full figure below ten million, then 10.16M."""
    a = abs(v)
    if a >= 1e9:
        s = f"{a / 1e9:.2f}B"
    elif a >= 1e7:
        s = f"{a / 1e6:.2f}M"
    elif a >= 100 or a == int(a):
        s = f"{a:,.0f}"
    else:
        s = f"{a:,.2f}"
    return ("−" if v < 0 else "") + s


def pct_change(cur: float, prev: float) -> float | None:
    if not prev:
        return None
    return (cur - prev) / abs(prev) * 100


def _pct(ch: float) -> str:
    return f"{abs(ch):.1f}%" if abs(ch) < 10 else f"{abs(ch):.0f}%"


def delta_text(cur: float, prev: float, *, higher_is_better: bool, vs: str,
               points: bool = False, absolute: bool = False) -> tuple[str, str]:
    """('▲ 12% vs Sep', color) for a KPI tile. absolute: show the change as an amount
    (for figures that can be negative, like net savings or net worth)."""
    if absolute:
        ch = cur - prev
        txt = _headline(abs(ch))
    elif points:
        if cur is None or prev is None:
            return f"no comparison", MUTED
        ch = cur - prev
        txt = f"{abs(ch):.1f} pp"
    else:
        ch = pct_change(cur, prev)
        if ch is None:
            return ("new vs " + vs) if cur else f"— vs {vs}", MUTED
        txt = _pct(ch) if abs(ch) < 1000 else ">999%"
    if abs(ch) < 0.05:
        return f"■ flat vs {vs}", MUTED
    up = ch > 0
    color = GOOD if up == higher_is_better else BAD
    return f"{'▲' if up else '▼'} {txt} vs {vs}", color


# ---------- page layout ----------



# ---------- canvas ----------

class Canvas:
    """A report page. Positions are in inches from the top-left corner, like a report editor."""

    def __init__(self, height: float):
        self.H = height
        self.fig = plt.figure(figsize=(W, height), dpi=DPI, facecolor=CANVAS)

    def _rect(self, x, y, w, h):
        return [x / W, 1 - (y + h) / self.H, w / W, h / self.H]

    def blank(self, x, y, w, h):
        ax = self.fig.add_axes(self._rect(x, y, w, h))
        ax.set_axis_off()
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        return ax

    def card(self, x, y, w, h, title: str = "", subtitle: str = ""):
        """White visual with a soft shadow and a title. Returns (blank axes over the card, inner rect)."""
        sh = self.blank(x + 0.025, y + 0.035, w, h)
        sh.add_patch(Rectangle((0, 0), 1, 1, color=SHADOW, alpha=0.55, transform=sh.transAxes, lw=0))
        ax = self.blank(x, y, w, h)
        ax.add_patch(Rectangle((0, 0), 1, 1, fc=CARD, ec=BORDER, lw=0.8, transform=ax.transAxes))
        top = 0.12
        if title:
            ax.text(0.14 / w, 1 - 0.2 / h, title, fontsize=10.5, color=INK, weight="semibold", va="center")
            top = 0.4
            if subtitle:
                ax.text(1 - 0.14 / w, 1 - 0.2 / h, subtitle, fontsize=8, color=MUTED, va="center", ha="right")
        return ax, (x + 0.14, y + top, w - 0.28, h - top - 0.1)

    def plot_axes(self, rect, left=0.45, bottom=0.35, right=0.05, top=0.05):
        x, y, w, h = rect
        ax = self.fig.add_axes(self._rect(x + left, y + top, w - left - right, h - top - bottom))
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c8c6c4")
        ax.tick_params(axis="both", length=0, labelsize=8, pad=4)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        return ax

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.fig.savefig(buf, format="png", facecolor=CANVAS)
        plt.close(self.fig)
        return buf.getvalue()


# ---------- visuals ----------

def _title_bar(cv: Canvas, title: str, period: str, range_text: str, chips: list[tuple[str, str]]):
    ax = cv.blank(0, 0, W, 0.86)
    ax.add_patch(Rectangle((0, 0), 1, 1, color=CARD, transform=ax.transAxes, lw=0))
    ax.add_patch(Rectangle((0, 0), 1, 0.035, color=BRAND, transform=ax.transAxes, lw=0))
    ax.add_patch(Rectangle((M / W, 0.28), 0.06 / W, 0.5, color=BRAND, transform=ax.transAxes, lw=0))
    x = (M + 0.18) / W
    ax.text(x, 0.66, title, fontsize=17, weight="bold", color=INK, va="center")
    ax.text(x, 0.33, f"{period}  ·  {range_text}", fontsize=9.5, color=MUTED, va="center")
    # slicer chips on the right, like report filters
    cx = W - M
    for label, value in reversed(chips):
        cw = max(1.25, 0.075 * max(len(value), len(label)) + 0.45)
        cx -= cw
        chip = cv.blank(cx, 0.17, cw, 0.52)
        chip.text(0.07, 0.76, label, fontsize=7, color=MUTED, va="center")
        chip.add_patch(Rectangle((0.0, 0.0), 1, 0.52, fc=CARD, ec="#8a8886", lw=0.8, transform=chip.transAxes))
        chip.text(0.07, 0.26, value, fontsize=8.5, color=INK, va="center")
        chip.text(0.93, 0.26, "⌄", fontsize=9, color=MUTED, va="center", ha="right")
        cx -= 0.12


def _kpi(cv: Canvas, x, y, w, h, t: dict):
    ax, _ = cv.card(x, y, w, h)
    ax.add_patch(Rectangle((0, 1 - 0.05 / h), 1, 0.05 / h, color=t.get("bar", BRAND), transform=ax.transAxes, lw=0))
    size = 21 if len(t["value"]) <= 8 else 18 if len(t["value"]) <= 10 else 15
    ax.text(0.5, 0.6, t["value"], fontsize=size, color=INK, ha="center", va="center", weight="semibold")
    ax.text(0.5, 0.33, t["label"], fontsize=8.5, color=MUTED, ha="center", va="center")
    d = t.get("delta")
    if d:
        ax.text(0.5, 0.14, d[0], fontsize=8, color=d[1], ha="center", va="center",
                weight="semibold" if d[1] != MUTED else "normal")
    elif t.get("note"):
        ax.text(0.5, 0.14, t["note"], fontsize=8, color=MUTED, ha="center", va="center")


def _day_ticks(ax, days: list[date]):
    n = len(days)
    if n <= 7:
        ax.set_xticks(range(n))
        ax.set_xticklabels([d.strftime("%a %d") for d in days])
        return
    if n <= 31:
        step = 1 if n <= 10 else 2 if n <= 16 else 3 if n <= 24 else 4
        idx = list(range(0, n, step))
        ax.set_xticks(idx)
        ax.set_xticklabels([days[i].strftime("%d %b") if j == 0 else str(days[i].day) for j, i in enumerate(idx)])
        return
    idx = [i for i, d in enumerate(days) if d.day == 1]
    ax.set_xticks(idx)
    ax.set_xticklabels([days[i].strftime("%b") for i in idx])


def _legend(ax, handles, labels):
    ax.legend(handles, labels, frameon=False, fontsize=8, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(labels),
              labelcolor=INK, borderaxespad=0.1, handlelength=1.6, columnspacing=1.4)


def _line(cv: Canvas, rect, cur: dict, prev: dict | None, cur_label: str, prev_label: str):
    ax = cv.plot_axes(rect, left=0.5, top=0.32, right=0.5)
    days = list(cur["daily"].keys())
    spent = list(accumulate(float(v) for v in cur["daily"].values()))
    has_prev = prev and (prev["expense"] or prev["income"])
    p = list(accumulate(float(v) for v in prev["daily"].values())) if has_prev else []
    hs = []
    hs += ax.plot(range(len(spent)), spent, color=BRAND, lw=2.4)
    ax.fill_between(range(len(spent)), spent, color=BRAND, alpha=0.08, lw=0)
    if p:
        hs += ax.plot(range(len(p)), p, color=PREV_C, lw=1.6, ls=(0, (5, 3)))
    ax.plot([len(spent) - 1], [spent[-1]], "o", ms=6, color=BRAND, mec="white", mew=1.5, zorder=5)
    ax.annotate(_short(spent[-1]), (len(spent) - 1, spent[-1]), xytext=(7, 0), textcoords="offset points",
                fontsize=9, color=INK, weight="bold", va="center")
    if p and abs(p[-1] - spent[-1]) > max(p + spent) * 0.07:
        ax.annotate(_short(p[-1]), (len(p) - 1, p[-1]), xytext=(7, 0), textcoords="offset points",
                    fontsize=8.5, color=MUTED, va="center")
    ax.set_xlim(-0.3, max(len(spent), len(p)) - 0.7)
    ax.set_ylim(0, max(spent + p + [1]) * 1.12)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v)))
    ax.yaxis.set_major_locator(MaxNLocator(5))
    _day_ticks(ax, days)
    _legend(ax, hs, [cur_label] + ([prev_label] if p else []))


def _donut(cv: Canvas, rect, by_cat: dict, total_label: str):
    x, y, w, h = rect
    items = list(by_cat.items())
    if len(items) > 7:
        items = items[:6] + [("Other", sum(v for _, v in items[6:]))]
    vals = [float(v) for _, v in items]
    total = sum(vals) or 1
    d = min(h, w * 0.5)
    ax = cv.fig.add_axes(cv._rect(x, y + (h - d) / 2, d, d))
    ax.pie(vals, colors=PALETTE[:len(vals)], startangle=90, counterclock=False,
           wedgeprops={"width": 0.36, "edgecolor": "white", "linewidth": 1.6})
    ax.text(0, 0.1, _short(total), ha="center", va="center", fontsize=15, weight="semibold", color=INK)
    ax.text(0, -0.17, total_label, ha="center", va="center", fontsize=7.5, color=MUTED)
    lg = cv.blank(x + d + 0.12, y, w - d - 0.12, h)
    n = len(items)
    step = min(0.13, 0.92 / max(n, 1))
    y0 = 0.5 + step * (n - 1) / 2
    for i, ((name, v), col) in enumerate(zip(items, PALETTE)):
        yy = y0 - i * step
        lg.add_patch(Rectangle((0, yy - 0.025), 0.05, 0.05, color=col, transform=lg.transAxes, lw=0))
        lg.text(0.09, yy, name if len(name) <= 14 else name[:13] + "…", fontsize=8.5, color=INK, va="center")
        lg.text(1.0, yy, f"{float(v) / total * 100:.0f}%", fontsize=8.5, color=MUTED, va="center", ha="right")


def _clustered_bars(cv: Canvas, rect, cur: dict, prev: dict | None, cur_label: str, prev_label: str, n=6):
    names = list(cur["by_category"])[:n]
    ax = cv.plot_axes(rect, left=1.0, bottom=0.12, top=0.32, right=0.45)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.spines["bottom"].set_visible(False)
    a = [float(cur["by_category"][k]) for k in names]
    b = [float(prev["by_category"].get(k, 0)) for k in names] if prev and prev["expense"] else []
    hh = 0.38 if b else 0.6
    hs = [ax.barh([i - (hh / 2 if b else 0) for i in range(len(a))], a, hh, color=BRAND)]
    if b:
        hs.append(ax.barh([i + hh / 2 for i in range(len(b))], b, hh, color=PREV_C))
    for i, v in enumerate(a):
        ax.text(v, i - (hh / 2 if b else 0), f" {_short(v)}", va="center", fontsize=7.5, color=INK)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels([k if len(k) <= 13 else k[:12] + "…" for k in names], fontsize=8.5, color=INK)
    ax.set_ylim(max(len(a), 5) - 0.5, -0.6)  # thin bars even with one or two categories
    ax.set_xlim(0, max(a + b + [1]) * 1.2)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v)))
    ax.xaxis.set_major_locator(MaxNLocator(4))
    ax.tick_params(axis="x", labelsize=7.5)
    _legend(ax, hs, [cur_label] + ([prev_label] if b else []))


def _columns(cv: Canvas, rect, days: list[date], vals: list[float], prev_vals: list[float] | None,
             cur_label: str, prev_label: str, fmt=None):
    fmt = fmt or _short
    ax = cv.plot_axes(rect, left=0.45, top=0.32 if prev_vals else 0.12)
    n = len(days)
    if prev_vals:
        w = 0.38
        hs = [ax.bar([i - w / 2 for i in range(n)], vals, w, color=BRAND),
              ax.bar([i + w / 2 for i in range(len(prev_vals))], prev_vals, w, color=PREV_C)]
        _legend(ax, hs, [cur_label, prev_label])
    else:
        ax.bar(range(n), vals, 0.66, color=BRAND)
    if n <= 10:
        for i, v in enumerate(vals):
            if v:
                ax.annotate(fmt(v), (i - (0.19 if prev_vals else 0), v), xytext=(0, 2), textcoords="offset points",
                            ha="center", fontsize=7, color=INK)
    avg = sum(vals) / n if n else 0
    if avg and not prev_vals and n > 10:
        ax.axhline(avg, color=MUTED, lw=0.9, ls=(0, (3, 2)))
        ax.annotate(f"Avg {fmt(avg)}", (n - 0.5, avg), xytext=(0, 3), textcoords="offset points", ha="right",
                    fontsize=7.5, color=MUTED, bbox=dict(fc="white", ec="none", pad=1.2), zorder=6)
    ax.set_xlim(-0.6, n - 0.4)
    ax.set_ylim(0, max(vals + (prev_vals or []) + [1]) * 1.18)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
    ax.yaxis.set_major_locator(MaxNLocator(4))
    _day_ticks(ax, days)
    ax.tick_params(axis="x", labelsize=7.5)


def _matrix(cv: Canvas, rect, header: list[str], rows: list[list], colors: list[list] | None = None,
            widths: list[float] | None = None, bold_last: bool = False):
    """Power BI matrix: bold header with a rule, banded rows, numbers right-aligned."""
    x, y, w, h = rect
    ax = cv.blank(x, y, w, h)
    n = len(rows)
    rh = min(0.3, h / (n + 1))
    widths = widths or [0.4] + [0.6 / (len(header) - 1)] * (len(header) - 1)
    edges = [sum(widths[:i + 1]) for i in range(len(widths))]
    hy = 1 - (rh / 2) / h
    for j, t in enumerate(header):
        ax.text(0.02 if j == 0 else edges[j] - 0.02, hy, t, fontsize=8.5, weight="semibold", color=INK,
                ha="left" if j == 0 else "right", va="center")
    ax.plot([0, 1], [1 - rh / h] * 2, color="#8a8886", lw=0.9)
    for i, r in enumerate(rows):
        top = 1 - rh * (i + 1) / h
        yc = top - (rh / 2) / h
        if i % 2 == 1:
            ax.add_patch(Rectangle((0, top - rh / h), 1, rh / h, color="#f8f8f8", lw=0))
        last = bold_last and i == n - 1
        if last:
            ax.plot([0, 1], [top] * 2, color="#c8c6c4", lw=0.8)
        for j, v in enumerate(r):
            col = (colors[i][j] if colors and colors[i][j] else INK)
            ax.text(0.02 if j == 0 else edges[j] - 0.02, yc, str(v), fontsize=8.5, color=col,
                    ha="left" if j == 0 else "right", va="center", weight="semibold" if last else "normal")


def _chg(cur, prev, higher_is_better=True):
    ch = pct_change(float(cur), float(prev))
    if ch is None:
        return ("new" if cur else "–"), MUTED
    if abs(ch) < 0.05:
        return "0%", MUTED
    good = (ch > 0) == higher_is_better
    return f"{'▲' if ch > 0 else '▼'} {_pct(ch) if abs(ch) < 1000 else '>999%'}", GOOD if good else BAD


def _statement_matrix(cv, rect, cur, prev, cur_h, prev_h):
    def rate(st):
        return f"{st['savings_rate']:.1f}%" if st["savings_rate"] is not None else "–"
    lines = [("Income", "income", True), ("Expenses", "expense", False), ("Net savings", "net", True)]
    rows, colors = [], []
    for label, key, hib in lines:
        c, cc = _chg(cur[key], prev[key], hib) if key != "net" or (prev[key] > 0 and cur[key] > 0) else ("–", MUTED)
        rows.append([label, _short(float(cur[key])), _short(float(prev[key])), c])
        colors.append([None, None, MUTED, cc])
    sr, psr = cur["savings_rate"], prev["savings_rate"]
    if sr is not None and psr is not None:
        d = sr - psr
        c, cc = f"{'▲' if d > 0 else '▼'} {abs(d):.1f}pp", GOOD if d > 0 else BAD
    else:
        c, cc = "–", MUTED
    rows.append(["Savings rate", rate(cur), rate(prev), c])
    colors.append([None, None, MUTED, cc])
    rows.append(["Transactions", str(cur["count"]), str(prev["count"]), _chg(cur["count"], prev["count"])[0]])
    colors.append([None, None, MUTED, MUTED])
    _matrix(cv, rect, ["", cur_h, prev_h, "Δ"], rows, colors, widths=[0.37, 0.22, 0.22, 0.19])


# ---------- public ----------

def report_chart(r: dict) -> bytes | None:
    """Power BI-style dashboard image for a report. `r` comes from reports.build_report.
    None when there is nothing to draw."""
    cur, prev, trend, trend_prev = r["cur"], r["prev"], r["trend"], r.get("trend_prev")
    if not (cur["count"] or trend["expense"] or trend["income"]):
        return None
    kind = r["kind"]
    tiles = list(r["tiles"]) + [t for t in (r.get("balance") or []) if t["label"] in ("Net worth", "Total assets")]
    H = 0.86 + G + 1.15 + G + 2.75 + G + 2.55 + M
    cv = Canvas(H)
    chips = [("Period", r["period"]), ("Compare to", r["prev_label"]), ("Currency", r["currency"])]
    _title_bar(cv, r["title"].title(), r["period"], r["range"], chips)
    inner = W - 2 * M
    y = 0.86 + G
    kw = (inner - G * (len(tiles) - 1)) / len(tiles)
    for i, t in enumerate(tiles):
        _kpi(cv, M + i * (kw + G), y, kw, 1.15, t)
    y += 1.15 + G

    # row 2: trend (2/3) + donut (1/3)
    w3 = (inner - 2 * G) / 3
    big = 2 * w3 + G
    if kind == "week":
        days = list(cur["daily"])
        _, rect = cv.card(M, y, big, 2.75, "Spending by day", r["trend_caption"] or f"{r['cur_label']} vs {r['prev_label']}")
        _columns(cv, rect, days, [float(v) for v in cur["daily"].values()],
                 [float(v) for v in prev["daily"].values()][:len(days)] if prev["expense"] else None,
                 r["cur_label"], r["prev_label"])
    else:
        _, rect = cv.card(M, y, big, 2.75, "Cumulative spending", r["trend_caption"])
        _line(cv, rect, trend, trend_prev, r["trend_label"], r["trend_prev_label"])
    cat_src, cat_what = (cur, r["what"]) if cur["by_category"] else (trend, r["trend_label"].lower())
    _, rect = cv.card(M + big + G, y, w3, 2.75, "Spending by category", cat_what)
    if cat_src["by_category"]:
        _donut(cv, rect, cat_src["by_category"], "total spent")
    else:
        cv.blank(*rect).text(0.5, 0.5, f"No spending {r['what']}", ha="center", va="center", color=MUTED)
    y += 2.75 + G

    # row 3: clustered bars · columns · matrix
    _, rect = cv.card(M, y, w3, 2.55, "Top categories", f"vs {r['prev_short']}")
    if cat_src["by_category"]:
        _clustered_bars(cv, rect, cat_src, prev if cat_src is cur else None, r["cur_label"], r["prev_label"])
    if kind == "day":
        days = list(trend["daily"])
        _, rect = cv.card(M + w3 + G, y, w3, 2.55, "Daily spending", r["trend_label"])
        _columns(cv, rect, days, [float(v) for v in trend["daily"].values()], None, "", "")
    elif kind == "week":
        if not cur["income_by_category"] and cur["top"]:
            _, rect = cv.card(M + w3 + G, y, w3, 2.55, "Largest expenses", r["cur_label"].lower())
            _matrix(cv, rect, ["Date", "Item", "Amount"],
                    [[d.strftime("%a %d"), (wh or "—")[:16], f"{float(a):,.0f}"] for a, wh, d in cur["top"][:5]],
                    widths=[0.24, 0.46, 0.30])
        else:
            _, rect = cv.card(M + w3 + G, y, w3, 2.55, "Income by category", r["cur_label"].lower())
            if cur["income_by_category"]:
                _donut(cv, rect, cur["income_by_category"], "total income")
            else:
                cv.blank(*rect).text(0.5, 0.5, "No income this week", ha="center", va="center", color=MUTED)
    else:
        days = list(cur["daily"])
        _, rect = cv.card(M + w3 + G, y, w3, 2.55, "Daily spending", r["trend_label"])
        _columns(cv, rect, days, [float(v) for v in cur["daily"].values()], None, "", "")
    _, rect = cv.card(M + 2 * (w3 + G), y, w3, 2.55, "Income statement", r["currency"])
    _statement_matrix(cv, rect, cur, prev, {"day": "Today", "week": "This wk"}.get(kind, "Current"),
                      {"day": "Yest.", "week": "Prev wk"}.get(kind, r["prev_short"]))
    foot = cv.blank(M, H - M + 0.02, inner, M - 0.04)
    foot.text(0, 0.5, r["footer"], fontsize=7, color=MUTED, va="center")
    foot.text(1, 0.5, "Data: your bot records · interactive version: /dashboard", fontsize=7, color=MUTED,
              va="center", ha="right")
    return cv.png()


def work_chart(w: dict, r: dict) -> bytes | None:
    """Work dashboard: KPI cards, earnings (or hours) per day, share by person, matrix by person."""
    days = list(w["daily"].keys())
    by_pay = any(w.get("daily_pay", {}).values())
    vals = [float(w["daily_pay"][d]) for d in days] if by_pay else [m / 60 for m in w["daily"].values()]
    people = [c for c in w["by_client"] if c["minutes"] or c["days"] or c.get("earned")]
    c = r["currency"]
    rows_n = min(len(people), 6)
    H = 0.86 + G + 1.15 + G + 2.6 + G + 0.62 + 0.3 * (rows_n + 1) + M
    cv = Canvas(H)
    _title_bar(cv, "Work Summary", r["period"], r["range"],
               [("Period", r["period"]), ("Compare to", r.get("prev_label") or r["prev_short"]), ("Currency", c)])
    inner = W - 2 * M
    h, m = divmod(w["minutes"], 60)
    pw = r.get("prev_work") or {}
    tiles = [
        {"label": "Days worked", "value": str(w["days"]),
         "delta": delta_text(w["days"], pw.get("days", 0), higher_is_better=True, vs=r["prev_short"]) if pw else None},
        {"label": "Hours worked", "value": f"{h}:{m:02d}",
         "delta": delta_text(w["minutes"], pw.get("minutes", 0), higher_is_better=True, vs=r["prev_short"]) if pw else None},
        {"label": "Earned", "value": _headline(float(w["earned"])), "bar": GOOD,
         "delta": delta_text(float(w["earned"]), float(pw.get("earned", 0)), higher_is_better=True, vs=r["prev_short"]) if pw else None},
        {"label": "Average per hour", "value": _headline(float(w["earned"]) * 60 / w["minutes"]) if w["minutes"] and w["earned"] else "–"},
        {"label": "Received", "value": _headline(float(w["received_pay"])), "bar": GOOD,
         "note": f"{w['paid_days']} day{'s' if w['paid_days'] != 1 else ''} paid"},
        {"label": "Outstanding", "value": _headline(float(w["waiting_pay"])), "bar": BAD if w["waiting_pay"] else GOOD,
         "note": f"{w['waiting_days']} day{'s' if w['waiting_days'] != 1 else ''} waiting"},
    ]
    y = 0.86 + G
    kw = (inner - G * (len(tiles) - 1)) / len(tiles)
    for i, t in enumerate(tiles):
        _kpi(cv, M + i * (kw + G), y, kw, 1.15, t)
    y += 1.15 + G
    w3 = (inner - 2 * G) / 3
    big = 2 * w3 + G
    _, rect = cv.card(M, y, big, 2.6, "Earnings per day" if by_pay else "Hours per day",
                      f"{_headline(float(w['earned']))} {c}" if by_pay else f"{h}h {m:02d}m")
    _columns(cv, rect, days, vals, None, "", "", fmt=None if by_pay else (lambda v: f"{v:.1f}".rstrip("0").rstrip(".")))
    _, rect = cv.card(M + big + G, y, w3, 2.6, "Earned by person" if by_pay else "Hours by person")
    share = {(p["client"] or "No person"): (float(p["earned"]) if by_pay else p["minutes"] / 60) for p in people}
    if share and sum(share.values()):
        _donut(cv, rect, dict(sorted(share.items(), key=lambda x: -x[1])), "total" if by_pay else "hours")
    y += 2.6 + G
    mh = 0.52 + 0.3 * (rows_n + 1)
    _, rect = cv.card(M, y, inner, mh, "By person", "Outstanding = worked, not yet paid")
    rows, colors = [], []
    for p in people[:rows_n]:
        ph, pm = divmod(p["minutes"], 60)
        rows.append([p["client"] or "No person", str(p["days"]), f"{ph}:{pm:02d}" if p["minutes"] else "–",
                     f"{float(p['earned']):,.0f}" if p["earned"] else "–",
                     f"{float(p['waiting_pay']):,.0f}" if p.get("waiting_pay") else "–",
                     str(p["waiting_days"]) if p["waiting_days"] else "–"])
        colors.append([None, None, None, None, BAD if p.get("waiting_pay") else MUTED, None])
    _matrix(cv, rect, ["Person", "Days", "Hours", f"Earned ({c})", f"Outstanding ({c})", "Unpaid days"], rows, colors,
            widths=[0.3, 0.1, 0.12, 0.18, 0.18, 0.12])
    foot = cv.blank(M, H - M + 0.02, inner, M - 0.04)
    foot.text(0, 0.5, r["footer"], fontsize=7, color=MUTED, va="center")
    return cv.png()


def forecast_chart(f: dict, footer: str = "") -> bytes | None:
    """Forecast page: KPI cards, cumulative spending (actual, expected, 80% range), monthly
    spending with the next month's forecast and trend line, and the category outlook."""
    if not f.get("has_data") or not f.get("month"):
        return None
    m, c = f["month"], f["currency"]
    H = 0.86 + G + 1.15 + G + 2.75 + G + 2.55 + M
    cv = Canvas(H)
    conf = {"low": "Low", "medium": "Medium", "high": "High"}[f["confidence"]]
    _title_bar(cv, "Forecast", f"{m['label']} outlook", f"based on {f['history_days']} days of records",
               [("Confidence", conf), ("Method", "Weekday avg + bills"), ("Currency", c)])
    inner = W - 2 * M
    lm = f["last_month"]
    p = f["net_worth_path"]
    tiles = [
        {"label": f"{m['label']} spending (forecast)", "value": _headline(m["spend"]),
         "delta": delta_text(m["spend"], lm["expense"], higher_is_better=False, vs=lm["label"][:3]) if lm["complete"] and lm["expense"] else None,
         "note": f"{_headline(m['spend_low'])} – {_headline(m['spend_high'])}"},
        {"label": f"{m['label']} income (forecast)", "value": _headline(m["income"]), "bar": GOOD,
         "note": f"{_headline(m['earned'])} received so far"},
        {"label": "Expected savings", "value": _headline(m["net"]), "bar": GOOD if m["net"] >= 0 else BAD,
         "note": f"{m['savings_rate']:.0f}% of income" if m["savings_rate"] is not None else "no income expected"},
        {"label": "Net worth in 12 months", "value": _headline(p["in"][12]), "bar": PREV_C,
         "note": f"{'+' if p['monthly_change'] >= 0 else '−'}{_headline(abs(p['monthly_change']))} a month"},
    ]
    y = 0.86 + G
    kw = (inner - G * (len(tiles) - 1)) / len(tiles)
    for i, t in enumerate(tiles):
        _kpi(cv, M + i * (kw + G), y, kw, 1.15, t)
    y += 1.15 + G

    # row 2: cumulative spending this month (2/3) + monthly bars with the forecast (1/3)
    w3 = (inner - 2 * G) / 3
    big = 2 * w3 + G
    path = m["path"]
    _, rect = cv.card(M, y, big, 2.75, "Spending this month: actual and expected",
                      f"{m['days_left']} day{'s' if m['days_left'] != 1 else ''} left · shaded = likely range")
    ax = cv.plot_axes(rect, left=0.5, top=0.32, right=0.75)
    act, exp, lo, hi = path["actual"], path["expected"], path["low"], path["high"]
    n_act = len(act)
    xs_e = list(range(n_act - 1, n_act + len(exp)))
    hs = ax.plot(range(n_act), act, color=BRAND, lw=2.4)
    ax.fill_between(range(n_act), act, color=BRAND, alpha=0.08, lw=0)
    labels = ["Actual"]
    if exp:
        hs += ax.plot(xs_e, [act[-1]] + exp, color=BRAND, lw=1.8, ls=(0, (4, 2.5)))
        ax.fill_between(xs_e, [act[-1]] + lo, [act[-1]] + hi, color=BRAND, alpha=0.14, lw=0)
        labels.append("Expected")
        ax.plot([xs_e[-1]], [exp[-1]], "o", ms=6, color=BRAND, mec="white", mew=1.5, zorder=5)
        ax.annotate(_short(exp[-1]), (xs_e[-1], exp[-1]), xytext=(7, 0), textcoords="offset points",
                    fontsize=9, color=INK, weight="bold", va="center")
    ax.plot([n_act - 1], [act[-1]], "o", ms=5, color=BRAND, mec="white", mew=1.2, zorder=5)
    if path["last_month_total"]:
        hs.append(ax.axhline(path["last_month_total"], color=PREV_C, lw=1.1, ls=(0, (2, 2))))
        labels.append(f"{lm['label']} total")
    total_days = n_act + len(exp)
    ax.set_xlim(-0.3, total_days - 0.7)
    ax.set_ylim(0, max(act + hi + [path["last_month_total"] or 0, 1]) * 1.12)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v)))
    ax.yaxis.set_major_locator(MaxNLocator(5))
    start = path["start"]
    _day_ticks(ax, [start + timedelta(days=i) for i in range(total_days)])
    _legend(ax, hs, labels)

    _, rect = cv.card(M + big + G, y, w3, 2.75, "Monthly spending", f"+ {f['next_month']['label']} forecast")
    ax = cv.plot_axes(rect, left=0.45, top=0.12)
    t = f.get("trend")
    vals = [(mm.strftime("%b"), v) for mm, v, _ in (t["values"] if t else [])]
    vals.append((m["label"][:3], m["spend"]))
    vals.append((f["next_month"]["label"][:3], f["next_month"]["spend"]))
    nv = len(vals)
    for i, (lab, v) in enumerate(vals):
        fc = BRAND if i < nv - 2 else "white"
        ax.bar(i, v, 0.62, color=fc, ec=BRAND, lw=1.2, hatch="////" if i >= nv - 2 else None)
    if t and t["months"] >= 3:
        k = t["months"]
        icpt = t["mean"] - t["slope"] * (k - 1) / 2
        ax.plot([0, nv - 1], [icpt, icpt + t["slope"] * (nv - 1)], color=PREV_C, lw=1.1, ls=(0, (3, 2)))
    ax.annotate(_short(vals[-1][1]), (nv - 1, vals[-1][1]), xytext=(0, 3), textcoords="offset points",
                ha="center", fontsize=7.5, color=INK, weight="bold")
    ax.set_xticks(range(nv))
    ax.set_xticklabels([v[0] for v in vals])
    ax.set_xlim(-0.6, nv - 0.4)
    ax.set_ylim(0, max([v for _, v in vals] + [1]) * 1.18)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v)))
    ax.yaxis.set_major_locator(MaxNLocator(4))
    ax.tick_params(axis="x", labelsize=7.5)
    y += 2.75 + G

    # row 3: category outlook (2/3) + coming up (1/3)
    _, rect = cv.card(M, y, big, 2.55, "Category outlook for the month", "usual = average of the last 3 months")
    rows, colors = [], []
    for x in f.get("categories", [])[:6]:
        if x["usual"]:
            ch = (x["projected"] - x["usual"]) / x["usual"] * 100
            txt, col = (f"{'▲' if ch > 0 else '▼'} {abs(ch):.0f}%", BAD if ch > 20 else GOOD if ch < -5 else MUTED) if abs(ch) >= 1 else ("■ 0%", MUTED)
        else:
            txt, col = "new", BAD if x in f.get("over", []) else MUTED
        rows.append([x["name"][:22], f"{x['so_far']:,.0f}", f"{x['projected']:,.0f}", f"{x['usual']:,.0f}" if x["usual"] else "–", txt])
        colors.append([None, None, None, MUTED, col])
    _matrix(cv, rect, ["Category", "So far", "Forecast", "Usual", "vs usual"], rows, colors,
            widths=[0.32, 0.17, 0.19, 0.17, 0.15])
    _, rect = cv.card(M + big + G, y, w3, 2.55, "Coming up", "regular bills and paydays")
    up = [(u["day"], u["name"], -u["amount"]) for u in m["upcoming_bills"]] + \
         [(u["day"], u["name"], u["amount"]) for u in m["upcoming_income"]]
    up.sort(key=lambda r: r[0])
    if up:
        _matrix(cv, rect, ["Date", "What", "Amount"],
                [[d.strftime("%d %b"), nm[:16], f"{'+' if a > 0 else '−'}{abs(a):,.0f}"] for d, nm, a in up[:6]],
                [[None, None, GOOD if a > 0 else BAD] for _, _, a in up[:6]], widths=[0.25, 0.45, 0.30])
    else:
        cv.blank(*rect).text(0.5, 0.5, "No regular bills or paydays\nleft this month", ha="center", va="center",
                             color=MUTED, fontsize=9)
    foot = cv.blank(M, H - M + 0.02, inner, M - 0.04)
    foot.text(0, 0.5, footer or "Forecast from your records", fontsize=7, color=MUTED, va="center")
    foot.text(1, 0.5, "Weekday averages over 90 days + regular bills · range covers about 8 in 10 outcomes",
              fontsize=7, color=MUTED, va="center", ha="right")
    return cv.png()
