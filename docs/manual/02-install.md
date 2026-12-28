[← What JAL is](01-what-is-jal.md) | [Contents](README.md) | [Next: Your first half hour →](03-first-steps.md)

# 2. Installing and starting JAL

JAL runs on Windows, macOS and Linux. It is a Python program, so Python has to be on your computer
first — that is the only preparation.

## Step 1 — Python

You need **Python 3.12 or newer**.

* **Windows**: download the installer from [python.org](https://www.python.org/) and run it. On the
  first page of the installer tick **“Add Python to PATH”**, and leave the *pip* option switched on.
  Restart the computer afterwards so the change takes effect.
* **macOS**: `brew install python3`, or the installer from python.org.
* **Linux**: Python is almost certainly installed already. If not, install the `python3` and
  `python3-pip` packages of your distribution.

To check, open a terminal (*Command Prompt* or *PowerShell* on Windows) and type:

```
python --version
```

If it answers with a version of 3.12 or higher, you are ready. (On some systems the command is
`python3` instead of `python`; use whichever answers.)

## Step 2 — JAL

In the same terminal:

```
pip install jal
```

That downloads JAL and everything it needs. It takes a minute or two.

> **This is a terminal command, not something to type inside Python.** If you see a prompt of three
> angle brackets `>>>`, you are inside the Python shell — type `exit()` first.

## Step 3 — start it

```
jal
```

The main window opens. If your system cannot find the `jal` command, use the longer form, which
always works:

```
python -m jal.jal
```

You may want a desktop shortcut to that command — JAL does not create one for you.

### Starting from the source code instead

If you would rather run the development version:

```
git clone https://github.com/titov-vv/jal.git
cd jal
pip install -r requirements.txt
python run.py
```

## What happens the first time

JAL shows the folder where it will keep your ledger:

* **Create** — make a new ledger there.
* **Another folder...** — choose where to keep it. If you already have a ledger, choose its folder and
  JAL opens it.
* **Exit** — close JAL without creating anything.

JAL then asks where you live and in which currency to show your totals, see
[the next chapter](03-first-steps.md#step-1--tell-jal-where-you-live), and opens its main window. There are
no accounts and no operations yet, so the place of the list of operations is taken by the first steps:

![JAL on the very first start](img/first_run_main_window.png)

[The next chapter](03-first-steps.md) fills it in.

## Where your data is kept

Everything is in one file named `jal.sqlite`. You choose its folder at the first start. JAL proposes
`~/.local/share/jal` on Linux, `AppData\Local\jal` in your user folder on Windows and
`~/Library/Application Support/jal` on macOS.

If your ledger was created by an earlier version, it stays inside the installed program and JAL goes on
using it there. That folder may disappear when Python or the environment is replaced, so it's better to
move the file, see below. When JAL runs from the source code, the ledger is in its `jal` folder.

**To see its exact location, open *Help → About JAL*:**

![The About window shows where the database file is](img/dlg_about.png)

Write that path down. It is the file you back up, and the file you copy when you move to a new
computer.

### Putting the file somewhere else

If you choose another folder at the first start, JAL writes it to a small text file, `jal.ini`. To change it
later, edit that file or create it. It is in your operating system's configuration folder —
`AppData\Local\jal\JAL` in your user folder on Windows, `~/.config` on most Linux systems,
`~/Library/Preferences` on macOS — and contains:

```ini
[main]
database_path=/home/anna/Documents/jal
```

Use the folder, not the file name: JAL will look for `jal.sqlite` inside it. Move your existing
`jal.sqlite` there before restarting, or JAL will offer to create a new, empty one. The file applies to
every JAL you start as the same user.

> **One writer at a time.** Do not let two computers write to the same synced file at once, and let
> the sync finish before opening JAL on the other machine.

While JAL runs, a small file `jal.sqlite.lock` lies beside the ledger, and a second JAL refuses to open the
same ledger. If the folder is synced, JAL also notices that the ledger is open on another computer and asks
before it goes on. That works only if the sync has already brought the file, so don't rely on it alone.

## Upgrading

```
pip install jal -U
```

Your data file is not touched by an upgrade. If the new version needs a newer internal format, JAL
converts your database when it next starts and tells you so. It may then offer to rebuild its
ledger — say yes.

Before converting, JAL saves a copy of the database in the `backup` folder beside it. The name tells
the format it has: `jal_v92.sqlite`. To go back, close JAL, install the previous version and put
the copy in place of `jal.sqlite`.

> **Back up before a big upgrade.** *Ledger → Backup…* takes ten seconds; see
> [chapter 12](12-settings-and-maintenance.md).

## Removing JAL

```
pip uninstall jal
```

This removes the program. Your `jal.sqlite` stays in its folder — delete it by hand if you really want
the data gone. A ledger inside the installed program may be lost with it, so move it or make a backup first.

---

[← What JAL is](01-what-is-jal.md) | [Contents](README.md) | [Next: Your first half hour →](03-first-steps.md)
