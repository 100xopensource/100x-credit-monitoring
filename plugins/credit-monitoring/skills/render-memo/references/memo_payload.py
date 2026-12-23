#!/usr/bin/env python3
"""Gather ONE payload carrying every figure the monitoring memo prints or draws.

WHY THIS EXISTS
A memo assembled separately from archived results can drift from its source figures
or retain data from a worked example. This payload is the memo's only data source.

So no figure reaches the memo any other way than through this file. The renderer
composes HTML from what this emits; it reads no archive and computes no figure.

WHAT IT EMITS
  identity   borrower, period, model path, and the exact archive files the payload
             was built from -- validate_memo.py checks the memo against this
  windows    period_windows.windows(): the display and analysis windows, the
             prior-year T3M pair, quarters, fiscal years, annualisation factors
  sections   one entry per block of the five-tab report, in document order, each
             with `figures` (value + source_ref + calc note + the store URL,
             joined once here) and whatever else that block shows -- the deal
             record's company facts and key terms, the covenant grid with its
             preamble, history, far-out list and stress inputs, the statement
             tables, the source-document registry, the mechanical data-quality
             notes and the numbered follow-ups
  reads      the archived module outputs for the period, the borrower's model,
             and the control files its settings name: the deal record, the
             distilled covenant terms, the pledged-asset map, the record of
             which package filled each model column, and the restatement log
  groups     a component set and its stated total emitted as ONE traced group, so
             a reader cannot foot the parts to a different number than the total
  absent     one record per thing the memo cannot fill: a module that was skipped,
             a covenant that could not be tested, a month only partly readable, a
             column with no data. This is the memo's "could not cover" section
  degrade    per-figure link degradation, in the vocabulary report-structure's
             "Degradation" section already fixes: no store, no url_base, no
             upstream

DETERMINISM
Two runs over the same archive produce a byte-identical payload: no timestamps, no
run ids minted here, archive files read in sorted order, JSON written with sorted
keys. `render_memo.py` inherits that, which is how re-rendering the same run twice
gives the same file.

UNITS
Money is emitted in DOLLARS. Each archived envelope says what one model figure
stands for (`reporting_unit.scale`), and a figure says what kind of quantity it is
in its own `unit` field -- `usd` scales, `ratio` / `%` / `x` / `days` do not. A
memo that understates a borrower a thousand-fold reads as a collapsing business,
and a margin multiplied by a thousand claims a 350x margin, so the scaling is done
here, once, against the figure's own declared kind.

Usage:
  python memo_payload.py --borrower-config <borrower-config.json> \
                         --period YYYY-MM --out <memo-payload.json>
                         [--archive <dir>] [--model <path>] [--trend-months N]
"""
import argparse
from contextlib import closing as closing_book
import calendar
import datetime
import json
import os
import re
import sys
import tempfile


def _plugin_lib():
    here = os.path.dirname(os.path.abspath(__file__))
    for up in (os.path.join(here, "..", "..", "..", "lib"),
               os.path.join(here, "..", "..", "lib")):
        if os.path.isdir(up):
            sys.path.insert(0, os.path.abspath(up))
            return
    raise RuntimeError("cannot locate the plugin lib directory")


_plugin_lib()
import monitor_lib as ml  # noqa: E402
from covenant_status import presented_results
from judgment import (JUDGMENT_FIELDS, RETIRED_JUDGMENT_FIELDS,
                      settled as _settled, settled_view)
openpyxl = ml.prerequisites.openpyxl
get_column_letter = ml.prerequisites.get_column_letter

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import period_windows  # noqa: E402
import performance_views  # noqa: E402
import statement_lines  # noqa: E402
import statement_values  # noqa: E402
import detail_shares  # noqa: E402

SCHEMA = "credit-monitor-memo-payload/v1"

# Money scales by the envelope's reporting unit; a ratio, a percentage, a
# multiple and a day count do not. An unknown kind is left alone -- guessing
# is what produces the thousand-fold error this list exists to prevent.
SCALES = {"usd", "dollars", "$"}

# Which memo section each module's figures belong to. `three-statement-analysis`
# is split further by each result's own `section` field.
MODULE_SECTIONS = {
    "covenant-compliance": "covenant_detail",
    "budget-vs-actual": "snapshot_performance",
    "ap-ar-aging": "balance_review",
    "revenue-quality": "income_review",
    "liquidity-runway": "balance_review",
    "three-statement-analysis": None,          # per-result, see TSA_SECTIONS
    "revenue-quality-business-lines": "income_review",
}

TSA_SECTIONS = {
    "income": "income_review",
    "balance_sheet": "balance_review",
    "cash_flow": "cashflow_review",
    "working_capital": "balance_review",
    "leverage": "balance_review",
}

# The memo's fixed section order, one entry per block of the five-tab report
# (report-structure.md "Section order (fixed)"). The payload carries them in
# this order so the renderer never decides it. The old one-page `snapshot_exposure`
# is gone: the facility it stated is the Deal summary tab's key-terms card, and
# the funded-debt group it carried is that tab's capital structure.
SECTIONS = [
    "header",                # above the tabs
    "covenant_strip",        # overview + covenants
    "snapshot_performance",  # overview
    "snapshot_collateral",   # overview
    "exec_summary",          # overview, prose only
    "trend_chart",           # overview
    "deal_company",          # deal
    "deal_terms",            # deal
    "deal_transaction",      # deal
    "deal_security",         # deal
    "deal_capstructure",     # deal
    "covenant_detail",       # covenants
    "income_review",         # financials
    "cashflow_review",       # financials
    "balance_review",        # financials
    "files_registry",        # files
    "data_quality",          # files
    "flags",                 # files
]

# What each section carries beyond the `figures / chips / groups` seed every
# section has. Seeded up front so the payload's shape is the same on every
# borrower and the renderer never has to ask whether a key exists: an input the
# run did not have leaves the seed value and adds an `absent` record saying why.
# The two module-gated blocks -- `income_review.revenue_quality` and
# `balance_review.aging` -- are deliberately NOT seeded: a module that did not
# run leaves its key off entirely, and the `module_skipped` record covers it.
SECTION_SEEDS = {
    "header": {"our_view": None, "deal_team": [], "borrower_legal_name": None,
               "one_liner": None},
    "covenant_strip": {"prior_breaches": [], "either_or": []},
    "snapshot_performance": {"performance_views": None},
    "snapshot_collateral": {"collateral": None},
    "trend_chart": {"months": [], "series": {}, "notes": {},
                    "basis_break_index": None, "quarters": []},
    "deal_company": {"one_liner": None, "facts": [], "source_ref": None},
    "deal_terms": {"rows": [], "card": None, "covenant_summary_row": None},
    "deal_transaction": {"elements": {}, "sources": []},
    "deal_security": {"as_of": None, "holder": None, "sources": [], "columns": [], "rows": []},
    "deal_capstructure": {"rows": [], "funded_debt": None},
    "covenant_detail": {"preamble": None, "grid": [], "history": [],
                        "far_out": [], "stress_inputs": None},
    "income_review": {"table": None},
    "cashflow_review": {"table": None},
    "balance_review": {"table": None, "liquidity": None},
    "files_registry": {"documents": []},
    "data_quality": {"notes": []},
    "flags": {"items": []},
}

# What to call each module in front of a reader. The memo is read by fund analysts,
# so a note about a missing input names the work in their words rather than
# printing the module's own slug.
MODULE_NAMES = {
    "covenant-compliance": "Covenant compliance",
    "budget-vs-actual": "Performance against plan",
    "ap-ar-aging": "Receivables and payables ageing",
    "revenue-quality": "Revenue quality",
    "liquidity-runway": "Liquidity and runway",
    "three-statement-analysis": "Income, balance sheet and cash flow review",
    "revenue-quality-business-lines": "Revenue by business line",
}

# Words that mean something to whoever wrote the engine and nothing to the analyst
# reading the memo. A sentence containing one is kept in the payload for an
# engineer and left off the page.
ENGINE_WORDS = ("--", "engine", "input-gated", "argparse", "cli", "stderr",
                "traceback", "exit code", "config key", "json", "schema")

# A covenant result whose status is one of these carries no verdict, so it is an
# `absent` record rather than a figure.
NOT_TESTED = {"not_evaluable", "not_tested", "n/e", "not_computable"}

# Files that live in the archive folder and follow its naming, but are not module
# outputs: see read_archive.
NOT_A_MODULE = {"coverage", "certified-values"}


class PayloadError(Exception):
    """A bad input the operator can act on -- reported as a plain message."""


def recorded_path(*paths):
    """First supported logical path among configured or resolved candidates."""
    for path in paths:
        if not path:
            continue
        for candidate in (path, ml.unresolve_path(path)):
            try:
                if ml.parse_store_path(candidate):
                    return candidate
            except ml.ConfigError:
                pass
    return None


# ------------------------------------------------------------------ small helpers
def module_name(mod):
    """The module's name as a reader would say it."""
    return MODULE_NAMES.get(str(mod)) or str(mod).replace("-", " ").capitalize()


def plain_reason(text):
    """A module's own explanation, with the engine-facing sentences dropped.

    Modules write a reason for whoever reads the run, and the good part of it is
    plain: which report was not filed, when it last was. The tail is often written
    for an engineer ("the engine needs --ar-latest, so the module is input-gated
    off"), and a fund analyst reading that learns nothing and worries. Keep the
    sentences a reader can act on; the full text stays in the payload as `detail`.
    """
    text = str(text or "").strip()
    if not text:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", text)
    kept = [p for p in parts
            if not any(w in p.lower() for w in ENGINE_WORDS)]
    return " ".join(kept).strip() or parts[0].strip()


def seat(sections, section, what="figure"):
    """The section a figure, group or record says it belongs to.

    A name the payload does not carry is a bug in whoever emitted it, and the one
    thing it must not do is disappear: a figure quietly dropped is a number the
    memo never prints and no gate can miss. So an unknown name stops the run with
    the name it used and the names that exist.
    """
    try:
        return sections[section]
    except KeyError:
        raise PayloadError(
            f"a {what} says it belongs to a memo section called {section!r}, and "
            f"the memo has no such section. Its sections are: "
            f"{', '.join(SECTIONS)}.")


# Keys of a deal-record block that describe where the block CAME FROM rather than
# what it says. A fact row already carries its own source, so folding these into
# the row's text puts the filing note on the page beside the fact.
RECORD_BOOKKEEPING = ("source", "source_tier", "provenance", "as_of", "status")


def flatten_value(v):
    """One deal-record value as one line of reader-facing text, or None.

    The deal record states a fact as a string, as a dict of named parts, or as a
    list of them. A dict joins its own values with "; " and a list joins with
    " * ", so the page shows the whole fact rather than the first part of it.
    Notes to the next reader of the file (an underscore key) and the record's own
    filing details are left out -- they are not the fact.
    """
    if v is None or v == "" or v == [] or v == {}:
        return None
    if isinstance(v, dict):
        parts = [flatten_value(x) for k, x in v.items()
                 if not str(k).startswith("_")
                 and str(k).lower() not in RECORD_BOOKKEEPING]
        parts = [p for p in parts if p]
        return "; ".join(parts) or None
    if isinstance(v, (list, tuple)):
        parts = [flatten_value(x) for x in v]
        parts = [p for p in parts if p]
        return " · ".join(parts) or None
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v).strip() or None


# Words the deal record keeps for its next editor, not for the memo's reader: a
# "-- flagged draft" marker, and a "(see sponsor_status note)" pointer to another
# field of the record by its field name.
_DRAFT_MARK = re.compile(r"\s*(?:--|—|–)\s*flagged draft\b")
_PAREN = re.compile(r"\s*\(([^()]*)\)")
# A pointer to another field in a shape the record writes: "see sponsor_status
# note", "see covenants above". Any other "see" is the company's own words.
_SEE_POINTER = re.compile(r"\s*(?:--|—|–|;|,)?\s*\bsee\s+(?:the\s+)?[\w.\- ]+?\s+"
                          r"(?:note|above|below)\.?\s*$", re.I)
_CITED = re.compile(r"^per\s+(.+)$", re.I)
_FILE_NAME = re.compile(r"\.(?:xlsx|xlsm|xls|csv|pdf|docx?|pptx?)$", re.I)
# Record keys made of words a reader knows as abbreviations.
_LABEL_WORDS = {"dso": "DSO", "dpo": "DPO", "dio": "DIO", "ebitda": "EBITDA",
                "ceo": "CEO", "cfo": "CFO", "coo": "COO", "cto": "CTO",
                "arr": "ARR", "mrr": "MRR", "kpi": "KPI", "kpis": "KPIs",
                "ic": "IC", "llc": "LLC", "ytd": "YTD", "ltm": "LTM",
                "usd": "USD", "us": "US", "pe": "PE"}


# Record fields whose name, read as a label, would leave a reader asking what it
# means. Every other field reads as its name.
READER_LABELS = {
    "how_they_make_money": "Revenue stream",
    "reported_in_package": "In the borrower's monthly financial reporting",
}


def _label_of(key):
    """A record key as a label: recurring_vs_transactional -> Recurring vs
    transactional, dso_days -> DSO days, or the plain label READER_LABELS gives it."""
    if str(key) in READER_LABELS:
        return READER_LABELS[str(key)]
    words = [_LABEL_WORDS.get(w.lower(), w) for w in str(key).replace("_", " ").split()]
    label = " ".join(words)
    return label[:1].upper() + label[1:]


def record_documents(profile):
    """The documents a business profile names as its sources, lowercased, so a
    "(per <document>)" in its text can be told from "(per hour)".

    Setup often writes several sources in one string, each with its folder and a
    note on what it gave: "Executed Information Certificate; Nemeris Field
    Systems/Company_Overview.pdf (service lines)". Each is a document on its
    own, by its name and by its file name."""
    out = set()

    def add(text):
        for part in str(text).split(";"):
            name = _doc_name(re.sub(r"\s*\([^()]*\)\s*$", "", part))
            if name:
                out.add(name.lower())
                out.add(name.rsplit("/", 1)[-1].lower())

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if str(k).lower() in ("source", "sources", "document") and x:
                    for name in (x if isinstance(x, (list, tuple)) else [x]):
                        if isinstance(name, str):
                            add(name)
                else:
                    walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    walk(profile)
    return out


def _doc_name(text):
    return re.sub(r"^the\s+", "", str(text).strip(), flags=re.I).strip(" .")


def _named_parts(d):
    """(key, value) for each part of a record dict, notes and filing details left out."""
    return [(k, x) for k, x in d.items()
            if not str(k).startswith("_")
            and str(k).lower() not in RECORD_BOOKKEEPING
            and flatten_value(x)]


def reader_text(text, cited, docs=()):
    """One line of deal-record text with the record's own editing marks taken out.

    A "(per <document>)" citation is moved to `cited`, so the card names its
    sources once rather than on every line. It is a document when it is a file
    name or one of `docs`, the record's own sources; "(per hour)" or "(per
    annum)" is a unit and stays. "(per A and B)" cites both when either is a
    document. Commentary after the document ("(per x.xlsx,
    which ties to revenue)") stays too, and the document is still cited. A "(see
    <field> note|above|below)" pointer and a "flagged draft" marker are dropped:
    neither is about the company. Everything else the record says stays, word
    for word.
    """
    s = _DRAFT_MARK.sub("", str(text or ""))
    known = {_doc_name(d).lower() for d in docs}

    def paren(m):
        inner = m.group(1).strip()
        source = _CITED.match(inner)
        if source:
            doc, _, rest = source.group(1).partition(",")
            def is_doc(n):
                return bool(_FILE_NAME.search(n) or n.lower() in known)
            names = [_doc_name(doc)]
            if not is_doc(names[0]):
                # "A and B": two documents, unless the whole is one ("Sources & Uses").
                names = [_doc_name(x) for x in re.split(r"\s+(?:and|&)\s+", doc) if x.strip()]
            if not any(is_doc(n) for n in names):
                return m.group(0)
            for name in names:
                if name not in cited:
                    cited.append(name)
            return m.group(0) if rest.strip() else ""
        kept = _SEE_POINTER.sub("", inner).strip()
        if kept != inner:
            return f" ({kept})" if kept else ""
        return m.group(0)

    s = _PAREN.sub(paren, s)
    s = re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s+", " ", s)).strip()
    s = re.sub(r"([.;,:])[.;,]+", r"\1", s)
    return s or None


def record_lines(v, cited, docs=()):
    """A deal-record value as the lines a reader meets, its structure kept.

    A dict gives one labelled line per part ("How they make money: ..."). A list
    gives one line per item; an item with named parts leads with its first part
    -- "Name, Role" for a person, "Channel: share" for anything else -- and its
    remaining parts follow as notes under it. Each entry is
    {"label", "text", "notes", "items"}, with only the keys it uses.
    """
    if isinstance(v, dict):
        out = []
        for k, x in _named_parts(v):
            if isinstance(x, (dict, list, tuple)):
                items = record_lines(x, cited, docs)
                if items:
                    out.append({"label": _label_of(k), "items": items})
            else:
                text = reader_text(flatten_value(x), cited, docs)
                if text:
                    out.append({"label": _label_of(k), "text": text})
        return out
    if isinstance(v, (list, tuple)):
        out = []
        for item in v:
            if isinstance(item, dict):
                entry = _record_item(item, cited, docs)
            elif isinstance(item, (list, tuple)):
                out.extend(record_lines(item, cited, docs))
                continue
            else:
                text = reader_text(flatten_value(item), cited, docs)
                entry = {"text": text} if text else None
            if entry:
                out.append(entry)
        return out
    text = reader_text(flatten_value(v), cited, docs)
    return [{"text": text}] if text else []


def _record_item(item, cited, docs=()):
    """One list item with named parts: its lead line, and the rest as notes."""
    parts = [(k, reader_text(flatten_value(x), cited, docs)) for k, x in _named_parts(item)]
    parts = [(k, x) for k, x in parts if x]
    if not parts:
        return None
    role = next((x for k, x in parts[1:] if str(k).lower() == "role"), None)
    rest = [(k, x) for k, x in parts[1:] if str(k).lower() != "role"]
    lead = parts[0][1]
    if role:
        lead = f"{lead}, {role}"
    elif rest:
        lead = f"{lead}: {rest.pop(0)[1]}"
    notes = [x if str(k).lower() in ("note", "notes") else f"{_label_of(k)}: {x}"
             for k, x in rest]
    entry = {"text": lead}
    if notes:
        entry["notes"] = notes
    return entry


def first_value(d, *keys):
    """The first of several field names a record might use, or None.

    The same fact is spelled differently across the deals -- amortisation and
    amortization, `ecf_sweep` on the facility and again under its fees -- and a
    memo that reads only one spelling prints "not on file" against a fact that is
    on file.
    """
    for k in keys:
        if not isinstance(d, dict):
            return None
        if d.get(k) not in (None, "", [], {}):
            return d.get(k)
    return None


_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_NO_FIGURE = ("none", "not ", "no ", "n/a", "nil")


def leading_pct(text):
    """A percentage a deal record states at the front of its own sentence.

    The discount at which the loan was bought is written as prose ("2.00% -- each
    advance purchased at 98.00% of principal"), and the security summary's cost
    column is that first figure. Only the OPENING of the sentence is read, and
    only when the sentence does not begin by saying there is none -- a percentage
    picked out of the middle of a paragraph is as likely to be the purchase price
    or a fee as the discount.
    """
    s = str(text or "").strip()
    if not s or any(s.lower().startswith(w) for w in _NO_FIGURE):
        return None
    m = _PCT.search(s[:12])
    return float(m.group(1)) / 100.0 if m else None


def _us_date(iso):
    """An ISO date as the memo writes a date: 2026-06-30 -> 6/30/2026."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso or ""))
    if not m:
        return None
    return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}"


def _leading_iso_date(text):
    """The ISO date a spec field opens with, or None.

    A covenant's first test date is often written with the reason beside it
    ("2024-07-19 (Closing Date; covenant applies at all times ...)"), so the date
    is read off the front and the rest is left as the note it is.
    """
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})", str(text or ""))
    return m.group(1) if m else None


def _iso_plus_months(iso, months):
    """An ISO date shifted by whole months, clamped to the month's own length."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso or ""))
    if not m:
        return None
    import calendar
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    n = y * 12 + mo - 1 + months
    y2, mo2 = n // 12, n % 12 + 1
    return f"{y2:04d}-{mo2:02d}-{min(d, calendar.monthrange(y2, mo2)[1]):02d}"


def _month_offset(period, months):
    """An ISO YYYY-MM shifted by whole months, or None."""
    if not re.fullmatch(r"\d{4}-\d{2}", str(period or "")):
        return None
    n = int(period[:4]) * 12 + int(period[5:7]) - 1 + months
    if n < 0:
        return None
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def _model_ref(model, ref):
    """Attach identity only where the caller knows which workbook was read."""
    if ref is None:
        return None
    path = recorded_path(model.given_path)
    return dict(ref, store=_store_of(path), path_in_store=_in_store(path))


def read_pledged(model, spec, period, to_usd=None):
    """One pledged component's reported value, whether it is a row or a sum of rows.

    A map names a component either by a single model row ("Total - 13000 -
    Inventory") or by rows to add and subtract, which is how a net figure like
    fixed assets after accumulated depreciation is expressed. Returns
    (value, refs, missing_rows) -- and a value only when every named row resolved,
    because a net figure short one of its parts is not that figure. Values come
    back in dollars.
    """
    to_usd = to_usd or (lambda v: v)
    if model is None or not spec:
        return None, None, []
    if isinstance(spec, str):
        v = to_usd(_num(model.get_line(spec, month=period, sheet="Balance Sheet")))
        ref = _model_ref(model, model.provenance(spec, sheet="Balance Sheet", month=period))
        return v, ([ref] if ref else None), ([] if v is not None else [spec])
    if not isinstance(spec, dict):
        return None, None, []
    total, refs, missing = 0.0, [], []
    for sign, key in ((1, "add"), (-1, "subtract")):
        for row in (spec.get(key) or []):
            v = to_usd(_num(model.get_line(row, month=period, sheet="Balance Sheet")))
            if v is None:
                missing.append(row)
                continue
            total += sign * v
            ref = _model_ref(model, model.provenance(row, sheet="Balance Sheet", month=period))
            if ref:
                refs.append(ref)
    if missing or not refs:
        return None, (refs or None), missing
    return total, refs, []


def _rows_of(spec):
    """Every model row a component names, for saying which one is missing."""
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, dict):
        return [r for k in ("add", "subtract") for r in (spec.get(k) or [])]
    return []


# What the deal record's `static.deal_team_provenance` says when the analyst
# confirmed the names. A record that carries the stamp and does not say this holds
# a list nobody looked at, so the header states no deal team. The officer-title
# rule is `ml.names_an_officer`, shared with the setup engine that proposes names.
ANALYST_STAMP = "analyst"


def settled_deal_team(static):
    """The deal-team names the header may print, and why any were removed.

    Onboarding proposes these names and the analyst confirms them, which stamps the
    list. Two rules keep a borrower's officer off the banner: a list the deal record
    itself says nobody confirmed is dropped whole, and an entry carrying an officer
    title is dropped whatever the stamp says. A record written before the stamp
    existed keeps its names -- the stamp governs when it is there.

    Returns the names and one sentence for the run's `absent` record, or None when
    every name on file survives.
    """
    static = static or {}
    raw = static.get("deal_team") or []
    if not isinstance(raw, list):
        raw = str(raw).split(",")
    names = [str(n).strip() for n in raw if str(n).strip()]
    if not names:
        return [], None

    stamp = str(static.get("deal_team_provenance") or "").strip()
    if stamp and ANALYST_STAMP not in stamp.lower():
        return [], ("the deal record says the analyst did not confirm these names, "
                    "so the header states no deal team.")

    kept = [n for n in names
            if _settled(n) is not None and not ml.names_an_officer(n)]
    if len(kept) < len(names):
        return kept, ("a name on the deal-team list carries an officer title, so it "
                      "reads as an officer of the borrower rather than one of ours "
                      "and is left off the header.")
    return kept, None


def _slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    return s or "x"


def _period_label(period):
    """"2026-05" as the canonical month label monitor_lib's period maths uses."""
    return ml._label_from(int(str(period)[:4]), int(str(period)[5:7]))


def _num(x):
    """A figure as a float, or None. Accepts the string forms the archives carry."""
    return ml.safe_float(x)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _and_list(words):
    """"a", "a and b", "a, b and c"."""
    words = [w for w in words if w]
    if len(words) < 3:
        return " and ".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def _day_words(iso):
    """"31 Jul 2026" for "2026-07-31"; the text as given when it is no date."""
    try:
        d = datetime.date.fromisoformat(str(iso or "")[:10])
    except ValueError:
        return str(iso or "")
    return f"{d.day} {calendar.month_abbr[d.month]} {d.year}"


def _month_offset(period, months):
    """An ISO YYYY-MM shifted by whole months, or None."""
    if not re.fullmatch(r"\d{4}-\d{2}", str(period or "")):
        return None
    n = int(period[:4]) * 12 + int(period[5:7]) - 1 + months
    if n < 0:
        return None
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def on_model(refs, cfg, stores):
    """Workbook refs with the model's own file and link on each: a ref that names no
    store takes the model's file; one that names a store is left as it is."""
    path = (cfg.get("paths") or {}).get("model_output_path")
    if not path:
        return list(refs or [])
    store, rel = _store_of(path), _in_store(path)
    url = _url(store, rel, stores)[0]
    return [{**r, "store": store, "path_in_store": rel, "url": url}
            if isinstance(r, dict) and not r.get("store") else r for r in (refs or [])]


def _maybe_json(path):
    """Read a JSON file, or None when it is absent or unreadable. Used for the
    optional control files -- a missing collateral map is a memo without a
    collateral box, not a failed run."""
    if not path:
        return None
    try:
        return _read_json(ml.resolve_path(path))
    except (OSError, ValueError):
        return None


def _url(store, path_in_store, stores):
    """The store URL for one ref, joined from the ENVELOPE's own store table.

    Returns (url, degrade_reason). A missing store or a store with no `url_base`
    yields (None, reason) -- the caller emits a figure that still answers, with
    no link and a note, and never a guessed URL.

    The address comes from `monitor_lib.store_link`, so a memo link opens the
    file the way a dashboard link does. Joining the path here instead put the
    workbook in the reader's Downloads folder.
    """
    if not store:
        return None, "no_store"
    entry = (stores or {}).get(store)
    if not isinstance(entry, dict) or not entry.get("url_base"):
        return None, "no_url_base"
    if not path_in_store:
        return entry["url_base"].rstrip("/"), None
    return ml.store_link(entry["url_base"],
                         str(path_in_store).replace("\\", "/")), None


# ------------------------------------------------------------------ the archive
_PERIOD_FILE = re.compile(r"^(?P<module>.+)-(?P<period>\d{4}-\d{2})"
                          r"(?P<skip>\.skipped)?\.json$")


def read_archive(archive_dir, period):
    """Every archived MODULE output for `period`, keyed by module, in sorted order.

    Three things sitting in the same folder are not module outputs and carry no
    memo figures: the sidecars an engine writes beside its output
    (`*.json.rows.json`), the coverage record (a record OF the run), and the
    certified values transcribed from the borrower's compliance certificate (an
    INPUT the covenant engine reads, whose figures reach the memo through that
    engine's own results). Listing any of them would make the memo's identity
    block claim a result file that produced nothing.
    """
    if not os.path.isdir(archive_dir):
        raise PayloadError(
            f"No results folder to build the memo from. Looked in: {archive_dir}")
    found = {}
    for name in sorted(os.listdir(archive_dir)):
        if name.endswith(".rows.json"):
            continue
        m = _PERIOD_FILE.match(name)
        if not m or m.group("period") != period:
            continue
        module = m.group("module")
        path = os.path.join(archive_dir, name)
        try:
            data = _read_json(path)
        except ValueError as e:
            raise PayloadError(f"{name} is not readable as a result file: {e}")
        if module in NOT_A_MODULE:
            continue
        found[module] = {"path": path, "name": name, "data": data,
                         "skipped": bool(m.group("skip")) or bool(data.get("skipped"))}
    if not found:
        raise PayloadError(
            f"No results for {period} in {archive_dir} — run the monthly monitor "
            f"for this month before rendering its memo.")
    return found


# ------------------------------------------------------------------ figures
def _figure(fid, section, label, value, unit, ref, calc, env, extra=None):
    """One memo figure: its value in dollars where it is money, the trace it came
    with, and the store link joined once here.

    Returns (figure, degrade_reasons). A figure the payload cannot state safely
    comes back with `unsafe` set and no value -- see the unit rule below.
    """
    stores = env.get("stores") or {}
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    v = _num(value)
    kind = (unit or "").strip().lower()
    unsafe = None
    if v is not None and kind in SCALES and scale != 1.0:
        v = v * scale
    elif v is not None and not kind and scale != 1.0:
        # The result does not say what kind of quantity it is, and this borrower's
        # model is not in dollars. Multiplying would claim a 1000x ratio; not
        # multiplying would understate a money figure a thousand-fold, which reads as
        # a collapsing business. Neither is publishable, so the figure is withheld and
        # said out loud. The fix belongs in the module that omitted the unit.
        unsafe = (f"this figure does not say whether it is money, and this borrower's "
                  f"model is kept in units of {scale:,.0f} dollars, so it cannot be "
                  f"stated safely")
        v = None
    hops, degrade = [], []
    for r in (ref or []):
        if not isinstance(r, dict):
            continue
        url, why = _url(r.get("store"), r.get("path_in_store"), stores)
        if why:
            degrade.append(why)
        ups = []
        for u in (r.get("upstream") or []):
            if not isinstance(u, dict):
                continue
            uurl, uwhy = _url(u.get("store"), u.get("path_in_store"), stores)
            if uwhy:
                degrade.append(uwhy)
            ups.append({k: u.get(k) for k in
                        ("store", "path_in_store", "sheet", "section", "cells", "page",
                         "quote", "period", "status", "kind", "unlocated_reason")
                        if u.get(k) is not None} | {"url": u.get("url") or uurl})
        if not r.get("upstream"):
            degrade.append("no_upstream")
        hops.append({k: r.get(k) for k in
                     ("store", "path_in_store", "sheet", "row", "label",
                      "cells", "section", "period", "page", "quote", "status", "kind",
                       "unlocated_reason", "coverage", "coverage_error")
                     if r.get(k) is not None} | {"url": r.get("url") or url, "upstream": ups})
    out = {
        "id": fid,
        "section": section,
        "label": label,
        "value": v,
        "unit": unit,
        "scaled_by": scale if (kind in SCALES and scale != 1.0) else 1.0,
        "calc": calc,
        "hops": hops,
        "source_ref": ref or [],
    }
    if unsafe:
        out["unsafe"] = unsafe
        degrade.append("unit_unstated")
    if extra:
        out.update(extra)
    return out, sorted(set(degrade))


def is_analytical(entry):
    """Whether this row is an analytical reading rather than a covenant of the loan.

    A spec may declare it outright with `analytical: true`, which is the preferred
    form. Older specs may instead open the row's name with "ANALYTICAL" and its note
    with "ANALYTICAL ROW, NOT A COVENANT IN THE AGREEMENT", so the name is read too
    -- otherwise a reading the agreement does not contain sits on the front of the
    memo wearing a breach, and a reader counts one covenant too many.
    """
    if entry.get("analytical") is not None:
        return bool(entry.get("analytical"))
    name = str(entry.get("name") or "").strip().lower()
    note = str(entry.get("note") or "").strip().lower()
    return name.startswith("analytical") or note.startswith("analytical row")


# The two things a covenant's spec name carries that the memo states elsewhere:
# the "either/or leg" tag, which the group chip above the leg already says, and a
# trailing parenthetical restating the formula or the covenant's other title.
_LEG_TAG = re.compile(r"(\s*[-–—]{1,2}\s*either\s*/\s*or\s+leg\s*$"
                      r"|\s*\(\s*either\s*/\s*or\s+leg\s*\)\s*$)", re.I)
_TRAILING_PAREN = re.compile(r"\s*\([^()]*\)\s*$")


def covenant_short_name(name):
    """A covenant's name the way a chip and a one-line summary say it.

    The full spec name stays on the detail grid, where a reader is reading one
    covenant closely. On a chip it has to be read at a glance, so the leg tag and
    the parenthetical come off and the ASCII double hyphen becomes an em dash.
    """
    s = str(name or "").strip()
    for _ in range(2):
        s = _LEG_TAG.sub("", s).strip()
    s = _TRAILING_PAREN.sub("", s).strip() or s
    return re.sub(r"\s*--\s*", " — ", s).strip()


def covenant_short_names(names):
    """Short names for a set of covenants, keyed by full name.

    Shortening drops a parenthetical, and two covenants can be told apart by that
    parenthetical alone ("Minimum EBITDA (senior)" beside "(total)"). Where the
    short forms collide, every covenant in the collision keeps its full name: a
    long chip is read slowly, a wrong one is read wrongly.
    """
    shorts = {str(n): covenant_short_name(n) for n in names}
    counts = {}
    for s in shorts.values():
        counts[s.lower()] = counts.get(s.lower(), 0) + 1
    return {n: (s if counts[s.lower()] == 1 else n) for n, s in shorts.items()}


def _section_token(section):
    """The section NUMBER at the front of a recorded section reference.

    A spec may record the provenance with the number ("6.8(b), as amended and
    restated by Third Amendment Section 8 (effective 2026-05-07)"). That sentence
    is a trace, not a chip label, so the label keeps "6.8(b)" and the sentence
    stays where a reader is reading closely. A reference that does not start with a
    number is used whole.
    """
    s = re.sub(r"^\s*(?:§|section)\s*", "", str(section or ""), flags=re.I).strip()
    m = re.match(r"\d+(?:\.\d+)*(?:\([^)]{1,8}\))*", s)
    return (m.group(0) if m else s) or None


def _shared_section(sections):
    """The section the legs of a group have in common: 6.7(b)(i) + 6.7(b)(ii) ->
    6.7(b). Used where a group records no section of its own."""
    toks = [t for t in (_section_token(s) for s in sections) if t]
    if not toks:
        return None
    common = toks[0]
    for t in toks[1:]:
        while common and not t.startswith(common):
            common = common[:-1]
    # Stop at a clean boundary, so a trimmed "6.7(" or "6." never reaches a chip.
    common = re.sub(r"[^\d)]+$", "", common or "")
    return common if re.fullmatch(r"\d+(?:\.\d+)*(?:\([^)]{1,8}\))*", common or "") \
        else None


def _is_identifier(text):
    """True where a string is a machine key rather than something to read:
    "s6_7_b", "grp-2". A name a person wrote has spaces in it."""
    s = str(text or "").strip()
    return bool(s) and not re.search(r"\s", s) and bool(re.search(r"[_-]|\d", s))


def either_or_labels(env=None, spec=None):
    """How the memo names each either/or group, keyed by group id.

    A group id is a key in the spec ("s6_7_b"), so printing it puts a slug in the
    largest text on the front of the memo. The reader holds the agreement, so the
    memo prints that group's section of it -- "§6.7(b)" -- and keeps the id for
    the trace.

    Three sources, in order, because a chip must never fall back to the id: the
    group's own recorded section; the section its legs share, where the group
    records none of its own; then a name a person wrote. A group whose spec offers
    none of the three is named for what it is, since "Either/or test" beside its
    own legs is readable and `s6_7_b` is not.
    """
    sources = [g for g in ((env or {}).get("results") or [])
               if isinstance(g, dict) and str(g.get("kind") or "") == "either_or_group"]
    for gid, g in (((spec or {}).get("either_or_groups") or {}).items()):
        if isinstance(g, dict):
            sources.append(dict(g, id=gid))
    legs = {}
    for c in ((spec or {}).get("covenants") or []):
        if isinstance(c, dict) and c.get("either_or_group"):
            ref = c.get("agreement_ref")
            if isinstance(ref, dict):
                legs.setdefault(str(c["either_or_group"]), []).append(
                    flatten_value(ref.get("section")))
    labels = {}
    for g in sources:
        gid = str(g.get("id") or "")
        if not gid or gid in labels:
            continue
        ref = g.get("agreement_ref")
        section = _section_token(flatten_value(ref.get("section"))) \
            if isinstance(ref, dict) else None
        section = section or _shared_section(legs.get(gid) or [])
        name = flatten_value(g.get("name"))
        labels[gid] = (f"§{section}" if section
                       else (name if name and not _is_identifier(name)
                             else "Either/or test"))
    return labels


def _covenant_figures(mod, env, period):
    """Covenant results become figures on the detail grid, chips on the strip and
    a per-covenant history; a test with no verdict becomes an `absent` record.

    The engine emits ONE RESULT PER TEST DATE, not one per covenant -- that series
    is the memo's covenant-history matrix. So each figure's id carries its test
    date: keying on the covenant alone silently served the last test date's number
    as the current month's, which is the class of defect this payload exists to
    make impossible. The current test is the one falling on the reported month's
    end; that is the only one the strip and the grid seat.
    """
    figures, absent, degrade = [], [], []
    chips, history, groups = [], {}, {}
    current_end = ml.month_end_iso(_period_label(period)) if period else None
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    labels = either_or_labels(env)

    def money(v, primitive):
        """A covenant's own figure in dollars, where the covenant is a balance.

        The strip and the history print these values directly, so a level covenant
        left in the model's own units puts "$750" beside a $750,000 floor on the
        front of the memo. A ratio covenant is a multiple and never scales.
        """
        n = _num(v)
        if n is None or primitive in ("max_ratio", "min_coverage"):
            return n
        return n * scale

    for i, r in enumerate(presented_results(env)):
        if not isinstance(r, dict):
            continue
        cid = r.get("id") or f"covenant-{i}"
        td = str(r.get("test_date") or "")
        is_current = bool(current_end) and td == current_end
        status = str(r.get("status") or "").strip().lower()
        analytical = is_analytical(r)
        if str(r.get("kind") or "") == "either_or_group":
            # An either/or group is not a covenant: it holds no figure of its own,
            # and its legs carry the history. It is the strip's governing verdict,
            # settled once by the engine so the strip and the detail cannot differ.
            # Read as a covenant it had no `actual`, so the memo published the
            # group as a test that could not be measured in any month.
            if is_current:
                groups[str(cid)] = {"id": str(cid),
                                    "label": labels.get(str(cid)) or str(cid),
                                    "name": r.get("name"),
                                    "status": r.get("status"),
                                    "headroom_pct": _num(r.get("headroom_pct")),
                                    "members": [str(m) for m in (r.get("members") or [])]}
            continue
        hist = history.setdefault(cid, {"id": cid, "name": r.get("name") or cid,
                                        "primitive": r.get("primitive"),
                                        "analytical": analytical,
                                        "tests": []})
        if status in NOT_TESTED or r.get("actual") is None:
            reason = (r.get("not_evaluable_reason") or r.get("reason")
                      or (r.get("notes") if isinstance(r.get("notes"), str) else None)
                      or "the figures this test needs are not in the model for this month")
            hist["tests"].append({"test_date": td, "status": "not_evaluable",
                                  "reason": reason})
            absent.append({
                "kind": "covenant_not_tested",
                "section": "covenant_detail",
                "what": f"{r.get('name') or cid} at {td}" if td else (r.get("name") or cid),
                "id": cid, "test_date": td, "current": is_current,
                "reason": reason, "module": mod,
            })
            continue
        stem = f"covenant.{_slug(cid)}.{_slug(td) or f'test-{i}'}"
        for key in ("actual", "required", "headroom_abs", "headroom_pct",
                    "cert_value", "cert_headroom_abs", "cert_headroom_pct"):
            if r.get(key) is None:
                continue
            if key.endswith("_pct"):
                # Headroom is a proportion the memo prints out of a hundred
                # ("+25.8% of room"), so the payload says percentage rather than
                # ratio -- otherwise the gate compares a printed 25.8 against a
                # stored 0.258 and cannot tell a real figure from an edited one.
                u = "%"
            elif r.get("primitive") in ("max_ratio", "min_coverage"):
                u = "ratio"
            else:
                u = "usd"
            refs = r.get("source_ref") or []
            calc = r.get("calc")
            if key == "cert_value":
                refs = [ref for ref in refs if ref.get("kind") == "certified-transcription"]
                calc = "Borrower-certified value transcribed from the compliance certificate; not our model calculation."
            f, dg = _figure(
                f"{stem}.{key}", "covenant_detail",
                f"{r.get('name') or cid} — {key.replace('_', ' ')}"
                + (f" ({td})" if td else ""),
                r.get(key), u, refs, calc, env,
                extra={"covenant_id": cid, "field": key, "test_date": td,
                       "current": is_current, "status": r.get("status"),
                       "reconciliation_reason": r.get("reconciliation_reason"),
                       "cert_status": r.get("cert_status"),
                       "cert_agrees": r.get("cert_agrees"),
                       "cert_delta": _num(r.get("delta_model_vs_cert")),
                       "analytical": analytical,
                       "window": r.get("window"),
                       "primitive": r.get("primitive")})
            figures.append(f)
            degrade.extend(dg)
        primitive = r.get("primitive")
        hist["tests"].append({
            "test_date": td, "status": r.get("status"),
            "cert_status": r.get("cert_status"),
            "cert_value": money(r.get("cert_value"), primitive),
            "reason": r.get("reconciliation_reason"),
            "actual": money(r.get("actual"), primitive),
            "required": money(r.get("required"), primitive),
        })
        if is_current:
            chips.append({
                "id": cid, "name": r.get("name") or cid,
                "status": r.get("status"), "cert_status": r.get("cert_status"),
                "test_date": td,
                "headroom_pct": _num(r.get("headroom_pct")),
                "either_or_group": r.get("either_or_group"),
                "primitive": primitive,
                "analytical": analytical,
                # Both sides on the front of the memo: the reader who sees only the
                # strip on a credit whose certificate and our own figures disagree
                # has to see that they disagree.
                "required": money(r.get("required"), primitive),
                "actual": money(r.get("actual"), primitive),
                "cert_value": money(r.get("cert_value"), primitive),
                "cert_agrees": r.get("cert_agrees"),
                "cert_delta": money(r.get("delta_model_vs_cert"), primitive),
            })
    shorts = covenant_short_names([c["name"] for c in chips])
    for c in chips:
        c["short_name"] = shorts.get(str(c["name"])) or c["name"]
    for h in history.values():
        h["tests"].sort(key=lambda t: t.get("test_date") or "")
        h["tally"] = {
            k: sum(1 for t in h["tests"] if str(t.get("status") or "").lower() == k)
            for k in ("pass", "at_risk", "breach", "not_evaluable", "unresolved")
        }
    if not chips and current_end:
        absent.append({
            "kind": "covenant_no_test_this_month",
            "section": "covenant_strip",
            "what": "covenant status",
            "reason": f"no covenant falls due on {current_end}, so the strip shows "
                      f"the history instead of this month's verdicts",
            "module": mod,
        })
    return (figures, absent, degrade, chips,
            [history[k] for k in sorted(history)],
            [groups[k] for k in sorted(groups)])


def unresolved_earlier_breaches(history, period):
    """Breaches at test dates before the reported month, for the front of the memo.

    The strip carries the month's own verdicts, so a month that passes shows green
    and nothing else -- and a reader who takes in only the front of a memo on a
    credit that breached in April reads it as compliant. A covenant breach is an
    event until it is waived or cured, and neither a waiver nor a cure is anything
    this run reads, so the front of the memo states the earlier breach and sends the
    reader to the history rather than deciding it is behind us.

    One entry per covenant, the most recent breach, within the trailing year.
    """
    current_end = ml.month_end_iso(_period_label(period)) if period else None
    if not current_end:
        return []
    start = _month_offset(period, -12)
    floor = f"{start}-01" if start else ""
    out = []
    for h in history:
        if h.get("analytical"):
            continue
        earlier = [t for t in (h.get("tests") or [])
                   if str(t.get("status") or "").lower() == "breach"
                   and floor <= str(t.get("test_date") or "") < current_end]
        if not earlier:
            continue
        last = max(earlier, key=lambda t: t.get("test_date") or "")
        out.append({"id": h.get("id"), "name": h.get("name") or h.get("id"),
                    "test_date": last.get("test_date"), "status": "breach",
                    "primitive": h.get("primitive"),
                    "actual": last.get("actual"), "required": last.get("required")})
    return sorted(out, key=lambda x: (x.get("test_date") or "", x.get("name") or ""))


# The liquidity block's fields, the name each carries on the page, and its unit.
# `three-statement-analysis` publishes this OUTSIDE `results`, so nothing that
# walks results ever saw it -- and the memo's runway figure was written by hand
# off a five-month average, matching neither archived figure.
LIQUIDITY_FIELDS = [
    ("cash", "Cash", "usd"),
    ("cash_floor", "Covenant cash floor", "usd"),
    ("burn_1m", "Cash burn, last month", "usd"),
    ("burn_3m_avg", "Cash burn, three-month average", "usd"),
    ("months_to_floor_1m", "Months to the floor, on last month's burn", "months"),
    ("months_to_floor_3m", "Months to the floor, on the three-month burn", "months"),
]


def liquidity_figures(env):
    """The archived runway, published so the memo quotes it rather than redoing it.

    The module already works out how long the cash lasts, on two burn bases, and
    archives both with the rows they were read from. Publishing them as figures is
    what lets the page print them, the gate check them, and the prose quote them --
    a runway a memo computes for itself is a third number nobody can check.
    """
    liq = env.get("liquidity")
    if not isinstance(liq, dict):
        return [], [], [], None
    figs, degrade = [], []
    ref, calc = liq.get("source_ref"), liq.get("calc")
    for key, label, unit in LIQUIDITY_FIELDS:
        if liq.get(key) is None:
            continue
        f, dg = _figure(f"liquidity.{_slug(key)}", "balance_review", label,
                        liq.get(key), unit, ref, calc, env,
                        extra={"metric": label, "field": key})
        figs.append(f)
        degrade.extend(dg)
    return figs, sorted(set(degrade)), _runway_gaps(liq), liquidity_block(liq, figs)


def liquidity_block(liq, figs):
    """The runway block's own rows, in the order the memo prints them.

    The figures carry the values and their traces; this says which of them the
    block shows and under what heading, so the renderer lays the block out
    without deciding what belongs in it.

    Each row's value is READ OFF ITS FIGURE rather than off the module again, so a
    money row is in dollars like every other money figure in the payload. Reading
    the module a second time would publish this block in the model's own units: on
    a borrower whose statements are kept in thousands, a cash balance of $5.0M
    would print as $5,000.
    """
    have = {f.get("field"): f for f in figs}
    rows = [{"id": _slug(key), "field": key, "label": label, "unit": unit,
             "value": have.get(key, {}).get("value"),
             "figure_id": have.get(key, {}).get("id")}
            for key, label, unit in LIQUIDITY_FIELDS
            if liq.get(key) is not None]
    # With no floor for the month the block prints the figures it has, and Data
    # quality says once that runway is not measured (_runway_gaps).
    if not rows:
        return None
    return {"rows": rows, "calc": liq.get("calc"),
            "source_ref": liq.get("source_ref") or []}


def _runway_gaps(liq):
    """Why a burn basis shows no runway, when it shows none.

    A basis on which cash GREW has no months to a floor, and dropping the row
    without a word leaves a reader wondering whether it failed to compute. It also
    settles which basis the liquidity lens reads: the rule turns on the bases that
    have a figure.
    """
    out = []
    if liq.get("cash_floor") is None:
        # No floor covers more than no covenant: a covenant not yet in force, a gap
        # step, or an unreadable threshold read the same way, so say only that.
        return [{'kind': 'cash_floor_absent', 'section': 'balance_review',
                 'what': 'Cash floor',
                 'reason': ('No cash floor is in force or could be read for this '
                            'month, so months to a floor are not worked out.')}]
    for burn, months, said in (("burn_1m", "months_to_floor_1m", "last month's burn"),
                               ("burn_3m_avg", "months_to_floor_3m",
                                "the three-month burn")):
        b = _num(liq.get(burn))
        if liq.get(months) is not None or b is None:
            continue
        out.append({
            "kind": "runway_not_measured", "section": "balance_review",
            "what": f"Months to the floor, on {said}",
            "reason": ("cash grew on this basis, so it never reaches the floor"
                       if b < 0 else
                       "cash was flat on this basis" if b == 0 else
                       "cash is already at or below the floor on this basis")})
    return out


def absent_reads(mod, env, section_of):
    """Every figure a module reported as absent, as a line the memo can print.

    A module now says when the row behind a figure holds nothing rather than
    summing the blanks: `absent` with the reason and one plain sentence
    (coverage_note.absent_fields). Those figures reach the memo as "could not
    cover" lines instead of vanishing — a revenue row that is empty in all 23
    months used to leave a memo full of zeros, and a memo missing a line reads
    the same as a memo whose line was fine.

    The sweep is depth-first because a module may report absence beside a figure
    rather than instead of a whole record: the ageing module's snapshot is real
    and only its days metric has nothing behind it.
    """
    out = []

    def walk(node, depth=0):
        if depth > 12:
            return
        if isinstance(node, dict):
            if node.get("absent") is True:
                what = (node.get("absent_what") or node.get("metric")
                        or node.get("name") or node.get("label") or node.get("line")
                        or node.get("id") or module_name(mod))
                out.append({
                    "kind": "figure_absent",
                    "section": section_of(node),
                    "what": str(what).replace("_", " "),
                    "reason": node.get("absent_note")
                              or "the model holds no figure behind it",
                    "detail": node.get("absent_reason"),
                    "module": mod,
                })
                return
            for k, v in node.items():
                if k != "source_ref":
                    walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    walk(env.get("results") or [])
    for key in (env.get("figure_collections") or []):
        walk(env.get(key))
    return out


def _result_figures(mod, env, section_of):
    """Every other module's results, one figure per numeric field a memo prints."""
    figures, degrade = [], []
    for i, r in enumerate(env.get("results") or []):
        if not isinstance(r, dict):
            continue
        if r.get("absent") is True:
            # Nothing behind it, so nothing to print: absent_reads has already
            # turned it into a line saying why.
            continue
        section = section_of(r)
        name = (r.get("metric") or r.get("name") or r.get("id")
                or r.get("label") or f"{mod}-{i}")
        unit = r.get("unit")
        base = f"{_slug(mod)}.{_slug(name)}"
        if r.get("scope"):
            base += f".{_slug(r['scope'])}"
        emitted = False
        for key in ("latest", "actual", "value", "ytd", "budget", "prior",
                    "prior_ytd", "var_abs", "var_pct", "mom_pct"):
            if key not in r or r.get(key) is None:
                continue
            # Some modules publish a whole snapshot under one of these names -- the
            # ageing module's `latest` is a dict of buckets, a total and a days
            # metric. That is a block the memo lays out, not a figure, and emitting
            # it as one produced a figure with no value, no source and no
            # calculation: a row the page cannot print and the gate cannot check.
            if not isinstance(r.get(key), (int, float)) and _num(r.get(key)) is None:
                continue
            u = unit
            if key in ("var_pct", "mom_pct"):
                u = "ratio"
            f, dg = _figure(f"{base}.{key}", section,
                            f"{name} — {key.replace('_', ' ')}",
                            r.get(key), u, r.get("source_ref"), r.get("calc"), env,
                            extra={"metric": name, "field": key,
                                   "scope": r.get("scope"),
                                   "material": r.get("material"),
                                   "favorable": r.get("favorable")})
            figures.append(f)
            degrade.extend(dg)
            emitted = True
        if not emitted:
            continue
    return figures, degrade


# ------------------------------------------------------------------ the chart
def basis_break_seat(cfg, months):
    """Where on the chart's own axis the reporting basis changed, and why.

    The chart draws a dashed rule at a basis break so a reader does not compare
    across it, and the break's month is stated in the borrower's settings
    ("Jan 2025", or an ISO month) rather than as a position. Returns (index,
    label, reason): the index of the EARLIEST break that falls inside the months
    the chart draws, or (None, None, None) when the deal has no break or every
    break predates the window. A break before the window needs no rule -- every
    month drawn is on the same basis.
    """
    breaks = ((cfg.get("analysis") or {}).get("basis_breaks") or [])
    seats = []
    for b in breaks:
        raw = b.get("effective") if isinstance(b, dict) else b
        label = ml.month_label(raw)
        if label and label in months:
            seats.append((months.index(label), label,
                          (b.get("reason") if isinstance(b, dict) else None)))
    if not seats:
        return None, None, None
    return min(seats, key=lambda s: s[0])


def trend_notes(unit, break_label, quarters=None):
    """The caption under each of the chart's two views.

    Money on this chart is dollars whatever the borrower's statements are kept
    in, so the dollar view says which -- a reader who knows the package is in
    thousands needs to be told the chart is not. On the drawn chart the axis
    says it ("$15.0M"), so the note under it ("chart") keeps only the basis break. The margin view carries no unit
    at all. Both name the basis break when the window spans one, because that is
    the one place on the chart where two adjacent months are not comparable.
    Both also say what the quarter-end callouts hold, and which arithmetic made
    them: a reader who adds three months of margin and gets a fourth number needs
    to be told the callout did not.
    """
    scaled = unit is not None and unit.scale != 1.0
    abs_note = ("Net revenue, gross profit, EBITDA and operating expense in US "
                "dollars, read from the monthly financial statements"
                + (f", which are kept in {unit.plain}." if scaled else "."))
    pct_note = ("Each line is that figure as a share of net revenue in the same "
                "month, so no dollar amount is shown.")
    if quarters:
        abs_note += (" The box above each quarter-end month holds that quarter's "
                     "three months added together.")
        pct_note += (" The box above each quarter-end month holds the quarter's "
                     "own margin — the three months' figures added up, then "
                     "divided — not the average of the three monthly margins.")
    if break_label:
        spans = (f" The dashed line at {break_label} marks a change in how the "
                 f"borrower reports these figures: months either side of it are "
                 f"not directly comparable.")
        abs_note += spans
        pct_note += spans
        if any(q.get("spans_basis_break") for q in (quarters or [])):
            straddles = (" A quarter box marked † adds months from either side of "
                         "that line together.")
            abs_note += straddles
            pct_note += straddles
    # The axis carries the unit ("$15.0M") and the Sources line names the file, so the note
    # under the chart says only what neither does: a break in how the borrower reports.
    chart = (f"The dashed line at {break_label} marks a change in how the borrower "
             "reports these figures: months either side of it are not directly comparable."
             if break_label else "")
    return {"abs": abs_note, "pct": pct_note, "chart": chart}


def trend_series(model, cfg, period, months_back, unit=None):
    """The trend chart's bars and lines, read from THIS borrower's model.

    The template keeps the chart's code while the payload supplies its data. The
    series are computed here from the model's own rows so nothing the example
    file carries can reach the page.

    Money is stated in dollars: a model kept in thousands reads 9,750 for
    $9,750,000, and a chart drawn off the raw rows would show a borrower a
    thousandth of its size. Margins are ratios and are left alone.
    """
    to_usd = (lambda v: v) if unit is None else unit.to_dollars
    lines = cfg.get("model_lines") or {}
    groups = cfg.get("opex_groups") or {}
    opex_labels = [v for k, v in sorted(groups.items())
                   if not k.startswith("_") and v]
    want = {
        "net_revenue": lines.get("revenue"),
        "gross_profit": lines.get("gross_profit"),
        "ebitda": lines.get("ebitda_bridge") or lines.get("reported_ebitda"),
    }
    axis = list(model.months or [])
    if period:
        try:
            end = ml._label_from(int(period[:4]), int(period[5:7]))
            if end in axis:
                axis = axis[:axis.index(end) + 1]
        except (ValueError, IndexError):
            pass
    if months_back:
        axis = axis[-months_back:]
    out = {"months": axis, "series": {}, "absent": []}
    for key, label in sorted(want.items()):
        if not label:
            out["absent"].append({"series": key,
                                  "reason": "this borrower's account list names no row for it"})
            continue
        vals = []
        for mo in axis:
            vals.append(to_usd(_num(model.get_line(label, month=mo))))
        if all(v is None for v in vals):
            out["absent"].append({"series": key, "row": label,
                                  "reason": f"'{label}' carries no figure in any of these months"})
            continue
        out["series"][key] = {"row": label, "values": vals}
    if opex_labels:
        vals = []
        for mo in axis:
            tot, seen = 0.0, False
            for label in opex_labels:
                v = to_usd(_num(model.get_line(label, month=mo)))
                if v is not None:
                    tot += v
                    seen = True
            vals.append(tot if seen else None)
        if any(v is not None for v in vals):
            out["series"]["opex"] = {"rows": opex_labels, "values": vals}
    else:
        out["absent"].append({"series": "opex",
                              "reason": "this borrower's account list groups no operating expenses"})
    # Margins view: derived here so the browser performs no arithmetic.
    rev = (out["series"].get("net_revenue") or {}).get("values")
    if rev:
        for num_key, out_key in (("gross_profit", "gross_margin"),
                                 ("ebitda", "ebitda_margin"),
                                 ("opex", "opex_pct_of_revenue")):
            src = (out["series"].get(num_key) or {}).get("values")
            if not src:
                continue
            out["series"][out_key] = {
                "derived_from": [num_key, "net_revenue"],
                "values": [(None if (a is None or not b) else a / b)
                           for a, b in zip(src, rev)],
            }
    return out


# The four dollar series the chart draws as levels. A quarter's level is the three
# months added up; a margin is NOT, because the mean of three monthly margins is not
# the quarter's margin -- a quarter is the quarter's numerator over the quarter's
# revenue. The margin keys are rebuilt from the summed levels for that reason.
QUARTER_LEVELS = ("net_revenue", "gross_profit", "ebitda", "opex")
QUARTER_MARGINS = (("gross_margin", "gross_profit"),
                   ("ebitda_margin", "ebitda"),
                   ("opex_pct_of_revenue", "opex"))


def whole_quarters_drawn(months):
    """Every calendar quarter the chart's window holds ALL THREE months of.

    Oldest first, as (label, short, [month labels], [indices]). The window's own
    ends usually clip a quarter, and a clipped quarter is not a quarter -- it is
    left out here rather than totalled and shown low.
    """
    pos, ends = {}, []
    for i, label in enumerate(months or []):
        try:
            year, mnum = ml._parse_label(label)
        except ValueError:
            continue
        pos[(year, mnum)] = i
        if mnum % 3 == 0:
            ends.append((year, mnum))
    out = []
    for year, endmonth in ends:
        wanted = [(year, endmonth - 2), (year, endmonth - 1), (year, endmonth)]
        if any(k not in pos for k in wanted):
            continue
        idx = [pos[k] for k in wanted]
        qnum = (endmonth - 1) // 3 + 1
        out.append((f"Q{qnum} {year}", f"Q{qnum} {str(year)[-2:]}",
                    [months[i] for i in idx], idx))
    return out


def quarter_callouts(months, series, basis_break_index=None):
    """The quarter totals the chart calls out at each quarter-end month.

    A callout is a claim about a quarter, so it is made only where the whole
    quarter is on the chart AND all three of its months carry a figure for that
    series. A quarter missing a month would otherwise read as a low quarter
    rather than a partial one, which is the error a credit reader cannot see and
    cannot correct.

    Aggregation is done here, not in the browser, for the same reason the margins
    are: a figure computed on the page is gated by nothing and traces to no model
    cell.

    Returns a list, oldest first, of {label, short, end_index, months, values,
    spans_basis_break}. `values` carries only the series the quarter is complete
    for; a quarter complete for nothing is not returned at all.
    """
    out = []
    for label, short, qmonths, idx in whole_quarters_drawn(months):
        levels = {}
        for key in QUARTER_LEVELS:
            vals = ((series.get(key) or {}).get("values") or [])
            got = [vals[i] for i in idx if i < len(vals)]
            if len(got) == 3 and all(v is not None for v in got):
                levels[key] = float(sum(got))
        values = dict(levels)
        rev = levels.get("net_revenue")
        for out_key, num_key in QUARTER_MARGINS:
            if rev and num_key in levels:
                values[out_key] = levels[num_key] / rev
        if not values:
            continue
        out.append({
            "label": label,
            "short": short,
            "end_index": idx[-1],
            "months": qmonths,
            "values": values,
            # A quarter with the break inside it adds two reporting bases together.
            # The total is still stated, and it is marked, because hiding it would
            # leave a gap the reader reads as a missing quarter.
            "spans_basis_break": (basis_break_index is not None
                                  and idx[0] < basis_break_index <= idx[-1]),
        })
    return out


TREND_MONTHS_DEFAULT = 18
# The most columns the chart draws a box per quarter over; past it the boxes do not
# fit, and each quarter's totals show in the tooltip on its quarter-end month.
QUARTER_BAND_MAX_COLUMNS = 40


def trend_months_setting(value):
    """The format record's `trend_months` as the chart reads it: a whole number of 1
    or more, or `"term"`; None for anything else."""
    if isinstance(value, str):
        value = value.strip().lower()
        if value == "term":
            return value
        value = int(value) if value.isdigit() else None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return None


def _stamp(when):
    """`when` as 'YYYY-MM', or None for a blank or unreadable date."""
    try:
        return ml.period_stamp(when) if when else None
    except ValueError:
        return None


def _months_after(stamp, start):
    """How many months 'YYYY-MM' `stamp` falls after 'YYYY-MM' `start`."""
    return (int(stamp[:4]) - int(start[:4])) * 12 + int(stamp[5:7]) - int(start[5:7])


def trend_window(setting, spec, period, absent, first_advance=None):
    """The months the trend chart draws: the format record's `trend_months`, a whole
    number, or `"term"` for every month from the deal's first advance (`first_advance`,
    an ISO date), else the agreement's date, to `period`. None draws every month the
    model holds: a term with neither date on file, recorded in `absent`. A setting
    `read_pack_format` refused reads as unset."""
    if setting is None:
        return TREND_MONTHS_DEFAULT
    if setting != "term":
        return setting
    close = _stamp(first_advance) or _stamp((spec or {}).get("as_of_agreement_date"))
    end = _stamp(period)
    if not close or not end:
        absent.append({"kind": "trend_term_unknown", "section": "data_quality",
                       "what": "The start of the deal's term on the trend chart",
                       "reason": "this borrower's settings ask for the whole term on the "
                                 "trend chart, and neither the loans' fundings nor the "
                                 "covenant record date it, so the chart draws every month "
                                 "the model holds."})
        return None
    return max(1, _months_after(end, close) + 1)


def amendment_callouts(months, amendments, quarterly=False):
    """Every amendment as the chart marks it, oldest first: its label, the column it
    was signed in, and what it changed as `trend_amendments` read it.

    A column holds an amendment signed in its month, or, on a quarter chart, in
    its quarter. An amendment outside the window or with no date keeps
    `index` None: the list under the chart still names it and links it.
    """
    stamps = [_stamp(mo) for mo in months]
    span = 2 if quarterly else 0
    out = []
    waivers = 0
    for a in sorted(amendments, key=lambda a: str(a.get("dated") or "9999")):
        # The flag's label: A-5 for the Fifth Amendment, by the number the document
        # gives itself; W-1, W-2 for waivers and consents in date order; a bare A
        # for an amendment that carries no number.
        if a.get("number"):
            label = f"A-{a['number']}"
        elif a.get("role") == "waiver_consent" or _WAIVER_RE.search(str(a.get("name") or "")):
            waivers += 1
            label = f"W-{waivers}"
        else:
            label = "A"
        signed = _stamp(a.get("dated"))
        idx = next((i for i, st in enumerate(stamps) if signed and st
                    and 0 <= _months_after(st, signed) <= span), None)
        out.append({"name": a.get("name"), "dated": a.get("dated"), "page": a.get("page"),
                    "label": label, "index": idx, "changes": a.get("changes"),
                    "terms": a.get("terms"),
                    "administrative_only": bool(a.get("administrative_only")),
                    "source_ref": a.get("source_ref")})
    return out


# ------------------------------------------------------------------ the chart's events
# Each amendment, waiver and advance the trend chart boxes, with the LTM
# figures at its date, each advance and the debt after it. Every figure is worked out
# here, with its steps and its cells; the chart formats and positions them.

# An advance this many days after an amendment is that amendment's funding: the Fifth
# Amendment of 30 Jun 2025 funded on 1 Jul 2025.
FUNDED_WITH_DAYS = 5
# A funding the debt-service spec dates by estimate says so in its note.
_ESTIMATED_RE = re.compile(r"\b(not evidenced|estimated)\b", re.IGNORECASE)
NOT_IN_MODEL = "not in the model"


def event_date_words(iso):
    """'Mar 5 2025' for '2025-03-05': the day an event and its advances print on the
    trend chart; the text as given when it is no date."""
    try:
        d = datetime.date.fromisoformat(str(iso or "")[:10])
    except ValueError:
        return str(iso or "")
    return f"{calendar.month_abbr[d.month]} {d.day} {d.year}"


def _stamp_label(stamp):
    """'2025-06' as the model's month label, 'Jun 2025'."""
    return ml._label_from(int(stamp[:4]), int(stamp[5:7]))


def _days_after(start, end):
    """Days from ISO date `start` to ISO date `end`."""
    return (datetime.date.fromisoformat(end[:10]) - datetime.date.fromisoformat(start[:10])).days


def lead_months(months, start):
    """The window's months before the model's first month, oldest first, as month
    labels: the chart draws them empty. `start` is the window's first month ('YYYY-MM');
    [] when the model already reaches it."""
    first = _stamp(months[0]) if months else None
    if not first or not start or start >= first:
        return []
    out, at = [], start
    while at < first:
        out.append(_stamp_label(at))
        at = _month_offset(at, 1)
    return out


def loan_schedules(paths):
    """The facility as `deal_fundings` and the event boxes read it: its debt-service
    spec, its schedule file and the schedule's rows. {"loans": []} when no
    debt-service spec is on file."""
    spec_path = paths.get("debt_service_spec_path")
    if not spec_path:
        return {"loans": []}
    sched_path = paths.get("debt_service_schedule_path")
    sched = _maybe_json(sched_path) if sched_path else None
    rows = [r for r in (sched or {}).get("results") or [] if isinstance(r, dict)]
    return {"loans": [{"loan": "facility", "name": "Our loan", "spec": spec_path,
                       "schedule": sched_path, "rows": rows}]}


def deal_fundings(schedules):
    """Every advance under the deal's loans, oldest first, off each loan's debt-service
    spec (`tranches[].fundings`): {date, amount, loan, name, note, estimated, figure,
    rows}. `rows` is the loan's schedule as the debt-service schedules section holds it."""
    out = []
    for loan in (schedules or {}).get("loans") or []:
        spec = _maybe_json(loan.get("spec"))
        if not isinstance(spec, dict):
            continue
        store, rel = ml.parse_store_path(loan.get("spec")) or (None, loan.get("spec"))
        name = str(loan.get("name") or "Our loan")
        for tranche in spec.get("tranches") or []:
            for f in (tranche or {}).get("fundings") or [] if isinstance(tranche, dict) else []:
                when = str((f or {}).get("date") or "")[:10]
                amount = _num((f or {}).get("amount"))
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", when) or amount is None:
                    continue
                aref = f.get("agreement_ref")
                where = (flatten_value(aref.get("section")) if isinstance(aref, dict)
                         else flatten_value(aref)) or "the spec's funding entry"
                note = flatten_value(f.get("note"))
                estimated = bool(_ESTIMATED_RE.search(note or ""))
                day = event_date_words(when)
                out.append({
                    "date": when, "amount": amount, "loan": str(loan.get("loan") or ""),
                    "name": name, "note": note, "estimated": estimated,
                    "rows": loan.get("rows") or [],
                    "figure": {
                        "id": f"trend-chart.advance.{_slug(str(loan.get('loan') or 'loan'))}.{when}",
                        "label": f"Advance — {day}", "value": amount, "unit": "usd",
                        "calc": (f"The advance of {day} under {name}, as the loan's debt-service "
                                 f"spec records it ({where})."
                                 + (" The spec says this date is estimated: no disbursement "
                                    "letter for it is on file." if estimated else "")),
                        "steps": [{"l": f"Advance, {day}", "n": amount, "u": "usd", "res": True}],
                        "source_ref": [{"store": store, "path_in_store": rel,
                                        "section": f"fundings, {when}"}]}})
    return sorted(out, key=lambda a: (a["date"], a["loan"]))


def _model_sum(model, row, end, to_usd, cfg, stores, word):
    """({value, steps, refs}, None) for `row` added over the twelve months to `end`
    ('YYYY-MM'), or (None, why) when the model does not hold all twelve."""
    stamps = [_month_offset(end, -k) for k in range(11, -1, -1)]
    labels = [_stamp_label(s) for s in stamps]
    held = set(getattr(model, "months", None) or [])
    if not row or any(lab not in held for lab in labels):
        first = (getattr(model, "months", None) or ["—"])[0]
        return None, f"{NOT_IN_MODEL}: the twelve months to {labels[-1]} need {labels[0]}, and the model starts {first}"
    vals = [to_usd(_num(model.get_line(row, month=lab))) for lab in labels]
    gap = next((lab for lab, v in zip(labels, vals) if v is None), None)
    if gap:
        return None, f"the model's {row} row carries no figure for {gap}"
    total = round(sum(vals), 2)
    steps = [{"l": lab, "n": v, "u": "usd", **({"op": "+"} if i else {})}
             for i, (lab, v) in enumerate(zip(labels, vals))]
    steps.append({"l": f"LTM {word}, the twelve months to {labels[-1]}", "n": total, "u": "usd",
                  "op": "=", "res": True})
    refs = on_model([model.provenance(row, month=lab) for lab in labels], cfg, stores)
    return {"value": total, "steps": steps, "refs": [r for r in refs if r]}, None


def _line(key, label, fig=None, missing=None, fmt="usd"):
    """One line of an event box: its figure, or the words for why it is missing."""
    return {"key": key, "label": label, "fmt": fmt, "figure": fig,
            "missing": None if fig is not None else missing,
            "short": None if fig is not None else
            (NOT_IN_MODEL if str(missing or "").startswith(NOT_IN_MODEL) else
             "n.m." if str(missing or "").startswith("n.m.") else "not on file")}


def _copy_of(fig, fid, label):
    """A box's own figure that restates another the payload already carries."""
    return {"id": fid, "label": label, "value": fig["value"], "unit": fig.get("unit") or "usd",
            "calc": fig.get("calc"), "steps": fig.get("steps") or
            [{"l": label, "n": fig["value"], "u": fig.get("unit") or "usd", "res": True}],
            "source_ref": fig.get("source_ref") or []}


# The LTM a document stated at the time: the deal setting
# `config/stated-ltm.json`, a list of {period_end, ebitda, revenue, kind, source_ref
# {file, page}, note}. A box shows the entry whose period_end is its LTM-to month.
STATED_LTM_FILE = "stated-ltm.json"


def stated_ltm(cfg):
    """{period_end: entry} off the deal's `config/stated-ltm.json`, beside the covenant
    spec; {} where the file is absent or unreadable. An entry with no period end or
    no EBITDA is left out."""
    paths = (cfg or {}).get("paths") or {}
    ref = paths.get("covenant_spec_path") or paths.get("collateral_map_path")
    if not ref or "/" not in str(ref):
        return {}
    got = _maybe_json(str(ref).rsplit("/", 1)[0] + "/" + STATED_LTM_FILE)
    out = {}
    for e in got if isinstance(got, list) else []:
        if isinstance(e, dict) and re.fullmatch(r"\d{4}-\d{2}", str(e.get("period_end") or "")) \
                and _num(e.get("ebitda")) is not None:
            out[e["period_end"]] = e
    return out


def stated_figure(entry, key, fid, when, stores):
    """One figure a document stated, `key` "ebitda" or "revenue", with its file and
    page, or None where the entry states none."""
    v = _num((entry or {}).get(key))
    if v is None:
        return None
    src = entry.get("source_ref") if isinstance(entry.get("source_ref"), dict) else {}
    page = src.get("page") if isinstance(src.get("page"), int) and not isinstance(src.get("page"), bool) else None
    kind = str(entry.get("kind") or "document")
    word = "EBITDA" if key == "ebitda" else "revenue"
    ref = doc_ref(f"deal_docs:{src['file']}", stores) if src.get("file") else None
    if ref is not None and page:
        ref["page"] = page
    return {"id": fid, "label": f"LTM {word} stated by the {kind} — {when}", "value": v, "unit": "usd",
            "calc": (f"LTM {word} for the twelve months to {when}, as the {kind} stated it at the time"
                     + (f", page {page}" if page else "") + "; the deal setting stated-ltm.json records it."
                     + (f" {entry['note']}" if entry.get("note") else "")),
            "steps": [{"l": f"LTM {word} stated by the {kind}, {when}", "n": v, "u": "usd", "res": True}],
            "source_ref": [ref] if ref else [],
            "kind": kind, "page": page}


def with_stated(line, ctx, key, end, pre):
    """`line` with the figure a document stated for the same twelve months beside it."""
    entry = (ctx.get("stated") or {}).get(end)
    fig = stated_figure(entry, key, f"{pre}.ltm-{'ebitda' if key == 'ebitda' else 'revenue'}-stated",
                        _stamp_label(end), ctx["stores"]) if entry else None
    if fig:
        line["stated"] = fig
    return line


# Adjusted EBITDA prints only where the deal's files or its record carry it:
# add-backs on the deal record, else the fund's own template's add-back rows, else a model row
# the package labels Adjusted EBITDA. Nothing else makes one. A row that is a margin, a growth
# rate, a ratio or a pro forma figure is not one.
ADJUSTED_ROW = re.compile(r"^adj(?:usted|\.)?\s*ebitda\b(?!.*(?:margin|growth|%|/|pro\s*forma|\bpf\b))", re.I)
NOT_ITEMISED = "the model's {row} row, as the package reports it. The files do not itemise its add-backs."


def ebitda_word(ctx):
    """The name of every box's EBITDA line: "Adjusted EBITDA" where the package reports its only
    EBITDA under that name (`ebitda_adjusted`), else "EBITDA"."""
    return "Adjusted EBITDA" if ctx.get("ebitda_adjusted") else "EBITDA"


def has_adjusted(ctx):
    """True where the deal records Adjusted EBITDA beside its EBITDA: add-backs, or a model
    row the package labels Adjusted EBITDA."""
    return bool(ctx.get("adjustments") or ctx.get("adj_row") or ctx.get("adj_why"))


def _entry_source_words(src):
    """A cited entry's source in words: "Package Q2.xlsx, IS, row 62"."""
    src = src if isinstance(src, dict) else {}
    doc = os.path.basename(str(src.get("document") or "").split(":", 1)[-1]) or None
    bits = [doc, src.get("sheet"), f"row {src['row']}" if src.get("row") else None,
            f"p. {src['page']}" if src.get("page") else None, src.get("section")]
    return ", ".join(str(b) for b in bits if b) or "the source the settings name"


def addback_source(entries):
    """Where each add-back is on file, in one line: "From the deal record: Stock-based
    compensation, Package.xlsx, IS, row 41"."""
    by = {}
    for a in entries or []:
        by.setdefault(a.get("origin") or "the deal record", []).append(
            f"{a.get('name')}, {a.get('source_words') or _entry_source_words(a.get('source'))}")
    return " · ".join(f"From {who}: " + "; ".join(said) for who, said in by.items())


def addback_sources(entries):
    """Each add-back's source in short, one line each, as its hover's Sources list prints it
   : "Stock-based compensation · Package Jun 2025, IS row 41"."""
    out = []
    for a in entries or []:
        words = a.get("source_words") or _entry_source_words(a.get("source"))
        words = re.sub(r"\.(?:xlsx|xlsm|xls|pdf|csv)\b", "", words, flags=re.I)
        out.append(f"{a.get('name')} · " + re.sub(r",\s*(row|p\.)", r" \1", words))
    return out


def addback_formula(base_label, base, entries, amounts):
    """What an Adjusted EBITDA hover prints: the EBITDA it starts from, each add-back by its
    recorded name with its amount, and its Sources list (`addback_sources`)."""
    return {"base": {"l": base_label, "n": base},
            "adds": [{"l": a.get("name"), "n": n} for a, n in zip(entries, amounts)],
            "sources": addback_sources(entries)}


def adjusted_ebitda(ctx, fid, label, ebitda, end):
    """({figure}, formula) for `ebitda` plus the deal record's add-backs over the twelve
    months to `end`, or (None, {"why"}). The formula is what the box's hover prints."""
    parts, why = adjustments_over(ctx["adjustments"], end)
    if parts is None:
        return None, {"why": why}
    total = round(ebitda["value"] + sum(p["n"] for p in parts), 2)
    fig = {"id": fid, "label": label, "value": total, "unit": "usd",
           "calc": f"{ebitda['label']} plus the add-backs over the twelve months to "
                   f"{_stamp_label(end)}. {addback_source(ctx['adjustments'])}.",
           "steps": [{"l": ebitda["label"], "n": ebitda["value"], "u": "usd", "fid": ebitda.get("id")}]
           + [dict(p, op="+") for p in parts]
           + [{"l": label, "n": total, "u": "usd", "op": "=", "res": True}],
           "source_ref": ebitda.get("source_ref") or []}
    return fig, addback_formula(ebitda["label"].split(" — ")[0], ebitda["value"], ctx["adjustments"],
                                [p["n"] for p in parts])


def event_ltm(ctx, k, date, at_close=None):
    """The LTM lines of the event dated `date`: revenue, its growth on the LTM a year
    earlier, EBITDA and, where the deal records it, Adjusted EBITDA below it, each over
    the twelve months to the month end before `date`. The deal's first
    advance reads the deal record's figures at close (`at_close`) where they are on file.
    Returns (lines, (the figure the leverage divides by or None, its name))."""
    end = _month_offset(date[:7], -1)
    when = _stamp_label(end)
    pre = f"trend-chart.event.{k}"
    word = ebitda_word(ctx)
    if at_close and at_close.get("revenue") is not None:
        eb = at_close.get("ebitda")
        fig = eb and _copy_of(eb, f"{pre}.ltm-ebitda", "EBITDA at close")
        lines = [_line("ltm_revenue", "Revenue at close",
                       _copy_of(at_close["revenue"], f"{pre}.ltm-revenue", "Revenue at close")),
                 with_stated(_line("ltm_ebitda", "EBITDA at close", fig,
                                   "the deal record states no EBITDA at close"), ctx, "ebitda", end, pre)]
        adj = None
        if has_adjusted(ctx):
            label = "Adjusted EBITDA at close"
            if not fig:
                adj, said = None, {"why": "the deal record states no EBITDA at close"}
            elif ctx.get("adjustments"):
                adj, said = adjusted_ebitda(ctx, f"{pre}.ltm-adjusted-ebitda", label, fig,
                                            str(eb.get("period") or end)[:7])
            else:
                adj, said = None, {"why": "the deal record states no Adjusted EBITDA at close"}
            lines.append(dict(_line("ltm_adj_ebitda", label, adj, said.get("why")), formula=said))
        return lines, ((adj, "Adjusted EBITDA") if adj else (fig, "EBITDA"))
    model, to_usd = ctx["model"], ctx["to_usd"]
    rev, why_rev = _model_sum(model, ctx["revenue_row"], end, to_usd, ctx["cfg"], ctx["stores"], "revenue")
    lines = [_line("ltm_revenue", "LTM revenue", rev and {
        "id": f"{pre}.ltm-revenue", "label": f"LTM revenue — {when}", "value": rev["value"],
        "unit": "usd", "calc": f"Net revenue added over the twelve months to {when}, off the "
                               f"model's {ctx['revenue_row']} row.",
        "steps": rev["steps"], "source_ref": rev["refs"]}, why_rev)]
    with_stated(lines[0], ctx, "revenue", end, pre)
    prior, why_prior = (_model_sum(model, ctx["revenue_row"], _month_offset(end, -12), to_usd,
                                   ctx["cfg"], ctx["stores"], "revenue") if rev else (None, why_rev))
    growth, why_growth = None, why_prior
    if rev and prior:
        if prior["value"] > 0:
            g = rev["value"] / prior["value"] - 1
            growth = {"id": f"{pre}.ltm-revenue-growth",
                      "label": f"LTM revenue growth — {when}", "value": g, "unit": "%",
                      "calc": f"LTM revenue to {when} over the LTM revenue a year earlier, less one.",
                      "steps": [{"l": f"LTM revenue to {when}", "n": rev["value"], "u": "usd"},
                                {"l": f"LTM revenue to {_stamp_label(_month_offset(end, -12))}",
                                 "n": prior["value"], "u": "usd", "op": "÷"},
                                {"l": "Growth", "n": g, "u": "%", "op": "=", "res": True}],
                      "source_ref": rev["refs"] + prior["refs"]}
        else:
            why_growth = "n.m.: the LTM revenue a year earlier is not above zero"
    lines.append(_line("ltm_growth", "LTM revenue growth", growth, why_growth, fmt="pct"))
    eb, why = _model_sum(model, ctx["ebitda_row"], end, to_usd, ctx["cfg"], ctx["stores"], word)
    fig = eb and {"id": f"{pre}.ltm-ebitda", "label": f"LTM {word} — {when}",
                  "value": eb["value"], "unit": "usd",
                  "calc": f"{word} added over the twelve months to {when}, off the model's "
                          f"{ctx['ebitda_row']} row, with no add-back.",
                  "steps": eb["steps"], "source_ref": eb["refs"]}
    line = with_stated(_line("ltm_ebitda", f"LTM {word}", fig, why), ctx, "ebitda", end, pre)
    if fig and ctx.get("ebitda_adjusted"):
        line["formula"] = {"note": NOT_ITEMISED.format(row=ctx["ebitda_row"])}
    lines.append(line)
    if not has_adjusted(ctx):
        return lines, (fig, word)
    label = "LTM Adjusted EBITDA"
    if ctx.get("adjustments"):
        adj, said = (adjusted_ebitda(ctx, f"{pre}.ltm-adjusted-ebitda", f"{label} — {when}", fig, end)
                     if fig else (None, {"why": why}))
    else:
        got, why_adj = (_model_sum(model, ctx["adj_row"], end, to_usd, ctx["cfg"], ctx["stores"],
                                   "Adjusted EBITDA") if ctx.get("adj_row") else (None, ctx["adj_why"]))
        adj = got and {"id": f"{pre}.ltm-adjusted-ebitda", "label": f"{label} — {when}",
                       "value": got["value"], "unit": "usd",
                       "calc": f"Adjusted EBITDA added over the twelve months to {when}, off "
                               + NOT_ITEMISED.format(row=ctx["adj_row"]),
                       "steps": got["steps"], "source_ref": got["refs"]}
        said = {"note": NOT_ITEMISED.format(row=ctx["adj_row"])} if got else {"why": why_adj}
    lines.append(dict(_line("ltm_adj_ebitda", label, adj, said.get("why")), formula=said))
    return lines, ((adj, "Adjusted EBITDA") if adj else (fig, word))


def existing_debt_label(month):
    """The existing-debt line's label at `month` ('Jun 2025')."""
    return f"Existing debt (balance sheet, net of OID) at {month}"


def existing_debt(ctx, before, pre):
    """({figure}, None) for the debt on the model's balance sheet at the month end
    `before` ('YYYY-MM'): the funded-debt rows the capital structure's check line
    adds up, net of OID, leases left out. (None, why) where the model holds no
    balance sheet for that month or the settings name no debt rows."""
    model, rows = ctx["model"], ctx["debt_rows"]
    lab = _stamp_label(before)
    if not rows:
        return None, "the settings name no balance-sheet debt rows"
    if lab not in set(getattr(model, "months", None) or []):
        first = (getattr(model, "months", None) or ["—"])[0]
        return None, f"{NOT_IN_MODEL}: the model has no balance sheet for {lab}; it starts {first}"
    vals = [(row, ctx["to_usd"](_num(model.get_line(row, month=lab, sheet="Balance Sheet"))))
            for row in rows]
    held = [(row, v) for row, v in vals if v is not None]
    if not held:
        return None, f"the model's balance sheet carries no debt row for {lab}"
    total = round(sum(v for _r, v in held), 2)
    label = existing_debt_label(lab)
    provs = [model.provenance(row, sheet="Balance Sheet", month=lab) for row, _v in held]
    return {"id": f"{pre}.existing-debt", "label": label, "value": total, "unit": "usd",
            "calc": (f"The debt on the model's balance sheet at {lab}: the funded-debt rows the "
                     "capital structure's check line adds up, leases left out. The balance sheet "
                     "carries the loans net of OID, so this sits below the principal outstanding."
                     + ("" if len(held) == len(vals) else
                        " " + _and_list([r for r, v in vals if v is None]) + " carries no figure "
                        f"for {lab} and is left out.")),
            # each row under the model's own label for it
            "steps": [{"l": f"{(pv or {}).get('label') or r}, {lab}", "n": v, "u": "usd",
                       **({"op": "+"} if i else {})} for i, ((r, v), pv) in enumerate(zip(held, provs))]
            + [{"l": label, "n": total, "u": "usd", "op": "=", "res": True}],
            "source_ref": [r for r in on_model(provs, ctx["cfg"], ctx["stores"]) if r]}, None


def event_debt(ctx, k, advances, basis, at_close=None):
    """The advance lines of one event: the debt on the balance sheet at the month end
    before it, the amount advanced, the pro forma total debt (the two added up), that
    debt over the event's LTM EBITDA (`basis`: the figure and its name, Adjusted EBITDA
    where the box has one, else EBITDA), and our loan's principal after it."""
    pre = f"trend-chart.event.{k}"
    first = advances[0]["date"]
    day = event_date_words(first)
    before = _month_offset(first[:7], -1)
    basis, word = basis
    total_adv = round(sum(a["amount"] for a in advances), 2)
    adv_fig = advances[0]["figure"] if len(advances) == 1 else {
        "id": f"{pre}.advanced", "label": f"Advanced — {day}", "value": total_adv, "unit": "usd",
        "calc": "The advances of this date added up.",
        "steps": [{"l": f"Advance, {event_date_words(a['date'])}", "n": a["amount"], "u": "usd",
                   **({"op": "+"} if i else {})} for i, a in enumerate(advances)]
        + [{"l": "Advanced", "n": total_adv, "u": "usd", "op": "=", "res": True}],
        "source_ref": [r for a in advances for r in a["figure"]["source_ref"]]}
    lines = []
    if at_close and at_close.get("total_debt") is not None:
        total = _copy_of(at_close["total_debt"], f"{pre}.total-debt", "Total debt at close")
        lines += [_line("advanced", "Advanced", adv_fig), _line("total_pf", "Total debt at close", total)]
        lev, why = at_close.get("leverage"), "the deal record states no EBITDA at close"
        if word == "EBITDA":
            lev = lev and _copy_of(lev, f"{pre}.leverage", "Debt / EBITDA at close")
        else:
            lev, why = _leverage(pre, total, basis, why, "Debt / Adjusted EBITDA at close",
                                 "Total debt at close", "Adjusted EBITDA at close")
        lines.append(_line("leverage", f"Debt / {word} at close", lev, why, fmt="x"))
    else:
        held, why_held = existing_debt(ctx, before, pre)
        lines += [_line("existing_debt", existing_debt_label(_stamp_label(before)), held, why_held),
                  _line("advanced", "Advanced", adv_fig)]
        total = held and {
            "id": f"{pre}.total-debt-pf", "label": f"Pro forma total debt — {day}",
            "value": round(held["value"] + total_adv, 2), "unit": "usd",
            "calc": f"The debt on the balance sheet at {_stamp_label(before)} plus the advance of {day}.",
            "steps": [{"l": held["label"], "n": held["value"], "u": "usd", "fid": held["id"]},
                      {"l": f"Advanced, {day}", "n": total_adv, "u": "usd", "op": "+"},
                      {"l": "Pro forma total debt", "n": round(held["value"] + total_adv, 2),
                       "u": "usd", "op": "=", "res": True}],
            "source_ref": list(held["source_ref"]) + list(adv_fig["source_ref"])}
        lines.append(_line("total_pf", "Pro forma total debt", total,
                           f"no existing debt: {why_held}" if why_held else None))
        lev, why = _leverage(pre, total, basis, "no pro forma total debt",
                             f"Pro forma debt / {word} — {day}", "Pro forma total debt",
                             f"LTM {word}")
        lines.append(_line("leverage", f"Pro forma debt / {word}", lev, why, fmt="x"))
    lines.append(loan_after_line(ctx, pre, advances, first, before, day))
    return lines


def _leverage(pre, total, basis, why_total, label, debt_words, basis_words):
    """({figure}, None) for `total` over the EBITDA figure `basis`, or (None, why)."""
    if total is None:
        return None, why_total
    if basis is None:
        return None, f"no {basis_words} for this date"
    if basis["value"] <= 0:
        return None, f"n.m.: the {basis_words} is not above zero"
    x = total["value"] / basis["value"]
    return {"id": f"{pre}.leverage-pf", "label": label, "value": x, "unit": "x",
            "calc": f"{debt_words} over the {basis_words}.",
            "steps": [{"l": debt_words, "n": total["value"], "u": "usd", "fid": total.get("id")},
                      {"l": basis_words, "n": basis["value"], "u": "usd", "op": "÷",
                       "fid": basis.get("id")},
                      {"l": label.split(" — ")[0], "n": x, "u": "x", "op": "=", "res": True}],
            "source_ref": list(total.get("source_ref") or []) + list(basis.get("source_ref") or [])}, None


def loan_after_line(ctx, pre, advances, first, before, day):
    """Our loan's principal after the advance: its principal at the month end before,
    off its schedule, plus every advance of the loan from that month end to this one."""
    loans = {}
    for a in advances:
        loans.setdefault(a["loan"], a)
    loan_steps, loan_total, loan_refs = [], 0.0, []
    for lid, a in loans.items():
        row = next((r for r in a["rows"] if r.get("month") == before), None)
        opened = bool(a["rows"]) and str(a["rows"][0].get("month") or "") >= first[:7]
        if row is None and not opened:
            loan_total = None
            break
        was = _num(loan_principal(row)) if row else 0.0
        if was is None:
            loan_total = None
            break
        added = [b for b in ctx["fundings"] if b["loan"] == lid
                 and before < b["date"][:7] <= first[:7] and b["date"] <= first]
        loan_steps.append({"l": f"{a['name']} at {_us_date(ml.month_end_iso(_stamp_label(before)))}",
                           "n": was, "u": "usd", **({"op": "+"} if loan_steps else {})})
        loan_steps += [{"l": f"Advance, {event_date_words(b['date'])}", "n": b["amount"], "u": "usd",
                        "op": "+"} for b in added]
        loan_total += was + sum(b["amount"] for b in added)
        loan_refs += [dict(r, section=f"principal_month_end, {before}")
                      for r in ctx["schedule_refs"].get(lid) or []]
    names = sorted({a["name"] for a in advances})
    who = names[0] if len(names) == 1 else "Our loans"
    loan_fig = None if loan_total is None else {
        "id": f"{pre}.loan-after", "label": f"{who} after the advance — {day}",
        "value": round(loan_total, 2), "unit": "usd",
        "calc": f"{who}: the principal at the month end before {day}, off the loan's "
                "debt-service schedule, plus the advances since.",
        "steps": loan_steps + [{"l": f"{who} after the advance", "n": round(loan_total, 2),
                                "u": "usd", "op": "=", "res": True}],
        "source_ref": loan_refs}
    return _line("loan_after", f"{who} after", loan_fig,
                 "the loan's schedule holds no month end before this advance")


def adjustments_over(entries, end):
    """The add-backs over the twelve months to `end`, one step each: an add-back stated month
    by month adds those twelve months, one stated as an LTM amount counts only where that LTM
    ends at `end`. (None, why) when one does not cover the twelve months."""
    window = [_month_offset(end, -k) for k in range(11, -1, -1)]
    parts = []
    for a in entries or []:
        a = a if isinstance(a, dict) else {}
        name = a.get("name") or "EBITDA"
        monthly = a.get("monthly")
        if not isinstance(monthly, dict):
            ltm = _num(a.get("ltm_amount"))
            if ltm is None or str(a.get("as_of") or "")[:7] != end:
                return None, (f"the {name} add-back is on file only as an LTM amount "
                              f"{_ltm_to(a)}, not for the twelve months to {_stamp_label(end)}")
            parts.append({"l": f"Add: {name}", "n": round(ltm, 2), "u": "usd"})
            continue
        got = [_num(monthly.get(m)) for m in window]
        if any(v is None for v in got):
            return None, (f"the {name} add-back states no amount for "
                          f"{_stamp_label(window[got.index(None)])}")
        parts.append({"l": f"Add: {name}", "n": round(sum(got), 2), "u": "usd"})
    return parts, None


def _ltm_to(entry):
    """ "to Jun 2025": the month an LTM add-back runs to."""
    as_of = str(entry.get("as_of") or "")
    return f"to {_stamp_label(as_of[:7])}" if re.fullmatch(r"\d{4}-\d{2}.*", as_of) else "at another date"


def loan_principal(row):
    """A schedule row's principal at its month end, every PIK added: its
    `principal_month_end`, else the month-end balance less the month's PIK, which
    the debt-service schedule adds on the next 1st. None when the row carries neither."""
    if not isinstance(row, dict):
        return None
    if _num(row.get("principal_month_end")) is not None:
        return _num(row["principal_month_end"])
    meb, pik = _num(row.get("month_end_balance")), _num(row.get("pik_accrued"))
    return None if meb is None or pik is None else round(meb - pik, 2)


# The four rows each amendment's terms table opens with, and the words that find a
# change for each in the covenant record's `changed[].target`.
AMENDMENT_TERM_ROWS = (("maturity", "Maturity date", re.compile(r"maturity", re.I)),
             ("cash", "Cash interest", re.compile(r"cash interest", re.I)),
             ("pik", "PIK", re.compile(r"\bpik\b", re.I)),
             ("liquidity", "Minimum liquidity", re.compile(r"liquidity", re.I)))
# A term's rates, multiples and amounts as the record words them, and its dates.
_TERM_TOKEN = re.compile(
    r"(?:Prime(?: Rate)?\s*\+\s*)?\d+(?:\.\d+)?%"
    r"|[≥≤<>]=?\s*\d+(?:\.\d+)?x|\b\d+(?:\.\d+)?x\b"
    r"|\$\d[\d,]*\d(?:\.\d+)?(?:\s*(?:mm|million))?")
_TERM_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December) \d{1,2}, \d{4}|\b\d{1,2}/\d{1,2}/\d{4}\b")
_ACRONYMS = re.compile(r"\b(fccr|ebitda|dscr|ltv|pik|ecf)\b", re.I)
_MON = tuple(calendar.month_abbr[1:])
_MON_RX = "(?:" + "|".join(_MON) + ")"
_LONG_DATE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|"
                        r"November|December) (\d{1,2}), (\d{4})\b")
_MONTH_WORD = re.compile(r"\b(?:January|February|March|April|June|July|August|September|Sept|"
                         r"October|November|December)\b")
_NUM_RANGE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*-\s*(\d{1,2})/(\d{1,2})/(\d{4})\b")
_NUM_DATE = re.compile(r"\b(from\s+|through\s+|resumes\s+|after\s+|ending\s+)?(\d{1,2})/(\d{1,2})/(\d{4})\b", re.I)
# Words the cell shortens. Each keeps the term's meaning: no rate, date, window or
# condition goes, and `_keeps` checks that it did not.
_SHORTER = (
    (r"\bConsolidated Total Senior Debt Leverage Ratio\b", "senior leverage"),
    (r"\b(?:Consolidated )?Fixed Charge Coverage Ratio\b", "FCCR"),
    (r"\ba Compliance Certificate evidences\s+", ""),
    (r"\bleverage[- ]toggled to (\d+(?:\.\d+)?%)", r"\1 on leverage"),
    (r"\bleverage toggle retained for the (\d+(?:\.\d+)?%) step", r"\1 on leverage kept"),
    (r"\bnew '[^']+' defined term,?\s*", ""),
    (r"\bPrime Rate\b", "Prime"),
    (r"\s*\bof (?:the )?outstanding (?:Loan )?principal\b", ""),
    (r"\s*\bat all times\b", ""),
    (r"\bfor any period\s+", ""),
    (r"\bthe fiscal month ending\s+", ""),
    (r"^\s*PIK\s+(?=\d)", ""),
    (r"(?<=%)\s+cash\b", ""),
    (r"\bplus\s+(?=\d)", "+"),
    (r"\bare not repaid by\b", "unpaid by"),
    (r"\bALL\b", "all"),
    (r"\s*→\s*", " → "),
)
# What a shortened cell must still say: each rate, multiple and amount, each year,
# and each word that bounds or conditions the term.
_KEPT_WORDS = re.compile(r"\b(?:if|unless|until|no test|floor|through|from|resumes|by|then)\b", re.I)


def _month_day(m, d, y, bound=False):
    """A record's date in the table's words: "Aug 31 2024"; a window's
    bound (`bound`) on the first or last days of its month reads "Mar 2024"."""
    m, d, y = int(m), int(d), int(y)
    if not 1 <= m <= 12:
        return None
    last = calendar.monthrange(y, m)[1]
    if bound and (d == 1 or d >= last - 1):
        return f"{_MON[m - 1]} {y}"
    return f"{_MON[m - 1]} {d} {y}"


def _range_words(m):
    """A date window "3/1/2024-9/29/2024" as "Mar–Sep 2024"; a bound that is not at the
    start or end of its month keeps its day."""
    m1, d1, y1, m2, d2, y2 = m.groups()
    y1 = y1 or y2
    a, b = (int(m1), int(d1), int(y1)), (int(m2), int(d2), int(y2))
    if not (1 <= a[0] <= 12 and 1 <= b[0] <= 12):
        return m.group(0)
    whole = a[1] <= 3 and b[1] >= calendar.monthrange(b[2], b[0])[1] - 2
    if not whole:
        return f"{_MON[a[0] - 1]} {a[1]} {a[2]}–{_MON[b[0] - 1]} {b[1]} {b[2]}"
    if a[2] == b[2]:
        return f"{_MON[a[0] - 1]} {a[2]}" if a[0] == b[0] else f"{_MON[a[0] - 1]}–{_MON[b[0] - 1]} {b[2]}"
    return f"{_MON[a[0] - 1]} {a[2]}–{_MON[b[0] - 1]} {b[2]}"


def _long_day(m):
    """A `_LONG_DATE` match, "August 31, 2024", as "Aug 31 2024"."""
    return f"{m.group(1)[:3]} {int(m.group(2))} {m.group(3)}"


def _short_dates(text):
    """Every date and date window in a term's words, in the table's short form."""
    text = _LONG_DATE.sub(_long_day, text)
    text = _MONTH_WORD.sub(lambda m: m.group(0)[:3], text)
    text = _NUM_RANGE.sub(_range_words, text)
    text = _NUM_DATE.sub(lambda m: (m.group(1) or "") + (_month_day(m.group(2), m.group(3), m.group(4),
                                                                   bool(m.group(1)))
                                                         or m.group(0)), text)
    return re.sub(rf"(?<=[A-Za-z0-9])\s*-\s*(?={_MON_RX}\b)", "–", text)


_DAY_MON_YEAR = re.compile(rf"\b(\d{{1,2}}) ({_MON_RX}) (\d{{4}})\b")


def day_dates(text):
    """Every day a record's words state, as the trend chart prints a day: "8/31/2022", "August 31, 2022" and "31 Aug 2022" read "Aug 31 2022"; a window
    "7/1-9/30/2022" reads "Jul 1 2022–Sep 30 2022". A month and the rest stay as written."""
    if not text:
        return text

    def window(m):
        m1, d1, y1, m2, d2, y2 = m.groups()
        a, b = _month_day(m1, d1, y1 or y2), _month_day(m2, d2, y2)
        return f"{a}–{b}" if a and b else m.group(0)
    text = _NUM_RANGE.sub(window, str(text))
    text = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", lambda m: _month_day(*m.groups()) or m.group(0), text)
    text = _LONG_DATE.sub(_long_day, text)
    return _DAY_MON_YEAR.sub(lambda m: f"{m.group(2)} {int(m.group(1))} {m.group(3)}", text)


def _keeps(full, short):
    """True when `short` still states every rate, multiple, amount, year and bounding
    word of `full`."""
    def said(t):
        # a year is read with its spaces kept: "Aug 31 2024" would read "Aug312024"
        return (re.findall(r"\d+(?:\.\d+)?[%x]|\$\d[\d,]*", re.sub(r"\s+", "", t)),
                set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", t)))
    def words(t):
        return [w.lower() for w in _KEPT_WORDS.findall(t)]
    (tok0, yr0), (tok1, yr1) = said(full), said(short)
    return all(tok1.count(x) >= tok0.count(x) for x in tok0) and yr0 <= yr1 and all(
        words(short).count(w) >= words(full).count(w) for w in set(words(full)))


def term_short(text):
    """A term as the terms table prints it: the record's own words, shortened and never
    cut. Dates read "Mar 2024", a window "Mar–Sep 2024", and wordy phrases their short
    form; every rate, multiple, amount, date window and condition stays. A shortening
    that would lose one of them prints the record's words instead."""
    text = re.sub(r"\s+", " ", flatten_value(text) or "").strip()
    if not text:
        return None
    if re.match(r"\s*deleted\b", text, re.I):
        return "Deleted"
    short = text
    for rx, to in _SHORTER:
        short = re.sub(rx, to, short)
    short = _short_dates(re.sub(r"\s+", " ", short).strip(" ,;"))
    return short if _keeps(text, short) else text


_SHORT_DATE = re.compile(rf"({_MON_RX})(?: (\d{{1,2}}))? (\d{{4}})|({_MON_RX})(?=–{_MON_RX}(?: \d{{1,2}})? (\d{{4}}))")
# A clause that is open at its end: a level from a date on, a deadline, a condition.
_OPEN = re.compile(r"\b(?:from|resumes|after|if|unless|until|by)\b", re.I)


def term_in_force(short, dated):
    """`short` with each clause dropped whose dated window closed before `dated` (an
    amendment's own date): "1.00x through Apr 2023" on a document of March 2024. A
    clause open at its end, or that states no date, stays; so does the last clause.
    The full words print in the pop-out."""
    if not short or not dated:
        return short
    cut = str(dated)[:7]
    parts = re.split(r"(;\s*|,\s+)(?![^(]*\))", short)
    kept = []
    for k in range(0, len(parts), 2):
        clause = parts[k]
        months = [f"{m.group(3) or m.group(5)}-{_MON.index(m.group(1) or m.group(4)) + 1:02d}"
                  for m in _SHORT_DATE.finditer(clause)]
        past = months and max(months) < cut and not _OPEN.search(clause)
        if not past or (k == len(parts) - 1 and not kept):
            kept.append((parts[k - 1] if k and kept else "") + clause)
    return "".join(kept).strip(" ;,") or short


def term_gist(text):
    """A change outside the terms table as one line under it: the rates, multiples or
    amounts its words state outside brackets, up to three, else those inside them, else
    its dates, else the words cut short. The full words print in the pop-out."""
    text = flatten_value(text) or ""
    if not text:
        return None
    if re.match(r"\s*deleted\b", text, re.I):
        return "Deleted"
    bare = re.sub(r"\([^)]*\)", " ", text)
    for rx, within in ((_TERM_TOKEN, bare), (_TERM_TOKEN, text), (_TERM_DATE, text)):
        found = list(dict.fromkeys(m.group(0).strip() for m in rx.finditer(within)))
        if found:
            return " / ".join(found[:3]) + (" …" if len(found) > 3 else "")
    cut = re.split(r"[;(]", text)[0].strip()
    return cut if len(cut) <= 32 else cut[:30].rstrip() + "…"


def _term_name(target, names):
    """A change's row name: the covenant's own name, else its target in plain words. A
    target that replaces one covenant with others ("a → b / c") is named by the new."""
    if target in names:
        return str(names[target]).split(" (")[0].split(" --")[0].strip()
    replaced = "→" in target
    said = re.split(r"\s\(", target.split("→")[-1].strip())[0].replace("_", " ").strip()
    said = said.title() if replaced else said[:1].upper() + said[1:]
    return _ACRONYMS.sub(lambda m: m.group(0).upper(), said)


def _changed_rows(entry, spec):
    """The rows one amendment changed, by row key: {key: {name, before, after, change,
    section, page}}, and its other changes as lines of text. A change naming both cash
    interest and PIK splits at its ';'. A financial covenant's key is its id; a change
    that replaces one covenant with others ("a → b / c") keeps the old id's key. The
    Change column reads the record's full words; the cells read them shortened."""
    names = {c.get("id"): c.get("name") for c in (spec or {}).get("covenants") or []
             if isinstance(c, dict) and c.get("id")}
    rows, other = {}, []
    for ch in (entry or {}).get("changed") or []:
        if not isinstance(ch, dict):
            continue
        target = flatten_value(ch.get("target")) or ""
        before, after = flatten_value(ch.get("from")), flatten_value(ch.get("to"))
        after = _same_as(before, after)
        ref = ch.get("agreement_ref") if isinstance(ch.get("agreement_ref"), dict) else {}
        cite = {"section": flatten_value(ref.get("section")),
                "page": ref.get("page") if isinstance(ref.get("page"), int) else None}
        hits = [key for key, _n, rx in AMENDMENT_TERM_ROWS if rx.search(target)]

        def row(b, a, **more):
            dated = (entry or {}).get("date")
            return dict(cite, before=term_in_force(term_short(b), dated),
                        after=term_in_force(term_short(a), dated),
                        change=change_words(b, a, len(more.get("new_ids") or [])), **more)
        if len(hits) > 1 and "cash" in hits and "pik" in hits:
            for key, part in (("cash", 0), ("pik", 1)):
                b, a = ((before or "").split(";"), (after or "").split(";"))
                rows[key] = row(b[part] if part < len(b) else before, a[part] if part < len(a) else after)
            continue
        if len(hits) == 1:
            rows[hits[0]] = row(before, after)
        elif str(ch.get("what") or "") == "covenant" and not hits:
            key = re.split(r"[\s(]", target.split("→")[0].strip())[0].lower()
            rows[key] = row(before, after, name=_term_name(target, names), new_ids=_new_ids(target))
        else:
            other.append({"what": _term_name(target, {}), "text": day_dates(term_gist(after)) or "changed"})
    return rows, other


def _new_ids(target):
    """The covenant ids a replacing change starts ("a → b / c" gives b and c)."""
    _old, arrow, new = target.partition("→")
    return [re.split(r"[\s(]", p.strip())[0].lower() for p in new.split("/") if p.strip()] if arrow else []


# A value that says a term is not in force: no row prints for a covenant then. A "no
# test" window is a holiday in a covenant still in force.
_NOT_IN_FORCE = re.compile(r"^\s*(?:n/?a|none|no\b(?!\s+test\b)|—|-|deleted\b)", re.I)
_LEVEL = re.compile(r"(\d+(?:\.\d+)?)(%|x\b)")
# A clause that sets a term only on a condition: "if", "unless", or "until" something
# other than a date.
_CONDITION = re.compile(rf"\b(?:if|unless)\b|\buntil\s+(?!\d|{_MON_RX}|the\s+(?:\w+\s+){{1,3}}Date\b)", re.I)


def _same_as(before, after):
    """`after` with a leading "same," spelled out as `before`'s words."""
    m = re.match(r"\s*same\s*[,;]\s*", after or "", re.I)
    return f"{before}; {after[m.end():]}" if m and before else after


def _clauses(text):
    """A term's words outside brackets, split at each ';' and ', ' (never inside an amount)."""
    return [c.strip() for c in re.split(r";|,\s", re.sub(r"\([^)]*\)", " ", text or "")) if c.strip()]


def _levels(text):
    """The rates or multiples a term sets, in order, each once in a row: those outside
    brackets, a "no test" window and a condition, else those inside brackets."""
    out, held = [], False
    for c in _clauses(text):
        held = held and bool(re.match(r"then\b", c, re.I))
        if re.search(r"\bno test\b", c, re.I) or held:
            continue
        cond = _CONDITION.search(c)
        if cond:
            # "8.00% if …" sets nothing until it happens; "2.50% until …, then 1.00%"
            # sets 2.50% now and 1.00% on the condition
            held = True
            c = c[:cond.start()] if cond.group(0).lower().startswith("until") else ""
        out += [(float(v), u) for v, u in _LEVEL.findall(c)]
    if not out and text:
        out = [(float(v), u) for inner in re.findall(r"\(([^)]*)\)", text) for v, u in _LEVEL.findall(inner)]
    units = {u for _v, u in out}
    if len(units) > 1:
        out = [x for x in out if x[1] == "%"]
    return [x for k, x in enumerate(out) if k == 0 or x != out[k - 1]]


def _holidays(text):
    """The "no test" windows a term's words state, each in the table's short form."""
    found = re.findall(r"\bno test\s+([^;,]+)", text or "", re.I)
    return {w.strip() for f in found for w in re.split(r"\s*(?:&|\band\b)\s*", _short_dates(f)) if w.strip()}


def _conditions(text):
    """The clauses of a term that set it only on a condition, in the table's short form."""
    return {term_short(c) for c in _clauses(text) if _CONDITION.search(c)}


def _level(v):
    return f"{v[0]:.2f}{v[1]}"


def _level_words(l0, l1):
    """How the levels a term sets moved."""
    if len(l0) == 1 and len(l1) == 1:
        gap = l1[0][0] - l0[0][0]
        sign = "+" if gap > 0 else "−"
        if l1[0][1] == "x":
            return f"{sign}{abs(gap):.2f}x"
        # a move of a point or more reads in points, one under a point in basis points
        return f"{sign}{abs(gap) * 100:.0f} bp" if abs(gap) < 1 else f"{sign}{abs(gap):g} points"
    if l1[0] == l0[-1]:
        vals = [v for v, _u in l1]
        way = "down" if vals == sorted(vals, reverse=True) else "up" if vals == sorted(vals) else None
        return f"Steps {way} to {_level(l1[-1])}" if way else f"Steps to {_level(l1[-1])}"
    return f"{_level(l0[-1])} → {_level(l1[0])}" + (f", steps to {_level(l1[-1])}" if l1[-1] != l1[0] else "")


def _as_date(text):
    """The first date a term's words state, or None."""
    for m in _TERM_DATE.finditer(text or ""):
        for fmt in ("%B %d, %Y", "%m/%d/%Y"):
            try:
                return datetime.datetime.strptime(m.group(0), fmt).date()
            except ValueError:
                continue
    return None


def change_words(before, after, split=0):
    """The Change column: a few words for what the amendment did to a term, read off the
    record's full words. Each part it changed is named: the level, a new "no test"
    window ("test holiday"), a new condition ("contingent step-up" where it adds a
    rate). "Unchanged" only when both say the same. `split` counts the covenants a
    replacing change starts. A side the record leaves blank states nothing: no `to`
    reads "Amended", never a direction."""
    before = before if before and before.strip() else None
    if not (after and after.strip()):
        return "Amended" if before is not None else "Not on file"
    if re.sub(r"\s+", " ", str(before or "")).strip().lower() == \
            re.sub(r"\s+", " ", after).strip().lower():
        return "Unchanged"
    if re.match(r"\s*deleted\b", after, re.I):
        return "Removed"
    if before is None or _NOT_IN_FORCE.match(before):
        return "New"
    if split > 1:
        return f"Split into {split} covenants"
    l0, l1 = _levels(before), _levels(after)
    if not l0 and not l1:
        d0, d1 = _as_date(before), _as_date(after)
        if d0 and d1 and d0 != d1:
            months = (d1.year - d0.year) * 12 + d1.month - d0.month
            word = "Extended" if months > 0 else "Shortened"
            n = abs(months)
            return f"{word} {n // 12} year{'s' if n // 12 > 1 else ''}" if n % 12 == 0 else \
                f"{word} {n} month{'s' if n > 1 else ''}"
        return "Amended"
    parts = []
    if ("prime" in before.lower()) != ("prime" in after.lower()):
        parts.append("Now floating" if "prime" in after.lower() else "Now fixed")
    elif l0 and l1 and l0 != l1:
        parts.append(_level_words(l0, l1))
    if _holidays(after) - _holidays(before):
        parts.append("test holiday")
    new = _conditions(after) - _conditions(before)
    if new:
        parts.append("contingent step-up" if any(re.search(r"\+\s*\d", c) for c in new)
                     else "new condition")
    if not parts and term_short(before) == term_short(after):
        return "Unchanged"   # the same term, reworded ("10.00%" and "10.00% of outstanding principal")
    words = ", ".join(parts) or "Amended"
    return words[:1].upper() + words[1:]


def _spec_value(key, spec, dated):
    """A term's value in force at `dated` off the covenant record itself, for a row no
    amendment changed: the liquidity covenant's threshold schedule, or a financial
    covenant's threshold. None where the record states none."""
    for c in (spec or {}).get("covenants") or []:
        if not isinstance(c, dict):
            continue
        if (key == "liquidity" and re.search(r"liquidity", str(c.get("id") or ""), re.I)) or c.get("id") == key:
            sched = [s for s in c.get("threshold_schedule") or [] if isinstance(s, dict)
                     and str(s.get("effective") or "") <= str(dated or "")]
            v = _num(sched[-1].get("value")) if sched else _num(c.get("threshold"))
            if v is None:
                return None
            if key == "liquidity" and v < 1:
                return f"{v * 100:.2f}%"
            op = "≥" if str(c.get("primitive") or "").startswith("min") else "≤"
            return f"{op} {v:.2f}x"
    return None


def amendment_terms_chain(entries, spec, names=None):
    """Each amendment's terms table, the chain read as one: {rows: [{name, before,
    after, changed, change, source}], other: [{what, text}]} per entry, None for an
    entry not read into the covenant record. `entries` run oldest first. Every row
    prints its value before and after the document. A row the document did not change
    reads the value in force: the last earlier change's new value, else the next later
    change's old one, else the covenant record's own threshold at the date. `source`
    names where the value was read, or what was searched for a value not on file.
    The four fixed rows print on every amendment; a financial covenant prints where it
    is in force."""
    names = names or [None] * len(entries)
    per = [_changed_rows(e, spec) if isinstance(e, dict) else None for e in entries]
    started = {i for p in per if p for r in p[0].values() for i in r.get("new_ids") or []}
    keys = [key for key, _n, _rx in AMENDMENT_TERM_ROWS]
    for p in per:
        for key in (p[0] if p else {}):
            if key not in keys:
                keys.append(key)
    for c in (spec or {}).get("covenants") or []:
        cid = c.get("id") if isinstance(c, dict) else None
        if cid and c.get("primitive") and cid not in keys and cid not in started \
                and not re.search(r"liquidity", cid, re.I):
            keys.append(cid)
    fixed = {key: name for key, name, _rx in AMENDMENT_TERM_ROWS}
    spec_names = {c.get("id"): c.get("name") for c in (spec or {}).get("covenants") or []
                  if isinstance(c, dict) and c.get("id")}
    searched = ("searched the covenant record's amendments_reflected changes, its covenant "
                "thresholds and the documents they cite: none states it at this date")
    out = []
    for k, entry in enumerate(entries):
        if per[k] is None:
            out.append(None)
            continue
        rows = []
        for key in keys:
            got = per[k][0].get(key)
            name = fixed.get(key) or (got or {}).get("name")
            if got:
                src = {"document": names[k], "section": got.get("section"), "page": got.get("page")}
                rows.append({"name": name, "before": got["before"], "after": got["after"],
                             "changed": got["change"] != "Unchanged", "change": got["change"],
                             "source": src})
                continue
            prev = next((j for j in range(k - 1, -1, -1) if per[j] and key in per[j][0]), None)
            nxt = next((j for j in range(k + 1, len(entries)) if per[j] and key in per[j][0]), None)
            if prev is not None:
                was, j, side = per[prev][0][key]["after"], prev, "as amended by"
            elif nxt is not None:
                was, j, side = per[nxt][0][key]["before"], nxt, "in force until"
            else:
                was, j, side = _spec_value(key, spec, (entry or {}).get("date")), None, None
            name = name or (per[j][0][key].get("name") if j is not None else None) \
                or str(spec_names.get(key) or key).split(" (")[0].split(" --")[0].strip()
            if key not in fixed and (was is None or _NOT_IN_FORCE.match(was)):
                continue
            src = ({"document": names[j], "section": per[j][0][key].get("section"),
                    "page": per[j][0][key].get("page"), "as": side} if j is not None else
                   {"document": "the covenant record's thresholds"} if was is not None else
                   {"searched": searched})
            rows.append({"name": name, "before": was, "after": was, "changed": False,
                         "change": "Unchanged" if was is not None else "Not on file", "source": src})
        out.append({"rows": rows, "other": per[k][1]})
    return out



def trend_events(axis, amendments, fundings, ctx):
    """Every amendment, waiver and advance the chart boxes, oldest first, each with
    the column it falls in (`index`, None outside the window) and its lines. An
    advance up to FUNDED_WITH_DAYS after an amendment is that amendment's funding and
    shares its box. `amendments` are `amendment_callouts`' records, each kept by its
    position `amendment`."""
    stamps = [_stamp(mo) for mo in axis]
    events = []
    for k, a in enumerate(amendments):
        if not a.get("dated"):
            continue
        events.append({"kind": "waiver" if str(a.get("label") or "").startswith("W") else "amendment",
                       "label": a.get("label") or "A", "date": str(a["dated"])[:10],
                       "name": a.get("name"), "amendment": k, "advances": [],
                       "terms": a.get("terms")})
    for f in fundings:
        host = next((e for e in events if e["kind"] != "advance"
                     and 0 <= _days_after(e["date"], f["date"]) <= FUNDED_WITH_DAYS), None)
        if host is None:
            host = next((e for e in events if e["kind"] == "advance" and e["date"] == f["date"]), None)
        if host is None:
            first = f is fundings[0]
            host = {"kind": "advance", "label": "Initial advance" if first else "Advance",
                    "date": f["date"], "name": None, "amendment": None, "advances": [],
                    "terms": None}
            events.append(host)
        host["advances"].append(f)
    events.sort(key=lambda e: (e["date"], e["kind"] == "advance"))
    for k, e in enumerate(events):
        st = e["date"][:7]
        e["k"] = k
        e["index"] = next((i for i, s in enumerate(stamps) if s == st), None)
        e["date_words"] = event_date_words(e["date"])
        close = ctx["at_close"] if fundings and e["advances"] and e["advances"][0] is fundings[0] else None
        lines, basis = event_ltm(ctx, k, e["date"], close)
        if e["advances"]:
            lines += event_debt(ctx, k, e["advances"], basis, close)
        if e["advances"] and e["kind"] != "advance":
            # an amendment's box prints the day its advance funded beside the amount
            days = dict.fromkeys(event_date_words(a["date"]) for a in e["advances"])
            for ln in lines:
                if ln["key"] == "advanced":
                    ln["date"] = ", ".join(days)
        e["lines"] = lines
        guess = next((a for a in e["advances"] if a["estimated"]), None)
        e["date_note"] = guess and (f"Shown at {event_date_words(guess['date'])}, the date the "
                                    "record holds in its place")
        e["advances"] = [{"date": a["date"], "date_words": event_date_words(a["date"]),
                          "amount": a["amount"], "name": a["name"],
                          "note": day_dates(a["note"]), "estimated": a["estimated"], "figure": a["figure"]}
                         for a in e["advances"]]
    return events


def adjusted_basis(model, cfg, sections, ebitda_row):
    """Where the deal records Adjusted EBITDA, the first of:
    `adjustments`, the add-backs on the deal record (`capital_structure.ebitda_adjustments`),
    else the fund's own template's add-back rows the capital structure read; `adj_row`, a
    model Income Statement row the package labels Adjusted EBITDA; `ebitda_adjusted`, the
    chart's own EBITDA row so labelled. Two such model rows name no row: `adj_why` says
    which, and every Adjusted EBITDA line prints as not on file. All empty: the deal has no
    Adjusted EBITDA, and no box prints one."""
    said = [dict(a, origin="the deal record")
            for a in (cfg.get("capital_structure") or {}).get("ebitda_adjustments") or []
            if isinstance(a, dict)]
    seated = (sections.get("capital_structure") or {}).get("tranches") or {}
    seated = seated.get("ebitda_adjustments") if isinstance(seated, dict) else None
    # the template's own EBITDA (`base`) starts its build and is no add-back
    pm = [{"name": p.get("name"), "ltm_amount": p.get("value"), "as_of": p.get("as_of"),
           "source_words": p.get("source_words"), "origin": "the fund's own template"}
          for p in seated or [] if isinstance(p, dict) and not p.get("base") and p.get("value") is not None]
    if said or pm:
        return {"adjustments": said or pm, "adj_row": None, "adj_why": None, "ebitda_adjusted": False}
    own = ml.norm_label(ebitda_row)
    rows = [(model.provenance(k) or {}).get("label") or k
            for k in (getattr(model, "sheets", None) or {}).get("Income Statement") or {}
            if ADJUSTED_ROW.search(k) and k != own]
    return {"adjustments": None, "adj_row": rows[0] if len(rows) == 1 else None,
            "adj_why": (f"the model holds {len(rows)} rows labelled Adjusted EBITDA ({_and_list(rows)}), "
                        "so none is read") if len(rows) > 1 else None,
            "ebitda_adjusted": bool(ADJUSTED_ROW.search(own))}


def trend_event_context(model, chart, cfg, stores, unit, sections, fundings, schedules=None):
    """What `trend_events` reads: the model and its rows, the deal's Adjusted EBITDA
    (`adjusted_basis`), the balance-sheet debt rows the capital structure's check line adds
    up, each loan's schedule file and the deal record's figures at close."""
    figs = {f.get("id"): f for sec in ("income_review", "snapshot_leverage")
            for f in (sections.get(sec) or {}).get("figures") or [] if isinstance(f, dict)}
    debt_rows = ((sections.get("snapshot_leverage") or {}).get("debt_rows") or {}).get("total") or []
    ebitda_row = (chart["series"].get("ebitda") or {}).get("row")
    close = {key: figs.get(f"leverage.{key}.at_close") for key in ("revenue", "ebitda", "total_debt")}
    close["leverage"] = figs.get("leverage.total_to_ebitda.at_close")
    schedule_refs = {}
    for loan in (schedules or {}).get("loans") or []:
        got = ml.parse_store_path(loan.get("schedule"))
        if got:
            schedule_refs[str(loan.get("loan") or "")] = [{"store": got[0], "path_in_store": got[1]}]
    return {"model": model, "cfg": cfg, "stores": stores,
            "to_usd": (lambda v: v) if unit is None else unit.to_dollars,
            "revenue_row": (chart["series"].get("net_revenue") or {}).get("row"),
            "ebitda_row": ebitda_row, **adjusted_basis(model, cfg, sections, ebitda_row),
            "debt_rows": [str(r) for r in debt_rows], "fundings": fundings,
            "stated": stated_ltm(cfg),
            "schedule_refs": schedule_refs,
            "at_close": close if close.get("revenue") or close.get("total_debt") else None}


# The lines a month's hover prints with their change on a year earlier.
YOY_LINES = (("net_revenue", "Net revenue"), ("ebitda", "EBITDA"),
             ("adj_ebitda", "Adjusted EBITDA"), ("ebitda_margin", "EBITDA margin"))


def trend_yoy(axis, ctx, published):
    """Each month's change on the same month a year earlier, for each line the hover
    prints: net revenue, EBITDA, Adjusted EBITDA where the deal records it, and
    the EBITDA margin. A money line's month is {"prior": the same month a year earlier,
    "change": dollars, "pct": percent, or None where the earlier month is not above zero};
    the margin's is {"prior", "change": points}. A month is None where either month has
    no figure."""
    model, to_usd, cfg, stores = ctx["model"], ctx["to_usd"], ctx["cfg"], ctx["stores"]
    held = set(getattr(model, "months", None) or [])

    def from_row(row):
        def at(mo):
            v = to_usd(_num(model.get_line(row, month=mo))) if row and mo in held else None
            return None if v is None else (v, [model.provenance(row, month=mo)])
        return at

    ebitda_at = from_row(ctx["ebitda_row"])

    def adjusted_at(mo):
        if not ctx.get("adjustments"):
            return from_row(ctx["adj_row"])(mo) if ctx.get("adj_row") else None
        got, adds = ebitda_at(mo), month_adjustments(ctx["adjustments"], _stamp(mo))
        return None if got is None or adds is None else (round(got[0] + sum(adds), 2), got[1])

    def margin_at(mo):
        f = (published or {}).get(f"trend.{_slug('ebitda_margin')}.{_stamp(mo)}")
        return None if not f or f.get("value") is None else (f["value"], [])

    lines = {"net_revenue": from_row(ctx["revenue_row"]), "ebitda": ebitda_at,
             "adj_ebitda": adjusted_at if has_adjusted(ctx) else None, "ebitda_margin": margin_at}
    out = {}
    for key, word in YOY_LINES:
        at = lines[key]
        if at is None:
            continue
        slug = "revenue" if key == "net_revenue" else _slug(key)
        months = []
        for mo in axis:
            st = _stamp(mo)
            was = _stamp_label(_month_offset(st, -12)) if st else None
            now, then = (at(mo), at(was)) if was else (None, None)
            if now is None or then is None:
                months.append(None)
                continue
            (now_v, now_r), (was_v, was_r) = now, then
            refs = on_model(now_r + was_r, cfg, stores) if now_r or was_r else []
            # the same month a year earlier, as the hover prints it
            prior = {"id": f"trend-chart.{slug}-prior.{st}", "label": f"{word} a year earlier — {mo}",
                     "value": was_v, "unit": "%" if key == "ebitda_margin" else "usd",
                     "calc": f"{word} for {was}, the same month a year earlier."
                             + (f" The three-statement figure trend.{slug}.{_stamp(was)}." if key == "ebitda_margin" else ""),
                     "source_ref": on_model(was_r, cfg, stores) if was_r else []}
            if key == "ebitda_margin":
                pts = (now_v - was_v) * 100
                months.append({"change": {
                    "id": f"trend-chart.{slug}-yoy.{st}", "label": f"{word} change on a year earlier — {mo}",
                    "value": pts, "unit": "pts",
                    "calc": f"{word} for {mo} less {word} for {was}, in percentage points: "
                            f"the three-statement figures trend.{slug}.{st} and "
                            f"trend.{slug}.{_stamp(was)}.",
                    "steps": [{"l": f"{word}, {mo}", "n": now_v, "u": "%"},
                              {"l": f"{word}, {was}", "n": was_v, "u": "%", "op": "−"},
                              {"l": "Change in points", "n": pts, "u": "pts", "op": "=", "res": True}],
                    "source_ref": refs}, "pct": None, "prior": prior})
                continue
            d = round(now_v - was_v, 2)
            change = {"id": f"trend-chart.{slug}-yoy-change.{st}",
                      "label": f"{word} change on a year earlier — {mo}", "value": d, "unit": "usd",
                      "calc": f"{word} for {mo} less {word} for {was}.",
                      "steps": [{"l": f"{word}, {mo}", "n": now_v, "u": "usd"},
                                {"l": f"{word}, {was}", "n": was_v, "u": "usd", "op": "−"},
                                {"l": "Change on a year earlier", "n": d, "u": "usd", "op": "=", "res": True}],
                      "source_ref": refs}
            pct = None
            if was_v > 0:
                g = now_v / was_v - 1
                pct = {"id": f"trend-chart.{slug}-yoy.{st}", "label": f"{word} vs a year earlier — {mo}",
                       "value": g, "unit": "%",
                       "calc": f"{word} for {mo} over {word} for {was}, less one.",
                       "steps": [{"l": f"{word}, {mo}", "n": now_v, "u": "usd"},
                                 {"l": f"{word}, {was}", "n": was_v, "u": "usd", "op": "÷"},
                                 {"l": "Change on a year earlier", "n": g, "u": "%", "op": "=", "res": True}],
                       "source_ref": refs}
            months.append({"prior": prior, "change": change, "pct": pct})
        out[key] = months
    return out


def month_adjustments(entries, st):
    """Each add-back the deal states for month `st`, in order, or None where any of them
    states none for it."""
    adds = [_num(a["monthly"].get(st)) if isinstance(a, dict) and isinstance(a.get("monthly"), dict)
            else None for a in entries or []]
    return None if any(v is None for v in adds) else adds


def adjusted_months(axis, ebitda, ctx):
    """Each month's Adjusted EBITDA and what its hover prints: ([figure or None], [formula]).
    Off add-backs, the month's EBITDA plus each one stated for the month; off a model row the
    package labels Adjusted EBITDA, that row. A month neither covers is None, its formula
    {"why"}."""
    entries, row, model = ctx.get("adjustments"), ctx.get("adj_row"), ctx.get("model")
    held = set(getattr(model, "months", None) or [])
    source = addback_source(entries)
    figs, formulas = [], []
    for mo, eb in zip(axis, ebitda or []):
        st = _stamp(mo)
        if not entries and not row:
            figs.append(None)
            formulas.append({"why": ctx["adj_why"]})
            continue
        if row:
            v = ctx["to_usd"](_num(model.get_line(row, month=mo))) if mo in held else None
            if v is None:
                figs.append(None)
                formulas.append({"why": f"the model's {row} row carries no figure for {mo}"})
                continue
            figs.append({"id": f"trend-chart.adj-ebitda.{st}", "label": f"Adjusted EBITDA — {mo}",
                         "value": v, "unit": "usd", "calc": f"Adjusted EBITDA for {mo}: "
                         + NOT_ITEMISED.format(row=row),
                         "steps": [{"l": f"Adjusted EBITDA, {mo}", "n": v, "u": "usd", "res": True}],
                         "source_ref": on_model([model.provenance(row, month=mo)], ctx["cfg"], ctx["stores"])})
            formulas.append({"note": NOT_ITEMISED.format(row=row)})
            continue
        adds = month_adjustments(entries, st)
        if eb is None or adds is None:
            figs.append(None)
            formulas.append({"why": f"the model carries no EBITDA for {mo}" if eb is None
                             else month_gap(entries, st)})
            continue
        total = round(eb + sum(adds), 2)
        figs.append({"id": f"trend-chart.adj-ebitda.{st}", "label": f"Adjusted EBITDA — {mo}",
                     "value": total, "unit": "usd",
                     "calc": f"EBITDA for {mo} plus that month's add-backs. {source}.",
                     "steps": [{"l": f"EBITDA, {mo}", "n": eb, "u": "usd"}]
                     + [{"l": f"Add: {a.get('name')}", "n": v, "u": "usd", "op": "+"}
                        for a, v in zip(entries, adds)]
                     + [{"l": f"Adjusted EBITDA, {mo}", "n": total, "u": "usd", "op": "=", "res": True}],
                     "source_ref": []})
        formulas.append(addback_formula("EBITDA", eb, entries, adds))
    return figs, formulas


def month_gap(entries, st):
    """Why the add-backs give month `st` no Adjusted EBITDA: the first one that states no
    amount for it."""
    for a in entries or []:
        if not isinstance(a.get("monthly"), dict):
            return (f"the {a.get('name')} add-back is on file only as an LTM amount {_ltm_to(a)}, "
                    "not month by month")
        if _num(a["monthly"].get(st)) is None:
            return f"the {a.get('name')} add-back states no amount for {_stamp_label(st)}"
    return "no add-back states this month"


def trend_boxes(axis, chart, amendments, fundings, ctx, published):
    """The chart's boxes off the context: each event's box, the name of its EBITDA line, each
    month's change on a year earlier and, where the deal records it, each month's Adjusted
    EBITDA with its hover."""
    out = {"events": trend_events(axis, amendments, fundings, ctx), "event_ebitda": ebitda_word(ctx),
           "yoy": trend_yoy(chart["months"], ctx, published)}
    if ctx.get("ebitda_adjusted"):
        out["ebitda_formula"] = {"note": NOT_ITEMISED.format(row=ctx["ebitda_row"])}
    if has_adjusted(ctx):
        out["adj_ebitda"], out["adj_formula"] = adjusted_months(
            chart["months"], (chart["series"].get("ebitda") or {}).get("values"), ctx)
    return out


# ------------------------------------------------------------------ statement tables
STATEMENT_SHEETS = [
    ("Income Statement", "income_review", True),
    ("Balance Sheet", "balance_review", False),
    ("Cash Flow Statement", "cashflow_review", True),
]


# The statement layout the build writes ends with the plugin's own working area:
# the EBITDA bridge, the covenant inputs, the balance check and our own exposure
# line. Those rows exist for the engines, and a reader who meets them reads a
# tool's scratch pad in the middle of a financial statement. They are named by the
# build's layout contract, in the plugin's own words, so matching them names no
# borrower's account.
WORKING_HEADERS = ("ebitda bridge", "covenant inputs", "memo checks",
                   "balance check", "our exposure")

# The one working row a reader needs, because it is the figure every covenant is
# measured on and the memo cites it by name.
WORKING_KEEP = ("ebitda (covenant bridge)", "ebitda")

# The memo's own names for rows whose model names are ledger long-forms. Standard
# accounting phrases only — nothing here is a borrower's private vocabulary — and
# every rewrite keeps the model's own name in the row's method note.
FINANCE_LABEL_REWRITES = [
    (r"(?i)^net cash provided by or \(used in\) operating activities$",
     "Operating cash flow"),
    (r"(?i)^net cash provided by or \(used in\) financing activities$", "Financing"),
    (r"(?i)^net increase or \(decrease\) in cash$", "Net change in cash"),
    (r"(?i)^accrued expenses\s*[-–—]?\s*lt$", "Accrued expenses — long term"),
    (r"(?i)^prepaid expenses and other current assets$",
     "Prepaid and other current assets"),
    (r"(?i)costs and estimated earnings in excess of billings",
     "Costs in excess of billings"),
    (r"(?i)billings in excess of costs and estimated earnings",
     "Billings in excess of costs"),
    (r"(?i), net of .+$", ", net"),
    (r",\s+&", " &"),
]


def finance_label(label):
    """A row's printed name, with the ledger long-forms said the short way."""
    s = str(label or "")
    for pat, repl in FINANCE_LABEL_REWRITES:
        s = re.sub(pat, repl, s)
    return s.strip() or str(label or "")

# Rows of the cash-flow statement that state a POSITION rather than a movement. The
# year-to-date column adds a row's months up, which is right for a flow and nonsense
# for a balance -- five months of closing cash added together is not the cash.
# Matched as prefixes: borrowers write "Cash, end of period" and "Cash at the end
# of the period" for the same row.
POSITION_ROWS = ("cash, beginning", "cash, end", "cash at the beginning",
                 "cash at the end")


def statement_rows(model, sheet):
    """Every row of one statement, in the order the statement itself has them,
    each marked body or working.

    A statement read out of order is not a statement: revenue below net income, or
    a cash flow opening on inventory, costs a reader the shape they use to read it.
    The workbook already holds the borrower's own order, so that is the order shown
    — down to where the plugin's own working area begins. Working rows are returned
    rather than dropped, because a few of them ARE the statement: the EBITDA bridge
    holds the interest, tax and depreciation detail the body states only in
    aggregates, and the curation step adopts a working row wherever the arithmetic
    proves it belongs.
    """
    meta = model._meta.get(sheet) or {}
    ordered = sorted(((row_no, orig) for row_no, orig in meta.values()),
                     key=lambda pair: pair[0])
    out, in_working = [], False
    for row_no, orig in ordered:
        low = str(orig or "").strip().lower()
        # A build writes the bridge under a header of its own -- "EBITDA bridge",
        # or just "EBITDA:" with the layout's colon.
        if any(h in low for h in WORKING_HEADERS) or re.fullmatch(r"ebitda\s*:", low):
            in_working = True
        out.append((orig, row_no, in_working))
    return out


def plain_row_label(label):
    """A model row's name as a reader says it, with the bookkeeping code left out.

    A borrower numbers the groups in its chart of accounts, so the model carries rows
    called "Total - 12000 - Accounts Receivable". The number is the borrower's own
    filing system: it tells a fund analyst nothing and it makes a table of eleven
    rows hard to read. The row the figure was read from is still named in the
    figure's own note, so nothing is lost by keeping it off the page.
    """
    s = re.sub(r"\s*\b\d{4,6}\b\s*-\s*", " ", str(label or ""))
    s = re.sub(r"\s+-\s+", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -") or str(label or "")


def _has_ledger_code(label):
    return bool(re.search(r"\b\d{4,6}\b", str(label or "")))


def _fold_aliases(entries):
    """One row per figure, where the model carries the same figure twice.

    A chart of accounts usually holds both the ledger group total and the statement
    subtotal over it -- "Total - 12000 - Accounts Receivable" on row 27 and "Total
    Accounts Receivable" on row 28 -- and both carry the identical amount every
    month. Printed as two rows they read as two different receivables balances and
    add up to twice the real one in the reader's head. Identical every month means
    one figure, so one row is shown, the plainer name is the one kept, and the other
    name is stated in the row's note so the trail back to the model is unbroken.
    """
    groups, order = {}, []
    for i, e in enumerate(entries):
        sig = (tuple(e["cells"]), e.get("ytd"))
        if sig not in groups:
            groups[sig] = []
            order.append(sig)
        groups[sig].append((i, e))
    out = []
    for sig in order:
        grp = groups[sig]
        # Keep the row the borrower already names in plain words, so the note names
        # the coded twin rather than restating the row's own printed name; then the
        # shortest name; then whichever the account list names first.
        _i, keep = min(grp, key=lambda pair: (_has_ledger_code(pair[1]["label"]),
                                              len(plain_row_label(pair[1]["label"])),
                                              pair[0]))
        others = [e["label"] for _j, e in grp if e is not keep]
        if others:
            keep["method"] += (" The borrower's own account list carries the same "
                               "amount under "
                               + ", ".join(f'"{o}"' for o in others) + ".")
        out.append(keep)
    return out


def _display_labels(entries):
    """The name each row is printed under: plain where that is unambiguous.

    Two rows whose plain names would collide keep their full model names -- a table
    with two rows called the same thing is worse than one with a ledger code in it.
    """
    plain = [finance_label(plain_row_label(e["label"])) for e in entries]
    for e, p in zip(entries, plain):
        e["model_row_label"] = e["label"]
        e["label"] = e["label"] if plain.count(p) > 1 else p
    return entries


# ------------------------------------------------------------ statement curation
# The memo's statement tables read like a lender's spread, not a ledger dump: the
# EBITDA bridge's interest and depreciation lines sit where a statement states
# them, detail that only restates a subtotal folds into it, and a row too small to
# print as anything but zero is left out. Every fold below is proven by the rows'
# own arithmetic before it is applied — a collapse that does not foot never
# happens — and each one says in the row's method note what it did.

def _close(a, b, tol):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol


def _cells_match(xs, ys, tol, sign=1):
    return len(xs) == len(ys) and all(
        _close(x, None if y is None else sign * y, tol) for x, y in zip(xs, ys))


def _sums_to(components, total, tol):
    """Whether the component rows add to the total row, month by month."""
    if not components:
        return False
    for i, tv in enumerate(total["cells"]):
        if tv is None:
            continue
        if not _close(sum(c["cells"][i] or 0.0 for c in components), tv, tol):
            return False
    return True


def _is_money(entry):
    return (entry.get("unit") or "usd") == "usd"


def _curate_income(body, work, tol):
    """The income statement, closed the way a statement closes.

    The model's body often stops at the tax line and keeps interest, depreciation,
    net income and EBITDA in its working bridge. Each adoption below is arithmetic,
    not label faith: a bridge row is taken only where the body's own figures prove
    it belongs.
    """
    used = set()
    # An aggregate that is exactly minus one bridge row IS that row: a "Total
    # other income and expense" carrying nothing but interest prints as the
    # interest expense it is.
    for b in body:
        if not _is_money(b) or "total" not in b["label"].lower():
            continue
        for w in work:
            if id(w) in used or not _is_money(w):
                continue
            if _cells_match(b["cells"], w["cells"], tol, sign=-1) and \
                    _close(b.get("ytd"),
                           None if w.get("ytd") is None else -w["ytd"], tol):
                b["method"] += (f' The statement carries this as "{b["label"]}"; '
                                f'every month it equals the model\'s '
                                f'"{w["label"]}" line, so it prints under that '
                                f'name with its natural sign.')
                b["label"], b["cells"] = w["label"], list(w["cells"])
                b["ytd"] = w.get("ytd")
                b["row"] = w.get("row")
                used.add(id(w))
                break
    # A bridge row that duplicates a body row adds nothing.
    for w in work:
        if id(w) in used:
            continue
        for b in body:
            if _is_money(w) == _is_money(b) and \
                    _cells_match(b["cells"], w["cells"], tol):
                used.add(id(w))
                break
    # A subtotal whose shown parts do not foot, where exactly one bridge row
    # fills the gap, adopts that row in its place — depreciation inside the
    # operating expenses block.
    i = 0
    while i < len(body):
        s = body[i]
        if _is_money(s) and s["label"].lower().startswith("total"):
            comps, k = [], i - 1
            while k >= 0 and _is_money(body[k]) and \
                    not body[k]["label"].lower().startswith(
                        ("total", "gross", "income", "net")):
                comps.append(body[k])
                k -= 1
            if comps and not _sums_to(comps, s, tol):
                for w in work:
                    if id(w) in used or not _is_money(w):
                        continue
                    if _sums_to(comps + [w], s, tol):
                        w2 = dict(w)
                        w2["method"] += (" Read from the model's EBITDA bridge; "
                                         "it completes the subtotal below it.")
                        body.insert(i, w2)
                        used.add(id(w))
                        i += 1
                        break
        i += 1
    # The bridge's net income closes the statement when the body states none.
    if not any("net income" in b["label"].lower() for b in body):
        for w in work:
            if id(w) not in used and "net income" in w["label"].lower():
                w2 = dict(w)
                w2["method"] += " Read from the model's EBITDA bridge."
                body.append(w2)
                used.add(id(w))
                break
    # EBITDA itself — the figure the covenants are measured on — and its margin.
    eb = None
    for w in work:
        low = w["label"].strip().lower()
        if id(w) not in used and \
                (low == "ebitda" or low.startswith("ebitda (covenant")):
            eb = dict(w)
            used.add(id(w))
            break
    if eb:
        eb["method"] += (" The model's own EBITDA bridge row — the figure the "
                         "covenants are measured on.")
        eb["label"] = "EBITDA (bridge)"
        body.append(eb)
        rev = next((b for b in body if b["label"].strip().lower() == "revenue"),
                   None)
        if rev:
            margin = {
                "label": "EBITDA margin %", "row": eb.get("row"),
                "input_rows": [eb.get("row"), rev.get("row")], "trace_generated_ratio": True,
                "sheet": eb.get("sheet"), "unit": "pct", "sub": True,
                "method": ("EBITDA (bridge) over revenue, month by month; the "
                           "year to date is the ratio of the two year-to-date "
                           "figures."),
                "cells": [None if (e is None or not r) else e / r
                          for e, r in zip(eb["cells"], rev["cells"])],
            }
            if eb.get("ytd") is not None and rev.get("ytd"):
                margin["ytd"] = eb["ytd"] / rev["ytd"]
            body.append(margin)
    return body


def _curate_cashflow(body, tol):
    """The cash flow, read to its close: operating detail, one line each for
    investing and financing, and the period-end cash it all lands on."""
    # The statement ends at the period-end cash; what follows — supplemental
    # disclosures, the build's own memo checks — is not the statement.
    for i, r in enumerate(body):
        if r["label"].strip().lower().startswith(("cash at the end", "cash, end")):
            body = body[:i + 1]
            break
    # The opening balance is last month's closing balance: one of the two rows
    # carries information.
    body = [r for r in body if not r["label"].strip().lower()
            .startswith(("cash at the beginning", "cash, beginning"))]
    # Investing and financing collapse to their subtotals when their own detail
    # foots — the memo reads operating detail and treats the other two sections
    # as one line each.
    for word in ("investing activities", "financing activities"):
        idx = next((i for i, r in enumerate(body)
                    if word in r["label"].lower()
                    and r["label"].lower().startswith("net cash")), None)
        if idx is None:
            continue
        acc, k = [], idx - 1
        while k >= 0:
            acc.append(body[k])
            if _sums_to(acc, body[idx], tol):
                body[idx]["method"] += (
                    " Its own lines — " + "; ".join(f'"{c["label"]}"'
                                                    for c in reversed(acc))
                    + " — fold into this one, and they foot.")
                del body[k:idx]
                break
            k -= 1
    # The lone line left between operating and financing is the investing
    # section; it is named for what it is.
    op = next((i for i, r in enumerate(body)
               if "operating activities" in r["label"].lower()
               and r["label"].lower().startswith("net cash")), None)
    fin = next((i for i, r in enumerate(body)
                if "financing activities" in r["label"].lower()
                and r["label"].lower().startswith("net cash")), None)
    if op is not None and fin is not None and fin - op == 2:
        mid = body[op + 1]
        mid["method"] += (f' The statement\'s one investing line, '
                          f'"{mid["label"]}".')
        mid["label"] = f"Investing ({mid['label'][0].lower()}{mid['label'][1:]})"
    return body


def _curate_balance(body, tol):
    """The balance sheet to its equity total: the closing identity restates the
    asset total, and detail that foots into a stated net folds into it."""
    for i, r in enumerate(body):
        low = r["label"].strip().lower()
        if low.startswith("total liabilities and") and "equity" in low:
            body = body[:i]
            break
    # A gross row and its "Less:" contra fold into the net row that foots them.
    out, i = [], 0
    while i < len(body):
        if i + 2 < len(body) and body[i + 1]["label"].lower().startswith("less"):
            net = body[i + 2]
            if net["label"].lower().startswith("net") and \
                    _sums_to([body[i], body[i + 1]], net, tol):
                net["method"] += (f' Net of "{body[i]["label"]}" and '
                                  f'"{body[i + 1]["label"]}", which fold into '
                                  f'this row and foot.')
                out.append(net)
                i += 3
                continue
        out.append(body[i])
        i += 1
    body = out
    # Equity detail folds into its stated total.
    eq = next((i for i, r in enumerate(body)
               if "equity" in r["label"].lower()
               and r["label"].lower().startswith("total")), None)
    if eq is not None:
        acc, k = [], eq - 1
        while k >= 0 and not body[k]["label"].lower().startswith("total"):
            acc.append(body[k])
            if _sums_to(acc, body[eq], tol):
                body[eq]["method"] += (
                    " Its own lines — " + "; ".join(f'"{c["label"]}"'
                                                    for c in reversed(acc))
                    + " — fold into this one, and they foot.")
                del body[k:eq]
                break
            k -= 1
    return body


def _row_is_share(model, sheet, row_no):
    """Whether this statement row states a share rather than an amount, read off
    the workbook's own number formats for that row.

    A row counts as a share when every data cell that carries a format states one
    as a percentage. Anything less is treated as money: withholding the scale from
    a money row prints a borrower at a thousandth of its size, so the ambiguous
    case takes the reading that cannot be silently wrong by a factor of a thousand.
    """
    try:
        ws = model.wb[sheet]
        first = (model.layout.get(sheet) or {}).get("first_data_col")
    except (KeyError, AttributeError):
        return False
    if not row_no or not first:
        return False
    formats = []
    for col in range(int(first), ws.max_column + 1):
        cell = ws.cell(row=int(row_no), column=col)
        if cell.value is None:
            continue
        fmt = str(cell.number_format or "")
        if fmt and fmt.lower() != "general":
            formats.append(fmt)
    return bool(formats) and all("%" in f for f in formats)


def performance_trace_refs(perf, model, cfg, plans=None):
    """Trace the same configured rows and month windows the performance reader uses.

    A cell traces every window it reads: its own months, the year-earlier months it
    is compared with, and the reported window a comparison column measures against
    it. A plan column's level is the budget's, so it traces to the budget workbook
    cells budget-vs-actual read (`plans[column id]["refs"]`), never to the model.
    """
    plans = plans or {}
    lines = cfg.get("model_lines") or {}
    groups = cfg.get("opex_groups") or {}
    revenue, gross, ebitda = (lines.get(k) for k in ("revenue", "gross_profit", "ebitda_bridge"))
    opex = [v for k, v in groups.items() if not k.startswith("_") and v]
    inputs = {"revenue": [revenue], "gross_profit": [gross], "ebitda": [ebitda],
              "opex": opex, "gross_margin": [gross, revenue],
              "ebitda_margin": [ebitda, revenue], "opex_pct": opex + [revenue]}
    for view in perf.get("views") or []:
        for row in view.get("rows") or []:
            for column, cell in zip(view.get("columns") or [], row.get("cells") or []):
                refs = []
                if cell.get("na"):
                    cell["source_ref"] = refs
                    continue
                if column.get("plan"):
                    plan_refs = (plans.get(column.get("id")) or {}).get("refs") or {}
                    for line in performance_views.NEEDS.get(row.get("id"), ()):
                        refs.extend(plan_refs.get(line) or [])
                windows = ((column.get("against"),) if column.get("plan") else
                           (column.get("months"), column.get("base_months"), column.get("against")))
                for months in windows:
                    if not months:
                        continue
                    for label in inputs.get(row.get("id"), []):
                        if label:
                            ref = model.provenance(label, month=months[-1], window=len(months))
                            if ref:
                                refs.append(_model_ref(model, ref))
                cell["source_ref"] = refs


def _statement_method(sheet, share):
    """A statement row's method, said once on the row: the borrower's own figure,
    with its sign as the statement gives it."""
    return (f"The share the borrower states on its {sheet.lower()}." if share
            else f"As the borrower reported it on its {sheet.lower()}.")


def _ratio_words(model, inputs):
    """A share our model works out from two statement rows, said as the division
    it is: the rows by the names the table prints them under, and where the
    borrower reports them. A share with no such pair is the borrower's own."""
    names = [finance_label(plain_row_label(label)) for _sheet, _row, label in inputs]
    sheets = list(dict.fromkeys(sheet.lower() for sheet, _row, _label in inputs))
    said = f"{names[0]} \u00f7 {names[1]}"
    if any(_row_is_share(model, sheet, row) for sheet, row, _label in inputs):
        return f"{said}, both from its {' and '.join(sheets)}."
    return said


def statement_tables(model, period, months_back=None, unit=None, cfg=None, archive=None, spec=None):
    """Statement-only fiscal display; values/signs and original row refs stay intact.

    `months_back` remains accepted for callers; the standard view uses fiscal windows.
    Working rows stay out except the explicitly configured EBITDA bridge.
    """
    cfg = cfg or {}
    scale = float(getattr(unit, 'scale', 1) or 1)
    windows = period_windows.statement_windows(period or ml.period_stamp(model.months[-1]),
        (cfg.get('analysis') or {}).get('fiscal_year_start_month', 1))
    out = {}
    with closing_book(openpyxl.load_workbook(model.path, data_only=False, read_only=True)) as formula_book:
        reader = statement_values.Reader(model, formula_book, cfg, _model_ref, scale)
        for sheet, section, is_flow in STATEMENT_SHEETS:
            if not model.sheets.get(sheet):
                continue
            wanted = [_period_label(mo) for mo in windows['display_months' if is_flow else 'balance_months']]
            shown = [mo for mo in wanted if mo in model.months]
            if not shown:
                continue
            totals = [dict(col, months=[_period_label(mo) for mo in col['months']]) for col in windows['totals']] if is_flow else []
            totals = [col for col in totals if col['id'] == 'ytd' or all(mo in model.months for mo in col['months'])]
            ytd = next((col['months'] for col in totals if col['id'] == 'ytd'), [])
            table = {'sheet': sheet, 'months': shown, 'flow': is_flow, 'totals': totals,
                     'ytd_months': ytd, 'missing_months': [mo for mo in wanted if mo not in shown], 'rows': []}
            if table['missing_months']:
                table['window_note'] = 'The model does not carry ' + ', '.join(table['missing_months']) + '.'
            if scale != 1:
                table['display'] = {'scale': scale}
            for orig, row_no, working in statement_rows(model, sheet):
                if working and orig != (cfg.get('model_lines') or {}).get('ebitda_bridge'):
                    continue
                loc = (sheet, row_no, orig)
                share = _row_is_share(model, sheet, row_no)
                cells = reader.values(loc, shown) if share else reader.money(loc, shown)
                low = orig.strip().lower()
                closing = sheet == 'Cash Flow Statement' and (low.startswith(('cash at the end', 'cash, end')) or low == 'ending cash')
                opening = sheet == 'Cash Flow Statement' and (low.startswith(('cash at the beginning', 'cash, beginning')) or low == 'beginning cash')
                kind = 'closing' if closing else 'opening' if opening else 'flow' if is_flow else 'stock'
                row = {'label': orig, 'row': row_no, 'sheet': sheet, 'unit': 'pct' if share else 'usd',
                       'kind': kind, 'cells': cells, 'method': _statement_method(sheet, share),
                       'trace_refs': {}, 'fold_signs': {}, 'unavailable': {}, 'ytd_is_closing_balance': closing}
                row['ambiguous'] = any(ml.norm_label(name) == ml.norm_label(orig)
                    for name in getattr(model, 'duplicate_labels', {}).get(sheet, []))
                for mo in shown:
                    col = model.layout[sheet]['first_data_col'] + model.months.index(mo)
                    terms = statement_values.additive_refs(formula_book[sheet].cell(row_no, col).value, sheet)
                    if terms and all(sn == sheet and c == col for _sign, sn, _r, c in terms):
                        row['fold_signs'][mo] = {str(r): sign for sign, _sn, r, _c in terms}
                # Formula coordinates, not coincidental ratios, identify a share's inputs.
                ratio_inputs = {}
                if share:
                    for month in model.months:
                        column = model.layout[sheet]['first_data_col'] + model.months.index(month)
                        ratio_inputs[month] = statement_values.plain_ratio(
                            formula_book[sheet].cell(row_no, column).value, sheet, column, model)
                    pair = ratio_inputs.get(shown[-1])
                    row['input_rows'] = [source[1] for source in (pair or [loc])]
                    if pair and len(pair) == 2:
                        # Our model divides two rows: the row says so, naming them.
                        row['method'] = _ratio_words(model, pair)
                    row['sub'] = True
                    if not row['label'].rstrip().endswith('%'):
                        row['label'] += ' %'
                for key, months in {**{mo: [mo] for mo in shown}, **{col['id']: col['months'] for col in totals}}.items():
                    pairs = [ratio_inputs.get(month) for month in months] if share else []
                    inputs = pairs[0] if pairs and pairs[0] and all(pair == pairs[0] for pair in pairs) else [loc]
                    selected = [months[0]] if kind == 'opening' else [months[-1]] if kind in ('stock', 'closing') else months
                    ref_months = selected if not share else months
                    row['trace_refs'][statement_values.trace_key(key)] = (
                        [ref for month, pair in zip(months, pairs) for source in (pair or [loc]) for ref in reader.refs(source, [month])]
                        if share and len(inputs) != 2 else [ref for source in inputs for ref in reader.refs(source, ref_months)])
                    if key in shown:
                        continue
                    if share:
                        vals = [reader.money(source, months) for source in inputs] if len(inputs) == 2 else []
                        supported = len(vals) == 2 and all(v is not None for series in vals for v in series)
                        if supported:
                            actual = reader.money(loc, months)
                            supported = all(d != 0 and cached is not None and abs(n/d-cached/scale) <= 1e-9
                                            for n, d, cached in zip(vals[0], vals[1], actual))
                        value = sum(vals[0])/sum(vals[1]) if supported and sum(vals[1]) else None
                        row[key] = value
                        if value is None:
                            row['unavailable'][statement_values.trace_key(key)] = 'Unsupported or inconsistent ratio expression/operand identity, missing input, zero denominator, or cached ratio mismatch in this period.'
                        elif inputs != (ratio_inputs.get(shown[-1]) or [loc]):
                            # A total column divides other rows than the months do:
                            # said once, under the column's own heading. A column
                            # that divides the same rows adds nothing to the row.
                            heading = next(col['label'] for col in totals if col['id'] == key)
                            num, den = (finance_label(plain_row_label(source[2])) for source in inputs)
                            row['method'] += (f" {heading} column: the column's total {num} "
                                              f"divided by its total {den}.")
                    else:
                        values = reader.money(loc, selected)
                        got = [v for v in values if v is not None]
                        row[key] = (values[0] if values else None) if kind in ('stock', 'closing', 'opening') else sum(got) if got else None
                        if kind == 'flow':
                            row[key+'_months_covered'] = len(got)
                            row[key+'_months_requested'] = len(months)
                table['rows'].append(row)
            # Explicit memo tie-outs remain aliases; unrelated equal amounts are not identities.
            body = []
            for row in table['rows']:
                alias = next((other for other in body if row['label'].lower().startswith('memo:')
                    and row['unit'] == other['unit'] and row['cells'] == other['cells']
                    and any(value is not None for value in row['cells'])), None)
                if alias:
                    alias['method'] += ' The statement also gives this figure as "' + row['label'] + '".'
                else:
                    body.append(row)
            table['rows'] = _display_labels(body)
            statement_values.add_computed(table, reader, cfg, archive or {}, spec or {})
            table['standard'] = statement_lines.assign(table['rows'], sheet, cfg, shown, 2.0*scale)
            out[section] = table
    return out


# ------------------------------------------------------------------ debt group
def debt_group(env):
    """The funded-debt breakdown as ONE traced group: its components, its stated
    total, and whether they foot. A reader who adds up the parts and
    gets a different number than the total is reading a defect, so the group
    carries the check rather than leaving it to the eye.

    The totals are put in DOLLARS here, like every other money figure the payload
    carries. The module states them on the model's own unit, and this group is the
    figure the capital structure's total row and the leverage numerator both seat:
    a borrower kept in thousands would otherwise show $22,513 of funded debt
    against $21,500,000 of our own loan.
    """
    fd = env.get("funded_debt")
    if not isinstance(fd, dict):
        return None
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    total = _num(fd.get("ex_leases_latest"))
    incl = _num(fd.get("incl_leases_latest"))
    total = None if total is None else total * scale
    incl = None if incl is None else incl * scale
    comps = [str(c) for c in (fd.get("components") or [])]
    leases = [str(c) for c in (fd.get("lease_components") or [])]
    return {
        "id": "funded_debt",
        "section": "deal_capstructure",
        "label": "Funded debt",
        "basis": fd.get("basis"),
        "components": comps,
        "lease_components": leases,
        # The group headers the module left out because they carry no balance. A
        # reader adding the components up needs to know they are not missing.
        "empty_rows_excluded": [str(x) for x in (fd.get("empty_rows_excluded") or [])],
        "total_ex_leases": total,
        "total_incl_leases": incl,
        "lease_total": (None if (incl is None or total is None) else incl - total),
        "foots": None if (incl is None or total is None) else incl >= total,
    }


# ------------------------------------------------------------------ the security
class BudgetBalanceSheet:
    """The pinned budget's balance-sheet plan, for the Collateral box's vs-Budget column.

    The plan is read through budget-map's `balance_sheet_rows`, whose keys are the
    collateral-map component labels and whose values take the same three shapes
    budget-vs-actual already reads: a row number, a list of rows to sum, or
    {add, subtract}. One convention across both engines, so a map that works for
    the variance module works here.

    Values come back in the budget workbook's OWN units, which is the model's unit
    by convention -- the pinned budget keeps the borrower's own convention, so the
    caller converts the plan the same way it converts the reported level. A missing
    key or a month the budget does not reach is a blank cell, not an error: the
    column is input-gated all the way down to the individual component.
    """

    def __init__(self, budget_map):
        for req in ("sheet", "period_columns"):
            if req not in budget_map:
                raise ml.ConfigError(f"budget-map is missing required key {req!r}; "
                                     "see config/budget-map.template.json")
        given = budget_map.get("file") or budget_map.get("file_mount")
        if not given:
            raise ml.ConfigError("budget-map needs 'file' (or 'file_mount') -- "
                                 "the budget workbook path")
        self.given_path = str(given)
        wb = openpyxl.load_workbook(
            ml.resolve_path(budget_map.get("file_mount") or budget_map["file"]),
            data_only=True)
        self.sheet_name = budget_map["sheet"]
        try:
            self.ws = wb[self.sheet_name]
        except KeyError:
            raise ml.ConfigError(
                f"budget-map sheet {self.sheet_name!r} not found in the budget "
                f"workbook (sheets: {', '.join(wb.sheetnames)})") from None
        self.period_columns = budget_map["period_columns"]
        self.rows = self.plan_rows(budget_map)
        # Every row spec is checked HERE, while the reader is being built, so a map
        # written by hand with a quoted row number gates the whole column with one
        # sentence naming the key. Left to `value()`, it would raise in the middle
        # of the component loop and take the memo down with it.
        for key, spec in self.rows.items():
            self._row_signs(spec, key)

    @staticmethod
    def plan_rows(budget_map):
        """The components a budget-map really plans a balance for.

        A `_`-prefixed key is a note the analyst left for the next reader of the
        file, not a component -- and the template ships one, so a block carrying
        nothing but notes plans nothing. Read in one place, so the check for "is
        there a plan at all" and the rows the plan is read from cannot disagree:
        counting the notes made a borrower with no plan look like a borrower whose
        plan happened to cover none of its pledged lines.
        """
        return {k: v for k, v in
                (budget_map.get("balance_sheet_rows") or {}).items()
                if not str(k).startswith("_")}

    def plans(self, label):
        """Whether the budget plans a balance for this component at all."""
        return label in self.rows

    def _col(self, period):
        """The column holding an ISO YYYY-MM month, matched on the month rather
        than the exact key: setup writes month-ends ("2026-06-30") and the month
        is what identifies the column, so a map keyed a day either way still
        joins. `_comment` keys read as no month and are skipped."""
        for key, col in self.period_columns.items():
            if str(key)[:7] == str(period)[:7] and isinstance(col, int):
                return col
        return None

    @staticmethod
    def _row_signs(spec, label=None):
        """A row spec as (row, sign) pairs.

        Refuses anything the convention does not name, rather than reading it as
        something else. Dropping a bad entry quietly is the worse failure of the
        two: `[55, "61"]` would publish the plan for row 55 alone, and a wrong plan
        beside a right actual is a number a reader acts on. So one bad entry gates
        the whole column, and the message names it.
        """
        where = ("budget-map balance_sheet_rows"
                 + (f"[{label!r}]" if label else ""))

        def rows(seq, sign, key=None):
            out = []
            for r in seq:
                if isinstance(r, bool) or not isinstance(r, int):
                    raise ml.ConfigError(
                        f"{where}{'' if key is None else '.' + key} names {r!r} as "
                        "a budget row; a row is a whole number, so quote nothing "
                        "and add no text")
                out.append((r, sign))
            return out

        if isinstance(spec, bool):                 # a bool is an int in Python
            pairs = None
        elif isinstance(spec, int):
            pairs = [(spec, 1)]
        elif isinstance(spec, list):
            pairs = rows(spec, 1)
        elif isinstance(spec, dict):
            pairs = (rows(spec.get("add") or [], 1, "add")
                     + rows(spec.get("subtract") or [], -1, "subtract"))
        else:
            pairs = None
        if not pairs:
            raise ml.ConfigError(
                f"{where} holds {spec!r}, which names no budget row; it takes a row "
                "number, a list of rows to sum, or {add, subtract}")
        return pairs

    def value(self, label, period):
        """The planned balance for one component at one month, in the budget's own
        units, with the cells it was read from. (None, []) when the budget plans
        no such component, does not reach the month, or leaves every cell empty."""
        spec = self.rows.get(label)
        col = self._col(period)
        if spec is None or col is None:
            return None, []
        total, refs, seen = 0.0, [], False
        for row, sign in self._row_signs(spec, label):
            v = ml.safe_float(self.ws.cell(row=row, column=col).value)
            if v is None:
                continue
            seen = True
            total += sign * v
            refs.append({"sheet": self.sheet_name, "row": row,
                         "cells": f"{get_column_letter(col)}{row}",
                         "period": str(period)[:7]})
        return (total if seen else None), refs


def read_budget_plan(cfg, absent):
    """The pinned budget's balance-sheet plan, or None with one sentence saying why.

    The vs-Budget column is a column, so its absence gates the column and never the
    box: a borrower with no plan on file still gets every pledged component, its
    level and its moves. The reason is written for the analyst who could put a plan
    on file, which is why each case says a different thing.
    """
    path = (cfg.get("paths") or {}).get("budget_map_path")

    def gate(reason):
        absent.append({"kind": "column_absent", "section": "snapshot_collateral",
                       "what": "The against-plan column in Collateral metrics",
                       "reason": reason})
        return None

    if not path:
        return gate("this borrower's settings name no pinned budget, so the "
                    "pledged assets are not compared against a plan.")
    bmap = _maybe_json(path)
    if bmap is None:
        return gate("the pinned budget's map was not on file "
                    f"({path}), so the pledged assets are not compared against "
                    "a plan.")
    if not BudgetBalanceSheet.plan_rows(bmap):
        return gate("the pinned budget carries no balance-sheet plan, so the "
                    "pledged assets are compared against earlier months only.")
    try:
        return BudgetBalanceSheet(bmap)
    except Exception as e:                 # noqa: BLE001 - gate the column, never fail
        # Every way a workbook can refuse to open lands here, and none of them may
        # take the memo down: a file that is not really an .xlsx raises openpyxl's
        # own InvalidFileException, and a truncated one raises BadZipFile, neither
        # of which is an OSError. The column is the thing that gates.
        return gate(f"the pinned budget could not be read this month ({ml.reader_message(e)}), so "
                    "the pledged assets are not compared against a plan.")


def build_collateral(cfg, model, period, funded_debt, absent, unit=None):
    """What secures the loan, from the borrower's collateral map.

    The map is an optional control file: a borrower without one gets a memo that
    says so. A borrower WITH one gets the box, so read the configured path before
    concluding anything is missing -- saying "no pledged-asset map on file" to a
    reader who has one on disk is worse than leaving the box out.

    Each pledged component names a model row, so the box carries the reported
    values and the coverage cuts computed over them, every figure with the row it
    was read from. `funded_debt` is what coverage is measured against; without it
    the components still print and the cuts do not.

    Each component is also compared against the pinned budget's balance-sheet plan
    for the same month, joined on the component's own label (see
    `read_budget_plan`). The plan gates that one column: a borrower without one
    gets the box with the against-plan cells empty and one sentence saying why.
    """
    path = (cfg.get("paths") or {}).get("collateral_map_path") \
        or cfg.get("collateral_map_path")
    if not path:
        absent.append({"kind": "section_unavailable", "section": "snapshot_collateral",
                       "what": "Collateral metrics",
                       "reason": "this borrower's settings do not point to a "
                                 "pledged-asset map, so what secures the loan is "
                                 "not summarised here."})
        return None
    cm = _maybe_json(ml.resolve_path(path))
    if cm is None:
        absent.append({"kind": "section_unavailable", "section": "snapshot_collateral",
                       "what": "Collateral metrics",
                       "reason": "the pledged-asset map named in this borrower's "
                                 f"settings was not on file ({path}), so what "
                                 "secures the loan is not summarised here."})
        return None
    # `coverage_cuts` maps a cut's name to the component tags it counts. A key
    # beginning with an underscore is a note the analyst wrote to the next reader of
    # the file, not a cut -- counted as one, its text ends up on the page one
    # character at a time.
    raw_cuts = cm.get("coverage_cuts") or {}
    cuts = ([{"name": k, "counts": list(v)} for k, v in raw_cuts.items()
             if not str(k).startswith("_") and isinstance(v, (list, tuple))]
            if isinstance(raw_cuts, dict)
            else [c for c in raw_cuts if isinstance(c, dict)])
    comps = [c for c in (cm.get("pledged_components") or []) if isinstance(c, dict)]

    # Cover is measured against the debt the MAP says it secures, which is not
    # always the whole funded-debt line: here the syndicate slice is pledged and
    # the founders' subordinated notes are not. Using the module's total instead
    # would understate cover against the debt this lien actually stands behind.
    to_usd = (lambda v: v) if unit is None else unit.to_dollars
    fds = cm.get("funded_debt_source") or {}
    secured, secured_basis, secured_ref = None, None, None
    fd_rows = [r for r in (fds.get("model_rows") or []) if r]
    if fd_rows and model is not None:
        vals = [(r, to_usd(_num(model.get_line(r, month=period, sheet="Balance Sheet"))))
                for r in fd_rows]
        got = [(r, v) for r, v in vals if v is not None]
        if got:
            secured = sum(v for _r, v in got)
            secured_basis = ("The debt this lien secures, as the sum of "
                             + ", ".join(f'"{r}"' for r, _v in got)
                             + f" at {_period_label(period)}, per the borrower's "
                             "pledged-asset map.")
            secured_ref = [_model_ref(model, model.provenance(r, sheet="Balance Sheet", month=period))
                           for r, _v in got]
            miss = [r for r, v in vals if v is None]
            if miss:
                absent.append({
                    "kind": "coverage_incomplete", "section": "snapshot_collateral",
                    "what": "Debt secured by the lien",
                    "reason": "the model has no row named "
                              + ", ".join(f'"{r}"' for r in miss)
                              + ", so the debt cover is measured against is short by "
                                "whatever that row holds."})
    if secured is None and funded_debt:
        secured, secured_basis = funded_debt, (
            "Funded debt as this month's reporting states it. The borrower's "
            "pledged-asset map names no debt rows of its own, so cover is measured "
            "against the whole funded-debt line.")

    # Read each pledged component at the reported month, keeping the row it came
    # from so the figure answers when the reader clicks it.
    # The plan the components are compared against, read once for the whole box.
    # It gates its own column, so the box is built the same way whether or not a
    # plan is on file.
    plan_src = read_budget_plan(cfg, absent)
    plan_store = (_store_of(plan_src.given_path) if plan_src else None)
    plan_in_store = (_in_store(plan_src.given_path) if plan_src else None)

    priced, by_tier, unresolved = [], {}, []
    prior_m = _month_offset(period, -1)
    year_m = _month_offset(period, -12)
    for c in comps:
        spec, tier = c.get("model_line"), str(c.get("tier") or "")
        rows = _rows_of(spec)
        label = c.get("label") or (rows[0] if rows else None)
        v, refs, missing = read_pledged(model, spec, period, to_usd)
        # Collateral is read for movement as well as level: a reader needs to know
        # whether inventory built or ran down, not only where it stands.
        prior, prior_refs, _ = read_pledged(model, spec, prior_m, to_usd) if prior_m else (None, [], [])
        year, year_refs, _ = read_pledged(model, spec, year_m, to_usd) if year_m else (None, [], [])
        # The plan for the SAME month, in the same dollars as the level beside it:
        # the budget states its figures on the model's own unit, so it converts the
        # same way the reported level does.
        plan, plan_refs = (None, [])
        if plan_src is not None:
            raw, cells = plan_src.value(label, period)
            plan = to_usd(raw)
            plan_refs = [dict(r, store=plan_store, path_in_store=plan_in_store)
                         for r in cells]
        if missing:
            unresolved.append(f'{label} ({", ".join(chr(34) + m + chr(34) for m in missing)})')
        priced.append({"label": label, "tier": tier,
                       "model_rows": rows,
                       # Optional, from the map: true or false says whether this is the
                       # cash the Overview gives its own tile (see render_snapshot_kpis).
                       "cash": c.get("cash") if isinstance(c.get("cash"), bool) else None, "value": v, "source_ref": refs,
                       "prior_month": prior, "prior_year": year,
                       "mom_ref": (refs or []) + (prior_refs or []),
                       "yoy_ref": (refs or []) + (year_refs or []),
                       "plan": plan, "plan_ref": plan_refs,
                       "plan_abs": (None if (v is None or plan is None)
                                    else v - plan),
                       "plan_pct": (None if (v is None or not plan)
                                    else v / plan - 1.0),
                       "plan_calc": None if (v is None or plan is None) else
                       f"The reported {label} of {v:,.0f} at "
                       f"{_period_label(period)} against the {plan:,.0f} the "
                       f"pinned budget plans for the same month.",
                       # The page shows each move as a dollar amount with its
                       # percentage beside it, so the dollar amount is a payload
                       # figure too -- a subtraction done at render time is one
                       # nothing gates and nothing can check.
                       "mom_abs": (None if (v is None or prior is None)
                                   else v - prior),
                       "yoy_abs": (None if (v is None or year is None)
                                   else v - year),
                       "mom": (None if (v is None or not prior) else v / prior - 1.0),
                       "yoy": (None if (v is None or not year) else v / year - 1.0),
                       "calc": None if v is None else
                       f"The reported {label} at {_period_label(period)}, as "
                       + (f'the model row "{rows[0]}"' if len(rows) == 1 else
                          "the sum of " + ", ".join(f'"{r}"' for r in rows))
                       + "."})
        if v is not None and tier:
            by_tier[tier] = by_tier.get(tier, 0.0) + v
    if unresolved:
        absent.append({
            "kind": "coverage_incomplete", "section": "snapshot_collateral",
            "what": "Pledged assets not counted",
            "reason": "the model has no row under the name the pledged-asset map "
                      "uses for " + "; ".join(unresolved) + ", so the cover shown "
                      "counts everything except these."})

    for cut in cuts:
        tiers = [t for t in (cut.get("counts") or [])]
        have = [t for t in tiers if t in by_tier]
        cut["value"] = sum(by_tier[t] for t in have) if have else None
        cut["tiers_missing"] = [t for t in tiers if t not in by_tier]
        cut["coverage"] = (None if (cut["value"] is None or not secured)
                           else cut["value"] / secured)
        cut["calc"] = (None if cut["coverage"] is None else
                       f"{cut.get('name')} of {cut['value']:,.0f} divided by the "
                       f"{secured:,.0f} of debt the lien secures, both at "
                       f"{_period_label(period)}.")
        if cut["tiers_missing"]:
            absent.append({
                "kind": "coverage_incomplete", "section": "snapshot_collateral",
                "what": f"{cut.get('name')} coverage",
                "reason": "the model has no rows for part of what this cut counts "
                          f"({', '.join(cut['tiers_missing'])}), so the cover shown "
                          "leaves that part out."})

    if model is None:
        absent.append({"kind": "coverage_incomplete", "section": "snapshot_collateral",
                       "what": "Collateral cover",
                       "reason": "the model workbook was not given, so what is "
                                 "pledged is listed without its reported values."})
    elif not secured:
        absent.append({"kind": "coverage_incomplete", "section": "snapshot_collateral",
                       "what": "Collateral cover",
                       "reason": "nothing on file states the debt total for the lien to be "
                                 "measured against, so cover is not shown."})
    # The table's own total row, computed here so it is a payload figure the gate
    # holds like any other -- a sum typed at render time is one nothing checks.
    with_values = [c for c in priced if c.get("value") is not None]
    total = None
    if with_values:
        def _sum(field):
            got = [c[field] for c in with_values if c.get(field) is not None]
            return sum(got) if got else None
        tv, tm, ty = _sum("value"), _sum("mom_abs"), _sum("yoy_abs")
        # The total is compared against plan only when the budget plans EVERY
        # component the total counts. A total against a plan covering three of five
        # lines reads as a business under plan when what is short is the plan.
        # `unplanned` is read off the SAME list the total is summed from, so the
        # note under the box and the total's own cell can never disagree: a
        # component with no reported value is in neither, and one the budget maps
        # but leaves empty this month is in both.
        unplanned = ([c["label"] for c in with_values if c.get("plan") is None]
                     if plan_src is not None else [])
        tp = None if unplanned else _sum("plan")
        total = {
            "label": "Total pledged components", "value": tv,
            "mom_abs": tm, "yoy_abs": ty,
            "plan": tp,
            "plan_abs": None if (tv is None or tp is None) else tv - tp,
            "plan_pct": None if (tv is None or not tp) else tv / tp - 1.0,
            "plan_calc": None if (tv is None or tp is None) else
            f"The pledged components' total of {tv:,.0f} against the {tp:,.0f} "
            f"the pinned budget plans for the same month.",
            "plan_ref": [r for c in with_values
                         for r in (c.get("plan_ref") or [])],
            "mom": (None if (tv is None or tm is None or tv == tm)
                    else tm / (tv - tm)),
            "yoy": (None if (tv is None or ty is None or tv == ty)
                    else ty / (tv - ty)),
            "source_ref": [r for c in with_values
                           for r in (c.get("source_ref") or [])],
            "mom_ref": [r for c in with_values for r in (c.get("mom_ref") or [])],
            "yoy_ref": [r for c in with_values for r in (c.get("yoy_ref") or [])],
            "calc": (f"The {len(with_values)} pledged components above, added up "
                     f"at each period end."),
        }
        if unplanned:
            absent.append({
                # The page reads this as "<what> is not shown", so it names the plan
                # rather than the assets: the assets themselves are all on the page.
                "kind": "column_partial", "section": "snapshot_collateral",
                "what": "The plan for some pledged assets",
                "reason": "the pinned budget plans no balance for "
                          + ", ".join(unplanned) + " this month, so those lines are "
                          "compared against earlier months only and the total is "
                          "not compared against plan."})
    return {
        "lien_type": cm.get("lien_type"),
        "security_summary": cm.get("security_summary"),
        # Optional: the lien in parts, for the facts list behind the Collateral (i).
        "security_facts": cm.get("security_facts"),
        "security_sources": cm.get("security_sources"),
        "pledged_components": priced,
        "pledged_total": total,
        "coverage_cuts": cuts,
        "secured_debt": secured,
        "secured_basis": secured_basis,
        "secured_ref": secured_ref,
        "funded_debt_note": fds.get("note"),
        "period": period,
        "source_ref": {"store": _store_of(path), "path_in_store": _in_store(path)},
    }


def revenue_vs_last_year(sections, period):
    """Revenue year to date against the same months a year earlier.

    The Performance box's headline asks whether the business is growing, which is
    the prior-year comparison -- against-plan is a different question and has its
    own column. Both sides are already published by the run, so this states the
    change between them rather than reading anything new.
    """
    figs = (sections.get("income_review") or {}).get("figures") or []

    def find(label):
        for f in figs:
            if str(f.get("label") or "").strip().lower() == label:
                return f
        return None

    now, before = find("revenue — ytd"), find("revenue — prior ytd")
    if not now or not before:
        return None
    a, b = _num(now.get("value")), _num(before.get("value"))
    if a is None or not b:
        return None
    return {
        "id": "performance.revenue-ytd-vs-prior-year",
        "section": "snapshot_performance",
        "label": "Revenue year to date against last year",
        "value": a / b - 1.0, "unit": "%", "scaled_by": 1.0,
        "calc": f"Revenue of {a:,.0f} for the months to {_period_label(period)} "
                f"against {b:,.0f} for the same months a year earlier.",
        "source_ref": (now.get("source_ref") or []) + (before.get("source_ref") or []),
        "hops": (now.get("hops") or []) + (before.get("hops") or []),
    }


def facility_figures(terms, ref):
    """The facility's money terms as payload figures, seated on the Deal tab.

    The size, the funded balance and anything still available to draw are printed,
    so they are declared -- the deal background is their source, not this run's
    arithmetic, and the figure says so.
    """
    figs = []
    for key, label, calc in (
            ("commitment_usd", "Facility size",
             "The facility's committed size as the deal background records it, "
             "from the executed loan documents."),
            ("funded_usd", "Funded",
             "The amount advanced under the facility as the deal background "
             "records it, from the executed loan documents."),
            ("undrawn_usd", "Still available to draw", terms.get("undrawn_note"))):
        v = _num(terms.get(key))
        if v is None:
            continue
        figs.append({
            "id": f"facility.{_slug(label)}",
            "section": "deal_terms",
            "label": label, "value": v, "unit": "usd", "scaled_by": 1.0,
            "calc": calc,
            "source_ref": [ref] if ref else [],
            "hops": [],
        })
    return figs


def _plan_figures(stem, label, row):
    """A pledged line's against-plan numbers: the plan itself and the gap to it.

    Both are printed, so both are declared -- the percentage alone would leave the
    dollar gap beside it unchecked by the gate.
    """
    if row.get("plan") is None:
        return []
    refs = row.get("plan_ref") or []
    figs = [{
        "id": f"{stem}.plan", "section": "snapshot_collateral",
        "label": f"{label} planned", "value": row["plan"], "unit": "usd",
        "scaled_by": 1.0,
        "calc": f"The {row['plan']:,.0f} the pinned budget plans for {label} "
                "this month.",
        "source_ref": refs, "hops": [],
    }]
    for key, unit in (("plan_abs", "usd"), ("plan_pct", "%")):
        if row.get(key) is None:
            continue
        figs.append({
            "id": f"{stem}.{key.replace('_', '-')}",
            "section": "snapshot_collateral",
            "label": f"{label} against plan",
            "value": row[key], "unit": unit, "scaled_by": 1.0,
            "calc": row.get("plan_calc"),
            "source_ref": refs, "hops": [],
        })
    return figs


def collateral_figures(col):
    """The collateral box's numbers as payload figures.

    A figure the memo prints has to be a figure the payload declares, or the gate
    cannot check the page against the run -- and a number the gate cannot check is
    a number nobody checks.
    """
    figs = []
    for c in (col.get("pledged_components") or []):
        if c.get("value") is None:
            continue
        stem = f"collateral.{_slug(c.get('label'))}"
        figs.append({
            "id": stem,
            "section": "snapshot_collateral",
            "label": c.get("label"), "value": c.get("value"), "unit": "usd",
            "scaled_by": 1.0, "calc": c.get("calc"),
            "source_ref": c.get("source_ref") or [], "hops": [],
        })
        for key, window, base in (("mom", "the month before", c.get("prior_month")),
                                  ("yoy", "the same month a year earlier",
                                   c.get("prior_year"))):
            if c.get(key) is None:
                continue
            figs.append({
                "id": f"{stem}.{key}", "section": "snapshot_collateral",
                "label": f"{c.get('label')} against {window}",
                "value": c[key], "unit": "%", "scaled_by": 1.0,
                "calc": f"{c.get('label')} of {c['value']:,.0f} against "
                        f"{base:,.0f} {window}.",
                "source_ref": c.get(key + "_ref") or [], "hops": [],
            })
        # The plan is read from the budget workbook, so its figures carry the
        # budget's own cells rather than the model row beside them.
        figs.extend(_plan_figures(stem, c.get("label"), c))
    total = col.get("pledged_total")
    if total and total.get("value") is not None:
        figs.append({
            "id": "collateral.pledged-total", "section": "snapshot_collateral",
            "label": total.get("label"), "value": total["value"], "unit": "usd",
            "scaled_by": 1.0, "calc": total.get("calc"),
            "source_ref": total.get("source_ref") or [], "hops": [],
        })
        for key, window in (("mom", "the month before"),
                            ("yoy", "the same month a year earlier")):
            if total.get(key) is None:
                continue
            figs.append({
                "id": f"collateral.pledged-total.{key}",
                "section": "snapshot_collateral",
                "label": f"{total.get('label')} against {window}",
                "value": total[key], "unit": "%", "scaled_by": 1.0,
                "calc": f"The pledged components' total against {window}.",
                "source_ref": total.get(key + "_ref") or [], "hops": [],
            })
        figs.extend(_plan_figures("collateral.pledged-total",
                                  total.get("label"), total))
    if col.get("secured_debt") is not None:
        figs.append({
            "id": "collateral.secured-debt", "section": "snapshot_collateral",
            "label": "Debt secured", "value": col["secured_debt"], "unit": "usd",
            "scaled_by": 1.0, "calc": col.get("secured_basis"),
            "source_ref": col.get("secured_ref") or [], "hops": [],
        })
    # A cut is a ratio of figures already read, so its provenance is theirs: the
    # rows it counted plus the debt rows it was divided by.
    for c in (col.get("coverage_cuts") or []):
        if c.get("coverage") is None:
            continue
        counted = set(c.get("counts") or [])
        refs = [r for comp in (col.get("pledged_components") or [])
                if comp.get("tier") in counted and comp.get("value") is not None
                for r in (comp.get("source_ref") or [])]
        refs += [r for r in (col.get("secured_ref") or []) if r]
        figs.append({
            "id": f"collateral.cover.{_slug(c.get('name'))}",
            "section": "snapshot_collateral",
            "label": f"{c.get('name')} cover", "value": c["coverage"], "unit": "x",
            "scaled_by": 1.0, "calc": c.get("calc"),
            "source_ref": refs, "hops": [],
        })
    return figs


# ------------------------------------------------------------ the Deal summary tab
# The words a memo uses for a fact the deal file does not carry. Fixed, because a
# reader learns to skim them: an absent fact reads the same in every card and on
# every borrower.
NOT_ON_FILE = "not on file in the deal file"

# A Key terms row is in one of three states: a stated value; "None", which an
# executed document must say; or these words, when no document on file states
# the term. NOT_ON_FILE above is not a state of the deal: the deal record has
# not recorded the term yet, and re-running setup fills it.
NOT_STATED = "not stated in the documents on file"
_NONE_WORDS = re.compile(r"^\s*(none|nil|n/a)\b", re.I)

# Key terms, in the order the card prints them. Each row: its id, the label the
# reader sees, and the deal-record field names that state it -- several, because
# the same fact is spelled differently across the deals. `facility` is composed
# rather than read, so it names no field.
TERM_ROWS = [
    ("borrower", "Borrower", ("borrowers", "borrower")),
    ("lender_agent", "Lender / agent",
     ("lenders_and_agent", "lender_and_agent", "lenders", "agent")),
    ("sponsor", "Sponsor", ()),                     # from static.sponsor_status
    ("close_date", "Closing date", ("close_date", "closing_date")),
    ("facility", "Facility", ()),                   # composed, see deal_terms
    ("maturity_date", "Maturity", ("maturity_date",)),
    ("amortization", "Amortization", ("amortization", "amortisation")),
    ("interest_rate", "Cash interest rate", ("interest_rate", "cash_interest_rate")),
    ("pik_rate", "PIK rate", ("pik_rate", "pik", "agent_pik")),
    ("oid", "OID", ("oid", "original_issue_discount")),
    ("fees", "Fees / kicker", ("fees",)),
    ("equity_kicker", "Equity kicker", ("equity_kicker", "warrants")),
    ("prepayment", "Prepayment",
     ("prepayment", "prepayment_protection", "call_protection")),
    ("ecf_sweep", "ECF sweep",
     ("ecf_sweep", "excess_cash_flow_sweep", "cash_flow_sweep")),
    ("security", "Collateral", ("security", "collateral")),
    ("borrowing_base", "Borrowing base", ("borrowing_base",)),
]

# The five elements the transaction paragraph is built from, in the fixed house
# order, and the facility fields that commonly state each (a hint, not a test).
TRANSACTION_ELEMENTS = [
    ("facility_structure", "the facility and how it is structured",
     ("instrument", "facility_structure", "structure")),
    ("lenders_agent", "who lent and who acts as agent",
     ("lenders_and_agent", "lender_and_agent", "lenders", "agent")),
    ("use_of_proceeds", "what the money was used for",
     ("use_of_proceeds", "proceeds")),
    ("proforma_leverage_at_close", "leverage at close and the earnings it was measured on",
     ("pro_forma_at_close", "proforma_leverage_at_close", "pro_forma_leverage_at_close")),
    ("security", "what secures the loan", ("security", "collateral")),
]

# The security summary's eight fixed columns, in order.
SECURITY_COLUMNS = [
    "Holder", "Hold at close (par)", "Cost (% of par)",
    "Amortized cost at close", "Principal o/s incl. PIK",
    "Fair value", "Enterprise value", "Loan-to-EV",
]

# The company facts the card prints, in order, and where each is stated. The
# record's operating KPIs and headcount stay in the deal record for the monthly
# reading; the card does not print them.
COMPANY_FACTS = [
    ("ownership", "left", "Ownership", ("ownership",)),
    ("business_model", "left", "Business model", ("revenue_model",)),
    ("management", "left", "Management", ("management",)),
    ("customers", "right", "Customers", ("customers",)),
    ("end_markets", "right", "End markets", ("end_markets",)),
]


# Where a deal record states how much of the facility is still available to draw.
AVAILABILITY_FIELDS = ("available_usd", "undrawn_usd", "remaining_commitment_usd",
                       "unfunded_commitment_usd")


def availability(fac):
    """How much of the facility is still there to draw, when the record says so.

    A facility size beside a funded balance invites the reader to subtract, and the
    difference is very often not available money: here every advance was
    consolidated into one term loan with no further lender commitment, so a
    $21,200,000 size against $17,721,846 funded looked like $3,478,154 of headroom
    that does not exist. So availability is only ever the figure the deal record
    states, never a subtraction, and a record that does not state it gets the
    sentence saying so.
    """
    for key in AVAILABILITY_FIELDS:
        v = _num(fac.get(key))
        if v is not None:
            return {"undrawn_usd": v,
                    "undrawn_note": f"As the deal background records it, under "
                                    f"{key.replace('_', ' ')}."}
    # A deal whose unfunded room is an accordion at the lender's discretion has no
    # available figure, and saying "not recorded" of a deal whose own draw structure
    # describes two accordions reads as a gap in the file rather than the answer.
    structure = fac.get("draw_structure")
    if structure:
        return {"undrawn_usd": None,
                "undrawn_note": "No figure is stated for what is still available to "
                                "draw, because what is left is not a committed "
                                "balance — see the draw structure below. The gap "
                                "between the facility size and the funded balance is "
                                "not availability."}
    return {"undrawn_usd": None,
            "undrawn_note": "The deal record does not say how much of the "
                            "facility is still available to draw. The gap between "
                            "the size and the funded balance is not it: on a "
                            "consolidated or fully-advanced loan there is nothing "
                            "left to draw."}


def read_deal_context(cfg, absent):
    """The deal record, once, for every card on the Deal summary tab.

    A missing deal record is a memo whose Deal tab says the terms could not be
    stated, not a memo that quietly prints funded debt alone -- so the run
    continues and every card that needed the record says what it needed.
    """
    path = (cfg.get("paths") or {}).get("deal_context_path") \
        or cfg.get("deal_context_path")
    dc = _maybe_json(ml.resolve_path(path)) if path else None
    if dc is None:
        for section, what in (("deal_terms", "Key terms"),
                              ("deal_company", "Company"),
                              ("deal_transaction", "Transaction summary")):
            absent.append({
                "kind": "deal_record_absent", "section": section, "what": what,
                "reason": "the deal record for this borrower is not on file, so the "
                          "facility, the company profile and the transaction are "
                          "not stated on this memo."})
    return dc, path


def doc_ref(path, stores, name=None, dated=None):
    """One document as the memo cites it: where it lives and the link to open it.

    The URL is joined from the store table the run's own results carry, so the
    memo's documents open through exactly the same shared folders its figures
    trace through, and nothing derives a second URL of its own.
    """
    if not path:
        return None
    store, in_store = _store_of(path), _in_store(path)
    url, _why = _url(store, in_store, stores)
    safe_name = os.path.basename(str(in_store or path).replace("\\", "/"))
    return {"name": name or safe_name, "dated": dated, "store": store,
            "path_in_store": in_store, "url": url}


# Column headings for a deal-record list printed as a table: the reader's word for
# each part, never the record's field name. A part not listed reads as its name.
TABLE_LABELS = {
    "name": "Name", "role": "Role", "note": "Note", "notes": "Note",
    "kpi": "KPI", "drives": "Drives", "reported_in_package": "In the monthly reporting",
    "channel": "Channel", "mix": "Mix", "economics": "Economics",
    "market": "Segment", "exposure": "Exposure", "demand_drivers": "Demand drivers",
}

# Parts of a record list item that state its share as setup estimated it. Once the
# run has worked the share out from the month's own file, the estimate is left off.
SHARE_PARTS = ("mix", "share", "exposure")


def _column_label(key):
    return TABLE_LABELS.get(str(key).lower()) or _label_of(key)


def _item_list(v):
    """A record list whose items all have named parts, or None."""
    if isinstance(v, (list, tuple)) and v and all(isinstance(i, dict) for i in v):
        return list(v)
    return None


def record_table(items, cited, skip=(), docs=()):
    """A record list whose items share their parts, as a table: one column per part,
    in the order the record first uses them, one row per item. A part that is itself
    a list (an end market's customers) is not a column. Returns {"columns", "keys",
    "rows"} or None."""
    items = _item_list(items)
    if not items:
        return None
    keys = []
    for item in items:
        for k, x in _named_parts(item):
            if k not in keys and k not in skip and not isinstance(x, (list, tuple, dict)):
                keys.append(k)
    if not keys:
        return None
    rows = []
    for item in items:
        cells = [reader_text(flatten_value(item.get(k)), cited, docs) if item.get(k) not in
                 (None, "", [], {}) else None for k in keys]
        if any(cells):
            rows.append(cells)
    return {"columns": [_column_label(k) for k in keys], "keys": keys, "rows": rows} \
        if rows else None


def _item_name(item, keys):
    for k in keys:
        if item.get(k):
            return " ".join(str(item[k]).split())
    return None


def _item_notes(item, cited, skip, docs=()):
    """An item's other parts as labelled notes: "Demand drivers: ...". """
    notes = []
    for k, x in _named_parts(item):
        if k in skip or isinstance(x, (list, tuple, dict)):
            continue
        text = reader_text(flatten_value(x), cited, docs)
        if text:
            notes.append(f"{_column_label(k)}: {text}")
    return notes


def _share_figure(value, calc, hops, unit="%"):
    """A figure the share tables print: the trace box reads `calc` and `hops`."""
    return {"value": value, "unit": unit, "calc": calc, "hops": hops}


def _detail_hop(read, period, stores, cells):
    ref = doc_ref(read["path"], stores) or {}
    return {k: v for k, v in (("store", ref.get("store")),
                              ("path_in_store", ref.get("path_in_store")),
                              ("sheet", read.get("sheet")),
                              ("cells", ", ".join(cells) if cells else None),
                              ("period", period), ("url", ref.get("url")))
            if v is not None}


def _detail_source(read, period, stores):
    """The month's detail file as a source line names it: "June 2026 AR detail file",
    its exact file name on hover."""
    ref = doc_ref(read["path"], stores)
    if not ref:
        return None
    sheet = " ".join(str(read.get("sheet") or "").split())
    words = [w if w.isupper() else w.lower() for w in sheet.split()]
    label = f"{_month_words(period)} {' '.join(words) or 'detail'} file"
    return dict(ref, label=label)


def _month_words(period):
    y, m = str(period).split("-")
    return f"{calendar.month_name[int(m)]} {y}"


def _plural(word):
    w = str(word or "").strip().lower()
    if not w:
        return "lines"
    if w.endswith(("s", "x", "ch", "sh")):
        return w + "es"
    return w[:-1] + "ies" if w.endswith("y") and w[-2:-1] not in "aeiou" else w + "s"


def _status_counts(read, period, stores, ok, noun):
    """"4 on collection plan": how many items carry each status that is not in good
    standing, each a figure whose box names them and opens the file."""
    by_status = {}
    for i in read["items"]:
        if detail_shares.is_flagged(i.get("status"), ok):
            by_status.setdefault(i["status"], []).append(i)
    return [{"text": f"{len(xs)} on {s.lower()}",
             "figure": _share_figure(
                 len(xs), f"The {noun} whose status in the file reads {s}: "
                          + ", ".join(x["name"] for x in xs) + ".",
                 [_detail_hop(read, period, stores, [c for x in xs for c in x["cells"]])],
                 unit="count")}
            for s, xs in by_status.items()]


def read_details(cfg, period):
    """The month's customer-level and line-level detail, read once per run."""
    if not period:
        return {}
    locs = cfg.get("detail_files") or {}
    out = {}
    for kind in detail_shares.LOCATOR_KINDS:
        loc = locs.get(kind) if isinstance(locs.get(kind), dict) else None
        read = detail_shares.read_month(loc, period, ml.resolve_path, openpyxl)
        read["locator"] = loc or {}
        out[kind] = read
    return out


def _not_reported(kind, read, period, measure):
    return {"kind": kind, "status": "not_reported", "period": period,
            "month": _month_words(period) if period else None, "measure": measure,
            "why": read.get("why") if read else "no detail file is set up"}


def customer_share_table(read, period, stores):
    """Customers, largest first, the top ten by name and the rest as one row."""
    loc = read.get("locator") or {}
    measure = loc.get("measure") or "receivables"
    if not read.get("items"):
        return _not_reported("customers", read, period, measure)
    items, total, ok = read["items"], read["total"], loc.get("ok_statuses") or []
    month = _month_words(period)
    count = len(items)
    noun = _plural(loc.get("name_column") or "customer")

    def fig(i):
        return _share_figure(
            i["share"],
            f"{i['name']}'s {month} {measure}, ${i['amount']:,.2f}, over the "
            f"{measure} of all {count} {noun} in the file, ${total:,.2f}.",
            [_detail_hop(read, period, stores, i["cells"])])
    rows = []
    top = detail_shares.TOP_CUSTOMERS
    # One customer past the top ten prints by name: a row of one is not a group.
    shown = items if count <= top + 1 else items[:top]
    for i in shown:
        rows.append({"type": "item", "name": i["name"], "share": fig(i),
                     "status": i.get("status"),
                     "flag": detail_shares.is_flagged(i.get("status"), ok)})
    rest = items[len(shown):]
    if rest:
        statuses = list(dict.fromkeys(i.get("status") for i in rest if i.get("status")))
        said = None
        if len(statuses) == 1 and all(i.get("status") for i in rest):
            said = statuses[0] + (" (both)" if len(rest) == 2 else f" (all {len(rest)})")
        elif statuses:
            said = "Mixed"
        amount = sum(i["amount"] for i in rest)
        rows.append({"type": "other", "name": f"Other {len(rest)} {noun}",
                     "members": [i["name"] for i in rest],
                     "share": _share_figure(
                         sum(i["share"] for i in rest),
                         f"The {month} {measure} of the {len(rest)} smallest {noun} "
                         f"({', '.join(i['name'] for i in rest)}), ${amount:,.2f}, "
                         f"over the {measure} of all {count} {noun}, ${total:,.2f}.",
                         [_detail_hop(read, period, stores,
                                      [c for i in rest for c in i["cells"]])]),
                     "status": said,
                     "flag": any(detail_shares.is_flagged(i.get("status"), ok)
                                 for i in rest)})
    top5 = None
    if count > 5:
        top5 = _share_figure(
            sum(i["share"] for i in items[:5]),
            f"The five largest {noun}' {month} {measure} "
            f"({', '.join(i['name'] for i in items[:5])}), over the {measure} of all "
            f"{count} {noun}, ${total:,.2f}.",
            [_detail_hop(read, period, stores, [c for i in items[:5] for c in i["cells"]])])
    return _computed("customers", read, period, stores, measure, rows, top5=top5,
                     total_note=_status_counts(read, period, stores, ok, noun),
                     count=count, noun=noun,
                     headers=[loc.get("name_column") or "Customer", "Share",
                              "Account status" if loc.get("status_column") else None])


def _total_figures(read, period, stores, measure, noun):
    month, total = _month_words(period), read["total"]
    cells = [c for i in read["items"] for c in i["cells"]]
    hop = _detail_hop(read, period, stores, cells)
    amount = _share_figure(
        total, f"The {month} {measure} of the {len(read['items'])} {noun} in the file, "
               f"added up.", [hop], unit="usd")
    whole = _share_figure(
        sum(i["share"] for i in read["items"]),
        f"The shares of all {len(read['items'])} {noun} add up to the whole, "
        f"${total:,.2f}.", [hop])
    return amount, whole


def _computed(kind, read, period, stores, measure, rows, top5=None, total_note=None,
              count=None, headers=None, noun="customers", total_label=None):
    amount, whole = _total_figures(read, period, stores, measure, noun)
    notes = []
    ft = read.get("file_total")
    if ft is not None and abs(ft - read["total"]) > 1.0:
        notes.append(f"The {noun} in the file add up to ${read['total']:,.2f}; the file's "
                     f"own total row reads ${ft:,.2f}. The shares are of the rows.")
    return {"kind": kind, "status": "computed", "period": period,
            "month": _month_words(period), "measure": measure,
            # Every name the month's file holds, once: the gate holds the table to it.
            "names": [i["name"] for i in read["items"]],
            "file": _detail_source(read, period, stores),
            "total": amount, "count": count or len(read["items"]), "noun": noun,
            "top5": top5, "headers": [h for h in (headers or [])],
            "rows": rows, "total_row": {"label": total_label or "Total", "share": whole,
                                        "note": total_note},
            "notes": notes}


def end_market_share_table(segments, read, period, stores, cited, docs=()):
    """End markets as groups of the customers setup listed under each, with their
    share of the month's file; customers no segment lists come last."""
    segments = _item_list(segments) or []
    loc = (read or {}).get("locator") or {}
    measure = loc.get("measure") or "receivables"
    computed = bool(read and read.get("items"))
    skip = {"customers"} | ({k for k in SHARE_PARTS} if computed else set())
    name_keys = ("market", "segment", "name", "end_market")
    if not computed:
        rows = []
        for seg in segments:
            rows.append({"type": "group", "name": _item_name(seg, name_keys) or "Segment",
                         "share": None,
                         "notes": _item_notes(seg, cited, skip | set(name_keys), docs)})
            for c in seg.get("customers") or []:
                rows.append({"type": "item", "name": " ".join(str(c).split()),
                             "share": None})
        out = _not_reported("end_markets", read, period, measure)
        out["rows"] = rows
        return out
    items, total = read["items"], read["total"]
    month = _month_words(period)
    count = len(items)
    noun = _plural(loc.get("name_column") or "customer")
    groups, rest = detail_shares.segment_groups(items, segments)
    check = detail_shares.segment_check([i["name"] for i in items], segments)

    def item_fig(i):
        return _share_figure(
            i["share"],
            f"{i['name']}'s {month} {measure}, ${i['amount']:,.2f}, over the {measure} "
            f"of all {count} {noun} in the file, ${total:,.2f}.",
            [_detail_hop(read, period, stores, i["cells"])])

    def group_fig(name, members, said):
        amount = sum(m["amount"] for m in members)
        return _share_figure(
            sum(m["share"] for m in members),
            f"The {month} {measure} of {said} ({', '.join(m['name'] for m in members)}), "
            f"${amount:,.2f}, over the {measure} of all {count} {noun}, ${total:,.2f}.",
            [_detail_hop(read, period, stores, [c for m in members for c in m["cells"]])])

    rows = []
    for g in groups:
        rows.append({"type": "group", "name": g["name"],
                     "share": group_fig(g["name"], g["members"],
                                        f"the {noun} listed under {g['name']}")
                     if g["members"] else None,
                     "notes": _item_notes(g["segment"], cited, skip | set(name_keys), docs)})
        rows.extend({"type": "item", "name": m["name"], "share": item_fig(m)}
                    for m in g["members"])
        for missing in check["absent_from_file"].get(g["name"], []):
            rows.append({"type": "item", "name": " ".join(str(missing).split()),
                         "share": None, "absent": True})
    if rest:
        rows.append({"type": "group", "name": detail_shares.NOT_ASSIGNED, "flag": True,
                     "tag": "check setup",
                     "share": group_fig(detail_shares.NOT_ASSIGNED, rest,
                                        f"the {noun} no segment lists"),
                     "notes": []})
        rows.extend({"type": "item", "name": m["name"], "share": item_fig(m), "flag": True}
                    for m in rest)
    out = _computed("end_markets", read, period, stores, measure, rows, count=count,
                    noun=noun, total_label=f"Total · {count} {noun}",
                    headers=[f"Segment and {noun}", "Share"])
    out["check"] = {"unassigned": check["unassigned"],
                    "duplicates": check["duplicates"]}
    for name, segs in check["duplicates"].items():
        out["notes"].append(f"{name} is listed under {' and '.join(segs)}; it is counted "
                            f"once, under {segs[0]}.")
    return out


def revenue_line_share_table(read, period, stores, channels, cited, docs=()):
    """Revenue by service line or channel, each group with its lines and their share
    of the month's revenue file. A record channel the file names carries its other
    parts (its economics) under its row."""
    loc = (read or {}).get("locator") or {}
    measure = loc.get("measure") or "revenue"
    if not (read and read.get("items")):
        return _not_reported("revenue_lines", read, period, measure)
    items, total = read["items"], read["total"]
    month = _month_words(period)
    noun = _plural(loc.get("name_column") or "line")
    record = {}
    for ch in _item_list(channels) or []:
        name = _item_name(ch, ("channel", "name", "service_line", "segment"))
        if name:
            record[" ".join(name.split()).casefold()] = ch
    matched = set()

    def notes_for(name):
        ch = record.get(" ".join(str(name).split()).casefold())
        if not ch:
            return []
        matched.add(" ".join(str(name).split()).casefold())
        return _item_notes(ch, cited, set(SHARE_PARTS) | {"channel", "name",
                                                          "service_line", "segment"}, docs)

    def fig(name, members):
        amount = sum(m["amount"] for m in members)
        return _share_figure(
            sum(m["share"] for m in members),
            f"The {month} {measure} of {name}, ${amount:,.2f}, over the {measure} of "
            f"all {len(items)} {noun} in the file, ${total:,.2f}.",
            [_detail_hop(read, period, stores, [c for m in members for c in m["cells"]])])

    groups, loose = detail_shares.line_groups(items)
    rows = []
    for g in groups:
        rows.append({"type": "group", "name": g["name"], "share": fig(g["name"], g["members"]),
                     "amount": round(sum(m["amount"] for m in g["members"]), 2),
                     "notes": notes_for(g["name"])})
        rows.extend({"type": "item", "name": m["name"], "share": fig(m["name"], [m]),
                     "amount": round(m["amount"], 2)}
                    for m in g["members"])
    for m in loose:
        rows.append({"type": "line", "name": m["name"], "share": fig(m["name"], [m]),
                     "amount": round(m["amount"], 2), "notes": notes_for(m["name"])})
    # Revenue by line is a share table only: a line's own status is not printed.
    name_col = loc.get("name_column") or "Line"
    group_col = loc.get("group_column")
    headers = [f"{group_col} and {noun}" if groups else name_col, "Share"]
    out = _computed("revenue_lines", read, period, stores, measure, rows,
                    headers=headers, noun=noun)
    out["record_matched"] = sorted(matched)
    out["record_unmatched"] = [k for k in record if k not in matched]
    return out


def company_layout(fid, raw, details, period, stores, cited, docs=()):
    """How one Company row lays out: its statements, a table where the record holds a
    list of like items, and the share table the run worked out, with the statements
    that come after it. Returns {"before", "table", "share", "after"}."""
    out = {"before": [], "table": None, "share": None, "after": []}
    if fid == "end_markets" and _item_list(raw) and period:
        out["share"] = end_market_share_table(raw, (details or {}).get("customers"),
                                              period, stores, cited, docs)
        return out
    if isinstance(raw, dict):
        lists = {k: x for k, x in _named_parts(raw) if _item_list(x)}
        statements = {k: x for k, x in raw.items() if k not in lists}
        if fid == "business_model":
            channels = next(iter(lists.values()), None)
            out["share"] = revenue_line_share_table(
                (details or {}).get("revenue_lines"), period, stores, channels, cited, docs) \
                if period else None
            computed = bool(out["share"] and out["share"]["status"] == "computed")
            if channels and not (computed and not out["share"]["record_unmatched"]):
                out["table"] = record_table(channels, cited, docs=docs)
            if computed:
                # A list of plain names the table already prints, row for row, is
                # said once, by the table.
                named = {" ".join(str(r["name"]).split()).casefold()
                         for r in out["share"]["rows"]}
                statements = {k: x for k, x in statements.items()
                              if not (isinstance(x, list) and x
                                      and all(isinstance(i, str) for i in x)
                                      and {" ".join(i.split()).casefold() for i in x}
                                      <= named)}
        elif lists:
            out["table"] = record_table(next(iter(lists.values())), cited, docs=docs)
        if fid == "customers" and period:
            out["share"] = customer_share_table((details or {}).get("customers") or {},
                                                period, stores)
            if out["share"]["status"] == "computed" and "concentration" in statements:
                # The table states the concentration this month; the record's own
                # sentence about it was written at setup and is left off.
                keys = [k for k in statements]
                at = keys.index("concentration")
                out["before"] = record_lines({k: statements[k] for k in keys[:at]}, cited, docs)
                out["after"] = record_lines({k: statements[k] for k in keys[at + 1:]},
                                            cited, docs)
                return out
        out["before"] = record_lines(statements, cited, docs)
        return out
    table = record_table(raw, cited, docs=docs)
    if table:
        out["table"] = table
    else:
        out["before"] = record_lines(raw, cited, docs)
    return out


def stated_concentration(figs, memo_ref):
    """The customer concentration the deal record states as figures -- the five
    largest customers' share and the largest single customer's, with the year and
    document they come from -- for a borrower that sends no customer detail file.
    Setup copies these from the underwriting memo; the run never works them out."""
    if not isinstance(figs, dict) or figs.get("top5_share") is None:
        return None
    try:
        top5 = float(figs["top5_share"])
        big = figs.get("largest_share")
        big = None if big is None else float(big)
    except (TypeError, ValueError):
        return None
    return {"top5": top5, "largest": big, "largest_is_max": bool(figs.get("largest_is_max")),
            "basis": figs.get("basis"), "source_label": figs.get("source_label")
            or ("Final IC memo" if memo_ref else None), "source": memo_ref}


def build_deal_company(dc, cfg, stores, absent, period=None):
    """What the company does, and the five facts the card states beside it.

    Five fixed rows, so the card reads the same on every borrower and a fact the deal
    record does not carry is visibly absent rather than silently dropped -- an empty
    row would read as a company with no end markets rather than a file with no
    answer. Each row names its sources first; a record list of like items is a table;
    the customer, end-market and revenue shares are worked out from the month's own
    detail files (detail_shares.py), never copied from setup.
    """
    static = (dc or {}).get("static") or {}
    profile = static.get("business_profile") or {}
    memo_path = (cfg.get("paths") or {}).get("ic_uw_memo_path")
    memo_ref = doc_ref(memo_path, stores)
    details = read_details(cfg, period)
    docs = record_documents(profile)
    facts, missing = [], []
    for fid, column, label, fields in COMPANY_FACTS:
        raw = first_value(profile, *fields)
        text = flatten_value(raw)
        # The record already holds the fact's structure -- named parts, a list of
        # people or channels -- so the card keeps it, one line per part, and names
        # the documents the lines cite once, in the row's sources line.
        cited = []
        lines = record_lines(raw, cited, docs) if text else []
        fact = {"id": fid, "column": column, "label": label,
                "value": text or NOT_ON_FILE, "present": bool(text),
                "lines": lines}
        if text:
            fact.update(company_layout(fid, raw, details, period, stores, cited, docs))
        if fid == "customers" and isinstance(raw, dict):
            fact["concentration"] = stated_concentration(
                raw.get("concentration_figures"), memo_ref)
        fact["cited"] = cited
        files = [s["file"] for s in (fact.get("share"),)
                 if s and s.get("status") == "computed" and s.get("file")]
        fact["sources"] = ([dict(memo_ref, label=None)] if memo_ref else []) \
            + [{"name": c} for c in cited] + files
        facts.append(fact)
        if not text:
            missing.append(label.lower())
    if missing:
        absent.append({
            "kind": "deal_fact_absent", "section": "deal_company",
            "what": "Company facts",
            "reason": "the deal record on file does not state "
                      + ", ".join(sorted(missing))
                      + ", so the Company card leaves them out."})
    return {"one_liner": static.get("business_one_liner"),
            "facts": facts,
            "source_ref": memo_ref}


def covenant_summary_row(spec, absent):
    """The one covenant row the Key terms card carries, in plain words.

    Thresholds live on the Covenants tab, so this row says what the agreement
    TESTS and how the tests combine -- an either/or the reader has to know about
    before reading a leg's own breach word, and the standalone tests beside it.
    """
    covs = [c for c in ((spec or {}).get("covenants") or [])
            if isinstance(c, dict) and c.get("primitive") and not is_analytical(c)]
    if not covs:
        absent.append({
            "kind": "covenant_summary_absent", "section": "deal_terms",
            "what": "Financial covenants",
            "reason": "the agreement on file sets no financial covenant that is "
                      "measured against a figure, so the Key terms card has no "
                      "covenant row."})
        return None
    labels = either_or_labels(spec=spec)
    shorts = covenant_short_names([c.get("name") or c.get("id") for c in covs])
    groups = {}
    standalone = []
    for c in covs:
        name = shorts.get(str(c.get("name") or c.get("id"))) \
            or str(c.get("name") or c.get("id"))
        grp = c.get("either_or_group")
        if grp:
            groups.setdefault(str(grp), []).append(name)
        else:
            standalone.append(name)
    parts = []
    for grp in sorted(groups):
        legs = sorted(str(n) for n in groups[grp])
        parts.append(f"{labels.get(grp) or grp}: only one of "
                     + " or ".join(legs) + " has to be met")
    if standalone:
        names = sorted(str(n) for n in standalone)
        listed = (names[0] if len(names) == 1
                  else ", ".join(names[:-1]) + " and " + names[-1])
        parts.append(("plus " if parts else "") + listed
                     + (", each tested on its own" if len(names) > 1
                        else ", tested on its own"))
    return {"id": "financial_covenants", "label": "Financial covenants",
            "value": "; ".join(parts) + ".",
            "link": "#sec-covenant", "present": True}


# The deal-record fields the Facility row's sentence is built from, each of which
# setup may have read from a different document.
FACILITY_TERM_KEYS = ("commitment_usd", "funded_usd", "instrument", "draw_structure")


def _term_doc(source, stores, problems=None):
    """One recorded source as a document ref with its place in the document, or
    None when it names no file in the source or results folder, or a file its
    readable folder does not hold -- a link to a path nobody can open would look
    like a citation and answer nothing. Each source set aside is named in
    `problems`, for the memo to report.

    The link opens the file; the page, clause, sheet and cells are printed in
    the box beside it (`ml.term_source_place`)."""
    try:
        usable = bool(ml.parse_store_path(source.get("document")))
    except ml.ConfigError:
        usable = False
    if not usable:
        if problems is not None:
            # The file's name only: the recorded value may be a full path on the
            # machine that ran setup, which the memo must not carry.
            name = os.path.basename(str(source.get("document") or "").replace("\\", "/"))
            problems.append(f"{name or 'a recorded document'} is not in the source or "
                            "results folder")
        return None
    if ml.not_on_file(source["document"]):
        if problems is not None:
            problems.append(f"{source['document']} is not in its folder")
        return None
    ref = doc_ref(source["document"], stores)
    if not ref:
        return None
    # The box points at the page or cell and opens the file there; it does not
    # repeat a quote from it, so the reader checks the document itself. The
    # quote stays in the deal record for setup's own check.
    place = {k: v for k, v in ml.term_source_place(source).items() if k != "quote"}
    # The link opens the file at that place: a PDF on its page, a workbook on
    # its sheet and cell (`ml.place_link`).
    return dict(ref, **place, url=ml.place_link(ref.get("url"), place.get("page"),
                                                 place.get("sheet"), place.get("cells")))


def _given(v):
    return v not in (None, "", [], {})


def _term_groups(fac, key, precedence):
    """One term's sources split into the parts they state, each part's sources
    ranked by the fund's precedence: [(component, ranked)].

    Precedence decides only between documents that state the same thing. A fee
    letter naming the fee types and a sources-and-uses stating the closing fees
    paid are two parts (setup marks each with `component`), layered, not a
    conflict. Within a part, the highest-ranked source that STATES a value comes
    first: a higher document that is silent on the part does not outrank a lower
    one's figure. Setup's own estimate never comes first unless nothing else is
    recorded for the part.
    """
    order, parts = [], {}
    for s in ml.term_sources(fac, key):
        part = str(s.get("component") or "").strip()
        if part not in parts:
            order.append(part)
            parts[part] = []
        parts[part].append(s)
    out = []
    for part in order:
        ranked = ml.rank_term_sources(parts[part], precedence)
        stating = [s for s in ranked
                   if _given(s.get("value")) and s.get("kind") != "estimate"]
        if stating:
            ranked = [stating[0]] + [s for s in ranked if s is not stating[0]]
        out.append((part, ranked))
    return out


def _resolve_term(fac, key, precedence, field_value):
    """The value the memo shows for one term, and where it came from.

    Each part's top source gives its `value`; several parts read as one line in
    the order setup recorded them. With no recorded value, the deal-record field.
    An estimate is never a term's value: a term only an estimate states has none.
    Returns (value, groups, conflict, estimate_only), where `conflict` means two
    documents state different values for the same part.
    """
    groups = _term_groups(fac, key, precedence)
    values, conflict = [], False
    for _part, ranked in groups:
        top = ranked[0]
        if top.get("kind") == "estimate" or not _given(top.get("value")):
            continue
        values.append(top["value"])
        conflict = conflict or any(
            _given(s.get("value")) and s.get("kind") != "estimate"
            and not ml.same_term_value(s["value"], top["value"]) for s in ranked[1:])
    estimate_only = bool(groups) and all(r[0].get("kind") == "estimate" for _, r in groups)
    if estimate_only:
        value = None
    elif len(values) == 1:
        value = values[0]
    elif values:
        value = "; ".join(flatten_value(v) for v in values)
    else:
        value = field_value
    return value, groups, conflict, estimate_only


def _term_citations(groups, stores, problems=None):
    """The sources as the refs a row's box links, each part's top source first.

    A ref carries the file and its place only: what each source says, and where
    it stands in the order, is the box's method line (`_term_method`), so a
    source line stays a short link whatever layout the box prints it in.
    """
    out = []
    for _part, ranked in groups:
        for s in ranked:
            ref = _term_doc(s, stores, problems)
            if ref is not None and ref not in out:
                out.append(ref)
    return out


def _doc_word(source):
    """A source as the method line names it: its file name without the folder
    or the extension ("amendment_1.pdf" reads "amendment 1")."""
    name = os.path.basename(str(source.get("document") or "").replace("\\", "/"))
    return " ".join(os.path.splitext(name)[0].replace("_", " ").split()) or "a document"


def _and(words):
    words = list(dict.fromkeys(w for w in words if w))
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _term_method(label, groups, conflict, cited):
    """The sentence a row's box opens with: where the value was read and, when
    several documents state it, what each says and why the row shows the one it
    does. The source lines under it are plain links to the files."""
    if not cited:
        return (f"{label} as the deal record states it. Setup recorded no document "
                "on file for this term.")
    if groups and all(r[0].get("kind") == "estimate" for _, r in groups):
        top = groups[0][1][0]
        basis = flatten_value(top.get("basis"))
        said = flatten_value(top.get("value"))
        return (f"No document on file states the {label.lower()}. Setup's own estimate, "
                "not a contractual term" + (f": {said}" if said else "")
                + (f" (basis: {basis})" if basis else "")
                + f", worked out from {_doc_word(top)}.")
    named = [(p, r) for p, r in groups if r]
    if len(named) > 1 and any(p for p, _ in named):
        text = (f"{label}, each part as the document that states it: "
                + "; ".join(f"{p or 'the rest'} from {_doc_word(r[0])}" for p, r in named)
                + ".")
    else:
        # A card value read from two terms names each term's document.
        docs = list(dict.fromkeys(_doc_word(r[0]) for _, r in named))
        text = f"{label} as {_and(docs)} " + ("states" if len(docs) == 1 else "state") + " it."
    for part, ranked in named:
        top, rest = ranked[0], ranked[1:]
        if not rest:
            continue
        where = f" on the {part}" if part and len(named) > 1 else ""
        same, other, quiet = [], {}, []
        for s in rest:
            if s.get("kind") == "estimate":
                continue
            if not _given(s.get("value")) or not _given(top.get("value")):
                quiet.append(_doc_word(s))
            elif ml.same_term_value(s["value"], top["value"]):
                same.append(_doc_word(s))
            else:
                key = next((k for k in other if ml.same_term_value(k, s["value"])),
                           flatten_value(s["value"]))
                other.setdefault(key, []).append(_doc_word(s))
        if other:
            kind = ml.TERM_SOURCE_KIND_WORDS.get(top.get("kind"), "this document")
            text += (f" The documents on file disagree{where}: {_doc_word(top)} ranks "
                     f"first in the fund's order of precedence, as {kind}; "
                     + "; ".join(f"{_and(docs)} {'say' if len(set(docs)) > 1 else 'says'} {v}"
                                 for v, docs in other.items()) + ".")
        if same:
            text += (f" {_and(same)} {'state' if len(set(same)) > 1 else 'states'} "
                     f"the same{where}.")
        if quiet:
            text += f" Also cited{where}: {_and(quiet)}."
    return text


def build_deal_terms(dc, dc_path, spec, stores, absent, borrower_name=None,
                     precedence=None):
    """The deal's economics as the Key terms card prints them.

    Sixteen fixed rows in one fixed order. Each row cites the document setup read
    the term from (`static.facility.term_sources`), not the credit agreement by
    default: a deal's terms sit in its amendments, security agreement, fee letter,
    closing workbooks and IC memo too. Where several documents state a term, the
    fund's order of precedence (`precedence`, from borrower-config
    `term_source_precedence`, else `ml.TERM_SOURCE_PRECEDENCE`) picks the one the
    row shows, and the box lists the rest. A term with no recorded document cites
    the deal record alone; a row with no value cites nothing.

    The facility row is COMPOSED -- size, what is drawn and how it may be drawn
    read as one sentence rather than three cells a reader has to add up -- and it
    carries the availability sentence, because a size beside a funded balance
    invites a subtraction that is very often not available money.
    """
    static = (dc or {}).get("static") or {}
    fac = static.get("facility") or {}
    fees = fac.get("fees") if isinstance(fac.get("fees"), dict) else {}
    dc_ref = doc_ref(dc_path, stores)
    problems = ml.term_source_problems(fac, precedence)

    def wrap(cited):
        # The deal record stays the row's own ref, with the documents it was read
        # from under it: the box shows those and never names the record itself.
        return dict(dc_ref, upstream=cited) if dc_ref is not None else (cited or None)

    # The facility sentence: each part from its own top-ranked source.
    shown_fac, fac_cited, fac_conflict = dict(fac), [], False
    avail_keys = [k for k in AVAILABILITY_FIELDS if _num(fac.get(k)) is not None][:1]
    for key in (*FACILITY_TERM_KEYS, *avail_keys):
        value, groups, conflict, _est = _resolve_term(fac, key, precedence, fac.get(key))
        if key.endswith("_usd") and _num(value) is None:
            value = fac.get(key)
        shown_fac[key] = value
        fac_conflict = fac_conflict or conflict
        fac_cited += [r for r in _term_citations(groups, stores, problems)
                      if r not in fac_cited]
    facility_ref = wrap(fac_cited)

    avail = availability(shown_fac)
    rows, missing, not_stated = [], [], []
    for rid, label, fields in TERM_ROWS:
        note = fac.get("_" + rid + "_note")
        if rid == "facility":
            raw, note = _facility_sentence(shown_fac), avail.get("undrawn_note")
            conflict = fac_conflict
            method = ("The facility's size, funding and structure as the documents "
                      "below state them." if fac_cited else
                      _term_method(label, [], False, []))
            if fac_conflict:
                method += (" The documents on file disagree on part of it; each one "
                           "and what it says is listed below, the one used first.")
            row_ref = facility_ref
        else:
            keys = ("sponsor", "sponsor_status") if rid == "sponsor" else (rid, *fields)
            key = next((k for k in keys if ml.term_sources(fac, k)), None)
            field = (static.get("sponsor_status") if rid == "sponsor"
                     else first_value(fac, *fields) or first_value(fees, *fields))
            raw, groups, conflict, estimate_only = _resolve_term(fac, key, precedence,
                                                                 field)
            cited = _term_citations(groups, stores, problems)
            method = _term_method(label, groups, conflict, cited)
            row_ref = wrap(cited)
            stated_by = next((r[0] for _, r in groups if r[0].get("kind") != "estimate"
                              and _given(r[0].get("value"))), {})
            said = flatten_value(raw) or ""
            if estimate_only or said.lower().rstrip(". ") == NOT_STATED or (
                    _NONE_WORDS.match(said)
                    and stated_by.get("kind") not in ml.TERM_SOURCE_EXECUTED_KINDS):
                # "None" is a claim about the deal, so an executed document has to
                # make it; without one the honest words are that nothing on file
                # states the term. An estimate is never the value either: the row
                # says not stated, and only its box carries the estimate.
                keep = estimate_only and bool(cited)
                rows.append({"id": rid, "label": label, "value": NOT_STATED,
                             "kind": "text", "note": None,
                             "method": method if keep else None, "conflict": False,
                             "source_ref": row_ref if keep else None, "present": False})
                not_stated.append(label.lower())
                continue
        text = flatten_value(raw)
        # The borrower is known -- it is the name at the top of this memo -- so a
        # facility record that does not repeat it says the borrower's name rather
        # than "not on file", which reads as a deal record with no borrower.
        if not text and rid == "borrower" and borrower_name:
            text = str(borrower_name)
        kind = ("date" if rid.endswith("_date")
                else "prose" if text and len(text) > 140 else "text")
        rows.append({"id": rid, "label": label,
                     "value": text or NOT_ON_FILE, "kind": kind,
                     "note": note, "method": method if text else None,
                     "conflict": bool(text) and conflict,
                     "source_ref": row_ref if text else None,
                     "present": bool(text)})
        # Two or more fees, each with its own terms, read as a table of fee and
        # terms rather than one run-on line. The words are the record's own.
        if rid == "fees" and isinstance(raw, dict):
            lines = [(_label_of(k), " ".join(str(flatten_value(x) or "").split()))
                     for k, x in _named_parts(raw)]
            lines = [[k, x] for k, x in lines if x]
            if len(lines) >= 2:
                rows[-1]["table"] = {"columns": ["Fee", "Terms"], "rows": lines}
        if not text:
            missing.append(label.lower())

    def trace(label, *keys):
        # A card value reads the same documents, in the same order of precedence,
        # as the row for its terms: the same links, method line and conflict flag.
        groups, conflict = [], False
        for key in keys:
            if key:
                _v, g, c, _e = _resolve_term(fac, key, precedence, fac.get(key))
                groups += g
                conflict = conflict or c
        cited = _term_citations(groups, stores, problems)
        return {"source_ref": wrap(cited), "conflict": conflict,
                "method": _term_method(label, groups, conflict, cited)}

    if problems:
        # Never dropped unseen: a citation setup recorded but the memo could not
        # use is named, so the record can be corrected.
        absent.append({
            "kind": "term_source_invalid", "section": "deal_terms",
            "what": "Key terms sources",
            "reason": "the deal record's note of where some terms were read could not "
                      "all be used, so those rows do not cite it: "
                      + "; ".join(dict.fromkeys(problems)) + "."})
    if not_stated:
        absent.append({
            "kind": "term_absent", "section": "deal_terms", "what": "Key terms",
            "reason": "the documents on file do not state "
                      + ", ".join(not_stated) + " for this deal, so those rows say so."})
    if missing:
        absent.append({
            "kind": "term_unrecorded", "section": "deal_terms", "what": "Key terms",
            "reason": "the deal record does not yet record "
                      + ", ".join(missing) + "; re-running setup reads them from the "
                      "documents on file, so until then those rows say not on file."})
    return {"rows": rows,
            "card": key_terms_card(fac.get("key_terms_card"), trace, stores),
            "covenant_summary_row": covenant_summary_row(spec, absent),
            # Carried for the figures the card prints, not for the page.
            "commitment_usd": _num(shown_fac.get("commitment_usd")),
            "funded_usd": _num(shown_fac.get("funded_usd")),
            "undrawn_usd": avail.get("undrawn_usd"),
            "undrawn_note": avail.get("undrawn_note"),
            "source_ref": facility_ref}


def key_terms_card(card, trace, stores):
    """The Key terms card as setup laid it out: a strip of headline terms, then
    groups of rows, each value in the record's short words. `terms` names the
    facility keys the value was read from, and `trace(label, *terms)` gives it the
    same sources, method line and conflict flag as those terms' rows
    (`static.facility.term_sources`). Without one the card prints the fixed rows
    instead."""
    if not isinstance(card, dict) or not (card.get("strip") or card.get("groups")):
        return None

    def item(x):
        if not isinstance(x, dict) or not x.get("value"):
            return None
        out = {k: x.get(k) for k in ("label", "value", "note", "sub") if x.get(k)}
        t = trace(x.get("label") or "The term", *(x.get("terms") or []))
        out["source_ref"] = t.get("source_ref")
        out["method"] = t.get("method")
        out["conflict"] = bool(t.get("conflict"))
        if x.get("fees"):
            out["fees"] = [{"name": f.get("name"), "amount": _num(f.get("amount"))}
                           for f in x["fees"] if isinstance(f, dict)]
            # The total is the sum of the fees, worked out here. Setup's own total is
            # kept only to say so when it does not match that sum.
            amounts = [f["amount"] for f in out["fees"]]
            out["total"] = (round(sum(amounts), 2)
                            if amounts and all(a is not None for a in amounts) else None)
            stated = _num(x.get("total"))
            if stated is not None and (out["total"] is None
                                       or abs(stated - out["total"]) >= 0.5):
                out["total_stated"] = stated
            out["total_note"] = x.get("total_note")
        if x.get("link"):
            out["link"] = x["link"]
        return out

    strip = [i for i in map(item, card.get("strip") or []) if i]
    groups = []
    for g in card.get("groups") or []:
        rows = [i for i in map(item, (g or {}).get("rows") or []) if i]
        if rows:
            groups.append({"title": g.get("title"), "rows": rows})
    sources = [{"name": s.get("name"),
                "ref": doc_ref(s.get("path"), stores) if s.get("path") else None}
               for s in card.get("sources") or [] if isinstance(s, dict) and s.get("name")]
    return {"strip": strip, "groups": groups, "sources": sources}


def _facility_sentence(fac):
    """Size, drawn balance and draw structure as one sentence."""
    size, funded = _num(fac.get("commitment_usd")), _num(fac.get("funded_usd"))
    instrument = flatten_value(fac.get("instrument"))
    bits = []
    if size is not None:
        bits.append(f"${size:,.0f}" + (f" {instrument}" if instrument else " facility"))
    elif instrument:
        bits.append(instrument)
    if funded is not None:
        bits.append(f"${funded:,.0f} advanced to date")
    structure = flatten_value(fac.get("draw_structure"))
    if structure:
        bits.append(structure)
    return "; ".join(bits) or None


def build_deal_transaction(dc, cfg, stores, absent):
    """The five elements the transaction paragraph rests on, as field hints.

    The paragraph is the analyst's, written from the whole deal record and the
    documents. A deal record may state an element under any field (the agent in
    the agreement reference, proceeds in the draw structure), so a field-name
    match here is a hint for the writer, never a finding that no document states
    the element. The paragraph leaves out what no source states. Use of proceeds
    is the one element a reader expects in every deal, so when the deal record
    mentions it nowhere the run lists it on the memo's data-quality card, not in the
    paragraph.
    """
    static = (dc or {}).get("static") or {}
    fac = static.get("facility") or {}
    paths = cfg.get("paths") or {}
    elements = {}
    ref = doc_ref(paths.get("credit_agreement_path"), stores)
    for eid, words, fields in TRANSACTION_ELEMENTS:
        raw = first_value(fac, *fields)
        if eid == "facility_structure" and raw is not None:
            raw = _facility_sentence(fac) or raw
        text = flatten_value(raw)
        elements[eid] = {"words": words, "present": bool(text),
                         "value": text or None,
                         "source_ref": ref if text else None}
    # A deal record often states proceeds outside the named fields (in the draw
    # structure, say), so the note fires only when no text in it mentions them.
    if (not elements.get("use_of_proceeds", {}).get("present")
            and "proceeds" not in json.dumps(static, ensure_ascii=False).casefold()):
        absent.append({
            "kind": "transaction_element_unstated", "section": "deal_transaction",
            "what": "Use of proceeds",
            "reason": "the deal record does not mention a use of proceeds, so the "
                      "transaction paragraph leaves it out. Check the credit agreement "
                      "and the IC memo."})
    sources = []
    for path, dated in ([(paths.get("credit_agreement_path"), None)]
                        + [(p, None) for p in
                           (paths.get("credit_agreement_amendment_paths") or [])]
                        + [(paths.get("ic_uw_memo_path"), None)]
                        + [(p, None) for p in
                           (paths.get("ic_uw_memo_supplemental_paths") or [])]):
        d = doc_ref(path, stores, dated=dated)
        if d:
            sources.append(d)
    return {"elements": elements, "sources": sources}


def build_deal_security(dc, cfg, period, stores, absent):
    """Who holds the loan and on what basis, as of period end.

    The card prints a facts list of what the sources state: held at close, cost,
    any stated balance or mark, and the holder. The rows below carry the figures;
    a column no document fills is left out of the card. The holder line names the
    agreement by the name the sources line uses, and states the split across
    lender vehicles only as the deal record states it. Cost at close is par net
    of the discount the deal record states.
    """
    static = (dc or {}).get("static") or {}
    fac = static.get("facility") or {}
    agreement_ref = doc_ref((cfg.get("paths") or {}).get("credit_agreement_path"),
                            stores)
    as_of_iso = ml.month_end_iso(_period_label(period)) if period else None
    par = _num(fac.get("funded_usd"))
    oid = leading_pct(fac.get("oid"))

    def cell(value=None, unit=None, words=None, ref=None):
        return {"value": value, "unit": unit, "absent_words": words,
                "source_ref": ref}

    holder = [
        cell(words=("Lender of record per the executed loan and security agreement"),
             ref=agreement_ref),
        cell(words="split undetermined"),
        cell(words="—"), cell(words="—"), cell(words="—"),
        cell(words="—"), cell(words="—"), cell(words="—"),
    ]
    cost_pct = None if oid is None else 1.0 - oid
    total = [
        cell(words="Total"),
        (cell(par, "usd", ref=agreement_ref) if par is not None
         else cell(words=NOT_ON_FILE)),
        (cell(cost_pct, "%", ref=agreement_ref) if cost_pct is not None
         else cell(words="not stated in the deal file")),
        (cell(par * cost_pct, "usd", ref=agreement_ref)
         if (par is not None and cost_pct is not None) else cell(words=NOT_ON_FILE)),
        cell(words="not separable from the model's funded-debt line"),
        cell(words="not on file"), cell(words="not on file"), cell(words="n/a"),
    ]
    if par is None:
        absent.append({
            "kind": "security_basis_absent", "section": "deal_security",
            "what": "Hold at close",
            "reason": "the deal record on file does not state how much was advanced "
                      "at close, so the holding is not stated at par."})
    if cost_pct is None:
        absent.append({
            "kind": "security_basis_absent", "section": "deal_security",
            "what": "Cost at close",
            "reason": "the deal record does not state a discount to par as a "
                      "percentage, so cost at close is not shown against par."})
    absent.append({
        "kind": "security_basis_absent", "section": "deal_security",
        "what": "Principal outstanding, fair value and enterprise value",
        "reason": "the monthly reporting states one funded-debt figure covering "
                  "every borrowing, so the balance of our own loan including "
                  "accrued PIK cannot be separated out; the mark and the "
                  "enterprise value sit with fund accounting and the valuation "
                  "process rather than in the monthly package."})
    holder = None
    if agreement_ref:
        name = str(agreement_ref.get("name") or "the credit agreement")
        split = flatten_value(first_value(fac, "lender_split", "holder_split",
                                          "allocation_by_vehicle"))
        holder = (f"Lender of record under the {name}; "
                  + (f"split across lender vehicles: {split}" if split else
                     # Printed only after the deal record was checked for a split.
                     "the split across lender vehicles is not stated"))
    return {"as_of": _us_date(as_of_iso),
            "holder": holder,
            "holder_ref": agreement_ref,
            "sources": [agreement_ref] if agreement_ref else [],
            "columns": [(c + f" · {_us_date(as_of_iso)}"
                         if c.startswith("Principal") and as_of_iso else c)
                        for c in SECURITY_COLUMNS],
            "rows": [{"id": "holder_of_record", "kind": "holder", "cells": holder},
                     {"id": "total", "kind": "total", "cells": total}]}


# The lien a security description opens with, in the words a ranking column uses.
# Second lien and unsecured are tested first: a second-lien text often also names the
# first lien it ranks behind, and "senior secured" says nothing about lien rank.
RANKING_WORDS = ((re.compile(r"\b(second[- ]priority|second[- ]lien)\b", re.I), "Second lien"),
                 (re.compile(r"\bunsecured\b", re.I), "Unsecured"),
                 (re.compile(r"\b(first[- ]priority|first[- ]lien)\b", re.I), "First lien"))


def ranking_of(*texts):
    """"First lien", "Second lien" or "Unsecured" from the first text that says which;
    None when none does. The full security description stays in its own block."""
    for text in texts:
        for pattern, word in RANKING_WORDS:
            if text and pattern.search(str(text)):
                return word
    return None


def build_deal_capstructure(dc, cfg, model, period, group, stores, absent,
                            unit=None):
    """The capital structure as one stack of claims at period end, with leverage.

    Each row is a claim on the company at the month end: each loan, any funded debt
    the balance sheet carries beyond the loans the documents name, the total, and
    equity at book below them. Every row is measured on the same date, and each
    debt row carries its multiple of the twelve months' EBITDA, so the columns hold
    for every row.

    Our loan's balance is its principal at the month end off its debt-service
    schedule, compared with the balance sheet's funded debt. When the two agree
    within 0.5% and no other lender is named, the balance sheet's figure stands for
    our loan; a larger gap is its own row. With no schedule on file and no other
    lender named, the balance sheet's funded debt is our loan, and the row says so. The amount funded at
    closing is never compared with a month-end balance: on an amortizing loan the
    gap is repayment, not unexplained debt.
    """
    static = (dc or {}).get("static") or {}
    fac = static.get("facility") or {}
    paths = cfg.get("paths") or {}
    dc_ref = doc_ref(paths.get("deal_context_path"), stores)
    to_usd = (lambda v: v) if unit is None else unit.to_dollars
    total = _num((group or {}).get("total_ex_leases"))
    fd_ref = None
    if group:
        fd_ref = {"store": _store_of(paths.get("model_output_path")),
                  "path_in_store": _in_store(paths.get("model_output_path")),
                  "sheet": "Balance Sheet", "period": period}
        fd_ref["url"] = _url(fd_ref["store"], fd_ref["path_in_store"], stores)[0]

    # The twelve months' EBITDA every multiple divides by, off the model's own row.
    lines = cfg.get("model_lines") or {}
    ebitda_row = lines.get("ebitda_bridge") or lines.get("reported_ebitda")
    ebitda, why_ebitda = (None, "the model is not on file") if model is None else \
        _model_sum(model, ebitda_row, period, to_usd, cfg, stores, "EBITDA")
    if ebitda is not None:
        # The name of the model row summed, so the card names the EBITDA it divides by.
        ebitda["label"] = ebitda_row
    if ebitda is None:
        absent.append({"kind": "ltm_ebitda_absent", "section": "deal_capstructure",
                       "what": "Debt as a multiple of EBITDA",
                       "reason": f"no twelve months' EBITDA: {why_ebitda}."})

    named = first_value(static, "other_debt", "prior_liens", "other_lenders") or []
    if isinstance(named, dict):
        named = [named]
    named = [e for e in (named if isinstance(named, list) else []) if isinstance(e, dict)]

    sched = next(iter(loan_schedules(paths).get("loans") or []), None)
    sched_row = next((r for r in (sched or {}).get("rows") or []
                      if str(r.get("month") or "")[:7] == period), None)
    principal = _num(loan_principal(sched_row)) if sched_row else None
    at_close = _num(fac.get("funded_usd"))
    close_words = (f" Funded at closing: ${at_close:,.0f}." if at_close is not None else "")
    # Our loan's balance and any debt the documents do not name, both at the month end.
    # With the schedule on file, the balance sheet's funded debt less our principal and
    # the named lenders is a gap. A gap inside the threshold is rounding or fees, so the
    # balance sheet's figure, the one the leverage test uses, stands for our loan when no
    # other lender is named. A larger gap is debt the documents do not name, and it gets
    # its own row: it is never folded into our loan.
    others_known = all(_num(first_value(e, "balance_usd", "amount_usd", "value")) is not None
                       for e in named)
    others_sum = sum(_num(first_value(e, "balance_usd", "amount_usd", "value")) or 0.0
                     for e in named)
    threshold = 0.005 * max(total or 0.0, 1.0)
    gap = (round(total - principal - others_sum, 2)
           if principal is not None and total is not None and others_known else None)
    sched_ref = ([{"store": _store_of(sched["schedule"]),
                   "path_in_store": _in_store(sched["schedule"]), "period": period}]
                 if principal is not None else None)
    if not named and total is not None and principal is None:
        ours, how = total, ("The balance sheet's funded debt at the month end. No debt-service "
                            "schedule is on file and the documents name no other lender, so "
                            "it is taken as this loan's balance." + close_words)
        ours_ref = [fd_ref]
    elif not named and gap is not None and abs(gap) < threshold:
        ours, how = total, ("The balance sheet's funded debt at the month end, the figure the "
                            "leverage test uses. The loan's debt-service schedule gives "
                            f"${principal:,.0f}, within 0.5% of it, and the documents name no "
                            "other lender." + close_words)
        ours_ref = [fd_ref] + sched_ref
    elif principal is not None:
        ours, how = principal, ("The loan's principal at the month end, off its "
                                "debt-service schedule." + close_words)
        ours_ref = [{"store": _store_of(sched["schedule"]),
                     "path_in_store": _in_store(sched["schedule"]), "period": period}]
    else:
        ours, how, ours_ref = None, "No month-end balance on file for this loan." + close_words, [dc_ref]

    rows = []

    def debt_row(rid, label, ranking, value, calc, refs, detail=None, strong=False):
        multiple = None
        if value is not None and ebitda and ebitda["value"] > 0:
            multiple = value / ebitda["value"]
        rows.append({"id": rid, "kind": "debt", "label": label, "detail": detail,
                     "ranking": ranking, "value": value,
                     "unit": "usd" if value is not None else None, "calc": calc,
                     "source_ref": [r for r in refs if r], "strong": strong,
                     "multiple": multiple,
                     "multiple_calc": (None if multiple is None else
                                       f"{label} over the twelve months' EBITDA to the month end."),
                     "multiple_steps": (None if multiple is None else [
                         {"l": label, "n": value, "u": "usd"},
                         {"l": "LTM EBITDA", "n": ebitda["value"], "u": "usd", "op": "÷"},
                         {"l": f"{label} / EBITDA", "n": multiple, "u": "x", "op": "=", "res": True}]),
                     "multiple_ref": (ebitda or {}).get("refs") or []})

    debt_row("our_instrument", flatten_value(fac.get("instrument")) or "Our loan",
             ranking_of(fac.get("ranking"), fac.get("security")), ours, how, ours_ref,
             detail=flatten_value(fac.get("interest_rate")))
    for i, entry in enumerate(named):
        v = _num(first_value(entry, "balance_usd", "amount_usd", "value"))
        debt_row(f"other_lender.{_slug(entry.get('lender') or entry.get('name') or i)}",
                 flatten_value(first_value(entry, "lender", "name")) or "Other lender",
                 ranking_of(first_value(entry, "ranking", "lien", "priority")) or
                 flatten_value(first_value(entry, "ranking", "lien", "priority")),
                 v, "The amount the deal record states for this lender.", [dc_ref])
    if not named:
        absent.append({"kind": "debt_schedule_absent", "section": "deal_capstructure",
                       "what": "Other lenders",
                       "reason": "the borrower delivers no schedule of its borrowings, so no "
                                 "other lender is named."})
    # Debt on the balance sheet that our loan and the named lenders do not account for.
    # Only a positive gap is debt; a balance sheet below the loans (debt shown net of
    # issuance costs, say) adds no row.
    if gap is not None and gap >= threshold:
        debt_row("other_funded_debt", "Other funded debt on the balance sheet",
                 None, gap, "Funded debt on the balance sheet less our loan's scheduled "
                 "principal and the loans the documents name, all at the month end. The "
                 "reporting does not say what it is.", [fd_ref] + (sched_ref or []))
    if len(rows) > 1:
        debt_row("total_funded_debt", "Total funded debt", None, total,
                 "Funded debt on the month-end balance sheet: the figure the leverage test "
                 "is measured on.", [fd_ref], strong=True)
    # Capital leases the balance sheet carries outside funded debt: a memo row with no
    # multiple, since no leverage test here counts them.
    lease_total = _num((group or {}).get("lease_total"))
    if lease_total:
        rows.append({"id": "memo.capital_leases", "kind": "memo", "label": "Capital leases",
                     "detail": "Memo row: on the balance sheet, not in funded debt",
                     "ranking": None, "value": lease_total, "unit": "usd",
                     "calc": "Lease liabilities on the month-end balance sheet: funded debt "
                             "including leases less funded debt excluding them.",
                     "source_ref": [fd_ref] if fd_ref else [], "strong": False,
                     "multiple": None})
    if total is None:
        absent.append({
            "kind": "funded_debt_absent", "section": "deal_capstructure",
            "what": "Total funded debt",
            "reason": "this month's review did not produce a funded-debt total for the borrower."})

    equity, equity_ref = None, None
    equity_line = (cfg.get("analysis_lines") or {}).get("total_equity")
    if model is not None and equity_line:
        equity = to_usd(_num(model.get_line(equity_line, month=period, sheet="Balance Sheet")))
        equity_ref = _model_ref(model, model.provenance(equity_line, sheet="Balance Sheet",
                                                       month=period))
    if equity is None:
        absent.append({
            "kind": "equity_absent", "section": "deal_capstructure",
            "what": "Equity at book",
            "reason": "the monthly balance sheet has no equity total under the name "
                      "this borrower's settings use for it."})
    rows.append({"id": "total_equity", "kind": "equity", "label": "Equity at book",
                 "detail": "Accounting value, not a market value", "ranking": "Residual",
                 "value": equity, "unit": "usd" if equity is not None else None,
                 "calc": "Book value from the month-end balance sheet, not a market figure.",
                 "source_ref": [equity_ref] if equity_ref else [], "strong": False})
    # The card's words, read from the deal record. The short name is the
    # instrument's first clause; the rate line, the security package's parts and
    # the sponsor's equity at closing are optional fields setup writes. Where they
    # are absent the card falls back to the record's full sentences, or leaves the
    # line out.
    package = fac.get("security_package") if isinstance(fac.get("security_package"), dict) else None
    sponsor = static.get("sponsor_equity_at_close")
    sponsor = sponsor if isinstance(sponsor, dict) and _num(sponsor.get("amount_usd")) else None
    rows[0]["short_label"] = (str(fac.get("instrument") or "").split(",")[0].strip()
                              or rows[0]["label"])
    rows[0]["rate_line"] = flatten_value(fac.get("rate_line"))
    rows[0]["maturity"] = str(fac.get("maturity_date") or "")[:10] or None
    # The documents the card's figures come from, in the order the sources line names
    # them: the balance sheet (funded debt or equity), the debt-service schedule when a
    # balance comes from it, then the deal record the words come from.
    used = [r for row in rows for r in (row.get("source_ref") or []) if isinstance(r, dict)]
    sources = []
    sheet_ref = fd_ref if fd_ref in used else (equity_ref if equity is not None else None)
    if sheet_ref:
        sources.append({"kind": "balance_sheet", "ref": sheet_ref})
    if sched_ref and sched_ref[0] in used:
        sources.append({"kind": "schedule", "ref": sched_ref[0]})
    if dc_ref:
        sources.append({"kind": "deal_record", "ref": dc_ref})
    return {"rows": rows, "funded_debt": group, "ltm_ebitda": ebitda, "sources": sources,
            "security": flatten_value(fac.get("security")),
            "security_package": package, "sponsor": sponsor}


def capstructure_figures(cap):
    """Every capital-structure amount the memo prints, declared as a figure.

    The table's own rows are already in dollars, so each is published with the
    document or model row it was read from -- a number the gate cannot check is a
    number nobody checks.
    """
    figs = []
    for row in (cap.get("rows") or []):
        if row.get("value") is None or row.get("unit") != "usd":
            continue
        ref = row.get("source_ref")
        figs.append({
            "id": f"capstructure.{_slug(row.get('id'))}",
            "section": "deal_capstructure",
            "label": row.get("label"), "value": row["value"], "unit": "usd",
            "scaled_by": 1.0,
            "calc": row.get("calc") or row.get("label"),
            "source_ref": [ref] if isinstance(ref, dict) else (ref or []),
            "hops": [],
        })
        if row.get("multiple") is not None:
            figs.append({
                "id": f"capstructure.{_slug(row.get('id'))}.multiple",
                "section": "deal_capstructure",
                "label": f"{row.get('label')} / EBITDA", "value": row["multiple"],
                "unit": "x", "scaled_by": 1.0, "calc": row.get("multiple_calc"),
                "steps": row.get("multiple_steps") or [],
                "source_ref": list(row.get("multiple_ref") or []), "hops": []})
    return figs


def security_figures(sec):
    """The security summary's two stated amounts and the cost basis behind them."""
    figs = []
    columns = sec.get("columns") or []
    for row in (sec.get("rows") or []):
        if row.get("kind") != "total":
            continue
        for i, c in enumerate(row.get("cells") or []):
            if c.get("value") is None or i == 0:
                continue
            label = columns[i] if i < len(columns) else f"column {i}"
            figs.append({
                "id": f"security.{_slug(label)}",
                "section": "deal_security",
                "label": label, "value": c["value"], "unit": c.get("unit"),
                "scaled_by": 1.0,
                "calc": (f"{label} for the whole holding, as the executed loan "
                         "documents state it — par is the amount advanced and cost "
                         "is par net of the discount at which it was bought."),
                "source_ref": ([c["source_ref"]] if isinstance(c.get("source_ref"), dict)
                               else (c.get("source_ref") or [])),
                "hops": [],
            })
    return figs


def _store_of(path):
    logical = recorded_path(path)
    return logical.split(":", 1)[0] if logical else None


def _in_store(path):
    logical = recorded_path(path)
    return logical.split(":", 1)[1] if logical else None


# ------------------------------------------------------------ the Covenants tab
# The three words the Result column is allowed to carry. Fixed, because the word
# is the reader's summary of the row and two rows in the same state must read
# identically.
RESULT_WORDS = {"pass": "PASS", "at_risk": "PASS (at-risk)",
                "breach": "NOT PASSED"}

# How bad each state is, for ordering the grid: what is broken leads, what is
# close to broken follows, what is fine sits at the bottom.
STATE_RANK = {"breach": 0, "at_risk": 1, "pass": 2}


def _threshold_words(primitive, value, unit):
    """A covenant's test as the grid prints it: "≥ $750,000", "≤ 3.50x"."""
    if value is None:
        return None
    op = "≤" if primitive == "max_ratio" else "≥"
    if unit == "usd":
        return f"{op} ${value:,.0f}"
    return f"{op} {value:,.2f}x"


def _metric_words(cov):
    """What a covenant measures, in the agreement's own nouns.

    The spec names each side of a ratio by the definition it shares with every
    module, and the definition names are written for a reader ("Total Senior
    Debt", "Adjusted EBITDA"), so the underscores come out and nothing else does.
    """
    def side(d):
        ref = (d or {}).get("ref") if isinstance(d, dict) else d
        return str(ref or "").replace("_", " ").strip() or None

    num, den = side(cov.get("numerator")), side(cov.get("denominator"))
    if num and den:
        return f"{num} ÷ {den}"
    return side(cov.get("metric")) or num or den


def amendment_name(entry, index):
    """One amendment the way the memo names it: "<title>, <date>". An entry with
    no title takes its file name, then "Amendment N"; a plain string stands as
    written. The summary and the changes stay out of a name."""
    if not isinstance(entry, dict):
        return flatten_value(entry) or f"Amendment {index + 1}"
    title = flatten_value(first_value(entry, "title", "name", "instrument")) \
        or flatten_value(entry.get("file_name")) \
        or f"Amendment {entry.get('amendment_number') or index + 1}"
    when = amendment_date(entry)
    return f"{title}, {_day_words(when)}" if when else title


# The roles of a document-set chain row that change the agreement; the base and the
# restated agreement are `credit_agreement_path`.
AMENDMENT_ROLES = ("amendment", "waiver_consent")


def _leaf_name(path):
    return os.path.basename(str(path or "").replace("\\", "/")).lower()


def amendment_date(entry):
    """The day an amendment took effect, as the covenant spec records it: `date`, else
    `effective`, else `issued`; None for an entry that states none."""
    if not isinstance(entry, dict):
        return None
    return flatten_value(first_value(entry, "date", "effective", "issued"))


def amendment_documents(cfg, spec):
    """Every amendment the memo names, in the spec's order, each with the document
    it is on file as: {"name", "dated", "path"}, `path` None where no file is on file.

    The files come off the document set's `loan_document_chain` (the rows that
    amend the agreement), and off `credit_agreement_amendment_paths` where a config
    carries it. An `amendments_reflected` entry joins its file by file name. A chain
    file the spec has no entry for is listed after them, named by its own row.
    """
    paths = cfg.get("paths") or {}
    chain = (_maybe_json(paths.get("document_set_path")) or {}) if isinstance(
        paths.get("document_set_path"), str) else {}
    folder = str(chain.get("deal_folder") or "").rstrip("/")
    files = []
    for row in chain.get("loan_document_chain") or []:
        if isinstance(row, dict) and row.get("role") in AMENDMENT_ROLES \
                and row.get("file_name"):
            rel = str(row.get("path_in_deal_folder") or row["file_name"])
            files.append({"src": row, "leaf": _leaf_name(row["file_name"]),
                          "path": rel if ml.parse_store_path(rel)
                          else (f"{folder}/{rel}" if folder else None)})
    for p in paths.get("credit_agreement_amendment_paths") or []:
        known = next((f for f in files if f["leaf"] == _leaf_name(p)), None)
        if known:
            known["path"] = p
        else:
            files.append({"src": None, "leaf": _leaf_name(p), "path": p})
    out = []
    for i, entry in enumerate(e for e in ((spec or {}).get("amendments_reflected") or [])
                              if e):
        leaf = _leaf_name(entry.get("file_name")) if isinstance(entry, dict) else ""
        hit = next((f for f in files if leaf and f["leaf"] == leaf and not f.get("used")),
                   None)
        if hit:
            hit["used"] = True
        row = hit["src"] if hit else None
        out.append({"name": amendment_name(entry, i),
                    "dated": amendment_date(entry),
                    "path": hit["path"] if hit else None,
                    "page": amendment_page(entry),
                    "number": amendment_number(entry, row),
                    "role": (row or {}).get("role"),
                    "entry": entry if isinstance(entry, dict) else None})
    for f in files:
        if not f.get("used"):
            row = f["src"]
            out.append({"name": amendment_name(row, len(out)) if row else None,
                        "dated": (row or {}).get("date"), "path": f["path"], "page": None,
                        "number": amendment_number(row),
                        "role": (row or {}).get("role"), "entry": None})
    return out


ORDINAL_WORDS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh",
                 "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth",
                 "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth",
                 "nineteenth", "twentieth")
_AMENDMENT_NUMBER_RE = re.compile(
    r"\b(" + "|".join(ORDINAL_WORDS) + r")\s+amendment\b"
    r"|\bamendment\s+(?:no\.?\s*|number\s+|#\s*)?(\d{1,2})\b", re.IGNORECASE)
_WAIVER_RE = re.compile(r"\b(waiver|consent)\b", re.IGNORECASE)


def amendment_number(*entries):
    """The number an amendment gives itself: the record's `amendment_number`, else
    "Fifth Amendment" or "Amendment No. 5" in its title or file name; None for a
    document that carries none, such as a waiver. A record's `amendment_number:
    null` says it carries none: the title is read only when no record holds the key.
    A title that names a waiver before the amendment ("Consent to Fifth Amendment")
    carries none."""
    entries = [e for e in entries if isinstance(e, dict)]
    for e in entries:
        n = e.get("amendment_number")
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            return n
    if any("amendment_number" in e and e["amendment_number"] is None for e in entries):
        return None
    for e in entries:
        for text in (e.get("title"), e.get("name"), e.get("instrument"), e.get("file_name")):
            text = flatten_value(text) or ""
            m = _AMENDMENT_NUMBER_RE.search(text)
            w = _WAIVER_RE.search(text)
            if m and w and w.start() < m.start():
                return None
            if m:
                return (ORDINAL_WORDS.index(m.group(1).lower()) + 1) if m.group(1) \
                    else int(m.group(2))
    return None


def trend_amendments(cfg, spec, stores):
    """Every amendment as the trend chart cites it: its name, date, page, number,
    role, file, and what it changed."""
    out = []
    docs = amendment_documents(cfg, spec)
    # each name's date as the chart prints a day: "Fifth Amendment ..., Jun 30 2025"
    names = [day_dates(doc["name"]) or f"Amendment {i + 1}" for i, doc in enumerate(docs)]
    # the terms tables read the chain oldest first: a term no document changed carries
    # the value in force from the one before or after it
    order = sorted(range(len(docs)), key=lambda i: str(docs[i]["dated"] or ""))
    chain = amendment_terms_chain([docs[i]["entry"] for i in order], spec, [names[i] for i in order])
    terms = {i: chain[n] for n, i in enumerate(order)}
    for i, doc in enumerate(docs):
        ref = doc_ref(doc["path"], stores, name=doc["name"])
        if ref is not None and doc["page"]:
            ref["page"] = doc["page"]
        entry = doc["entry"]
        out.append({"name": names[i], "dated": doc["dated"],
                    "page": doc["page"], "number": doc["number"], "role": doc["role"],
                    "changes": amendment_changes(entry, spec) if entry else None,
                    # A spec entry that records its effect only in words gives no term
                    # its before and after, so its box prints the words and no table.
                    "terms": terms[i] if (entry or {}).get("changed") else None,
                    "administrative_only": bool((entry or {}).get("administrative_only")),
                    "source_ref": ref})
    return out


def amendment_changes(entry, spec):
    """What one amendment changed, as the chart's tooltip lists it: each change's
    covenant or definition by name, the term before and after, and the section and
    page it was read from. [] for an amendment that changed nothing we test."""
    names = {c.get("id"): c.get("name") for c in (spec or {}).get("covenants") or []
             if isinstance(c, dict) and c.get("id")}
    out = []
    said = flatten_value(first_value(entry, "summary", "effect"))
    if not entry.get("changed") and said:
        # An entry that records its effect in words, with no change list: one line, in
        # the spec's own words, with the section and page it cites.
        ref = entry.get("agreement_ref") if isinstance(entry.get("agreement_ref"), dict) else {}
        page = ref.get("page")
        return [{"what": "What it changed", "from": None, "to": day_dates(said),
                 "section": flatten_value(ref.get("section")),
                 "page": page if isinstance(page, int) and not isinstance(page, bool)
                 and page > 0 else None}]
    for ch in entry.get("changed") or []:
        if not isinstance(ch, dict):
            continue
        target = flatten_value(ch.get("target")) or ""
        what = names.get(target) or ("All covenants" if target == "all" else
                                     target.replace("_", " ").strip().capitalize())
        ref = ch.get("agreement_ref") if isinstance(ch.get("agreement_ref"), dict) else {}
        page = ref.get("page")
        out.append({"what": what or str(ch.get("what") or "Term").replace("_", " ").capitalize(),
                    "from": day_dates(flatten_value(ch.get("from"))),
                    "to": day_dates(flatten_value(ch.get("to"))),
                    "section": flatten_value(ref.get("section")),
                    "page": page if isinstance(page, int) and not isinstance(page, bool)
                    and page > 0 else None})
    return out


def amendment_page(entry):
    """The page of the amendment's first recorded change, else of its own
    `agreement_ref`, or None."""
    if not isinstance(entry, dict):
        return None
    own = entry.get("agreement_ref") if isinstance(entry.get("agreement_ref"), dict) else {}
    if not entry.get("changed") and isinstance(own.get("page"), int) and own["page"] > 0:
        return own["page"]
    for change in entry.get("changed") or []:
        page = ((change or {}).get("agreement_ref") or {}).get("page") \
            if isinstance(change, dict) else None
        if isinstance(page, int) and not isinstance(page, bool) and page > 0:
            return page
    return None


def covenant_preamble(env, spec, cfg, certified, stores, absent):
    """What governs the covenants: the agreement, its amendments, the rule that
    combines the tests, and who signed this month's certificate.

    Every one of these is something the reader can open, so each carries the
    document rather than a description of it. A certificate whose signer and date
    were not captured is said out loud: an unsigned or unattributed certification
    is a finding on the credit, not a blank in a memo.
    """
    paths = cfg.get("paths") or {}
    agreement_ref = doc_ref(paths.get("credit_agreement_path"), stores)
    amendments = []
    for i, path in enumerate(paths.get("credit_agreement_amendment_paths") or []):
        d = doc_ref(path, stores)
        if d:
            amendments.append({"id": f"amendment-{i + 1}", **d})
    for i, entry in enumerate((spec or {}).get("amendments_reflected") or []):
        text = flatten_value(entry)
        if not text:
            continue
        if i < len(amendments):
            amendment = amendments[i]
        else:
            amendment = {"id": f"amendment-{i + 1}", "name": text, "text": text,
                         "dated": None, "store": None, "path_in_store": None,
                         "url": None}
            amendments.append(amendment)
        amendment["text"] = text
        if isinstance(entry, dict):
            label = flatten_value(first_value(entry, "name", "instrument"))
            dated = flatten_value(first_value(entry, "date", "effective", "issued"))
            if label:
                amendment["label"] = label
            if dated:
                amendment["dated"] = dated
            amendment["text"] = flatten_value(first_value(entry, "effect", "summary")) or text
    covs = [c for c in ((spec or {}).get("covenants") or [])
            if isinstance(c, dict) and c.get("primitive")]
    labels = either_or_labels(env, spec)
    grouped = sorted({str(c.get("either_or_group")) for c in covs
                      if c.get("either_or_group")})
    if grouped:
        rule = ("The agreement tests these as alternatives: under "
                + " and ".join(labels.get(g) or g for g in grouped)
                + " only one leg has to be met, so the governing verdict for the "
                  "month is the group's, not a single leg's.")
    else:
        rule = ("Every financial covenant below has to be met in the same month; "
                "the agreement offers no alternative between them.")
    cert = {"signer": flatten_value(first_value(certified or {}, "signer", "signed_by",
                                               "certificate_signer")),
            "signed_date": flatten_value(first_value(certified or {}, "signed_date",
                                                    "certificate_date", "dated")),
            "source_ref": None}
    cert_name = (certified or {}).get("source") or env.get("certified_source")
    if cert_name:
        cert["source_ref"] = {"name": str(cert_name), "store": None,
                              "path_in_store": None, "url": None}
    if not cert_name:
        absent.append({
            "kind": "certificate_absent", "section": "covenant_detail",
            "what": "Compliance certificate",
            "reason": "no compliance certificate for this month has been read, so the "
                      "borrower's own certified figures are not shown beside ours."})
    elif not cert["signer"] or not cert["signed_date"]:
        absent.append({
            "kind": "certificate_signature_absent", "section": "covenant_detail",
            "what": "Certificate signer and date",
            "reason": f"who signed {os.path.basename(str(cert_name).replace(chr(92), '/'))} "
                      "and on what date was not captured when "
                      "its figures were read, so the memo names the certificate "
                      "without naming its signatory."})
    return {"agreement": {"text": flatten_value((spec or {}).get("agreement")),
                          "dated": (spec or {}).get("as_of_agreement_date"),
                          "source_ref": agreement_ref},
            "amendments": amendments,
            "rule_plain": rule,
            "either_or": bool(grouped),
            "certificate": cert}


def covenant_grid(env, spec, cfg, period, stores, absent):
    """One row per FINANCIAL covenant at this month's test date.

    A covenant that is measured against a figure earns a row; a reporting or
    affirmative obligation does not -- it appears in the memo only when broken,
    and then as a follow-up. Both sides are stated: what the borrower certified
    and what our own model reads, each with its own verdict and headroom, so a
    disagreement between them is visible rather than resolved silently. The Result
    word takes the WORSE of the two -- a breach on either side is not a clean pass.
    """
    by_id = {str(c.get("id")): c for c in ((spec or {}).get("covenants") or [])
             if isinstance(c, dict)}
    labels = either_or_labels(env, spec)
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    current_end = ml.month_end_iso(_period_label(period)) if period else None
    agreement_ref = doc_ref((cfg.get("paths") or {}).get("credit_agreement_path"),
                            stores)
    grid = []
    for r in presented_results(env):
        if not isinstance(r, dict) or str(r.get("test_date") or "") != current_end:
            continue
        cov = by_id.get(str(r.get("id"))) or {}
        primitive = r.get("primitive") or cov.get("primitive")
        if not primitive or is_analytical(r):
            continue
        unit = "ratio" if primitive in ("max_ratio", "min_coverage") else "usd"
        mul = scale if unit == "usd" else 1.0

        def money(v, _mul=mul):
            n = _num(v)
            return None if n is None else n * _mul

        m_status = str(r.get("status") or "").lower()
        c_status = str(r.get("cert_status") or "").lower()
        worst = min([s for s in (m_status, c_status) if s in STATE_RANK],
                    key=lambda s: STATE_RANK[s], default=None)
        threshold_ref = None
        if agreement_ref:
            threshold_ref = dict(agreement_ref)
            for k in ("section", "page", "quote"):
                v = (cov.get("agreement_ref") or {}).get(k) \
                    if isinstance(cov.get("agreement_ref"), dict) else None
                if v is not None:
                    threshold_ref[k] = v
        stem = f"covenant.{_slug(r.get('id'))}.{_slug(current_end)}"
        grid.append({
            "id": str(r.get("id")),
            "name": r.get("name") or cov.get("name") or str(r.get("id")),
            "sub_label": (labels.get(str(r.get("either_or_group")))
                          or _metric_words(cov)),
            "test": _threshold_words(primitive, money(r.get("required")), unit),
            "threshold_ref": threshold_ref,
            "certified": {"value": money(r.get("cert_value")), "unit": unit,
                          "status": r.get("cert_status"),
                          "headroom": {"abs": money(r.get("cert_headroom_abs")),
                                       "pct": _num(r.get("cert_headroom_pct"))}},
            "model": {"value": money(r.get("actual")), "unit": unit,
                      "status": r.get("status"),
                      "headroom": {"abs": money(r.get("headroom_abs")),
                                   "pct": _num(r.get("headroom_pct"))},
                      "figure_id": f"{stem}.actual"},
            "result_word": "UNRESOLVED" if m_status == "unresolved" else RESULT_WORDS.get(worst),
            "reconciliation_reason": r.get("reconciliation_reason"),
        })
        if r.get("cert_value") is None:
            absent.append({
                "kind": "certified_figure_absent", "section": "covenant_detail",
                "what": f"{r.get('name') or r.get('id')} — the borrower's certified figure",
                "reason": "this month's compliance certificate carries no figure for "
                          "this covenant, so only our own reading of it is shown."})
    grid.sort(key=lambda g: (STATE_RANK.get(
        str((g.get("model") or {}).get("status") or "").lower(), 3),
        STATE_RANK.get(str((g.get("certified") or {}).get("status") or "").lower(), 3),
        str(g.get("name") or "")))
    return grid


def covenant_far_out(env, spec, period, cfg, stores, absent):
    """The covenants whose first test is more than a year away.

    Page-one space belongs to what can move inside the year, so a covenant first
    measured next year gets no chip and no grid row -- one line here instead,
    naming when it first bites and at what level. A covenant already being tested
    is never far out, whatever its schedule says.
    """
    current_end = ml.month_end_iso(_period_label(period)) if period else None
    if not current_end:
        return []
    horizon = _iso_plus_months(current_end, 12)
    tested = {str(r.get("id")) for r in (env.get("results") or [])
              if isinstance(r, dict) and str(r.get("test_date") or "") <= current_end
              and r.get("actual") is not None}
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    agreement_ref = doc_ref((cfg.get("paths") or {}).get("credit_agreement_path"),
                            stores)
    out = []
    for cov in ((spec or {}).get("covenants") or []):
        if not isinstance(cov, dict) or not cov.get("primitive"):
            continue
        cid = str(cov.get("id"))
        if cid in tested or is_analytical(cov):
            continue
        first = _leading_iso_date(cov.get("first_test_date"))
        # A future test date the run itself already knows about beats the spec's
        # own words -- the schedule is what the engine measured against. It has to be
        # THIS covenant's date: read across all of them, the soonest next test of any
        # covenant became every candidate's first test, pulled each one inside the
        # year, and dropped the whole block -- so a covenant that cannot be tested
        # for years went unmentioned.
        future = sorted(str(r.get("test_date")) for r in (env.get("results") or [])
                        if isinstance(r, dict) and str(r.get("id")) == cid
                        and str(r.get("test_date") or "") > current_end)
        if future:
            first = min([d for d in (first, future[0]) if d] or [None])
        if not first or first <= horizon:
            continue
        primitive = cov.get("primitive")
        unit = "ratio" if primitive in ("max_ratio", "min_coverage") else "usd"
        level = _num(cov.get("threshold"))
        if level is None:
            sched = [s for s in (cov.get("threshold_schedule") or [])
                     if isinstance(s, dict)]
            first_step = min(sched, key=lambda s: str(s.get("effective") or "")) \
                if sched else None
            level = _num((first_step or {}).get("value"))
        ref = None
        if agreement_ref:
            ref = dict(agreement_ref)
            for k in ("section", "page", "quote"):
                v = (cov.get("agreement_ref") or {}).get(k) \
                    if isinstance(cov.get("agreement_ref"), dict) else None
                if v is not None:
                    ref[k] = v
        out.append({
            "id": cid, "name": cov.get("name") or cid,
            "first_test_date": first,
            "threshold": _threshold_words(
                primitive, (None if level is None
                            else level * (scale if unit == "usd" else 1.0)), unit),
            "threshold_ref": ref})
        absent.append({
            "kind": "covenant_not_yet_tested", "section": "covenant_detail",
            "what": cov.get("name") or cid,
            "reason": f"this covenant is first measured on {first}, more than a year "
                      "after the month being reported, so it carries no verdict yet."})
    return sorted(out, key=lambda x: (x.get("first_test_date") or "",
                                      x.get("name") or ""))


def covenant_stress_inputs(env, spec, period, stores, cfg, absent):
    """The traced facts a forward read rests on.

    Three of them, and no scenario: where the agreement's own schedule goes next,
    how much room the binding covenant has today, and what size of move lands each
    test exactly on its threshold. The forward narrative is the analyst's; these
    are the arithmetic it has to agree with.
    """
    current_end = ml.month_end_iso(_period_label(period)) if period else None
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    by_id = {str(c.get("id")): c for c in ((spec or {}).get("covenants") or [])
             if isinstance(c, dict)}
    agreement_ref = doc_ref((cfg.get("paths") or {}).get("credit_agreement_path"),
                            stores)
    steps = []
    for cid in sorted(by_id):
        cov = by_id[cid]
        sched = [s for s in (cov.get("threshold_schedule") or [])
                 if isinstance(s, dict) and s.get("effective")]
        if not sched:
            continue
        sched.sort(key=lambda s: str(s.get("effective")))
        # The step in force now, and every step after it: a reader needs the level
        # being tested today to make sense of the ones that follow.
        live = [s for s in sched if str(s["effective"]) <= (current_end or "")]
        keep = ([live[-1]] if live else []) + \
               [s for s in sched if str(s["effective"]) > (current_end or "")]
        primitive = cov.get("primitive")
        unit = "ratio" if primitive in ("max_ratio", "min_coverage") else "usd"
        for s in keep:
            v = _num(s.get("value"))
            steps.append({
                # Which covenant steps, as well as when: two covenants on
                # schedules would otherwise produce one unreadable list.
                "covenant": cid,
                "test_date": str(s["effective"]),
                "required": (None if v is None
                             else v * (scale if unit == "usd" else 1.0)),
                "unit": unit,
                "source_ref": agreement_ref})
    if not steps:
        absent.append({
            "kind": "schedule_absent", "section": "covenant_detail",
            "what": "Covenant step-downs",
            "reason": "no covenant in this agreement tightens on a schedule, so there "
                      "are no future step levels to read forward against."})

    current = [r for r in (env.get("results") or [])
               if isinstance(r, dict) and str(r.get("test_date") or "") == current_end
               and r.get("actual") is not None and r.get("primitive")
               and not is_analytical(r)]
    headroom_now = None
    binding = [r for r in current if _num(r.get("headroom_pct")) is not None]
    if binding:
        tight = min(binding, key=lambda r: (_num(r.get("headroom_pct")),
                                            str(r.get("id"))))
        # Which covenant this is comes from the figure it points at, so it is
        # named once rather than twice.
        headroom_now = {
            "value": _num(tight.get("headroom_pct")),
            "unit": "%",
            "figure_id": (f"covenant.{_slug(tight.get('id'))}."
                          f"{_slug(current_end)}.headroom_pct")}

    breakevens = []
    for r in sorted(current, key=lambda r: str(r.get("id"))):
        cid = str(r.get("id"))
        primitive, name = r.get("primitive"), r.get("name") or cid
        actual, required = _num(r.get("actual")), _num(r.get("required"))
        if actual is None or required is None:
            continue
        unit = "ratio" if primitive in ("max_ratio", "min_coverage") else "usd"
        ref = r.get("source_ref") or []
        if primitive == "min_level":
            breakevens.append({
                "id": f"{cid}.floor", "label": f"{name} — the level it breaches below",
                "value": required * scale, "unit": "usd",
                "calc": (f"The agreement's floor. It stands at "
                         f"${actual * scale:,.0f} today, "
                         f"${(actual - required) * scale:,.0f} above the floor."),
                "source_ref": ref})
        elif primitive == "max_ratio" and actual:
            move = 1.0 - actual / required if required else None
            breakevens.append({
                "id": f"{cid}.earnings_cushion",
                "label": f"{name} — fall in earnings that reaches the limit",
                "value": move, "unit": "%",
                "calc": (f"The test reads {actual:,.2f}x against a limit of "
                         f"{required:,.2f}x, so the earnings it is measured on can "
                         f"fall {abs(move):.1%} before the ratio reaches the limit."
                         if move is not None and move >= 0 else
                         f"The test already reads {actual:,.2f}x against a limit of "
                         f"{required:,.2f}x; earnings have to rise "
                         f"{abs(move):.1%} to bring it back to the limit."),
                "source_ref": ref})
        elif primitive == "min_coverage" and actual:
            move = required / actual - 1.0
            breakevens.append({
                "id": f"{cid}.coverage_gap",
                "label": f"{name} — move needed to reach the test",
                "value": move, "unit": "%",
                "calc": (f"The test reads {actual:,.2f}x against a minimum of "
                         f"{required:,.2f}x, so the earnings it is measured on have "
                         f"to rise {move:.1%} to reach it." if move >= 0 else
                         f"The test reads {actual:,.2f}x against a minimum of "
                         f"{required:,.2f}x, so it can fall {abs(move):.1%} before "
                         f"reaching the minimum."),
                "source_ref": ref})
    return {"schedule_steps": steps, "headroom_now": headroom_now,
            "breakevens": breakevens}


# --------------------------------------------------- the two module-gated blocks
# The ARR bridge's legs, in the order a bridge is read: where the base started,
# what was added, what came off, where it ended.
ARR_LEGS = [
    ("opening", "Opening recurring revenue"),
    ("new", "New customers"),
    ("expansion", "Expansion on existing customers"),
    ("contraction", "Contraction on existing customers"),
    ("churn", "Churn"),
    ("acquired", "Acquired"),
    ("adjustments", "Adjustments"),
    ("closing", "Closing recurring revenue"),
]

# Ageing buckets in the order every export states them. A bucket a borrower's own
# export names differently follows, sorted, so nothing is dropped.
BUCKET_ORDER = ["current", "1-30", "31-60", "61-90", ">90"]


def revenue_quality_block(env):
    """The recurring-revenue bridge and retention, when the module ran.

    Both come from the module's own archived record: the bridge legs read straight
    off the borrower's retention workbook, and gross and net retention as the
    module computed them from those legs. Nothing is recomputed here -- a second
    retention figure is a third number nobody can check.
    """
    sections = {str(r.get("section")): r for r in (env.get("results") or [])
                if isinstance(r, dict)}
    bridge = sections.get("arr_bridge") or {}
    ret = sections.get("retention") or {}
    if not bridge.get("available") and not ret.get("available"):
        return None
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    waterfall = []
    for key, label in ARR_LEGS:
        v = _num(bridge.get(key))
        if v is None:
            continue
        waterfall.append({"id": key, "label": label, "value": v * scale,
                          "unit": "usd",
                          "source_ref": bridge.get("source_ref") or []})
    return {
        "waterfall": waterfall,
        "retention": {"gross": _num(ret.get("grr_pct")),
                      "net": _num(ret.get("nrr_pct")),
                      "basis": bridge.get("basis") or ret.get("basis")},
    }


def aging_block(env):
    """Receivables and payables by age, when the module ran.

    The buckets and the totals are the borrower's own export as the module read
    it; the share each bucket is of its total comes with them. Money is stated in
    dollars.
    """
    scale = float(((env.get("reporting_unit") or {}).get("scale")) or 1.0)
    out, dates, refs = {}, {}, []
    for r in (env.get("results") or []):
        if not isinstance(r, dict):
            continue
        side = str(r.get("side") or "").lower()
        latest = r.get("latest") if isinstance(r.get("latest"), dict) else None
        if side not in ("ar", "ap") or not latest:
            continue
        dist = latest.get("bucket_distribution") or {}
        names = [b for b in BUCKET_ORDER if b in dist] + \
                sorted(b for b in dist if b not in BUCKET_ORDER)
        buckets = []
        for b in names:
            entry = dist.get(b) or {}
            amt = _num(entry.get("amount"))
            buckets.append({"label": b,
                            "value": None if amt is None else amt * scale,
                            "pct": _num(entry.get("pct_of_total"))})
        total = _num(latest.get("total"))
        side_refs = latest.get("source_ref") or []
        out[side] = {"buckets": buckets,
                     "total": None if total is None else total * scale,
                     "source_refs": side_refs,
                     "calc": latest.get("calc")}
        if latest.get("as_of"):
            dates[side] = str(latest["as_of"]).strip()
        refs.extend(side_refs)
    if not out:
        return None
    out.setdefault("ar", {"buckets": [], "total": None})
    out.setdefault("ap", {"buckets": [], "total": None})
    # The two sides do not always stand at the same date: a month the borrower
    # sent a payables export but not a receivables one leaves the receivables a
    # month behind. One date over both would put the wrong date on one of them,
    # so where they differ the block says both.
    seen = sorted(set(dates.values()))
    if len(seen) > 1:
        out["as_of"] = "; ".join(f"{side.upper()} {dates[side]}"
                                 for side in ("ar", "ap") if side in dates)
    else:
        out["as_of"] = seen[0] if seen else None
    out["source_refs"] = refs
    return out


# ---------------------------------------------------------- the Files & audit tab
# The registry's groups, in the order the tab prints them.
FILE_GROUPS = ["loan_documentation", "underwriting", "monthly_reporting", "budget",
               "borrower_submissions", "working_analysis"]


def _first_sentence(text):
    """The first sentence of a note, for a table cell that has one line to give.

    A pinned-budget note carries which tab, which columns, who pinned it and what
    it was checked against -- all of it worth keeping, none of it worth a column
    forty lines tall. The cell says what the document covers; the row's own words
    carry the rest.
    """
    s = str(text or "").strip()
    if not s:
        return None
    cut = re.search(r"\.\s", s)
    return (s[:cut.start() + 1] if cut else s)


def _after_first_sentence(text):
    """Whatever the note says after its first sentence, or nothing."""
    s = str(text or "").strip()
    first = _first_sentence(s)
    rest = s[len(first):].strip() if first else ""
    return rest or None


_PERIOD_IN_PATH = re.compile(r"(?<!\d)(20\d{2})[-_/](0[1-9]|1[0-2])(?!\d)")
_SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def _period_in_path(rel):
    """A YYYY-MM the path itself states (an Archive/2025-07 folder, a 2026/06
    folder), or None. The month a document covers is what the registry prints
    beside it, and the borrower's own folder names are the only record of it."""
    s = str(rel or "").replace("\\", "/")
    m = _PERIOD_IN_PATH.search(s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = re.search(r"(?<!\d)(20\d{2})/(0[1-9]|1[0-2])(?!\d)", s)
    return f"{m.group(1)}-{m.group(2)}" if m else None


def _walk_borrower_files(folders):
    """Every regular file under the given store folders, as (logical path, dated)
    pairs in sorted order. Hidden files and desktop litter are skipped; a folder
    that is not connected or does not exist contributes nothing rather than an
    error, because the registry is a listing and not a gate."""
    out, seen = [], set()
    for folder in folders or []:
        if not folder:
            continue
        try:
            m = re.match(r"^(source|store):/*$", str(folder).strip())
            root = ml.store_root(m.group(1)) if m else ml.resolve_path(folder)
        except (OSError, ValueError):
            continue
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                if fn.startswith(".") or fn in _SKIP_FILES or fn.startswith("~$"):
                    continue
                full = os.path.join(dirpath, fn)
                logical = ml.unresolve_path(full)
                if not logical or ":" not in str(logical) or logical in seen:
                    continue
                seen.add(logical)
                rel = os.path.relpath(full, root)
                out.append((logical, _period_in_path(rel)))
    return out


def _find_named_file(name, folders, period=None):
    """Resolve one recorded file only when all supplied period clues agree."""
    import calendar
    named = str(name).replace("\\", "/")
    explicit = named.startswith(("source:", "store:"))
    hits = [(logical, dated) for logical, dated in _walk_borrower_files(folders)
            if (str(logical).casefold() == named.casefold() if explicit else
                os.path.basename(str(logical).replace("\\", "/")).casefold() == named.casefold())]
    if not period:
        unique = list(dict.fromkeys(logical for logical, _ in hits))
        return unique[0] if len(unique) == 1 else None
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", str(period)):
        return None
    year, month = map(int, period.split("-"))
    quarter = (month - 1) // 3 + 1
    matches = []
    for logical, dated in hits:
        text = str(logical)
        months = set(re.findall(r"(?<!\d)(20\d{2})[-_/](0[1-9]|1[0-2])(?!\d)", text))
        for number in range(1, 13):
            word = calendar.month_name[number]
            for y in re.findall(r"(?<![A-Za-z])(?:" + word + "|" + word[:3]
                                + r")[ _-]+(20\d{2})(?!\d)", text, re.I):
                months.add((y, f"{number:02d}"))
        if dated:
            months.add(tuple(str(dated)[:7].split("-")))
        quarters = {(int(y), int(q)) for y, q in
                    re.findall(r"(20\d{2})[ _-]+Q([1-4])", text, re.I)}
        quarters.update((int(y), int(q)) for q, y in
                        re.findall(r"Q([1-4])[ _-]+(20\d{2})", text, re.I))
        if months and months != {(str(year), f"{month:02d}")}:
            continue
        if quarters and quarters != {(year, quarter)}:
            continue
        if months or quarters or explicit:
            matches.append(logical)
    matches = list(dict.fromkeys(matches))
    return matches[0] if len(matches) == 1 else None


def build_files_registry(cfg, archive, archive_dir, period, stores, absent, spec=None):
    """Every original document this memo rests on, grouped and linked.

    The registry answers one question -- where did this come from -- so it lists
    sources and repeats no figure. A document the memo relies on but cannot open
    is still listed, with where it sits said in words, because a row missing from
    the registry reads as a document the memo never used.
    """
    paths = cfg.get("paths") or {}
    docs = []

    def add(group, path, name=None, dated=None, covers=None, doc_id=None,
            words=None):
        d = doc_ref(path, stores, name=name, dated=dated)
        if d is None:
            return
        docs.append({"id": doc_id or f"{group}.{_slug(d['name'])}", "group": group,
                     "name": d["name"], "dated": dated or covers, "words": words,
                     "store": d["store"], "path_in_store": d["path_in_store"],
                     "url": d["url"], "linked": bool(d["url"])})

    # The agreement's own date is already settled elsewhere in this payload -- the
    # covenant spec records it, because every threshold cites it. A registry that
    # says "--" beside the document governing every covenant figure sends the
    # reader to open the file to learn something the run already knows.
    add("loan_documentation", paths.get("credit_agreement_path"),
        dated=(spec or {}).get("as_of_agreement_date"),
        doc_id="loan_documentation.credit_agreement")
    for i, p in enumerate(paths.get("credit_agreement_amendment_paths") or []):
        add("loan_documentation", p, doc_id=f"loan_documentation.amendment-{i + 1}")
    add("underwriting", paths.get("ic_uw_memo_path"),
        doc_id="underwriting.ic_uw_memo")
    for i, p in enumerate(paths.get("ic_uw_memo_supplemental_paths") or []):
        add("underwriting", p, doc_id=f"underwriting.supplemental-{i + 1}")

    # This period's reporting package, read off the map the model build wrote when
    # it filled each column -- through the SAME reader every figure trace uses, so
    # the registry lists exactly the files the figures hop to and nothing else.
    # One row per file, however many statements it fed.
    smap = None
    if paths.get("model_output_path"):
        try:
            smap = ml.model_source_map(ml.resolve_path(paths["model_output_path"]))
        except (OSError, ValueError):
            smap = None
    pkg = set()
    for sheet, _section, _flow in STATEMENT_SHEETS:
        for entry in ml.upstream_sources(smap, sheet, period):
            if isinstance(entry, dict) and entry.get("file"):
                pkg.add(str(entry["file"]))
    for p in sorted(pkg):
        add("monthly_reporting", p, dated=period,
            doc_id=f"monthly_reporting.{_slug(os.path.basename(_in_store(p) or str(p)))}")
    if not pkg:
        absent.append({
            "kind": "package_not_listed", "section": "files_registry",
            "what": "This month's reporting package",
            "reason": "the record of which file filled each month of the model does "
                      "not name one for this month, so the package is not listed."})
    cert_name = _certificate_name(archive)
    if cert_name:
        cert_path = _find_named_file(
            cert_name, [paths.get("compliance_certificate_folder"),
                        paths.get("reporting_packages_folder")], period)
        d = doc_ref(cert_path, stores, name=cert_name) if cert_path else None
        docs.append({
            "id": "monthly_reporting.compliance_certificate",
            "group": "monthly_reporting", "name": cert_name, "dated": period,
            "store": (d or {}).get("store"),
            "path_in_store": (d or {}).get("path_in_store"),
            "url": (d or {}).get("url"), "linked": bool((d or {}).get("url")),
            "unlocated_reason": None if d else "No unique period-consistent certificate located"})

    add("budget", paths.get("budget_path"),
        covers=_first_sentence(paths.get("budget_version_note")),
        words=_after_first_sentence(paths.get("budget_version_note")),
        doc_id="budget.plan")
    if not paths.get("budget_path"):
        absent.append({
            "kind": "budget_absent", "section": "files_registry",
            "what": "The year's plan",
            "reason": "no budget file is pinned in the configuration, so the registry "
                      "cannot link one. This does not establish that no budget exists."})

    # Every raw file the borrower submitted, so a reader can open any document
    # the memo rests on -- not only the one month's package the figures hop to.
    # The folders come from paths.borrower_document_folders when the setup
    # names them (a whole deal folder is a fine answer); otherwise the reporting
    # and certificate folders. Files another group already lists are skipped,
    # so each document has exactly one row.
    listed = {d.get("path_in_store") for d in docs if d.get("path_in_store")}
    folders = paths.get("borrower_document_folders")
    if not isinstance(folders, list):
        folders = [paths.get("reporting_packages_folder"),
                   paths.get("compliance_certificate_folder")]
    for logical, dated in _walk_borrower_files(folders):
        in_store = _in_store(logical)
        if not in_store or in_store in listed:
            continue
        listed.add(in_store)
        add("borrower_submissions", logical, dated=dated,
            doc_id="borrower_submissions." + logical)

    add("working_analysis", paths.get("model_output_path"),
        doc_id="working_analysis.model")
    for mod in sorted(archive):
        name = archive[mod]["name"]
        stored = ml.unresolve_path(os.path.join(archive_dir, name)) or name
        d = doc_ref(stored, stores, name=name)
        docs.append({"id": f"working_analysis.{_slug(mod)}", "group": "working_analysis",
                     "name": name, "dated": period,
                     "store": (d or {}).get("store"),
                     "path_in_store": (d or {}).get("path_in_store"),
                     "url": (d or {}).get("url"),
                     "linked": bool((d or {}).get("url"))})
    # `linked` says one thing only: whether this row can be opened. It is settled
    # here, from the URL, so no row can claim a link it does not have and the
    # registry cannot emit a dead one.
    for d in docs:
        d["linked"] = bool(d.get("url"))
    unlinked = [d["name"] for d in docs if not d["linked"]]
    if unlinked:
        absent.append({
            "kind": "document_not_linked", "section": "files_registry",
            "what": "Documents the registry cannot open",
            "reason": "the registry lists " + ", ".join(sorted(unlinked))
                      + " without a web address. Use the recorded relative location "
                        "where available; unresolved sources are identified separately."})
    order = {g: i for i, g in enumerate(FILE_GROUPS)}
    return sorted(docs, key=lambda d: (order.get(d["group"], len(FILE_GROUPS)),
                                       str(d["name"])))


def _sibling(model_path, name):
    """A file the model build leaves beside the workbook, in store form."""
    store, in_store = _store_of(model_path), _in_store(model_path)
    if store and in_store:
        base = in_store.replace("\\", "/").rsplit("/", 1)[0]
        return f"{store}:{base}/{name}"
    return os.path.join(os.path.dirname(str(model_path)), name)


def _certificate_name(archive):
    """The compliance certificate this month's covenant work read, by name."""
    entry = archive.get("covenant-compliance")
    env = (entry or {}).get("data") or {}
    return env.get("certified_source") or None


def budget_disclosure(cfg, budget_present, entry=None):
    """A missing comparison is not evidence that the borrower supplied no plan."""
    if budget_present:
        return None
    paths = cfg.get("paths") or {}
    declared = paths.get("budget_path")
    if declared:
        if entry and entry.get("skipped"):
            reason = "the budget-vs-actual module was skipped"
        elif "budget-vs-actual" not in cfg.get("modules", []):
            reason = "the budget-vs-actual module is not selected"
        else:
            reason = "no usable budget-vs-actual result is available"
        return ("plan.not-processed", "Plan comparison unavailable",
                f"The configuration names a budget at {declared}, but {reason}. "
                "The automatic Performance box has no against-plan figures; this "
                "does not mean no budget is on file or rule out company-prepared comparisons.")
    if entry is not None:
        return ("plan.unavailable", "Plan comparison unavailable",
                "The budget-vs-actual run has no usable figures for the automatic "
                "Performance box. No budget file is pinned in the configuration; "
                "this does not establish that no budget exists.")
    return ("plan.none-on-file", "No plan to compare against",
            "No budget is on file in this borrower's configuration, so the automatic "
            "Performance box compares earlier periods only, not plan.")


def build_data_quality(cfg, period, degrade, absent, stores, budget_present, budget_entry=None):
    """The notes the RUN itself knows, written for whoever reads the credit.

    Everything here is mechanical: which links could not be built, whether a plan
    was on file, which months the borrower restated, and which figures the model
    could not find. The judgment notes -- capitalization policy, an unreconciled
    delta, what a format cost us -- are the analyst's and arrive separately. Every
    note names what it affects and what to trust, in words a reader can act on;
    the engine's own phrasing is put through `plain_reason` first, because a
    sentence written for whoever wrote the engine teaches a fund analyst nothing
    and worries them.
    """
    notes, seen = [], set()

    def note(nid, lead, text):
        text = " ".join(str(text or "").split())
        # One note per thing to say. The same gap is reported by every figure it
        # touched, and a reader does not need the same sentence eleven times.
        if text and nid not in seen:
            seen.add(nid)
            notes.append({"id": nid, "lead": lead, "text": text})

    if not stores:
        note("links.no-shared-folders", "Files are named but do not open",
             "Every figure on this memo names the file it came from, and none of "
             "them opens: this borrower's documents sit in a folder the monitor has "
             "not been given. The figures are unaffected.")
    if "no_store" in degrade:
        note("links.file-not-in-a-known-folder", "Some files are named but do not open",
             "A few figures name a file that sits outside the folders this memo can "
             "reach, so those figures say where they came from without opening it. "
             "The figures themselves are unaffected.")
    if "no_url_base" in degrade:
        note("links.folder-has-no-address", "Some links could not be built",
             "For some files the monitor knows the folder but not its web address, so "
             "those figures name the file without a link rather than guess one. The "
             "monitor needs that folder's web address connected.")
    if "no_upstream" in degrade:
        note("links.stops-at-the-model", "Some figures trace to the model, not past it",
             "Some figures trace to the cell of the monitoring workbook they were read "
             "from but not on to the borrower's own monthly file for that month. The "
             "workbook cell is the furthest the trail goes for those figures.")
    disclosure = budget_disclosure(cfg, budget_present, budget_entry)
    if disclosure:
        note(*disclosure)

    for a in absent:
        kind = a.get("kind")
        if kind == "line_not_found":
            note(f"model.line-missing.{_slug(a.get('what'))}",
                 "A statement line was not found",
                 f"The monitoring workbook has no "
                 f"{re.sub(r'[(].*[)]$', '', str(a.get('what') or '')).replace('_', ' ').strip()} "
                 f"line, so any figure that needs it is left off rather than shown as zero.")
        elif kind == "unit_unstated":
            # The figure's own label ends with the field it was read from
            # ("EBITDA (as-reported) — actual"); the reader wants the metric.
            metric = str(a.get("what") or "").split(" — ")[0]
            note(f"figure.withheld.{_slug(metric)}",
                 "A figure was withheld",
                 f"{metric} is not shown: the record behind it does not say whether "
                 f"it is a money amount, and this borrower's statements are not kept "
                 f"in whole dollars, so stating it either way could be wrong by a "
                 f"factor of a thousand.")
        elif kind == "ambiguous_row":
            note("model.repeated-row-names", "Two lines share one name",
                 plain_reason(a.get("reason")))
        elif kind == "series_absent":
            note(f"chart.line-missing.{_slug(a.get('what'))}",
                 "A line is missing from the trend chart",
                 plain_reason(a.get("reason")))
        elif kind == "quarter_absent":
            note(f"chart.quarter-missing.{_slug(a.get('what'))}",
                 "A quarter total is missing from the trend chart",
                 plain_reason(a.get("reason")))
        elif kind == "column_absent" and a.get("id") == "performance.budget-ytd":
            note("plan.no-budget-ytd", "No Budget YTD column", a.get("reason"))
        elif kind == "document_not_linked":
            note("links.documents-cannot-be-opened",
                 "Some source documents are listed but do not open",
                 plain_reason(a.get("reason")) + " The documents themselves are "
                 "unchanged; only the link from this memo is missing.")

    for r in restatement_notes(cfg, stores):
        if r["id"] not in seen:
            seen.add(r["id"])
            notes.append(r)
    # Grouped the way the tab reads: what the memo could not link, what it had no
    # plan to compare against, what the model could not find, what was withheld,
    # then the months the borrower restated -- and alphabetical inside a group, so
    # two runs over the same archive list them in the same order.
    rank = {"links": 0, "plan": 1, "model": 2, "chart": 3, "figure": 4,
            "restated": 5}
    return sorted(notes, key=lambda n: (rank.get(n["id"].split(".")[0], 9),
                                        n["id"]))


def restatement_notes(cfg, stores):
    """One note per figure the borrower restated after first reporting it.

    A restated month is the reason two memos can quote different numbers for the
    same month, so each one is stated: which month, which line, what it was and
    what it became, and the file that carries the new figure.
    """
    model_path = (cfg.get("paths") or {}).get("model_output_path")
    if not model_path:
        return []
    entries = _maybe_json(_sibling(model_path, "restatements.json"))
    if not isinstance(entries, list):
        return []
    unit = ml.reporting_unit(cfg)
    out, seen = [], set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        old, new = _num(e.get("old")), _num(e.get("new"))
        line, month = e.get("line"), e.get("period")
        nid = f"restated.{_slug(month)}.{_slug(line)}.{_slug(old)}.{_slug(new)}"
        if nid in seen:
            continue
        seen.add(nid)
        src = doc_ref(e.get("source"), stores)
        moved = ("" if (old is None or new is None) else
                 f" from ${unit.to_dollars(old):,.0f} to ${unit.to_dollars(new):,.0f}")
        out.append({
            "id": nid,
            "lead": f"{month} was restated",
            "text": (f"The borrower's later reporting restates \"{line}\" for "
                     f"{month}{moved}"
                     + (f", per {src['name']}." if src else ".")
                     + (" The change is large enough to affect a comparison across "
                        "that month." if e.get("material") else ""))})
    return out


# --------------------------------------------------------------------- follow-ups
# The three tiers the memo prints follow-ups in, and how a tier is recognised.
# Tier 1 is anything touching a covenant, tier 2 a required report that did not
# arrive, tier 3 everything else.
TIER_OF_CATEGORY = {"covenant": 1, "missing-deliverable": 2, "missing_deliverable": 2}
TIER_1_WORDS = ("covenant", "compliance certificate", "breach", "leverage",
                "headroom", "cure")
TIER_2_WORDS = ("not delivered", "not been delivered", "was not filed",
                "not filed", "not received", "never been delivered",
                "has not arrived", "resume monthly")


def _tier_of(category, text):
    """Which tier a follow-up belongs in.

    The category the deal record carries GOVERNS -- including when it says the item
    is not one of the first two tiers. Reading the words instead would promote an
    item the analyst deliberately filed as ordinary just because it mentions a
    covenant test in passing. Only an item with no category at all is classified
    from its own words, so an item written before the field existed still sorts.
    """
    stated = str(category or "").strip().lower()
    if stated:
        return TIER_OF_CATEGORY.get(stated, 3)
    low = str(text or "").lower()
    if any(w in low for w in TIER_1_WORDS):
        return 1
    if any(w in low for w in TIER_2_WORDS):
        return 2
    return 3


def build_flags(dc, absent):
    """The open items the memo numbers, sorted the way it prints them.

    Three tiers -- what touches a covenant, what the borrower owes and has not
    sent, then everything else -- and inside a tier the dollar-valued items lead,
    largest first, because size is the only ranking a reader can check. An item
    with no dollar figure follows the valued ones rather than being dropped.
    """
    cf = (dc or {}).get("carry_forward") or {}
    items = []
    for key, category_default in (("open_requests_to_borrower", None),
                                  ("unresolved_flags", None),
                                  ("analyst_focus", "other")):
        for e in (cf.get(key) or []):
            if not isinstance(e, dict):
                text = flatten_value(e)
                if not text:
                    continue
                e = {"item": text}
            text = flatten_value(first_value(e, "item", "flag", "request",
                                             "question"))
            if not text:
                continue
            category = (e.get("category") or category_default or "other")
            items.append({
                "id": f"{_slug(key)}.{_slug(text[:60])}",
                "tier": _tier_of(e.get("category"), text),
                "category": str(category),
                "amount_usd": _num(e.get("amount_usd")),
                "text": text})
    if not items:
        absent.append({
            "kind": "no_open_items", "section": "flags",
            "what": "Flags and follow-ups",
            "reason": "the deal record carries no open request, unresolved question or "
                      "focus item for this borrower, so there is nothing to follow up."})
    return sorted(items, key=lambda i: (i["tier"],
                                        0 if i["amount_usd"] is not None else 1,
                                        -(i["amount_usd"] or 0.0),
                                        i["text"]))


# ------------------------------------------------------------------ the plan
# The Performance box compares the month against plan in its own `vs Budget`
# column, and drops that column when no budget is on file. The plan figures
# already exist -- budget-vs-actual published them -- so they are read from its
# result rather than left out, which is how the column went missing in silence.
BUDGET_METRICS = (
    ("revenue", "revenue"),
    ("gross_profit", "gross profit"),
    ("ebitda", "ebitda"),
    ("opex", "total opex"),
)

# Why a line the plan does not have shows no plan figure. One sentence per line,
# naming the rows of the Performance box that line feeds, so the box states it once.
BUDGET_GAPS = {
    "revenue": "The plan on file has no revenue line, so nothing is compared against plan.",
    "gross_profit": ("The plan on file has no gross profit line, so gross profit and gross "
                     "margin are not compared against plan."),
    "ebitda": ("The plan on file has no EBITDA figure, so EBITDA and EBITDA margin are not "
               "compared against plan."),
    "opex": ("The plan on file has no operating expense lines, so operating expense and its "
             "share of revenue are not compared against plan."),
}


def plan_refs(source_ref, data):
    """The plan side of a budget-vs-actual result's refs: the budget workbook cells it
    read and the budget-map section that chose them, never the model's cells."""
    plan_file = str(((data.get("budget_source") or {}).get("file")) or "")
    plan_path = plan_file.split(":", 1)[-1] if plan_file else None
    refs = [source_ref] if isinstance(source_ref, dict) else (source_ref or [])
    return [r for r in refs if isinstance(r, dict)
            and (r.get("section") or (plan_path and r.get("path_in_store") == plan_path))]


def latest_month_budget(archive):
    """The reported month's plan figures (see `plan_figures`)."""
    return plan_figures(archive, "latest")


def plan_figures(archive, scope):
    """The plan figures at one scope, "latest" (the reported month) or "YTD", in the
    shape `performance_views` wants. A YTD plan also carries `months`: the months
    budget-vs-actual summed on both sides, which are the plan's own months.

    Stated on the MODEL'S OWN UNIT, which is how budget-vs-actual archived them.
    `performance_views.build` converts the plan beside the actual it is compared
    against, so converting here too would state the plan a thousandfold high for a
    borrower kept in thousands.

    Metric names carry the basis they were measured on ("EBITDA (as-reported)",
    "Total Opex (normalized)"), so each key matches on the metric's opening words
    rather than the whole string. Returns None when no usable budget-vs-actual
    result exists; this does not establish that no budget is on file.

    A line budget-vs-actual compared with no plan figure is a line the plan does not
    have: it comes back under `gaps` with the sentence the box shows for it, never
    as a $0 plan.
    """
    entry = archive.get("budget-vs-actual")
    if not entry or entry.get("skipped"):
        return None
    data = entry.get("data") or {}
    out, seen, refs = {}, set(), {}
    want = str(scope).lower()
    for r in (data.get("results") or []):
        if not isinstance(r, dict) or str(r.get("scope") or "").lower() != want:
            continue
        name = str(r.get("metric") or "").strip().lower()
        for key, prefix in BUDGET_METRICS:
            if key not in seen and name.startswith(prefix):
                seen.add(key)
                v = _num(r.get("budget"))
                if v is not None:
                    out[key] = v
                    refs[key] = plan_refs(r.get("source_ref"), data)
    if not out:
        return None
    out["refs"] = refs
    if want == "ytd":
        out["months"] = [str(m) for m in (data.get("ytd_months") or [])]
    gaps = {key: BUDGET_GAPS[key] for key, _p in BUDGET_METRICS
            if key in seen and key not in out}
    if gaps:
        out["gaps"] = gaps
    rev = out.get("revenue")
    if rev:
        if "gross_profit" in out:
            out.setdefault("gross_margin", out["gross_profit"] / rev)
        if "ebitda" in out:
            out.setdefault("ebitda_margin", out["ebitda"] / rev)
        if "opex" in out:
            out.setdefault("opex_pct", out["opex"] / rev)
    return out


def budget_ytd_absence(cfg, ytd_months, bva):
    """Why the Annual view has no Budget YTD column beside a year to date, in one sentence.

    Read only when the box has a year-to-date column and no plan column beside it.
    The plan's own months come from the budget map, so a plan that covers none of
    the year to date names both sets of months.
    """
    plan = plan_figures({"budget-vs-actual": bva}, "YTD") if bva else None
    _months, mismatch = performance_views.budget_ytd_window(plan, ytd_months)
    if mismatch:
        return mismatch
    span = f"{ytd_months[0]} to {ytd_months[-1]}" if ytd_months else "the year to date"
    tail = "so the Annual view has no Budget YTD column."
    path = (cfg.get("paths") or {}).get("budget_map_path")
    bmap = _maybe_json(ml.resolve_path(path)) if path else None
    months = sorted({ml.month_label(k) for k in ((bmap or {}).get("period_columns") or {})
                     if ml.month_label(k)}, key=lambda m: ml._parse_label(m))
    if bmap is None:
        if (cfg.get("paths") or {}).get("budget_path") or bva is not None:
            return budget_disclosure(cfg, False, bva)[2] + " The Annual view has no Budget YTD column."
        return f"No plan is on file, {tail}"
    if not months:
        return (f"The plan on file names no month, so there is no plan for {span} and the "
                "Annual view has no Budget YTD column.")
    if not set(months) & set(ytd_months or []):
        return (f"The plan on file covers {months[0]} to {months[-1]} and the year to date "
                f"is {span}: no plan month falls inside the year to date, {tail}")
    if bva is None or bva.get("skipped"):
        why = plain_reason((bva or {}).get("data", {}).get("reason")) if bva else ""
        return ("The plan comparison did not run this month"
                + (f" ({why.rstrip('.')})" if why else "") + f", {tail}")
    return ("The plan on file carries no year-to-date figure for the lines Performance "
            f"shows, {tail}")


# ------------------------------------------------------------------ Performance box
def build_performance(cfg_path, period, absent, budget=None, model_path=None,
                      budget_ytd=None):
    """The Performance box, from the engine that already owns it.

    `performance_views.build` writes its payload to a file, so it gets a temp file
    in the system temp dir — never beside the payload, where a cloud-synced output
    folder can refuse the delete and strand the scratch file next to the memo. Its
    `generated` date is dropped: the memo has to re-render byte-identically from
    the same run, and a date stamp would make every re-render differ.

    `budget` carries the month's plan and `budget_ytd` the year-to-date plan, so the
    box keeps its two plan columns.
    """
    fd, tmp = tempfile.mkstemp(prefix="memo-perf-", suffix=".json")
    os.close(fd)
    try:
        perf = performance_views.build(cfg_path, tmp, period=period, budget=budget,
                                       model_path=model_path, budget_ytd=budget_ytd)
    except Exception as e:                       # noqa: BLE001 - degrade, never fail
        absent.append({"kind": "section_unavailable",
                       "section": "snapshot_performance",
                       "what": "Performance",
                       "reason": f"the comparison views could not be built: {ml.reader_message(e)}"})
        return None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    perf.pop("generated", None)
    return perf


# ------------------------------------------------------------------ build
def build(cfg_path, period, out_path, archive_dir=None, model_path=None,
          trend_months=None):
    cfg = ml.load_config(cfg_path)
    borrower = (cfg.get("borrower") or {}).get("name") or cfg.get("borrower_name") \
        or (cfg.get("borrower") if isinstance(cfg.get("borrower"), str) else None)
    paths = cfg.get("paths") or {}
    out_folder = (paths.get("monitor_output_folder")
                  or cfg.get("monitor_output_folder"))
    archive_dir = archive_dir or (
        os.path.join(ml.resolve_path(out_folder), "_archive") if out_folder else None)
    if not archive_dir:
        raise PayloadError(
            "The borrower's settings do not say where its monthly results are "
            "saved, so there is nothing to build the memo from.")
    archive = read_archive(archive_dir, period)

    recorded_model_path = paths.get("model_output_path") or cfg.get("model_output_path")
    model_path = model_path or recorded_model_path
    recorded_model_path = recorded_path(recorded_model_path, model_path)
    model = ml.open_model(ml.resolve_path(model_path)) if model_path else None
    if model is not None:
        recorded_model_path = recorded_path(model_path)
        cfg = dict(cfg, paths=dict(paths, model_output_path=recorded_model_path))
        paths = cfg["paths"]

    # Every figure read straight from the model is stated in dollars, which needs
    # the unit the model is kept in. A borrower whose config does not declare it
    # stops here rather than publishing a memo that may be out by a thousand.
    unit = ml.reporting_unit(cfg)

    sections = {s: {"figures": [], "chips": [], "groups": [],
                    **{k: (list(v) if isinstance(v, list)
                           else dict(v) if isinstance(v, dict) else v)
                       for k, v in (SECTION_SEEDS.get(s) or {}).items()}}
                for s in SECTIONS}
    absent, degrade = [], []

    # The store table every link on this memo is joined from. It comes from the
    # run's own results rather than the local machine, so the same archive gives
    # the same links wherever the memo is rendered. Each module names only the
    # stores its own refs land in, so the table is every module's, joined: the
    # first module may read only the results folder while a later one reads the
    # borrower's documents.
    stores = {}
    for m in sorted(archive):
        if archive[m]["skipped"]:
            continue
        for sid, entry in (archive[m]["data"].get("stores") or {}).items():
            if not isinstance(stores.get(sid), dict) or not stores[sid].get("url_base"):
                stores[sid] = entry

    for mod in sorted(archive):
        entry = archive[mod]
        env = entry["data"]
        # A result file written before the envelope carried the model's unit says
        # nothing about what one of its figures stands for, and every money figure
        # in it would then be published unscaled. The borrower's own settings
        # DECLARE the unit, so that declaration stands in;
        # a file that states its own unit is never overridden, because a module may
        # deliberately publish in dollars whatever the model is kept in.
        if not (env.get("reporting_unit") or {}).get("scale"):
            env["reporting_unit"] = unit.as_dict()
            # Said out loud only where it changes a figure: a file in the folder
            # that carries no results carries no money either.
            if any(env.get(k) for k in ("results", "liquidity", "funded_debt")):
                absent.append({
                    "kind": "unit_assumed", "section": "data_quality",
                    "what": module_name(mod),
                    "reason": f"this month's {module_name(mod).lower()} result does "
                              f"not record what one figure in it stands for, so the "
                              f"unit this borrower's settings declare ({unit.plain}) "
                              f"was used to state its money figures in dollars.",
                    "module": mod})
        if entry["skipped"]:
            raw = env.get("reason") or ""
            absent.append({
                "kind": "module_skipped",
                "section": MODULE_SECTIONS.get(mod) or "data_quality",
                "what": module_name(mod),
                "reason": plain_reason(raw)
                          or "its inputs were not on file for this month",
                "detail": raw,
                "module": mod,
            })
            continue
        if mod == "covenant-compliance":
            figs, abs_, dg, chips, hist, grps = _covenant_figures(mod, env, period)
            sections["covenant_detail"]["figures"].extend(figs)
            sections["covenant_detail"]["history"] = hist
            sections["covenant_strip"]["chips"].extend(chips)
            sections["covenant_strip"]["either_or"] = grps
            # A breach at an earlier test date belongs on the front of the memo, not
            # only in the history box further down.
            sections["covenant_strip"]["prior_breaches"] = \
                unresolved_earlier_breaches(hist, period)
            absent.extend(abs_)
            degrade.extend(dg)
        else:
            fixed = MODULE_SECTIONS.get(mod, "data_quality")

            def section_of(r, _fixed=fixed):
                if _fixed is None:
                    return TSA_SECTIONS.get(str(r.get("section") or ""), "income_review")
                return _fixed

            figs, dg = _result_figures(mod, env, section_of)
            absent.extend(absent_reads(mod, env, section_of))
            lfigs, ldg, lgaps, lblock = liquidity_figures(env)
            figs += lfigs
            dg = sorted(set(dg) | set(ldg))
            absent.extend(lgaps)
            if lblock:
                sections["balance_review"]["liquidity"] = lblock
            for f in figs:
                # A figure the payload could not state safely becomes a line in the
                # memo's "could not cover" section rather than a number on the page.
                if f.get("unsafe"):
                    absent.append({"kind": "unit_unstated", "section": f["section"],
                                   "what": f.get("label") or f["id"],
                                   "reason": f["unsafe"], "module": mod})
                    continue
                seat(sections, f["section"])["figures"].append(f)
            degrade.extend(dg)
            # The two blocks that exist only when their module ran: the key is left
            # OFF the section when it did not, and the skip record covers it.
            if mod == "revenue-quality":
                rq = revenue_quality_block(env)
                if rq is not None:
                    sections["income_review"]["revenue_quality"] = rq
            if mod == "ap-ar-aging":
                ag = aging_block(env)
                if ag is not None:
                    sections["balance_review"]["aging"] = ag
        grp = debt_group(env)
        if grp:
            seat(sections, grp["section"], "traced group")["groups"].append(grp)
        for e in (env.get("exceptions") or []):
            if isinstance(e, dict) and str(e.get("kind") or "").endswith("coverage_gap"):
                absent.append({
                    "kind": "partial_months",
                    "section": "data_quality",
                    "what": e.get("label") or e.get("input") or mod,
                    "reason": e.get("message") or e.get("detail") or str(e),
                    "module": mod,
                })
        for miss in (env.get("lines_not_found") or []):
            absent.append({
                "kind": "line_not_found",
                "section": "data_quality",
                "what": str(miss),
                "reason": "the model has no row under this name, so figures that "
                          "need it are not shown",
                "module": mod,
            })

    # The Performance box and the windows come from the engines that already own
    # them, rather than being recomputed here.
    windows = period_windows.windows(period)
    # The against-plan column may be dropped only when there is genuinely no plan,
    # and the memo has to say which case it is -- a box that quietly comes out with
    # three columns instead of four looks finished.
    budget = latest_month_budget(archive)
    if budget is None:
        bva = archive.get("budget-vs-actual")
        absent.append({
            "kind": "column_absent", "section": "snapshot_performance",
            "what": "The against-plan column",
            "reason": budget_disclosure(cfg, False, bva)[2]})
    budget_ytd = plan_figures(archive, "YTD")
    perf = build_performance(cfg_path, period, absent, budget=budget, model_path=model_path,
                             budget_ytd=budget_ytd)
    if perf is not None:
        sections["snapshot_performance"]["performance_views"] = perf
        # The Budget YTD column stands beside a year to date; with a year to date and no
        # plan column the memo says why. December has no year to date, so nothing is owed.
        annual = next((v for v in perf.get("views") or [] if v.get("id") == "annual"), {})
        ids = {c.get("id"): c for c in annual.get("columns") or []}
        if "ytd" in ids and "budget_ytd" not in ids:
            absent.append({
                "kind": "column_absent", "section": "snapshot_performance",
                "id": "performance.budget-ytd", "what": "The Budget YTD column",
                "reason": budget_ytd_absence(cfg, ids["ytd"].get("months"),
                                             archive.get("budget-vs-actual"))})

    # What secures the loan, from the control file that was on disk all along.
    fdg = next((g for g in sections["deal_capstructure"]["groups"]
                if g.get("id") == "funded_debt"), None)
    collateral = build_collateral(
        cfg, model, period,
        (fdg or {}).get("total_ex_leases"), absent, unit)
    if collateral is not None:
        sections["snapshot_collateral"]["collateral"] = collateral
        # Publish each collateral figure the memo prints, so the gate holds the
        # page to the same agreement it holds every other number to.
        sections["snapshot_collateral"]["figures"].extend(
            collateral_figures(collateral))

    # The Deal summary tab: the deal as underwritten and documented, read once
    # from the deal record and the executed documents the settings name.
    dc, dc_path = read_deal_context(cfg, absent)
    spec = _maybe_json(paths.get("covenant_spec_path")) or {}
    if not spec:
        absent.append({
            "kind": "covenant_spec_absent", "section": "covenant_detail",
            "what": "The agreement's covenant terms",
            "reason": "the distilled terms of this borrower's agreement are not on "
                      "file, so thresholds, the rule that combines the tests and the "
                      "step-down schedule are not stated."})
    static = (dc or {}).get("static") or {}
    sections["header"]["borrower_legal_name"] = borrower
    sections["header"]["one_liner"] = static.get("business_one_liner")
    # The deal team is a plain list of the analyst's own colleagues, and a deal
    # record that carries none simply omits the line -- an empty label under the
    # title is worse than no line. A name the analyst did not confirm is dropped
    # and the run says so, so the banner never states a team nobody confirmed.
    team, team_gap = settled_deal_team(static)
    sections["header"]["deal_team"] = team
    if team_gap:
        absent.append({"kind": "deal_team_not_confirmed", "section": "header",
                       "what": "The deal team on the header", "reason": team_gap})
    view, disclaimed = settled_view((dc or {}).get("our_view"))
    if disclaimed:
        absent.append({
            "kind": "view_not_signed_off", "section": "header",
            "what": "Our standing view of the credit",
            "reason": "the deal record's own note says its watchlist and "
                      "direction were written during onboarding and still need the "
                      "covering analyst's sign-off, so they are left off this memo."})
    sections["header"]["our_view"] = view

    company = build_deal_company(dc, cfg, stores, absent, period=period)
    sections["deal_company"].update(company)
    terms = build_deal_terms(dc, dc_path, spec, stores, absent,
                             borrower_name=borrower,
                             precedence=cfg.get("term_source_precedence"))
    sections["deal_terms"]["rows"] = terms["rows"]
    sections["deal_terms"]["covenant_summary_row"] = terms["covenant_summary_row"]
    sections["deal_terms"]["card"] = terms["card"]
    sections["deal_terms"]["figures"].extend(
        facility_figures(terms, terms.get("source_ref")))
    sections["deal_transaction"].update(
        build_deal_transaction(dc, cfg, stores, absent))
    security = build_deal_security(dc, cfg, period, stores, absent)
    sections["deal_security"].update(security)
    sections["deal_security"]["figures"].extend(security_figures(security))
    capstructure = build_deal_capstructure(dc, cfg, model, period, fdg, stores,
                                           absent, unit)
    sections["deal_capstructure"].update(capstructure)
    sections["deal_capstructure"]["figures"].extend(
        capstructure_figures(capstructure))

    # The Covenants tab's own blocks, over the covenant work already archived.
    cov_entry = archive.get("covenant-compliance")
    cov_env = (cov_entry or {}).get("data") or {}
    if cov_entry and not cov_entry.get("skipped"):
        # The borrower's own certified figures for the month, transcribed beside
        # the run's results -- read for the certificate's name, signer and date.
        certified = _maybe_json(
            f"{str(out_folder).rstrip('/')}/certified-values-{period}.json") \
            if out_folder else None
        sections["covenant_detail"]["preamble"] = covenant_preamble(
            cov_env, spec, cfg, certified, stores, absent)
        sections["covenant_detail"]["grid"] = covenant_grid(
            cov_env, spec, cfg, period, stores, absent)
        sections["covenant_detail"]["far_out"] = covenant_far_out(
            cov_env, spec, period, cfg, stores, absent)
        sections["covenant_detail"]["stress_inputs"] = covenant_stress_inputs(
            cov_env, spec, period, stores, cfg, absent)
        # Every group the strip has to name gets an entry, whether or not the run
        # emitted a group row. An archived run from before the engine emitted them
        # left the strip with an id and no label, and the id is what reached the
        # page -- so the label is settled here, where the spec is in hand.
        seated = {str(g.get("id")) for g in sections["covenant_strip"]["either_or"]}
        labels = either_or_labels(cov_env, spec)
        for gid in dict.fromkeys(
                str(c.get("either_or_group"))
                for c in sections["covenant_strip"]["chips"]
                if c.get("either_or_group")):
            if gid not in seated:
                sections["covenant_strip"]["either_or"].append(
                    {"id": gid, "label": labels.get(gid) or "Either/or test",
                     "name": None, "status": None})

    sections["files_registry"]["documents"] = build_files_registry(
        cfg, archive, archive_dir, period, stores, absent, spec)
    sections["flags"]["items"] = build_flags(dc, absent)

    growth = revenue_vs_last_year(sections, period)
    if growth is not None:
        sections["snapshot_performance"]["figures"].append(growth)

    # The chart's window: the caller's, else the borrower's `analysis.trend_months`,
    # else 18 months. Every advance under the facility: a term window opens at the
    # first, and the chart boxes each one.
    setting = (cfg.get("analysis") or {}).get("trend_months")
    schedules = loan_schedules(cfg.get("paths") or {})
    fundings = deal_fundings(schedules)
    term = trend_months_setting(setting) == "term" and trend_months is None
    if trend_months is None:
        trend_months = trend_window(trend_months_setting(setting), spec, period, absent,
                                    first_advance=fundings[0]["date"] if fundings else None)
    if model is not None:
        perf = sections["snapshot_performance"].get("performance_views")
        if perf:
            performance_trace_refs(perf, model, cfg,
                                   plans={"budget": budget, "budget_ytd": budget_ytd})
        for section, table in statement_tables(model, period,
                                               unit=unit, cfg=cfg, archive=archive, spec=spec).items():
            sections[section]["table"] = table
        for _sheet, section, _flow in STATEMENT_SHEETS:
            if not sections[section].get("table"):
                absent.append({
                    "kind": "table_absent", "section": section,
                    "what": section.replace("_", " "),
                    "reason": "the model has no rows this borrower's account list names "
                              "for this statement, so the table is not shown"})
        chart = trend_series(model, cfg, period, trend_months, unit=unit)
        sections["trend_chart"]["series"] = chart["series"]
        sections["trend_chart"]["months"] = chart["months"]
        idx, break_label, break_reason = basis_break_seat(cfg, chart["months"])
        sections["trend_chart"]["basis_break_index"] = idx
        quarters = quarter_callouts(chart["months"], chart["series"], idx)
        sections["trend_chart"]["quarters"] = quarters
        # A term window that opens before the model's first month draws those
        # months empty, so the chart starts at the first advance.
        lead = (lead_months(chart["months"], _month_offset(str(period)[:7], 1 - trend_months))
                if term and trend_months else [])
        sections["trend_chart"]["lead_months"] = lead
        sections["trend_chart"]["first_advance"] = (
            {"date": fundings[0]["date"], "date_words": event_date_words(fundings[0]["date"]),
             "figure": fundings[0]["figure"]} if fundings else None)
        axis = lead + chart["months"]
        amendments = amendment_callouts(axis, trend_amendments(cfg, spec, stores), False)
        sections["trend_chart"]["amendments"] = amendments
        ctx = trend_event_context(model, chart, cfg, stores, unit, sections, fundings,
                                  schedules=schedules)
        sections["trend_chart"].update(trend_boxes(axis, chart, amendments, fundings, ctx, {}))
        sections["trend_chart"]["notes"] = trend_notes(unit, break_label, quarters)
        if break_label:
            absent.append({
                "kind": "basis_break", "section": "trend_chart",
                "what": f"months either side of {break_label}",
                "reason": plain_reason(break_reason)
                          or "the borrower changed how it reports these figures at "
                             "this month, so months either side are not comparable"})
        for a in chart["absent"]:
            absent.append({"kind": "series_absent", "section": "trend_chart",
                           "what": a.get("series"), "reason": a.get("reason")})
        # A gap in the run of quarter boxes is only readable if it is stated. The
        # window's own first quarter is clipped by the window and is expected; a
        # quarter the chart draws in full and still cannot total is a data gap.
        drawn = {q["label"] for q in quarters}
        for label, _short_label, mos, _idx in whole_quarters_drawn(chart["months"]):
            if label not in drawn:
                absent.append({
                    "kind": "quarter_absent", "section": "trend_chart",
                    "what": f"the {label} total on the trend chart",
                    "reason": f"{label} is drawn in full but at least one of "
                              f"{', '.join(mos)} carries no figure, so the quarter "
                              f"cannot be added up and no box is shown for it"})
        dup = model.duplicate_label_warning()
        if dup:
            absent.append({"kind": "ambiguous_row", "section": "data_quality",
                           "what": "repeated row names", "reason": dup})
    else:
        absent.append({"kind": "series_absent", "section": "trend_chart",
                       "what": "all", "reason": "the model workbook was not given"})
        sections["trend_chart"]["notes"] = trend_notes(unit, None)

    # Written last, because the notes are about everything above them.
    sections["data_quality"]["notes"] = build_data_quality(
        cfg, period, set(degrade), absent, stores, budget is not None,
        archive.get("budget-vs-actual"))

    # A record naming a section the memo does not carry would silently disappear
    # from the page, so it stops the run the same way a stray figure does.
    for a in absent:
        seat(sections, a.get("section") or "data_quality", "not-covered record")

    envelopes = {m: archive[m]["name"] for m in sorted(archive)}
    first_env = next((archive[m]["data"] for m in sorted(archive)
                      if not archive[m]["skipped"]), {})
    payload = {
        "schema": SCHEMA,
        "identity": {
            "borrower": borrower,
            "period": period,
            "fund": cfg.get("fund") or None,
            "model_path": recorded_model_path,
            "archive_dir": recorded_path(archive_dir),
            "archive_files": [envelopes[m] for m in sorted(envelopes)],
            "modules": sorted(envelopes),
            "reporting_unit": first_env.get("reporting_unit") or {},
            "months": list(model.months) if model is not None else [],
        },
        "windows": windows,
        "sections": {s: sections[s] for s in SECTIONS},
        "absent": sorted(absent, key=lambda a: (a.get("section") or "",
                                                a.get("kind") or "",
                                                str(a.get("what") or ""))),
        "degrade": sorted(set(degrade)),
        "stores": stores,
    }
    complete_links(payload, cfg, period)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    return payload



# ------------------------------------------------------------- every figure links
_MONTH_LABEL = re.compile(r"^([A-Z][a-z]{2}) (\d{4})$")
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def _label_to_period(label):
    m = _MONTH_LABEL.match(str(label or "").strip())
    return f"{m.group(2)}-{_MONTHS[m.group(1)]:02d}" if m and m.group(1) in _MONTHS else None


def complete_links(payload, cfg, period):
    """Complete recorded identities with supported links and mapping coverage.

    Known model references gain missing package hops for their own periods;
    supplied evidence is preserved. Sheet names alone never identify a workbook.
    Unique registry locations can resolve named documents without a web address.
    Tables keep month-specific sources and cells, and unsourced key terms retain
    the configured governing agreement. Mapping is not verification or access.
    No machine-local URL fallback is introduced.
    """
    stores = payload.get("stores") or {}
    paths = (cfg or {}).get("paths") or {}
    sections = payload.get("sections") or {}

    model_logical = recorded_path(paths.get("model_output_path")) if paths.get("model_output_path") else None
    model_store, model_in = (_store_of(model_logical), _in_store(model_logical)) if model_logical else (None, None)
    model_url, _ = _url(model_store, model_in, stores) if model_store else (None, None)
    try:
        smap = ml.model_source_map(ml.resolve_path(paths["model_output_path"])) if paths.get("model_output_path") else None
    except (OSError, ValueError, KeyError):
        smap = None

    by_name = {}
    for d in (sections.get("files_registry") or {}).get("documents") or []:
        if d.get("name"):
            by_name.setdefault(str(d["name"]), []).append(d)

    def upstream_for(sheet, per):
        out = []
        try:
            months = [r["period"] for r in ml.source_coverage(smap, sheet, per)]
        except ValueError:
            return out
        entries = [(month, entry) for month in months
                   for entry in ml.upstream_sources(smap, sheet, month)]
        for month, e in entries:
            if not isinstance(e, dict) or not e.get("file"):
                continue
            logical = recorded_path(e["file"]) or str(e["file"])
            st, pin = _store_of(logical), _in_store(logical)
            if not st:
                continue
            u, _w = _url(st, pin, stores)
            out.append({k: e[k] for k in ("section", "cells", "page", "quote", "period", "status",
                                          "kind", "unlocated_reason") if k in e}
                       | {"store": st, "path_in_store": pin, "sheet": e.get("sheet") or sheet,
                          "period": e.get("period") or month, "url": e.get("url") or u})
        return out

    def fill_ref(r):
        """A ref or hop dict, linked in place."""
        if not isinstance(r, dict):
            return
        if r.get("kind") == "certified-transcription":
            certificate = next((d for d in (sections.get("files_registry") or {}).get("documents") or []
                                if d.get("id") == "monthly_reporting.compliance_certificate"), None)
            ref_period = r.get("period")
            if not ref_period:
                dated_section = re.search(r"(\d{4}-\d{2})-\d{2}$", str(r.get("section") or ""))
                ref_period = dated_section.group(1) if dated_section else None
            already_located = any(u.get("path_in_store") for u in r.get("upstream") or []
                                  if isinstance(u, dict))
            if certificate and certificate.get("path_in_store") and not already_located \
                    and ref_period == str(certificate.get("dated") or "")[:7]:
                upstream = r.setdefault("upstream", [])
                location = {k: certificate[k] for k in ("store", "path_in_store", "url")
                            if certificate.get(k) is not None}
                location["period"] = certificate.get("dated")
                if not any(u.get("path_in_store") == location["path_in_store"] for u in upstream):
                    upstream.append(location)
            elif certificate and certificate.get("unlocated_reason") and not already_located \
                    and ref_period == str(certificate.get("dated") or "")[:7]:
                reason = certificate["unlocated_reason"]
                upstream = r.setdefault("upstream", [])
                if not any(u.get("unlocated_reason") == reason for u in upstream if isinstance(u, dict)):
                    upstream.append({"period": ref_period, "unlocated_reason": reason})
        if not r.get("store") and not r.get("path_in_store"):
            nm = r.get("name")
            candidates = by_name.get(str(nm), []) if nm else []
            located = {(d.get("store"), d.get("path_in_store")) for d in candidates
                       if d.get("store") and d.get("path_in_store")}
            if len(located) == 1:
                d = next(d for d in candidates if (d.get("store"), d.get("path_in_store")) in located)
                r["store"], r["path_in_store"], r["url"] = d["store"], d["path_in_store"], d["url"]

        if r.get("store") and r.get("path_in_store") and not r.get("url"):
            r["url"], _w = _url(r["store"], r["path_in_store"], stores)
        if model_store and r.get("store") == model_store and r.get("path_in_store") == model_in \
                and r.get("sheet"):
            per = r.get("period")
            if "coverage" not in r:
                try:
                    r["coverage"] = ml.source_coverage(smap, r["sheet"], per)
                except ValueError as exc:
                    r["coverage_error"] = str(exc)
            if not r.get("upstream"):
                if r.get('cells'):
                    # One month at a time: file-level map entries carry no month of their own.
                    index = ml.SourceIndex(source_map=smap, model_path=paths['model_output_path'])
                    # Only validated months: a rejected period gets coverage_error, never a hop.
                    months = [c["period"] for c in r.get("coverage") or []]
                    ups = [dict(u, period=u.get("period") or month) for month in months
                           for u in index._upstream(paths['model_output_path'], dict(r, period=month))]
                else:
                    ups = upstream_for(r['sheet'], per)
                if ups:
                    r["upstream"] = ups
        for u in (r.get("upstream") or []):
            if isinstance(u, dict) and u.get("store") and u.get("path_in_store") and not u.get("url"):
                u["url"], _w = _url(u["store"], u["path_in_store"], stores)

    def hop_from_ref(r):
        h = {k: r.get(k) for k in ("store", "path_in_store", "sheet", "row", "label",
                                   "cells", "section", "period", "name", "page", "quote", "status",
                                   "kind", "unlocated_reason", "coverage", "coverage_error") if r.get(k) is not None}
        h["url"] = r.get("url")
        h["upstream"] = [dict(u) for u in (r.get("upstream") or []) if isinstance(u, dict)]
        return h

    def walk(o):
        if isinstance(o, dict):
            # a figure-like node: hops + source_ref
            if "hops" in o and isinstance(o.get("hops"), list):
                refs = o.get("source_ref")
                refs = [refs] if isinstance(refs, dict) else (refs or [])
                for r in refs:
                    fill_ref(r)
                if not o["hops"] and refs:
                    o["hops"] = [hop_from_ref(r) for r in refs if isinstance(r, dict)]
                for h in o["hops"]:
                    fill_ref(h)
            for k, v in list(o.items()):
                if k in ("source_ref", "secured_ref", "plan_ref", "mom_ref", "yoy_ref", "threshold_ref", "source_refs"):
                    for r in ([v] if isinstance(v, dict) else (v or [])):
                        fill_ref(r)
                elif k == "upstream":
                    for u in (v or []):
                        fill_ref(u)
                elif k == "table" and isinstance(v, dict) and v.get("months"):
                    table_months = dict.fromkeys(list(v['months']) + list(v.get('ytd_months') or []))
                    v["column_sources"] = {m: upstream_for(v.get("sheet"), _label_to_period(m))
                                           for m in table_months}
                    v["column_coverage"] = {}
                    for month in table_months:
                        try:
                            v["column_coverage"][month] = ml.source_coverage(smap, v.get("sheet"), _label_to_period(month))
                        except ValueError as exc:
                            v["coverage_error"] = str(exc)
                    v["model_url"] = model_url
                    v["model_store"], v["model_path_in_store"] = model_store, model_in
                    for row in v.get("rows") or []:
                        for refs in (row.get("trace_refs") or {}).values():
                            for ref in refs:
                                fill_ref(ref)
                elif isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(sections)

    coverage_gaps = set()
    coverage_unavailable = set()
    def collect_coverage(obj):
        if isinstance(obj, dict):
            records = obj.get("coverage")
            for record in records if isinstance(records, list) else []:
                if not isinstance(record, dict):
                    continue
                if record.get("status") == "unmapped":
                    coverage_gaps.add(f"{record['period']}: no package mapping recorded")
                elif record.get("status") == "dependency_missing":
                    coverage_gaps.add(f"{record['period']}: missing dependency mapping for "
                                      + ", ".join(record.get("missing_sheets") or []))
            if obj.get("coverage_error"):
                coverage_unavailable.add(str(obj["coverage_error"]))
            for value in obj.values():
                if isinstance(value, (dict, list)):
                    collect_coverage(value)
        elif isinstance(obj, list):
            for value in obj:
                collect_coverage(value)
    collect_coverage(sections)
    notes = sections.setdefault("data_quality", {}).setdefault("notes", [])
    if coverage_gaps:
        notes.append({"id": "model.source-coverage", "lead": "Source mapping is incomplete",
                      "text": "; ".join(sorted(coverage_gaps))
                      + ". Model inputs are unchanged; mapping coverage is not evidence verification."})
    if coverage_unavailable:
        notes.append({"id": "model.source-coverage-unavailable", "lead": "Source mapping coverage unavailable",
                      "text": "; ".join(sorted(coverage_unavailable))})

    # A Key terms row's ref as a list, like every other figure's. Each row already
    # cites the documents its term was read from (build_deal_terms); nothing is
    # added here, so a term never cites a document it was not read from.
    for row in (sections.get("deal_terms") or {}).get("rows") or []:
        if not row.get("present"):
            continue
        refs = row.get("source_ref")
        row["source_ref"] = [refs] if isinstance(refs, dict) else list(refs or [])
    perf = (sections.get("snapshot_performance") or {}).get("performance_views")
    if isinstance(perf, dict):
        months = set()
        for v in perf.get("views") or []:
            for c in v.get("columns") or []:
                months.update(c.get("months") or [])
                months.update(c.get("base_months") or [])
        perf["month_refs"] = {}
        for month in sorted(months):
            ref = {"store": model_store, "path_in_store": model_in, "sheet": "Income Statement",
                   "period": _label_to_period(month), "url": model_url}
            fill_ref(ref)
            perf["month_refs"][month] = ref
        model_name = os.path.basename(str(model_in or "the model"))
        perf["links"] = {
            "model": {"t": f"{model_name} — Income Statement", "h": model_url},
            "months": {m: [{"t": f"{os.path.basename(str(u.get('path_in_store') or ''))} — {u.get('sheet') or 'Income Statement'}",
                            "h": u.get("url")}
                           for u in upstream_for("Income Statement", _label_to_period(m))]
                       for m in sorted(months)}}
    payload.setdefault("links", {})["model_url"] = model_url
    payload["links"]["model_store"], payload["links"]["model_path_in_store"] = model_store, model_in


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--borrower-config", required=True)
    ap.add_argument("--period", required=True, help='the month being reported, "YYYY-MM"')
    ap.add_argument("--out", required=True, help="where to write memo-payload.json")
    ap.add_argument("--archive", help="the run's _archive folder (defaults to the "
                                      "monitor output folder's _archive)")
    ap.add_argument("--model", help="the model workbook (defaults to the configured path)")
    ap.add_argument("--trend-months", type=int, default=None)
    a = ap.parse_args()
    ml.prerequisites.require_workbook()
    if not re.fullmatch(r"\d{4}-\d{2}", a.period):
        print(f'--period must be "YYYY-MM" (got {a.period!r})', file=sys.stderr)
        return 2
    try:
        p = build(a.borrower_config, a.period, a.out, archive_dir=a.archive,
                  model_path=a.model, trend_months=a.trend_months)
    except (PayloadError, ml.ConfigError, ml.StoreAccessError) as e:
        print(str(e), file=sys.stderr)
        return 1
    n = sum(len(v.get("figures") or []) for v in p["sections"].values())
    print(f"OK — {n} figure(s), {len(p['absent'])} not covered, "
          f"{len(p['identity']['modules'])} result file(s) → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
