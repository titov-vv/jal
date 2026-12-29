[← Money in and money out](05-everyday-money.md) | [Contents](README.md) | [Next: Term deposits →](07-deposits.md)

# 6. Investments

If you own shares, funds, bonds or crypto, JAL can tell you what they are worth, what they cost you,
what they have paid out and how much of the difference is profit. This chapter covers the ordinary
investment life-cycle. Crypto has extras of its own, in [chapter 8](08-crypto.md).

## Setting up an investment account

Create the account as in [chapter 3](03-first-steps.md), with two particulars:

* **Type** = *Broker account* (or *Crypto exchange* for a crypto venue);
* **Investing** ticked — this is what allows the account to hold assets and not only money.

![An investment account](img/dlg_account_edit.png)

Under **Account details** it is worth adding:

* **Account #** — your account number at the broker. Statement imports match on it.
* **Country** — where the broker is. Tax reports use it.
* **Precision** — how many decimals the account counts money in (2 for a normal broker; more for
  crypto venues).

Then fund it. Money reaching a broker comes from another account of yours, so it is a **Transfer** —
and if the currencies differ, the transfer itself states the exchange (see
[chapter 5](05-everyday-money.md#changing-currency)).

## Assets and their listings

An **asset** is the thing itself — *Acme Industries Inc.* A **listing** (JAL calls it a *symbol*) is
one way that thing is traded: a ticker, in a currency, on an exchange. One asset can have several
listings; the same share may trade in New York in dollars and in Frankfurt in euros.

A listing also belongs to one period of the asset. When a split changes the ISIN or a company is
renamed, the asset keeps its history and gets a new listing; the old one stays, with *Act.*
unticked, so that the operations recorded under it keep their ticker and ISIN. Two active listings
of one asset can't share a ticker, a currency and an exchange.

Open **Data → Assets** to see everything JAL knows about:

![The list of assets](img/dlg_assets.png)

Note that currencies are assets too — that is how JAL can treat an exchange rate and a share price
as the same kind of fact.

Select one and press the pencil button to open it:

![Editing an asset](img/dlg_asset_edit.png)

| Part | What it is for |
|---|---|
| **Asset name** | The full name of the company or fund. |
| **Type** | *Shares*, *Bonds*, *ETFs*, *Funds*, *Commodities*, *Derivatives*, *Forex*, *Crypto-currency*, *Money*. |
| **Country** | Where the issuer is registered. Tax reports care about this. |
| **Asset attributes** | Extra facts: a bond's *principal*, an *expiry* date, a CoinGecko id for a coin, the *protocol* a receipt token belongs to (see [chapter 8](08-crypto.md#wrapped-positions)), *pegged to* — the currency a stablecoin follows, which makes a swap into or out of it a sale (see [chapter 8](08-crypto.md#swap--one-asset-exchanged-for-another)) — *don't load quotes* for an asset its source has no new prices for (see [Prices](#prices)) — and *rebasing* for a receipt token whose quantity grows on its own. An Aave v3 aToken gets both when it is first imported; set *rebasing* on another such token yourself, and saving the asset then offers to book apart the interest left inside its earlier wrappings. |
| **Symbols** | The listings: ticker, currency, exchange. **The exchange decides where prices are downloaded from.** |
| **Identifiers** | ISIN, CUSIP, FIGI, contract addresses — how the asset is named in statements and on chains. |

> **You rarely create assets by hand.** Importing a broker statement creates every asset it mentions,
> with its identifiers filled in. Add one manually only when you enter trades by hand.

### Adding a currency

Tick it in **Settings → Preferences → Currencies** and press **OK**. It then becomes available to
accounts and to the currency boxes everywhere. See
[chapter 12](12-settings-and-maintenance.md#currencies).

## Shares you already own

If you bought something before you began with JAL, you don't have to enter the old purchase and invent the
money for it. Press **+ → Opening Balance** and set **Type** to *Asset*:

![Shares owned before the start](img/op_opening_asset.png)

* **Acquired on** — the day you bought it. Your holding period and the exchange rate in the tax reports are
  counted from it, and the oldest lot is sold first.
* **Quantity** and **Cost per unit** — in today's units, after every split there has been, with the purchase fee
  included in the cost if you want it to count. Don't enter those old splits again.
* The cost is in the currency of the account. A cost of zero is allowed, for coins you received for free.

Enter one operation for each purchase; **Copy** helps here, because it keeps the date and the asset. No money
moves, and nothing is booked as income.

What to know before you use it:

* If the account's money was already in JAL on that day, enter an ordinary purchase instead. Otherwise the money
  you paid stays on the account as if you had never spent it.
* There is one date only, while a purchase also has a settlement date. The Russian tax report takes the exchange
  rate of the settlement day, so for an opening balance it takes the rate of the day you state.
* The accrued interest you paid with a bond can't be stated; it counts as zero.
* Short positions can't be entered.

## Buying and selling

Press **+ → Buy / Sell**:

![The trade editor](img/op_trade.png)

| Field | Meaning |
|---|---|
| **Date/Time** | When the trade was executed. |
| **Settlement** | When it settles — usually a day or two later. Currency rates for tax purposes may be taken from this date. |
| **#** | The broker's trade number. |
| **Account** | The investment account. |
| **Asset** | The listing being traded. Its full name is shown beside the box. |
| **Buy / Sell** | The switch at the top: whether you bought or sold. |
| **Qty** | How many, without a sign. Typing a minus turns the switch to **Sell**. |
| **Price** | Per unit, in the account's currency. |
| **Total** | **Qty** multiplied by **Price**, without the fee and without a sign. Type it, and the price is calculated from it — handy when the broker states only the quantity and the amount. |
| **With fee** | What the account pays for a purchase or receives for a sale; not editable. Compare it with the broker's note. |
| **Fee** | Commission, in the account's currency. Press **+** to attach one, **−** to remove it. |

JAL takes the money out of the account (or puts it in), moves the quantity, and remembers what each
lot cost.

### How profit is calculated

When you sell, JAL matches the sale against your earlier purchases **oldest first** (FIFO), by the
date each lot was acquired (see [Corporate actions](#corporate-actions) for shares you received). The
difference between what those lots cost and what you got for them — minus the fees on both sides —
is the profit of a **closed deal**, and it appears in the
[Deals by account](10-reports.md#deals-by-account) report. Positions you still hold are not counted
as profit, however much they have risen; they show as unrealised value in the
[portfolio](10-reports.md#asset-portfolio).

## Dividends, coupons and other payments

An asset can pay you in two ways, and JAL keeps them apart: **money** paid on account of the asset
(an *Asset Payment*), or **the asset itself** arriving (an *Asset Income*).

### Asset Payment — money

Press **+ → Asset Payment**:

![The dividend editor](img/op_dividend.png)

| Type | Use it for |
|---|---|
| **Dividend** | A cash dividend on shares. |
| **Bond Interest** | A coupon. |
| **Asset fee/tax** | A charge that belongs to an asset rather than to the account as a whole — an ADR fee, a transaction tax. |

**Dividend** is the gross amount and **Tax** is what the broker withheld; the account receives the
difference. **Ex-Date** is optional and used by some tax reports. **#** is the broker's reference.
**Fee** attaches a charge the payment cost, the same way as for a transfer.

### Asset Income — the asset itself

Press **+ → Asset Income**:

![The asset income editor](img/op_asset_income.png)

| Type | Use it for |
|---|---|
| **Stock Dividend** | Shares paid instead of cash. |
| **Stock Vesting** | Shares granted to you. |
| *Staking reward, Reward, Dust attack, Rebase adjustment, Token account rent returned, Lending interest* | Crypto; see [chapter 8](08-crypto.md#income-types-you-will-meet). |

The quantity that arrived is labelled after the type — *Shares received*, *Coins received*, *Dust
received*. For a stock dividend or vesting you also state the
**Price** it was valued at — that becomes its cost. The crypto types cost nothing: their lot opens
at zero, so their whole value is a gain until you sell them. What they were worth on arrival is read
from the downloaded prices.

The value of a stock dividend or vesting is also booked as income, so it shows in the
[Income & spending](10-reports.md#income--spending) report under a fixed built-in category:

| Type | Income category |
|---|---|
| **Stock Dividend** | *Dividends* — the same as a cash dividend. |
| **Stock Vesting** | *Income* — shares granted are treated like pay. |

The category is fixed by the type and can't be chosen per operation. Vestings may get a category of
their own in a later version.

## Corporate actions

When a company splits its shares, changes its ticker, merges into another or spins one off, your
holding changes without you trading. Record it with **+ → Corporate Action**:

![The corporate action editor](img/op_corporate_action.png)

* **Type** — *Split*, *Symbol change*, *Spin-off*, *Merger*, *Delisting*, *Write-off*.
* **Asset** and **Qty** — what went in.
* The table on the right — what came out: each resulting asset, its quantity, its **Share, %**
  of the original cost, and whether it **Keeps date**.

*Delisting* and *Write-off* have no results: the holding is simply gone, and what you paid for it becomes
a loss — under *Results of investments* for a delisting, under *Losses* for a write-off, which is
what [closing an account](05-everyday-money.md#when-the-provider-closes-the-account) records. Neither is
a sale, so neither appears in a tax report.

For every other type the shares must add up to **100 %**: the money you originally paid has to end up somewhere. For a
split or a symbol change there is one result line with 100 %. If the shares do not add up, JAL
refuses to build the ledger past that point and says so in the log.

For a spin-off, or a merger that leaves you with more than one asset, the shares decide **what each
resulting asset cost you** — and from there its profit when you sell it, the tax year that profit falls
in, and every figure the holdings and tax reports show for it. Take them from the company: it
publishes how the cost basis is divided (in the United States on *Form 8937*; in Russia it follows from
the separation balance sheet), usually on its investor-relations site or through your broker's notice.
JAL cannot check these figures: any numbers that add up to 100 % are accepted, and wrong ones give
wrong results without a single warning. Swapped shares, for example, move most of the cost to the
asset that got the smaller part — one sale then shows a large loss and the other a large profit, often
in different years, and only the total over both is still right.

**Keeps date** says from when you hold each resulting asset. Checked, it keeps the date of your
original purchase: the same shares under a new name or count — a split, a symbol change, the parent
company in a spin-off. Unchecked, it counts as acquired on the date of the corporate action: a new
company you received, such as the spun-off one or the shares of the company you merged into. JAL
fills it in by this rule when you choose the asset, and you can change it — tax rules differ from
case to case, for instance when depositary receipts are exchanged for the issuer's shares. The date
decides which lots a later sale takes first and the acquisition date tax reports show; the cost
always stays that of the original purchase.

When a split changes the ISIN or the company changes its ticker or name, it is still the same thing
you hold, and an import keeps it as **one asset** with a new listing. Where the statement can't
prove that — a symbol change without FIGI codes — JAL asks whether it is the same security under a
new name, and it may offer to rename the asset. Different FIGI codes on the two sides mean a
different security, a merger for instance, and JAL keeps two assets.

> Corporate actions usually arrive with a broker statement import, already filled in — but the
> percentages and the **Keeps date** flags are yours to check. An Interactive Brokers statement doesn't
> say how the cost is divided, so a spin-off or merger imported from it arrives with every share at 0 %
> and stops the ledger until you enter the company's figures.

## Moving assets between your accounts

Use a **Transfer** with **Type = Asset transfer**: shares leave one account and arrive at another,
carrying their original cost with them. Nothing is bought and nothing is sold, so no profit arises —
which is exactly right when you move a holding between brokers.

## Prices

JAL cannot value anything it has no price for. Prices come from **Import → Download quotes…**:

![The quote download dialog](img/dlg_update_quotes.png)

Pick a date range, untick the sources you don't want, press **OK**. The list holds the exchange rates and
the places where your assets of that period are listed, so it may change with the dates; the blockchains
of your wallets are always there. JAL then fetches:

* **exchange rates** for your currencies — from the European Central Bank and, for roubles, the
  Central Bank of Russia;
* **prices of every asset you held during the period**, each from the source that matches its
  listing's exchange: Moscow Exchange for MOEX, Yahoo Finance for New York, London, XETRA,
  Frankfurt, Helsinki, Warsaw, Euronext Milan for Milan, TMX for Toronto, DeFiLlama for crypto. An
  asset listed on two exchanges in one currency is priced from one of them only, the home exchange
  rather than Frankfurt, for instance;
* **logos** for the assets, where they are available — purely cosmetic.

Your quantities and amounts are not sent, but the services see which assets you ask about, and your IP
address. With the on-chain balances ticked they also get the addresses of your wallets: see
[what others learn about you](13-troubleshooting.md#what-others-learn-about-you).

A monthly download of the whole month is plenty for most people. Prices are stored, so old ones are
never fetched twice.

If a share was delisted, or trading in it has stopped for good, tick *don't load quotes* in the
**asset attributes** ([above](#assets-and-their-listings)): JAL stops asking for its prices and keeps
those it has, and no longer warns that they are old. Untick it if trading resumes, and the next download continues from the last stored price.

### Looking at prices

**Data → Quote history** lists every price JAL holds, and lets you correct one by hand or add a
missing one:

![The stored quotes](img/dlg_quotes.png)

In the portfolio report, right-click a position and choose **Position details…** to see its history
with your own lots marked on it ([below](#position-details-lots-chart-and-tax)). Coins that came at no
cost — a staking reward, lending interest — are marked with a triangle at the price of the day they
arrived.

## What your investments are worth

**Reports → Asset portfolio** is the answer to *"what do I own?"*:

![The portfolio report](img/report_portfolio.png)

For every position: quantity, when it was opened, the price you paid, the last known price, the share
of the portfolio, profit in money and in per cent, what it has paid out, and its value in both its
own and your reporting currency. The **Group by** box regroups it all by currency, account, asset,
country, the tag of the account or [portfolio](#portfolios).

### When a price is missing or old

A line under the portfolio report and under the **Balances** panel tells you when a total rests on
incomplete data. It is there only when there is something to say:

* **No price or rate, counted as zero** — JAL has no price of the asset, or no exchange rate of the
  currency, up to the date of the report. [Download quotes](#prices) for that period
  or enter the price by hand;
* **Price is over 14 days old** — counted back from the date of the report. If the asset isn't traded any
  more, tick *don't load quotes* in its attributes, and the line leaves it out.

Hold the mouse over the line to see all the names and the date of each price.

Chapter 10 describes this and the other investment reports —
[Deals](10-reports.md#deals-by-account), [Returns](10-reports.md#returns),
[Assets' payments](10-reports.md#assets-payments) — in detail.

## Position details: lots, chart and tax

Right-click a position in the portfolio, or in the Balances panel, and choose **Position details…**:

![Position details](img/position_details.png)

The table lists the lots you hold on the date of the report: when each was bought, how many days it
has been held, its quantity, the price and cost per lot (already adjusted for splits and conversions)
and its profit at that date's price. The row under the table totals the checked lots, with their
average price.

* **Check boxes** decide which lots count: the totals, the chart and the tax estimate all follow
  them. Click the header of the check-box column to check or uncheck all lots.
* **The selected lot** is highlighted on the chart; clicking a marker on the chart selects its row.
* **The dashed line** on the chart is the average cost of the checked lots.

### What a sale would cost in tax

Under the table, JAL estimates the tax on selling the checked lots on the date of the report. The
**Tax residence** box starts at the country your [residence table](03-first-steps.md#step-1--tell-jal-where-you-live) gives for that
date; switch it to see the other country's figure.

Each lot costs what was paid for it, in the currency it was paid in. Portugal converts that cost and
the sale price at the rate of the sale date; Russia converts the cost at the rate of the day it was
paid. For Portugal, crypto held 365 days or more is left out (a crypto-for-crypto exchange restarts
that count), and a note says how many lots are held under 365 days, as their gain may have to be
added to your other income (*englobamento*).

The tax is a [base estimation](11-taxes.md#base-estimation): the year's base rate on the gain,
nothing more. Losses of other deals and of earlier years, deductions and the fees of the sale are not
counted. It is a rough guide for deciding whether to sell, not a tax return; the real thing is in
[chapter 11](11-taxes.md).

## Portfolios

A portfolio splits what you hold by purpose — *Retirement*, *Kids*, *Trading* — across accounts and
within one position. Any [tag](14-glossary.md) can serve as a portfolio. A **lot** belongs to the
portfolio of the operation that bought or received it. Anything you haven't assigned is
*Unassigned*, and so is money.

Portfolios are for your own management only. The ledger, the deals of the tax reports and every tax
figure stay exactly as they were.

### Assigning lots

The usual place is **Position details** (right-click a position in the portfolio report). The table has
a **Portfolio** column, and its right-click menu offers:

* **Set portfolio of checked lots…** — pick a tag for the checked lots;
* **Assign unassigned lots…** — one click after an import, a regular purchase or a staking reward;
* **Remove checked lots from portfolio**.

![Position details with a portfolio](img/position_details_portfolio.png)

When a position holds both assigned and unassigned lots, the row under the table says how many are
unassigned.

Position details shows only the lots you still hold. To assign a **sale**, or lots already sold, use the
operations list: select the operations, right-click and choose **Assign tag** — on a trade, transfer,
swap, corporate action, conversion, bridge or asset income it sets the portfolio. Such an operation
shows its portfolio's tag at the right end of the *Account* cell, and its tooltip names it.

### How a sale takes lots

A sale assigned to a portfolio sells that portfolio's lots first, oldest first. Only when they run out
does it take lots of other portfolios — a *spill*, listed in the [review report](10-reports.md#portfolio-review).
A sale with no portfolio sells oldest first, as always. So the profit per portfolio can differ from the
profit of the same deals in the tax reports. The total over all portfolios is the same.

A short position is never in a portfolio. Rewards, stock dividends and other assets that simply arrive
stay *Unassigned* until you assign them.

### Reports by portfolio

* **Asset portfolio** — group by *Portfolio*, *Portfolio - Account* or *Portfolio - Asset*. A position
  split between portfolios shows one row in each, with the cost of its own lots:

  ![The portfolio report grouped by portfolio](img/report_portfolio_by_portfolio.png)

* **Deals by account** and **Assets' payments** have a **Portfolio** box. A dividend or a coupon is shared out
  by how many units each portfolio held just before the ex-date (at the payment date if no ex-date is
  recorded).
* **Returns** — group by *Portfolio* to see what each portfolio earned and its yearly return
  ([chapter 10](10-reports.md#returns-by-portfolio)).
* **Portfolio review** lists what needs a look: spills, and unassigned lots in positions that also hold
  assigned ones ([chapter 10](10-reports.md#portfolio-review)).

The first report by portfolio after a change may take a few seconds when a **sale** is assigned:
JAL replays your history to see which lots each portfolio sold. That result is kept until the
ledger is rebuilt or an assignment changes. While you have assigned only purchases, no replay is
needed.

---

[← Money in and money out](05-everyday-money.md) | [Contents](README.md) | [Next: Term deposits →](07-deposits.md)
