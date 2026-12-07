from datetime import date, timedelta
from decimal import Decimal

from app import forecast as fc, services as sv
from app.reports import build_report

TODAY = date(2026, 12, 7)


async def seed(s):
    u = await sv.create_user(s, 1, "Test", "USD", "UTC")
    card = await sv.find_account(s, u, "Card")
    bank = await sv.find_account(s, u, "Bank")
    food = await sv.category_by_name(s, u, "Groceries", "expense")
    housing = await sv.category_by_name(s, u, "Eating out", "expense")
    salary = await sv.category_by_name(s, u, "Salary", "income")
    d = date(2026, 8, 1)
    while d <= TODAY:
        # 10 on weekdays, 30 on weekends
        await sv.add_transaction(s, u, card, "expense", Decimal(30 if d.weekday() >= 5 else 10), category=food, on=d)
        if d.day == 20:
            await sv.add_transaction(s, u, bank, "expense", Decimal(500), category=housing, on=d)
        if d.day == 5:
            await sv.add_transaction(s, u, bank, "income", Decimal(2000), category=salary, on=d)
        d += timedelta(days=1)
    return u, None


def test_linear_fit():
    slope, icpt, r2 = fc.linear_fit([1, 2, 3, 4])
    assert round(slope, 6) == 1 and round(icpt, 6) == 1 and round(r2, 6) == 1


def test_find_regular():
    months = [date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]
    items = {"Rent": {m: [(20, 500.0)] for m in months},
             "Food": {m: [(d, 10.0) for d in range(1, 29)] for m in months}}
    reg = fc.find_regular(items, months, 800)
    assert reg == {"Rent": {"amount": 500.0, "day": 20}}


async def test_forecast_month_end(s):
    u, _ = await seed(s)
    f = await fc.build_forecast(s, u, TODAY)
    assert f["has_data"] and f["confidence"] == "high"
    m = f["month"]
    # Dec 8-31: 24 days = 18 weekdays*10 + 6 weekend days*30 = 360, plus the 500 bill on the 20th
    spent = m["spent"]
    assert abs(m["spend"] - (spent + 360 + 500)) < 1
    assert m["spend_low"] <= m["spend"] <= m["spend_high"]
    assert [b["name"] for b in m["upcoming_bills"]] == ["Eating out"]
    assert m["upcoming_bills"][0]["day"] == date(2026, 12, 20)
    assert m["income"] == 2000  # salary already in on the 5th, not counted twice
    assert f["tomorrow"]["spend"] == 10  # Tuesday
    assert f["regular_income"][0]["name"] == "Salary"
    assert f["conclusions"] and "December" in f["conclusions"][0]
    assert f["net_worth_path"]["in"][12] > f["net_worth"]
    json = fc.to_json(f)
    assert json["month"]["upcoming_bills"][0]["day"] == "2026-12-20"


async def test_forecast_empty(s):
    u = await sv.create_user(s, 2, "New", "USD", "UTC")
    f = await fc.build_forecast(s, u, TODAY)
    assert not f["has_data"] and f["conclusions"]


async def test_debt_payoff(s):
    u, _ = await seed(s)
    debt = await sv.open_debt(s, u, "borrowed", "Ali", Decimal(900), on=TODAY - timedelta(days=60),
                              due=TODAY + timedelta(days=30))
    await sv.repay_debt(s, u, debt, Decimal(100), on=TODAY - timedelta(days=30))
    await sv.repay_debt(s, u, debt, Decimal(100), on=TODAY - timedelta(days=1))
    f = await fc.build_forecast(s, u, TODAY)
    d = next(x for x in f["debts"] if x["name"] == "Ali")
    assert d["left"] == 700 and d["eta"] and d["late"]  # ~100 a month will not clear 700 in a month


async def test_reports_have_forecast(s):
    u, _ = await seed(s)
    for kind in ("day", "week", "month"):
        rep = await build_report(s, u, kind, TODAY, with_ai=False)
        assert "Forecast" in rep.text and "What the data says" in rep.text
        assert rep.forecast_chart and rep.forecast_chart[:4] == b"\x89PNG"
