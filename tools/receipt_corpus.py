#!/usr/bin/env python3
r"""Measure how well JAL reads the receipts of an inbox, against what was booked for them.

Reads every file of the inbox folder and its subfolders the way the receipt window does and compares
the lines with those of the ledger operation that has the same document number:

    python3 tools/receipt_corpus.py jal.sqlite /srv/receipts/inbox results/ [--against old/results.json]

- a document is PROVEN when its lines add up to the signed total;
- an amount is right when the operation has a line of the same amount;
- a category is right when it is the booked one: recalled from the shop's receipts before this one, or
  guessed by the ledger's notes from before it;
- a line to touch is one with a wrong amount, or with a wrong category or none.

A document stored in several files counts once, by its best file. --against lists what became better or
worse since an earlier run. The database is copied first and neither it nor the inbox is changed. The
results are personal data: keep them out of the repository.
"""
import argparse
import json
import logging
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from difflib import SequenceMatcher
from multiprocessing import get_context

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WORKERS = 4


def copy_database(source: str, folder: str):
    path = os.path.join(folder, "jal.sqlite")
    if os.path.exists(path):
        os.remove(path)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as original, sqlite3.connect(path) as copy:
        original.backup(copy)


# Runs once in every process that reads the database
def open_database(folder: str):
    global app
    from PySide6.QtWidgets import QApplication
    from jal.db.db import JalDB, JalDBError
    app = QApplication([])
    logging.disable(logging.CRITICAL)
    JalDB.db_folder = folder
    error = JalDB().init_db()
    if error.code != JalDBError.NoError:
        raise RuntimeError(f"The database can't be opened: {error}")


# The operation of a document: {'peer', 'peer_id', 'timestamp', 'lines': [(amount, note, category_id)]}, None without it
def booked(number: str):
    from jal.db.db import JalDB
    query = JalDB._exec("SELECT a.timestamp, a.peer_id, p.name, d.amount, d.note, d.category_id FROM actions a "
                        "JOIN action_details d ON d.pid=a.oid LEFT JOIN agents p ON p.id=a.peer_id "
                        "WHERE a.number=:number ORDER BY d.id", [(":number", number)])
    operation = None
    while query.next():
        timestamp, peer_id, peer, amount, note, category = JalDB._read_record(query)
        operation = operation or {'peer': peer, 'peer_id': peer_id, 'timestamp': timestamp, 'lines': []}
        operation['lines'].append((Decimal(amount), note or '', category))
    return operation


# Codes of a scan that came without one, kept in 'cache' as the search takes seconds
def find_codes(receipt, cache: dict) -> list:
    from jal.data_import.receipt_codes import image_codes
    from jal.data_import.receipt_inbox import ReceiptCode
    if receipt.name not in cache:
        cache[receipt.name] = image_codes(receipt.page_images())
    return [ReceiptCode("QR_CODE", raw, page) for page, raw in cache[receipt.name]]


def read_file(path: str, cache: dict) -> dict:
    from jal.data_import.receipt import Verdict
    from jal.data_import.receipt_inbox import JalrFile, Route, route
    from jal.data_import.receipt_reader import read_receipt
    receipt = JalrFile.open(path)
    if receipt is None:
        return {'file': os.path.basename(path), 'state': 'unreadable'}
    receipt_route = route(receipt)
    without_code = receipt_route.kind == Route.UNVERIFIED or receipt_route.reason in (Route.NO_CODE, Route.UNKNOWN_CODE)
    if without_code and receipt.codes_to_search:
        receipt.codes.extend(find_codes(receipt, cache))     # in memory only
        receipt_route = route(receipt)
    result = {'file': receipt.name, 'kind': receipt.source, 'route': receipt_route.kind, 'state': receipt_route.reason,
              'number': receipt_route.at_qr.number if receipt_route.at_qr else ''}
    try:
        content = read_receipt(receipt, receipt_route)
    except (OSError, ValueError) as e:
        return dict(result, state=f"failed: {e}")
    if content is None:
        return dict(result, state=result['state'] or receipt_route.kind)
    result['number'] = content.number() or result['number']
    result['total'] = str(content.total())
    if receipt_route.kind == Route.PT_QR:
        result['without_code'] = hidden_code_result(receipt, receipt_route.at_qr)
    result['state'] = {Verdict.RECONCILED: 'proven', Verdict.PRINTED: 'proven by print',
                       Verdict.NO_CODE: 'no code', Verdict.SLIP: 'slip', Verdict.CASH: 'cash slip'}.get(content.verdict(), 'check')
    result['lines'] = [(x['name'], str(x['amount']), x.get('category', 0)) for x in content.slip_lines()]
    return dict(result, **compare(result)) if (result['number']) else result


# What the scan alone says when its fiscal code is hidden: 'right' if the printed figures prove the signed total,
# 'wrong' if they prove another one, '' if they prove nothing
def hidden_code_result(receipt, at_qr) -> str:
    from jal.data_import.receipt_reader import read_scan
    paper = read_scan(receipt, None)
    if paper is None or not paper.proven:
        return ''
    return 'right' if paper.total == at_qr.total else 'wrong'


# What the lines of a receipt have in common with its operation; pairs are made by amount, then by the closest name
def compare(result: dict) -> dict:
    from jal.db.receipt_memory import JalLedgerHistory, item_key
    operation = booked(result['number'])
    if operation is None:
        return {}
    history = JalLedgerHistory(before=operation['timestamp'])
    left, pairs = list(operation['lines']), []
    for name, amount, category in result['lines']:
        same = [x for x in left if x[0] == Decimal(amount)]
        if same:
            best = max(same, key=lambda x: SequenceMatcher(None, item_key(name), item_key(x[1])).ratio())
            left.remove(best)
            pairs.append((name, best, category))
    return {'peer': operation['peer'], 'peer_id': operation['peer_id'], 'timestamp': operation['timestamp'],
            'booked': len(operation['lines']), 'amounts': len(pairs),
            'wrong_amounts': max(len(left), len(result['lines']) - len(pairs)),
            'pairs': [(name, line[1], line[2], category, category or history.category(name))
                      for name, line, category in pairs],
            'unmatched': [[str(x[0]), x[1]] for x in left]}


# Goes through the booked documents as they were bought, with nothing remembered at first: what the shop's earlier
# receipts tell of a line comes first, then the guess by the ledger
def recall(docs: list):
    from jal.db.db import JalDB
    from jal.db.receipt_memory import JalReceiptMemory, item_key
    JalDB._exec("DELETE FROM receipt_items")
    for doc in sorted((x for x in docs if 'pairs' in x), key=lambda x: x['timestamp']):
        memory = JalReceiptMemory(doc['peer_id'])
        doc.update(names=0, categories=0, wrong_categories=0)
        for name, note, category, given, guess in doc['pairs']:
            item, _ = memory.find(name) if not given else (None, '')
            if item is not None:
                guess = item['category_id']
            shown = item['name'] or name if item is not None else name
            doc['names'] += item_key(shown) == item_key(note)
            doc['categories'] += guess == category
            doc['wrong_categories'] += guess != 0 and guess != category
        for name, note, category, _, _ in doc['pairs']:
            memory.remember(name, '' if item_key(note) == item_key(name) else note, category, None)
        doc['touch'] = doc['wrong_amounts'] + doc['amounts'] - doc['categories']


def read_files(paths: list, cache: dict) -> tuple:
    return [read_file(x, cache) for x in paths], cache


def rank(result: dict) -> tuple:
    return result['state'] == 'proven', result.get('amounts', 0), -result.get('wrong_amounts', 0)


# One result per document: files without a document number are all different ones
def documents(results: list) -> dict:
    best = {}
    for x in results:
        key = x.get('number') or x['file']
        if key not in best or rank(x) > rank(best[key]):
            best[key] = x
    return best


def report(docs: dict, results: list) -> str:
    text = []
    for kind in ('camera', 'image', 'pdf'):
        group = [x for x in docs.values() if x.get('kind') == kind]
        if not group:
            continue
        states = Counter(x['state'].split(':')[0] for x in group)
        text.append(f"{kind}: {len(group)} documents: " + ", ".join(f"{n} {state}" for state, n in states.most_common()))
        text.append(summary("  in the ledger", [x for x in group if 'booked' in x]))
    hidden = [x for x in results if 'without_code' in x]
    right, wrong = ([x for x in hidden if x['without_code'] == y] for y in ('right', 'wrong'))
    text.append(f"with the code hidden: {len(right)} of {len(hidden)} scans proven by print, {len(wrong)} proven WRONG")
    text += [f"  {x['file']}" for x in wrong]
    shops = defaultdict(list)
    for x in docs.values():
        if 'booked' in x:
            shops[(x['kind'], x['peer'])].append(x)
    text.append("")
    for (kind, peer), group in sorted(shops.items(), key=lambda x: -sum(d['touch'] for d in x[1])):
        text.append(summary(f"{kind} {peer}", group))
    return "\n".join(text)


def summary(title: str, group: list) -> str:
    total = {x: sum(d[x] for d in group) for x in ('booked', 'amounts', 'names', 'categories', 'wrong_categories', 'touch')}
    return f"{title}: {sum(d['state'] == 'proven' for d in group)} of {len(group)} proven, " \
           f"{sum(d['touch'] == 0 for d in group)} need no touch; {total['booked']} lines: {total['amounts']} amounts, " \
           f"{total['names']} names, {total['categories']} categories right, {total['wrong_categories']} wrong; " \
           f"{total['touch']} to touch"


def changes(old: dict, new: dict) -> str:
    text = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before is None or after is None:
            text.append(f"{'new' if before is None else 'GONE'}: {(after or before)['file']}")
            continue
        states = [(x['state'], x.get('amounts', 0), x.get('wrong_amounts', 0), x.get('touch', 0)) for x in (before, after)]
        if states[0] != states[1]:
            worse = rank(after) < rank(before)
            text.append(f"{'WORSE' if worse else 'better'}: {after['file']} {after.get('peer', '')}: "
                        + " -> ".join(f"{state}, {amounts} amounts, {touch} to touch" for state, amounts, _, touch in states))
    return "\n".join(text) or "nothing changed"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database")
    parser.add_argument("inbox")
    parser.add_argument("results", help="folder to write results.json and report.txt to")
    parser.add_argument("--against", help="results.json of an earlier run")
    args = parser.parse_args()
    old = json.load(open(args.against, encoding='utf-8')) if args.against else None
    os.makedirs(args.results, exist_ok=True)
    copy_database(args.database, args.results)
    codes = os.path.join(args.results, "codes.json")
    cache = json.load(open(codes, encoding='utf-8')) if os.path.exists(codes) else {}
    paths = sorted((os.path.join(folder, x) for folder, _, names in os.walk(args.inbox) for x in names
                    if x.endswith('.jalr')), key=os.path.basename)
    paths = list({os.path.basename(x): x for x in paths}.values())     # a file kept in two folders is read once
    results = []
    with ProcessPoolExecutor(WORKERS, get_context('spawn'), open_database, (args.results,)) as pool:
        for part, found in pool.map(read_files, [paths[i::WORKERS] for i in range(WORKERS)], [cache] * WORKERS):
            results += part
            cache.update(found)
    docs = documents(sorted(results, key=lambda x: x['file']))
    open_database(args.results)
    recall(list(docs.values()))
    with open(codes, 'w', encoding='utf-8') as file:
        json.dump(cache, file, indent=1)
    with open(os.path.join(args.results, "results.json"), 'w', encoding='utf-8') as file:
        json.dump(docs, file, ensure_ascii=False, indent=1)
    text = f"{len(results)} files, {len(docs)} documents\n" + report(docs, results)
    if old is not None:
        text += "\n\n" + changes(old, docs)
    with open(os.path.join(args.results, "report.txt"), 'w', encoding='utf-8') as file:
        file.write(text + "\n")
    print(text)


if __name__ == '__main__':
    main()
