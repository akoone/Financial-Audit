"""Read-only data feed for Power BI, Excel or Google Sheets.

Each user gets a private link: GET /bi/<token>/<table>.csv. Power BI loads it with
Get data > Web and refreshes it on its own schedule. Only that user's data is returned,
and nothing can be changed through it. /powerbi new replaces the token (old links stop)."""
from __future__ import annotations

import csv
import io
import secrets
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import services as sv
from .models import Snapshot, Transaction, User, WorkNote

TABLES = {
    "transactions": "Every income, expense, transfer and adjustment, one row each",
    "monthly": "Income, expenses, net savings and savings rate per month",
    "categories": "Spending and income per category per month",
    "accounts": "Each account today: balance, value in base currency, asset or liability",
    "networth": "Daily record of assets, liabilities and net worth",
    "work": "Work days: person, hours, pay, paid or waiting",
}


async def ensure_token(s: AsyncSession, user: User, new: bool = False) -> str:
    if new or not user.data_token:
        user.data_token = secrets.token_urlsafe(24)
        await s.flush()
    return user.data_token


async def user_for_token(s: AsyncSession, token: str) -> User | None:
    if not token or len(token) < 20:
        return None
    return (await s.execute(select(User).where(User.data_token == token))).scalar_one_or_none()


def links(base_url: str, token: str) -> dict[str, str]:
    return {name: f"{base_url}/bi/{token}/{name}.csv" for name in TABLES}


def _num(v) -> str:
    return f"{Decimal(str(v or 0)):.2f}"


async def rows(s: AsyncSession, user: User, table: str) -> tuple[list[str], list[list]]:
    c = user.base_currency
    if table in ("transactions", "monthly", "categories"):
        txs = list((await s.execute(select(Transaction).where(Transaction.user_id == user.id)
                                    .order_by(Transaction.occurred_on, Transaction.id))).unique().scalars())
    if table == "transactions":
        head = ["id", "date", "year", "month", "type", "account", "category", "merchant", "note",
                "amount", "currency", f"amount_{c}", f"signed_{c}", "source"]
        out = []
        for t in txs:
            base = Decimal(str(t.base_amount))
            out.append([t.id, t.occurred_on.isoformat(), t.occurred_on.year, t.occurred_on.strftime("%Y-%m"), t.type,
                        t.account.name, t.category.name if t.category else "", t.merchant, t.note,
                        _num(abs(Decimal(str(t.amount)))), t.currency, _num(abs(base)), _num(base), t.created_via])
        return head, out
    if table == "monthly":
        agg: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0), 0])
        for t in txs:
            if t.type not in ("income", "expense"):
                continue
            a = agg[t.occurred_on.strftime("%Y-%m")]
            a[0 if t.type == "income" else 1] += abs(Decimal(str(t.base_amount)))
            a[2] += 1
        head = ["month", f"income_{c}", f"expenses_{c}", f"net_{c}", "savings_rate_pct", "transactions"]
        out = [[m, _num(i), _num(e), _num(i - e), f"{(i - e) / i * 100:.1f}" if i else "", n]
               for m, (i, e, n) in sorted(agg.items())]
        return head, out
    if table == "categories":
        agg2: dict[tuple, Decimal] = defaultdict(Decimal)
        for t in txs:
            if t.type in ("income", "expense"):
                agg2[(t.occurred_on.strftime("%Y-%m"), t.type, t.category.name if t.category else "Uncategorized")] += \
                    abs(Decimal(str(t.base_amount)))
        head = ["month", "type", "category", f"amount_{c}"]
        return head, [[m, k, n, _num(v)] for (m, k, n), v in sorted(agg2.items())]
    if table == "accounts":
        nw = await sv.net_worth(s, user)
        head = ["account", "type", "currency", "balance", f"value_{c}", "side", "in_net_worth"]
        out = []
        for acc, bal, in_base in nw.lines:
            if acc.type in sv.DEBT_ACCOUNT_TYPES:
                side = "personal debt"
            else:
                side = "liability" if acc.type in sv.LIABILITY_TYPES else "asset"
            out.append([acc.name, acc.type, acc.currency, _num(bal), _num(in_base), side,
                        "yes" if acc.include_in_net_worth and side != "personal debt" else "no"])
        return head, out
    if table == "networth":
        snaps = list((await s.execute(select(Snapshot).where(Snapshot.user_id == user.id)
                                      .order_by(Snapshot.day))).scalars())
        head = ["date", f"assets_{c}", f"liabilities_{c}", f"net_worth_{c}"]
        return head, [[x.day.isoformat(), _num(x.assets), _num(x.liabilities), _num(x.net_worth)] for x in snaps]
    if table == "work":
        notes = list((await s.execute(select(WorkNote).where(WorkNote.user_id == user.id, WorkNote.worked.is_(True))
                                      .order_by(WorkNote.day))).scalars())
        head = ["date", "month", "person", "worked_with", "hours", "hours_entered", f"day_pay_{c}", f"extra_pay_{c}",
                f"total_pay_{c}", "paid", "paid_on"]
        return head, [[n.day.isoformat(), n.day.strftime("%Y-%m"), n.client, n.coworkers or "", f"{n.minutes / 60:.2f}",
                       "yes" if n.hours_entered else "no", _num(n.pay), _num(n.extra_pay), _num(n.total_pay),
                       "yes" if n.paid else "no", n.paid_on.isoformat() if n.paid_on else ""] for n in notes]
    raise KeyError(table)


async def csv_bytes(s: AsyncSession, user: User, table: str) -> bytes:
    head, data = await rows(s, user, table)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows(data)
    return buf.getvalue().encode("utf-8-sig")
