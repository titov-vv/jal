[← Installing](02-install.md) | [Contents](README.md) | [Next: The main window →](04-main-window.md)

# 3. Your first half hour

This chapter takes you from an empty JAL to a window that shows your real balances. Do the four
steps in order; each takes a few minutes.

## Step 1 — Tell JAL where you live

JAL needs to know one thing before anything else: **which currency your totals should be shown in**.
It takes that from your *residence* — the country you live in, the currency you report in, and the
clock your dates are read on.

Open **Data → Residence**. A new database already has one row in it, dated 1 January 2000, with the
currency set to RUB:

![The Residence window of a new database](img/first_run_residence.png)

Change that row to describe you:

1. Double-click the **Currency** cell and pick your own currency from the list.
2. Double-click **Country** and pick your country.
3. Double-click **Timezone** and pick the zone you live in (for example `Europe/Berlin`).
4. Click the **✓** button at the top right to save, then **Close**.

![After it has been filled in](img/dlg_residence.png)

> **Only three currencies are offered at first** — EUR, USD and RUB, the ones JAL is shipped with.
> If yours is not there, tick it in **Settings → Preferences → Currencies** first, see
> [chapter 12](12-settings-and-maintenance.md#currencies).

> **Moved country?** Do not overwrite the old row — add a second one (the **+** button) dated from
> the day you moved. JAL keeps a timeline, so each operation is reported under the rules that applied
> when it happened. Most people only ever need one row.

## Step 2 — Create your accounts

Open **Data → Accounts**. The list is empty:

![The empty account list](img/first_run_accounts.png)

Click **+**. A form opens:

![Editing an account](img/dlg_account_edit.png)

Fill it in:

| Field | What to put there |
|---|---|
| **Name** | Whatever you will recognise: *Everyday Card*, *Main Bank*, *Cash in wallet*. |
| **Currency** | The one currency this account holds. |
| **Type** | *Cash*, *Bank account*, *Card*, *Broker account*, *Wallet* (crypto) or *Crypto exchange*. Used for grouping and for offering you the right things later. |
| **Bank/Broker** | The institution. Leave it as *None* for cash. Type any part of the name into the box to search, or press **…** to pick from the list — where a new institution can be added. |
| **Status** | *Active* for an account you use day to day. *Background* keeps the account fully in the books but folds it away into one summary row. *Closed* is for an account that no longer exists — see [*Accounts you no longer use*](05-everyday-money.md#accounts-you-no-longer-use). |
| **Investing** | Tick it **only** for accounts that can hold shares, funds, bonds or crypto. |
| **Account details** | Extra facts, added with the **+** button next to the table: *Account #*, *Credit* (a card's credit limit), *Country*, *Precision* (how many decimals the account counts in — 2 for money), *Tag* (see [*Tags*](05-everyday-money.md#tags)), *Opened on* and *Closed on* (the dates, for your own record), *Card (last 4 digits)* (lets a [shop receipt](09-importing.md#shop-receipts-experimental) paid by that card find its account), *Import ID* (which statement product the account receives, for an export that names no account — see [chapter 9](09-importing.md#trading-212)). |

Click **OK**. Repeat for every account you have, then **Close**.

> **One currency per account.** A bank account you hold in two currencies is two accounts in JAL.
> Give the second one the same account number and JAL will offer to copy the first one's settings.

### How much is in them right now?

JAL computes balances from operations, so a brand-new account starts at zero. Tell it where you are
starting from by recording one operation per account:

1. In the main window right-click the **Balances** panel, choose **Choose account...** and pick the account.
   An account at zero isn't listed in Balances yet, so this is the way to it.
2. Press the **+** button at the right and choose **Opening Balance**.
3. Set **Type** to *Money* and **Balance on** to the day you are starting from.
4. Set **Balance** to what the account holds (a negative amount for a card you owe money on).
5. Press **✓** to save.

![Money the account started with](img/op_opening_money.png)

An opening balance is neither an income nor a spending, so your reports begin with what you really earned
and spent. Shares you already own are entered in the same way, see
[chapter 6](06-investments.md#shares-you-already-own).

## Step 3 — Set up your categories

Categories are what makes the spending reports useful. JAL comes with a small set — *Income*,
*Spending*, *Profits* and a few required ones — and you add your own underneath them.

Open **Data → Categories**:

![The category tree](img/dlg_categories.png)

* **+** adds a category next to the one selected; the button beside it adds one *inside* it.
* Type the name, press the **✓** button to save.

Ten or fifteen categories are plenty: *Groceries*, *Rent*, *Utilities*, *Transport*, *Eating out*,
*Health*, *Leisure*, *Salary*. You can add more at any time.

> Ten categories are built in — *Income*, *Spending*, *Profits*, *Fees*,
> *Taxes*, *Dividends*, *Interest*, *Results of investments*, *Discounts* and *Losses*. JAL writes into them itself
> when it books a fee or a dividend, a discount off a whole shop receipt, or what an
> [account closed by its provider](05-everyday-money.md#when-the-provider-closes-the-account) took with it, so they cannot be deleted. You may rename them, and you may put your own
> categories underneath them.

## Step 4 — Record something

Pick an account, press **+**, choose **Income / Spending** and fill in the editor at the bottom of
the window:

![A spending operation with two lines](img/op_income_spending.png)

* **Date/Time** — when it happened.
* **Peer** — the shop, employer or person on the other side. Type a new name and JAL offers to
  create it.
* The table — one line per thing you are recording. Each line has a **Category**, an optional
  **Tag**, an optional **Note** and an **Amount**. **Money going out is negative**; money coming in
  is positive. A supermarket bill split into *Groceries* and *Household* is two lines on one
  operation.
* **✓** saves, **✗** throws the changes away.

The operation appears in the list above and every balance updates immediately.

## What next

You now have a working ledger. From here:

* [Chapter 4](04-main-window.md) explains every part of the window you are looking at.
* [Chapter 5](05-everyday-money.md) covers day-to-day recording: transfers, tags, reconciling.
* If you have a brokerage account, go on to [chapter 6](06-investments.md).
* Before you have much to lose, read the two paragraphs on backups in
  [chapter 12](12-settings-and-maintenance.md).

---

[← Installing](02-install.md) | [Contents](README.md) | [Next: The main window →](04-main-window.md)
