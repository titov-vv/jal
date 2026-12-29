[← Importing and exporting](09-importing.md) | [Contents](README.md) | [Next: Tax reports →](11-taxes.md)

# 10. Reports

Everything JAL knows can be looked at from the **Reports** menu: first what you hold at a date, then what
happened over a period. The lists you work through until they are empty — transfers with one end
missing, portfolio assignments to check — have a menu of their own, **Review**. Each report opens as a
tab, and each has a **Save…** button that writes what you are looking at to an Excel file.

![The Reports menu](img/menu_reports.png)

Most reports share the same two controls:

* a **period** — a preset (*3 months*, *12 months*, *This year*, *Previous year*) plus
  **From** and **To** dates you can set yourself; both days are included, a date set by hand
  switches the preset to *Custom*, and **◀ ▶** step to the previous or next period;
* a **currency** — everything is converted into it for the totals.

---

## Income & spending

*The one to look at first.* What came in and what went out, by category, month by month.

![The income and spending report](img/report_income_spending.png)

* Rows are your category tree; parents show the sum of everything under them.
* Columns are periods — **Periodicity** switches between monthly and weekly columns; years are
  summed into a column of their own.
* The first column is the total for the whole span.
* Green is money in, red is money out.
* Shares received as a stock dividend or vesting count at the value you stated for them: under
  *Dividends* and *Income* respectively (see [Asset Income](06-investments.md#asset-income--the-asset-itself)).

The chart above the table shows the **row you select**; *Spending* to begin with. **Chart** chooses what it draws:

* **By month** (or **By week**, as in **Periodicity**) — a bar for every period, split into the categories under the
  selected one. The coloured squares in the table tell which is which: the eight largest have a colour, all the others
  are grey. The dotted line is the **average**, written above the chart too. The current period isn't over yet, so it
  is left out of the average. Select a category to see it alone, with an average of its own.
* **Year against year** — every month of the last year of the report beside the same month of the year before, which
  doesn't have to be in the period you chose. Above the chart the two years are compared over the months that are over.
* **None** — the table only.

Spending is drawn upwards. For *TOTAL* the income goes up, the spending goes down, and the solid line is what is left.
Point at a bar to see its figures. In a long history the bars stay monthly, only the dates under them get rarer.

![One year against another](img/report_spending_years.png)

Right-click any figure and choose **Show operations** to see the payments behind it: every operation of that
category and of all categories under it, for the period of the column and in the currency of the report, so
the total of the list is the figure you clicked.

## Net worth

What everything you own is worth, and how it got there:

![The net worth report](img/report_net_worth.png)

The chart stacks the parts of your wealth on each other, with debts below zero; the black line is the total. A long
history is drawn as areas instead of bars. The table below has the same numbers, the latest first, with the change since
the previous row in money and in percent. The last row of a period that ends today equals the total of the
[Balances](04-main-window.md) panel with all accounts included.

| Control | What it does |
|---|---|
| **Step** | How often the value is taken: at the end of every day, week, month, quarter or year |
| **Currency** | Everything is converted into it at the rate of each date |
| **Group by** | What the parts are: asset types, account types, currencies of accounts, account tags or single accounts |
| **Show** | The legend and a filter in one. Uncheck a part to leave it out, *Invert* swaps what is shown and hidden |
| **Account** | One account instead of all of them; clear it to return to all |

When something is hidden, *Total* becomes *Selected*: it sums, and its change compares, only what is shown. With more
than eight parts the smallest are put together as *Other*. *Debts* are the accounts with money below zero; they are a
part of their own only among asset types.

Point at a bar or at a cell to see its share of everything, its change and the largest accounts behind it. For a type of
assets the change is split in two: *trades* is what was bought less what was sold, swaps and conversions included, at the
price of the day; *prices and other* is the rest, mostly prices, but also rewards and transfers.

The change includes money you earned and spent as well as prices that moved: for the return on investments see
[Returns](#returns). Transfers between your own accounts don't alter the total, but money still on its way is in neither
account until it arrives.

Long periods by day may take a while: the progress is shown at the bottom of the main window, where *Stop* gives the
calculation up and leaves the report as it was. JAL asks first if it is going to take more than ten seconds. A note below
the table names the assets that had no price, or have only an old one at the last date.

*Balance history chart* in the menu of an account opens this report for that account, by day and in its own currency.

## What changed

Why your [net worth](#net-worth) isn't what it was:

![The what changed report](img/report_what_changed.png)

Two sentences at the top give the answer in short. *Whole period* shows the reasons as bars, the largest first; *By step*
shows them for every day, week, month, quarter or year. The table has the whole period in its first row and the steps
below it. In every row the reasons add up exactly to the change.

| Reason | What it holds |
|---|---|
| **Income**, **Spending** | What you earned and spent, without what has a line of its own below. The charts show their difference as *Saved* |
| **Dividends, interest** | Dividends and interest that were booked |
| **Gains** | Profit and loss of the deals you closed |
| **Prices** | Change of the profit in what you still hold |
| **Currency rates** | Accounts in other currencies became worth more or less |
| **Fees and taxes** | What you paid of both |
| **Transfers** | Transfers with one side missing, and what an exchange cost against the official rate. With one account chosen, also what moved in and out of it |
| **Opening balances**, **Other** | What you owned when the records began, and write-offs. Shown only when there are any |

Point at a bar or a cell to see what the reason means and the categories, assets or accounts it comes from.

**A sale moves profit from Prices to Gains.** A share that earned 500 over the years and is sold this month adds 500 to
*Gains* and takes 500 from *Prices*: nothing fell, the profit only changed its place. When you sold something, look at the
sum of the two; it is in their tooltips.

**Crypto rewards are in Prices.** JAL books staking rewards and airdrops at no cost, so their whole value is profit you
hold, until you sell them. Yield that is earned but not booked yet is there too.

Money is converted at the rate of the day it moved, prices at the rate at the end of the step. So with another step a
little may move between *Prices* and *Currency rates*; the total change stays the same.

## Returns

What your investments earned, in money and in percent a year:

![The returns report](img/report_returns.png)

The sentence at the top is the answer for the row chosen in the table: at first *Total*, all your investing accounts.
Click another row to see it in the sentence and in the chart. The blue line of the chart is the value, the dashed one is
the money that was put in; what is between them was earned, or lost when the dashed line is above.

| Control | What it does |
|---|---|
| **Whole period**, **By step** | One figure for the period, or one for every month, quarter or year: see [below](#returns-month-by-month) |
| **Group by** | Rows of the table: single accounts, account types, account tags, currencies of accounts or [portfolios](#returns-by-portfolio) |
| **Show** | Which of the rows the sentence and the chart are about, the same as a click on it |
| **Count** | *Whole accounts* or *Securities only*, see below |
| **Before taxes** | Leaves taxes out, as if you paid them from another pocket. Otherwise they lower the return, as fees always do |
| **Compare with deposit** | The yearly rate of a deposit to compare with, *No* at first: see [below](#compared-with-a-deposit) |

**Whole accounts** counts everything in an account, idle money included. What comes from outside is *put in*: transfers,
pay, opening balances. What goes outside is *taken out*: transfers and spending. Transfers between your investing accounts
are inside the total, but count for each of the accounts. **Securities only** leaves the money of the accounts out: what
you bought is *put in*; sales, dividends and interest are *taken out*. It tells how good your choices were, the whole
accounts tell what you got.

| Column | Meaning |
|---|---|
| **At start**, **At end** | The value at both ends of the period |
| **Put in**, **Taken out** | The money and assets that moved in between |
| **Earned** | *At end* + *Taken out* − *At start* − *Put in*: gains, dividends, interest and prices, less fees and taxes |
| **Earned, % of money in** | The same to the most money that was in at once |
| **Return, % a year** | The yearly interest that would give the same result on the same money and dates. Spreadsheets call it XIRR |

The yearly return is empty when the money was in for too short a time: 2 % in a week isn't 180 % a year. It may also be
that no single rate fits. The tooltip of the cell tells which.

Money exchanged between your accounts counts at the rate you really paid, not at the official one. The tooltips of
*Put in* and *Taken out* name the difference, if there is any.

Term deposits aren't included. A note below the table names the assets that had no price: their return can't be trusted.

### Compared with a deposit

Was it worth the risk? Type a yearly rate in *Compare with deposit*, and a line below the summary tells what the same money
would have earned in a deposit at this rate, and how far ahead or behind you are. The chart gets a line of the deposit, in
the color of the mark beside that text:

![Returns compared with a deposit](img/report_returns_deposit.png)

The deposit gets what you put in and gives what you took out on the same days, in the currency of the report. Interest is
added to it all the time and isn't taxed: type a lower rate to count a tax. At a rate equal to your *Return, % a year* it
ends with exactly what you have. If you took out more than the deposit would have, it goes below zero, as if you
borrowed the rest at the same rate.

### Returns month by month

*By step* shows when it was earned. Choose whose steps to see in *Show*, or double-click a row of the table:

![Returns by step](img/report_returns_steps.png)

The bars are what was earned at every step, in percent of the money that was in. The table has the whole period in its
first row and the steps below it, the latest first, with the same columns. What was *Earned* at the steps adds up to the
whole period; the percentages don't, as each has its own money. Money you put in or took out isn't a result, nor are shares
moved in from another account. The yearly return is shown for steps of a year only.

To see dividends, fees and taxes of one account by month choose the account in [What changed](#what-changed); its money and
assets at the end of each month are in [Net worth](#net-worth), grouped by asset type.

### Returns by portfolio

A portfolio holds lots of securities and no money, so grouped by *Portfolio* the report counts securities only. A row has
everything its lots cost and brought, whatever account they are in:

* a sale brings money to the portfolios of the lots it took, in proportion to their quantities;
* a dividend goes to the lots held before the ex-date, also when the broker paid it to another of your accounts there;
* when a lot of one portfolio is swapped, as a sale, for a lot of another one, the first gives it away at the market
  price and the second pays that price.

*Unassigned* always has the last row, for lots without a portfolio and for payments of assets you didn't hold. So the rows
add up to the same total as *Securities only* does for accounts, however many lots are assigned.

## Asset portfolio

What you own, on a chosen date:

![The portfolio report](img/report_portfolio.png)

| Column | Meaning |
|---|---|
| **Qty** | How many units you hold; a tiny quantity is written [compactly](04-main-window.md#how-the-amounts-are-shown) |
| **Since** | When the oldest lot you still hold was bought |
| **Open** | The average price you paid for what you still hold |
| **Last** | The most recent price JAL has |
| **Share, %** | The weight of the row in the group right above it, not in the whole portfolio |
| **P/L, %** and **P/L** | Unrealised profit — what you would gain if you sold at *Last* |
| **Paid** | What the position has already paid you: dividends and coupons, and shares received as a stock dividend or by vesting at the value they were booked at. Coins received at no cost, like staking rewards, are not here: they are part of **P/L** |
| **Value** | Quantity × *Last*, in the account's currency |
| **P/L, …** | The profit in the common currency: what the position is worth now less what you paid, each purchase at the exchange rate of its day |
| **Value, …** | *Value* converted into the common currency |
| **% a year, …** | The yearly return, in the common currency, of what you hold now since it was bought |

**Group by** rearranges everything — by currency and account, by asset, by country, by the tag on
the account it is held in, by the
[status](03-first-steps.md#step-2--create-your-accounts) of that account, or by
[portfolio](06-investments.md#portfolios).
**Accounts** says how deep the report reaches: *Active accounts only*, *With background accounts*
(the default) or *With closed accounts*. Grouped by status, the background positions come as one
folded group with its own total — open it to see what is inside.

The columns to the right of the thick line are in the **common currency**.

**P/L in your own currency may tell another story than P/L.** A bond bought for 1,967 dollars and worth 2,028 now is 61
dollars in profit. But if a dollar was 0.918 euro then and is 0.876 now, you paid 1,806 euro for what is worth 1,777:
a loss of 29. Point at the figure to see what it is made of: the price gave 53 and the currency took 83. The currency
is the one of the account, whatever the company or the coin itself depends on. Money has no purchase price, so what the
rates did to it is only in [What changed](#what-changed).

**% a year** takes everything into account: what you paid with the fees, the dividends and coupons after
tax at their dates, the exchange rates and the value now. It makes positions bought at different times
comparable: 20 % in four years is 4.7 % a year. Groups have it too, counted from all the money in them, not as an average. A position moved
between accounts keeps its purchase date. The cell is empty when the money was in for too short a time,
as a rule less than a year, and when the position cost nothing, as staking rewards do.

> The [Returns](#returns) report may show another figure for the same account: it also counts what you
> have sold since, while this column is only about what you still hold. If you never sold anything and
> moved nothing in, and look at *Securities only* since the first purchase, the two agree.

Right-click a position for its [details](06-investments.md#position-details-lots-chart-and-tax) —
lots, price chart and tax estimate — or to give the asset a country. The same menu folds the groups: **Expand all**, **Collapse all**, and — when the report is
grouped by more than one thing — **Expand to level N**, which opens the groups down to that level.

In the picture **Share, %** of ETH is 58.39: it makes 58 % of the *Cold Wallet*, which itself is 8 % of the
group above it. The shares inside one group add up to 100 %.

> A position with no recent price is valued at the last price JAL has, however old. If a figure looks
> stale, download quotes ([chapter 9](09-importing.md)).

## Deals by account

Every position you have **closed**, with the profit it produced:

![The deals report](img/report_deals.png)

One line per closed deal: when it was opened and closed, at what prices, the quantity, the fees, and
the profit in money and per cent. **P/L after fees** already has the deal's fees taken off, those of opening
and of closing it, and so does **P/L, %**. A swap booked as a conversion closes nothing here: its result
appears on the deal that finally sells what it bought. **Group by** can group them by asset, by the date they were opened
or closed, or by combinations of those. The **Total** at the bottom is the realised profit for the
period — the figure most tax authorities are interested in. The **Portfolio** box shows the deals of one
[portfolio](06-investments.md#portfolios), as its own sales took the lots.

## Assets' payments

Every dividend, coupon and reward an account has received:

![The payments report](img/report_payments.png)

Date, asset, kind of payment, amount, tax withheld and the note. The totals at the bottom are what
the account earned in payments over the period, and what was withheld from it. With a
[portfolio](06-investments.md#portfolios) chosen in the **Portfolio** box, each payment shows that
portfolio's share: the amount split by how many units it held before the ex-date.

## Deposits

Term deposits — described in full in [chapter 7](07-deposits.md). Right-click a deposit to rename it
or to give it a picture.

![The deposits report](img/report_deposits.png)

## Staked positions

What you have staked, where, what it is worth, and what it has accrued but not yet paid out —
including the [rewards that wait at a distributor](08-crypto.md#rewards-waiting-to-be-claimed) until
you claim them, and the [receipt tokens you hold in a wallet](08-crypto.md#wrapped-positions) (their
*Accrued* is filled only for a rebasing token). *Quantity* and *Accrued* are in the row's own asset;
*Value* and *Accrued value* are in the currency chosen for the report, and *Value* already includes what
*Accrued value* shows.

![The staked positions report](img/report_staking.png) Right-click a position to rename it or to chart what it has accrued. See
[chapter 8](08-crypto.md#staking).

## Operations by category, peer or tag

Under **Reports → Operations** there are three reports with the same shape: pick a category, a peer
or a tag, and see every operation that carries it.

![Operations by tag](img/report_by_tag.png)

The example above answers *"what did that holiday cost me?"* — five operations under different
categories, brought together by their tag, totalled in one currency.

![Operations by category](img/report_by_category.png)

The *by category* one is also what opens when you right-click a figure in the *Income & spending*
report and choose **Show operations** — that is how you get from a total to the payments that made it.
Tick **Include subcategories** to list the categories under the chosen one as well; a **Category** column
then says which is which.

## The Review menu

Two lists to work through rather than to read: keep them empty and the rest of JAL stays right.

![The Review menu](img/menu_review.png)

### Unsettled transfers

Movements that know only one of their ends — mostly from blockchain fetches and statement imports:

![The unsettled transfers report](img/report_unsettled.png)

Sent legs are on the left — money or an asset "in transit", totalled below — and arrived legs on the
right, already counted in the account they landed on. Pick a leg on one side to rank the other side
against it, pick its counterpart, and press **Match**, **Swap**, **Bridge** or **Refund** below the
lists. A leg without a counterpart is settled from the buttons above: **Assign** an account of yours
or a staked position, or write it off as **Dust**. **Save…** writes both lists, one
sheet each. See [chapter 8](08-crypto.md#transfers-with-one-end-missing).

Money sent to or received from a person never finds a second account. **Payment…** asks for a peer, a category and a note for that category and
replaces the leg by a spending when the money left and by an income when it arrived. The description of
the transfer becomes the note of the operation, and a fee of the transfer becomes a *Fees* line of it.

Keeping this list empty is what keeps your balances honest.

### Portfolio review

The [portfolio](06-investments.md#portfolios) assignments that need a look:

![The portfolio review](img/report_portfolio_review.png)

* **Spill** — a sale assigned to a portfolio ran out of that portfolio's lots and took lots of the
  portfolios named in *Other portfolios*.
* **Unassigned** — lots without a portfolio in a position that holds assigned lots too: typically a
  new purchase from a statement, or a reward.

Pick a row to see its operation below. Right-click for **Set portfolio…** or **Remove from portfolio**,
which apply to the operation of every selected row. **Refresh** reads the list again after you
change operations elsewhere.

## Saving a report

**Save…** writes the report to an `.xlsx` spreadsheet, exactly as it is shown — same rows, same
columns, same grouping. A report that is a chart is saved as a `.png` picture instead.

---

[← Importing and exporting](09-importing.md) | [Contents](README.md) | [Next: Tax reports →](11-taxes.md)
