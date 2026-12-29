[← Your first half hour](03-first-steps.md) | [Contents](README.md) | [Next: Money in and money out →](05-everyday-money.md)

# 4. The main window

Almost everything you do in JAL happens in one window. This chapter names every part of it.

![The main window](img/main_window.png)

The window has five areas:

* the **menu bar** along the top;
* the **period bar** under the tabs — the dates, currency and search that everything below follows;
* **Balances** on the left — what you have;
* **Operations** on the right — what happened;
* the **editor** underneath the operations — the details of whatever is selected.

Choose an account that holds assets and a fifth area appears above the operations: its
[**positions**](#the-positions-list).

At the very bottom is a **logs** button that opens JAL's message panel.

## Tabs

JAL opens its windows as **tabs** across the top. *Operations & Balances* is the one you start in;
every report you open adds another. Close a tab with the **✗** on it — closing the operations tab is
harmless, **Ledger → Operations** brings it back. Some small windows (charts, tax forms) open as
windows of their own instead of as tabs.

## The period bar

A single row of controls above both panels:

* **Period** — a preset (*Previous and this week*, *Previous and this month*, *Previous and this
  quarter*, *Previous and this year*, *All dates*) plus a **From** and **To** date you can set by hand.
  *Previous and this month* starts on the first day of the previous month and ends today, and the others
  work alike; the dates are yours to override, and both days are included. A date set by hand switches
  the preset to *Custom*.
* **◀ ▶** — step to the previous or next period. After a preset they move by its whole calendar unit:
  from *Previous and this quarter* to the quarter before it, then the one before that; a period set by hand
  moves by its own length. They are off for *All dates*.
* **Currency** — what the converted columns of Balances and of the positions list are in. It starts at
  your reporting currency.
* **Search** — free text, in any case; only the matching operations stay on screen. It looks at the date,
  number, account, assets and currency of an operation, at its notes and those of the lines of an income/spending,
  and also at the names behind it: asset name, ticker and ISIN, peer, category, tag, portfolio, transaction hash and
  wallet address. **Amounts, quantities, prices and rates aren't searched.** The list follows as you type. The first
  search of a long period may take a couple of seconds, the next ones are instant. The **✕** at the right end of the
  box clears it.

  Only the chosen period is searched. If nothing is found there, press **Search all dates** in place of the list: the
  period becomes *All dates* and the search text stays.
* **Fold accruals** — see [Folded interest and rewards](#folded-interest-and-rewards).
* When you have [chosen an account](#the-balances-panel), a button with its name at the right end goes
  back to all of them.

The operations list shows the whole period; Balances and the positions list show the state at the end
of its **To** day.

## The Balances panel

![The balances panel](img/balances_panel.png)

A list of your accounts, grouped by type, showing what each one holds at the end of the period's **To**
day — the panel's title says which day that is. Step the period back to see what you had then.

* **Balance** is the amount in the account's own currency; the last column is that amount converted.
  The **Total** at the bottom adds up the converted column.

Double-click an account and the operations list to the right jumps to it, with the
[positions](#the-positions-list) it holds above, and its row turns bold. To go back to all accounts,
double-click a group row or press the button with the account's name above the operations list.

### The colours

The **Balance** cell is coloured when the account has not been checked against reality for a while:

| Colour | Meaning |
|---|---|
| no colour | reconciled recently — JAL's figure was confirmed against a statement or the blockchain |
| yellow | more than a week of operations since the last check |
| red | more than a fortnight |

An account that was never reconciled is counted from its first operation.

This is a reminder, not an error: it says *"nobody has confirmed these numbers lately"*. See
[*Reconciling*](05-everyday-money.md#reconciling-checking-jal-against-reality) in the next chapter.
In the picture above, the trading account is red because it was last checked in March.

A small **upward arrow** beside a balance means the figure includes a credit limit — the card above
holds −354.44 of its own but has 1,500 of credit, so 1,145.56 is what could still be spent.

### Background accounts

An account whose [status](03-first-steps.md#step-2--create-your-accounts) is *Background* keeps every
figure it has, but it is not given a row of its own among the account types. All of them gather under
one **Background** group at the bottom of the panel, which opens folded: what you see is a single
total. Open it and the account types are inside, exactly as above. A group you open by hand stays
open while JAL runs.

Use it for what holds real money but needs no daily attention — an old savings account, a wallet you
top up once a year — so the accounts you actually work with are the ones you see. In the picture
above that is the exchange account, emptied into the wallet long ago and holding the change: it still
counts in the **Total**, it just no longer takes a line.

### The pictures beside the names

An account row wears the picture of the account itself; a crypto wallet that has none wears the logo
of its blockchain instead, so you can tell an Ethereum wallet from a Solana one at a glance.

An account you have given a [tag](05-everyday-money.md#tags) wears the **tag's picture** in front of
that, as a mark of the group it belongs to. Rows without a tag show nothing there and keep the space
for their names. Give the tag a picture in **Data → Tags** (right-click it and choose **Icon**) —
a tag with no picture marks nothing. A [staked position](08-crypto.md#staking) can't be tagged
itself, so it wears the mark of the wallet it was staked from.

### Right-click on the panel

![The balances context menu](img/balances_context_menu.png)

* **Choose account...** — pick from the full list of accounts. Balances leaves out accounts with nothing
  on them, so this is the way to an empty or closed one.
* **Show accounts** — how deep the panel reaches: *Active accounts only*, *With background accounts*
  or *With closed accounts*. Each choice includes the ones above it.
* **Use credit limits** — whether card limits are added to balances, as described above.
* **Group by tag** — put the accounts that share a tag next to each other inside their type group,
  so their marks run down the column together. Untagged accounts gather at the top.
* **Balance history chart** — opens the [net worth](10-reports.md#net-worth) report
  report for the account under the cursor.
* **Expand all / Collapse all** — the account-type groups.

## The positions list

An account's operations don't always tell you what is in it: a wallet can hold no money for months and
plenty of tokens all the while. So when the account you chose holds assets, the list above
the operations shows them.

![Positions of a wallet above its operations](img/main_window_positions.png)

It is shown on the **To** day and in the **currency** of the period bar, the same as Balances, so it always
matches the balance you clicked. An account that holds only money has
nothing to add to its balance, so the list stays hidden for it, and while all accounts are shown.

From top to bottom it shows:

* what the account **holds** — each asset with its quantity, opening date, average price, last price,
  profit and value, as in the [portfolio report](10-reports.md#asset-portfolio) — and its money. A receipt
  token names its protocol beside the asset's name;
* **Claimable** — rewards earned and not yet paid, with who owes them;
* **On this account** — the total, equal to the account's balance without any credit limit;
* **Staked from this account** — what the account has put into [staking](08-crypto.md). A staked position
  is an account of its own, so it is not part of this account's balance. It has a tinted row, and
  **Including staked** gives the total with it.

Double-click a staking position in the Balances panel and the list shows its holdings.

### Right-click on a position

* **Position details…** — [lots, price chart and tax estimate](06-investments.md#position-details-lots-chart-and-tax) of the position on the period's **To** day.
* **Show Accrual Chart**, for a position whose balance is read from a blockchain.
* **Set asset country**.

A claimable reward offers **Show claim history** instead. Money and the total rows have no menu.

## Making room

Each area has its own buttons on the right, and they move with it.

| Button | Where | Does |
|---|---|---|
| **▲** | positions | Hides the positions, leaving the operations. In the positions-only view it brings the operations back. |
| **▼** | operations | Hides the operations and the editor, leaving the positions. In the operations-only view it brings the positions back. |
| **details** (a window with lines of text) | operations | Shows or hides the editor. |

JAL remembers your choices. Drag the bar between two areas to change their sizes: returning from a
hidden area restores the split you had.

## The Operations list

Every operation, oldest first — with a running **Balance** column so you can follow the account from
line to line. The icon at the left says what kind of operation it is.

Most operations take one line, but not all of them. An operation that moves two different assets at
once — a swap, a bridge, a wrapping — writes both of them into the same row, one above the other;
and a fee, in money or in gas, is a row of its own underneath the operation that paid it. Selecting
any of those rows opens the same operation in the editor below.

Rows that belong to **one transaction** — the same number or transaction hash, at the same second — are
drawn as a group. Only the first row shows the time and the number; the rows under it are tied to it
by a line, show their own icon a little to the right, leave out the account where it merely repeats
the row above, and write their notes in a lighter colour. A swap and its gas, a transfer's two ends and
its fee, a reward claim that paid out several coins — each reads as one bracket. Grouping changes only
how the rows look: every row is still there, in the same order, and still opens its own operation.
Rows hidden by the search box break the group, so a line never points at something you cannot see.

The list holds the operations of the [period](#the-period-bar) that match the search. It covers all
accounts until you [choose one in Balances](#the-balances-panel); the button with its name at the right of
the period bar goes back to all of them.

### Folded interest and rewards

Interest and staking rewards often come every day and push everything else off the screen. Press **Fold
accruals** at the period bar, and those of one account, one kind and one calendar month become a single row:

![Folded interest and rewards](img/folded_accruals.png)

The row stands where the last of them was. It shows their total, the balance after the last one, and in the
notes how many there are and since when. Only the operations of the chosen period are counted, so a part of
a month gives the total of that part. Click the arrow, or double-click the row, to list the operations under
it, and once more to hide them.

* A folded row isn't an operation, so it can't be edited, deleted or tagged. Open it and work with the
  operations inside.
* The rows above it may show balances that include a part of the folded amounts already.
* Folded are staking and other rewards, lending interest, rebase adjustments, and incomes or spendings with
  nothing but *Interest* and its tax. Anything you paid a fee for stays as it is, and so do dividends and coupons.
* While you search, nothing is folded, so every operation can be found.

It is only a way to look at the list: the operations themselves and the reports don't change.

### How the amounts are shown

**Amount** and **Balance** are written with two decimals, which is what money needs and what a coin
rarely fits. A figure that has more decimals than it shows is **underlined**: it is rounded, and
hovering over it shows the exact number with the asset it is in.

An amount too small to be seen at two decimals is not shown as `0.00` but compactly, the way crypto
wallets write it: `0.0₂21` is 0.0021, `0.0₃80` is 0.0008 — the small figure counts the zeros that
follow the decimal point, and two significant digits follow them. The quantity columns of the reports do the
same with a quantity too small for them, so a leftover of a coin never reads as nothing held.

### The buttons of the editor

These sit to the right of the editor. With the editor hidden, the shortcuts open it first.

| Button | Does | Shortcut |
|---|---|---|
| **+** | New operation. The small arrow opens the list of kinds. | `Ctrl+N` |
| **copy** | A new operation pre-filled from the selected one — the fastest way to record a repeating payment. | `Ctrl+D` |
| **−** | Delete the selected operation, after a confirmation. | `Del` |

![The kinds of operation](img/new_operation_menu.png)

### Right-click on an operation

![The operation context menu](img/operation_context_menu.png)

* **Reconcile** — mark the account as checked up to this operation (see next chapter).
* **Assign tag** — put a tag on every line of the operation at once; on a trade, transfer or other
  operation that moves lots it sets their [portfolio](06-investments.md#portfolios) instead.
* **Tax treatment…** — your decision on how a country's tax report treats this operation; an
  operation that has one shows the tax icon at the end of its notes. See
  [chapter 11](11-taxes.md#your-decisions-tax-treatment).
* **Copy**, **Delete** — the same as the buttons.

Two more entries appear only where they mean something: **Match cross-chain legs…** for a crypto
transfer whose other half is missing, and the settlement actions for a transfer that knows only one
of its two ends. Both are explained in [chapter 8](08-crypto.md).

## The editor

Select an operation and its details appear below the list. If you have hidden the editor, double-click
the operation or press `Enter` on it to bring it back. Each kind of operation has its own editor; they
all work the same way:

* Change whatever you like — the **✓** and **✗** buttons at the top right wake up as soon as
  something is different.
* **✓** (`Ctrl+S`) saves. **✗** (`Esc`) puts everything back as it was.
* A field JAL cannot do without is painted **red** until you fill it in.
* If you move to another operation or hide the editor with unsaved changes, JAL asks whether to save,
  discard or stay.

Every editor is described in [chapter 5](05-everyday-money.md) and [chapter 6](06-investments.md).

## The menu bar

![The Data menu](img/menu_data.png)

| Menu | What is in it |
|---|---|
| **Ledger** | Backup, restore, re-build the ledger, delete everything, exit ([chapter 12](12-settings-and-maintenance.md)) |
| **Data** | The lists JAL keeps: accounts, assets, peers, categories, tags, residence, quote history, token blacklist ([chapter 5](05-everyday-money.md), [chapter 6](06-investments.md)) |
| **Import** | Broker statements, blockchain wallets, shop receipts, prices ([chapter 9](09-importing.md)) |
| **Export** | Your operations, lots and balances as CSV files, which can also become a Beancount ledger ([chapter 9](09-importing.md#getting-data-out)) |
| **Reports** | Everything JAL can show you ([chapter 10](10-reports.md)) |
| **Review** | Lists to work through: unsettled transfers, portfolio assignments to check ([chapter 10](10-reports.md#the-review-menu)) |
| **Tax** | Tax reports for Portugal and Russia ([chapter 11](11-taxes.md)) |
| **Settings** | Preferences and the interface language ([chapter 12](12-settings-and-maintenance.md)) |
| **Help** | This documentation, the FAQ, the list of messages, bug reports, and the *About* window with your database path |

## The log panel

The **logs** button in the bottom left corner opens a panel where JAL writes what it is doing:
prices downloaded, statements imported, and any complaint it has. When something has not worked as
you expected, that panel is the first place to look —
[chapter 13](13-troubleshooting.md) explains what the messages mean.

The latest message is also shown on the status bar beside the **logs** button, coloured by how
serious it is — grey for ordinary progress, orange for a warning, red for an error. It stays there
until you open the panel, so the panel itself can stay closed most of the time.

---

[← Your first half hour](03-first-steps.md) | [Contents](README.md) | [Next: Money in and money out →](05-everyday-money.md)
