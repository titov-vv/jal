[← Settings and maintenance](12-settings-and-maintenance.md) | [Contents](README.md) | [Next: Glossary →](14-glossary.md)

# 13. When something looks wrong

## First: read the log

The **logs** button in the bottom left corner opens the panel where JAL says what it has been doing
and what it did not like. The last message is always shown on the status bar beside the button, in
grey, orange or red.

Right-click inside the panel to **Copy** its contents (useful when reporting a problem), to
**Select all**, or to **Clear** it.

## Messages you may see

The ones below are those you are most likely to meet. A terse list of every message JAL can write is
kept in [Description of error messages](../error_description.md).

### “There are no quote/rate for ACME (EUR) 12/05/2026”

JAL needed a price, or an exchange rate, for that asset on that day and has none. When it was needed on
several days, the message gives the first and the last of them. Whatever depended
on it is shown as zero or valued at an older price.

**Fix:** *Import → Download quotes…* for a period covering that date. If the asset is one JAL cannot
download (an unlisted fund, a private holding), add the price by hand in *Data → Quote history*.

### “Statement ending balance doesn't match: … 1901.30 (act) <> 1903.75 (exp)”

An imported statement's closing balance differs from JAL's own figure for that account. Something in
your records is missing, duplicated or wrong — often an operation entered by hand that the statement
also contains, in a slightly different form.

**Fix:** compare the account's operations with the statement around the dates involved. Until they
agree, the account stays unreconciled.

### “Operation already present in db and was skipped”

Not a problem: you imported something that was already there, and JAL declined to duplicate it. Usual
when statements overlap.

### “No account is chosen for the import”

A Trading 212 or Revolut export names no account, so JAL takes the one marked with the matching
**Import ID**, and asks when none is. You closed that question without picking an account.

**Fix:** import again and pick the account, or set its *Import ID* yourself: in the account's details,
or with **Edit…** in **Reports → Deposits** for a Revolut savings pocket — see
[chapter 9](09-importing.md#broker-statements). The account has to be in the same currency as the
statement, or the import stops saying so.

### “Statement balance doesn't match its own operations”

A Revolut export states a running balance on every row, and JAL checks each step against the amount
and the fee of that row. When they disagree the file is not what JAL takes it for, so nothing is
imported.

**Fix:** export the period again, unedited. If a fresh export fails the same way, report it — see
[*Reporting a problem*](#reporting-a-problem) below.

### “Results value of corporate action doesn't match 100 % of initial asset value. Date: …”

A split, merger or spin-off does not say where all of the original cost went. JAL cannot continue the
ledger past it.

**Fix:** find that corporate action in the operations list and set the **Share, %** of each resulting
asset to the figures the company published — for a US spin-off, its *Form 8937*. The message goes away
as soon as the shares total 100, right or wrong, but the shares are what every later profit of these
assets is computed from: numbers typed only to make it go away give wrong results that nothing will
point out. See [Corporate actions](06-investments.md#corporate-actions).

### “Asset amount is not enough …” / “Open position was expected but not found”

An operation disposes of more of something than the account is recorded as holding — a sale before
its purchase, a transfer of shares that never arrived, an import missing its first half.

**Fix:** look at that account and asset around the date in the message, and add what is missing (the
opening purchase, the incoming transfer). The ledger stops at this operation until you do, so
balances after it are not to be trusted.

### “Ledger is incomplete, it stopped at …”

The summary of the above: something raised an error and everything after that moment is not computed.
Fix the operation the log complains about, then *Ledger → Re-build ledger…*.

### “import stopped at an unsupported transaction (…); it will be retried next time”

A blockchain fetch met a transaction it cannot classify and stopped there instead of guessing.
Everything before it was imported; that transaction and all later ones are fetched again next time.
The text in brackets says why. With *Aave v4 Core Hub reached through an unregistered contract 0x…*
you supplied to (or withdrew from) Aave v4 through a Spoke or gateway this version of JAL does not
know — see [chapter 8](08-crypto.md#aave-v4-lending-ethereum).

**Fix:** nothing in your data is wrong and nothing is lost. Update JAL; if the newest version still
stops there, [report it](#reporting-a-problem) with the bracketed text — the contract address in it
is what has to be added.

### “Open lots don't add up to the position, check the account precision”

The account counts fewer decimals than the asset needs — typically a crypto account left at the
default of 2. **Fix:** open the account, set **Precision** in *Account details* to something adequate
(8–10 for crypto), and rebuild the ledger.

### “Database data may be inconsistent after recent update. Rebuild it now?”

Shown after an upgrade that changed how something is computed. Answer **Yes**.

### “Tax adjustment for dividend: 12.30 → 10.80”

Information only: a broker retrospectively changed the tax withheld on a dividend, and the import has
followed it.

## Things that look wrong but are not

**My balance is red.** That is the reconciliation reminder, not an error — nobody has confirmed the
account against a statement lately. See [chapter 5](05-everyday-money.md#reconciling-checking-jal-against-reality).

**A card shows more than I have.** Credit limits are added to card balances by default. Right-click
the balances panel and untick **Use credit limits**.

**The portfolio shows an old price.** JAL values what it can with the newest price it has. Download
quotes.

**Totals are in the wrong currency.** The reporting currency comes from *Data → Residence*
([chapter 3](03-first-steps.md)).

**An account has disappeared.** It is probably closed, or set to *background*. Widen **Show accounts**
in the balances right-click menu — a background account is folded into the *Background* group at the
bottom of the panel — or tick **Show closed** in *Data → Accounts*.

## Frequently asked questions

**Which systems does JAL run on?**
Anywhere Python and Qt run: Linux, Windows, macOS. Some environments are awkward — Windows on ARM
has trouble building *numpy*, one of JAL's dependencies.

**I typed `pip install jal` into Python and got a SyntaxError.**
That command belongs in a terminal, not in the Python shell. If you see `>>>`, type `exit()` first,
then run it. See [chapter 2](02-install.md).

**How do I start over with a clean database?**
*Ledger → Delete all data…*, or close JAL and delete `jal.sqlite` yourself (the path is in
*Help → About JAL*). Back it up first if there is any chance you will want it back.

**JAL says that the ledger is already open, but I see no window**
A JAL that hangs may still be running: the message gives the number of its process, end it. If there is no
such process, delete `jal.sqlite.lock` beside your `jal.sqlite`, never `jal.sqlite` itself. After a crash
JAL normally removes the old lock on its own.

**Can I use JAL on two computers?**
Yes, if only one of them uses it at a time: put the database in a synced folder
([chapter 2](02-install.md#putting-the-file-somewhere-else)), and let the sync finish before opening
JAL on the other machine. Never write from both at once.

**Can two people share one database?**
No. JAL is single-user. Two people who want separate books should use two database files (and can
switch between them with `jal.ini`).

**Does JAL send my data anywhere?**
Your ledger is never uploaded, and nothing goes to JAL's authors. But whoever answers a download learns
what was asked — the next section lists it.

**Do I have to enter every coffee?**
No. Many people record only what matters to them — bank and card operations, investments — and leave
cash roughly. JAL's reports are as detailed as what you put in.

## What others learn about you

JAL goes online only while it does something you started. Like any web site, the service that answers sees your
**IP address**, the version of JAL and the request itself:

| When you | Who is asked | What they get |
|---|---|---|
| download quotes | the European Central Bank, the Central Bank of Russia, Moscow Exchange, Yahoo Finance, Euronext Milan, TMX, DeFiLlama and others | the currencies or the tickers and token addresses of your assets |
| fetch a wallet, or read on-chain balances | the explorers and nodes in the table below | **your wallet's address**, and your API key where one is needed |
| download quotes, token lists or logos | Uniswap, CoinGecko, Jupiter, GitHub, Parqet | which list or logo was asked for |
| import a broker statement | Moscow Exchange | the ISIN, registration number or name of a security to be identified |
| load a Russian receipt | the tax service (FNS) | your login there, the data of the receipt's QR code and the tax number of the shop |

| Blockchain | Service that gets your address |
|---|---|
| Ethereum, Arbitrum | Etherscan |
| Avalanche C-chain | Routescan |
| Solana | Helius |
| Tron | TronGrid |
| Bitcoin | mempool.space |
| Hyperliquid | Hyperliquid |
| Cardano | Koios |
| NEAR | NearBlocks, FastNear |
| Polkadot | the indexer of Nova Wallet, a public Polkadot node |

Beside them Merkl and Jupiter get the address when JAL reads your unclaimed rewards, Unit gets your Hyperliquid
address, and LI.FI gets the hash of a transaction that may be a cross-chain move.

What is on a blockchain is public anyway, but these services can link your address **to your IP address and,
through the API key, to your account with them**, and see that several addresses belong to one person. For Bitcoin
the extended public key of a wallet stays on your computer: JAL works out the addresses itself, and only they are
sent. If this matters to you, use a VPN, or don't fetch wallets and enter their operations by hand.

Your balances, operations, account names, peers and notes are never sent. The only sum that leaves your computer
is the total in the QR code of a Russian receipt.

## Reporting a problem

![The Help menu](img/menu_help.png)

**Help → Report a problem** opens the project's issue tracker. Please include:

* what you did and what happened;
* the version, from *Help → About JAL*;
* the relevant part of the log (right-click → *Copy*). JAL hides API keys in it, but read it before you
  post it: it can show account names, wallet addresses and amounts;
* for an import problem, the kind of statement and the broker — **without** your personal data in it.

You can also write to [jal@gmx.ru](mailto:jal@gmx.ru) or to the
[Telegram group](https://t.me/jal_support).

Broker statement formats change without notice, and a report from someone who has the new format is
often the only way that gets fixed.

---

[← Settings and maintenance](12-settings-and-maintenance.md) | [Contents](README.md) | [Next: Glossary →](14-glossary.md)
