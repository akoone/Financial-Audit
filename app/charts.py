"""Report pages as images: a one-page financial statement in a corporate style
(header band, KPI tiles, trend chart, category table with bars, footer).
The interactive version lives in the Mini App."""
from __future__ import annotations

import io
from datetime import date
from itertools import accumulate
from typing import Callable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Rectangle  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

# ---------- design tokens ----------
NAVY = "#0b1f3a"        # header band, headline figures
INK = "#1b2533"         # body text
MUTED = "#6b7480"       # labels, axis ticks
FAINT = "#9aa3ae"       # previous period
RULE = "#e3e7ec"        # table rules, grid
TILE = "#f4f6f9"        # KPI tile background
ACCENT = "#257de0"      # current period
ACCENT_SOFT = "#cfe2f8"
HEADER_SUB = "#a9bbd6"
GOOD, BAD = "#0f7b3c", "#c2362f"
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]

W = 8.0          # page width, inches
DPI = 150        # 1200 px wide
MX = 0.45        # side margin, inches


def _pick_font() -> str:
    have = {f.name for f in font_manager.fontManager.ttflist}
    for name in ("Inter", "Helvetica Neue", "Arial", "Liberation Sans"):
        if name in have:
            return name
    return "DejaVu Sans"


plt.rcParams.update({
    "font.family": _pick_font(),
    "font.size": 9,
    "axes.edgecolor": RULE,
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
    """KPI tile style: full figure up to a million, then 10.16M."""
    a = abs(v)
    if a >= 1e9:
        s = f"{a / 1e9:.2f}B"
    elif a >= 1e6:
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

class Page:
    """Blocks stacked top to bottom; each block gets its own rectangle (inches)."""

    def __init__(self):
        self.blocks: list[tuple[float, Callable]] = []

    def add(self, height: float, draw: Callable):
        self.blocks.append((height, draw))

    def gap(self, height: float):
        self.blocks.append((height, None))

    def render(self) -> bytes:
        total = sum(h for h, _ in self.blocks)
        fig = plt.figure(figsize=(W, total), dpi=DPI, facecolor="white")
        y = total
        for h, draw in self.blocks:
            y -= h
            if draw:
                draw(_Area(fig, total, y, h))
        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor="white")
        plt.close(fig)
        return buf.getvalue()


class _Area:
    def __init__(self, fig, total, y, h):
        self.fig, self.total, self.y, self.h = fig, total, y, h

    def axes(self, x0: float = 0, x1: float = W, top: float = 0, bottom: float = 0, frame=False):
        """Axes covering [x0, x1] inches horizontally, inset by top/bottom inches."""
        ax = self.fig.add_axes([x0 / W, (self.y + bottom) / self.total,
                                (x1 - x0) / W, (self.h - top - bottom) / self.total])
        if not frame:
            ax.set_axis_off()
            ax.set_xlim(0, 1)
            ax.set_ylim(0, 1)
        return ax


def _header(kind_title: str, period: str, range_text: str, currency: str):
    def draw(a: _Area):
        ax = a.axes()
        ax.add_patch(Rectangle((0, 0), 1, 1, color=NAVY, transform=ax.transAxes))
        ax.add_patch(Rectangle((0, 0), 1, 0.045, color=ACCENT, transform=ax.transAxes))
        x = MX / W
        ax.text(x, 0.70, kind_title.upper(), color=HEADER_SUB, fontsize=8.5, weight="bold", va="center")
        ax.text(x, 0.36, period, color="white", fontsize=21, weight="bold", va="center")
        ax.text(1 - x, 0.70, range_text, color="white", fontsize=9.5, ha="right", va="center")
        ax.text(1 - x, 0.44, f"Amounts in {currency}", color=HEADER_SUB, fontsize=8.5, ha="right", va="center")
    return draw


def _tiles(tiles: list[dict], height: float = 1.0):
    """tiles: {label, value, delta: (text, color) | None, note: str | None}"""
    def draw(a: _Area):
        n = len(tiles)
        gap = 0.14
        tw = (W - 2 * MX - gap * (n - 1)) / n
        for i, t in enumerate(tiles):
            x0 = MX + i * (tw + gap)
            ax = a.axes(x0, x0 + tw)
            ax.add_patch(FancyBboxPatch((0.004, 0.02), 0.992, 0.96, boxstyle="round,pad=0,rounding_size=0.06",
                                        mutation_aspect=tw / height, fc=TILE, ec="none", transform=ax.transAxes))
            ax.add_patch(Rectangle((0.0, 0.10), 0.018, 0.80, color=t.get("bar", ACCENT), transform=ax.transAxes))
            pad = 0.12 / tw
            ax.text(pad, 0.80, t["label"].upper(), fontsize=7, color=MUTED, weight="bold", va="center")
            size = 16 if len(t["value"]) <= 9 else 13.5
            ax.text(pad, 0.50, t["value"], fontsize=size, color=NAVY, weight="bold", va="center")
            d = t.get("delta")
            if d:
                ax.text(pad, 0.19, d[0], fontsize=7.6, color=d[1], va="center", weight="bold" if d[1] != MUTED else "normal")
            elif t.get("note"):
                ax.text(pad, 0.19, t["note"], fontsize=7.6, color=MUTED, va="center")
    return draw


def _section(title: str, subtitle: str = ""):
    def draw(a: _Area):
        ax = a.axes()
        x = MX / W
        ax.text(x, 0.58, title, fontsize=11.5, weight="bold", color=NAVY, va="center")
        if subtitle:
            ax.text(1 - x, 0.58, subtitle, fontsize=8, color=MUTED, va="center", ha="right")
        ax.plot([x, 1 - x], [0.12, 0.12], color=NAVY, lw=0.9)
    return draw


def _style_axes(ax):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#c5cbd3")
    ax.tick_params(axis="both", length=0, labelsize=8, pad=5)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _short(v)))
    ax.yaxis.set_major_locator(MaxNLocator(5))
    ax.grid(axis="y", color=RULE, lw=0.8)
    ax.set_axisbelow(True)


def _day_labels(days: list[date]) -> tuple[list[int], list[str]]:
    n = len(days)
    if n <= 10:
        step = 1
    elif n <= 31:
        step = 3 if n > 20 else 2
    else:
        idx = [i for i, d in enumerate(days) if d.day == 1]
        return idx, [days[i].strftime("%b") for i in idx]
    idx = list(range(0, n, step))
    if idx[-1] != n - 1 and n - 1 - idx[-1] >= step / 2:
        idx.append(n - 1)
    return idx, [days[i].strftime("%d %b") if j == 0 else str(days[i].day) for j, i in enumerate(idx)]


def _trend(cur: dict, prev: dict | None, cur_label: str, prev_label: str):
    """Cumulative spending through the period, previous period dashed for comparison."""
    def draw(a: _Area):
        ax = a.axes(MX + 0.15, W - MX - 0.55, top=0.38, bottom=0.32, frame=True)
        days = list(cur["daily"].keys())
        x = list(range(len(days)))
        spent = list(accumulate(float(v) for v in cur["daily"].values()))
        handles = []
        if prev:
            p = list(accumulate(float(v) for v in prev["daily"].values()))
            handles += ax.plot(range(len(p)), p, color=FAINT, lw=1.6, ls=(0, (4, 3)), label=prev_label)
            top = max(p + spent) or 1
            if p and p[-1] and (len(p) != len(spent) or abs(p[-1] - spent[-1]) > top * 0.07):
                ax.annotate(_short(p[-1]), (len(p) - 1, p[-1]), xytext=(7, 0), textcoords="offset points",
                            fontsize=8, color=MUTED, va="center")
        ax.fill_between(x, spent, color=ACCENT, alpha=0.10, lw=0)
        handles += ax.plot(x, spent, color=ACCENT, lw=2.2, label=cur_label, solid_capstyle="round")
        ax.plot([x[-1]], [spent[-1]], "o", ms=6, color=ACCENT, mec="white", mew=1.5, zorder=5)
        ax.annotate(_short(spent[-1]), (x[-1], spent[-1]), xytext=(8, 0), textcoords="offset points",
                    fontsize=9, color=INK, weight="bold", va="center")
        span = max(len(days), len(prev["daily"]) if prev else 0)
        ax.set_xlim(-0.4, span - 0.6)
        ax.set_ylim(0, max(spent + (list(accumulate(float(v) for v in prev["daily"].values())) if prev else [0])) * 1.12 or 1)
        idx, labels = _day_labels(days)
        ax.set_xticks(idx)
        ax.set_xticklabels(labels)
        _style_axes(ax)
        ax.legend(handles=handles[::-1], frameon=False, fontsize=8, loc="lower left", bbox_to_anchor=(0, 1.0),
                  ncol=2, handlelength=2.4, labelcolor=INK, borderaxespad=0.2)
    return draw


def _daily_bars(cur: dict, prev: dict | None, cur_label: str, prev_label: str):
    """Spending per day (one bar per day), previous period's same weekday beside it."""
    def draw(a: _Area):
        ax = a.axes(MX + 0.15, W - MX, top=0.38, bottom=0.5, frame=True)
        days = list(cur["daily"].keys())
        vals = [float(v) for v in cur["daily"].values()]
        pv = [float(v) for v in prev["daily"].values()][:len(days)] if prev else []
        w = 0.36
        if pv:
            ax.bar([i - w / 2 - 0.02 for i in range(len(pv))], pv, w, color="#d5dae1", label=prev_label)
        ax.bar([i + (w / 2 + 0.02 if pv else 0) for i in range(len(vals))], vals, w if pv else 0.6,
               color=ACCENT, label=cur_label)
        for i, v in enumerate(vals):
            if v:
                ax.annotate(_short(v), (i + (w / 2 + 0.02 if pv else 0), v), xytext=(0, 3), textcoords="offset points",
                            ha="center", fontsize=7.5, color=INK)
        avg = sum(vals) / len(vals) if vals else 0
        if avg:
            ax.axhline(avg, color=NAVY, lw=0.8, ls=(0, (2, 2)), label=f"Daily average {_short(avg)}")
        ax.set_xticks(range(len(days)))
        ax.set_xticklabels([d.strftime("%a\n%d %b") for d in days] if len(days) <= 7 else [str(d.day) for d in days])
        ax.set_xlim(-0.6, len(days) - 0.4)
        ax.set_ylim(0, max(vals + pv + [1]) * 1.18)
        _style_axes(ax)
        hs, ls = ax.get_legend_handles_labels()
        order = [ls.index(x) for x in [cur_label, prev_label] if x in ls] + [i for i, x in enumerate(ls) if x not in (cur_label, prev_label)]
        ax.legend([hs[i] for i in order], [ls[i] for i in order], frameon=False, fontsize=8, loc="lower left",
                  bbox_to_anchor=(0, 1.0), labelcolor=INK, ncol=3, borderaxespad=0.2)
    return draw


def _category_table(cur: dict, prev: dict | None, prev_short: str, rows: int):
    """Table with in-line bars: category · bar (tick = previous period) · amount · share · change."""
    items = list(cur["by_category"].items())
    if len(items) > rows:
        items = items[:rows - 1] + [("All other", sum(v for _, v in items[rows - 1:]))]
    total = float(cur["expense"]) or 1
    prev_cat = prev["by_category"] if prev else {}
    shown = {k for k, _ in items}
    rest_prev = sum(float(v) for k, v in prev_cat.items() if k not in shown) if prev else 0

    def prev_of(name):
        return rest_prev if name == "All other" else float(prev_cat.get(name, 0))

    vmax = max([float(v) for _, v in items] + ([prev_of(k) for k, _ in items] if prev else []) + [1])
    has_cmp = prev is not None

    def draw(a: _Area):
        ax = a.axes(MX, W - MX)
        n = len(items)
        row_h = 1 / (n + 1.2)
        c_name, b0, b1 = 0.0, 0.24, 0.62 if has_cmp else 0.72
        c_amt, c_share, c_ch = (0.80, 0.88, 1.0) if has_cmp else (0.90, 1.0, None)
        y = 1 - row_h * 0.6
        hdr = dict(fontsize=7, color=MUTED, weight="bold", va="center")
        ax.text(c_name, y, "CATEGORY", **hdr)
        ax.text(c_amt, y, "AMOUNT", ha="right", **hdr)
        ax.text(c_share, y, "SHARE", ha="right", **hdr)
        if has_cmp:
            ax.text(c_ch, y, f"VS {prev_short.upper()}", ha="right", **hdr)
        ax.plot([0, 1], [1 - row_h * 1.15] * 2, color="#c5cbd3", lw=0.8)
        for i, (name, amt) in enumerate(items):
            amt = float(amt)
            yc = 1 - row_h * (i + 1.7)
            ax.text(c_name, yc, name if len(name) <= 18 else name[:17] + "…", fontsize=9, color=INK, va="center")
            bw = (b1 - b0) * amt / vmax
            ax.add_patch(FancyBboxPatch((b0, yc - row_h * 0.22), max(bw, 0.002), row_h * 0.44,
                                        boxstyle="round,pad=0,rounding_size=0.003", fc=ACCENT, ec="none"))
            if has_cmp and prev_of(name):
                px = b0 + (b1 - b0) * prev_of(name) / vmax
                ax.plot([px, px], [yc - row_h * 0.34, yc + row_h * 0.34], color=NAVY, lw=1.6, solid_capstyle="butt")
            ax.text(c_amt, yc, f"{amt:,.0f}" if amt >= 100 else f"{amt:,.2f}", fontsize=9, color=INK, ha="right",
                    va="center")
            ax.text(c_share, yc, f"{amt / total * 100:.0f}%", fontsize=9, color=MUTED, ha="right", va="center")
            if has_cmp:
                ch = pct_change(amt, prev_of(name))
                if ch is None:
                    txt, col = "new", MUTED
                elif abs(ch) < 0.5:
                    txt, col = "0%", MUTED
                else:
                    txt, col = f"{'+' if ch > 0 else '−'}{_pct(ch)}", BAD if ch > 0 else GOOD
                ax.text(c_ch, yc, txt, fontsize=9, color=col, ha="right", va="center", weight="bold")
            if i < n - 1:
                ax.plot([0, 1], [yc - row_h / 2] * 2, color=RULE, lw=0.6)
        ax.plot([0, 1], [1 - row_h * (n + 1.2)] * 2, color="#c5cbd3", lw=0.8)
    return draw, len(items)


def _people_table(people: list[dict], by_pay: bool, currency: str):
    def draw(a: _Area):
        ax = a.axes(MX, W - MX)
        n = len(people)
        row_h = 1 / (n + 1.2)
        vmax = max([float(p["earned"]) if by_pay else p["minutes"] for p in people] + [1])
        cols = [(0.0, "PERSON", "left"), (0.62, "DAYS", "right"), (0.72, "HOURS", "right"),
                (0.86, "EARNED", "right"), (1.0, "OUTSTANDING", "right")]
        y = 1 - row_h * 0.6
        for x, t, ha in cols:
            ax.text(x, y, t, fontsize=7, color=MUTED, weight="bold", va="center", ha=ha)
        ax.plot([0, 1], [1 - row_h * 1.15] * 2, color="#c5cbd3", lw=0.8)
        for i, p in enumerate(people):
            yc = 1 - row_h * (i + 1.7)
            ax.text(0, yc, (p["client"] or "No person")[:20], fontsize=9, color=INK, va="center")
            v = float(p["earned"]) if by_pay else p["minutes"]
            ax.add_patch(FancyBboxPatch((0.24, yc - row_h * 0.2), max(0.30 * v / vmax, 0.002), row_h * 0.4,
                                        boxstyle="round,pad=0,rounding_size=0.003", fc=ACCENT, ec="none"))
            h, m = divmod(p["minutes"], 60)
            vals = [str(p["days"]), f"{h}:{m:02d}" if p["minutes"] else "—",
                    _short(float(p["earned"])) if p["earned"] else "—",
                    _short(float(p.get("waiting_pay") or 0)) if p.get("waiting_pay") else "—"]
            for (x, _, ha), v in zip(cols[1:], vals):
                ax.text(x, yc, v, fontsize=9, color=BAD if (x == 1.0 and v != "—") else INK, ha=ha, va="center")
            if i < n - 1:
                ax.plot([0, 1], [yc - row_h / 2] * 2, color=RULE, lw=0.6)
        ax.plot([0, 1], [1 - row_h * (n + 1.2)] * 2, color="#c5cbd3", lw=0.8)
    return draw


def _work_bars(days: list[date], vals: list[float], by_pay: bool):
    def draw(a: _Area):
        ax = a.axes(MX + 0.15, W - MX, top=0.15, bottom=0.5 if len(days) <= 7 else 0.32, frame=True)
        ax.bar(range(len(days)), vals, 0.62, color=ACCENT)
        for i, v in enumerate(vals):
            if v:
                ax.annotate(_short(v) if by_pay else f"{v:.1f}".rstrip("0").rstrip("."), (i, v), xytext=(0, 3),
                            textcoords="offset points", ha="center", fontsize=7.5, color=INK)
        if len(days) <= 7:
            ax.set_xticks(range(len(days)))
            ax.set_xticklabels([d.strftime("%a\n%d %b") for d in days])
        else:
            idx, labels = _day_labels(days)
            ax.set_xticks(idx)
            ax.set_xticklabels(labels)
        ax.set_xlim(-0.6, len(days) - 0.4)
        ax.set_ylim(0, max(vals + [1]) * 1.18)
        _style_axes(ax)
        if not by_pay:
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}h"))
    return draw


def _note(text: str):
    def draw(a: _Area):
        ax = a.axes()
        ax.text(MX / W, 0.5, text, fontsize=9, color=MUTED, va="center", style="italic")
    return draw


def _footer(left: str, right: str):
    def draw(a: _Area):
        ax = a.axes()
        x = MX / W
        ax.plot([x, 1 - x], [0.78, 0.78], color=RULE, lw=0.8)
        ax.text(x, 0.42, left, fontsize=7.5, color=MUTED, va="center")
        ax.text(1 - x, 0.42, right, fontsize=7.5, color=MUTED, va="center", ha="right")
    return draw


# ---------- public ----------

def report_chart(r: dict) -> bytes | None:
    """One-page report image. `r` comes from reports.build_report (see _chart_spec there).
    None when there is nothing to draw."""
    cur, prev, trend, trend_prev = r["cur"], r["prev"], r["trend"], r.get("trend_prev")
    if not (cur["count"] or trend["expense"] or trend["income"]):
        return None
    pg = Page()
    pg.add(1.05, _header(r["title"], r["period"], r["range"], r["currency"]))
    pg.gap(0.22)
    pg.add(0.98, _tiles(r["tiles"]))
    if r.get("balance"):
        pg.gap(0.14)
        pg.add(0.88, _tiles(r["balance"], 0.88))
    pg.gap(0.12)
    if r["kind"] == "week":
        pg.add(0.42, _section("Daily spending", r["trend_caption"]))
        pg.add(2.7, _daily_bars(cur, prev, r["cur_label"], r["prev_label"]))
    else:
        pg.add(0.42, _section("Spending trend", r["trend_caption"]))
        pg.add(2.8, _trend(trend, trend_prev, r["trend_label"], r["trend_prev_label"]))
    cat_src, cat_prev, cat_caption = cur, (prev if r["kind"] != "day" else None), r["category_caption"]
    if not cur["by_category"] and trend["by_category"]:
        cat_src, cat_prev, cat_caption = trend, None, f"Nothing spent {r['what']} · showing {r['trend_label']}"
    pg.add(0.42, _section("Spending by category", cat_caption))
    if cat_src["by_category"]:
        draw, n = _category_table(cat_src, cat_prev, r["prev_short"], 9 if r["kind"] in ("month", "year") else 7)
        pg.add(0.31 * (n + 1.2) + 0.1, draw)
    else:
        pg.add(0.45, _note(f"No spending recorded {r['what']}."))
    pg.gap(0.05)
    pg.add(0.42, _footer(r["footer"], f"Bars: {r['cur_label']}" + (f" · ticks: {r['prev_label']}" if cat_prev else "")))
    return pg.render()


def work_chart(w: dict, r: dict) -> bytes | None:
    """Work summary page: KPI tiles, earnings (or hours) per day, and a table by person."""
    days = list(w["daily"].keys())
    by_pay = any(w.get("daily_pay", {}).values())
    vals = [float(w["daily_pay"][d]) for d in days] if by_pay else [m / 60 for m in w["daily"].values()]
    people = [c for c in w["by_client"] if c["minutes"] or c["days"] or c.get("earned")]
    c = r["currency"]
    pg = Page()
    pg.add(1.05, _header("Work summary", r["period"], r["range"], c))
    pg.gap(0.22)
    h, m = divmod(w["minutes"], 60)
    pw = r.get("prev_work") or {}
    tiles = [
        {"label": "Days worked", "value": str(w["days"]),
         "delta": delta_text(w["days"], pw.get("days", 0), higher_is_better=True, vs=r["prev_short"]) if pw else None},
        {"label": "Hours", "value": f"{h}:{m:02d}",
         "delta": delta_text(w["minutes"], pw.get("minutes", 0), higher_is_better=True, vs=r["prev_short"]) if pw else None},
        {"label": "Earned", "value": _headline(float(w["earned"])),
         "note": f"{_headline(float(w['earned']) * 60 / w['minutes'])} per hour" if w["minutes"] and w["earned"] else None},
        {"label": "Outstanding", "value": _headline(float(w["waiting_pay"])), "bar": BAD if w["waiting_pay"] else GOOD,
         "note": f"{w['waiting_days']} day{'s' if w['waiting_days'] != 1 else ''} unpaid · {w['paid_days']} paid"},
    ]
    pg.add(0.98, _tiles(tiles))
    pg.gap(0.12)
    pg.add(0.42, _section("Earnings per day" if by_pay else "Hours per day",
                          f"{_headline(float(w['earned']))} {c} over {w['days']} days" if by_pay else f"{h}h {m:02d}m over {w['days']} days"))
    pg.add(2.4, _work_bars(days, vals, by_pay))
    if people:
        pg.add(0.42, _section("By person", "Outstanding = worked, not yet paid"))
        pg.add(0.31 * (len(people[:8]) + 1.2) + 0.1, _people_table(people[:8], by_pay, c))
    pg.gap(0.05)
    pg.add(0.42, _footer(r["footer"], "Hours as h:mm"))
    return pg.render()
