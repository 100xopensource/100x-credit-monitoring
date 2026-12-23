#!/usr/bin/env python3
"""Shares of the month's receivables or revenue, read off the borrower's own detail files.

Setup records FACTS about the borrower's files, never arithmetic: where each month's
customer-level and line-level detail file sits (`borrower-config.detail_files`), which
columns hold the name, the amount, the status and the group, the label of the file's
own total row, and -- in the deal record -- which customers each end market holds. The
run works out every share from those files each month, so a share on the memo is the
month's own figure and never a percentage someone typed at onboarding.

Nothing here estimates. A month with no file, or a file that does not hold the named
columns, gives a table whose shares read "not reported by the borrower".

  python detail_shares.py check --borrower-config <borrower-config.json> \\
      --deal-context <deal-context.json> --period YYYY-MM

prints every customer of the month's detail file that no end market lists, and every
customer that two end markets list. Setup runs it before it finishes; it exits 1 while
either list is not empty.
"""

import argparse
import calendar
import json
import os
import re
import sys

# What each locator holds. `file_paths` is one pattern or a list, tried in order; the
# tokens below stand for the month being reported.
LOCATOR_KINDS = ("customers", "revenue_lines")
TOP_CUSTOMERS = 10
NOT_REPORTED = "not reported by the borrower"
NOT_ASSIGNED = "Not assigned to a segment"


def path_for(pattern, period):
    """A recorded path pattern with the month filled in.

    {YYYY-MM} -> 2026-06, {YYYY} -> 2026, {MM} -> 06, {Month} -> June, {Mon} -> Jun.
    """
    year, month = str(period).split("-")
    name = calendar.month_name[int(month)]
    out = str(pattern)
    for token, value in (("{YYYY-MM}", f"{year}-{month}"), ("{YYYY}", year),
                         ("{MM}", month), ("{Month}", name), ("{Mon}", name[:3])):
        out = out.replace(token, value)
    return out


def locate(locator, period, resolve, exists=os.path.isfile):
    """(recorded path, readable path) of the month's file, or (None, None).

    The first pattern whose file exists wins: a borrower that names its latest month
    differently from its archive months records both shapes.
    """
    paths = (locator or {}).get("file_paths") or []
    if isinstance(paths, str):
        paths = [paths]
    for pattern in paths:
        logical = path_for(pattern, period)
        try:
            real = resolve(logical)
        except (OSError, ValueError):
            continue
        if real and exists(real):
            return logical, real
    return None, None


def _norm(text):
    return " ".join(str(text or "").split()).casefold()


def column_letter(index):
    """0 -> A, 25 -> Z, 26 -> AA."""
    out, n = "", index + 1
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").strip().replace(",", "").replace("$", "")
    if re.fullmatch(r"\(?-?\d+(?:\.\d+)?\)?", s):
        neg = s.startswith("(") or s.startswith("-")
        return -float(s.strip("()-")) if neg else float(s)
    return None


def read_rows(grid, locator):
    """The detail rows of one sheet, read the way the locator says.

    `grid` is the sheet as rows of cell values, first row first. Returns
    {"rows": [{"name", "amount", "status", "group", "cells"}], "file_total",
    "total_cell", "problems"}; a sheet without the named header row gives no rows
    and says why.
    """
    want = {k: _norm(locator.get(k)) for k in
            ("name_column", "amount_column", "status_column", "group_column")
            if locator.get(k)}
    total_label = _norm(locator.get("total_row_label"))
    header, cols = None, {}
    for i, row in enumerate(grid[:40]):
        cells = [_norm(c) for c in row]
        if want.get("name_column") in cells and want.get("amount_column") in cells:
            header = i
            cols = {k: cells.index(v) for k, v in want.items() if v in cells}
            break
    if header is None:
        return {"rows": [], "file_total": None, "total_cell": None,
                "problems": [f"no row in the sheet is headed "
                             f"{locator.get('name_column')!r} and "
                             f"{locator.get('amount_column')!r}"]}
    missing = [locator.get(k) for k in want if k not in cols]
    problems = [f"the sheet has no {m!r} column" for m in missing]
    rows, file_total, total_cell = [], None, None
    amount_col = cols["amount_column"]
    for i, row in enumerate(grid[header + 1:], start=header + 2):
        def at(key):
            j = cols.get(key)
            return row[j] if j is not None and j < len(row) else None
        name = " ".join(str(at("name_column") or "").split())
        if not name:
            continue
        amount = _number(at("amount_column"))
        cell = f"{column_letter(amount_col)}{i}"
        if total_label and _norm(name) == total_label:
            file_total, total_cell = amount, cell
            continue
        if amount is None:
            problems.append(f"row {i} ({name}) has no amount")
            continue
        rows.append({"name": name, "amount": amount,
                     "status": " ".join(str(at("status_column") or "").split()) or None,
                     "group": " ".join(str(at("group_column") or "").split()) or None,
                     "cells": [cell]})
    return {"rows": rows, "file_total": file_total, "total_cell": total_cell,
            "problems": problems}


def merge_by_name(rows):
    """One entry per name: a file with one line per invoice or claim adds up to one
    line per customer. A name whose lines carry different statuses reads "Mixed"."""
    out, order = {}, []
    for r in rows:
        key = _norm(r["name"])
        if key not in out:
            out[key] = {"name": r["name"], "amount": 0.0, "statuses": [],
                        "group": r.get("group"), "cells": []}
            order.append(key)
        e = out[key]
        e["amount"] += r["amount"]
        e["cells"].extend(r["cells"])
        if r.get("status") and r["status"] not in e["statuses"]:
            e["statuses"].append(r["status"])
    merged = []
    for key in order:
        e = out[key]
        statuses = e.pop("statuses")
        e["status"] = statuses[0] if len(statuses) == 1 else ("Mixed" if statuses else None)
        merged.append(e)
    return merged


def with_shares(items):
    """Each item's share of their sum, largest first. Shares are exact; only the
    page rounds them. A sum of zero gives no shares."""
    total = sum(i["amount"] for i in items)
    if not total:
        return items, total
    out = [dict(i, share=i["amount"] / total) for i in items]
    out.sort(key=lambda i: (-i["amount"], _norm(i["name"])))
    return out, total


def is_flagged(status, ok_statuses):
    """A status outside the ones setup recorded as in good standing."""
    if not status:
        return False
    ok = {_norm(s) for s in (ok_statuses or [])}
    return bool(ok) and _norm(status) not in ok


def segment_check(names, segments):
    """Which customers no end market lists, which two list, and which a segment lists
    that the month's file does not hold.

    `segments` is the deal record's end_markets list; each entry's `customers` holds
    names as they appear in the detail file. Returns {"unassigned", "duplicates",
    "absent_from_file"}.
    """
    seen, duplicates, absent = {}, {}, {}
    in_file = {_norm(n) for n in names}
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        label = segment_name(seg)
        for c in seg.get("customers") or []:
            key = _norm(c)
            if key in seen and seen[key] != label:
                duplicates.setdefault(c, [seen[key]]).append(label)
            seen.setdefault(key, label)
            if key not in in_file:
                absent.setdefault(label, []).append(c)
    unassigned = [n for n in names if _norm(n) not in seen]
    return {"unassigned": unassigned, "duplicates": duplicates,
            "absent_from_file": absent}


def segment_name(seg):
    """An end market's own name, whichever field the record keeps it in."""
    for k in ("market", "segment", "name", "end_market"):
        if seg.get(k):
            return " ".join(str(seg[k]).split())
    return "Segment"


def segment_groups(items, segments):
    """The end-market table: each segment with its customers and its share, largest
    first, then the customers no segment lists. A customer two segments list is
    counted once, under the first."""
    by_name = {_norm(i["name"]): i for i in items}
    taken, groups = set(), []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        members = []
        for c in seg.get("customers") or []:
            key = _norm(c)
            if key in by_name and key not in taken:
                members.append(by_name[key])
                taken.add(key)
        members.sort(key=lambda i: (-i["amount"], _norm(i["name"])))
        groups.append({"segment": seg, "name": segment_name(seg), "members": members,
                       "share": sum(m.get("share") or 0.0 for m in members),
                       "amount": sum(m["amount"] for m in members)})
    groups.sort(key=lambda g: -g["amount"])
    rest = [i for i in items if _norm(i["name"]) not in taken]
    rest.sort(key=lambda i: (-i["amount"], _norm(i["name"])))
    return groups, rest


def line_groups(items):
    """Revenue lines grouped by their group column, groups and lines largest first.
    Lines with no group are returned as their own list."""
    groups, order, loose = {}, [], []
    for i in items:
        g = i.get("group")
        if not g:
            loose.append(i)
            continue
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(i)
    out = []
    for g in order:
        members = sorted(groups[g], key=lambda i: (-i["amount"], _norm(i["name"])))
        out.append({"name": g, "members": members,
                    "share": sum(m.get("share") or 0.0 for m in members),
                    "amount": sum(m["amount"] for m in members)})
    out.sort(key=lambda g: -g["amount"])
    return out, loose


def read_sheet(path, sheet, openpyxl):
    """A sheet as rows of values, or (None, why)."""
    try:
        book = openpyxl.load_workbook(path, data_only=True, read_only=True)
    except Exception as e:  # noqa: BLE001 - an unreadable file is reported, not raised
        return None, f"the file could not be opened ({type(e).__name__})"
    try:
        names = {_norm(n): n for n in book.sheetnames}
        name = names.get(_norm(sheet)) if sheet else book.sheetnames[0]
        if not name:
            return None, f"the file has no sheet named {sheet!r}"
        return [list(r) for r in book[name].iter_rows(values_only=True)], None
    finally:
        book.close()


def read_month(locator, period, resolve, openpyxl):
    """The month's detail rows for one locator, merged by name, with shares.

    Returns {"path", "sheet", "items", "total", "file_total", "total_cell",
    "problems"} or {"path": None, "why"} when there is no file to read.
    """
    if not locator:
        return {"path": None, "why": "no detail file is set up for this borrower"}
    logical, real = locate(locator, period, resolve)
    if not logical:
        return {"path": None,
                "why": "no detail file was found for the month at the place setup "
                       "recorded"}
    grid, why = read_sheet(real, locator.get("sheet"), openpyxl)
    if grid is None:
        return {"path": logical, "why": why, "items": []}
    read = read_rows(grid, locator)
    items, total = with_shares(merge_by_name(read["rows"]))
    if not items or not total:
        return {"path": logical, "items": [],
                "why": "; ".join(read["problems"]) or "the sheet holds no amounts"}
    return {"path": logical, "sheet": locator.get("sheet"), "items": items,
            "total": total, "file_total": read["file_total"],
            "total_cell": read["total_cell"], "problems": read["problems"]}


def _load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check", help="every customer of the month's file is in "
                                       "exactly one end market")
    chk.add_argument("--borrower-config", required=True)
    chk.add_argument("--deal-context", required=True)
    chk.add_argument("--period", required=True)
    args = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.abspath(os.path.join(here, "..", "..", "..", "lib")))
    import monitor_lib as ml  # noqa: E402
    cfg = _load_json(args.borrower_config)
    dc = _load_json(args.deal_context)
    locator = (cfg.get("detail_files") or {}).get("customers")
    read = read_month(locator, args.period, ml.resolve_path,
                      ml.prerequisites.openpyxl)
    if not read.get("items"):
        print(f"No customer-level detail for {args.period}: {read.get('why')}.")
        return 0
    segments = (((dc.get("static") or {}).get("business_profile") or {})
                .get("end_markets") or [])
    found = segment_check([i["name"] for i in read["items"]], segments)
    print(f"{len(read['items'])} customers in {read['path']}")
    for name in found["unassigned"]:
        print(f"  not in any end market: {name}")
    for name, segs in found["duplicates"].items():
        print(f"  in more than one end market: {name} ({', '.join(segs)})")
    for seg, names in found["absent_from_file"].items():
        print(f"  listed under {seg} but not in this month's file: {', '.join(names)}")
    return 1 if (found["unassigned"] or found["duplicates"]) else 0


if __name__ == "__main__":
    sys.exit(main())
