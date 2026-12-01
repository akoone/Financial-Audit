# Power BI (and Excel / Google Sheets)

The bot gives every user private, read-only links to their own data as CSV tables.
Power BI loads them with **Get data → Web** and refreshes them whenever you press Refresh
(or on a schedule in the Power BI service).

## Get your links

- In Telegram: send `/powerbi`
- In the app: **More → Your records → 📈 Power BI / Excel live links** (each link has a Copy button)

Each link looks like `https://<your-bot-address>/bi/<secret>/<table>.csv`.
Anyone with a link can read that table, so keep the links private. If one leaks, send
`/powerbi new` (or tap **Make new links**): every old link stops working at once.

## Tables

| Table | One row per | Columns |
|---|---|---|
| `transactions` | entry | id, date, year, month, type, account, category, merchant, note, amount, currency, amount_<BASE>, signed_<BASE>, source |
| `monthly` | month | month, income, expenses, net, savings_rate_pct, transactions |
| `categories` | month × type × category | month, type, category, amount |
| `accounts` | account (today) | account, type, currency, balance, value, side (asset / liability / personal debt), in_net_worth |
| `networth` | day (nightly record) | date, assets, liabilities, net_worth |
| `work` | work day | date, month, person, hours, hours_entered, day_pay, extra_pay, total_pay, paid, paid_on |

`<BASE>` is your base currency (for example `amount_KRW`). In `signed_<BASE>` expenses are negative
and income positive, so a plain SUM gives the net. `type` is one of income, expense, transfer, adjustment.

## Power BI Desktop, step by step

1. **Home → Get data → Web**, paste the `transactions` link, **OK**, then **Load**.
2. Repeat for `monthly`, `networth`, `accounts` and `work` (whichever you want).
3. In Power Query (Transform data), set `date` columns to **Date** and amount columns to
   **Decimal number** if Power BI didn't do it itself. Use locale *English (United States)* so the
   dots are read as decimal points.
4. **Close & Apply**. Press **Refresh** any time for the latest data.

Excel: **Data → From Web**, paste a link. Google Sheets: `=IMPORTDATA("link")`.

## Suggested measures (DAX)

```DAX
Income   = CALCULATE(SUM(transactions[amount_KRW]), transactions[type] = "income")
Expenses = CALCULATE(SUM(transactions[amount_KRW]), transactions[type] = "expense")
Net savings  = [Income] - [Expenses]
Savings rate = DIVIDE([Net savings], [Income])
Expenses prev month = CALCULATE([Expenses], DATEADD(transactions[date], -1, MONTH))
Expenses vs prev    = DIVIDE([Expenses] - [Expenses prev month], [Expenses prev month])
```

Replace `KRW` with your base currency. `DATEADD` needs a date table: **Modeling → New table**,
`Calendar = CALENDARAUTO()`, mark it as a date table and relate `Calendar[Date]` to `transactions[date]`.

## A report page like the bot's monthly report

- **Cards** (top row): Income, Expenses, Net savings, Savings rate, each with *Expenses vs prev* style
  comparison in the subtitle.
- **Line chart**: `networth[date]` on the axis, `net_worth` as the value.
- **Clustered bar**: `transactions[category]` with Expenses, filtered to type = expense.
- **Table**: month, income, expenses, net, savings_rate_pct from `monthly`.
- **Slicer**: `transactions[month]`.
