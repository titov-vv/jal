[← Term deposits](07-deposits.md) | [Contents](README.md) | [Next: Importing and exporting →](09-importing.md)

# 8. Crypto-currency

> **This chapter is for people who already hold crypto.** It assumes you know what a wallet address,
> a token and a transaction hash are. If you do not, nothing here is needed — skip to
> [chapter 9](09-importing.md).

JAL treats a coin exactly as it treats a share: something you own a quantity of, that has a price and
a cost. What is different is where the records come from — JAL can read a public blockchain directly
— and that crypto has ways of turning one asset into another that shares do not.

## Two kinds of crypto account

| Account type | Use it for | Needs |
|---|---|---|
| **Wallet** | An address on a blockchain that you control | a **Blockchain** and an **Address** attribute |
| **Crypto exchange** | Coins held for you by an exchange | nothing special |

Create either in **Data → Accounts** as usual. For a wallet, add the two attributes under *Account
details*: **Blockchain** (Ethereum, Arbitrum, Bitcoin, Solana, Tron, Hyperliquid, Avalanche, NEAR,
Cardano, Polkadot) and **Address** — the address exactly as the chain shows it. JAL refuses to create
a wallet without both, and — on the chains it knows how to check — verifies that the address really
belongs to that chain, so a typo cannot silently produce a wallet that fetches nothing.

![A wallet account](img/dlg_account_wallet.png)

> A Bitcoin wallet may hold an **extended public key** (`xpub…`) instead of a single address; JAL
> then follows every address the key generates. An extended public key cannot spend anything, but it
> does reveal your entire wallet history to anyone who has it — keep your database to yourself.
>
> To find the addresses in use, JAL asks about the receive addresses in turn and stops after a run of
> unused ones — 20 by default, the **BTC address gap limit** in *Preferences → Blockchain*. Change
> addresses need no asking: they are found in the wallet's own transactions. A smaller limit makes
> every fetch quicker, and is safe as long as you always receive at the first unused address, which
> is what Trezor Suite shows. A payment to an address beyond the limit stays unseen until the
> addresses before it are used, or the limit is raised.

> A Cardano wallet is identified by its **stake address** (`stake1…`, shown by the wallet as the
> reward or staking address), which stands for all of the wallet's payment addresses at once. The
> account public key (`acct_xvk…`) is accepted as well, but only a stake address lets a transfer
> between two of your Cardano wallets be recognised as one.

The wallet's currency should be the coin's usual quote currency (USD for most). One account per
address per chain.

> A NEAR wallet is its **account id** — a name such as `alice.near`, or the 64-character hex id of an
> implicit account — exactly as the wallet shows it, in lower case.

> A Polkadot wallet is its address in the **Polkadot format**, starting with `1`. The same wallet
> shown in the generic Substrate format (starting with `5`) or as a Kusama address is refused; switch
> the wallet's display to Polkadot and copy it from there. JAL reads it on **Asset Hub**, where DOT
> balances and staking have lived since November 2025; earlier history on the relay chain is not read.

## Reading a wallet from the blockchain

**Import → Blockchain → …** and pick the chain:

![The blockchain menu](img/menu_blockchain.png)

If you have more than one wallet on that chain, JAL asks which of them to read. It then downloads
everything that has happened at those addresses since the last time you asked, and turns it into
operations: transfers in and out, swaps, wrappings, staking rewards, and the gas each of them cost. Each wallet remembers how far it
was read, so the next fetch continues from there instead of starting over.

### API keys

The public explorers that serve this data ask for a free key. Without one, most of them refuse
almost every request. Put your keys in **Settings → Preferences → Blockchain**:

| Key | Needed for | Where to get it |
|---|---|---|
| **Etherscan API key** | Ethereum and Arbitrum | etherscan.io |
| **Routescan API key** | Avalanche C-chain | routescan.io |
| **Helius API key** | Solana | helius.dev |
| **TronGrid API key** | Tron | trongrid.io |

Bitcoin, Hyperliquid, Cardano, NEAR and Polkadot need no key, nor do the routing services JAL asks
about cross-chain moves (LI.FI, Unit). Some of them limit how fast they may be asked, and JAL keeps
to that pace: NEAR's explorer answers about six requests a minute, and the Bitcoin one, after a
first burst, about one every three seconds — so such a fetch may take a minute or more, and carries on
by itself.

![Preferences](img/dlg_preferences.png)

### Token lists and unwanted tokens

Anyone can send anything to your address, and scam tokens with copied names are common. JAL defends
against that in two ways:

* **Import → Download token lists** fetches the public lists of tokens that are known to be genuine
  (Uniswap, CoinGecko, Jupiter and others). A token that is on such a list is imported normally.
* Everything else is judged. An arrival worth less than the **Dust airdrop threshold**
  (*Preferences → Blockchain*, in your account currency) from an address you have never dealt with
  is treated as an unsolicited airdrop and is not imported at all.

Tokens that were refused are listed in **Data → Token blacklist**, with the chain, the address and
whether JAL blacklisted it by itself. Delete a row there and the next fetch will import that token
after all.

### The check against the blockchain

After a fetch JAL asks the blockchain what each fetched wallet holds now and compares it with its own
figures. If everything agrees, the wallet is [reconciled](05-everyday-money.md#reconciling-checking-jal-against-reality)
automatically, and so are the staking boxes filled from it that JAL can read.

If something differs, a message names the wallet, the asset and both amounts, and the wallet stays
unreconciled. The same lines are in the tooltip of its row in the **Balances** panel until a later
fetch agrees or you reconcile the wallet by hand. Usually an operation is missing, doubled or booked
with a wrong amount. A transaction that arrived just after the fetch looks the same; the next fetch
puts that right.

What does not count as a difference:

* tokens that only the blockchain knows about — they are the spam JAL refused to import;
* a little more of the native coin than JAL has, up to the amount treated as dust;
* more of a token that grows by itself, such as stETH, or more in a staking box: that is its reward.

A wallet whose fetch stopped at a transaction, or left a very recent one for the next time, is not
compared. A balance that could not be read is named in the log, and the wallet is left as it was.

### Transactions that were not imported

After a fetch JAL may say that some transactions were recognized but not imported, with a count for
each reason. The log lists them one by one: the time, the blockchain, the wallet, what is known about
the transaction and its hash, which you can look up in a blockchain explorer. If one reason covers
many transactions, only the first 50 are listed.

Most of them need nothing from you. *“Transaction that didn't move any of the wallet's assets”*, for
example, is usually somebody else's transaction that only mentions your address. *“Import stopped at
an unsupported transaction”* is the one to act on: nothing after that transaction is imported until
JAL supports it.

## The four crypto operations

Beside the ordinary Buy/Sell and Transfer, crypto needs four more. For the three that move value,
two questions decide which one fits: **is it the same position in another form, or an exchange for
another asset?** and **did it stay on one account, or cross to another?**

|  | the same position in another form | an exchange for another asset |
|---|---|---|
| **one account, one moment** | **Wrapping** | **Swap** |
| **two accounts, two moments** | **Bridge** (same asset only) | **Swap** with *Cross chain* |

A swap is then booked one of two ways, a sale or a conversion - see below.

The fourth, **Action**, records a transaction that moved no value at all.

![A wallet in the operations list](img/crypto_operations.png)

A wallet's operations read a little differently from a bank account's, as the picture shows. An
operation that touches two assets keeps both in one row — the ETH that left above the USDC that
arrived — and the gas it cost is a row of its own below it, with the fuel-pump icon and the
operation's own note in brackets. Rows of one transaction are drawn as a group, tied under the first
one (see [chapter 4](04-main-window.md#the-operations-list)). Amounts too small for two decimals are written compactly (`0.0₂21` is 0.0021), and an
underlined figure is a rounded one you can hover over to see in full; both are explained in
[chapter 4](04-main-window.md#how-the-amounts-are-shown).

### Swap — one asset exchanged for another

![The swap editor](img/op_swap.png)

You gave up X of one asset and received Y of another, at whatever rate the market gave you: ETH for
USDC on a decentralised exchange. What JAL books depends on what the swap **means**, and the
**Treatment** box says which:

* **Sale** — you sold for money, or bought with it: ETH for USDC, or USDC for ETH. The asset you gave
  up is sold at its market value and its **profit or loss is realised**, exactly as selling for cash
  would; what you received starts as a new purchase, at that value and on that date.
* **Conversion** — you moved from one investment to another: ETH for UNI, ARB for ETH. Nothing is
  realised. The asset you received takes over the **cost and the purchase dates** of what you gave
  up, as a wrapping does, and the result shows only when you finally sell. Its deals are not listed
  in the Deals report.
* **Auto** (the default, and what imports use) — a sale when either asset is a stablecoin, that is,
  an asset with the **pegged to** attribute (see [chapter 6](06-investments.md#assets-and-their-listings));
  a conversion otherwise. The editor shows what *Auto* resolves to beside the box, and the row of a
  conversion reads *Swap (conversion)*.

Mark each stablecoin you hold as **pegged to** its currency (USDC and USDT to USD, say) once: every
*Auto* swap into or out of it becomes a sale, past ones included, and JAL rebuilds its figures from
the first of them. Choose *Sale* or *Conversion* on a single swap when it should differ.

This is JAL's own view of your investments — holdings, deals, P&L. A tax authority may see the same
swap differently: each tax report applies its own country's rules to every swap, whatever you chose
here — see [chapter 11](11-taxes.md#how-each-country-sees-an-exchange).

Press **+** next to **Fee** to record the gas, and choose the coin it was paid in. Tick **Cross chain** when what you
received arrived on a *different* account (a different chain) and possibly minutes later — the lower
line then gets its own date and account.

### Wrapping — one asset becoming another, at no gain

![The wrapping editor](img/op_conversion.png)

Sometimes an asset merely changes form: depositing into a lending protocol and getting a receipt
token back (supply / withdraw), staking a coin for its liquid-staking equivalent (stake / unstake),
wrapping ETH into WETH. Nothing has been realised — you own the same position in a different wrapper
— so JAL carries the **cost basis** across and books no profit. The editor says so on its own face.
The quantity may still change (a vault share is not worth exactly one coin); that is not a gain or a
loss, and not an error.

A wrapping **names the venue** it went through when one side of it is a receipt token whose asset
carries the **protocol** attribute (see [chapter 6](06-investments.md#assets-and-their-listings)): the row reads
*Supply to Aave v3*, *Withdraw from Fluid*, or *Move: A -> B* when a position moves between two
protocols. When neither side is marked it is simply called *Wrapping*. Imports also write the name of
the protocol into the note.

A protocol that gives **no receipt token** back — Aave v4 — has nothing to wrap into: the supply is
a transfer into a staked position instead, see
[Aave v4 lending](#aave-v4-lending-ethereum).

Choosing *Wrapping* where a *Swap* belongs (or the other way round) is the modelling mistake that
matters most here, together with a stablecoin left without its *pegged to* attribute: both decide
whether a profit is realised.

### Bridge — the same asset, another chain

![The bridge editor](img/op_bridge.png)

USDC leaving Ethereum and arriving on Arbitrum is still USDC. A bridge records the departure and the
arrival as two ends of one movement, with the cost carried across and no profit realised.

The two ends are often fetched at different times, from different chains. JAL therefore accepts a
**half bridge** — the departure alone — and shows the other end as pending. When the arrival turns
up, right-click the operation and choose **Match cross-chain legs…** — or select it in *Unsettled
transfers* and press **Bridge**; JAL looks for the matching leg itself (asking the bridging service
that routed it, where it can) and offers what it found.

A crossing JAL didn't recognize while importing reaches it as two plain transfers, one on each chain.
After every fetch JAL asks the services that routed such moves — LI.FI, and Unit for withdrawals
from Hyperliquid — whether a pending departure and a pending arrival are the two ends of one move.
Their answer names the arriving transaction, so the pair is joined without asking: into a transfer
when the same amount arrived, into a bridge when less did (the difference is what the service
kept). More arriving than was sent is only reported in the log.

When the coins were sent through a deposit address the service made for you, the bridge's note runs
from your address to the one the coins really landed on and keeps the deposit address after it:
`0xc2e7… → bc1q… (via 0xdab8…)`. **Convert into a bridge…** writes the same note.

### Action — a transaction that moved nothing

![The action editor](img/op_chain_action.png)

Some transactions cost gas without moving any value: approving a contract to spend a token, a call
that failed, a command to a position such as starting an unstaking cooldown. Such a transaction is
an **Action**. It has an **Event** (its type, below), the **Tx hash**, the **Account** that signed it,
optionally the **Subject** asset it concerned, and its **Cost** — the gas, or on Solana the rent.

| Event | What it is |
|---|---|
| **Authorization** | A right granted to a contract — an ERC-20 approval, an operator switched on |
| **Failed transaction** | It reverted. Its description is struck through; the gas was still spent |
| **Position command** | A command to a position that moves nothing by itself — a cooldown, an unstake request |
| **No-op** | It did what was asked and nothing moved — a claim that claimed zero |
| **Contract call** | Anything the import cannot yet tell apart |
| **Token account rent** | Solana coins locked as the deposit for holding a token. Shown as *Rent*, not gas, because it comes back when the token account is closed |

Gas that **did** buy something is not an Action: it is the fee of the swap, wrapping, bridge,
transfer or reward claim it paid for, and appears under it. The note of an imported Action names the
call it made — `approve(Chainlink CCIP Router)`, `cooldown() @ Aave Safety Module`.

A failed transaction is recorded only if your wallet paid for it and it reached the chain. An attempt that
failed earlier — in the wallet, or at the service you used — cost nothing and leaves no record.

## Transfers with one end missing

The same applies to plain transfers: a fetch sees coins leaving your wallet and cannot know where
they went. Such half-transfers are collected in **Review → Unsettled transfers**:

![Unsettled transfers](img/report_unsettled.png)

What was sent is listed on the left, what arrived on the right. Select a leg on one side and the
other side is re-ordered against it: the legs it can be paired with come first, the likeliest in bold,
and the *Fits* column names what each pair could become. With a leg selected on each side, the
buttons under the lists turn the pair into one operation:

* **Match** — the two are one transfer between your accounts (Enter does the same);
* **Swap** — one asset was given and another received;
* **Bridge** — the asset crossed chains, possibly a little short; a cross-chain send already recorded
  as a pending bridge is completed the same way, and with nothing selected on the right, **Bridge**
  looks for its arrival;
* **Refund** — the coins left and came back to the same account, a little short: both legs become
  one *Action* of type *Failed transaction*, and what didn't come back is added to its fee.

A button is enabled only for what the pair can be; its tooltip says why not. A leg with no
counterpart is settled on its own with the buttons above the lists:

* **Assign → An account…** — the other end is an account of yours;
* **Assign → A staked position…** — the coins went into staking (see below);
* **Payment…** — money whose other end was a person, not an account;
* **Dust → This arrival…** — an unsolicited crumb not worth recording; **Dust → All poisoning
  arrivals** writes off every arrival from an address made to look like one of yours.

Working this list down to empty is the routine after a fetch. Until you do, JAL knows the coins left
but not what they became. Cross-chain pairs that a routing service can name are taken off the list
by the fetch itself (see [Bridge](#bridge--the-same-asset-another-chain)).

An incoming Bitcoin or Cardano transfer names the sender and your own address it arrived at in its
note — an HD wallet has many addresses, and the note is where JAL keeps which one was used.

## Staking

Coins that are staked have left your wallet but are still yours. JAL keeps them in a **staked
position** — an account of a hidden type that holds the asset on the wallet's behalf, the same idea
as a term deposit box.

You create one by settling the transfer that staked the coins: find that leg in *Unsettled
transfers*, press **Assign → A staked position…**, and name the position (the validator, the
protocol, the venue). Unstaking is settled the same way, in the opposite direction. A few positions are
created by the fetch itself; the sections below say which.

**Reports → Staked positions** then lists what is staked where, what it is worth, and — for the
venues whose balances JAL can read on chain — how much the position has **accrued** but not yet paid
out. Rewards that *were* paid out arrive in your wallet and are recorded there as an *Asset Income*
of type **Staking reward**.

A staked position has no tag of its own: wherever accounts are marked or grouped by
[tag](05-everyday-money.md#tags), it takes the tag of the wallet it was staked from.

### Cardano delegation

Cardano staking is liquid: delegating to a pool moves nothing, and the coins stay in the wallet and
remain spendable. **The wallet's whole ADA balance is staked for as long as its stake key is
registered**, whatever arrives or leaves meanwhile, so there is no staked position for the delegated
coins and they are not listed in *Staked positions*.

What the fetch does record:

* **Registering the stake key** locks a 2 ADA deposit. It is a transfer into a staked position that JAL
  creates by itself, named after the wallet with *: stake key deposit* added; deregistering the key
  brings it back. A
  delegation made in the same transaction leaves no record of its own; its fee is on that transfer.
* **Changing the pool** or the vote delegation later is an *Action* of type *Position command*.
* **Rewards** collect in the wallet's reward account and stay there until withdrawn. Until then they
  are listed as a reward waiting to be claimed (see below), from the *Cardano reward account*; a
  withdrawal is recorded as a **Staking reward** on its date.

A transaction the fetch does not understand yet — native tokens, smart contracts — stops the fetch at
that transaction, and nothing after it is imported until a version of JAL that knows it is installed.

### NEAR staking pools

Staking NEAR moves the coins into a **staking pool** (an account named like `…poolv1.near`), where
they earn until you unstake and withdraw them. What the fetch records:

* **Staking** is a transfer from the wallet to the pool. The first one is left in *Unsettled
  transfers*: settle it with **Assign → A staked position…**, and the position takes the pool's name as
  its address, so every later stake into that pool and every withdrawal from it settles by itself.
* **Unstaking** moves nothing yet — the coins stay in the pool for about two days before they can be
  withdrawn — so it is an *Action* of type *Position command*, as is a restake.
* **Withdrawing** brings the coins back. The rewards compound inside the pool and are never paid out on
  their own: everything that comes back above what you put in is recorded as a **Staking reward** on
  the day of the withdrawal, and what you put in comes back as a transfer.

Until then, *Staked positions* shows what the pool holds for you, rewards included, as the position's
**accrued** amount. Liquid staking tokens and other NEAR tokens are not read yet; a transaction with
them stops the fetch.

### Solana staking

Staking SOL with a validator moves it into a **stake account** of your own, and every new stake gets a new
one. What the fetch records:

* **Staking** is a transfer from the wallet to the stake account. Settle it in *Unsettled transfers* with
  **Assign → A staked position…**. You can create a position for each stake, or put several stakes of one
  wallet into the same position; a position finds later transfers by itself only for the stake account whose
  address it has, the others are assigned by hand.
* **Deactivating** a stake moves nothing yet, so it is an *Action* of type *Position command*.
* **Withdrawing** brings coins back. Whatever is taken while the stake account still holds at least what
  you staked is a **Staking reward**; only what goes below that comes back as a transfer. If JAL never saw
  the stake being made, everything is a transfer and nothing is counted as income.
* **Claiming MEV rewards**, on Jito's site for example, may withdraw from several stake accounts at once:
  each gives a **Staking reward** of its own, with the stake account in its note. A small tip sent along
  is added to the fee.

Solana adds the staking rewards to the stake without a transaction, so they show as the position's
**accrued** amount until they are withdrawn. MEV rewards are paid by Jito into the stake account too, but
earn nothing there until you claim them, so they are listed apart, as a reward waiting to be claimed (see
below) from *Jito MEV rewards*. Any other SOL sent to a stake account is counted there as well.

A position holding several stakes is read only while the stakes JAL knows add up exactly to what the
position holds; otherwise the log says so and no new balance is stored.

### Polkadot nomination pools

Joining a **nomination pool** does not move your DOT anywhere: the chain locks it in your own wallet
until you unbond it and the unbonding period (about 2 days) has passed. JAL still records it as a staked
position, because locked coins cannot be spent. What the fetch records:

* **Joining** or **bonding more** is a transfer from the wallet to the pool. The first one is left in
  *Unsettled transfers*: settle it with **Assign → A staked position…**, and the position takes the
  address the transfer went to (the pool's own account), so every later bond and withdrawal settles by
  itself.
* **Rewards** are never added by themselves: they wait in the pool until they are claimed. Each payout
  is recorded as a **Staking reward** on its date — a claim of yours, the one made automatically when
  you bond more or unbond, or a payout someone else triggered on your behalf (the chain allows that
  unless you set your claim permission to *Permissioned*). Compounding is such a payout bonded at
  once: a Staking reward and a transfer into the position.
* **Unbonding** moves nothing yet, so it is an *Action* of type *Position command*, as is a change of
  the claim permission; **withdrawing** once the unbonding has passed is a transfer back to the wallet.

Rewards the pool owes you but has not paid are listed as a reward waiting to be claimed (see below),
from the *Polkadot nomination pool*. Before importing a block the fetch checks that the wallet's DOT on
the chain changed by exactly what it found there, and stops otherwise — so a transfer arriving from
another chain, which the history service used does not list, cannot be missed silently. Asset Hub
tokens, swaps and direct nomination are not read yet; a transaction with them stops the fetch.

### Positions a protocol's contract holds for you

Some protocols hand nothing back that you could hold: the coins sit in the protocol's contract, and
your position is only a figure it keeps for your wallet. JAL treats all of them alike, as staking:

* a **deposit** is fetched as a transfer out of the wallet, marked `[custody]` and the protocol's
  name. The first one waits in *Unsettled transfers*: settle it once with **Assign → A staked
  position…**, creating the position on the chain it happened on, at the address the coins went to.
  Every later deposit, claim and withdrawal then finds that position by itself;
* the position is listed in *Staked positions*. Where the protocol lets JAL read your balance, the
  **Accrued** column shows what it has earned and not yet paid out, once the balances are read
  (**Import → Download quotes…** with the chain ticked);
* coins coming back are your own money until everything you put in has returned; only what comes
  back **beyond** that is income;
* keep **one asset per position**: its balance is read only while the position holds a single asset;
* a transaction with such a protocol in a shape JAL does not recognise **stops the fetch** at that
  transaction, with a message saying what was wrong, rather than being recorded as an ordinary
  transfer. Nothing is lost: the fetch picks it up from there once a version of JAL that knows the
  shape is installed.

The protocols JAL knows this way, and what each adds to the rules above:

#### Aave v4 lending (Ethereum)

Aave v4 hands nothing back when you supply: the coins go to one of its **Hubs** and the position is
only a figure kept by the **Spoke** you used.

* a **supply** is a transfer marked `[custody] Aave v4 Main Spoke`; the position is created at the
  Hub, the address the transfer went to;
* **Accrued** shows the interest earned so far;
* a **withdrawal** beyond what you supplied is recorded in the wallet as an *Asset Income* of type
  **Lending interest**. So a partial withdrawal shows no income; the interest appears with the
  withdrawal that takes out the last of what you put in, and with any after it.

Currently the *Main Spoke* of the *Core Hub* on Ethereum is known. A supply made through another
Spoke stops the fetch, saying *Aave v4 Core Hub reached through an unregistered contract*.

#### Jupiter DAO staking (Solana)

Staking JUP on [vote.jup.ag](https://vote.jup.ag/) locks it in an **escrow** account that belongs to
your wallet; there is one escrow per wallet. What the fetch records:

* **Staking** is a transfer of JUP from the wallet to the escrow. The SOL spent on creating the escrow
  is part of that transfer's fee, together with the gas. Settle the first stake as described above,
  on **Solana**; the position takes the escrow's address.
* **Claiming Active Staking Rewards** stakes the reward at once, so it never reaches the wallet. It is
  recorded as a **Staking reward** of the wallet and a transfer of the same amount into the position.
* **Unstaking**, cancelling it, starting a partial unstake and voting move nothing, so they are an
  *Action* of type *Position command*. SOL spent on a partial-unstake account is a *Token account
  rent*, and it comes back as *Token account rent returned*.
* **Withdrawing** after the cooldown is a transfer back to the wallet; the SOL of the closed escrow comes
  back as *Token account rent returned*.

*Staked positions* shows the JUP the escrow holds, partial unstakes not yet withdrawn included. JUP
staking does not grow by itself, so the accrued amount stays at zero; the rewards are listed as
waiting to be claimed (see below), from *Jupiter Active Staking Rewards*, while a quarterly round is
open for claims. A Jupiter staking transaction moving anything else, or JUP into another escrow, stops
the fetch.

#### Jupiter limit orders (Solana)

A limit order placed on [jup.ag](https://jup.ag/) moves the token you sell into a **vault**, an address
that Jupiter keeps for your wallet alone; all your orders share it. What the fetch records:

* **Placing an order** is a transfer from the wallet to the vault, plus a *Token account rent*. The first
  order creates the position by itself, named *Jupiter orders* with the wallet's name in brackets. You may rename it, but leave its
  protocol as *Jupiter orders*: that is what makes the fetch read the vault's own history as well.
* **A fill**, whole or partial, is one **Swap**: the sold token leaves the position and the bought one
  arrives in the wallet. When a take-profit or stop-loss is attached, the bought token stays in the
  position until that order sells it.
* **A cancelled or expired order** is a transfer back to the wallet.

Only the movements of coins are on the chain; the state of an order is kept by Jupiter. An order that
Jupiter shows as failed, with the coins still in the vault, leaves no record of its own, and triggering
it again moves nothing.

If the position cannot be created — an account of that name already exists, or the coins went to several
addresses — the transfer waits in *Unsettled transfers*. Settle it as described above, on **Solana**, with
the vault's address and the protocol *Jupiter orders*. Each wallet has its own vault, so don't assign it to
the position of another wallet. A fill that is met before the vault has a position stops the fetch and
names the address. Some tokens
charge a fee of their own on every transfer; that fee is not recorded, only reported in the log, so
the position keeps a remainder that has to be corrected by hand.

#### stake.link LINK staking (Ethereum)

Staking LINK on [stake.link](https://stake.link/) puts it in a **queue**, the *PriorityPool*, until
Chainlink's staking pool has room for it. Staked LINK becomes **stLINK**, a rebasing token whose
quantity grows with the yield. What the fetch records:

* **Depositing**: LINK the pool stakes at once comes back as stLINK in the same transaction, a
  *Wrapping* of LINK into stLINK. LINK left in the queue is a transfer into the position, marked
  `[custody] stake.link PriorityPool`; the position is created at the pool's address, on
  **Ethereum**.
* When queued LINK gets staked, its stLINK **waits in the pool** until you claim it. **Claiming**
  brings that LINK back from the position and wraps it into stLINK at once; the stLINK paid above it,
  the yield it earned while waiting, is a **Staking reward**.
* Taking LINK out of the queue before it is staked is a transfer back from the position.

stake.link does not keep the waiting stLINK on chain: it publishes a list on IPFS and only the
list's fingerprint on chain. JAL reads the list, checks it against that fingerprint, and shows the
position as the LINK still queued plus the waiting stLINK with its yield, valued in LINK. When the
list cannot be read or does not match, the balance is not read and the log says so.

The claimed stLINK in the wallet is a [wrapped position](#wrapped-positions) like any other liquid
staking coin. A deposit that returns more stLINK than it took LINK, or a claim that disagrees with the
pool's own record of it, stops the fetch.

#### Lido withdrawals (Ethereum)

Unstaking stETH at [Lido](https://stake.lido.fi/) takes two transactions, days apart:

* The **withdrawal request** is a transfer of the stETH into a position of its own, named after the
  wallet with *: Lido withdrawals* added. When it takes out more stETH than the books hold, the yield
  accrued by then is recorded as a **Staking reward**.
* The **claim** brings the stETH back from that position and wraps it into the ETH paid out.

Fetch the request before the claim: a claim whose request JAL never saw stops the fetch, and so does
one that disagrees with Lido's own record of it.

#### BENQI unstaking (Avalanche)

Unstaking sAVAX at [BENQI](https://staking.benqi.fi/) works the same way. BENQI fixes the amount of AVAX
when you ask for it and pays it once the waiting period is over:

* The **unlock request** is a transfer of the sAVAX into a position of its own, named after the wallet
  with *: BENQI unlocks* added.
* The **redeem** brings the sAVAX back from that position and wraps it into the AVAX paid out. Several
  requests can be redeemed at once.

Keep some AVAX in the wallet: both transactions need it for gas. A redeem whose request JAL never saw, or
one that disagrees with BENQI's own record of it, stops the fetch.

### Wrapped positions

A receipt token held in the wallet itself — an aToken, a vault share, a liquid-staking coin — is a
position too, and the same report lists it: one row per wallet and receipt token whose asset carries
the **protocol** attribute. *Staked since* is the date of the oldest lot still held, and *Accrued* is
filled only for a rebasing token (one whose quantity grows); a share token grows in price instead, and
that is already in its *Value*. These positions **stay in the Asset Portfolio** as well, which is
where their cost and unrealised profit are shown.

Staking AVAX with **BENQI** on Avalanche is fetched as a wrapping of AVAX into **sAVAX**, a share
token. [Unstaking](#benqi-unstaking-avalanche) is read too.

A position is named when it is created, from whatever the import recognised, and that guess is
usually worth correcting: right-click the row and choose **Rename position…** to give it a name of
your own and a picture.

### Rewards waiting to be claimed

Some rewards are not paid into the wallet at all until you claim them — a
[Merkl](https://merkl.xyz/) campaign, the rewards of Aave's Safety Module, the reward account of a
Cardano wallet, what a Polkadot nomination pool owes you, Jupiter's Active Staking Rewards, or Jito's
MEV rewards on staked SOL. They are earned money that has not arrived, so JAL lists them in the same
report, one row per wallet, asset and distributor, with the amount in the **Accrued** column and no
position behind it.

A reward is listed and valued in the token you will actually receive. Some Merkl campaigns pay in a
"(wrapped)" token that turns into an ordinary one when claimed,  JAL shows such a reward as that 
ordinary token. Its price is downloaded with the other quotes even if the wallet has never held any 
of it.

They are read from the chain together with the balances, by **Import → Download quotes…** with the
chains ticked. Right-click such a row for **Show claim history** — how the owed amount has grown
since JAL started watching it. Nothing is booked: when you finally claim, the coins arrive in the
wallet and are recorded as the income they are, with the claim's gas as its fee.

## Crypto prices

Crypto prices come from DeFiLlama and need no key. They are downloaded with everything else through
**Import → Download quotes…**; tick the chains and *Crypto exchange* among the sources.

DeFiLlama quotes in US dollars, so a crypto listing is kept in dollars whatever the currency of the
account that holds it, and a coin on several chains has one price series. A ledger needs the US
dollar among its currencies to import crypto at all.

A coin that lives on no chain JAL supports (or that you hold on an exchange) is priced through its
**CoinGecko id**, which you put in the asset's attributes — see [chapter 6](06-investments.md).

## Income types you will meet

Blockchain imports create *Asset Income* operations of kinds an ordinary investor never sees:

| Type | What it is |
|---|---|
| **Staking reward** | Coins earned by staking |
| **Reward** | Coins received for something else — a referral, a rebate, a bonus |
| **Dust attack** | An unsolicited crumb, recorded so the balance still matches the chain |
| **Rebase adjustment** | Quantity a rebasing token gained with no transaction behind it |
| **Token account rent returned** | Solana's token-account deposit coming back (the deposit itself is an *Action*) |
| **Lending interest** | Interest a lending position paid out in its own token |

Each of them opens a lot of its own at **zero cost**, dated the day it arrived: nothing was paid for
the coins, so their whole value is a gain when they are sold, and they never change the cost of what
you bought. What a receipt was worth when it arrived is still known from the prices.

You will rarely create these by hand; the fetchers do it. Gas is no longer a type of its own: it is
the fee of whatever it paid for, or the cost of an [Action](#action--a-transaction-that-moved-nothing).

---

[← Term deposits](07-deposits.md) | [Contents](README.md) | [Next: Importing and exporting →](09-importing.md)
