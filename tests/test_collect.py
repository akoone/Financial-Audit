"""Data collection helpers: several entries per message, repeating entries, reminder, balance check."""
from datetime import date, datetime
from decimal import Decimal

from aiogram.types import Document, Message, Update
from sqlalchemy import select

from app import collect, services as sv
from app.models import DayMark, RecurringRule, Transaction, User
from test_bot_flow import CHAT, TG, cb, env, msg, texts  # noqa: F401  (env is a fixture)


def test_schedule_dates():
    assert collect.occurrence_on_or_after("month", 31, date(2026, 2, 3)) == date(2026, 2, 28)
    assert collect.next_after("month", 31, date(2026, 2, 28)) == date(2026, 3, 31)
    assert collect.next_after("month", 5, date(2026, 12, 5)) == date(2027, 1, 5)
    assert collect.occurrence_on_or_after("week", 4, date(2026, 12, 1)) == date(2026, 12, 4)  # Tue -> Fri
    assert collect.next_after("week", 1, date(2026, 12, 1)) == date(2026, 12, 8)


async def _setup(b, dp, sess):
    await dp.feed_update(b, msg("/start"))
    await dp.feed_update(b, cb("setup:USD"))
    texts(sess)


async def _user(s):
    return (await s.execute(select(User))).scalar_one()


async def test_several_entries_in_one_message(env, s):
    b, dp, sess = env
    await _setup(b, dp, sess)
    await dp.feed_update(b, msg("35 coffee\n12 taxi cash\n+2000 salary bank\n100 bank>cash"))
    out = texts(sess)
    assert "Logged 4 entries" in out and "Eating out" in out and "Transport" in out and "Salary" in out
    async with __import__("app").db.session() as s2:
        n = len((await s2.execute(select(Transaction))).unique().scalars().all())
    assert n == 5  # transfer has two legs
    # Undo all removes every one of them
    markup = sess.sent and None
    await dp.feed_update(b, msg("/history"))
    texts(sess)
    async with __import__("app").db.session() as s2:
        ids = sorted((await s2.execute(select(Transaction.id))).scalars())
    await dp.feed_update(b, cb(f"delmany:{ids[0]}:{ids[-1]}"))
    async with __import__("app").db.session() as s2:
        assert not (await s2.execute(select(Transaction.id))).first()


async def test_unparsed_lines_are_reported(env):
    b, dp, sess = env
    await _setup(b, dp, sess)
    await dp.feed_update(b, msg("35 coffee\nhello there\n20 lunch"))
    out = texts(sess)
    assert "Logged 2 entries" in out and "hello there" in out


async def test_repeat_button_and_catch_up(env):
    from app import db
    b, dp, sess = env
    await _setup(b, dp, sess)
    await dp.feed_update(b, msg("500 rent 2026-10-05"))
    texts(sess)
    async with db.session() as s2:
        t = (await s2.execute(select(Transaction))).unique().scalar_one()
    await dp.feed_update(b, cb(f"rep:{t.id}"))
    await dp.feed_update(b, cb(f"repset:{t.id}:month"))
    assert "Repeats monthly on day 5" in texts(sess)
    async with db.session() as s2:
        rule = (await s2.execute(select(RecurringRule))).scalar_one()
        assert rule.next_on == date(2026, 11, 5)
        user = await _user(s2)
        made = await collect.run_due(s2, user, date(2026, 12, 10))
        assert [m.occurred_on for m in made] == [date(2026, 11, 5), date(2026, 12, 5)]
        assert all(m.created_via == "repeat" and m.amount == Decimal("-500") for m in made)
        assert rule.next_on == date(2027, 1, 5)
        assert await collect.run_due(s2, user, date(2026, 12, 10)) == []  # nothing twice
        await s2.commit()
    await dp.feed_update(b, msg("/repeat"))
    assert "Repeating entries" in texts(sess)
    await dp.feed_update(b, cb(f"ruleoff:{rule.id}"))
    async with db.session() as s2:
        assert not (await s2.get(RecurringRule, rule.id)).active


async def test_repeat_command_logs_today(env):
    from app import db
    b, dp, sess = env
    await _setup(b, dp, sess)
    today = date.today()
    await dp.feed_update(b, msg(f"/repeat monthly {today.day} 9.99 netflix"))
    out = texts(sess)
    assert "Saved" in out and "netflix" in out and "today" in out
    await dp.feed_update(b, msg("/repeat weekly fri +300 freelance bank"))
    assert "every Fri" in texts(sess)
    await dp.feed_update(b, msg("/repeat monthly 40 9 x"))
    assert "Day is 1–31" in texts(sess)
    async with db.session() as s2:
        assert len((await s2.execute(select(RecurringRule))).scalars().all()) == 2


async def test_reminder_only_when_nothing_logged(env):
    from app import db, bot as botmod
    b, dp, sess = env
    await _setup(b, dp, sess)
    async with db.session() as s2:
        user = await _user(s2)
        await botmod.send_reminder(b, s2, user)
    out = texts(sess)
    assert "Nothing logged today" in out and "of 7 days recorded" in out
    today = date.today()
    await dp.feed_update(b, cb(f"dayok:{today}"))
    async with db.session() as s2:
        user = await _user(s2)
        assert (await s2.execute(select(DayMark))).scalar_one().day == today
        assert await collect.day_is_covered(s2, user, today)
        assert await collect.covered_days(s2, user, today) == 1
    texts(sess)
    async with db.session() as s2:
        await botmod.send_reminder(b, s2, await _user(s2))
    assert texts(sess) == ""
    await dp.feed_update(b, msg("/remind off"))
    assert "Reminder off" in texts(sess)
    await dp.feed_update(b, msg("/remind 22:30"))
    assert "22:30" in texts(sess)


async def test_balance_check_by_reply(env):
    from app import db
    b, dp, sess = env
    await _setup(b, dp, sess)
    await dp.feed_update(b, msg("+1000 cash"))
    await dp.feed_update(b, msg("/check"))
    out = texts(sess)
    assert "Balance check" in out and "1,000.00 USD" in out
    async with db.session() as s2:
        cash = await sv.find_account(s2, await _user(s2), "Cash")
    await dp.feed_update(b, cb(f"chk:{cash.id}"))
    prompt = texts(sess)
    assert "Real balance of Cash?" in prompt
    reply = Update(update_id=9001, message=Message(
        message_id=9001, date=datetime.now(), chat=CHAT, from_user=TG, text="850",
        reply_to_message=Message(message_id=9000, date=datetime.now(), chat=CHAT, text=prompt)))
    await dp.feed_update(b, reply)
    out = texts(sess)
    assert "correction of -150.00 USD" in out
    async with db.session() as s2:
        assert await sv.account_balance(s2, await sv.find_account(s2, await _user(s2), "Cash")) == Decimal("850")
    await dp.feed_update(b, msg("/check Cash 850"))
    assert "is right" in texts(sess)


async def test_statement_without_caption_asks_account(env, monkeypatch):
    from app import bot as botmod
    b, dp, sess = env
    await _setup(b, dp, sess)

    async def fake_download(bot, fid):
        return b"Date,Description,Amount\n2026-11-02,Coffee,-4.50\n"
    monkeypatch.setattr(botmod, "_download", fake_download)
    doc = Document(file_id="f1", file_unique_id="u1", file_name="stmt.csv", mime_type="text/csv", file_size=50)
    upd = Update(update_id=9100, message=Message(message_id=9100, date=datetime.now(), chat=CHAT, from_user=TG,
                                                  document=doc))
    await dp.feed_update(b, upd)
    assert "Which account" in texts(sess)
    from app import db
    async with db.session() as s2:
        bank = await sv.find_account(s2, await _user(s2), "Bank")
    from aiogram.types import CallbackQuery
    m = Message(message_id=9101, date=datetime.now(), chat=CHAT, from_user=TG, text="Which account",
                reply_to_message=Message(message_id=9100, date=datetime.now(), chat=CHAT, document=doc))
    await dp.feed_update(b, Update(update_id=9102, callback_query=CallbackQuery(
        id="x", from_user=TG, chat_instance="c", data=f"imp:{bank.id}", message=m)))
    out = texts(sess)
    assert "Imported into <b>Bank</b>: 1 new" in out
