# JAL to Beancount

Converts the CSV files that JAL exports into one [Beancount](https://beancount.github.io/) ledger, a plain text
file for `bean-check`, Fava and other programs that read this format. It isn't part of the application and isn't
packaged with it.

1. In JAL choose *Export → CSV files…*, the accounts, the period and a folder.
2. Run the script on that folder:

```bash
python3 jal2beancount.py ~/export                    # → ~/export/jal.beancount
python3 jal2beancount.py ~/export -o ~/my.beancount  # another file
```

3. Check the result, if you have Beancount installed: `bean-check ~/export/jal.beancount`

The script needs only Python 3.12 or later. It works on local files and sends nothing anywhere. Each run writes the
whole ledger anew: don't edit the result, `include` it into a ledger of your own instead. A file that the script
didn't make is never replaced.

## What becomes what

| JAL | Beancount |
|---|---|
| Account | `Assets:<type>:<name>`, a debt is a negative balance |
| Category of income or spending | `Income:<category>`, `Expenses:<category>` |
| Asset | a commodity named by its symbol, with the full name and ISIN as metadata |
| Lot | a lot with its cost, the date it was acquired and a label, `{100 USD, 2025-01-02, "lot-1"}` |
| Peer, note | payee, narration |
| Tag | `tag` metadata of the posting |
| Operation id, type, time, number | `jal-id`, `operation`, `subtype`, `time`, `number` metadata |
| Balance at the start of the period | "Opening balance" transactions against `Equity:Opening-Balances` |
| Balance at the end of the period | `balance` assertions, so `bean-check` reports any difference from JAL |

- **Names.** Beancount allows only letters, digits and dashes in accounts, and only capital Latin letters, digits and
  `'._-` in commodities. Other characters become dashes. When several accounts or assets would get the same name, the
  id from JAL is added to it. An asset without a single suitable character is called `ASSET-<id>`. The original names
  are kept as metadata.
- **Sales.** Every sale names its lots, so the result is the one JAL calculated and doesn't depend on the booking
  method of Beancount. The profit is a posting to the category JAL uses for it.
- **Splits, spin-offs and other changes of cost** take the lot out and put it back with the new quantity and cost.
- **Transfers.** Each side is a posting against `Equity:Transit`, at cost for an asset. The account isn't empty when
  the other side is outside of the export, hasn't arrived yet, or is in another currency.
- **Rounding.** JAL rounds amounts to the precision of the account. A difference with the cost of lots goes to
  `Equity:Rounding` when Beancount wouldn't accept it, and the script prints the totals. A difference of more than 1
  in one operation is reported as a warning: please check such an operation in JAL.
- **Several operations in one transaction.** This happens when operations of the same second paid fees with coins that
  they received from each other. `jal-id` lists all of them then.

## What is missing

- Prices: the CSV files have none, so programs show assets at cost.
- Import back into JAL.
- Beancount 2 wasn't tried, the result was checked with version 3.2.
