[← The main window](04-main-window.md) | [Contents](README.md) | [Next: Investments →](06-investments.md)

# 5. Money in and money out

This chapter covers everything you do with ordinary money: recording what you spend and earn, moving
money between your own accounts, labelling it all, and checking now and then that JAL agrees with
your bank.

## Income and spending

An **Income / Spending** operation records money crossing the boundary between you and the rest of
the world: a shop, an employer, a landlord, a tax office.

![The income and spending editor](img/op_income_spending.png)

| Field | Meaning |
|---|---|
| **Date/Time** | When it happened. The time of day rarely matters, but the date does. |
| **Account** | Which of your accounts the money left or entered. |
| **Peer** | Who was on the other side. |
| **Note** (top) | A remark about the whole operation. |
| **#** | The fiscal number of an imported [shop receipt](09-importing.md#shop-receipts-experimental), shown but not editable; empty for anything typed by hand. |
| The table | One line per thing being paid for. |

Each line of the table has:

* a **Note** — what the line was for, in your own words;
* a **Category** — the label the spending reports add up by;
* a **Tag** — optional, see [below](#tags);
* an **Amount** — **negative for money going out**, positive for money coming in.

A new operation starts with one empty line, and choosing the **Peer** takes you straight to its
**Category**. The three buttons above the table, each with a table row in its picture, add, copy and remove lines;
the plain **+**, **copy** and **−** at the right do the same to the whole operation. **Total** at
the bottom is what the operation does to the account, and it says whether that is income or spending.

An amount whose sign doesn't fit its category is coloured: **green** when money comes in where it usually goes
out, such as a refund or a returned tax, and **red** when it goes out where it usually comes in, such as a negative
discount. A refund is entered exactly so, and nothing stops you from saving it; but if you see green on your weekly
shopping, you have forgotten the minus.

### Splitting one payment across categories

That is what the lines are for. One supermarket receipt can be *Groceries* −54.20 and *Household*
−12.90; a weekend away can be *Leisure* and *Transport*, as in the picture above. The reports then
count each part where it belongs, while the operation stays one payment of one total.

### Paying in another currency

Tick **Paid in foreign currency** and choose a currency. Each line then gets a second amount, in that
currency, next to the first. Use it when your account is charged in one currency but the bill was
written in another — a euro card used abroad, for instance. The account is still moved by the amount
in *its* currency; the second figure is kept as a record of what the bill actually said.

## Transfers

A **Transfer** moves money between two accounts that are both yours. It is *not* spending, and it
must never be recorded as two Income / Spending operations — the reports would then show money you
never earned and never spent.

![The transfer editor](img/op_transfer.png)

* **Type** — *Money transfer* for cash, *Asset transfer* when shares or coins move between your
  accounts (see [chapter 6](06-investments.md)).
* **From** — date, account, amount leaving.
* **To** — date, account, amount arriving. The two dates can differ: a bank transfer that leaves on
  Friday and arrives on Monday is recorded exactly like that. The small **↓** buttons copy the date
  and the amount from the upper line to the lower one.
* **Fee** — press **+** to attach a fee and **−** to remove it. Choose *Fee* for a charge in money or
  *Gas* for a blockchain charge (then pick the coin it was paid in), the account it was taken **from**,
  and the amount. A fee lands in the built-in *Fees* category.
* **#** and **Note** — a reference number and a remark.

### Changing currency

If the two accounts hold different currencies, simply put the amount that left in **From** and the
amount that arrived in **To**:

> 5,000.00 EUR left the bank account, 5,219.21 USD arrived at the broker.

JAL needs no exchange rate for this — the transfer states it. This is how you record a currency
exchange, a card payment abroad from a euro account, or funding a foreign brokerage account.

### Transfers with one end missing

Sometimes only one side is known — money has left, and where it went will be recorded later (this
happens most with crypto and with imported statements). JAL accepts such a half-transfer and shows
its other end as *(pending)*. The [Unsettled transfers](10-reports.md#unsettled-transfers) report
lists them all, and the right-click menu on the operation offers to complete it.

## Peers — who you dealt with

A **peer** is the other party: a shop, an employer, a bank, a friend. Manage the list in
**Data → Peers**:

![The list of peers](img/dlg_peers.png)

Peers can be nested — you might keep every supermarket under one parent — and the
[operations by peer](10-reports.md#operations-by-category-peer-or-tag) report totals everything you
have ever paid to one of them.

Every income or spending needs a peer. When there is nobody to name, choose the built-in *None*.

### When the list gets too long

Over the years the list fills up with shops you visited once. To shorten it:

1. In **Data → Peers** tick **Rarely used** and say what that means to you — by default at most 3
   operations and none in the last two years. Groups and banks of accounts are never listed.
2. Select the peers you don't need one by one any more (`Ctrl` or `Shift` with a click, `Ctrl+A` for
   all), right-click them and choose **Merge into group…**.

The operations move to the group the peer was in — *Cinema Odeon* becomes *Cinemas* — and the old name
is kept in their notes. The merged peers and their locations are deleted, and there is no undo, so
[make a backup](12-settings-and-maintenance.md) first. A peer without a group can be moved with
**Replace with…** instead.

## Tags

A **tag** is a free label that crosses categories. `Holiday`, `Car`, `Renovation`, `Refundable`.
Manage them in **Data → Tags**:

![The list of tags](img/dlg_tags.png)

Tags are set **per line** of an operation — the *Tag* column in the editor's table. To tag every line
of an operation at once, right-click it in the list and choose **Assign tag**.

The [operations by tag](10-reports.md#operations-by-category-peer-or-tag) report then adds up
everything carrying the tag, whatever category it was under.

A tag can be put on an **account** too — add a *Tag* detail to it in **Data → Accounts**. That is how
you split a long list of accounts into groups of your own (by the property important for you). Give the
tag a picture — right-click it in the list above and choose **Icon** — and every account carrying it
is marked with that picture in the [balances panel](04-main-window.md#the-pictures-beside-the-names),
the [portfolio report](10-reports.md#asset-portfolio) and the
[staked positions report](10-reports.md#staked-positions).

## Repeating operations

Most household spending repeats. Select last month's operation, press **copy** (or `Ctrl+D`), and a
new operation appears with everything already filled in — change the date and the amount and save.

## Correcting and deleting

Select the operation, change what is wrong in the editor, press **✓**. To remove it, select it and
press **−** (or `Del`) and confirm. There is no undo, so if the operation was hard to reconstruct,
make a backup first.

Other deletions can take operations with them, and JAL says how many before it does anything:

* **An account** takes all its operations. Transfers disappear from the other account too.
* **A symbol** of an asset takes the operations recorded with it.
* **A category or a peer** that is in use can't be deleted. Open **Data → Categories** or
  **Data → Peers**, right-click it and choose **Replace with…**: its operations move to the one you
  pick, and it is removed. A peer is also in use if it is the bank or broker of an account.
* **A tag** is only taken off the operations and accounts that have it. **Replace with…** gives them
  another tag instead.

**Replace with…** keeps subcategories, child peers and child tags: they move one level up. Built-in
categories and the peer *None* can be neither deleted nor replaced.

Balances and reports catch up immediately: JAL rebuilds the affected part of its ledger every time
you save or delete.

## Reconciling: checking JAL against reality

Reconciling means: *"I have compared JAL with my bank statement up to this date, and they agree."*

To do it: find the last operation you have checked, right-click it, and choose **Reconcile**. The
account is marked as confirmed up to that operation's date, and the colour disappears from the
balances panel until new operations pile up again.

![The operation context menu](img/operation_context_menu.png)

Nothing else is changed — reconciling is a note to yourself. Its value is that the colour tells you,
at a glance, which accounts you have not checked recently, and the account editor shows the date of
the last check.

> When you import a broker statement, JAL compares the statement's closing balance to its own
> figure, and reconciles the account automatically when the two agree. If they disagree, it says so
> in the log and leaves the account unreconciled. See [chapter 9](09-importing.md). A crypto wallet is
> compared with its blockchain after every fetch, see [chapter 8](08-crypto.md#the-check-against-the-blockchain).

## Accounts you no longer use

Do not delete a closed account — its history is part of your past. Open **Data → Accounts**:

![The account list](img/dlg_accounts.png)

select the account, press the pencil button to open it, and set its **Status** to *Closed*. It disappears from the balances panel and from the pickers, while every
operation it holds stays in the reports. Tick **Show closed** to see such accounts again here, and use **Show accounts** in the
[balances right-click menu](04-main-window.md#right-click-on-the-panel) to bring them back into the panel.

An account you still hold but no longer watch does not have to be closed: give it the status
*Background* instead and it keeps counting in full, folded away into
[one group](04-main-window.md#background-accounts) at the bottom of the panel.

### When the provider closes the account

Sometimes an account is closed for you — an exchange shuts it down — and whatever was left on it is
lost. Right-click the account in **Data → Accounts** and choose **Close account…**. Pick the date it
was closed; JAL lists what it will write off and records it all as losses, under the built-in
category *Losses*:

* the money left on the account, as a spending;
* every asset left on it, as a *Write-off* [corporate action](06-investments.md#corporate-actions) —
  its whole quantity, at the price you paid for it.

Then it sets the account's status to *Closed*. Such a loss is not a sale: it appears in no tax report.

JAL refuses, and says why, when something on the account can't simply be written off — a debt, a
short position, a reward still owed to it, or operations dated on or after the closing date.

---

[← The main window](04-main-window.md) | [Contents](README.md) | [Next: Investments →](06-investments.md)
