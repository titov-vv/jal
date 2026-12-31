[← Tax reports](11-taxes.md) | [Contents](README.md) | [Next: When something looks wrong →](13-troubleshooting.md)

# 12. Settings and maintenance

## Preferences

![The Settings menu](img/menu_settings.png)

**Settings → Preferences** — a small dialog with six pages:

![Preferences](img/dlg_preferences.png)

### Interface

| Setting | What it does |
|---|---|
| **Date format** | How every date in the program is written: EU `dd/mm/yyyy`, EU short, US `mm/dd/yyyy`, US short, or ISO `yyyy-mm-dd`. |
| **Table row padding** | How much air each table row keeps around its text: *None (densest)*, *Normal*, *Roomy*. Rows always follow the font size; this is what is added on top. |
| **Align rows by icons** | Keep the space of an icon on rows that have none, so names line up. Switch it off to give that space back to the text. |

### Blockchain

API keys for the blockchain explorers, the dust thresholds — explained in
[chapter 8](08-crypto.md#api-keys) — and the *BTC address gap limit*, see
[chapter 8](08-crypto.md#two-kinds-of-crypto-account).

### Currencies

![The Currencies page](img/dlg_preferences_currencies.png)

The world's currencies, those of your ledger on top. Tick the ones you need, untick the ones you don't;
the field above the list searches by code and by name.

- **Rates from** names the banks JAL can download the rate from: the European Central Bank (ECB) and the
  Central Bank of Russia (CBR). A currency with *no rates* counts as zero in totals of another currency.
- **Used by** says what needs the currency. Such a currency can't be unticked. EUR and USD always stay:
  the ECB rates are kept in one and crypto prices in the other. RUB stays while you have a currency that
  only the CBR has a rate of.
- Removing a currency removes its downloaded rates as well. Tick it again and download quotes to get them back.

### Import

![The Import page](img/dlg_preferences_import.png)

*Statements in the menu* and *Blockchains in the menu* say what **Import → Statement** and
**Import → Blockchain** list. All are ticked at first; untick those you don't use to make the menus
shorter. Nothing else changes: what you have imported stays, and a tick brings the item back.

*Phone receipt inbox folder* is the folder where receipts wait to be imported, those of the phone app and the files
you add from this computer; an imported one is moved into its `done` subfolder. The button beside the field picks
the folder. It is needed only for [shop receipts](09-importing.md#shop-receipts-experimental), which can't be
received or added without it.

*Read receipt scans a second time* — JAL reads the text of a scan too, not only the phone, see
[Receipts that are files on the computer](09-importing.md#receipts-that-are-files-on-the-computer). It has
an effect only with the packages `rapidocr` and `onnxruntime` installed.

### Backup

*Folder for automatic backups* — where JAL saves a backup when you close it, see [Backups](#backups).
Press the button beside the field to pick it, or type the path. Empty means the `backup` folder beside
the database. A picked folder on the same disk as the database is written as a relative path. Such a path, like `../backups`, is counted
from the folder of the database, so it works on Linux, Windows and macOS alike.

### Optional packages

Some features need Python packages that aren't installed with JAL, as most people don't need them. The page
lists each with what it is for and whether it is installed. For a missing one it gives the command that
installs it into the Python that JAL runs in: copy the command, run it in a terminal and start JAL again.

| Package | What it is for |
|---|---|
| `pypdf` | PDF receipts, and quotes that are published as a PDF file |
| `pyzbar` | QR codes of PDF receipts, and codes that the phone has missed; on Linux and macOS it also needs the *zbar* library of the system |
| `rapidocr`, `onnxruntime` | The text of receipt images, and the second reading of receipt scans |
| `asyncssh`, `segno` | [Receipts that the phone app sends](09-importing.md#receipts-from-the-phone) straight to JAL |

Changes take effect when you press **OK**; **Cancel** discards them.

## Language

**Settings → Language** switches between English and Russian.

JAL asks whether to translate the names of the built-in categories and peers as well — answer *yes*
unless you have renamed them yourself. It then has to restart, and closes itself; start it again to
see the new language.

## Backups

![The Ledger menu](img/menu_ledger.png)

Your entire ledger is one file. Losing it means typing everything again, so keep copies.

**JAL makes a backup by itself** when you close it after a change. This takes about a second. The file
is `jal_auto_<date>.tgz`, one per day: closing JAL again the same day replaces it. JAL keeps the last
backup of each of the latest 7 days, 12 months and 5 years, and deletes the other `jal_auto_` files.
If a backup can't be saved, JAL says why and offers to choose another folder, which it then keeps using.
Answer *No* to close without a backup; the next time you close JAL, it tries again.

The backups go to the `backup` folder beside your database. That doesn't help if the disk fails, so
choose a folder on another disk in **Settings → Preferences → Backup**. JAL doesn't create that folder:
if it is missing, for example because the disk isn't connected, you are asked to choose another one. If you open the same ledger on
different systems, prefer a relative path: with a Windows path on Linux or macOS, or the other way
round, JAL uses the `backup` folder beside the database instead. Backups contain your API keys too, so
think twice before choosing a folder that is shared or synced to a cloud.

JAL encrypts neither the database nor the backups: whoever can read the files sees everything in them, as
with the profile folder of a web browser. If other people can reach your computer or the backup disk, keep
both on an encrypted disk or in an encrypted folder.

Give every database a folder of its own, as the file names are the same. JAL notes in
`jal_auto_owner.txt` which database a folder belongs to, and asks before it saves another one there,
for example a copy you made for tests. Answer *Yes* only if you moved your database. Two computers that
keep separate ledgers in identical folders look the same to JAL: don't let them share a backup folder.

**Ledger → Backup…** asks where to save and writes a compressed `.tgz` archive containing the
database and a label with the date. It takes a second or two.

**Ledger → Restore…** reads such an archive back, replacing your current database. JAL checks that
the file really is a JAL backup before touching anything, and closes itself afterwards — restart it
to work with the restored data.

> **Restoring overwrites everything you have now.** JAL first saves the current state as
> `jal_before_restore_<date>_<time>.sqlite` in the `backup` folder beside your database. If you
> restored the wrong archive, close JAL and put that copy in place of `jal.sqlite`.

The `backup` folder beside the database also gets a copy before JAL converts the database to a newer format. The last three copies
of each kind are kept. They are on the same disk as the ledger, so they do not replace your own backups.

Copying `jal.sqlite` while JAL is closed is just as good a backup. What matters is that copies exist,
somewhere other than the computer JAL runs on, and recently.

A reasonable habit: make a backup by hand before an upgrade or a big import.

## Re-building the ledger

The balances and reports are read from a ledger JAL maintains as you work. Occasionally it has to be
recomputed from scratch — after an upgrade that changes how something is booked, or if a figure looks
impossible.

**Ledger → Re-build ledger…**:

![The rebuild dialog](img/dlg_rebuild.png)

* **Full, from scratch** — recompute everything. Safe; on a large database it can take a while.
* **Since Last actual** — from where JAL stopped last time. This is the default and is what happens
  automatically after every edit.
* **Since Date** — from a date you choose. Use it when you know when the trouble starts.

JAL remembers which of the three you chose last and offers it again next time.

Rebuilding never changes your operations: it only recomputes what is derived from them. If a figure
is still wrong afterwards, the operations themselves are wrong.

## Deleting everything

**Ledger → Delete all data…** wipes the database and starts over. JAL asks for confirmation, then
marks the database for deletion and closes; the empty one is created the next time you start.

There is no undo. Make a backup first, even if you are sure.

The copies in the `backup` folder and the automatic backups are not deleted; remove them by hand if you want the data gone.

## Where JAL keeps things

| What | Where |
|---|---|
| Accounts, operations, prices, settings, window layout | `jal.sqlite` — one file |
| Which folder that file is in | shown in **Help → About JAL** |
| An override for that folder | `jal.ini` in your OS configuration folder ([chapter 2](02-install.md#putting-the-file-somewhere-else)) |

Column widths, window sizes, the last folder you saved a report to — all of it lives in the database
too, so a restored backup comes back looking exactly as it did.

## Upgrading JAL

`pip install jal -U`, as in [chapter 2](02-install.md#upgrading). If the new version needs a newer
database format, JAL converts yours at the next start and may offer to rebuild the ledger — accept.

Back up first. It costs ten seconds.

---

[← Tax reports](11-taxes.md) | [Contents](README.md) | [Next: When something looks wrong →](13-troubleshooting.md)
