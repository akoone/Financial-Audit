"""Helpers that keep the record complete with little typing: repeating entries, the evening
'anything to log?' check, and days the user confirmed as having nothing to log."""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import services as sv
from .models import Account, Category, DayMark, RecurringRule, Transaction, User

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MAX_CATCH_UP = 24  # never post more than this many missed repeats of one rule at once


def _month_day(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def occurrence_on_or_after(every: str, day: int, start: date) -> date:
    """First date on or after `start` when a rule with this schedule is due."""
    if every == "week":
        return start + timedelta(days=(day - start.weekday()) % 7)
    d = _month_day(start.year, start.month, day)
    if d >= start:
        return d
    y, m = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return _month_day(y, m, day)


def next_after(every: str, day: int, after: date) -> date:
    return occurrence_on_or_after(every, day, after + timedelta(days=1))


def describe(rule: RecurringRule) -> str:
    if rule.every == "week":
        return f"every {WEEKDAYS[rule.day]}"
    return f"monthly on day {rule.day}"


async def rules(s: AsyncSession, user: User) -> list[RecurringRule]:
    return list((await s.execute(select(RecurringRule).where(
        RecurringRule.user_id == user.id, RecurringRule.active.is_(True)).order_by(RecurringRule.next_on))).scalars())


async def add_rule(s: AsyncSession, user: User, account: Account, kind: str, amount: Decimal, currency: str,
                   category: Category | None, note: str, every: str, day: int, first_on: date) -> RecurringRule:
    rule = RecurringRule(user_id=user.id, account_id=account.id, kind=kind, amount=abs(amount),
                         currency=currency.upper(), category_id=category.id if category else None,
                         note=note[:255], every=every, day=day, next_on=first_on)
    s.add(rule)
    await s.flush()
    return rule


async def rule_from_transaction(s: AsyncSession, user: User, t: Transaction, every: str) -> RecurringRule:
    """Repeat an entry that was just logged: the next one is due one period after it."""
    day = t.occurred_on.weekday() if every == "week" else t.occurred_on.day
    return await add_rule(s, user, t.account, t.type, abs(t.amount), t.currency, t.category,
                          t.merchant or t.note, every, day, next_after(every, day, t.occurred_on))


async def run_due(s: AsyncSession, user: User, today: date | None = None) -> list[Transaction]:
    """Log every repeat that has come due (catching up after downtime) and move each rule on."""
    today = today or sv.local_today(user)
    made = []
    for rule in await rules(s, user):
        n = 0
        while rule.next_on <= today and n < MAX_CATCH_UP:
            acc = await s.get(Account, rule.account_id)
            if acc is None or acc.archived:
                rule.active = False
                break
            cat = await s.get(Category, rule.category_id) if rule.category_id else None
            made.append(await sv.add_transaction(s, user, acc, rule.kind, rule.amount, rule.currency, cat,
                                                 note=rule.note, on=rule.next_on, created_via="repeat",
                                                 external_ref=f"rule:{rule.id}:{rule.next_on}"))
            rule.next_on = next_after(rule.every, rule.day, rule.next_on)
            n += 1
        if n >= MAX_CATCH_UP:
            rule.next_on = occurrence_on_or_after(rule.every, rule.day, today + timedelta(days=1))
    await s.flush()
    return made


def _local_midnight_utc(user: User, day: date) -> datetime:
    try:
        tz = ZoneInfo(user.timezone or "UTC")
    except Exception:
        tz = timezone.utc
    return datetime.combine(day, time(0), tz).astimezone(timezone.utc).replace(tzinfo=None)


async def day_is_covered(s: AsyncSession, user: User, day: date) -> bool:
    """True when something was logged for that day, typed in on that day, or the day was marked done.
    Automatic entries (repeats) don't count: they say nothing about what else was spent."""
    q = select(Transaction.id).where(Transaction.user_id == user.id, Transaction.created_via != "repeat")
    if (await s.execute(q.where(Transaction.occurred_on == day).limit(1))).first():
        return True
    start = _local_midnight_utc(user, day)
    if (await s.execute(q.where(Transaction.created_at >= start,
                                Transaction.created_at < start + timedelta(days=1)).limit(1))).first():
        return True
    return (await s.execute(select(DayMark.id).where(DayMark.user_id == user.id, DayMark.day == day))).first() is not None


async def covered_days(s: AsyncSession, user: User, end: date, days: int = 7) -> int:
    start = end - timedelta(days=days - 1)
    tx_days = set((await s.execute(select(Transaction.occurred_on).where(
        Transaction.user_id == user.id, Transaction.created_via != "repeat",
        Transaction.occurred_on.between(start, end)).distinct())).scalars())
    marks = set((await s.execute(select(DayMark.day).where(
        DayMark.user_id == user.id, DayMark.day.between(start, end)))).scalars())
    return len(tx_days | marks)


async def mark_day(s: AsyncSession, user: User, day: date) -> None:
    exists = (await s.execute(select(func.count(DayMark.id)).where(
        DayMark.user_id == user.id, DayMark.day == day))).scalar_one()
    if not exists:
        s.add(DayMark(user_id=user.id, day=day))
        await s.flush()


async def accounts_to_check(s: AsyncSession, user: User) -> list[tuple[Account, Decimal]]:
    """Everyday money accounts whose balance the user can compare with reality (cash, bank, cards)."""
    from .models import VALUED_TYPES
    out = []
    for a in await sv.accounts(s, user):
        if a.type in VALUED_TYPES or a.type in ("debt", "receivable"):
            continue
        out.append((a, await sv.account_balance(s, a)))
    return out
