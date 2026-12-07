"""Data-driven forecasts from the user's own records.

Every number here comes from a method that can be explained in one sentence, so the
bot can say *why* it expects something:

* Regular bills and paydays: a category paid once or twice a month, on a similar day,
  in at least 2 of the last 3 months, is expected again on its usual day.
* Everyday spending / other income: the average for each weekday over the last 90 days
  (bills left out), so a weekend-heavy spender gets a weekend-heavy forecast.
* Range: day-to-day ups and downs (standard deviation) grow with the square root of the
  number of days left; the range shown covers about 8 in 10 outcomes.
* Trend: a straight line through the last 6 complete months (with how well it fits).
* Net worth: the slope of the nightly records, or average monthly savings when there
  are not enough records yet.
* Debts: repayment pace over the last 90 days against what is left and the due date.
* Work: worked days per week and pay per day over the last 8 weeks.

Nothing is sent to an AI: the forecast works without an API key."""
from __future__ import annotations

import calendar
import math
import statistics
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import services as sv
from .models import Category, Snapshot, Transaction, User, WorkNote

WINDOW = 90          # days of history for the weekday model
Z80 = 1.2816         # two-sided 80% range
LIQUID = {"cash", "bank", "card", "savings"}


# ---------- small helpers ----------

def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def add_months(d: date, k: int) -> date:
    y, m = divmod(d.month - 1 + k, 12)
    return date(d.year + y, m + 1, 1)


def linear_fit(ys: list[float]) -> tuple[float, float, float]:
    """Least squares line through (0, y0), (1, y1)…: (slope, intercept, r²)."""
    n = len(ys)
    if n < 2:
        return 0.0, (ys[0] if ys else 0.0), 0.0
    xs = range(n)
    mx, my = (n - 1) / 2, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    icpt = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (icpt + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return slope, icpt, max(0.0, r2)


def confidence(history_days: int) -> str:
    return "low" if history_days < 21 else "medium" if history_days < 75 else "high"


def find_regular(month_items: dict[str, dict[date, list[tuple[int, float]]]], months: list[date],
                 avg_month_total: float) -> dict[str, dict]:
    """Regular bills (or paydays): {category: {amount, day}}.

    month_items: category -> month start -> [(day of month, amount)].
    months: the last complete months to look at (oldest first)."""
    out = {}
    floor = max(avg_month_total * 0.05, 0.0)
    for cat, per in month_items.items():
        hits = [per[m] for m in months if m in per]
        if len(hits) < 2 or len(hits) < min(2, len(months)):
            continue
        if any(len(h) > 2 for h in hits):
            continue
        totals = [sum(a for _, a in h) for h in hits]
        days = [d for h in hits for d, _ in h]
        amount = statistics.median(totals)
        if amount <= 0 or amount < floor:
            continue
        if len(days) > 1 and statistics.pstdev(days) > 6:
            continue
        out[cat] = {"amount": amount, "day": int(statistics.median(days))}
    return out


class DayModel:
    """Expected amount per weekday, from daily totals over a window (zero days included)."""

    def __init__(self, daily: dict[date, float], start: date, end: date):
        by_wd: dict[int, list[float]] = defaultdict(list)
        vals = []
        d = start
        while d <= end:
            v = daily.get(d, 0.0)
            by_wd[d.weekday()].append(v)
            vals.append(v)
            d += timedelta(days=1)
        self.days = len(vals)
        overall = sum(vals) / len(vals) if vals else 0.0
        # a weekday seen fewer than 2 times falls back to the overall average
        self.mean = {wd: (sum(v) / len(v) if len(v) >= 2 else overall) for wd, v in by_wd.items()}
        for wd in range(7):
            self.mean.setdefault(wd, overall)
        resid = [daily.get(start + timedelta(days=i), 0.0) - self.mean[(start + timedelta(days=i)).weekday()]
                 for i in range(self.days)]
        self.sd = statistics.pstdev(resid) if len(resid) > 1 else overall
        self.avg = overall

    def total(self, start: date, end: date) -> tuple[float, float]:
        """(expected total, standard deviation) over [start, end]."""
        if end < start:
            return 0.0, 0.0
        n = (end - start).days + 1
        exp = sum(self.mean[(start + timedelta(days=i)).weekday()] for i in range(n))
        return exp, self.sd * math.sqrt(n)


# ---------- the forecast ----------

async def _rows(s: AsyncSession, user: User, start: date, end: date):
    q = (select(Transaction.occurred_on, Transaction.type, Transaction.base_amount, Category.name)
         .outerjoin(Category, Transaction.category_id == Category.id)
         .where(Transaction.user_id == user.id, Transaction.occurred_on.between(start, end),
                Transaction.type.in_(("income", "expense"))))
    return (await s.execute(q)).all()


async def build_forecast(s: AsyncSession, user: User, today: date | None = None) -> dict:
    today = today or sv.local_today(user)
    c = user.base_currency
    first = (await s.execute(select(Transaction.occurred_on).where(
        Transaction.user_id == user.id, Transaction.type.in_(("income", "expense")))
        .order_by(Transaction.occurred_on).limit(1))).scalar_one_or_none()
    out: dict = {"today": today, "currency": c, "has_data": first is not None}
    if first is None:
        out.update(history_days=0, confidence="low", conclusions=[
            "Not enough data yet. Log a few days of spending and income and forecasts appear here."])
        return out
    hist_days = (today - first).days + 1
    out["history_days"] = hist_days
    out["confidence"] = confidence(hist_days)

    m_start, m_end = today.replace(day=1), month_end(today)
    look_start = add_months(m_start, -6)
    rows = await _rows(s, user, min(look_start, today - timedelta(days=WINDOW)), today)

    # daily totals and per-category monthly items, for spending and income
    daily = {"expense": defaultdict(float), "income": defaultdict(float)}
    cat_daily = {"expense": defaultdict(lambda: defaultdict(float)), "income": defaultdict(lambda: defaultdict(float))}
    items = {"expense": defaultdict(lambda: defaultdict(list)), "income": defaultdict(lambda: defaultdict(list))}
    month_tot = {"expense": defaultdict(float), "income": defaultdict(float)}
    for day, typ, amt, cat in rows:
        v = abs(float(amt))
        cat = cat or "Uncategorized"
        daily[typ][day] += v
        cat_daily[typ][cat][day] += v
        items[typ][cat][day.replace(day=1)].append((day.day, v))
        month_tot[typ][day.replace(day=1)] += v

    # complete months with data (most recent last)
    first_full = first if first.day == 1 else add_months(first, 1)
    full_months = [add_months(m_start, -k) for k in range(6, 0, -1) if add_months(m_start, -k) >= first_full]
    recent3 = full_months[-3:]

    win_start = max(today - timedelta(days=WINDOW), first)
    win_end = today - timedelta(days=1) if today > first else today  # today may still be going on
    days_left_start = today + timedelta(days=1)

    def project(typ: str) -> dict:
        avg3 = (sum(month_tot[typ][m] for m in recent3) / len(recent3)) if recent3 else 0.0
        regular = find_regular(items[typ], recent3, avg3) if len(recent3) >= 2 else {}
        base_daily = defaultdict(float)
        for cat, per in cat_daily[typ].items():
            if cat in regular:
                continue
            for d, v in per.items():
                base_daily[d] += v
        model = DayModel(base_daily, win_start, max(win_start, win_end))
        so_far = sum(v for d, v in daily[typ].items() if m_start <= d <= today)
        rest, sd = model.total(days_left_start, m_end)
        upcoming = []
        for cat, r in regular.items():
            paid = sum(v for d, v in cat_daily[typ][cat].items() if m_start <= d <= today)
            if paid < r["amount"] * 0.5:
                due = m_start.replace(day=min(r["day"], m_end.day))
                upcoming.append({"name": cat, "amount": r["amount"], "day": due,
                                 "late": due < today})
                rest += r["amount"]
        upcoming.sort(key=lambda x: x["day"])
        exp = so_far + rest
        nm_start = add_months(m_start, 1)
        nm_end = month_end(nm_start)
        nm, nm_sd = model.total(nm_start, nm_end)
        nm += sum(r["amount"] for r in regular.values())
        return {
            "so_far": so_far, "expected": exp, "low": so_far + max(0.0, rest - Z80 * sd), "high": exp + Z80 * sd,
            "daily_avg": model.avg, "weekday": [model.mean[i] for i in range(7)], "sd": model.sd,
            "regular": [{"name": k, **v} for k, v in sorted(regular.items(), key=lambda x: -x[1]["amount"])],
            "upcoming": upcoming, "avg3": avg3,
            "next_month": nm, "next_low": max(0.0, nm - Z80 * nm_sd), "next_high": nm + Z80 * nm_sd,
            "model": model, "cat_daily": cat_daily[typ], "regular_set": set(regular),
        }

    exp_p, inc_p = project("expense"), project("income")
    prev_m = add_months(m_start, -1)
    last_month = {"expense": month_tot["expense"].get(prev_m, 0.0), "income": month_tot["income"].get(prev_m, 0.0),
                  "complete": prev_m in full_months, "label": f"{prev_m:%B}"}

    # tomorrow and the next 7 days of spending
    tomorrow = today + timedelta(days=1)
    t_exp, _ = exp_p["model"].total(tomorrow, tomorrow)
    t_bills = [u for u in exp_p["upcoming"] if u["day"] == tomorrow]
    t_exp += sum(u["amount"] for u in t_bills)
    w_end = today + timedelta(days=7)
    w_exp, w_sd = exp_p["model"].total(tomorrow, w_end)
    w_bills = [u for u in exp_p["upcoming"] if tomorrow <= u["day"] <= w_end]
    if month_end(w_end) != m_end:  # the week runs into next month: its bills too
        nm_s = add_months(m_start, 1)
        for r in exp_p["regular"]:
            due = nm_s.replace(day=min(r["day"], month_end(nm_s).day))
            if due <= w_end:
                w_bills.append({"name": r["name"], "amount": r["amount"], "day": due, "late": False})
    w_exp += sum(u["amount"] for u in w_bills)

    # month outlook
    month = {
        "label": f"{m_start:%B}", "days_left": (m_end - today).days, "days_in_month": m_end.day,
        "spent": exp_p["so_far"], "spend": exp_p["expected"], "spend_low": exp_p["low"], "spend_high": exp_p["high"],
        "earned": inc_p["so_far"], "income": inc_p["expected"], "income_low": inc_p["low"], "income_high": inc_p["high"],
    }
    month["net"] = month["income"] - month["spend"]
    month["savings_rate"] = month["net"] / month["income"] * 100 if month["income"] > 0 else None
    month["upcoming_bills"] = exp_p["upcoming"]
    month["upcoming_income"] = inc_p["upcoming"]

    # daily path of cumulative spending: actual to today, expected afterwards (for the chart)
    path_actual, path_exp, path_lo, path_hi = [], [], [], []
    cum = 0.0
    d = m_start
    while d <= today:
        cum += daily["expense"].get(d, 0.0)
        path_actual.append(cum)
        d += timedelta(days=1)
    e, var = cum, 0.0
    bill_on = defaultdict(float)
    for u in exp_p["upcoming"]:
        bill_on[max(u["day"], tomorrow)] += u["amount"]
    while d <= m_end:
        e += exp_p["model"].mean[d.weekday()] + bill_on.get(d, 0.0)
        var += exp_p["model"].sd ** 2
        path_exp.append(e)
        path_lo.append(max(cum, e - Z80 * math.sqrt(var)))
        path_hi.append(e + Z80 * math.sqrt(var))
        d += timedelta(days=1)
    month["path"] = {"actual": path_actual, "expected": path_exp, "low": path_lo, "high": path_hi,
                     "start": m_start, "last_month_total": last_month["expense"]}

    # categories on track to go over (or well under) their usual month
    cats = []
    for cat, per in exp_p["cat_daily"].items():
        hist = [sum(v for d, v in per.items() if d.replace(day=1) == m) for m in recent3]
        usual = sum(hist) / len(hist) if hist else 0.0
        so_far = sum(v for d, v in per.items() if m_start <= d <= today)
        if cat in exp_p["regular_set"]:
            proj = max(so_far, usual)
        else:
            win = sum(v for d, v in per.items() if win_start <= d <= win_end)
            per_day = win / max(1, (win_end - win_start).days + 1)
            proj = so_far + per_day * month["days_left"]
        if usual <= 0 and so_far <= 0:
            continue
        cats.append({"name": cat, "so_far": so_far, "projected": proj, "usual": usual,
                     "change_pct": (proj - usual) / usual * 100 if usual else None})
    cats.sort(key=lambda x: -x["projected"])
    big = max(exp_p["avg3"], month["spend"]) * 0.04
    out["categories"] = cats[:10]
    out["over"] = [x for x in cats if x["projected"] - x["usual"] > big
                   and (x["projected"] > x["usual"] * 1.2 if x["usual"] else bool(recent3))][:4]

    # trend through complete months
    trend = None
    if len(full_months) >= 3:
        ys = [month_tot["expense"].get(m, 0.0) for m in full_months]
        slope, icpt, r2 = linear_fit(ys)
        mean = sum(ys) / len(ys)
        trend = {"months": len(ys), "slope": slope, "r2": r2, "mean": mean,
                 "pct_per_month": slope / mean * 100 if mean else 0.0,
                 "values": [(m, month_tot["expense"].get(m, 0.0), month_tot["income"].get(m, 0.0)) for m in full_months]}
    out["trend"] = trend

    # savings and net worth
    nw = await sv.net_worth(s, user)
    out["net_worth"] = float(nw.net)
    if recent3:
        monthly_save = sum(month_tot["income"].get(m, 0.0) - month_tot["expense"].get(m, 0.0) for m in recent3) / len(recent3)
        save_basis = f"average of the last {len(recent3)} complete month{'s' if len(recent3) != 1 else ''}"
    else:
        monthly_save = month["net"]
        save_basis = "this month's forecast"
    snaps = (await s.execute(select(Snapshot.day, Snapshot.net_worth).where(
        Snapshot.user_id == user.id, Snapshot.day >= today - timedelta(days=WINDOW)).order_by(Snapshot.day))).all()
    nw_slope, nw_basis, nw_r2 = monthly_save, f"savings ({save_basis})", None
    if len(snaps) >= 21 and (snaps[-1][0] - snaps[0][0]).days >= 28:
        # slope per day on actual dates (records can skip days)
        xs = [(d - snaps[0][0]).days for d, _ in snaps]
        ys = [float(v) for _, v in snaps]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs) or 1
        sl = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
        ss_tot = sum((y - my) ** 2 for y in ys)
        ss_res = sum((y - (my + sl * (x - mx))) ** 2 for x, y in zip(xs, ys))
        nw_r2 = max(0.0, 1 - ss_res / ss_tot) if ss_tot else 0.0
        nw_slope, nw_basis = sl * 30.44, f"your nightly records ({len(snaps)} days)"
    out["savings"] = {"monthly": monthly_save, "basis": save_basis}
    out["net_worth_path"] = {"monthly_change": nw_slope, "basis": nw_basis, "r2": nw_r2,
                             "in": {k: float(nw.net) + nw_slope * k for k in (3, 6, 12)}}

    # how many months the everyday money would last without income
    liquid = Decimal(0)
    for acc, bal, base in nw.lines:
        if acc.type in LIQUID and acc.include_in_net_worth:
            liquid += base
    burn = exp_p["avg3"] or month["spend"]
    out["runway"] = {"liquid": float(liquid), "monthly_spend": burn,
                     "months": float(liquid) / burn if burn > 0 and liquid > 0 else None}

    out["debts"] = await _debts(s, user, today, nw)
    out["work"] = await _work(s, user, today, m_end)
    out["tomorrow"] = {"day": tomorrow, "spend": t_exp, "bills": t_bills}
    out["week"] = {"end": w_end, "spend": w_exp, "low": max(0.0, w_exp - Z80 * w_sd), "high": w_exp + Z80 * w_sd,
                   "bills": sorted(w_bills, key=lambda x: x["day"])}
    out["next_month"] = {"label": f"{add_months(m_start, 1):%B}", "spend": exp_p["next_month"],
                         "spend_low": exp_p["next_low"], "spend_high": exp_p["next_high"],
                         "income": inc_p["next_month"], "net": inc_p["next_month"] - exp_p["next_month"]}
    out["month"] = month
    out["last_month"] = last_month
    out["weekday_spend"] = exp_p["weekday"]
    out["regular_bills"] = exp_p["regular"]
    out["regular_income"] = inc_p["regular"]
    out["conclusions"] = conclusions(out)
    return out


async def _debts(s: AsyncSession, user: User, today: date, nw) -> list[dict]:
    res = []
    since = today - timedelta(days=WINDOW)
    for acc, bal, base in nw.lines:
        if acc.type not in ("debt", "receivable", "loan") or acc.archived or bal == 0:
            continue
        left = abs(float(bal))
        amts = (await s.execute(select(Transaction.account_amount, Transaction.occurred_on).where(
            Transaction.account_id == acc.id, Transaction.occurred_on >= since))).all()
        owes_me = acc.type == "receivable"
        # repayments shrink what is owed: negative on a receivable, positive on a debt or loan
        paid = sum(float(a) for a, _ in amts if (float(a) < 0) == owes_me)
        paid = abs(paid)
        first = min((d for _, d in amts), default=today)
        span = max(30, (today - max(first, since)).days)
        pace = paid / span * 30.44 if paid else 0.0
        eta = today + timedelta(days=round(left / pace * 30.44)) if pace else None
        due = acc.due_on
        need = None
        if due and due > today:
            need = left / max(1.0, (due - today).days / 30.44)
        res.append({"name": acc.name, "type": acc.type, "owes_me": owes_me, "left": left, "currency": acc.currency,
                    "pace": pace, "eta": eta, "due": due, "need_per_month": need,
                    "late": bool(due and ((eta and eta > due) or (not eta and due <= today + timedelta(days=30))))})
    res.sort(key=lambda x: (x["due"] or date.max, -x["left"]))
    return res


async def _work(s: AsyncSession, user: User, today: date, m_end: date) -> dict | None:
    since = today - timedelta(weeks=8)
    notes = (await s.execute(select(WorkNote).where(WorkNote.user_id == user.id, WorkNote.worked.is_(True),
                                                    WorkNote.day >= since, WorkNote.day <= today))).scalars().all()
    unpaid = (await s.execute(select(WorkNote).where(WorkNote.user_id == user.id, WorkNote.worked.is_(True),
                                                     WorkNote.paid.is_(False)))).scalars().all()
    if not notes and not unpaid:
        return None
    days = {n.day for n in notes}
    first = min(days) if days else today
    weeks = max(1.0, ((today - first).days + 1) / 7)
    per_week = len(days) / weeks
    pay = sum(float(n.total_pay) for n in notes)
    per_day = pay / len(days) if days else 0.0
    left = (m_end - today).days
    m_start = today.replace(day=1)
    month_so_far = sum(float(n.total_pay) for n in notes if n.day >= m_start)
    exp_days = per_week * left / 7
    return {"days_per_week": per_week, "pay_per_day": per_day, "weeks": weeks,
            "month_so_far": month_so_far, "month_expected": month_so_far + exp_days * per_day,
            "expected_days_left": exp_days, "next_week": per_week * per_day,
            "unpaid": sum(float(n.total_pay) for n in unpaid), "unpaid_days": len({n.day for n in unpaid})}


# ---------- plain-language conclusions ----------

def _n(v: float) -> str:
    return f"{v:,.0f}"


def _compact(v: float) -> str:
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.2f}B"
    if a >= 1e6:
        return f"{v / 1e6:.2f}M"
    if a >= 1e4:
        return f"{v / 1e3:.0f}k"
    return f"{v:,.0f}"


def conclusions(f: dict) -> list[str]:
    c = f["currency"]
    m, lm = f["month"], f["last_month"]
    out = []
    # 1. month-end spending vs last month
    line = (f"You are on track to spend about {_n(m['spend'])} {c} in {m['label']} "
            f"(likely {_compact(m['spend_low'])}–{_compact(m['spend_high'])})")
    if lm["complete"] and lm["expense"]:
        ch = (m["spend"] - lm["expense"]) / lm["expense"] * 100
        line += f", {abs(ch):.0f}% {'more' if ch > 0 else 'less'} than {lm['label']}" if abs(ch) >= 3 else f", about the same as {lm['label']}"
    out.append(line + ".")
    # 2. savings this month
    if m["income"] > 0:
        if m["net"] >= 0:
            out.append(f"Expected to save {_n(m['net'])} {c} this month"
                       + (f" ({m['savings_rate']:.0f}% of income)." if m["savings_rate"] is not None else "."))
        else:
            out.append(f"Spending is set to exceed income by {_n(-m['net'])} {c} this month: "
                       f"cut about {_n(-m['net'] / max(1, m['days_left']))} {c} a day to break even.")
    # 3. categories running hot
    for x in f.get("over", [])[:2]:
        if x["usual"]:
            out.append(f"{x['name']} is heading for {_n(x['projected'])} {c} against a usual {_n(x['usual'])} "
                       f"(+{x['change_pct']:.0f}%).")
        else:
            out.append(f"{x['name']} is new spending this month, heading for about {_n(x['projected'])} {c}.")
    # 4. trend
    t = f.get("trend")
    if t and abs(t["pct_per_month"]) >= 3:
        fit = "a steady pattern" if t["r2"] >= 0.6 else "a loose pattern" if t["r2"] >= 0.3 else "a weak pattern"
        out.append(f"Over the last {t['months']} months spending has {'risen' if t['slope'] > 0 else 'fallen'} "
                   f"about {_n(abs(t['slope']))} {c} a month ({fit}).")
    # 5. net worth
    p = f["net_worth_path"]
    if abs(p["monthly_change"]) > 0:
        out.append(f"At the current pace net worth reaches about {_n(p['in'][6])} {c} in 6 months "
                   f"and {_n(p['in'][12])} {c} in a year ({'+' if p['monthly_change'] >= 0 else '−'}"
                   f"{_n(abs(p['monthly_change']))} a month).")
    # 6. runway
    r = f["runway"]
    if r["months"] is not None and r["months"] < 3:
        out.append(f"Your cash and accounts cover about {r['months']:.1f} months of spending: "
                   f"aim for 3 months ({_n(3 * r['monthly_spend'])} {c}) as a safety cushion.")
    # 7. debts
    for d in f.get("debts", [])[:2]:
        who = d["name"]
        if d["owes_me"]:
            if d["eta"]:
                out.append(f"{who} should finish paying you back around {d['eta']:%d %b %Y} at the current pace.")
            continue
        if d["eta"]:
            msg = f"The debt to {who} ({_n(d['left'])} {d['currency']}) is paid off around {d['eta']:%d %b %Y}"
            if d["due"] and d["eta"] > d["due"]:
                msg += f", after the due date {d['due']:%d %b}: pay {_n(d['need_per_month'] or d['left'])} a month to make it"
            out.append(msg + ".")
        elif d["due"]:
            need = d["need_per_month"]
            out.append(f"No repayments to {who} lately: {_n(d['left'])} {d['currency']} is due {d['due']:%d %b %Y}"
                       + (f", about {_n(need)} a month." if need else "."))
    # 8. work
    w = f.get("work")
    if w and w["pay_per_day"]:
        out.append(f"Work: about {w['days_per_week']:.1f} days a week at {_n(w['pay_per_day'])} {c} a day, "
                   f"so expect about {_n(w['month_expected'])} {c} from work this month"
                   + (f"; {_n(w['unpaid'])} {c} is still unpaid." if w["unpaid"] else "."))
    if f["confidence"] == "low":
        out.append(f"Only {f['history_days']} days of records so far: treat these as rough until there is a month of data.")
    return out


def to_json(f: dict) -> dict:
    """JSON-safe copy for the Mini App."""
    def conv(v):
        if isinstance(v, dict):
            return {str(k): conv(x) for k, x in v.items() if k not in ("model", "cat_daily", "regular_set")}
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        if isinstance(v, date):
            return v.isoformat()
        if isinstance(v, Decimal):
            return float(v)
        if isinstance(v, float):
            return round(v, 2)
        return v
    return conv(f)


# ---------- report section ----------

def report_rows(f: dict, kind: str) -> tuple[list[list[str]], list[str], str]:
    """(table rows, bullet points, footnote) for the Forecast section of a report.
    kind: day | week | month | year."""
    m, c = f["month"], f["currency"]
    rows: list[list[str]] = []
    rng = lambda lo, hi: f"{_compact(lo)}–{_compact(hi)}"  # noqa: E731
    if kind == "day":
        t = f["tomorrow"]
        rows.append([f"Tomorrow ({t['day']:%a})", _n(t["spend"])])
    if kind in ("day", "week"):
        w = f["week"]
        rows.append(["Next 7 days", _n(w["spend"])])
    rows.append([f"{m['label']} spending", _n(m["spend"])])
    rows.append(["  likely range", rng(m["spend_low"], m["spend_high"])])
    if m["income"] > 0:
        rows.append([f"{m['label']} income", _n(m["income"])])
        rows.append(["Expected savings", _n(m["net"])])
    if kind in ("month", "year"):
        nm = f["next_month"]
        rows.append([f"{nm['label']} spending", _n(nm["spend"])])
        p = f["net_worth_path"]
        for k in (3, 6, 12):
            rows.append([f"Net worth in {k} mo", _n(p["in"][k])])
        r = f["runway"]
        if r["months"] is not None:
            rows.append(["Cash cushion", f"{r['months']:.1f} mo"])
    w = f.get("work")
    if w and w["pay_per_day"] and kind != "day":
        rows.append(["Work this month", _n(w["month_expected"])])
    points = list(f["conclusions"])
    limit = {"day": 3, "week": 5}.get(kind, 8)
    # bills and paydays due soon
    soon = f["week"]["bills"] if kind in ("day", "week") else m["upcoming_bills"]
    for b in soon[:3]:
        points.insert(1, f"{b['name']}: about {_n(b['amount'])} {c} usually goes out around {b['day']:%d %b}.")
        limit += 1
    for b in m["upcoming_income"][:2]:
        if kind in ("week", "month", "year"):
            points.insert(1, f"{b['name']}: about {_n(b['amount'])} {c} usually comes in around {b['day']:%d %b}.")
            limit += 1
    conf = {"low": "low", "medium": "medium", "high": "high"}[f["confidence"]]
    note = (f"Confidence {conf} ({f['history_days']} days of records). Method: your average for each weekday "
            f"over the last 90 days plus regular bills; the range covers about 8 in 10 outcomes.")
    return rows, points[:limit], note
