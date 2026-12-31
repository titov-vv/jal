[← Crypto-currency](08-crypto.md) | [Contents](README.md) | [Next: Reports →](10-reports.md)

# 9. Importing and exporting

Typing every trade by hand is tedious and error-prone. Where your broker, your bank or a public
blockchain can hand you the data, JAL will read it. The way out is at the end of this chapter:
[*Getting data out*](#getting-data-out).

![The Import menu](img/menu_import.png)

## Broker statements

**Import → Statement → …** and choose your broker:

![The supported brokers](img/menu_statements.png)

| Broker | File to ask them for |
|---|---|
| **Interactive Brokers** | a *Flex Query* result, `.xml` |
| **Freedom Broker** | statement in XML (English), `.xml` |
| **Just2Trade** | `.xlsx` |
| **Revolut** (bank) | account statement, `.csv` |
| **Trading 212** | *History* export, `.csv` |
| **Tvoy Broker** | `.zip` |
| **VTB Investments** | `.xlsx` |
| **KuCoin** (crypto exchange) | export archive, `.zip` |
| **Bitget** (crypto exchange) | export archive, `.zip` |

If you use only a few of them, untick the rest in
[**Settings → Preferences → Import**](12-settings-and-maintenance.md#import).

Your bank or broker is not here, or you come from another finance program? See
[*Something else to import from*](#something-else-to-import-from).

> **VTB Investments is stale,** the menu calls it *(old layout)*. This importer was written for an older statement layout and is no longer
> kept up with the broker's changes. If it fails on your statement, open a request for improvement in the
> [issue tracker](https://github.com/titov-vv/jal/issues) — an example statement, with your personal
> data cleaned out of it, will be required.

Pick one or more files and JAL does the rest. For Interactive Brokers, set the Flex Query up once at
the broker's site to include trades, cash transactions, corporate actions and open positions; after
that, exporting is a click.

Keep every field of sections switched on (*Select All*). **Action ID** is the one JAL cannot do without:
it is how JAL merges lines for the same event, and a statement that has no **Action ID** can be refused
with a message saying so. Corporate actions need it always; dividends, payments in lieu of dividends and
withholding taxes need it from 2026 on, as it is the only thing that ties a tax to its dividend. **FIGI** is
the other one - it allows JAL to identify assets correctly (especially if you trade options: it is how JAL
recognizes an option that got another symbol when its underlying asset was split).

### Interactive Brokers: tax corrections

Interactive Brokers often revises the tax it withheld from a dividend months after the payment, usually
early in the next year. It never adjusts a tax: it gives the whole tax back and charges the new one, and
it may do so more than once. The statement that carries such a correction is the one of the year it
was made in, so the dividend it corrects is usually already in JAL.

JAL finds that dividend by the **Action ID** the broker gives to the dividend, its tax and every
correction of it. A dividend imported by an older version of JAL may have no Action ID; then JAL looks for
the one dividend of that day. When neither finds exactly one payment, the import shows you the
corrections it could not place, and you choose:

![Placing tax corrections](img/dlg_tax_corrections.png)

- **Corrections** (left) lists them, one line per correction: the asset, the date, the day it was
  reported, the tax records — a plus sign is tax given back, a minus sign tax charged — and the Action ID.
  The tooltip says why JAL could not place it.
- **Payments** (right) shows the dividends the selected correction may belong to. Only dividends that
  could take it are offered: of the same kind (a dividend, or a payment in lieu of one), with no other
  Action ID, paid no earlier than the 1st of January of the year before (for a correction made by the end
  of March, otherwise of the same year) and not later than the correction, and — when the correction gives
  tax back — holding exactly that tax. When only one fits, it is already selected.
- **Place** (or a double click on the payment) assigns the payment to the correction. The line turns grey,
  shows the payment, and the next correction is selected.
- A line in *italics* has nothing to offer yet. A second correction of the same dividend gives back the
  tax set by the first one, so it becomes placeable once the first one is placed.
- **Undo** frees the selected line, and every placed line that fits only on top of it.
- **OK** goes on with the import. A correction left without a payment stops it, as does **Cancel**; nothing
  is written then.

When no correction has a payment to offer, there is nothing to choose: the import stops at once and lists
them.

The dividend that takes a correction gets the new tax, and its **#** field gets the Action ID if it had
none, so the next correction of the same dividend finds it by itself.

A statement may be imported again: a dividend that is already in JAL is recognized and not added twice.
If its tax in JAL is neither the one the statement gives nor an earlier one it corrects — changed by
hand, for example — the import stops with *“the stored payment has another tax than the statement
gives”* and lists the dividend. Compare it with the statement, correct the **Tax** of the dividend in
JAL and import again.

### Trading 212

Two things about this broker are unlike the rest.

**The file names no account.** A Trading 212 export has no account number anywhere — not in the data,
not in the file name — so JAL cannot work out which of your accounts it belongs to. It takes the
account whose details carry the **Import ID** *Trading 212* in the statement's currency. The first time
no account carries it, the import asks you to pick one and records the Import ID on it; you can also set
or change it yourself in the account's details. The import stops if you pick nothing, an account in
another currency, or one already marked for another import, and when two accounts in use are marked
alike. A closed account doesn't count.

**Card purchases are reviewed before they are imported.** The account has a card on it, and a purchase
you typed in yourself is already in JAL by the time the monthly export exists. Nothing identifies a
purchase on both sides — the operation has no reference number, and the two clocks rarely agree to the
minute — so JAL pairs them by the amount, ranks the candidates by how close in time they are, and shows
you the result: one row per card purchase the statement holds. The ones JAL found in the database are
unticked and say which operation they matched; the ones it did not are ticked and wait for you to give
them a **peer** and a **category**. Untick a row to leave it out, tick one to bring it in. Trades, dividends, interest and cashback do not
go through this step; they are imported straight away.

**A merchant you have named before is filled in for you.** An imported purchase keeps the merchant's
name as its note, and JAL gives the next purchase from the same merchant the peer and category of the
latest such operation. If that one was split into several categories, the category may be left for you to
choose. What you give to one row also goes to the other rows of that merchant, except those you
filled in yourself. All of these are guesses: they are coloured, a tooltip says where each came from, and
**OK** accepts them as they are, so look them over first. To correct what JAL offers next time, correct
the latest operation. If you change the *Note*, the merchant won't be recognised by that operation.

One consequence to keep in mind: interest and cashback are recorded one operation per statement row,
and JAL cannot recognise them on a second import. Import each period once.

### Revolut

A bank rather than a broker, and its export is the whole history of the account: card purchases,
ATM withdrawals, fees, refunds, cashback, the interest of the savings pocket and the money you moved
between the two. Ask the Revolut app for a statement in **CSV** — one file covers every pocket, and
both ends of a move between them are in it.

**The file names no account either**, so — as for Trading 212 — each pocket goes into the account
marked with its **Import ID**: *Revolut current account* and *Revolut savings pocket*. The savings
pocket is a [term deposit](07-deposits.md) in JAL: create it in **Reports → Deposits**, and set its
Import ID there with **Edit…**, or pick it when the import asks. Only the pockets the file actually
holds are asked for, so an export with no savings rows needs no savings account. A file must be in
exactly one currency, and the account must be in that currency too.

**Purchases go through the same review step** as Trading 212's: one row per purchase, refund, ATM
withdrawal, fee and cashback, already-matched ones unticked, the rest waiting for a peer and a
category. Merchants you have named before are filled in here too, as coloured guesses.

What is imported without asking: money moved between the current account and the savings pocket
(as one transfer, both of its ends being in the file) and the interest of the pocket — the gross Revolut
credited, with the tax it withheld beside it as a line of its own.

**A movement the file doesn't place** — a top-up, a payment to a person, a transfer to a pocket other
than the savings account you named — is imported as a transfer with one end missing. The file states
the amount and nothing about where the money came from or went, and JAL will not invent the other end:
the row waits in **Review → Unsettled transfers**, where you name the account, or record it as a
spending or an income when the other end was a person
(see [chapter 10](10-reports.md#unsettled-transfers)).

Such a movement is not stored a second time when it is in JAL already. A transfer you typed in
yourself — the same amount, in the same direction, on the same day — is taken for it without asking.
One that resembles a *spending or an income* you typed in is shown in the review step with the
purchases, marked *Transfer* and unticked: leave it so if it is that operation, tick it to store it
as an unsettled transfer beside it.

Importing an overlapping period is safer here than with Trading 212: purchases are matched against
what is already stored, and an interest payment is recognised by its day, so it is not booked twice.
If the interest stored for a day differs from what the statement says, the import stops and names
the day.

> Revolut writes the export in the language you choose for it. English and Portuguese are recognised;
> a file in another language stops the import, naming the word it did not know.

### What an import actually does

1. **Reads** the file and checks it is what it claims to be.
2. **Matches** everything it mentions against what you already have — currencies, then assets (by
   ISIN, registration number or CUSIP first, by ticker only as a last resort), then accounts (by
   number and currency). Whatever is missing is created. When the statement doesn't name the
   exchange and you hold the asset on two, JAL asks which one; when it names an exchange for a
   listing that has none, JAL asks whether that is its exchange, once.
3. **Writes** the operations, inside one database transaction: either the whole statement lands, or
   nothing does.
4. **Rebuilds** the ledger and compares the statement's closing balance with its own figure.

That last step is worth understanding. If the two agree, JAL **reconciles the account automatically**
up to the statement's end date — the balance stops being coloured in the balances panel, and you know
your records match the broker's to the cent. If they disagree, the log says so:

```
Statement ending balance doesn't match: Northgate Trading / USD / 1901.30 (act) <> 1903.75 (exp)
```

and the account stays unreconciled. Something is missing or duplicated — the log above the message
usually says what.

### Importing the same statement twice

It is safe. Every operation carries the fields that identify it, and one that is already in the
database is skipped with a note in the log. Overlapping statements — say monthly ones that each
include the last day of the month before — will not double anything.

The log ends with a line that counts both, per kind of operation:

```
Operations imported (new / already present): transfers 3 / 12; trades 40 / 0
```

That is also why you should not "fix" an imported operation by re-importing after editing it by hand:
change it and JAL may no longer recognise it as the same operation.

### When an import fails

The log names the reason, and JAL leaves the database untouched. The usual causes are a file from a
different broker, a statement in a format the broker has changed since, or an incomplete export. If
the format has changed, please report it — see [chapter 13](13-troubleshooting.md).

## Something else to import from

JAL reads only the files listed in this chapter. It has no general import of CSV, QIF or OFX files, and
none from other finance programs such as Quicken, GnuCash or Portfolio Performance: each of them
writes its data in its own way, so each needs an importer of its own.

**If you need one, ask for it.** Importers are added when somebody needs them. Open a request in the
[issue tracker](https://github.com/titov-vv/jal/issues), or write to [jal@gmx.ru](mailto:jal@gmx.ru)
or [Telegram](https://t.me/jal_support), and say:

* which bank, broker or program it is, and in which country;
* which file formats it can export;
* what you want to bring over: everyday spending, trades, or both.

An example file will be required, as an importer can't be written without one. **Clean your personal
data out of it first** — names, account numbers, addresses — and remember that everything in the issue
tracker is public.

Until then you can start without the old history: enter what you own today as
[**Opening Balance**](03-first-steps.md) operations and go on from there.

## Blockchain wallets

**Import → Blockchain → …** reads a wallet directly from the chain. It needs an account of type
*Wallet* with its address, and for most chains a free API key. All of it is in
[chapter 8](08-crypto.md).

## Shop receipts *(experimental)*

**Import → Receipt…** turns a shopping receipt into an *Income / Spending* operation with one line
per item bought:

![The receipt import dialog](img/dlg_receipt.png)

> **The phone app is not publicly available yet.** Paper receipts reach JAL best as files written by
> its companion Android app, *ReceiptScan*. Until that app is published, the receipts you have as files
> are what this dialog can import — see [below](#receipts-that-are-files-on-the-computer).

Receipts wait for you in the inbox folder set in [*Preferences*](12-settings-and-maintenance.md#import). The phone
app puts them there, see [below](#receipts-from-the-phone).

### The inbox

The list is read in the background and tells, for every file, the shop, the date and the total of the
receipt, the number of its lines and its state:

| State | What it means |
|---|---|
| *Ready to be added* | The lines are proven, and the account, the shop and every category are known. |
| *Proven* | The lines add up to the receipt's total; what you still have to set is named. |
| *Proven by the printed total* | The same, but the receipt has no fiscal code that could be read: check its shop, date and number. |
| *Check the lines* | The lines don't add up to the total, so at least one of them was misread. |
| *Card slip* | A card terminal's slip: one line of what was paid, as the items aren't printed on it. |
| *Cash withdrawal* | A cash machine's slip. It isn't imported; JAL only tells whether the ledger has a transfer of that amount. |
| *Repeats the receipt captured at…* | Another photo of a receipt that is in the list. |
| *The same day and total as…* | It may be another photo, or the card slip, of the receipt named. |
| *In the ledger already* | You have added this receipt before. |
| *Unsupported* | It can't be imported, with the reason. |

**The ledger has the same amount** beside a state warns that an operation of this amount is within four
hours of the receipt, on any account. The payment may be in the ledger already, for example from its
card slip or typed by hand, and JAL asks before it adds it once more.

### One receipt

Select a receipt and press **Load**:

* a Portuguese receipt is checked against its fiscal QR code, and its lines come from the scan or from
  the shop's PDF;
* a Russian receipt is fetched from the tax service (FNS) by its QR code.

The text above the lines tells how far they can be trusted. *Proven* means that they add up to the
total to the cent, and that nothing else printed on the receipt contradicts them. Otherwise check the
lines: those marked in yellow were read differently by two readings of the scan, or poorly. The footer
compares the sum of the lines with the receipt's total. Lines can be edited, added and deleted; **Assign
Category** and **Assign Tag** fill the lines that have none yet. A discount off the whole receipt
becomes a line of its own in the *Discounts* category.

A paper scan or an image is shown beside its lines: selecting a line marks the rows it was read from, and
**Ctrl** with the mouse wheel zooms in. Where the lines are not proven, the rows of the receipt that were
read as no item are outlined, and a double click on one adds it as a line. A line whose amount could not
be read shows **?**: editing its amount offers what makes the lines add up to the receipt's total, and
the receipt is not added while such a line is left. When only a few cents are missing, *add as till
rounding* beside the difference makes a line of them. A receipt that prints its prices without VAT gets
the VAT added to its lines, so they add up to what was paid.

JAL remembers, per peer, what you made of each printed item: its name if you changed it, its category
and its tag. The next receipt of that shop comes with these filled in. For an item that is new to the
shop, JAL looks for a similar note in the whole ledger, and leaves the category empty when it finds
nothing close enough. A category that is known is shown in one colour, a guess to check in another; the
tooltip tells where it comes from and shows the text as printed. Changing a line makes it yours, and
what you add is what is remembered next time.

Choose the account and the peer and press **Add**. JAL remembers the peer you chose for the shop: if it was
the wrong one, choose another on the next receipt and that one is remembered instead. A receipt that
doesn't tell its shop leaves the peer to you every time. The account is chosen for you when the receipt
names a card whose last four digits are recorded in an account's details (*Card (last 4 digits)*).

Each line gets the text of its item as its note. The *Note* of the operation as a whole is yours: JAL offers the
one that the last receipt of the same shop has, coloured until you change it. Clear it, and nothing is offered next
time. The shop is told by the tax number in the receipt's number, so a receipt without one gets no offer.

A receipt without a fiscal code asks you to confirm its shop, date and number first. The imported file moves into
the inbox's `done` subfolder, as does one you dismiss with **Skip**. The operation keeps the receipt's
fiscal number in its **#** field, and a receipt whose number is in the ledger already is refused, so
nothing is imported twice.

### All that are ready

**Add all ready…** adds the *Ready* receipts together. It lists them first, and nothing is added
until you press **Add**; untick those you would rather look at. The note that each would get is in the list too.

![The receipts that are ready](img/dlg_receipt_ready.png)

A category guessed by a similar note doesn't make a receipt ready. It has to be one that the receipt
itself gives, that you gave the same item of this shop before, or that the ledger has for exactly the
same note. So there are few ready receipts at first, and more of them as JAL learns your shops. The
receipt that is open in the form is added on its own.

### Receipts from the phone

**Receive from phone…** shows a QR code, and JAL takes receipts from the phone while this small window is open:

![The code for the phone app](img/dlg_receipt_phone.png)

1. Press **Receive from phone…** in JAL.
2. Press **Send to JAL** in the phone app and point the camera at the code.
3. The receipts appear in the list, and the window counts them. Close it when you are done.

A receipt is deleted from the phone only after JAL has got it. The code is new every time and works for one phone,
which can send as often as it wants until you close the window. The phone can only leave receipts in the inbox: it can't
read, list or delete anything. The files go straight from the phone to the computer, encrypted, and through no
service on the internet.

The phone judges a scan by its own quick reading, and JAL then reads the receipt anew and more thoroughly. So a warning
on the phone doesn't mean that the receipt can't be imported: the state in JAL's list is what counts. What JAL can't
mend is a photo that misses a part of the receipt. Look at the pages before you throw the paper away, above all at the
total, at the QR code and at the places where the pages of a long receipt overlap.

This needs the packages `asyncssh` and `segno`, see
[chapter 12](12-settings-and-maintenance.md#optional-packages). If the phone can't connect:

* Both have to be in the same network. Networks for guests often keep their devices apart, and so may a VPN.
* The firewall of the computer has to let JAL through. Windows asks about it the first time: allow Python in private
  networks. If you pressed *Cancel* there, allow it in *Windows Security → Firewall & network protection → Allow an app
  through firewall*. On Linux with a firewall, open the TCP port that the window names, 48022 unless it is taken.

The phone app can also upload to an SSH server that you run yourself, with the inbox folder as the place its files
arrive in. JAL needn't be open then.

### Receipts that are files on the computer

**Add files…** puts PDF, JPG and PNG files into the same inbox folder, which therefore has to be set;
files can also be dropped onto the window. Your own files stay where they are. Every file is taken as one
receipt, so a long receipt photographed in parts needs the phone app.

* A **PDF** that a shop has sent is read from its text, which is exact. This needs the `pypdf` package,
  and the QR code of a PDF — which a Russian receipt cannot be imported without — needs `pyzbar`.
* An **image** is read by JAL itself, which takes a few seconds and needs the `rapidocr` and
  `onnxruntime` packages. Without them the image stays in the list, which says what is missing.

None of these packages is installed with JAL. **Settings → Preferences → Optional packages** shows which
you have and how to install the rest, see [chapter 12](12-settings-and-maintenance.md#optional-packages).

With `rapidocr` and `onnxruntime`, JAL also reads the phone's scans a second time while this window is open,
unless they are proven already. Two readings make different mistakes: the one that adds up is used, and if
none does, only the lines where they disagree are marked. Everything is read on your computer.

This feature is not needed for anything else in JAL.

## Prices and exchange rates

**Import → Download quotes…** — described in [chapter 6](06-investments.md#prices).

## Token lists

**Import → Download token lists** refreshes the public lists of known-genuine blockchain tokens, so
that fetched wallets can tell a real token from an impostor. See [chapter 8](08-crypto.md).

## Getting data out

Your data is yours, and there are several ways to take it out of JAL:

* **Export → CSV files…** writes the operations, lots and balances of the accounts you choose — see
  [below](#export-to-csv-files);
* a script turns these files into a **Beancount** ledger, for that program and its companions such as
  Fava — see [*Moving to Beancount*](#moving-to-beancount);
* every report has a **Save…** button that writes it to an Excel `.xlsx` file
  ([chapter 10](10-reports.md));
* tax reports produce Excel files and, where supported, the tax authority's own format
  ([chapter 11](11-taxes.md));
* the whole database is one file you can copy — [chapter 12](12-settings-and-maintenance.md).

### Export to CSV files

CSV is plain text that every spreadsheet, database and programming language can read. Use it to analyse
your data in another program, to move to one, or to keep a copy that doesn't need JAL to be read.

![Export to CSV files](img/dlg_csv_export.png)

1. Choose **Export → CSV files…**
2. Set the **Period**. *All dates* gives the whole history up to today.
3. Tick the **Accounts**. They are grouped by type, and a tick on a group applies to all of it, so leaving
   out the term deposits or taking the brokers only is one click. *Search* finds accounts by any
   column; while it is in use, *All shown accounts* and the groups change only what you see.
4. Choose the **Folder** and press **Export**. JAL asks before it replaces the files of an earlier export.

Closed accounts are in the list too: without them, money that passed through them would seem to come from nowhere.
If JAL says that the ledger ends before the period does, some operations are not processed yet:
[re-build the ledger](12-settings-and-maintenance.md#re-building-the-ledger), or choose a period that ends earlier.

> **These files are your whole financial life in readable form.** They have names, account numbers, amounts and
> your notes, and nothing protects them. Think before you mail them or put them into a cloud. The addresses of crypto
> wallets are left out, but the hashes of their transactions are there.

You get six files:

| File | What is in it |
|---|---|
| `accounts.csv` | the accounts you chose |
| `assets.csv` | every currency, stock, coin and other asset the other files mention |
| `movements.csv` | everything that happened in the period, line by line |
| `balances.csv` | what each account held at the start and at the end of the period |
| `open_lots.csv` | the purchases that your assets consist of, at the start and at the end |
| `lot_changes.csv` | what each operation did to those purchases |

If you only want to look at your spending or trades in a spreadsheet, `movements.csv` is all you need.

### What the columns mean

This part is for those who process the files with a program or a spreadsheet of their own.

**In all files.** The text is UTF-8, columns are separated by commas, decimals by a point, and numbers are never
rounded for display. The names of columns and types are English in every language of JAL. Names of accounts, categories
and the like are as you gave them. `account_id`, `asset_id`, `operation_id` and `lot_id` connect the files with each
other. A time looks like `2026-03-05T14:30:00+01:00`: your own clock and its difference from UTC. If only the day is
known, it is just the day.

**`movements.csv`.** An operation takes several lines, one for each thing it changed. Buying a share, for example, is a line
for the money, one for the share and one for the commission.

| Column | Meaning |
|---|---|
| `operation_id`, `time` | the same for all the lines of one operation; the two sides of a transfer may differ in time |
| `operation`, `subtype` | what it was: `trade`, `transfer`, `income_spending`, `asset_payment` and `dividend`, … |
| `account_id`, `account` | where it happened |
| `book` | what the line changes, see the next table |
| `asset_id`, `asset` | the currency or the asset that moved |
| `quantity` | how much of it, negative if it left |
| `value`, `currency` | the same in the currency of the account; for an asset it is what it had cost, not its price |
| `peer`, `category`, `tag` | as you see them in JAL, a category or a tag with those above it: `Spending/Groceries` |
| `number`, `note` | the number or the transaction hash, and the note |

| `book` | Meaning |
|---|---|
| `money` | money in the account; a debt is a negative balance |
| `asset` | an asset in the account |
| `income`, `spending` | what you earned and what you spent |
| `transit` | on the way between two accounts; there is no other side in the files if you left that account out |
| `opening` | owned before the records began (*Opening Balance*) |

> **Income is negative and spending is positive.** It looks odd, but it makes the lines of every operation add up to
> zero by `value` on each account: what came into the account came out of the income. Change the sign of `income` lines
> if you add up what you earned.

**`balances.csv`** has `moment`, which is `start` or `end`, then the account, the asset, its `quantity` and its `value` at cost.
The balance at the start plus the `money` and `asset` lines of `movements.csv` give the balance at the end.

**`open_lots.csv`** and **`lot_changes.csv`** show *lots*. A lot is what is left of one purchase, with its own date and cost.

| Column | Meaning |
|---|---|
| `lot_id` | names the lot; one that moves to another account becomes a new lot |
| `opened_by` | `operation_id` of the purchase |
| `acquired` | the date it is held from, also after transfers |
| `quantity` | how much is in the lot, negative for a short position; in `lot_changes.csv`, how much was added or taken |
| `unit_cost`, `currency` | the cost of one piece without commissions, which are `spending` lines of their own |

An operation that changes the cost, such as a split, takes the lot out at the old cost and puts it back at the new one.

**`accounts.csv`** and **`assets.csv`** list the names, numbers, types and identifiers. `accounts.csv` also has `precision`, the
number of decimals the account is kept with, and `assets.csv` has the ISIN and other codes, the maturity date of a bond
(`expiry`) and its face value (`principal`).

Prices, portfolios, receipts and settings are not exported.

### Moving to Beancount

[Beancount](https://beancount.github.io/) keeps accounts in a plain text file, which you can edit in any text editor, and has
companions such as [Fava](https://beancount.github.io/fava/), which shows them in a web browser. If you like that way of
working, a script made for JAL converts the exported files into a Beancount ledger, lots and cost included.

You need to be at ease with a command line:

1. Export the CSV files as described above. Take all accounts if you can: transfers have both their sides then.
2. Download
   [`jal2beancount.py`](https://github.com/titov-vv/jal/blob/master/tools/beancount/jal2beancount.py)
   (*Download raw file* on that page). It isn't installed together with JAL. It needs the same Python as JAL does
   and nothing else, not even Beancount.
3. Run it on the folder with the files:

   ```bash
   python3 jal2beancount.py "/home/user/JAL export"
   ```

   On Windows type `python` instead of `python3`.
4. The result is `jal.beancount` in the same folder. If you have Beancount, check it: `bean-check jal.beancount`.
   No output means that all is well.

The ledger ends with the balances JAL had on the last day of the period, and `bean-check` compares every one of them. So
you don't have to take the conversion on trust. A purchase looks like this in it, here without some details:

```
2025-01-20 * "Northgate Securities" "trade"
  jal-id: "275"
  Assets:Broker:Northgate-Trading  -2942.5 USD
  Expenses:Spending:Fees  2.5 USD
  Assets:Broker:Northgate-Trading  25 ACME {117.6 USD, 2025-01-20, "lot-1"}
```

Good to know:

* it goes one way: JAL can't read a Beancount ledger;
* run it again whenever you like, it writes the whole ledger anew. Don't edit `jal.beancount`, your changes would
  be lost;
* there are no prices in it, so assets are shown at cost;
* how accounts, categories and symbols are named and what else to expect is in the
  [description of the script](https://github.com/titov-vv/jal/blob/master/tools/beancount/README.md).

You use another program? The CSV files have all it takes for a similar script. If you write one, or would
like to have one, [tell us](https://github.com/titov-vv/jal/issues).

---

[← Crypto-currency](08-crypto.md) | [Contents](README.md) | [Next: Reports →](10-reports.md)
