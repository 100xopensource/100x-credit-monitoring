#!/usr/bin/env python3
"""Compose the monitoring memo's HTML from the payload, the template and the prose.

WHY THIS EXISTS
Hand-assembled memo HTML can retain worked-example data or silently drop content
when markup drifts. Rendering from a declared template and payload prevents both.

So the split is: `memo-template.html` owns the FORMAT (its CSS and chart code
survive from the example byte for byte), `memo-payload.json` owns every FIGURE, and
`prose.json` owns the JUDGMENT and nothing else. This file joins them and owns the
markup, so there is no second copy of the class names to diverge from.

FAIL-CLOSED RENDERING
A token the template declares and this file has no producer for is a hard error
naming the token. A token whose payload block is missing does not render empty --
it renders the memo's own "could not cover" wording, taken from the payload's
`absent` record. A declared column the payload cannot fill renders with that reason
rather than being dropped.

THE PROSE SEAM
`prose.json`'s keys are the template manifest's `prose` tokens plus the three KEYED
boxes, so the agent cannot introduce a section, and it carries no figures: a number
in a table is a payload token, so prose and table cannot disagree. A key the
manifest does not declare -- or an id inside a keyed box that this run does not
have -- is an error naming it. `--prose-keys` prints the empty file to fill, with
each keyed box pre-seeded with the ids THIS run expects.

RENDER-TIME FACTS
The run date and plugin version are CLI flags, never payload keys: the payload
stays timestamp-free so the same period re-renders byte-identically.

Usage:
  python render_memo.py --payload <memo-payload.json> --prose <prose.json> \
                        --run-date YYYY-MM-DD --out <memo.html> \
                        [--plugin-version <v>] \
                        [--template <memo-template.html>] \
                        [--empty-boxes allow|refuse]
  python render_memo.py --prose-keys [--payload <memo-payload.json>]
"""
import argparse
import html
import json
import os
import re
import sys
from urllib.parse import quote, unquote, urlsplit

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATE = os.path.join(_HERE, "memo-template.html")
# plugins/<plugin>/skills/render-memo/references/ -> plugins/<plugin>/
_PLUGIN_ROOT = os.path.normpath(os.path.join(_HERE, "..", "..", ".."))
PLUGIN_JSON = os.path.join(_PLUGIN_ROOT, ".claude-plugin", "plugin.json")

TOKEN = re.compile(r"\{\{([A-Z_0-9]+)\}\}")

# ---------------------------------------------------------------- the prose seam
# The boxes the agent fills, and the three KEYED boxes that have no token of
# their own -- the renderer hands each of those to the producer that builds its
# table, which looks a row's sentence up by that row's payload id.
PROSE_TOKENS = [
    "COLLATERAL_READ", "SUMMARY_UPDATE", "SUMMARY_LIQUIDITY",
    "SUMMARY_COLLATERAL", "SUMMARY_COVENANTS", "SUMMARY_OUTLOOK",
    "DEAL_COMPANY_PROFILE", "COMPANY_BUSINESS_MODEL", "COMPANY_CUSTOMERS",
    "DEAL_TRANSACTION",
    "DEAL_LEVERAGE_CONTEXT", "COVENANT_OVERALL", "FORWARD_STRESS",
    "IS_OBSERVATIONS", "REVENUE_QUALITY_NOTES", "CF_OBSERVATIONS",
    "BS_OBSERVATIONS", "LIQUIDITY_READ", "AGING_READ",
    "COLLATERAL_COVERAGE_CLOSING", "DATA_QUALITY_NOTES", "OPEN_QUESTIONS",
    "FLAGS",
]
# The executive summary's five blocks, in the order the card prints them. Each is
# a short prose paragraph sitting after a bolded label the TEMPLATE owns -- the
# writer never writes the label, so the cadence (monthly vs quarterly) cannot
# drift from the period that decides it.
SUMMARY_BOXES = [
    "SUMMARY_UPDATE", "SUMMARY_LIQUIDITY", "SUMMARY_COLLATERAL",
    "SUMMARY_COVENANTS", "SUMMARY_OUTLOOK",
]
# A summary block is a read of figures, so a written one with no figure in it is
# placeholder prose; the outlook and collateral blocks may legitimately carry a
# month with nothing to count, so only these three are held to it.
SUMMARY_NEED_FIGURE = {"SUMMARY_UPDATE", "SUMMARY_LIQUIDITY", "SUMMARY_COVENANTS"}
KEYED_PROSE = ["COVENANT_DELTAS", "COVENANT_DELTA_DETAILS", "CAPSTRUCTURE_NOTES",
               "DOCUMENT_NOTES"]
# Keys an older prose.json may still carry for boxes the memo no longer has. They
# are accepted and ignored, so a saved run re-renders instead of being refused.
RETIRED_PROSE = ["DEAL_SECURITY_SOURCING", "DEAL_TRANSACTION_UNSTATED"]
# Keyed boxes a layout change retired. The capital structure card has no Notes
# column, so notes older prose wrote for it have nowhere to sit and are skipped
# rather than refused. Every other keyed box still refuses an id the run has no
# row for, because that is a mistyped id.
RETIRED_KEYED_BOXES = ("CAPSTRUCTURE_NOTES",)
ASSET_TOKENS = []

# Where each box sits in the template, which decides what an EMPTY one renders:
# a slot inside a paragraph takes a span (a <p> there would break the sentence in
# two), a slot inside a list takes a list item, everything else takes a paragraph.
BOX_CONTEXT = {
    "COLLATERAL_READ": "inline",
    "SUMMARY_UPDATE": "inline", "SUMMARY_LIQUIDITY": "inline",
    "SUMMARY_COLLATERAL": "inline", "SUMMARY_COVENANTS": "inline",
    "SUMMARY_OUTLOOK": "inline",
    "DEAL_COMPANY_PROFILE": "inline", "COMPANY_BUSINESS_MODEL": "inline",
    "COMPANY_CUSTOMERS": "inline", "DEAL_TRANSACTION": "inline",
    "DEAL_LEVERAGE_CONTEXT": "inline",
    "COVENANT_OVERALL": "inline", "FORWARD_STRESS": "inline",
    "IS_OBSERVATIONS": "list", "REVENUE_QUALITY_NOTES": "block",
    "CF_OBSERVATIONS": "list", "BS_OBSERVATIONS": "list",
    "LIQUIDITY_READ": "list", "AGING_READ": "block",
    "COLLATERAL_COVERAGE_CLOSING": "inline", "DATA_QUALITY_NOTES": "list",
    "OPEN_QUESTIONS": "block", "FLAGS": "list",
}
# Three boxes render NOTHING when empty rather than a placeholder: two of them
# annotate a block the payload only carries when its module ran, and the third is
# a list of open questions a month may simply not have.
COLLAPSE_EMPTY = {"REVENUE_QUALITY_NOTES": "REVENUE_QUALITY",
                  "AGING_READ": "AGING",
                  "OPEN_QUESTIONS": None}
EMPTY_SENTENCE = "The analyst wrote nothing here for this month."

# Each verdict's tone in the OS design system (a status pill or chip's data-tone): the
# memo keeps its own words and the system draws the glyph and colour. "Unresolved" is
# a verdict still to confirm, so it takes the dashed info tone.
STATUS_TONE = {"pass": "success", "at_risk": "warning", "at-risk": "warning",
               "breach": "danger", "not_evaluable": "neutral", "n/e": "neutral",
               "unresolved": "info"}
STATUS_WORD = {"pass": "Pass", "at_risk": "At-risk", "at-risk": "At-risk",
               "breach": "Breach", "not_evaluable": "Not tested", "n/e": "Not tested", "unresolved": "Unresolved"}
# The fixed vocabulary the grid's Result column prints, and the tone its pill wears.
RESULT_TONE = {"PASS": "success", "PASS (at-risk)": "warning", "NOT PASSED": "danger", "UNRESOLVED": "info"}
RESULT_RANK = {"NOT PASSED": 0, "PASS (at-risk)": 1, "PASS": 2}
# The rule book's status words for the grid's Result column (report-structure.md -> Style).
RESULT_WORD = {"PASS": "Pass", "PASS (at-risk)": "At-risk", "NOT PASSED": "Breach",
               "UNRESOLVED": "Unresolved"}


class RenderError(Exception):
    """A bad input the operator can act on."""


# ------------------------------------------------------------------ formatting
# A sentence written by one of our own setup steps can carry its own filing note
# into a sentence a credit reader sees -- "...; covenant-spec.json security parse
# 2026-08-04" on the end of a security summary. The clause is true and it is not
# for this reader: the memo cites documents, never the files the run keeps for
# itself. Only the offending clause is dropped, so the document citations beside
# it survive.
# Our own working files: a spec, a map, an engine. The borrower's documents and the
# monitoring workbook are fair to cite, so .pdf and .xlsx are not in here.
_OUR_WORKING_FILE = re.compile(r"[\w.-]+\.(?:json|py|md)\b", re.I)


def reader_prose(text):
    """Prose from a config or map, with any clause naming one of our own files cut."""
    s = str(text or "").strip()
    if not s:
        return s
    kept = [c for c in re.split(r"(?<=[;.])\s+", s) if c.strip()
            and not _OUR_WORKING_FILE.search(c)]
    return " ".join(kept).strip().rstrip(";") or s


def esc(x):
    return html.escape("" if x is None else str(x), quote=True)


# A deal-record term written as one run of clauses ("SOFR + 6.25%...; interest
# payable monthly...; ... No PIK. Scheduled amortization...") reads as a block in a
# table cell. Split where the record itself breaks the thought -- "; ", " -- " and a
# sentence end -- and print one clause per bullet, the record's own words. A short
# value, or one with a single clause, stays plain text.
CLAUSE_LIST_MIN = 90
# A word before a full stop that does not end a sentence: "e.g. Acme", "Inc. The",
# "No. 4", "Jan. 15". A single letter ("J. Smith", "U.S.") is also never a break.
_NOT_A_SENTENCE_END = {
    "e.g", "i.e", "inc", "llc", "l.l.c", "ltd", "co", "corp", "no", "nos", "vs",
    "approx", "st", "mr", "ms", "mrs", "dr", "sec", "art", "para", "fig", "u.s",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov",
    "dec"}
_WORD_BEFORE = re.compile(r"([A-Za-z][A-Za-z.]*)$")
_OPENS, _CLOSES = "([{", ")]}"
# A quotation, which is never split: "...", “...”, or '...' opened after a space or
# bracket and closed before one -- so the apostrophe in "Borrower's" is not a quote.
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”|(?<![\w\'])\'[^\']+\'(?![\w])')


def _abbreviation_before(s, i):
    m = _WORD_BEFORE.search(s[:i])
    if not m:
        return False
    word = m.group(1).lower()
    return word in _NOT_A_SENTENCE_END or len(word.replace(".", "")) == 1


def _clause_end(clause):
    """The clause without its closing ';' or '.', unless the '.' ends 'Inc.'."""
    clause = clause.strip().rstrip(";").rstrip()
    if clause.endswith(".") and not clause.endswith("..") \
            and not _abbreviation_before(clause, len(clause) - 1):
        clause = clause[:-1].rstrip()
    return clause


def clause_lines(text):
    """A long term's clauses, one per line; [text] when it is short or one clause.

    Splits at "; ", " -- ", ", PLUS " (the record's capitalised conjunction, which
    the next line keeps) and ". " before a capital, a digit or "$", never inside
    brackets or a quotation, after a decimal (2.00% has no space) or after an
    abbreviation. Each line keeps its words; only a trailing ";" or "." goes, and
    its first letter is capitalised.
    """
    s = str(text or "").strip()
    if len(s) < CLAUSE_LIST_MIN:
        return [s]
    quoted = set()
    for m in _QUOTED.finditer(s):
        quoted.update(range(m.start(), m.end()))
    parts, start, depth, i = [], 0, 0, 0
    while i < len(s):
        ch = s[i]
        if ch in _OPENS:
            depth += 1
        elif ch in _CLOSES:
            depth = max(0, depth - 1)
        cut = 0
        if depth == 0 and i not in quoted:
            if s.startswith("; ", i):
                cut = 2
            elif s.startswith(" -- ", i):
                cut = 4
            elif s.startswith(", PLUS ", i):
                cut = 2
            elif (ch == "." and s.startswith(". ", i)
                  and re.match(r"\s*[A-Z0-9$]", s[i + 2:])
                  and not _abbreviation_before(s, i)):
                cut = 2
        if cut:
            parts.append(s[start:i + (1 if ch == "." else 0)])
            i += cut
            start = i
            continue
        i += 1
    parts.append(s[start:])
    lines = [c for c in (_clause_end(p) for p in parts) if c]
    if len(lines) < 2:
        return [s]
    return [c[0].upper() + c[1:] for c in lines]


# A cell in the Deal summary has a bounded size: the first clause as a headline,
# then at most MAX_POINTS clauses as bullets, each cut at HEADLINE_CHARS the way the
# deal record's own headline is cut (at a clause break past character 40, else at a
# word, then " …"). A bracket listing three or more items ("(accounts; inventory;
# equipment)") is lifted out of its line and printed as that line's sub-list. The
# words are never changed: only split, lifted, cut or capitalised. Whatever is cut
# stays readable in full in the cell's box.
HEADLINE_CHARS = 160
MAX_POINTS = 6
LIST_MAX_ITEMS = 8
LIST_ITEM_CHARS = 80
_CUT_AT = re.compile(r",\s|\s[—–-]\s|:\s")
# A cut line ends in "… more", on the line that was cut, so the reader sees which
# line has more; the cell's box holds the whole text.
MORE_MARK = ' <span class="more">… more</span>'
# Words that open the qualification of a line. A line is never cut just before
# one, because the qualification is usually the part a credit reader needs.
_CONTRAST = re.compile(r"\b(but|however|although|though|whereas|yet|except|unless|"
                       r"offset|partly|partially)\b", re.I)


def _mark(html_line):
    """An escaped line whose cut " …" becomes the visible "… more" mark."""
    return html_line[:-2] + MORE_MARK if html_line.endswith(" …") else html_line


def _cut(s, limit):
    """`s` within `limit` characters, cut at a clause break or a word, and whether
    it was cut. The cut never falls inside a bracket or a quotation, so a line
    never ends on an unclosed "(" or "'": a bracket open at the limit is cut
    before, and kept whole in the box."""
    if len(s) <= limit:
        return s, False
    inside = set()
    for m in _QUOTED.finditer(s):
        inside.update(range(m.start() + 1, m.end()))
    opened, open_at = [], {}
    for i, ch in enumerate(s[:limit + 1]):
        if ch in _OPENS:
            opened.append(i)
        elif ch in _CLOSES and opened:
            opened.pop()
        open_at[i] = opened[0] if opened else None
    starts = [m.start() for m in _QUOTED.finditer(s) if m.start() < limit < m.end()]
    starts += [open_at[limit]] if open_at.get(limit) is not None else []

    def free(i):
        return open_at.get(i) is None and i not in inside

    head = s[:limit]
    breaks = [m.start() for m in _CUT_AT.finditer(head) if m.start() > 40 and free(m.start())]
    if starts and min(starts) > 40:
        breaks.append(min(starts))
    if breaks:
        end = max(breaks)
    else:
        spaces = [i for i, ch in enumerate(head) if ch == " " and i > 0 and free(i)]
        end = spaces[-1] if spaces else head.rfind(" ")
    if _CONTRAST.search(s[end:]) and len(s) <= 2 * limit:
        return s, False
    return s[:end].rstrip(" ,;:") + " …", True


def _top_level_split(s, sep):
    """`s` split at `sep` outside any bracket."""
    parts, start, depth = [], 0, 0
    for i, ch in enumerate(s):
        if ch in _OPENS:
            depth += 1
        elif ch in _CLOSES:
            depth = max(0, depth - 1)
        elif depth == 0 and s.startswith(sep, i):
            parts.append(s[start:i])
            start = i + len(sep)
    parts.append(s[start:])
    return parts


def _lift_list(line):
    """A line without its first top-level bracket that lists three or more items
    ("; " twice), and those items; the line unchanged and [] when it has none."""
    depth, opened = 0, None
    for i, ch in enumerate(line):
        if ch == "(":
            if depth == 0:
                opened = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                items = [x.strip() for x in _top_level_split(line[opened + 1:i], "; ")]
                if len(items) >= 3:
                    rest = line[:opened].rstrip() + " " + line[i + 1:].lstrip()
                    rest = re.sub(r"\s+,", ",", re.sub(r"\s{2,}", " ", rest)).strip()
                    return rest, [x[0].upper() + x[1:] for x in items if x]
    return line, []


def headline_points(text):
    """A cell's text as lines -- [{"text", "items"}], the first the headline -- and
    whether anything was cut (never: the Deal summary prints the whole text).

    Every clause is kept and printed in full: the first as the headline, the rest as
    bullets, a bracket list lifted under its line. Nothing is cut or hidden behind a
    click, so a cell's box holds only its sources. A short value, or one with a
    single clause and no bracket list, comes back as it was, one line.
    """
    s = str(text or "").strip()
    lines = []
    for clause in clause_lines(s):
        words, items = _lift_list(clause) if len(s) >= CLAUSE_LIST_MIN else (clause, [])
        lines.append({"text": words, "items": items})
    return lines, False


def headline_cell(text, first=None, escape=True):
    """A cell's text as a headline line (div.hl) with its points as bullets
    (ul.reclines.clauses), a bracket list nested under its line; or as it was when
    it is one plain line. When anything was cut, a muted line under it says the
    full text is in the cell's box -- the caller puts it there.

    `first` wraps the headline -- the cell's trace or source link sits there, and
    the cell is the control, so a click anywhere in it still opens the box.
    """
    lines, cut = headline_points(text)
    plain = esc if escape else str

    def e(x):
        return _mark(plain(x))
    head = e(lines[0]["text"])
    head = first(head) if first else head
    if len(lines) == 1 and not lines[0]["items"] and not cut:
        return head
    return (f'<div class="hl">{head}{_sub_list(lines[0]["items"], e)}</div>'
            + _point_list(lines[1:], e))


def _sub_list(items, e):
    return ('<ul class="reclines clauses items">' + "".join(f"<li>{e(x)}</li>" for x in items)
            + "</ul>") if items else ""


def _point_list(lines, e):
    return ('<ul class="reclines clauses">'
            + "".join(f'<li>{e(x["text"])}{_sub_list(x["items"], e)}</li>' for x in lines)
            + "</ul>") if lines else ""




def full_text_box(text):
    """The words a cell's box adds when the cell was cut: the value in full."""
    return "\n\nFull text: " + str(text or "").strip()


def usd(v):
    """Money the way the memo writes it: whole dollars, negatives in brackets.
    A negative that rounds to zero prints (0), keeping the sign the reader
    needs — a flat 0 says the month was even, and it was not."""
    if v is None:
        return "&mdash;"
    n = round(v)
    s = f"{abs(n):,}"
    return f"({s})" if (n < 0 or (n == 0 and v < 0)) else s


def dollars(v):
    """Money that stands on its own, outside a table.

    A table says "US$" once in its corner header, so its cells are bare. A teaser or
    a chip has no header above it, and "17,721,846 funded" leaves the reader to
    assume the unit -- on a borrower whose model is kept in thousands that assumption
    is wrong by a factor of a thousand. So anything printed away from a table carries
    its sign.
    """
    if v is None:
        return "&mdash;"
    s = usd(v)
    return f"({'$'}{s[1:-1]})" if s.startswith("(") else f"${s}"


def pct(v, digits=1):
    """A CHANGE as a percentage: the sign travels with it."""
    if v is None:
        return "&mdash;"
    return f"{'+' if v >= 0 else ''}{v * 100:.{digits}f}%"


def share(v, digits=1):
    """A SHARE as a percentage: 98.0%, never +98.0%."""
    if v is None:
        return "&mdash;"
    return f"{v * 100:.{digits}f}%"


def ratio(v):
    return "&mdash;" if v is None else f"{v:.2f}&times;"


def by_unit(value, unit, sign=True):
    """One value the way its own unit says to print it."""
    u = (unit or "").strip().lower()
    if value is None:
        return "&mdash;"
    if u in ("ratio", "x"):
        return ratio(value)
    if u in ("%", "pct", "percent"):
        return share(value)
    if u == "days":
        return f"{round(value):,} days"
    if u == "months":
        return f"{value:.1f} months"
    return dollars(value) if sign else usd(value)


def fig_text(f, sign=False):
    """A figure as the memo prints it. `sign` puts the dollar sign on money, for a
    column that mixes money with multiples -- a bare 2,000,000 beside a 2.75x reads
    as another multiple."""
    u = (f.get("unit") or "").lower()
    if u in ("ratio", "x"):
        return ratio(f.get("value"))
    if u in ("%", "pct", "percent"):
        return pct(f.get("value"))
    if u == "days":
        return "&mdash;" if f.get("value") is None else f"{round(f['value']):,} days"
    if u == "months":
        return "&mdash;" if f.get("value") is None else f"{f['value']:.1f} months"
    return dollars(f.get("value")) if sign else usd(f.get("value"))


def _model_hops(payload, sheet):
    """One hop to the run's own workbook, for a header whose figures are read off it."""
    links = payload.get("links") or {}
    name = os.path.basename(str(links.get("model_path_in_store") or ""))
    t = SEP.join([f"Our model: {name}" if name else "Our model"] + ([sheet] if sheet else []))
    return [{"t": t, "h": _web_url(links.get("model_url")), "m": True,
             "n": "Our model" + (f", {sheet}" if sheet else ""), "f": name or "Our model"}]


def hops_attr(f):
    """The `data-hops` payload the trace box reads: one entry per hop, each with the
    text a MEMO READER can act on and its link, or a null link when the store did
    not resolve. Never a guessed URL."""
    return esc(json.dumps(hop_list(f.get("hops") or []), sort_keys=True))


# Files that are OURS, not the borrower's: the working records this monitor keeps
# beside the model. A reader of the memo knows the deal's documents and knows
# nothing about these, so a hop naming one answers nothing -- the hop's own
# upstream document is the answer, and where there is none the memo says what the
# hop stands for instead of naming the file.
_INTERNAL_FILE = re.compile(
    r"^(covenant-spec|deal-context|collateral-map|budget-map|source-map|"
    r"restatements|borrower-config|certified-values.*|perf-views.*|"
    r"covenant-compliance.*|budget-vs-actual.*|three-statement-analysis.*|"
    r"ap-ar-aging.*|revenue-quality.*)\.json$", re.I)
_INTERNAL_WORDS = "the deal's own record of this term, kept with the monitoring files"


def _web_url(value):
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        return None
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ("http", "https") and parsed.netloc else None
    except ValueError:
        return None


# A source line in the trace box names the file the way the reader knows it -- its
# own short name -- then where in it: the sheet and the cell, or the page and the
# line. The folder path, the store's own label and the engine's status words stay
# out of it: none of them helps a reader find the figure.
SEP = " \u00b7 "
_NOT_FOUND = "location in file not found"
_FILE_NOT_FOUND = "Borrower's file not found"
_SPREADSHEET = re.compile(r"\.(xlsx|xlsm|xlsb|xls|csv)$", re.I)
_PERIOD = re.compile(r"(\d{4})-(\d{2})")


def _ours(ref):
    """Whether a hop names our own working file -- the model, a budget reshaped for
    it, a monitor record -- rather than a document the borrower sent. The results
    folder holds both; the borrower's documents sit in its `_docs` folder. A
    borrower-certified figure, and a source that could not be located, are never
    ours: our own files are always found."""
    path = "/" + str(ref.get("path_in_store") or "").replace("\\", "/")
    if ref.get("kind") == "certified-transcription":
        return False
    if ref.get("store"):
        return ref.get("store") == "store" and "/_docs/" not in path
    return path == "/" and not ref.get("unlocated_reason")


def _place(ref):
    """Where in its file a hop points, in the reader's words: the cell, or the page
    and the section or header it sits under ("p.1, AMORTIZATION CHANGE"). Never a
    quote: a reader who doubts the figure opens the document at that page, so the
    line points there rather than repeating a line from it. A hop the source map
    could not place says so; a hop naming the whole file says nothing."""
    if ref.get("cells"):
        cells = str(ref["cells"])
        return ("cells " if ("," in cells or ":" in cells) else "cell ") + cells
    if ref.get("page") is not None:
        section = " ".join(str(ref.get("section") or "").split())
        return f"p.{ref['page']}" + (f", {section}" if section else "")
    if ref.get("status") == "unresolved" or ref.get("unlocated_reason"):
        return _NOT_FOUND
    return ""


def _months(periods):
    """Periods as months a reader scans: `2026-04..2026-06` and its neighbours read
    `Apr\u2013Jun 2026`; a period that is not a month prints as given."""
    months, other = set(), []
    for p in periods:
        found = _PERIOD.findall(str(p or ""))
        if len(found) in (1, 2) and _PERIOD.fullmatch(str(p).split("..")[0]):
            (y0, m0), (y1, m1) = found[0], found[-1]
            a, b = int(y0) * 12 + int(m0) - 1, int(y1) * 12 + int(m1) - 1
            months.update(range(a, b + 1) if 0 <= b - a < 240 else (a, b))
        elif p and str(p) not in other:
            other.append(str(p))
    runs, ordered = [], sorted(months)
    for m in ordered:
        if runs and m == runs[-1][1] + 1:
            runs[-1][1] = m
        else:
            runs.append([m, m])

    def word(m, year=True):
        return MONTH_ABBR[m % 12] + (f" {m // 12}" if year else "")
    out = [word(a) if a == b else
           f"{word(a, a // 12 != b // 12)}\u2013{word(b)}" for a, b in runs]
    return ", ".join(out + other)


# A ref names the input it supplies by the model row it reads, or -- for a
# budget or a definition -- by the engine's key for it. The key prints as words.
_ACRONYMS = {"ebitda": "EBITDA", "ttm": "TTM", "ytd": "YTD", "capex": "capex"}


def _input_name(label):
    """The input a hop supplies, in the reader's words, or None."""
    text = " ".join(str(label or "").split())
    if not text:
        return None
    if "_" in text or text == text.lower():
        words = [_ACRONYMS.get(w.lower(), w) for w in text.replace("_", " ").split()]
        text = " ".join(words)
        text = text[0].upper() + text[1:]
    return text


def _file_hop(ref, label=None):
    """One source as a line before merging: who holds it, its name, where in it, and
    the input it supplies (`label`, printed when a figure has more than one)."""
    path = str(ref.get("path_in_store") or "").replace("\\", "/")
    name = os.path.basename(path)
    ours = _ours(ref)
    place = _place(ref)
    if ref.get("kind") == "certified-transcription":
        name = "Borrower-certified value: " + (name or "source file not identified")
    elif ours:
        name = ("Our model: " if not name or _SPREADSHEET.search(name)
                else "Our records: ") + (name or "the model")
    elif not name:
        name = _FILE_NOT_FOUND
        place = "" if place == _NOT_FOUND else place
    # On a spreadsheet only a sheet names a place; a `section` there is an engine's word.
    # With a page, the section prints beside the page (`_place`), so not here too.
    where = ref.get("sheet") or (ref.get("section") if path and not _SPREADSHEET.search(path)
                                 and ref.get("page") is None else None)
    return {"_file": (bool(ours), name, str(where or ""), _web_url(ref.get("url"))),
            "_place": place, "_period": ref.get("period"), "_path": path, "_label": label}


def hop_list(hops):
    """Trace hops as the box prints them: one line per distinct file, the borrower's
    own document first and our model after it (`m: true`, printed greyed). A line
    links where the file has a web address and is plain text where it has none."""
    out = []
    for h in hops:
        if not isinstance(h, dict):
            continue
        name = os.path.basename(str(h.get("path_in_store") or ""))
        label = _input_name(h.get("label"))
        ups = [_file_hop(u, label) for u in (h.get("upstream") or []) if isinstance(u, dict)]
        if _INTERNAL_FILE.match(name):
            # The document this record was distilled FROM is the hop a reader can
            # act on. A record with none says what it stands for.
            out.extend(ups or [{"t": _INTERNAL_WORDS, "h": None}])
        else:
            out.extend(ups + [_file_hop(h, label)])
        for coverage in h.get("coverage") or []:
            status = coverage.get("status")
            if status == "unmapped":
                out.append({"t": f"{coverage['period']}: no package mapping recorded", "h": None})
            elif status == "dependency_missing":
                out.append({"t": f"{coverage['period']}: missing dependency mapping \u2014 "
                            + ", ".join(coverage.get("missing_sheets") or []), "h": None})
        if h.get("coverage_error"):
            out.append({"t": "Mapping coverage unavailable: " + str(h["coverage_error"]), "h": None})
    return collapse_hops(out)


def _join_places(places):
    """Several places in one file as one phrase: its cells as one list, then any
    page, then -- once -- that some lines could not be placed."""
    cells, others, missing = [], [], False
    for p in places:
        if p == _NOT_FOUND:
            missing = True
        elif p.startswith("cell"):
            for c in p.split(" ", 1)[1].split(","):
                if c.strip() and c.strip() not in cells:
                    cells.append(c.strip())
        elif p and p not in others:
            others.append(p)
    named = ([("cells " if len(cells) > 1 or ":" in cells[0] else "cell ") + ", ".join(cells)]
             if cells else []) + others
    if missing:
        named.append(f"other lines: {_NOT_FOUND}" if named else _NOT_FOUND)
    return ", ".join(named)


def _labelled(label, text, ours):
    """A line prefixed with the input it supplies: `Revenue: monthly.xlsx ...`, and
    for our own files `Revenue in our model: ...`."""
    if not label:
        return text
    for said in ("Our model: ", "Our records: "):
        if ours and text.startswith(said):
            return f"{label} in {said[:-2].lower()}: {text[len(said):]}"
    return f"{label}: {text}"


def _month_series(hops):
    """The borrower's monthly files, read at one place for one input, as one heading
    and a link per month -- also where the place could not be found in any of them.
    A figure read over twelve months otherwise prints twelve lines that differ only
    in their month. Returns (series by its first hop, every hop a series took)."""
    groups, order = {}, []
    for h in hops:
        ours, name, where, link = h.get("_file") or (True, None, None, None)
        if ours or not link or not h.get("_period"):
            continue
        key = (h.get("_label"), name, where, h["_place"])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(h)
    series, taken = {}, set()
    for key in order:
        g = groups[key]
        links = list(dict.fromkeys(h["_file"][3] for h in
                                   sorted(g, key=lambda h: str(h["_period"]))))
        if len(links) < 2:
            continue
        label, name, where, place = key
        months = []
        for link in links:
            periods = [h["_period"] for h in g if h["_file"][3] == link]
            # each month's link names its own file and place on hover; the box sorts
            # by `p` and folds in a file read for the same input at another place
            months.append({"t": _months(periods), "h": link, "p": max(map(str, periods)),
                           "f": SEP.join([p for p in (name, where, _bare_place(place)) if p])})
        span = _months([h["_period"] for h in g])
        if place.startswith(("cell", "p.")):
            said = f"{(where + ' ') if where else ''}{place} in each month\u2019s {name}"
        else:
            said = SEP.join([f"each month\u2019s {name}"] + [p for p in (where, place) if p])
        head = f"{label}, {span}: {said}" if label else f"{span}: {said}"
        series[id(g[0])] = {"t": head, "h": None, "months": months,
                            "i": label or g[0].get("_input") or "",
                            "c": _bare_place(place)}
        taken.update(id(h) for h in g)
    return series, taken


def _month_set(period):
    """The months a period covers, to tell whether two hops were read for the same one."""
    found = _PERIOD.findall(str(period or ""))
    if len(found) in (1, 2):
        (y0, m0), (y1, m1) = found[0], found[-1]
        return set(range(int(y0) * 12 + int(m0), int(y1) * 12 + int(m1) + 1))
    return {str(period or "")}


def _tell_apart(hops):
    """Two different files with the same short name, read for the same month, would
    merge into one line with their places combined. Name each by as much of its
    folder path as tells it apart (`Restated/Financials.xlsx`). The same name in
    different months is the borrower's monthly file and keeps one line."""
    files = [h for h in hops if h.get("_file") and h.get("_path")]
    renamed = []
    for h in files:
        parts = h["_path"].split("/")
        others = {o["_path"] for o in files
                  if o["_file"][:2] == h["_file"][:2] and o["_path"] != h["_path"]
                  and _month_set(o["_period"]) & _month_set(h["_period"])}
        if not others:
            continue
        n = 2
        while n < len(parts) and any(o.split("/")[-n:] == parts[-n:] for o in others):
            n += 1
        name = h["_file"][1]
        renamed.append((h, name[:len(name) - len(parts[-1])] + "/".join(parts[-n:])))
    for h, name in renamed:
        h["_file"] = (h["_file"][0], name) + h["_file"][2:]
    return hops


def collapse_hops(hops):
    """One line per distinct file: the months a file was read for merge into its
    line, and its places merge with them. Sentences that stand where a file would
    print once each. Our own files go last.

    A figure worked out from more than one input names, on each line, the input
    that file supplies, so two cells of one file print as two lines. One input read
    from the same place in each month's file prints as one heading over its months'
    links."""
    hops = _tell_apart(hops)
    if len({h.get("_label") for h in hops if h.get("_file")} - {None}) < 2:
        hops = [dict(h, _label=None, _input=h.get("_label")) if h.get("_file") else h for h in hops]
    series, taken = _month_series(hops)
    groups, order = {}, []
    for h in hops:
        if id(h) in series:
            key = ("series", id(h))
            groups[key] = [series[id(h)]]
            order.append(key)
            continue
        if id(h) in taken:
            continue
        key = (h["_file"] + (h.get("_label"),)) if h.get("_file") else (None, h.get("t"), h.get("h"))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(h)
    out = []
    for key in sorted(order, key=lambda k: k[0] is True):
        g = groups[key]
        if key[0] == "series":
            out.append(g[0])
            continue
        if key[0] is None:
            out.append({"t": key[1], "h": _web_url(key[2])})
            continue
        ours, name, where, link, label = key
        places = {}
        for x in g:
            places.setdefault(x["_place"], []).append(x["_period"])
        parts = [name] + ([where] if where else [])
        if ours:
            # The model's cells already say which months they hold.
            place = _join_places(places)
            parts.append(place or _months(places.get("", [])))
        else:
            # The borrower sends one file a month: the months say which files, the
            # places say where in each. Places read for the same months share them.
            by_months = {}
            for place, periods in places.items():
                by_months.setdefault(_months(periods), []).append(place)
            if len(by_months) == 1:
                months, ps = next(iter(by_months.items()))
                parts.extend([_join_places(ps), months])
            else:
                parts.append("; ".join(
                    f"{_join_places(ps)} ({months})" if _join_places(ps) and months
                    else _join_places(ps) or months for months, ps in by_months.items()))
        parts = [p for p in parts if p]
        hop = {"t": _labelled(label, SEP.join(parts), ours), "h": link}
        hop.update(_source_fields(ours, name, where, label, places, link))
        if ours:
            hop["m"] = True
        out.append(hop)
    return out


# The trace box's SOURCES block prints one line per borrower file: a short name a
# reader recognises on the left, the cells each input was read from on the right,
# and the exact file name on hover. Our own model prints as one greyed line per
# sheet with its cells month by month. These fields carry that; `t` stays the
# whole sentence for anything that reads the hop as text.
_NAMED_DOCS = [
    (re.compile(r"credit[ _-]*agreement|facility[ _-]*agreement|loan[ _-]*agreement", re.I),
     "Credit agreement"),
    (re.compile(r"amendment", re.I), "Amendment"),
    (re.compile(r"compliance[ _-]*cert", re.I), "Compliance certificate"),
    (re.compile(r"\bic[ _-]*memo|investment[ _-]*committee", re.I), "IC memo"),
    (re.compile(r"budget", re.I), "Budget"),
]


def _month_word(period):
    found = _PERIOD.fullmatch(str(period or ""))
    if not found or not 1 <= int(found.group(2)) <= 12:
        return None
    return f"{MONTH_ABBR[int(found.group(2)) - 1]} {found.group(1)}"


def short_file_name(name, periods=(), one_file=False):
    """A borrower file as the SOURCES line names it: a monthly reporting
    spreadsheet by its month ("Jun 2026 package"), a named document by what it is
    ("Credit agreement"), anything else by its own name without the extension.

    A line with no link can stand for one file name in several month folders, and
    then names their span ("May–Jun 2026 packages"). A line whose one link
    covers several months is one file (`one_file`) and keeps its own name."""
    months = sorted({p for p in periods if _month_word(p)})
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(name or "")).strip()
    for pattern, said in _NAMED_DOCS:
        if pattern.search(stem):
            return said + (f", {_month_word(months[0])}" if len(months) == 1
                           and said == "Compliance certificate" else "")
    if _SPREADSHEET.search(str(name or "")) and months:
        if len(months) == 1:
            return f"{_month_word(months[0])} package"
        if not one_file:
            return f"{_months(months)} packages"
    words = " ".join(stem.replace("_", " ").split())
    return (words[:1].upper() + words[1:]) if words else "Source file"


def _bare_place(place):
    """A place without its noun: `cell B6` and `cells B5, B6` print as `B6`, `B5, B6`."""
    place = (place or "").replace(f"other lines: {_NOT_FOUND}", "some cells not identified")
    place = re.sub(r"(^|, )cells? (?=[A-Z]{1,3}\d)", r"\1", place)
    return place.replace(_NOT_FOUND, "cell not identified")


def _cell_range(cells):
    """Cells of one column on adjacent rows as one range: W7, W8 -> W7:W8."""
    parsed, out = [], []
    for c in cells:
        m = re.fullmatch(r"([A-Z]{1,3})(\d+)", c)
        if not m:
            return ", ".join(cells)
        parsed.append((m.group(1), int(m.group(2))))
    parsed.sort(key=lambda x: (len(x[0]), x[0], x[1]))
    for col, row in parsed:
        if out and out[-1][0] == col and out[-1][2] == row - 1:
            out[-1][2] = row
        else:
            out.append([col, row, row])
    return ", ".join(f"{c}{a}" if a == b else f"{c}{a}:{c}{b}" for c, a, b in out)


def _source_fields(ours, name, where, label, places, link=None):
    """The SOURCES line fields for one collapsed hop (see `short_file_name`)."""
    periods = [p for ps in places.values() for p in ps if p]
    fields = {"f": SEP.join([p for p in (name, where) if p])}
    if ours:
        title = re.sub(r"^(Our model|Our records|Borrower-certified value): ", "", name or "")
        fields["f"] = SEP.join([p for p in (title, where) if p])
        head = "Our records" if (name or "").startswith("Our records") else "Our model"
        fields["n"] = head + (f", {where}" if where else "")
        by_month = []
        for place, ps in places.items():
            for p in sorted({p for p in ps if p}, reverse=True) or [None]:
                by_month.append([_month_word(p) or (_months([p]) if p else ""), _bare_place(place)])
        fields["cp"] = by_month
        return fields
    if (name or "").startswith("Borrower-certified value: "):
        fields["f"] = name[len("Borrower-certified value: "):]
        fields["n"] = "Borrower-certified value"
    else:
        fields["n"] = short_file_name(name, periods, one_file=bool(link))
    fields["c"] = _bare_place(_join_places(list(places)))
    if label:
        fields["i"] = label
    months = sorted({p for p in periods if _month_word(p)})
    if months:
        fields["p"] = months[-1]
    return fields


# The file kinds SharePoint opens in an Office viewer, and the prefix each one
# answers on. This table and the two URL shapes below are the same rule as
# `store_url` in lib/monitor_lib.py; they are written twice because this
# engine takes no import outside the standard library and reads its url_base
# from the payload rather than from the store catalog.
_OFFICE_VIEWER = {
    ".xlsx": ":x:", ".xlsm": ":x:", ".xlsb": ":x:", ".xls": ":x:", ".csv": ":x:",
    ".docx": ":w:", ".doc": ":w:",
    ".pptx": ":p:", ".ppt": ":p:",
    ".pdf": ":b:",
}


def store_url(store, path_in_store, stores):
    """The link for one ref, joined the ONE way the payload joins it: the envelope's
    own `stores[<store>].url_base` plus the ref's path. A ref whose store is not in
    the envelope gets no link and is named in plain text instead.

    The link OPENS the file. A plain path URL to a document library makes the
    browser fetch the bytes, so a reader tracing a figure to its workbook got the
    file in their Downloads folder rather than the sheet on their screen.
    """
    if not store:
        return None
    entry = (stores or {}).get(store)
    if not isinstance(entry, dict) or not entry.get("url_base"):
        return None
    base = str(entry["url_base"]).rstrip("/")
    tail = [s for s in str(path_in_store or "").replace("\\", "/").split("/") if s]

    # https://host + /sites/<site> + /<library> + /<the rest of the base>
    m = re.match(r"^(https?://[^/]+)(/sites/[^/]+)/([^/]+)/?(.*)$", base)
    if not m or not tail:
        url = base
        for seg in tail:
            url += "/" + quote(seg, safe="")
        return url
    # SharePoint's own addresses come encoded ("Shared%20Documents"); decode them
    # so the quote below encodes once.
    host, site, library, inside = (unquote(g) for g in m.groups())
    parts = [p for p in inside.split("/") if p] + tail
    viewer = _OFFICE_VIEWER.get(os.path.splitext(parts[-1])[1].lower())
    if viewer and ".record" in parts:
        # Opening a record copy in Office re-saves it and stops the next review;
        # open the same-named file at the top of the borrower's folder instead.
        parts = parts[:parts.index(".record")] + parts[-1:]
    server_rel = site + "/" + library + "/" + "/".join(parts)

    if viewer:
        return host + "/" + viewer + "/r" + quote(server_rel, safe="/") + "?web=1"
    parent = site + "/" + library
    if parts[:-1]:
        parent += "/" + "/".join(parts[:-1])
    return (host + site + "/" + quote(library, safe="") + "/Forms/AllItems.aspx"
            + "?id=" + quote(server_rel, safe="")
            + "&parent=" + quote(parent, safe=""))


def relink(node, stores):
    """Preserve supplied links except exact legacy plain paths; fill missing links.

    Unsafe schemes never become document links. No machine-root fallback exists.
    """
    if isinstance(node, list):
        for item in node:
            relink(item, stores)
    elif isinstance(node, dict):
        if "url" in node and node.get("store"):
            built = store_url(node.get("store"), node.get("path_in_store"), stores)
            supplied = _web_url(node.get("url"))
            entry = (stores or {}).get(node["store"])
            base = entry.get("url_base") if isinstance(entry, dict) else None
            path = node.get("path_in_store")
            if base and path:
                parts = [p for p in str(path).replace("\\", "/").split("/") if p]
                plain = str(base).rstrip("/") + "".join("/" + quote(p, safe="") for p in parts)
                # Only the old deterministic join is replaceable; signed/exact URLs stay intact.
                if supplied == plain and not urlsplit(supplied).query and not urlsplit(supplied).fragment:
                    supplied = None
            node["url"] = supplied or _web_url(built)
            if "linked" in node:
                node["linked"] = bool(node["url"])
        for value in node.values():
            relink(value, stores)
    return node


def refs_to_hops(refs, stores):
    """Raw `source_ref` entries as trace hops, with their links resolved.

    A block the payload carries as refs rather than as figures (the stress
    arithmetic, the aging export) still has to answer when clicked, so its refs are
    resolved here through the envelope's store table -- the same join, so the same
    link the figures already carry.
    """
    hops = []
    for r in (refs or []):
        if not isinstance(r, dict):
            continue
        h = {k: r.get(k) for k in ("store", "path_in_store", "sheet", "row", "label",
                                   "cells", "section", "period", "page", "quote", "status",
                                   "kind", "unlocated_reason", "coverage", "coverage_error") if r.get(k) is not None}
        h["url"] = r.get("url") or store_url(r.get("store"), r.get("path_in_store"),
                                             stores)
        ups = []
        for u in (r.get("upstream") or []):
            if not isinstance(u, dict):
                continue
            uu = {k: u.get(k) for k in ("store", "path_in_store", "sheet", "section",
                                        "cells", "page", "quote", "period", "status",
                                        "kind", "unlocated_reason")
                  if u.get(k) is not None}
            uu["url"] = u.get("url") or store_url(u.get("store"),
                                                  u.get("path_in_store"), stores)
            ups.append(uu)
        h["upstream"] = ups
        hops.append(h)
    return hops


# ---------------------------------------------------------------- plain trace text
# What an engine writes for its own record and what a memo reader can act on are not
# the same sentence. A module's `calc` note is written in the engine's shorthand --
# `model:sum(...)`, a spec's own key path, a figure in scientific notation -- and
# printed into a trace box it reads as a fault in the tool rather than an answer to
# "where did this number come from". The figures are untouched; only the words are.
_SCI = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)[eE]([+-]?\d+)")
_MODEL_SUM = re.compile(r"model:sum\(([^)]*)\)")
_MODEL_ONE = re.compile(r"model:'([^']*)'|model:([A-Za-z][\w ,&./%()-]*)")
_SPEC_REF = re.compile(r"\s*\((?:threshold )?per covenant-spec [^)]*\)")
_WINDOW = re.compile(r"summed (\w+ \d{4})\.\.(\w+ \d{4}) \((\d+) mo\)")
_TEST = re.compile(r";?\s*test:\s*(max_ratio|min_ratio|min_coverage|min_level|max_level)\s*"
                   r"(-?[\d.,]+)\s*(<=|>=|<|>)\s*(-?[\d.,]+)")
_PRIMITIVE_WORDS = {"max_ratio": "must not exceed", "max_level": "must not exceed",
                    "min_ratio": "must be at least", "min_coverage": "must be at least",
                    "min_level": "must be at least"}


def _plain_number(m):
    v = float(f"{m.group(1)}e{m.group(2)}")
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.4g}"


def _expand_sums(s):
    """`model:sum(a, b)` as "a plus b" -- scanned rather than matched, because a row
    is called "EBITDA (Covenant Bridge)" and a regex stopping at the first bracket
    swallows the row next to it."""
    out, i = [], 0
    while True:
        j = s.find("model:sum(", i)
        if j < 0:
            out.append(s[i:])
            return "".join(out)
        out.append(s[i:j])
        k, depth = j + len("model:sum("), 1
        while k < len(s) and depth:
            depth += (s[k] == "(") - (s[k] == ")")
            k += 1
        out.append(_plain_list(s[j + len("model:sum("):k - 1]))
        i = k


def _plain_list(inner):
    parts, depth, cur = [], 0, []
    for ch in inner:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip()); cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return parts[0] if parts else inner
    return ", ".join(parts[:-1]) + " plus " + parts[-1]


def plain_calc(text):
    """One engine `calc` note as a sentence a memo reader can read."""
    s = str(text or "")
    if not s:
        return s
    # Figures first: the test clause below reads its two numbers, and it cannot read
    # them while they are still written 2.96262e+06.
    s = _SCI.sub(_plain_number, s)
    s = _SPEC_REF.sub(" (the level the loan agreement sets)", s)
    s = _expand_sums(s)
    s = _MODEL_ONE.sub(lambda m: (m.group(1) or m.group(2) or "").strip(), s)
    s = _WINDOW.sub(lambda m: f"added up over the {m.group(3)} months to {m.group(2)}", s)
    s = _TEST.sub(lambda m: f". The test: {m.group(2)} "
                            f"{_PRIMITIVE_WORDS.get(m.group(1), 'against')} {m.group(4)}", s)
    s = re.sub(r"\[([^\[\]]*)\]\s*/\s*\[([^\[\]]*)\]",
               lambda m: f"{m.group(1).strip()}, divided by {m.group(2).strip()}", s)
    s = s.replace("actual ", "Our figure ").replace("  ", " ")
    return s.strip()


def mth(text):
    """A trace attribute: the engine's note, said plainly, escaped for HTML."""
    return esc(plain_calc(text))


def trc(f, text=None, sign=False):
    """A computed figure's invisible trace span. Never an anchor: a host page
    restyles and navigates real links, and nothing traceable in this memo is
    allowed to look like one."""
    return (f'<span class="trc" data-calc="{mth(f.get("calc"))}" '
            f'data-hops=\'{hops_attr(f)}\'>{text or fig_text(f, sign)}</span>')


def trc_raw(text, calc, hops=None, steps=None, full=None):
    """A traced figure the payload carries as a block rather than as a figure leaf.
    `full` is a cut cell's whole value, which the box prints after the method."""
    box = mth(calc) + (esc(full_text_box(full)) if full else "")
    attrs = [f'data-calc="{box}"']
    if steps:
        attrs.append("data-steps='" + esc(json.dumps(steps, sort_keys=False)) + "'")
    attrs.append("data-hops='" + esc(json.dumps(hops or [], sort_keys=True)) + "'")
    return f'<span class="trc" {" ".join(attrs)}>{text}</span>'


def srclink(ref, text, stores, detail=None, full=None):
    """A DIRECT-SOURCE figure or citation: the file it came from, and its link.

    Nothing here looks like a hyperlink -- the span carries the link and the
    container is the control -- and a ref whose store the envelope does not carry
    renders as `srcmiss`: named, no link, still answering when clicked. `full` is
    the whole text of a cell that was cut, which the box prints last.
    """
    if not isinstance(ref, dict):
        return text
    url = ref.get("url") or store_url(ref.get("store"), ref.get("path_in_store"),
                                      stores)
    bits = []
    for key in ("section", "sheet", "page", "cells"):
        if ref.get(key) is not None:
            bits.append(f"{key if key != 'section' else 'section'} {ref[key]}"
                        if key in ("section", "page") else str(ref[key]))
    if detail:
        bits.append(detail)
    # A cited page or cell is where the reader looks; the quote is not repeated.
    quote_text = ("" if ref.get("page") is not None or ref.get("cells") is not None
                  else str(ref.get("quote") or "").strip())
    if quote_text:
        bits.append(quote_text if len(quote_text) <= 220 else quote_text[:217] + "…")
    title = str(ref.get("name") or "the source document")
    # A ref named by its stored address ("source:Deal/06 Monitoring/.../x.xlsx") shows
    # the reader the file name, not the address.
    if re.match(r"(?:source|store):", title):
        title = os.path.basename(title.replace("\\", "/"))
    if bits:
        title += " - " + ", ".join(bits)   # file - place: a source line carries no em-dash
    if full:
        title += full_text_box(full)
    cls = "srclink" if url else "srcmiss"
    href = f' data-href="{esc(url)}"' if url else ""
    file_name = os.path.basename(str(ref.get("path_in_store") or "").replace("\\", "/")) or str(ref.get("name") or "")
    place = ", ".join(([f"p.{ref['page']}"] if ref.get("page") is not None else [])
                      + ([str(ref["cells"])] if ref.get("cells") is not None else [])
                      + ([str(ref["section"])] if ref.get("section") is not None else []))
    said = ", ".join(([detail] if detail else []) + ([quote_text if len(quote_text) <= 220 else quote_text[:217] + "…"]
                                                   if quote_text else []))
    src = {"n": short_file_name(file_name or ref.get("name"), [ref.get("period")]), "c": place,
           "f": SEP.join([p for p in (file_name or str(ref.get("name") or ""), ref.get("sheet")) if p]),
           "q": said + (full_text_box(full) if full else "")}
    # A citation that names no file at all keeps its title as its only line.
    data = f" data-src='{esc(json.dumps(src, sort_keys=True))}'" if (file_name or url) else ""
    return f'<span class="{cls}"{href} title="{esc(title)}"{data}>{text}</span>'


def absent_note(rec):
    """One `absent` record as the memo's own wording. This is what a block with no
    payload entry renders as -- never an empty box."""
    what = esc(rec.get("what") or "This")
    return (f'<p class="small muted"><b>{what} is not shown.</b> '
            f'{esc(rec.get("reason"))}</p>')


def absent_for(payload, section, kinds=None):
    return [a for a in payload.get("absent") or []
            if a.get("section") == section and (kinds is None or a.get("kind") in kinds)]


MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
MONTH_ABBR = [m[:3] for m in MONTHS]


def _pretty_date(iso):
    """A test date the way a memo says it: 30 April 2026, not 2026-04-30."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(iso or "")):
        return iso
    return f"{int(iso[8:10])} {MONTHS[int(iso[5:7]) - 1]} {iso[:4]}"


def _short_date(iso):
    """A test date narrow enough for a column header: 30 Apr 2026."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(iso or "")):
        return iso
    return f"{int(iso[8:10])} {MONTHS[int(iso[5:7]) - 1][:3]} {iso[:4]}"


def _pretty_period(period):
    if not period or not re.fullmatch(r"\d{4}-\d{2}", str(period)):
        return period
    return f"{MONTHS[int(period[5:7]) - 1]} {period[:4]}"


def _pretty_when(v):
    """A month or a day the way a memo says it: May 2026, 8 May 2029."""
    s = str(v or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return _pretty_date(s)
    if re.fullmatch(r"\d{4}-\d{2}", s):
        return f"{MONTHS[int(s[5:7]) - 1]} {s[:4]}"
    return v


def _short(month_label):
    a, y = str(month_label).split()
    return f"{a} {y[-2:]}"


def _month_key(label):
    """"Apr 2025" as something sortable, so a list of months reads in order."""
    parts = str(label or "").split()
    if len(parts) == 2 and parts[0][:3] in MONTH_ABBR and parts[1].isdigit():
        return (int(parts[1]), MONTH_ABBR.index(parts[0][:3]) + 1)
    return (9999, 99)


def _span_words(months):
    """A list of month labels as "Feb–Jun 2026" / "Nov 2025 – Jun 2026"."""
    if not months:
        return ""
    if len(months) == 1:
        return str(months[0])
    a, b = str(months[0]), str(months[-1])
    if a.split()[-1] == b.split()[-1]:
        return f"{a.split()[0]}&ndash;{b}"
    return f"{a} &ndash; {b}"


def figures_by_id(payload):
    out = {}
    for key in sorted(payload.get("sections") or {}):
        for f in (payload["sections"][key].get("figures") or []):
            if f.get("id"):
                out.setdefault(f["id"], f)
    return out


# ============================================================ header producers
def render_title(payload):
    name = payload["sections"]["header"].get("borrower_legal_name") \
        or payload["identity"].get("borrower")
    return (f'{esc(name)} &mdash; Monitoring Report &mdash; '
            f'{esc(_pretty_period(payload["identity"].get("period")))}')


def render_h1(payload):
    name = payload["sections"]["header"].get("borrower_legal_name") \
        or payload["identity"].get("borrower")
    return f'{esc(name)} &mdash; Monthly Monitoring Report'


def render_sub_line(payload, run_date, version):
    """Period, fund and the prepared date — and nothing after the date.

    The run date and version are render-time facts, so they arrive as flags: the
    payload stays free of them and the same period re-renders to the same bytes.
    The version rides in an HTML comment beside the line.
    """
    period = _pretty_period(payload["identity"].get("period"))
    fund = payload["identity"].get("fund")
    made = f"credit-monitoring {version}".replace("--", "- -")           # "--" ends an HTML comment early
    fund_text = f' &bull; Fund: {esc(fund)}' if fund else ''
    return (f'Period: <b>{esc(period)}</b> (latest reporting month)'
            f'{fund_text} &bull; Prepared {esc(run_date)}<!-- {made} -->')


def render_deal_team(payload):
    """The deal team, or nothing at all -- never an empty label."""
    team = [str(n).strip() for n in (payload["sections"]["header"].get("deal_team") or [])
            if str(n).strip()]
    if not team:
        return ""
    said = team[0] if len(team) == 1 else ", ".join(team[:-1]) + " and " + team[-1]
    return f'      <p class="sub" style="margin:6px 0 0">Deal team: {esc(said)}</p>'


TRAJECTORY_WORDS = {"improving": "Improving", "stable": "Stable",
                    "deteriorating": "Deteriorating", "worsening": "Deteriorating"}


def render_pills(payload):
    """The header pills: the house view at a glance.

    The watchlist status with its trajectory — read from deal-context's our_view,
    whose calls are the analyst's own. The banner states the view; the Executive
    summary carries the reasoning. A field the deal context does not carry renders
    no pill rather than a guess.
    """
    view = payload["sections"]["header"].get("our_view") or {}
    pills = []
    watch = str(view.get("watchlist") or "").strip().lower()
    traj = TRAJECTORY_WORDS.get(str(view.get("trajectory") or "").lower())
    said = f' &middot; {esc(traj)}' if traj else ""
    if watch in ("on", "yes", "true"):
        pills.append(f'<span class="pill" data-tone="warning">On watchlist{said}</span>')
    elif watch in ("off", "no", "false"):
        pills.append(f'<span class="badge">Not on watch{said}</span>')
    elif traj:
        pills.append(f'<span class="badge">Trajectory{said}</span>')
    return "".join(pills)


# June reads as the quarter's story, not June's alone: the cadence belongs to the
# calendar, so the renderer sets it and the same period always renders the same way.
QUARTER_END_MONTHS = {3, 6, 9, 12}


def render_update_label(payload):
    """The first summary block's label: monthly, or quarterly at a quarter close."""
    m = re.fullmatch(r"(\d{4})-(\d{2})",
                     str(payload["identity"].get("period") or ""))
    if m and int(m.group(2)) in QUARTER_END_MONTHS:
        return "Quarterly update"
    return "Monthly update"


# =========================================================== overview producers
def _strip_headline(chips):
    """What the month says in one clause, before any chip is read.

    Three states worth telling apart: the borrower certified compliance and our own
    figures agree; it certified compliance and our figures do not reproduce it; or
    there is no certificate to compare against.

    The certificate's own verdict is stated HERE. It led the strip as a second
    large chip beside the agreement's governing chip, and on a borrower whose
    covenants all sit in one section the two chips carried the same word about the
    same section — the reader was asked to tell apart two boxes that agreed.

    The verdict is read over the agreement's TESTS, so an either/or group counts
    once: a certified miss on one leg of a group the other leg satisfies is not a
    certified breach, and read leg by leg it printed "certified as breaching"
    directly above the group's own green "Compliant".
    """
    real = [c for c in chips if not c.get("analytical")]
    certified = [c for c in real if c.get("cert_value") is not None]
    if not certified:
        return " · no compliance certificate read for this month"
    satisfied = ("pass", "at_risk")
    tests = {}
    for c in certified:
        key = c.get("either_or_group") or ("covenant", c.get("id"))
        ok = str(c.get("cert_status") or "").lower() in satisfied
        tests[key] = tests.get(key, False) or ok
    cert_ok = all(tests.values())
    said = ("borrower certified compliant" if cert_ok
            else "borrower certified as breaching")
    off = [c for c in real
           if str(c.get("cert_status") or c.get("status") or "").lower()
           != str(c.get("status") or "").lower()]
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
    tail = ("" if not off else
            f" · {words.get(len(off), len(off))} test"
            + ("s" if len(off) > 1 else "") + " unreconciled")
    return f" · {said}{tail}"


def _chip_name(name):
    """A covenant's name the way a chip says it: the Minimum/Maximum prefix
    dropped where what remains still names the test, sentence case with the
    acronyms kept. The payload has already taken off the either/or-leg tag and
    the parenthetical (memo_payload.covenant_short_name)."""
    words = str(name or "").split()
    if words and words[0].lower() in ("minimum", "maximum") and len(words) >= 3:
        words = words[1:]
    out = []
    for i, w in enumerate(words):
        if w.isupper() and len(w) > 1:
            out.append(w)
        else:
            out.append(w.capitalize() if i == 0 else w.lower())
    return " ".join(out)


def _chip_word(c):
    """The chip's verdict: one word where certificate and model agree, and both
    words where they do not — "Certified pass · model breach" is the whole story
    a reader needs before clicking through."""
    st = str(c.get("status") or "").lower()
    model_word = STATUS_WORD.get(st, str(c.get("status")))
    cert = str(c.get("cert_status") or "").lower()
    if not cert or cert == st:
        return model_word, STATUS_TONE.get(st, "neutral")
    cert_word = STATUS_WORD.get(cert, cert)
    # Certificate and model disagree on the verdict itself: the chip wears the
    # unresolved tone, still to confirm, because neither side's word has been proven yet.
    return (f"Certified {cert_word.lower()} · model {model_word.lower()}",
            "info")


# An either/or group's verdict in the group's own words: a group is compliant or
# it is not, where a single covenant passes or breaches.
GROUP_WORD = {"pass": "Compliant", "at_risk": "Compliant · at-risk",
              "breach": "Breach", "not_evaluable": "Not tested",
              "indeterminate": "Not settled", "unresolved": "Unresolved"}


def render_strip(payload):
    chips = payload["sections"]["covenant_strip"].get("chips") or []
    # The card sits directly under the section's own "Covenant compliance" h2
    # (report-structure.md 1.1); its own heading names the period and verdict
    # instead of repeating that title back at the reader.
    if not chips:
        recs = absent_for(payload, "covenant_strip")
        body = "".join(absent_note(r) for r in recs) or absent_note(
            {"what": "Covenant status", "reason": "no covenant falls due this month."})
        return f'<div class="card cov-strip">{body}</div>'
    # An analytical reading is not a covenant of the loan, so it takes no seat on
    # the front of the memo: a reader counting chips counts the tests the agreement
    # actually has. It is shown in Covenant detail, marked as what it is.
    chips = [c for c in chips if not c.get("analytical")]
    if not chips:
        return ('<div class="card cov-strip">'
                + absent_note({"what": "Covenant status",
                               "reason": "no covenant of the agreement falls due "
                                         "this month."}) + '</div>')
    groups = {}
    for c in chips:
        groups.setdefault(c.get("either_or_group"), []).append(c)
    settled = {str(g.get("id")): g for g
               in (payload["sections"]["covenant_strip"].get("either_or") or [])}

    def chip(c):
        word, tone = _chip_word(c)
        return (f'<a class="covchip" data-tone="{tone}" href="#sec-covenant">'
                f'{esc(_chip_name(c.get("short_name") or c.get("name")))} '
                f'<em>{word}</em></a>')

    out = ['<div class="card cov-strip">',
           f'  <h3>{esc(_pretty_period(payload["identity"]["period"]))} '
           '<span class="small muted" '
           'style="font-weight:400;text-transform:none;letter-spacing:0">'
           f'{_strip_headline(chips)}</span></h3>',
           '  <div class="covchips">']
    for gid, legs in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or "")):
        if gid is None:
            continue
        # The engine settles each either/or ONCE, so the strip prints that verdict
        # rather than deriving a second one the detail section could contradict.
        # Where no group row reached the payload, any leg passing carries the group.
        g = settled.get(str(gid)) or {}
        st = str(g.get("status") or "").lower() or (
            "pass" if any(str(c.get("status") or "").lower() == "pass"
                          for c in legs) else "breach")
        # A group is named by its section of the agreement, which is what the reader
        # holds; its id is a key in the spec and means nothing to them, so it is
        # never the fallback -- the payload settles the label (memo_payload
        # .either_or_labels) and an unlabelled group is named for what it is.
        label = esc(str(g.get("label") or "Either/or test"))
        out.append(f'    <a class="covchip" data-tone="{STATUS_TONE.get(st, "neutral")}" '
                   f'href="#sec-covenant">{label} either/or '
                   f'<em>{GROUP_WORD.get(st, STATUS_WORD.get(st, "Not tested"))}</em></a>')
        out.append('    <div class="covlegs">')
        out += ["      " + chip(c) for c in legs]
        out.append('    </div>')
    # A covenant tested on its own stands beside the group, not under it: it is a
    # covenant of the agreement in its own right, its verdict governs as much as the
    # group's, and a smaller or plainer chip read as a lesser test. So it wears the
    # full-size chip. Only the legs INSIDE a group (.covlegs) render smaller.
    out += ["    " + chip(c) for c in groups.get(None) or []]
    out.append('  </div>')
    out.append('</div>')
    return "\n".join(out)


def _performance_teaser(payload):
    """Revenue year to date against the same months a year earlier.

    The manifest asks for the prior-year comparison, and it is the one that says
    whether the business is growing. Against-plan is a different question and it
    lives in the box's own `vs Budget` column.
    """
    figs = payload["sections"]["snapshot_performance"].get("figures") or []
    for f in figs:
        if f.get("id") == "performance.revenue-ytd-vs-prior-year" \
                and f.get("value") is not None:
            return f'Net revenue YTD {pct(f["value"])} vs prior year'
    for f in figs:
        if f.get("metric") == "Revenue" and f.get("scope") == "YTD" \
                and f.get("field") == "var_pct":
            return f'Net revenue YTD {pct(f.get("value"))} vs plan'
    return "&mdash;"


def _collateral_teaser(payload):
    """The widest coverage cut the map defines, and the debt it is measured against.

    State the debt denominator explicitly: lien-secured debt can differ from
    total funded debt, so their coverage ratios are not interchangeable.
    """
    col = payload["sections"]["snapshot_collateral"].get("collateral")
    if not col:
        return "&mdash;"
    cuts = [c for c in (col.get("coverage_cuts") or [])
            if c.get("coverage") is not None]
    if not cuts:
        lien = col.get("lien_type")
        return f'{esc(str(lien).capitalize())} lien' if lien else "&mdash;"
    best = max(cuts, key=lambda c: c["coverage"])
    if col.get("secured_debt") is None:
        return f'{esc(best.get("name"))} {ratio(best["coverage"])} cover'
    return (f'Pledged components cover {ratio(best["coverage"])} '
            f'{esc(_secured_word(col))}')


def _secured_word(col):
    """What the cover is measured against, in two or three words."""
    basis = str(col.get("secured_basis") or "").lower()
    if re.search(r"funded debt|line of credit|long-term debt|current maturities",
                 basis):
        return "funded debt"
    if "exposure" in basis:
        return "our exposure"
    return "the debt this lien secures"


def _mm(v):
    """A level in millions, bare: the column header carries the $MM."""
    if v is None:
        return "&mdash;"
    return f"${v / 1e6:,.2f}"


def _mm_move(delta, rel, calc=None, hops=None):
    """A signed dollar move in millions and percentage, toned by its sign — flat when it prints
    as zero at this precision. Traced when the caller has a source to give it."""
    if delta is None:
        return '<td class="n small muted">&mdash;</td>'
    sign = "+" if delta >= 0 else "&minus;"
    tone = "neu" if round(abs(delta) / 1e6, 2) == 0 else \
        ("up" if delta > 0 else "down")
    body = f"{sign}${abs(delta) / 1e6:,.2f}MM"
    if rel is not None:
        body += f' <span class="cmp">({pct(rel)})</span>'
    if calc:
        body = trc_raw(body, calc, hops or [])
    return f'<td class="n {tone}">{body}</td>'


def _plan_cell(row, stores, gap=None):
    """A pledged line against the pinned budget's plan for the same month.

    Reads like the MoM and YoY cells beside it — the dollar gap with the percentage
    alongside — and traces to the BUDGET workbook's own cells, because that is
    where the plan came from and not the model row on the same line. An empty cell
    is a plan the budget does not carry; when the run recorded why, the cell's own
    trace says so (the box has no footnote for it).
    """
    if row.get("plan_abs") is None and gap:
        return f'<td class="n small muted">{trc_raw("&mdash;", gap, [])}</td>'
    return _mm_move(row.get("plan_abs"), row.get("plan_pct"),
                    row.get("plan_calc"),
                    hop_list(refs_to_hops(row.get("plan_ref") or [], stores)))


def _covenant_jump(href):
    """A link to the covenant grid lands on its rows: each covenant's test and result."""
    return ' data-jump-row="covenant"' if href == "#sec-covenant" else ""


def jump_key(name):
    """How a jump link and the row it lands on are matched: case and spacing aside.

    The memo's jump script compares the same way, so a link the renderer judged
    reachable is one the page can land on.
    """
    return " ".join(str(name or "").split()).lower()


def render_collateral(payload):
    """What secures the loan: the cover it gives, and what is pledged behind it.

    The coverage cuts are KPI tiles under the section heading (render_snapshot_kpis);
    the components sit here with the month's and the year's move in dollars, with the
    percentage beside it -- collateral is recovery arithmetic, and dollar moves add up
    across components while percentages do not.
    """
    notes = "".join(absent_note(r) for r in absent_for(payload, "snapshot_collateral")
                    if r.get("kind") != "column_partial")
    # A plan that covers only some components: the reason goes in each empty
    # vs-Budget cell's trace, the place a blank cell answers why, not a footnote.
    gap = " ".join(f'Not shown: {r.get("what")}. {r.get("reason")}'
                   for r in absent_for(payload, "snapshot_collateral", {"column_partial"})) or None
    col = payload["sections"]["snapshot_collateral"].get("collateral")
    stores = payload.get("stores") or {}
    if not col:
        return notes or absent_note(
            {"what": "Collateral metrics",
             "reason": "the deal record does not say what secures the loan."})
    # The coverage cuts are KPI tiles under the section heading now (render_snapshot_kpis).

    period = _pretty_period(col.get("period"))
    mon = f'{str(period).split()[0][:3]} {str(period).split()[-1]}' \
        if period and len(str(period).split()) == 2 else str(period or "")
    heads = [
        ("Pledged component", None),
        (f"{mon} $MM", f"Period-end level read from the model balance sheet "
                       f"for {period}."),
        ("MoM", f"{period} against the prior month's period-end levels — the "
                "dollar move with the percentage alongside, because dollar "
                "deltas add up across components and a percentage on a small "
                "base reads as noise."),
        ("YoY", f"{period} against the same month a year earlier."),
        ("vs Budget", "Each component against the pinned budget's balance-sheet "
                      "plan for the same month, where that plan exists; a "
                      "budget without one leaves this column blank."),
    ]
    hdr = "".join(
        f'<th class="n{" spot" if h == f"{mon} $MM" else ""}">'
        + (esc(h) if calc is None else
           f"<span class=\"trc\" data-calc=\"{esc(calc)}\" data-hops='{esc(json.dumps([] if h == 'vs Budget' else _model_hops(payload, 'Balance Sheet'), sort_keys=True))}'>{esc(h)}</span>")
        + '</th>'
        if h != "Pledged component" else f'<th>{esc(h)}</th>'
        for h, calc in heads)

    rows = []
    bs_rows = {jump_key(r.get("model_row_label") or r.get("label"))
               for r in (((payload["sections"].get("balance_review") or {})
                          .get("table") or {}).get("rows") or [])}
    for c in (col.get("pledged_components") or []):
        if c.get("value") is None:
            continue
        hops = hop_list(refs_to_hops(c.get("source_ref") or [], stores))
        # Each component IS a balance-sheet row, and the levels live there: the
        # label links to the statement rather than the memo repeating it. The link
        # names the model lines it reads, and lands on them in the latest month; a
        # component the balance sheet review does not show keeps its name unlinked,
        # because an arrow always lands on a figure.
        lines = [r for r in (c.get("model_rows") or []) if r]
        if lines and all(jump_key(r) in bs_rows for r in lines):
            label = (f'<a class="jumpname" href="#sec-bs" '
                     f'data-jump-row="{esc("|".join(lines))}">{esc(c.get("label"))} '
                     f'<span class="arw">&#8599;</span></a>')
        else:
            label = esc(c.get("label"))
        rows.append(
            f'<tr data-method="{mth(c.get("calc"))}">'
            f'<td>{label}</td>'
            f'<td class="n spot">{trc_raw(_mm(c.get("value")), c.get("calc"), hops)}</td>'
            + _mm_move(c.get("mom_abs"), c.get("mom"), "Current month against prior month.",
                       hop_list(refs_to_hops(c.get("mom_ref") or [], stores)))
            + _mm_move(c.get("yoy_abs"), c.get("yoy"), "Current month against the same month last year.",
                       hop_list(refs_to_hops(c.get("yoy_ref") or [], stores)))
            + _plan_cell(c, stores, gap) + '</tr>')
    total = col.get("pledged_total")
    if total and total.get("value") is not None:
        hops = hop_list(refs_to_hops(total.get("source_ref") or [], stores))
        rows.append(
            f'<tr data-method="{mth(total.get("calc"))}">'
            f'<td><b>{esc(total.get("label"))}</b></td>'
            f'<td class="n spot"><b>{trc_raw(_mm(total.get("value")), total.get("calc"), hops)}</b></td>'
            + _mm_move(total.get("mom_abs"), total.get("mom"), "Current total against prior month.",
                       hop_list(refs_to_hops(total.get("mom_ref") or [], stores)))
            + _mm_move(total.get("yoy_abs"), total.get("yoy"), "Current total against the same month last year.",
                       hop_list(refs_to_hops(total.get("yoy_ref") or [], stores)))
            + _plan_cell(total, stores, gap) + '</tr>')
    table = ("" if not rows else
             '  <div class="tblwrap">\n  <table class="traced" data-money="mm">\n'
             f'    <thead><tr>{hdr}</tr></thead>\n'
             '    <tbody>\n      '
             + "\n      ".join(rows) + "\n    </tbody>\n  </table>\n  </div>\n")

    # Keep the denominator visible; the security summary lives in its basis note.
    head = ""
    lead_bits = []   # the debt the cover is measured against is on each cover tile
    basis = col.get("funded_debt_note")
    if basis:
        lead_bits.append(esc(basis))
    if lead_bits:
        head = ('  <p class="small muted" style="margin:0 0 8px">'
                + " ".join(lead_bits) + '</p>\n')
    return head + table + notes


def _kpi(label, value, sub, tone=None):
    toned = f' data-tone="{tone}"' if tone else ""
    return (f'  <div class="kpi"{toned}>'
            f'<div class="label">{label}</div><div class="value">{value}</div>'
            f'<div class="sub">{sub}</div></div>')


def _is_cash(component):
    """Whether a pledged component is cash, for its own KPI tile. The collateral map's
    "cash": true/false decides when set; otherwise the word "cash" anywhere in the label
    or the model line, since deals name it differently ("Controlled cash", "Ending cash",
    "Cash and cash equivalents"). Every cash line gets a tile."""
    if isinstance(component.get("cash"), bool):
        return component["cash"]
    return any(re.search(r"\bcash\b", str(t or ""), re.I)
               for t in [component.get("label")] + list(component.get("model_rows") or []))


def render_snapshot_kpis(payload):
    """The row of KPI tiles (design system element 7) under "Performance & collateral
    metrics": revenue so far this year against the same months a year earlier, the cash
    component(s), and every coverage cut against the debt the lien secures. The row wraps
    rather than drop a cut: the Collateral box no longer repeats them, so a cut left out
    of the row would be on no part of the page.

    Every value is a figure the payload already carries, traced as it is in the boxes
    below; a tile whose figure is missing is left out rather than shown empty.
    """
    tiles = []
    for f in (payload["sections"].get("snapshot_performance") or {}).get("figures") or []:
        if f.get("id") == "performance.revenue-ytd-vs-prior-year" and f.get("value") is not None:
            tiles.append(_kpi("Net revenue, YTD", trc(f, pct(f["value"])), "vs prior year"))
            break
    col = (payload["sections"].get("snapshot_collateral") or {}).get("collateral") or {}
    stores = payload.get("stores") or {}
    for cash in (c for c in col.get("pledged_components") or []
                 if _is_cash(c) and c.get("value") is not None):
        hops = hop_list(refs_to_hops(cash.get("source_ref") or [], stores))
        move = _mm_move(cash.get("mom_abs"), cash.get("mom"), "Current month against prior month.",
                        hop_list(refs_to_hops(cash.get("mom_ref") or [], stores)))
        move = re.sub(r"^<td[^>]*>|</td>$", "", move)
        tiles.append(_kpi(esc(cash.get("label")), trc_raw(_mm(cash["value"]) + "MM", cash.get("calc"), hops),
                          f"{move} MoM" if cash.get("mom_abs") is not None else "&nbsp;"))
    debt = (f'{_mm(col["secured_debt"])}MM' if col.get("secured_debt") is not None else None)
    for c in col.get("coverage_cuts") or []:
        if c.get("coverage") is None:
            continue
        refs = [ref for component in col.get("pledged_components") or []
                if component.get("tier") in (c.get("counts") or [])
                for ref in component.get("source_ref") or []]
        hops = hop_list(refs_to_hops(refs + (col.get("secured_ref") or []), stores))
        # Under 1.00x the pledged assets do not cover the debt; under 1.25x the cover is
        # thin. The tone always travels with a word (status pill), never colour alone.
        tone, word = (("danger", "Under 1&times;") if c["coverage"] < 1.0 else
                      ("warning", "Under 1.25&times;") if c["coverage"] < 1.25 else (None, None))
        against = f"vs {debt}{'' if word else ' ' + esc(_secured_word(col))}" if debt else ""
        sub = (f'<span class="pill" data-tone="{tone}">{word}</span> {against}' if word else against)
        tiles.append(_kpi(f'{esc(c.get("name"))} cover', trc_raw(ratio(c["coverage"]), c.get("calc"), hops),
                          sub or "&nbsp;", tone))
    if not tiles:
        return ""
    return '<div class="kpis ov-kpis">\n' + "\n".join(tiles) + '\n</div>'


def render_collateral_basis(payload):
    """The (i) beside the Collateral box: what the lien covers, as a facts list
    (element 12) with a sources line, when the collateral map lays it out in parts;
    the map's single sentence otherwise."""
    col = payload["sections"]["snapshot_collateral"].get("collateral") or {}
    facts = [f for f in col.get("security_facts") or []
             if isinstance(f, dict) and f.get("label") and f.get("value")]
    if not facts:
        return basis_note("collateral", esc(reader_prose(col.get("security_summary"))))
    body = ('<dl class="facts">' + "".join(f'<dt>{esc(f["label"])}</dt><dd>{esc(f["value"])}</dd>'
                                           for f in facts) + '</dl>')
    sources = [esc(x) for x in col.get("security_sources") or [] if x]
    if sources:
        body += f'<div class="cp-foot">Sources: {"; ".join(sources)}</div>'
    return basis_note("collateral", body)


# The series the chart draws: net revenue and EBITDA as bars, EBITDA margin
# as a line, each point with its %. Gross profit and operating expense stay in the
# payload for the PM Template's Trend sheet; the chart draws neither.
TREND_DRAWN = ("net_revenue", "ebitda", "ebitda_margin")


def _values(figs):
    """The values of a list of payload figures, None kept."""
    return [None if f is None else f.get("value") for f in figs or []]


# A step in a schedule: "5.50x (through Jun 2024)", "3.00x (from 3 Jan 2025)".
_STEP = re.compile(r"(\d+(?:\.\d+)?(?:x|%))\s*\(\s*(?:(through)\s+|(from)\s+)?([^()]+?)\s*\)")


def month_stamp(label):
    """A month label, "Aug 2021", as "2021-08"; None for any other label."""
    m = re.fullmatch(r"([A-Z][a-z]{2})[a-z]* (\d{4})", str(label or "").strip())
    return f"{m.group(2)}-{MONTH_ABBR.index(m.group(1)) + 1:02d}" if m and m.group(1) in MONTH_ABBR else None


def box_cell(text):
    """A terms cell as the chart's box prints it: a month's year as 'YY
    ("Jun '24"), a day whole ("Jun 30 2025"), and a schedule of steps as
    one line between arrows, each step keeping its dates. The pop-out keeps the payload's
    words."""
    if not text:
        return text
    steps = [p.strip() for p in str(text).split(" / ")]
    found = [_STEP.fullmatch(p) for p in steps]
    if len(steps) > 1 and all(found):
        text = " → ".join(f"{m.group(1)} {'to ' if m.group(2) else 'from ' if m.group(3) else ''}{m.group(4)}"
                          for m in found)
    return re.sub(rf"(?<=(?:{'|'.join(MONTH_ABBR)}) )(?:19|20)(\d\d)\b", r"'\1", str(text))


def box_term_name(name):
    """A terms row's name as the box prints it: a name that opens with "Legacy" prints
    the rest, less "single", "ratio" and "reference only", then "(legacy)"."""
    m = re.match(r"(?i)legacy\s+(.+)", str(name or ""))
    if not m:
        return name
    rest = re.sub(r"(?i)\b(?:single|ratio|reference only)\b", " ", m.group(1))
    rest = re.sub(r"\s+", " ", rest).strip()
    return rest[:1].upper() + rest[1:] + " (legacy)"


def _name_undated(name):
    """An amendment's name without the date `memo_payload.trend_amendments` puts after it,
    "Jun 30 2025" (or "30 Jun 2025"): the event's head prints the day."""
    return re.sub(r",\s*(?:\d{1,2} \w{3}|\w{3} \d{1,2}) \d{4}$", "", str(name or "")).strip()


def box_event_name(name):
    """An amendment's or a waiver's name as the box heads it: "First Amendment to Credit
    Agreement, Apr 14 2023" reads "First Amendment"; "... and Waiver" keeps "and Waiver"."""
    said = _name_undated(name)
    return re.sub(r"\s+to (?:the )?Credit Agreement\b", "", said).strip() or None


def _box_terms(terms):
    """The event's terms table with the box's shorter cells and row names."""
    if not terms:
        return terms
    return dict(terms, rows=[dict(r, name=box_term_name(r.get("name")), before=box_cell(r.get("before")),
                                  after=box_cell(r.get("after"))) for r in terms.get("rows") or []])


def render_trend_data(payload):
    tc = payload["sections"]["trend_chart"]
    months = tc.get("months") or []
    series = tc.get("series") or {}
    adj = _values(tc.get("adj_ebitda"))
    trend = {"months": [_short(m) for m in months],
             # The window's months before the model's first, drawn empty.
             "lead_months": [_short(m) for m in tc.get("lead_months") or []],
             # Each month on the axis, lead months first, as YYYY-MM: From and To read them
             "stamps": [month_stamp(m) for m in (tc.get("lead_months") or []) + months],
             "series": {k: series[k] for k in TREND_DRAWN if k in series},
             # Each hover line on a year earlier: that month's figure, the change, and a
             # money line's percent; the margin's change is in points.
             "yoy": {k: {"prior": _values([m and m.get("prior") for m in ms]),
                         "change": _values([m and m["change"] for m in ms]),
                         "pct": _values([m and m["pct"] for m in ms])}
                     for k, ms in (tc.get("yoy") or {}).items()},
             # Each month's Adjusted EBITDA and its hover, on a deal that records Adjusted
             # EBITDA; empty on one that does not
             "adj_ebitda": adj if tc.get("adj_formula") else [],
             "adj_formula": tc.get("adj_formula") or [],
             # the name of every box's EBITDA line, "Adjusted EBITDA" where the package
             # reports its only EBITDA so, with the hover that says so
             "event_ebitda": tc.get("event_ebitda") or "EBITDA",
             "ebitda_formula": tc.get("ebitda_formula"),
             "notes": {"chart": (tc.get("notes") or {}).get("chart") or ""},
             "basis_break_index": tc.get("basis_break_index"),
             # Each amendment's column on the whole axis, lead months first, and what it
             # changed; the chart flags the column.
             "amendments": [{"k": k, "index": a["index"], "name": a.get("name"),
                             "label": a.get("label") or "A", "page": a.get("page"),
                             "changes": a.get("changes"),
                             "administrative_only": bool(a.get("administrative_only"))}
                            for k, a in enumerate(tc.get("amendments") or [])
                            if a.get("index") is not None],
             # Each event's box: its lines' values as the payload worked them out, and
             # its terms table. A click opens `#trend-evt-<k>`.
             "events": [{"k": e["k"], "index": e["index"], "kind": e.get("kind"),
                         "label": e.get("label"), "date": e.get("date_words"),
                         "name": e.get("name"), "amendment": e.get("amendment"),
                         "short_name": box_event_name(e.get("name")),
                         # an advance whose funding date no document gives
                         "date_note": e.get("date_note"),
                         "lines": [{"key": ln["key"], "label": ln["label"], "fmt": ln["fmt"],
                                    "value": (ln.get("figure") or {}).get("value"),
                                    "short": ln.get("short"),
                                    # an Adjusted EBITDA line's hover: its formula, or why
                                    **({"formula": ln["formula"]} if ln.get("formula") else {}),
                                    # the day the advance funded, in an amendment's box
                                    **({"date": ln["date"]} if ln.get("date") else {}),
                                    # the figure a document stated at the time, beside it
                                    **({"stated": {k: ln["stated"].get(k) for k in ("value", "kind", "page")}}
                                       if ln.get("stated") else {})}
                                   for ln in e.get("lines") or []],
                         "terms": _box_terms(e.get("terms"))}
                        for e in tc.get("events") or [] if e.get("index") is not None]}
    return json.dumps(trend, sort_keys=True)


def render_trend_lead(payload):
    """The one line under the chart that stays open: where the model starts against the
    first advance, when the chart draws months before the model."""
    tc = payload["sections"]["trend_chart"]
    lead, months = tc.get("lead_months") or [], tc.get("months") or []
    first = tc.get("first_advance") or {}
    if not lead or not months:
        return ""
    return (f"The model starts {esc(months[0])}; the first advance was "
            f"{esc(first.get('date_words'))}, so the months before "
            f"{esc(months[0])} are drawn empty.")


def _event_line(ln):
    """One line of an event's pop-out: its figure, traced, and the figure a document
    stated beside it. A line the sources give no figure for prints nothing (show what the
    sources contain)."""
    f = ln.get("figure")
    st = ln.get("stated")
    row = f'<tr><th>{esc(ln.get("label"))}</th><td>{trc(f, sign=True)}</td></tr>' if f else ""
    if st:
        row += (f'<tr class="tev-stated"><th>{esc(st.get("label", "").split(" — ")[0])}'
                + (f', page {st["page"]}' if st.get("page") else "")
                + f'</th><td>{trc(st, sign=True)}</td></tr>')
    return row


def _section_page(d):
    """Where a document says a thing, "§2.01, p. 6"; "" when neither is on file."""
    return ", ".join(x for x in (f'§{str(d["section"]).lstrip("§ ")}' if d.get("section") else "",
                                 f'p. {d["page"]}' if d.get("page") else "") if x)


def _term_source(src):
    """Where a terms row's value was read, or what was searched for one not on file."""
    if not src:
        return ""
    if src.get("searched"):
        return f"Not on file: {src['searched']}"
    where = _section_page(src)
    return " ".join(x for x in (src.get("as") or "", src.get("document") or "", where) if x)


def _terms_table(terms, full=None):
    """An amendment's terms as its pop-out prints them: every row's value Before and
    After the document, what changed, and where each value was read."""
    rows = []
    for r in (terms or {}).get("rows") or []:
        after = esc(r.get("after") or "not on file")
        src = _term_source(r.get("source"))
        rows.append(f'<tr><th>{esc(r.get("name"))}'
                    + (f'<br><span class="muted" style="font-weight:400">{esc(src)}</span>' if src else "")
                    + f'</th><td>{esc(r.get("before") or "not on file")}</td>'
                    + (f'<td><b>{after}</b></td>' if r.get("changed") else f'<td>{after}</td>')
                    + ('<td>' if r.get("changed") else '<td class="muted">')
                    + f'{esc(r.get("change") or "")}</td></tr>')
    return ('<table class="tev-terms"><thead><tr><th>Term</th><th>Before</th><th>After</th>'
            '<th>Change</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table>') if rows else ""


def render_trend_events(payload):
    """One hidden block per event the chart boxes: its LTM figures and advances, each
    traced, its terms table and every change the covenant record holds with its section
    and page, and the document's link. A click on the box or the flag shows it."""
    tc = payload["sections"]["trend_chart"]
    stores = payload.get("stores") or {}
    amds = tc.get("amendments") or []
    out = []
    for e in tc.get("events") or []:
        if e.get("index") is None:
            continue
        a = amds[e["amendment"]] if isinstance(e.get("amendment"), int) and e["amendment"] < len(amds) else None
        kind = {"waiver": "Waiver", "amendment": "Amendment"}.get(e.get("kind"), "")
        if e.get("date_note") and e.get("kind") == "advance":
            head = (f'<div class="tev-h"><b>{esc(e.get("label"))}</b> &middot; funding date not on file</div>'
                    f'<p class="tev-doc">{esc(e["date_note"])}</p>')
        else:
            head = (f'<div class="tev-h"><b>{esc(e.get("date_words"))}</b> &middot; {esc(e.get("label"))}'
                    + (f' &middot; {kind}' if kind else "") + '</div>')
        doc = ""
        if a is not None:
            page = f", page {a['page']}" if a.get("page") else ""
            doc = ('<p class="tev-doc">' + srclink(a.get("source_ref") or {},
                                                   esc(f'{_name_undated(a.get("name")) or "Amendment"}{page}'), stores)
                   + '</p>')
        lines = "".join(_event_line(ln) for ln in e.get("lines") or [])
        adv = "".join(
            f'<tr><th>{esc(v["date_words"])}, {esc(v["name"])}'
            + (f'<br><span class="muted" style="font-weight:400">{esc(v["note"])}</span>' if v.get("note") else "")
            + f'</th><td>{trc(v["figure"], sign=True)}</td></tr>'
            for v in e.get("advances") or [])
        changes = ""
        if a is not None:
            items = []
            for c in a.get("changes") or []:
                src = _section_page(c)
                was = f'{esc(c["from"])} &rarr; ' if c.get("from") else ""
                items.append(f'<li><b>{esc(c.get("what"))}</b>: {was}{esc(c.get("to") or "")}'
                             + (f' <span class="muted">&middot; {esc(src)}</span>' if src else "") + '</li>')
            if a.get("changes") is None:
                items.append('<li class="muted">Not yet read into the covenant record.</li>')
            elif not items:
                items.append('<li class="muted">'
                             + ("Read; changed nothing we test." if a.get("administrative_only")
                                else "No change recorded.") + '</li>')
            changes = '<h4>What it changed</h4><ul class="tev-changes">' + "".join(items) + '</ul>'
        out.append(f'<div class="tev" id="trend-evt-{e["k"]}" hidden>{head}{doc}'
                   f'<table class="tev-lines"><tbody>{lines}</tbody></table>'
                   + (f'<h4>Advances</h4><table class="tev-lines tev-adv"><tbody>{adv}</tbody></table>'
                      if adv else "")
                   + (f'<h4>Terms</h4>{_terms_table(e.get("terms"))}' if e.get("terms") else "")
                   + changes + '</div>')
    return "\n".join(out)


def render_trend_title(payload):
    tc = payload["sections"]["trend_chart"]
    n = len(tc.get("lead_months") or []) + len(tc.get("months") or [])
    return f'{n}-month trend' if n else 'Trend'


def render_trend_range(payload):
    tc = payload["sections"]["trend_chart"]
    months = tc.get("months") or []
    if not months:
        return ""
    months = (tc.get("lead_months") or []) + months
    return f'({esc(months[0])} &ndash; {esc(months[-1])})'


def _model_ref(payload):
    """The monitoring workbook as a citable document, with the link the figures use.

    The link is READ OFF a figure's own resolved hop rather than built again here,
    so the caption opens exactly the file the traces open.
    """
    path = str(payload["identity"].get("model_path") or "")
    in_store = path.split(":", 1)[1] if ":" in path else path
    name = os.path.basename(in_store.replace("\\", "/"))
    for key in sorted(payload.get("sections") or {}):
        for f in (payload["sections"][key].get("figures") or []):
            for h in (f.get("hops") or []):
                if not isinstance(h, dict):
                    continue
                if os.path.basename(str(h.get("path_in_store") or "")) == name \
                        and h.get("url"):
                    return {"name": name, "url": h["url"],
                            "store": h.get("store"),
                            "path_in_store": h.get("path_in_store")}
    return {"name": name, "url": store_url(path.split(":", 1)[0] if ":" in path else None,
                                          in_store, payload.get("stores") or {}),
            "store": path.split(":", 1)[0] if ":" in path else None,
            "path_in_store": in_store}


def render_trend_caption(payload):
    """Under the chart: a visible sources line, and the method
    as a facts list behind (i). The method used to sit behind a "Show sources" button
    with the source in the same paragraph."""
    tc = payload["sections"]["trend_chart"]
    months = tc.get("months") or []
    ref = _model_ref(payload)
    span = f"{months[0]} &ndash; {months[-1]}" if months else ""
    cited = srclink(ref, esc(ref["name"]), payload.get("stores") or {},
                    detail=f"{len(months)} monthly columns")
    word = tc.get("event_ebitda") or "EBITDA"
    facts = [("Data", f"The {len(months)} monthly columns of the monitoring model ({span})"),
             ("EBITDA margin", "EBITDA over net revenue in the same month")]
    if tc.get("events"):
        facts += [("Flags", "An amendment, a waiver or an advance, on its month; a click opens its box"),
                  ("LTM figures", "The twelve months to the month end before the event, off the same columns"
                   + (", with Adjusted EBITDA under its EBITDA, as the deal's files and record carry it"
                      if tc.get("adj_formula") else
                      ", and its EBITDA is the package's own Adjusted EBITDA" if word != "EBITDA" else "")),
                  ("Pro forma total debt", "The debt on the model's balance sheet at the month end before "
                   "the advance, net of OID, plus the amount advanced")]
    amend = _trend_amendment_line(tc, payload.get("stores") or {}).strip()
    if amend:
        facts.append(("Amendments", amend))
    off = _trend_advance_line(tc).strip()
    if off:
        facts.append(("Advances off the chart", off.replace("Advances outside the chart's months: ", "")))
    dl = "<dl class=\"facts\">" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in facts) + "</dl>"
    return ('<div class="trend-foot">' + basis_note("trend", dl)
            + f'<p class="cp-foot">Sources: {cited}</p></div>')

def _trend_advance_line(tc):
    """The advances the window leaves out, by date, so a box nobody sees is still named."""
    off = [e for e in tc.get("events") or [] if e.get("kind") == "advance" and e.get("index") is None]
    if not off:
        return ""
    return (" Advances outside the chart's months: "
            + "; ".join(esc(f'{e.get("date_words")}, {dollars(e["advances"][0]["amount"])}')
                        for e in off if e.get("advances")) + ".")


def _trend_amendment_line(tc, stores):
    """The amendments under the chart, oldest first, each a link to its file. A
    marked one carries the id the chart's marker opens it by."""
    amds = tc.get("amendments") or []
    if not amds:
        return ""
    on, off, undated = [], [], []
    for k, a in enumerate(amds):
        page = f", page {a['page']}" if a.get("page") else ""
        label = f'{a["label"]}: ' if a.get("label") else ""
        link = srclink(a.get("source_ref") or {},
                       esc(f'{label}{a.get("name") or "Amendment"}{page}'), stores)
        if not a.get("dated"):
            undated.append(link)
        elif a.get("index") is None:
            off.append(link)
        else:
            on.append(f'<span id="trend-amd-{k}">{link}</span>')
    line = ""
    if on:
        line += (" The purple flags are amendments and waivers, on the month each was signed; "
                 "click one, or its box, for its terms: " + "; ".join(on) + ".")
    if off:
        line += " Outside the chart's months: " + "; ".join(off) + "."
    if undated:
        line += " No date on file, so not marked: " + "; ".join(undated) + "."
    return line


# =============================================================== deal producers
NOT_ON_FILE_WORDS = "not on file in the deal file"


NOT_REPORTED_WORDS = "not reported by the borrower"
_LEADS_WITH_FIGURE = re.compile(r"^\s*[(\-+−]?\$?\s*\d")
# A cell that says the record has no answer ("Not disclosed", "Not explicitly
# titled") prints muted, so a reader skims past it the way they skim "not on file".
_ABSENCE = re.compile(r"^\s*(?:not\b|none\b|no\b(?! \d))", re.I)
SHARE_WORDS = {"customers": "Customer shares", "end_markets": "Segment shares",
               "revenue_lines": "Revenue shares by line"}


def _row_sources(fact, company, stores, sep=", ", cls="dsrc"):
    """The row's "Sources:" line: each document named once, a link where the run has
    its web address and plain text where it has none, the exact file name on hover.
    A row with no document names the deal record, so it still answers when clicked."""
    srcs = fact.get("sources")
    if srcs is None:
        # An older payload: the underwriting memo and the documents the record cites.
        ref = company.get("source_ref")
        srcs = ([ref] if ref else []) + [{"name": c} for c in fact.get("cited") or []]
    out, said = [], set()
    for s in srcs:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        filed = bool(s.get("path_in_store") or s.get("url"))
        label = s.get("label") or (short_file_name(s["name"]) if filed else s["name"])
        key = " ".join(str(label).split()).casefold()
        if key in said:
            continue
        said.add(key)
        out.append(srclink(s, esc(label), stores) if filed else esc(label))
    if not out:
        out = [srclink({"name": "The deal record"}, "the deal record", stores)]
    elif not any('class="src' in o for o in out):
        # Named documents with no file behind them still answer: the box says the
        # record cites them.
        out[0] = srclink({"name": "The deal record"}, out[0], stores,
                         "the deal record cites " + "; ".join(
                             s["name"] for s in srcs if isinstance(s, dict) and s.get("name")))
    return f'<div class="{cls}">Sources: ' + sep.join(out) + "</div>"


def _statements(lines, first_class="dp"):
    """A fact's single statements, one per line: "Label: text", a long one as its
    headline and its points, a list's items under their label."""
    out = []
    for n, line in enumerate(lines or []):
        head = (f'<span class="dl">{esc(line["label"])}:</span> '
                if line.get("label") else "")
        body = ""
        if line.get("text"):
            parts = headline_points(reader_prose(line["text"]))[0]
            e = lambda s: _mark(esc(reader_prose(s)))  # noqa: E731
            body = (e(parts[0]["text"]) + _sub_list(parts[0]["items"], e)
                    + _point_list(parts[1:], e))
        notes = "".join(f'<div class="xs muted">{esc(reader_prose(x))}</div>'
                        for x in line.get("notes") or [])
        sub = ""
        if line.get("items"):
            sub = ('<ul class="reclines clauses">'
                   + "".join(f"<li>{_mark(esc(reader_prose(i.get('text') or '')))}</li>"
                             for i in line["items"] if i.get("text")) + "</ul>")
        cls = first_class if n == 0 else "dp"
        out.append(f'<div class="{cls}">{head}{body}{notes}{sub}</div>')
    return "".join(out)


def _colgroup(kinds):
    return "<colgroup>" + "".join(f'<col class="{k}">' for k in kinds) + "</colgroup>"


def _record_table(table, ref, stores):
    """A deal-record list of like items as a table: one column per part, the record's
    own words in each cell. A cell that opens with a figure carries the row's source,
    so the figure answers when clicked."""
    cols = table.get("columns") or []
    kinds = (["c-name"] + ["c-mid"] * max(len(cols) - 2, 0) + ["c-text"])[:len(cols)]
    head = "".join(f'<th class="{k}">{esc(c)}</th>' for k, c in zip(kinds, cols))
    body = []
    for cells in table.get("rows") or []:
        tds = []
        for text in cells:
            if not text:
                tds.append('<td class="dm">not stated</td>')
                continue
            shown = _mark(esc(reader_prose(text)))
            if _LEADS_WITH_FIGURE.match(text):
                shown = srclink(ref or {"name": "The deal record"}, shown, stores)
            tds.append(f'<td class="dm">{shown}</td>' if _ABSENCE.match(text)
                       else f"<td>{shown}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    return (f'<table class="dt">{_colgroup(kinds)}<tr>{head}</tr>'
            + "".join(body) + "</table>")


def _share_cell(f):
    return trc(f, share(f.get("value"))) if f else ""


def _share_caption(s):
    """What the share is of and how much that is: the table's header line. A share
    the borrower did not report has no table, so its line stands on its own."""
    if s.get("status") != "computed":
        return (f'<p class="dcap">{esc(SHARE_WORDS.get(s.get("kind"), "Shares"))}'
                + (f' for {esc(s["month"])}' if s.get("month") else "")
                + f": {NOT_REPORTED_WORDS}.</p>")
    cap = (f'Share of {esc(s["month"])} {esc(s["measure"])}, '
           + trc(s["total"], dollars(s["total"]["value"])))
    if s.get("kind") == "customers" and s.get("top5"):
        cap += " &middot; top 5: " + _share_cell(s["top5"])
    if s.get("kind") == "revenue_lines":
        cap += f' &middot; {s.get("count")} {esc(s.get("noun"))}'
    return cap


def _component(table, head=None, notes="", footer=""):
    """One table as one block: its caption as the header, the table, any note on it,
    and the row's sources as the footer."""
    return ('<div class="dcomp">' + (f'<div class="dhead">{head}</div>' if head else "")
            + table + notes + footer + "</div>")


def _share_table(s):
    """A share table the run worked out from the month's detail file: group rows
    shaded with their total share, their items indented under them, a row whose
    status is not in good standing tinted, and a total row of 100.0%."""
    if not s:
        return None
    kind, computed = s.get("kind"), s.get("status") == "computed"
    rows = s.get("rows") or []
    if not computed and not rows:
        return {"line": _share_caption(s)}
    headers = [h for h in (s.get("headers") or []) if h] if computed else \
        ["Segment and customers", "Share"]
    has_status = len(headers) > 2
    ncol = len(headers)
    kinds = ["c-name", "n"] + (["c-text"] if has_status else [])
    head = "".join(f'<th class="{k}">{esc(h)}</th>' for k, h in zip(kinds, headers))
    # A table whose share column says the borrower did not report it needs no
    # header saying so as well.
    out = [f'<table class="dt" data-share="{esc(kind)}">{_colgroup(kinds)}<tr>{head}</tr>']
    for r in rows:
        t = r.get("type")
        # Items indent under their group; a customer list has no groups.
        cls = {"group": "dseg", "item": "ditem" if kind != "customers" else ""}.get(t, "")
        if r.get("flag"):
            cls = (cls + " dflag").strip()
        name = esc(r.get("name"))
        if r.get("tag"):
            name += f' <span class="dtag">{esc(r["tag"])}</span>'
        if r.get("share"):
            cell = f'<td class="n">{_share_cell(r["share"])}</td>'
        elif r.get("absent"):
            cell = '<td class="n dm">not in this month\'s file</td>'
        elif t == "group" and not computed:
            cell = f'<td class="n dm">{NOT_REPORTED_WORDS}</td>'
        else:
            cell = '<td class="n"></td>'
        status = (f'<td>{esc(r.get("status") or "")}</td>' if has_status else "")
        out.append(f'<tr class="{cls}"><td>{name}</td>{cell}{status}</tr>'
                   if cls else f"<tr><td>{name}</td>{cell}{status}</tr>")
        for note in r.get("notes") or []:
            out.append(f'<tr class="dund"><td colspan="{ncol}">'
                       f'{esc(reader_prose(note))}</td></tr>')
    tot = s.get("total_row") if computed else None
    if tot:
        said = "; ".join(trc(n["figure"], esc(n["text"])) for n in tot.get("note") or [])
        note = f"<td>{said}</td>" if has_status else ""
        out.append(f'<tr class="dtot"><td>{esc(tot.get("label") or "Total")}</td>'
                   f'<td class="n">{_share_cell(tot.get("share"))}</td>{note}</tr>')
    out.append("</table>")
    return {"head": _share_caption(s) if computed else None, "table": "".join(out),
            "notes": "".join(f'<p class="dnote">{esc(n)}</p>' for n in s.get("notes") or [])}


def _company_fact_cell(fact, company, stores):
    """One Company card row: its statements, then any table, then the statements
    that read after the table, and last its sources line."""
    # The sources line closes the row, under its last statement or table.
    sources = _row_sources(fact, company, stores)
    if "before" not in fact:
        # An older payload: the record's lines, as statements.
        lines = fact.get("lines") or [{"text": fact.get("value")}]
        return _statements(lines) + sources
    ref = next((s for s in fact.get("sources") or []
                if isinstance(s, dict) and (s.get("path_in_store") or s.get("url"))),
               company.get("source_ref"))
    record = ({"table": _record_table(fact["table"], ref, stores)}
              if fact.get("table") else None)
    share_part = _share_table(fact.get("share"))
    parts = [share_part, record] if fact.get("id") == "business_model" \
        else [record, share_part]
    parts = [x for x in parts if x]
    lines = "".join(x["line"] for x in parts if "line" in x)
    tables = [x for x in parts if "table" in x]
    body = _statements(fact.get("before")) + lines
    # Each table is one block; the row's sources close the last block. A row with
    # no table keeps its sources as the plain line under its text.
    for n, x in enumerate(tables):
        last = n == len(tables) - 1
        body += _component(x["table"], x.get("head"), x.get("notes", ""),
                           sources if last else "")
    body += _statements(fact.get("after"), first_class="dp dafter")
    return body + ("" if tables else sources)


def render_company_facts(payload):
    """The Company card's rows, one under the other at the card's full width."""
    company = payload["sections"]["deal_company"]
    facts = company.get("facts") or []
    if not facts:
        return absent_note({"what": "The company facts",
                            "reason": "the deal record carries no company profile."})
    stores = payload.get("stores") or {}
    rows = []
    for column in ("left", "right"):
        for f in facts:
            if f.get("column") != column:
                continue
            if f.get("present"):
                cell = f'<td class="dcell">{_company_fact_cell(f, company, stores)}</td>'
            else:
                cell = f'<td class="muted">{esc(NOT_ON_FILE_WORDS)}</td>'
            rows.append(f'      <tr><td class="muted">{esc(f.get("label"))}</td>'
                        f'{cell}</tr>')
    return '    <table class="facttable">\n' + "\n".join(rows) + '\n    </table>'


def _short_money(v):
    """A channel's revenue as a reader scans it: $1.50M, $500K, $950."""
    a = abs(v)
    # Round first, then pick the unit, so an amount just under a million reads in
    # millions, never as a thousand K.
    if round(a / 1e3) >= 1000 or a >= 1e6:
        s = f"{a / 1e6:.2f}M"
    elif round(a) >= 1000:
        s = f"{round(a / 1e3):.0f}K"
    else:
        s = f"{round(a):,.0f}"
    return ("-$" if v < 0 else "$") + s


def _company_fact(payload, fid):
    for f in payload["sections"]["deal_company"].get("facts") or []:
        if f.get("id") == fid:
            return f
    return None


def _cp_sources(fact, payload):
    """A section's sources line: each document once, separated by semicolons, set to
    the right under the section. The names are joined where the line is built, so a
    document name or a link's data is never rewritten."""
    return _row_sources(fact or {}, payload["sections"]["deal_company"],
                        payload.get("stores") or {}, sep="; ", cls="cp-foot")


def _cp_card(title, period, body, total=""):
    """A table card: its title, the period on a grey line under it, any total on the
    right, then the table (element 30 of the OS design system)."""
    per = f'<div class="cp-per">{esc(period)}</div>' if period else ""
    tot = f'<div class="cp-tot">Total <b>{total}</b></div>' if total else ""
    return (f'<div class="cp-card"><div class="cp-card-h"><div><p class="cp-fig-t">'
            f'{esc(title)}</p>{per}</div>{tot}</div><div class="cp-wrap">{body}</div></div>')


def _cp_table(heads, rows, kinds, widths=None, share_kind=None):
    """Rows of (cells); a cell is (html, class). The first column carries a name and
    its description stacked; figures align right. `widths` gives each column's share
    of the table in percent, as the agreed design sets it; without it the columns
    split evenly. `share_kind` names a table of shares, so validate_memo.py finds it."""
    ws = widths if widths and len(widths) == len(kinds) else [None] * len(kinds)
    cols = "".join(f'<col class="{k}"' + (f' style="width:{w}%"' if w else "") + ">"
                   for k, w in zip(kinds, ws))
    th = "".join(f'<th class="{"r" if k == "n" else ""}">{esc(h)}</th>'
                 for h, k in zip(heads, kinds))
    body = "".join("<tr>" + "".join(f'<td class="{c}">{h}</td>' for h, c in r) + "</tr>"
                   for r in rows)
    mark = f' data-share="{esc(share_kind)}"' if share_kind else ""
    return f'<table class="cp-t"{mark}><colgroup>{cols}</colgroup><tr>{th}</tr>{body}</table>'


def _name_desc(name, desc=None):
    d = f'<div class="cp-desc">{_mark(esc(reader_prose(desc)))}</div>' if desc else ""
    return f'<div class="cp-name">{esc(name)}</div>{d}'


def _record_rows(table):
    """A record table as (name, description, the other cells)."""
    cols = [c.casefold() for c in table.get("columns") or []]
    out = []
    for cells in table.get("rows") or []:
        cells = list(cells) + [None] * (len(cols) - len(cells))
        out.append((cells[0] or "", cells[1] if len(cells) > 1 else None, cells[2:]))
    return cols, out


def render_company_revenue(payload):
    """Business model's table: revenue by channel for the month, in dollars and as a
    share, each figure traced to the month's detail file. Without a detail file the
    record's channels print with their descriptions and no figures."""
    f = _company_fact(payload, "business_model")
    if not f or not f.get("present"):
        return ""
    s, record = f.get("share") or {}, f.get("table") or {}
    desc = {}
    if record:
        _, rr = _record_rows(record)
        desc = {" ".join(str(n).split()).casefold(): d for n, d, _ in rr}
    if s.get("status") == "computed":
        rows = [r for r in s.get("rows") or [] if r.get("type") in ("group", "line")]
        body = _cp_table(
            ["Channel", "Revenue", "Share"],
            [[(_name_desc(r["name"], desc.get(" ".join(str(r["name"]).split()).casefold())), ""),
              (trc(r["share"], _short_money(r["amount"])) if r.get("amount") is not None
               else "", "cp-fig"),
              (trc(r["share"], share(r["share"].get("value"))), "cp-fig cp-second")]
             for r in rows],
            ["c-name", "n", "n"], [46, 30, 24], share_kind="revenue_lines")
        total = trc(s["total"], dollars(s["total"]["value"]))
        card = _cp_card(f"Revenue by {s.get('noun_one') or 'business channel'}",
                        s.get("month"), body, total)
    elif record:
        _, rr = _record_rows(record)
        card = _cp_card("Business channels", None,
                        _cp_table(["Channel"], [[(_name_desc(n, d), "")] for n, d, _ in rr],
                                  ["c-name"]))
    else:
        return '<div></div>' + _cp_sources(f, payload)
    return card + _cp_sources(f, payload)


def _cp_bar(top5_html, top5, big_html, period, share_kind=None):
    mark = f' data-share="{esc(share_kind)}"' if share_kind else ""
    return (f'<div class="cp-conc"{mark}><div><p class="cp-fig-t">Customer concentration</p>'
            f'<div class="cp-per">{period}</div></div>'
            f'<div class="cp-bar" role="img" aria-label="Five largest customers {share(top5)}">'
            f'<i style="width:{top5 * 100:.1f}%;background:var(--chart-mono-1)"></i>'
            '<i style="flex:1;background:var(--chart-mono-2)"></i></div>'
            f'<div class="cp-scale"><span>Five largest customers &middot; <b>{top5_html}</b></span>'
            f'<span>Largest single customer &middot; <b>{big_html}</b></span></div></div>')


def render_company_concentration(payload):
    """Customer concentration as one bar: the five largest customers' share and the
    rest, the largest single customer on the scale. The month's customer detail
    file when the borrower sends one; otherwise the concentration the deal record
    states, with the document and year it comes from."""
    f = _company_fact(payload, "customers") or {}
    s = f.get("share") or {}
    rows = [r for r in s.get("rows") or [] if r.get("share")]
    if s.get("status") == "computed" and s.get("top5") and rows:
        return _cp_bar(_share_cell(s["top5"]), s["top5"]["value"] or 0,
                       _share_cell(rows[0]["share"]),
                       esc(f'{s.get("month") or ""}, {s.get("measure") or ""}'),
                       share_kind="customers")
    c = f.get("concentration") or {}
    if c.get("top5") is None:
        return ""
    ref = c.get("source") or {"name": "The deal record"}
    stores = payload.get("stores") or {}
    big = c.get("largest")
    big_html = (srclink(ref, ("&le;" if c.get("largest_is_max") else "") + share(big, 0),
                        stores) if big is not None else "not stated")
    return _cp_bar(srclink(ref, share(c["top5"], 0), stores), c["top5"], big_html,
                   esc(", ".join(x for x in (c.get("basis"), c.get("source_label")) if x)))


def render_company_end_markets(payload):
    """End markets as a table: each market with its description under the name, then
    what drives its demand."""
    f = _company_fact(payload, "end_markets")
    if not f or not f.get("present"):
        return ""
    t = f.get("table")
    s = f.get("share") or {}
    if t:
        cols, rr = _record_rows(t)
        labels = t.get("columns") or []
        heads = ["End market"] + labels[2:]
        rows = [[(_name_desc(n, d), "")]
                + [(_mark(esc(reader_prose(c or ""))), "") for c in rest] for n, d, rest in rr]
        body = _cp_table(heads, rows, ["c-name"] + ["c-text"] * len(labels[2:]),
                         [45, 55] if len(heads) == 2 else None)
    elif s.get("rows"):
        lines = [r for r in s["rows"] if r.get("type") in ("group", "line")]
        if any(r.get("share") for r in lines):
            rows = [[(_name_desc(r["name"]), ""),
                     (_share_cell(r.get("share")) if r.get("share") else "", "cp-fig")]
                    for r in lines]
            body = _cp_table(["End market", "Share"], rows, ["c-name", "n"],
                             share_kind="end_markets")
        else:
            # No detail file gives a share, so the column would be empty: list the markets.
            body = _cp_table(["End market"], [[(_name_desc(r["name"]), "")] for r in lines],
                             ["c-name"])
    else:
        return _cp_sources(f, payload)
    return _cp_card("End markets", None, body) + _cp_sources(f, payload)


def _cp_section(title, body):
    """A one-column Company section with its heading. A fact the record does not
    carry prints nothing, heading included."""
    return f'<div class="cp-sec one"><h3>{esc(title)}</h3>{body}</div>' if body else ""


def _cp_facts(f, payload, default_label):
    """A fact's lines as a facts list (element 12), one label and one value each, and
    its sources line. Empty when the fact has no line with text."""
    items = []
    for line in (f.get("before") or f.get("lines") or []):
        text = line.get("text")
        if not text:
            continue
        label = line.get("label") or default_label
        items.append(f"<dt>{esc(label)}</dt><dd>{_mark(esc(reader_prose(text)))}</dd>")
    if not items:
        return ""
    return '<dl class="cp-facts facts">' + "".join(items) + "</dl>" + _cp_sources(f, payload)


def render_company_ownership(payload):
    """The Ownership and structure section: a facts list, one label, one value."""
    f = _company_fact(payload, "ownership")
    if not f or not f.get("present"):
        return ""
    return _cp_section("Ownership and structure", _cp_facts(f, payload, "Ownership"))


def render_company_management(payload):
    """Management as a table: each officer with their title under the name, then the
    other parts the record keeps for them."""
    f = _company_fact(payload, "management")
    if not f or not f.get("present"):
        return ""
    t = f.get("table")
    if not t:
        return _cp_section("Management", _cp_facts(f, payload, "Officer"))
    cols = t.get("columns") or []
    _, rr = _record_rows(t)
    heads = ["Officer"] + cols[2:]
    rows = [[(_name_desc(n, d), "")]
            + [(_mark(esc(reader_prose(c))) if c else '<span class="muted">None stated</span>', "")
               for c in rest] for n, d, rest in rr]
    table = _cp_table(heads, rows, ["c-name"] + ["c-text"] * len(cols[2:]),
                      [28, 32, 40] if len(heads) == 3 else None)
    return _cp_section("Management",
                       f'<div class="cp-card cp-full"><div class="cp-wrap">{table}</div></div>'
                       + _cp_sources(f, payload))


def _term_method(row):
    """Where a facility term came from, and the note the deal background kept.

    The payload says which document the row was read from and, when documents
    disagree, which one the row shows and why (`method`)."""
    base = row.get("method") or (f'{row["label"]} as the deal record states it.')
    return f'{base} {row["note"]}' if row.get("note") else base


def _term_value(row, first=None):
    """A term's value: a date said plainly, a long term a headline and its points."""
    v = row.get("value")
    if row.get("kind") == "date":
        return first(esc(_pretty_when(v))) if first else esc(_pretty_when(v))
    return headline_cell(v, first=first)


def render_key_terms_card(sec, card, stores):
    """The card setup laid out: the headline strip, then the groups two to a row,
    then one sources line. Each value answers with the place it was read from."""
    def traced(x):
        hops = hop_list(refs_to_hops([x["source_ref"]] if x.get("source_ref") else [],
                                     stores))
        method = x.get("method") or (f'{x.get("label") or "The term"} as the deal '
                                     'record states it.')
        out = trc_raw(esc(x["value"]), method, hops)
        if x.get("conflict"):
            out += ' <span class="muted">&middot; sources differ</span>'
        return out

    def fees(x):
        body = "".join(f'<tr><td>{esc(f.get("name"))}</td><td class="n">'
                       f'{esc(by_unit(f.get("amount"), "usd")) if f.get("amount") is not None else ""}'
                       f'</td></tr>' for f in x["fees"])
        if x.get("total") is not None:
            n = len(x["fees"])
            hops = hop_list(refs_to_hops([x["source_ref"]] if x.get("source_ref") else [],
                                         stores))
            steps = ([{"l": f.get("name"), "n": f.get("amount"), "u": "usd",
                       **({"op": "+"} if i else {})} for i, f in enumerate(x["fees"])]
                     + [{"l": "Total", "n": x["total"], "u": "usd", "op": "=", "res": True}])
            total = trc_raw(esc(by_unit(x["total"], "usd")),
                            f"The sum of the {n} fee{'s' if n != 1 else ''} above.",
                            hops, steps)
            body += f'<tr class="tot"><td>Total</td><td class="n">{total}</td></tr>'
        notes = []
        if x.get("total_stated") is not None:
            notes.append(f"The deal record states a total of {by_unit(x['total_stated'], 'usd')}, "
                         + ("which does not match the fees above."
                            if x.get("total") is not None else
                            "and not every fee has an amount, so the fees are not added up."))
        if x.get("total_note"):
            notes.append(x["total_note"])
        note = "".join(f'<div class="kx-sub kx-totnote">{esc(t)}</div>' for t in notes)
        return f'<table class="kx-fees">{body}</table>{note}'

    def row(x):
        if x.get("fees"):
            val = fees(x)
        elif x.get("link"):
            val = esc(x["value"])
        else:
            val = traced(x)
        sub = x.get("sub")
        if x.get("link"):
            sub = (esc(sub or "") + f' <a class="jumpname" href="{esc(x["link"])}"'
                   f'{_covenant_jump(x["link"])}>'
                   f'Covenants tab <span class="arw">&#8599;</span></a>')
        else:
            sub = esc(sub) if sub else ""
        sub = f'<div class="kx-sub">{sub}</div>' if sub else ""
        return (f'        <tr><td class="kx-l">{esc(x.get("label"))}</td>'
                f'<td class="kx-v">{val}{sub}</td></tr>')

    strip = "".join(
        f'    <div class="cc"><span class="k">{esc(x.get("label"))}</span>'
        f'<span class="v">{traced(x)}</span>'
        + (f'<span class="s">{esc(x["note"])}</span>' if x.get("note") else "")
        + "</div>\n" for x in card.get("strip") or [])
    groups = "".join(
        f'    <div class="kx-g">\n      <h3>{esc(g.get("title"))}</h3>\n'
        f'      <table class="kx-t">\n' + "\n".join(row(x) for x in g["rows"])
        + '\n      </table>\n    </div>\n' for g in card.get("groups") or [])
    names = [srclink(s["ref"], esc(s["name"]), stores) if s.get("ref") else esc(s["name"])
             for s in card.get("sources") or []]
    foot = (f'  <div class="kx-foot">Sources: {"; ".join(names)}</div>\n' if names else "")
    return ('<div class="card kt kx">\n'
            + (f'  <div class="kx-strip">\n{strip}  </div>\n' if strip else "")
            + f'  <div class="kx-grid">\n{groups}  </div>\n' + foot + '</div>')


def render_deal_terms(payload, stores):
    sec = payload["sections"]["deal_terms"]
    if sec.get("card"):
        return render_key_terms_card(sec, sec["card"], stores)
    # One table, so every value lines up.
    return '<div class="card kt">\n' + _render_term_rows(payload, stores) + '\n</div>'


def _render_term_rows(payload, stores):
    sec = payload["sections"]["deal_terms"]
    rows = sec.get("rows") or []
    if not rows:
        return "".join(absent_note(r) for r in absent_for(payload, "deal_terms")) \
            or absent_note({"what": "Key terms",
                            "reason": "the deal record carries no facility terms."})

    def tr(row):
        refs = row.get("source_ref")
        refs = [refs] if isinstance(refs, dict) else (refs or [])
        if not row.get("present") and refs:
            # Not stated in any document, but setup worked out an estimate: the
            # row says not stated, and only its box carries the estimate.
            traced = trc_raw(_term_value(row), _term_method(row),
                             hop_list(refs_to_hops(refs, payload.get("stores") or {})))
            return (f'      <tr><td class="muted">{esc(row.get("label"))}</td>'
                    f'<td class="muted">{traced}</td></tr>')
        if not row.get("present"):
            return (f'      <tr><td class="muted">{esc(row.get("label"))}</td>'
                    f'<td class="muted">{esc(row.get("value"))}</td></tr>')
        # The term is read off the deal background rather than computed, and the
        # trace says so when clicked -- a figure with no answer is one a reader
        # cannot check. The background file itself is never named to the reader.
        hops = hop_list(refs_to_hops(refs, payload.get("stores") or {}))
        # A cut term's box holds its whole value after the method.
        full = (row.get("value") if row.get("kind") != "date"
                and headline_points(row.get("value"))[1] else None)
        if row.get("table"):
            # Several fees, each with its terms: a table, every cell answering with
            # the term's own trace.
            t = row["table"]
            cells = "".join(
                "<tr>" + "".join(f"<td>{trc_raw(_mark(esc(c)), _term_method(row), hops)}</td>"
                                 for c in r) + "</tr>" for r in t.get("rows") or [])
            table = (f'<table class="dt">{_colgroup(["c-name", "c-text"])}<tr>'
                     + "".join(f'<th>{esc(c)}</th>' for c in t.get("columns") or [])
                     + f"</tr>{cells}</table>")
            return (f'      <tr><td class="muted">{esc(row.get("label"))}</td>'
                    f'<td>{_component(table)}</td></tr>')
        traced = _term_value(row, first=lambda s: trc_raw(s, _term_method(row), hops,
                                                          full=full))
        if row.get("conflict"):
            # The box says which document the row shows and lists the others.
            traced += ' <span class="muted">&middot; sources differ</span>'
        return (f'      <tr><td class="muted">{esc(row.get("label"))}</td>'
                f'<td>{traced}</td></tr>')

    # One table, so every value starts at the same place. Two tables sized their
    # columns apart, and stacked in a half-width cell the second one's values
    # started further right, after a gap.
    body = [tr(r) for r in rows]
    cov = sec.get("covenant_summary_row") or {}
    if cov:
        value = (esc(cov.get("value")) if cov.get("present")
                 else esc(NOT_ON_FILE_WORDS))
        body.append(
            f'      <tr><td class="muted">{esc(cov.get("label") or "Financial covenants")}'
            f'</td><td>{value} &mdash; the thresholds and this month\'s result are on '
            f'the <a class="jumpname" href="{esc(cov.get("link") or "#sec-covenant")}"'
            f'{_covenant_jump(cov.get("link") or "#sec-covenant")}>'
            f'Covenants tab <span class="arw">&#8599;</span></a></td></tr>')
    return '    <table>\n' + "\n".join(body) + '\n    </table>'


def render_sources_line(refs, stores):
    """The right-aligned sources line under a Deal summary card: names only,
    separated by semicolons."""
    cited = []
    for s in refs:
        label = esc(s.get("name"))
        if s.get("dated"):
            label += f' ({esc(_pretty_when(s["dated"]))})'
        cited.append(srclink(s, label, stores))
    return ("Sources: " + "; ".join(cited)) if cited else ""


def render_transaction_sources(payload, stores):
    return render_sources_line(
        payload["sections"]["deal_transaction"].get("sources") or [], stores)


def render_security_facts(payload, stores):
    """Who holds the loan and at what basis, as a facts list of what the sources
    state. A column no document fills is left out, not named as missing."""
    sec = payload["sections"]["deal_security"]
    cols = sec.get("columns") or []
    total = next((r for r in sec.get("rows") or [] if r.get("kind") == "total"), None)
    cells = (total or {}).get("cells") or []
    figs = {f.get("label"): f for f in sec.get("figures") or []}
    rows = []

    def stated(i):
        return cells[i] if i < len(cells) and cells[i].get("value") is not None else None

    held = stated(1)
    if held:
        f = figs.get(cols[1]) if len(cols) > 1 else None
        shown = esc(by_unit(held["value"], held.get("unit"), sign=True))
        text = trc(f, shown) if f else shown
        rows.append(("Held at close", f"{text} at par"))
    cost = stated(2)
    if cost and abs(cost["value"] - 1.0) > 1e-9:
        f = figs.get(cols[2])
        shown = esc(by_unit(cost["value"], "%", sign=False))
        rows.append(("Cost", (trc(f, shown) if f else shown) + " of par"))
    elif held:
        rows.append(("Cost", "Par; no discount to par disclosed"))
    for i in range(3, len(cols)):
        c = stated(i)
        if c:
            f = figs.get(cols[i])
            shown = esc(by_unit(c["value"], c.get("unit"), sign=True))
            rows.append((cols[i], trc(f, shown) if f else shown))
    if sec.get("holder"):
        text = esc(sec["holder"])
        ref = sec.get("holder_ref")
        name = esc(str((ref or {}).get("name") or ""))
        if ref and name and f"under the {name}" in text:
            # The agreement's name answers with the document, as in the sources line.
            text = text.replace(f"under the {name}", f"under the {srclink(ref, name, stores)}", 1)
        rows.append(("Holder", text))
    if not rows:
        return ""
    return ('  <dl class="facts">\n' + "\n".join(
        f"    <dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in rows) + "\n  </dl>")


def render_security_sources(payload, stores):
    return render_sources_line(
        payload["sections"]["deal_security"].get("sources") or [], stores)


def _cut_box(text):
    """A traced-table cell's own box line (data-calc) holding a cut value in full."""
    if not text or not headline_points(text)[1]:
        return ""
    return f' data-calc="{esc(full_text_box(text).strip())}"'


CAP_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _cap_day(iso):
    """'2030-01-15' -> '15 Jan 2030'; the text as given when it is not a date."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso or "")[:10])
    if not m:
        return str(iso or "")
    return f"{int(m.group(3))} {CAP_MONTHS[int(m.group(2)) - 1]} {m.group(1)}"


def _cap_millions(value):
    return f"${value / 1_000_000:,.1f}M"


def _cap_text_hops(names):
    return [{"t": str(n), "h": None} for n in names if n]


def _cap_certificate_ref(payload):
    """The compliance certificate's source reference, or {}."""
    return (((payload["sections"].get("covenant_detail") or {}).get("preamble") or {})
            .get("certificate") or {}).get("source_ref") or {}


def _cap_certificate(payload):
    """'Covenant Calculation, 2026 Q2': the certificate file and the folder it sits in,
    with underscores read as spaces so a file stem reads as a name."""
    ref = _cap_certificate_ref(payload)
    path = str(ref.get("path_in_store") or ref.get("name") or "").replace("\\", "/")
    if not path:
        return None
    parts = [x for x in path.split("/") if x]
    stem = os.path.splitext(parts[-1])[0].replace("_", " ").strip()
    folder = parts[-2].replace("_", " ").strip() if len(parts) > 1 else ""
    # The folder names the period; leave it out when the file name already says it.
    return f"{stem}, {folder}" if folder and folder.casefold() not in stem.casefold() else stem


def _cap_short_rate(text):
    """The rate's first clause, for a deal record with no short rate line: the text up
    to its first semicolon or full stop, never the record's setup notes."""
    words = " ".join(str(text or "").split())
    if not words:
        return None
    first = re.split(r";\s|\.\s", words, maxsplit=1)[0].rstrip(".;")
    return first if len(first) <= 110 else first[:107].rsplit(" ", 1)[0] + "…"


def _cap_ebitda_word(sec, test):
    """The name of the EBITDA the multiples divide by. "TTM Covenant EBITDA" only when
    the leverage covenant is on Covenant EBITDA and its certified ratio reproduces our
    sum (funded debt, or else the card's debt rows, over our EBITDA, within 0.5%);
    otherwise the model row's own name."""
    ebitda = sec.get("ltm_ebitda") or {}
    own = f"TTM {ebitda.get('label') or 'EBITDA'}"
    if not test or "Covenant EBITDA" not in str(test.get("sub_label")):
        return own
    certified = (test.get("certified") or {}).get("value")
    # Funded debt from the balance sheet; without it, the debt rows the card shows.
    total = ((sec.get("funded_debt") or {}).get("total_ex_leases"))
    if not total:
        debt = [r for r in sec.get("rows") or [] if r.get("kind") == "debt"
                and r.get("id") != "total_funded_debt" and r.get("value") is not None]
        total = sum(r["value"] for r in debt) if debt else None
    if (certified and total and ebitda.get("value")
            and str(test.get("sub_label")).lstrip().startswith("Funded Debt")
            and abs(total / ebitda["value"] - float(certified)) <= 0.005 * float(certified)):
        return "TTM Covenant EBITDA"
    return own


def _cap_leverage_test(payload):
    """The leverage covenant's grid row (debt over EBITDA), or None."""
    for row in (payload["sections"].get("covenant_detail") or {}).get("grid") or []:
        words = str(row.get("sub_label") or "")
        if "EBITDA" in words and "Debt" in words:
            return row
    return None


def render_cap_basis(payload):
    """The capital structure's basis line, at the top of the card's text column."""
    if not (payload["sections"]["deal_capstructure"].get("rows")):
        return ""
    period = _pretty_period(payload["identity"].get("period"))
    return (f'      <p class="cs-sub">{esc(period)} · deduced from the balance sheet and '
            'the executed documents</p>')


def render_cap_sponsor(payload):
    """One line on the sponsor's equity at closing, where the deal record holds it."""
    sp = payload["sections"]["deal_capstructure"].get("sponsor")
    if not sp:
        return ""
    uses = [u for u in sp.get("uses") or [] if isinstance(u, dict) and u.get("amount_usd")]
    calc = "Sponsor equity at closing" + (": " + " plus ".join(
        f"${float(u['amount_usd']):,.0f} of {u.get('label') or u.get('use')}" for u in uses)
        if uses else ".") + ("." if uses else "")
    said = trc_raw(_cap_millions(float(sp["amount_usd"])), calc,
                   _cap_text_hops(sp.get("sources") or []))
    tail = ""
    if uses:
        bits = [f"{_cap_millions(float(u['amount_usd']))} {esc(u.get('use') or '')}" for u in uses]
        tail = ": " + (bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1])
    return f'      <p>The sponsor put in {said} of equity at closing{tail}.</p>'


def render_capstructure(payload, stores, keyed, empties):
    """The claims card: every claim on the company at the month end, with leverage.

    Each row is measured on the same date, so the columns hold for every row:
    the layer, how it ranks, its balance and its multiple of the twelve months'
    EBITDA. The card's title names the EBITDA the multiples divide by; the
    sources line sits under the card, right-aligned.
    """
    sec = payload["sections"]["deal_capstructure"]
    rows = sec.get("rows") or []
    if not rows:
        return "".join(absent_note(r) for r in absent_for(payload, "deal_capstructure")) \
            or absent_note({"what": "The capital structure",
                            "reason": "the period-end balance sheet carries no debt "
                                      "balance to deduce it from."})
    period = _pretty_period(payload["identity"].get("period"))
    ebitda = sec.get("ltm_ebitda") or {}
    certificate = _cap_certificate(payload)
    cert_ref = _cap_certificate_ref(payload)
    test = _cap_leverage_test(payload)
    word = _cap_ebitda_word(sec, test)
    net_test = bool(test) and str(test.get("sub_label") or "").lstrip().startswith("Net")

    def hops_of(refs):
        refs = [refs] if isinstance(refs, dict) else (refs or [])
        return hop_list(refs_to_hops([r for r in refs if isinstance(r, dict)], stores))

    title_fig = ""
    if ebitda.get("value") is not None:
        title_fig = " · " + word + " " + trc_raw(
            _cap_millions(ebitda["value"]),
            f"Monthly {ebitda.get('label') or 'EBITDA'} added over the twelve months to the "
            "month end, off the model's own row.",
            hops_of(ebitda.get("refs")), ebitda.get("steps"))
    certified = ""
    if test:
        value = (test.get("certified") or {}).get("value")
        limit = re.sub(r"^[^\d]*", "", str(test.get("test") or ""))
        if net_test:
            # The covenant tests net debt; these multiples are gross, so the certified
            # figure is named as the net test's, never set beside a gross multiple as if
            # it were the same measure.
            certified = (" This is gross debt. The covenant tests net debt"
                         + (f", certified at {float(value):.4f}x" if value is not None else "")
                         + (f" against a maximum of {limit}" if limit else "") + ".")
        else:
            certified = ((f" Certified at {float(value):.4f}x" if value is not None else "")
                         + (f"; maximum {limit}" if limit else "")
                         + ("." if value is not None or limit else ""))

    body = []
    for row in rows:
        if row.get("kind") == "equity":
            name, desc = "Equity at book", row.get("detail")
        elif row.get("id") == "our_instrument":
            name = row.get("short_label") or row.get("label")
            rate = row.get("rate_line") or _cap_short_rate(row.get("detail"))
            desc = " · ".join(x for x in (rate, ("matures " + _cap_day(row["maturity"]))
                                          if row.get("maturity") and row.get("rate_line") else None) if x)
        else:
            name, desc = row.get("label"), row.get("detail")
        value = ('<span class="small muted">&mdash;</span>' if row.get("value") is None
                 else trc_raw(by_unit(row["value"], row.get("unit") or "usd"),
                              row.get("calc") or "", hops_of(row.get("source_ref"))))
        if row.get("multiple") is None:
            multiple = '<td class="r" style="color:var(--muted-foreground)">&mdash;</td>'
        else:
            calc = (f"{name} over the twelve months' EBITDA: ${row['value']:,.0f} ÷ "
                    f"${ebitda['value']:,.0f}." + certified)
            multiple = ('<td class="r fig">' + trc_raw(
                f"{row['multiple']:.2f}x", calc,
                hops_of(row.get("multiple_ref")) + (hops_of(cert_ref) if cert_ref else []),
                row.get("multiple_steps")) + '</td>')
        if row.get("strong"):
            name = f"<b>{esc(name)}</b>"
        else:
            name = esc(name)
        body.append(
            '          <tr>'
            f'<td><div class="cs-name">{name}</div>'
            + (f'<div class="cs-desc">{esc(desc)}</div>' if desc else '') + '</td>'
            f'<td>{esc(row.get("ranking")) or "&mdash;"}</td>'
            f'<td class="r fig">{value}</td>' + multiple + '</tr>')
    names = {"balance_sheet": f"{period} balance sheet", "schedule": "Debt-service schedule",
             "deal_record": "Deal record"}
    found = [(names[x["kind"]], x.get("ref")) for x in sec.get("sources") or []
             if x.get("kind") in names]
    if not found:  # a payload built before the card listed its sources
        found = [(f"{period} balance sheet", None), ("Deal record", None)]
    if certificate:
        found.insert(len(found) - 1 if found[-1][0] == "Deal record" else len(found),
                     (certificate, cert_ref or None))
    sources = "; ".join(srclink(ref, esc(name), stores) if ref else esc(name)
                        for name, ref in found)
    return ('    <div class="cs-card">\n'
            '      <div class="cs-card-h"><p class="cs-title">Claims on the company</p>'
            f'<p class="cs-desc">{esc(period)}{title_fig}</p></div>\n'
            '      <div class="cs-scroll"><table class="cs-t">\n'
            '        <colgroup><col style="width:42%"><col style="width:17%">'
            '<col style="width:24%"><col style="width:17%"></colgroup>\n'
            f'        <thead><tr><th>Layer</th><th>Ranking</th><th class="r">{esc(period)}</th>'
            '<th class="r">× EBITDA</th></tr></thead>\n'
            '        <tbody>\n' + "\n".join(body) + '\n        </tbody></table></div>\n'
            '    </div>\n'
            f'    <div class="cs-foot">Sources: {sources}</div>')


def render_cap_security(payload):
    """The security behind our loan: its parts as a facts list where the deal record
    holds them, else the record's own sentence."""
    sec = payload["sections"]["deal_capstructure"]
    pkg = sec.get("security_package")
    if not pkg:
        text = sec.get("security")
        return ('  <div class="cs-sec">\n    <h3>Security package</h3>\n'
                f'    <p class="small">{esc(text)}</p>\n  </div>') if text else ""
    facts = []
    lien = " · ".join(x for x in (pkg.get("lien"), ("guaranteed by " + str(pkg["guarantor"]))
                                  if pkg.get("guarantor") else None) if x)
    if lien:
        facts.append(f"      <dt>Lien</dt><dd>{esc(lien)}</dd>")
    collateral = [c for c in pkg.get("collateral") or [] if c]
    if collateral:
        facts.append('      <dt>Collateral</dt><dd><ul class="cs-coll">'
                     + "".join(f"<li>{esc(c)}</li>" for c in collateral) + "</ul></dd>")
    if pkg.get("account_control"):
        facts.append(f"      <dt>Account control</dt><dd>{esc(pkg['account_control'])}</dd>")
    docs = [d for d in pkg.get("documents") or [] if isinstance(d, dict) and d.get("name")]
    if docs:
        dates = {d.get("effective") for d in docs}
        if len(dates) == 1 and None not in dates:
            both = "both" if len(docs) == 2 else "all"
            line = "; ".join(d["name"] for d in docs) + (
                f"; effective {_cap_day(docs[0]['effective'])}" if len(docs) == 1
                else f"; {both} effective {_cap_day(docs[0]['effective'])}")
        else:
            line = "; ".join(d["name"] + (f" (effective {_cap_day(d['effective'])})"
                                          if d.get("effective") else "") for d in docs)
        facts.append(f"      <dt>Documents</dt><dd>{esc(line)}</dd>")
    sources = "; ".join([d["name"] for d in docs] + ["Deal record"])
    return ('  <div class="cs-sec">\n    <h3>Security package</h3>\n'
            '    <dl class="cs-facts">\n' + "\n".join(facts) + '\n    </dl>\n'
            f'    <div class="cs-foot" style="margin-top:10px">Sources: {esc(sources)}</div>\n'
            '  </div>')


def basis_note(key, content):
    """A linked disclosure; empty sections have no control."""
    if not content:
        return ""
    label = {"collateral": "Collateral metrics", "covenant": "Covenant detail & stress",
             "history": "Covenant history", "stress": "Forward stress",
             "trend": "Trend chart"}[key]
    return (f'<div class="basis-wrap"><button type="button" class="basis-toggle" '
            f'aria-label="Basis note: {esc(label)}" aria-expanded="false" aria-controls="basis-{key}">'
            f'ⓘ</button><div class="basis-note" id="basis-{key}" hidden>'
            f'{content}</div></div>')


# ========================================================== covenant producers
def render_preamble(payload, stores):
    pre = payload["sections"]["covenant_detail"].get("preamble") or {}
    bits = []
    agreement = pre.get("agreement") or {}
    if agreement.get("source_ref") or agreement.get("text"):
        label = "the loan and security agreement"
        if agreement.get("dated"):
            label = f'the loan agreement dated {esc(_pretty_when(agreement["dated"]))}'
        bits.append(srclink(agreement.get("source_ref") or {}, label, stores,
                            detail="the financial-covenant section"))
    for a in (pre.get("amendments") or []):
        name = a.get("label") or a.get("name") or a.get("id")
        label = " ".join(str(x) for x in (a.get("dated"), name) if x)
        bits.append(srclink(a.get("source_ref") or {**a, "name": a.get("name") if a.get("path_in_store") else name}, esc(label), stores,
                            detail=a.get("text")))
    lead = ("" if not bits else ", ".join(bits) + ". ")
    rule = "" if pre.get("either_or") else esc(pre.get("rule_plain") or "")
    cert = pre.get("certificate") or {}
    cert_words = ""
    ref = cert.get("source_ref") or {}
    if ref.get("name"):
        who = cert.get("signer")
        when = cert.get("signed_date")
        named = srclink(ref, "the compliance certificate for this month", stores)
        if who and when:
            cert_words = (f' The certified figures come from {named}, signed by '
                          f'{esc(who)} on {esc(_pretty_when(when))}.')
        elif who:
            cert_words = (f' The certified figures come from {named}, signed by '
                          f'{esc(who)}.')
        else:
            cert_words = f' The certified figures come from {named}.'
    return f'{lead}{rule}{cert_words}'


def _headroom_bar(h, tone):
    """Each side's headroom as design system element 17 on its reference scale:
    -40% to +40% of the limit, hatched past either end. The scale's ends are drawn by
    the stylesheet: they are the scale, not figures the run produced. The value the bar draws is the
    headroom the engine worked out; the bar does no arithmetic of its own beyond the
    width it is drawn at."""
    if not isinstance(h, dict) or h.get("pct") is None:
        return ""
    p = h["pct"] * 100
    w = min(abs(p), 40) / 40 * 50
    over = " over" if abs(p) > 40 else ""
    fill = (f'<i class="fill right{over}" style="left:50%;width:{w:.2f}%"></i>' if p >= 0 else
            f'<i class="fill left{over}" style="right:50%;width:{w:.2f}%"></i>')
    return (f'<div class="headroom cov-hr" data-tone="{tone}"><div class="track">{fill}</div>'
            f'<div class="scale"><b>{pct(h["pct"])}</b></div></div>')


def render_covenant_grid(payload, stores, keyed, empties):
    sec = payload["sections"]["covenant_detail"]
    grid = sec.get("grid") or []
    figs = figures_by_id(payload)
    pre = sec.get("preamble") or {}
    cert_ref = (pre.get("certificate") or {}).get("source_ref") or {}
    if not grid:
        recs = absent_for(payload, "covenant_detail", {"covenant_no_result"})
        return ("".join(absent_note(r) for r in recs) or absent_note(
            {"what": "The covenant grid",
             "reason": "no financial covenant result was produced for this month."})
            + render_analytical(payload))
    rows = []
    for g in sorted(grid, key=lambda g: (RESULT_RANK.get(g.get("result_word"), 3),
                                         str(g.get("name") or ""))):
        model = g.get("model") or {}
        cert = g.get("certified") or {}
        unit = model.get("unit") or cert.get("unit") or "usd"
        name = (f'{esc(g.get("name"))}'
                + (f'<br><span class="small muted">{esc(g.get("sub_label"))}</span>'
                   if g.get("sub_label") else ""))
        test = (srclink(g.get("threshold_ref") or {}, esc(g.get("test")), stores)
                if g.get("test") else "&mdash;")
        if cert.get("value") is None:
            cert_cell = ('<span class="small muted">no certified figure for this '
                         'covenant</span>')
        else:
            st = str(cert.get("status") or "").lower()
            certified_figure = next((f for f in sec.get("figures") or []
                                     if f.get("covenant_id") == g.get("id")
                                     and f.get("field") == "cert_value" and f.get("current")), None)
            cert_trace = (trc(certified_figure, by_unit(cert["value"], unit)) if certified_figure else
                          trc_raw(by_unit(cert["value"], unit), "Borrower-certified value.",
                                  hop_list(refs_to_hops([dict(cert_ref, kind="certified-transcription")], stores))))
            cert_cell = (cert_trace
                         + (f' <span class="pill" data-tone="{STATUS_TONE.get(st, "neutral")}">'
                            f'{STATUS_WORD.get(st, esc(cert.get("status")))}</span>'
                            if st else "")
                         + _headroom_bar(cert.get("headroom"), STATUS_TONE.get(st, "neutral")))
        f = figs.get(model.get("figure_id"))
        if model.get("value") is None:
            model_cell = '<span class="small muted">not measured this month</span>'
        elif f is not None:
            model_cell = trc(f, by_unit(model["value"], unit))
        else:
            model_cell = by_unit(model["value"], unit)
        if model.get("value") is not None:
            st = str(model.get("status") or "").lower()
            model_cell += (f' <span class="pill" data-tone="{STATUS_TONE.get(st, "neutral")}">'
                           f'{STATUS_WORD.get(st, esc(model.get("status")))}</span>'
                           if st else "")
            model_cell += _headroom_bar(model.get("headroom"), STATUS_TONE.get(st, "neutral"))
        # A covenant with no result this period (a suspended test) is "not tested" in
        # the rule book's words; it used to print an escaped dash in the "to confirm" tone.
        word = g.get("result_word")
        delta_text = (keyed.get("COVENANT_DELTAS") or {}).get(str(g.get("id")))
        if g.get("reconciliation_reason"):
            delta_text = esc(g["reconciliation_reason"]) + (" " + delta_text if delta_text else "")
        if not delta_text:
            empties.append(f"COVENANT_DELTAS[{g.get('id')}]")
            delta = '<span class="muted" data-box="COVENANT_DELTAS">&mdash;</span>'
        else:
            # One clause in the column; the full explanation, when the writer gave one,
            # opens from (i). No tinted box: amber is the at-risk tone, not a note's.
            detail = (keyed.get("COVENANT_DELTA_DETAILS") or {}).get(str(g.get("id")))
            delta = delta_text + (
                f' <div class="basis-wrap"><button type="button" class="basis-toggle" '
                f'aria-label="Full note: {esc(g.get("name"))}" aria-expanded="false" '
                f'aria-controls="cov-note-{esc(g.get("id"))}">&#9432;</button>'
                f'<div class="basis-note" id="cov-note-{esc(g.get("id"))}" hidden>{detail}</div></div>'
                if detail else "")
        tone, shown = ((RESULT_TONE.get(word, "info"), RESULT_WORD.get(word, esc(word)))
                       if word else ("neutral", "Not tested"))
        rows.append(
            f'      <tr data-row="covenant"><td>{name}</td>'
            f'<td class="n">{test}</td>'
            f'<td>{cert_cell}</td>'
            f'<td>{model_cell}</td>'
            f'<td class="small cov-note">{delta}</td>'
            f'<td><span class="pill" data-tone="{tone}">{shown}</span></td></tr>')
    return ('  <table>\n'
            '    <thead><tr><th>Covenant</th><th class="n">Test</th>'
            '<th>Certified (borrower)</th><th>Model</th>'
            '<th>&Delta; / note</th><th>Result</th></tr></thead>\n'
            '    <tbody>\n' + "\n".join(rows) + '\n    </tbody>\n  </table>'
            + render_analytical(payload))


def render_analytical(payload):
    """A reading the agreement does not contain, kept apart from the covenants.

    An analytical row may re-compute leverage on an adjusted EBITDA basis, so the
    memo can set the agreement basis, the adjusted basis
    and the certified figure side by side. It is the strongest thing the memo can say
    about a certified figure it cannot reproduce -- and it is not a covenant, so it
    sits under the grid saying so, with no status chip and no seat in the history.
    """
    sec = payload["sections"]["covenant_detail"]
    figs = sec.get("figures") or []
    hist = [h for h in (sec.get("history") or []) if h.get("analytical")]
    if not hist:
        return ""
    rows = []
    for h in hist:
        actual = _current(figs, h["id"], "actual")
        req = _current(figs, h["id"], "required")
        if actual is None:
            continue
        name = re.sub(r"^\s*ANALYTICAL\s*[—-]\s*", "", str(h.get("name") or ""))
        rows.append(f'      <tr data-method="{mth(actual.get("calc"))}">'
                    f'<td>{esc(name)}</td>'
                    f'<td class="n">{trc(actual, sign=True)}</td>'
                    f'<td class="n">{trc(req, sign=True) if req else "&mdash;"}</td></tr>')
    if not rows:
        return ""
    return ('\n  <div class="callout readnote" data-tone="neutral"><span class="body"><b>Not a covenant '
            'of the loan.</b> The reading below is our own, shown because it is the '
            'closest basis we can find to the figure the borrower certified. The '
            'agreement sets no such test, so passing it would not be compliance.</span></div>\n'
            '  <div class="tblwrap">\n  <table class="traced">\n'
            '    <thead><tr><th>Analytical reading</th><th class="n">Our figure</th>'
            '<th class="n">Covenant level it is set against</th></tr></thead>\n'
            '    <tbody>\n' + "\n".join(rows) + '\n    </tbody>\n  </table>\n  </div>')


def _current(figs, cov_id, field):
    for f in figs:
        if f.get("covenant_id") == cov_id and f.get("field") == field and f.get("current"):
            return f
    return None


def render_stress_facts(payload, stores):
    """The traced arithmetic a forward read has to agree with.

    Two facts and no scenario: where the agreement's own schedule goes next, and what
    size of move puts each test on its threshold. The scenario prose is the analyst's, in the box below.
    """
    si = payload["sections"]["covenant_detail"].get("stress_inputs") or {}
    figs = figures_by_id(payload)
    hist = {h["id"]: h.get("name") or h["id"]
            for h in (payload["sections"]["covenant_detail"].get("history") or [])}
    rows = []
    for s in (si.get("schedule_steps") or []):
        name = hist.get(s.get("covenant"), s.get("covenant"))
        when = _pretty_date(s.get("test_date"))
        text = srclink(s.get("source_ref") or {},
                       by_unit(s.get("required"), s.get("unit")), stores)
        rows.append(f'      <tr><td>{esc(name)} &mdash; the level required at '
                    f'{esc(when)}</td><td class="n">{text}</td></tr>')
    # The room the tightest test has today is the grid's headroom, so it lives there
    # once (every fact in one place) and is not repeated here.
    for b in (si.get("breakevens") or []):
        hops = hop_list(refs_to_hops(b.get("source_ref") or [], stores))
        rows.append(f'      <tr><td>{esc(b.get("label"))}</td>'
                    f'<td class="n">'
                    f'{trc_raw(by_unit(b.get("value"), b.get("unit")), b.get("calc"), hops)}'
                    f'</td></tr>')
    if not rows:
        recs = absent_for(payload, "covenant_detail", {"schedule_absent"})
        return "".join(absent_note(r) for r in recs) or absent_note(
            {"what": "The stress arithmetic",
             "reason": "no covenant result for this month carries a level to measure "
                       "a move against."})
    return ('  <div class="tblwrap">\n  <table class="traced">\n'
            '    <tbody>\n' + "\n".join(rows) + '\n    </tbody>\n  </table>\n  </div>')


# The matrix runs one column per test date, so a full word in every cell makes it
# unreadable at twenty-four columns. One letter each, coloured, with the legend
# above it and the figures one click inside every cell.
HISTORY_MARK = {"pass": ("P", "success"), "at_risk": ("A", "warning"), "at-risk": ("A", "warning"),
                "breach": ("B", "danger"), "not_evaluable": ("n/e", "neutral"),
                "n/e": ("n/e", "neutral"), "unresolved": ("Unresolved", "info")}
# Reasons a test could not be evaluated, in the reader's words rather than the
# engine's own tag.
NOT_EVALUABLE_WORDS = {
    "insufficient_history": "the window this test needs reaches back before the "
                            "workbook's first month, so no figure can be built",
    "missing_inputs": "the workbook has no figure for one of the lines this test "
                      "is built from",
    "no_threshold": "the agreement sets no level for this date",
}


def _plain_reason(reason):
    key = str(reason or "").strip()
    if key in NOT_EVALUABLE_WORDS:
        return NOT_EVALUABLE_WORDS[key]
    return plain_calc(key.replace("_", " ")) if key else ""


def _steps_text(markup):
    """A figure for a trace STEP: the steps table is plain text, not markup."""
    return (str(markup).replace("&times;", "x").replace("&mdash;", "—")
            .replace("&minus;", "-").replace("&amp;", "&"))


def render_covenant_history(payload):
    hist = [h for h in (payload["sections"]["covenant_detail"].get("history") or [])
            if not h.get("analytical")]
    if not hist:
        return ""
    dates = sorted({t["test_date"] for h in hist for t in h["tests"] if t.get("test_date")})
    if not dates:
        return ""
    head = "".join(f'<th class="n">{esc(_short_date(d))}</th>' for d in dates)
    teaser = ""
    body = []
    for h in hist:
        by = {t.get("test_date"): t for t in h["tests"]}
        tally = h.get("tally") or {}
        n = len(h["tests"])
        # The lead states the tally's own arithmetic. A row of six untestable
        # months once read "passed all 6 tests" -- a false statement over its own
        # n/e cells -- because anything short of a breach was called a pass.
        if tally.get("unresolved"):
            lead = (f'{tally["unresolved"]} of {n} tests unresolved; '
                    f'{tally.get("pass", 0)} passed, {tally.get("at_risk", 0)} at-risk, '
                    f'{tally.get("breach", 0)} breached, '
                    f'{tally.get("not_evaluable", 0)} could not be measured')
        elif tally.get("breach"):
            lead = f'breached {tally["breach"]} of {n} tests'
        elif tally.get("pass", 0) == n:
            lead = f'passed all {n} tests'
        elif tally.get("pass", 0):
            lead = (f'passed {tally["pass"]} of {n} tests; the rest could not '
                    f'be measured')
        else:
            lead = f'none of the {n} tests could be measured'
        if tally.get("breach") and not teaser:
            teaser = f'{h.get("name")} — {lead}'
        unit = "ratio" if h.get("primitive") in ("max_ratio", "min_coverage") else "usd"
        cells = []
        for d in dates:
            t = by.get(d)
            if t is None:
                cells.append('<td class="n muted">&mdash;</td>')
                continue
            st = str(t.get("status") or "").lower()
            mark, tone = HISTORY_MARK.get(st, (esc(st), "neutral"))
            steps = []
            if t.get("required") is not None:
                steps.append({"l": "Required",
                              "v": _steps_text(by_unit(t["required"], unit))})
            if t.get("actual") is not None:
                steps.append({"l": "Our figure",
                              "v": _steps_text(by_unit(t["actual"], unit))})
            if t.get("cert_value") is not None:
                steps.append({"l": "Borrower-certified figure",
                              "v": _steps_text(by_unit(t["cert_value"], unit))})
            steps.append({"l": "Result",
                          "v": STATUS_WORD.get(st, st), "res": True})
            why = _plain_reason(t.get("reason"))
            calc = (f'{h.get("name")} at {_pretty_date(d)}'
                    + (f' — {why}' if why else '')
                    + ('. The borrower certified this date as well.'
                       if t.get("cert_status") else ''))
            cell = trc_raw(f'<span class="pill" data-tone="{tone}">{mark}</span>', calc,
                           _model_hops(payload, None), steps)
            cells.append(f'<td class="n">{cell}</td>')
        body.append(f'      <tr><td>{esc(h["name"])} '
                    f'<span class="small muted">({esc(lead)})</span></td>'
                    + "".join(cells) + '</tr>')
    legend = ('  <p class="small muted" style="margin:0 0 8px"><span class="pill" data-tone="success">P</span> '
              'passed &middot; <span class="pill" data-tone="warning">A</span> passed within 15% of the level '
              '&middot; <span class="pill" data-tone="danger">B</span> below what the agreement requires '
              '&middot; <span class="pill" data-tone="neutral">n/e</span> could not be evaluated '
              '&middot; <span class="pill" data-tone="info">Unresolved</span> requires reconciliation. '
              '<b>Open any cell</b> for that test\'s required level and our '
              'figure.</p>\n')
    return ('\n<details class="card snapbox" id="box-cov-history">\n'
            '  <summary><h3>Covenant history</h3>'
            f'<span class="sbx-teaser">{esc(teaser)}</span>'
            '<span class="chev" aria-hidden="true">&#9656;</span></summary>\n'
            f'  <div class="sbx-body">\n'
            + basis_note("history", _certified_note(hist, dates)) + legend +
            '<div class="tblwrap">\n  <table>\n'
            f'    <thead><tr><th>Covenant</th>{head}</tr></thead>\n'
            '    <tbody>\n' + "\n".join(body) +
            '\n    </tbody>\n  </table>\n  </div></div>\n</details>')



def _certified_note(hist, dates):
    """Which of these verdicts the borrower's own certificate stands behind.

    Every cell in this table reads the same, so a row of Pass / Pass / At-risk /
    Breach looks equally settled all the way across. It is not: the borrower files a
    compliance certificate for the reported month, and the earlier months are our own
    calculation from the model with nothing to check them against. A reader taking a
    breach to the borrower needs to know which it is.
    """
    certified = sorted({t.get("test_date") for h in hist for t in h["tests"]
                        if t.get("cert_status") and t.get("test_date")})
    if not certified:
        return ('  <p class="small muted" style="margin:0 0 8px">Every verdict here '
                'is our own calculation from the model. No compliance certificate '
                'from the borrower was read for any of these dates.</p>\n')
    if len(certified) >= len(dates):
        return ('  <p class="small muted" style="margin:0 0 8px">Each verdict here is '
                'our own calculation, and the borrower filed a compliance '
                'certificate for every one of these dates.</p>\n')
    said = ", ".join(_pretty_date(d) for d in certified)
    return ('  <p class="small muted" style="margin:0 0 8px">A compliance certificate '
            f'from the borrower was read for {esc(said)}. The other dates are our own '
            'calculation from the model, with nothing from the borrower to check them '
            'against.</p>\n')


def render_farout(payload, stores):
    """Covenants whose next test is more than a year out.

    One row each, no stress rows and no strip chip: they are stated so a reader
    knows they exist, and left out of everything that implies they bind this month.
    A borrower with none of them gets no block, which is the common case.
    """
    rows = payload["sections"]["covenant_detail"].get("far_out") or []
    if not rows:
        return ""   # nothing to state, so no block (show what the sources contain)
    trs = []
    for r in rows:
        threshold = esc(r.get("threshold")) if r.get("threshold") else "&mdash;"
        if r.get("threshold_ref"):
            threshold = srclink(r["threshold_ref"], threshold, stores)
        trs.append(f'      <tr><td>{esc(r.get("name") or r.get("id"))}</td>'
                   f'<td class="n">{esc(_pretty_date(r.get("first_test_date"))) if r.get("first_test_date") else "not scheduled yet"}</td>'
                   f'<td class="n">{threshold}</td></tr>')
    return ('  <h3 style="margin-top:14px">Not tested within the next 12 months</h3>\n'
            '  <div class="tblwrap">\n  <table>\n'
            '    <thead><tr><th>Covenant</th><th class="n">First test</th>'
            '<th class="n">Threshold</th></tr></thead>\n'
            '    <tbody>\n' + "\n".join(trs) + '\n    </tbody>\n  </table>\n  </div>')


# ========================================================= financials producers
def _basis_line(payload, section, kind):
    """The grey line under a review's heading: the months shown, any summary
    columns, and the unit the table prints in."""
    t = payload["sections"][section].get("table")
    if not t:
        return ""
    months = t.get("months") or []
    ytd = t.get("ytd_months") or []
    # The period, the summary columns and the unit, on the grey line under the
    # heading (design system: a table card's period sits on a grey line). How a
    # summary column is made lives in that column's own box, and the source in the
    # sources line that closes the review.
    if kind == "balance":
        bits = [f'{_span_words(months)}, period-end balances']
    elif t.get('totals'):
        bits = [f'{_span_words(months)}, monthly, with '
                + _and_list([esc(col['label']) for col in t['totals']])]
    elif ytd:
        bits = [f'{_span_words(months)}, monthly, with the year to date ({_span_words(ytd)})']
    else:
        bits = [f'{_span_words(months)}, monthly']
    if t.get('window_note'):
        bits.append(esc(t['window_note']))
    scale = _display_scale(t)
    if scale == 1000:
        # A worked example makes the unit stick: the reader sees 6,018 and the
        # sentence says what it is.
        ex = next((r["cells"][-1] for r in (t.get("rows") or [])
                   if (r.get("unit") or "usd") == "usd"
                   and r.get("cells") and r["cells"][-1]), None)
        said = ("" if ex is None else
                f" &mdash; {usd(ex / scale)} means ${abs(ex) / 1e6:.2f}MM")
        bits.append(f"Figures in thousands of dollars{said}")
    elif scale != 1:
        bits.append(f"Figures in US dollars divided by {scale:g}")
    else:
        bits.append("All figures in US dollars")
    return " &middot; ".join(bits)


def _statement_sources(payload, section):
    """The sources line that closes a statement review: names only, right-aligned."""
    t = payload["sections"][section].get("table")
    if not t:
        return ""
    ref = _model_ref(payload)
    months = t.get("months") or []
    cited = srclink(ref, esc(ref["name"]), payload.get("stores") or {},
                    detail=f'{t.get("sheet")}, {_span_words(months)}')
    return f'  <p class="tx-foot">Sources: {cited}</p>\n'


def _display_scale(t):
    """The unit a statement table PRINTS in — the borrower's own reporting unit.

    The payload's figures are always exact dollars; the page shows them the way
    the finance reader spreads them, in the model's own thousands, and the corner
    header plus the basis line say so. The trace behind each cell still opens on
    the exact dollar figure.
    """
    return float((t.get("display") or {}).get("scale") or 1)


def _unit_word(scale):
    return {1: "(US$)", 1000: "($000)", 1000000: "($MM)"}.get(int(scale),
                                                              f"(US$ / {scale:g})")


# Why a statement cell is blank, in the reader's words. The payload keeps the
# run's own technical reason per cell (row["unavailable"]); the page translates
# it here, so a blank cell's popup and the one note under the table say the
# cause without set-up vocabulary. First match wins; a reason no pattern knows
# still gets a plain clause, never the raw text.
STATEMENT_GAP_WORDS = [
    (r"^Required input (?P<line>.+?) unavailable: (?P<months>.+)$", "input", None),
    (r"^Required (?:input|statement operand) unavailable at (?P<months>[A-Z][a-z]{2} \d{4}): (?P<line>.+)$",
     "input", None),
    (r"^Statement cash-after-debt-service definition reference is not configured",
     "cash_unset", "because the covenant terms on file do not define cash after debt service"),
    (r"^Statement ", "cash_unmatched", "their definition could not be matched to the workbook"),
    (r"^Shared EBITDA definition reference does not resolve",
     "ebitda_unmatched", "because the model's EBITDA does not match the covenant's EBITDA definition"),
    (r"^Multiple covenant identities", "covenant_many", "because more than one covenant test could supply it"),
    (r"^Selected covenant .* has no unique evaluable result", "covenant_missing",
     "because the covenant test has no result for that date"),
    (r"negative multiple", "negative", "because the multiple is negative, so it carries no meaning"),
    (r"^Declared ratio tests do not uniquely bind", "covenant_unbound",
     "because the covenant tests do not say which debt and EBITDA it uses"),
    (r"crosses a declared basis break", "basis_break",
     "because the comparison would cross a change in reporting basis"),
    (r"TTM EBITDA is nonpositive", "ttm_nonpositive", "because trailing 12-month EBITDA is zero or negative"),
    (r"^Zero denominator: (?P<line>.+)$", "zero", None),
    (r"^Zero prior-year revenue", "zero_prior", "because revenue a year earlier is zero"),
    (r"^Zero revenue denominator", "zero_revenue", "because revenue is zero"),
    (r"^Configured debt position unavailable", "debt_missing", "because the workbook has no debt figure for that month"),
    (r"^Configured input row is absent or ambiguous", "row_unmatched",
     "because a line it needs is missing from the workbook or appears more than once"),
    (r"has no unique archived value", "archive_missing", "because the analysis saved no figure for it"),
    (r"^Model has no ", "no_month", "because the workbook has no column for that month"),
    (r"ratio expression", "ratio_total", "because the total could not be rebuilt from the ratio's parts"),
    (r"^No reported value", "blank", "blank in the workbook"),
]


def _month_key(label):
    parts = str(label).split()
    if len(parts) == 2 and parts[0][:3] in [m[:3] for m in MONTHS] and parts[1].isdigit():
        return int(parts[1]) * 12 + [m[:3] for m in MONTHS].index(parts[0][:3])
    return None


def _month_runs(labels):
    """Month labels as compact calendar runs: "Jan–Aug 2024", "Nov 2024–Feb 2025, Jun 2025"."""
    keyed = sorted({(_month_key(m), str(m)) for m in labels if _month_key(m) is not None})
    runs = []
    for key, label in keyed:
        if runs and key == runs[-1][1][0] + 1:
            runs[-1][1] = (key, label)
        else:
            runs.append([(key, label), (key, label)])
    out = []
    for (_a, first), (_b, last) in runs:
        if first == last:
            out.append(first)
        elif first.split()[1] == last.split()[1]:
            out.append(first.split()[0] + "–" + last)
        else:
            out.append(first + "–" + last)
    return ", ".join(out + [str(m) for m in labels if _month_key(m) is None])


def _and_list(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# The note's short name for each cash-after-debt-service line, by row group.
CASH_LINE_NAMES = {
    "statement.cash_capex": "cash capex",
    "statement.cash_tax": "cash tax",
    "statement.cash_interest": "cash interest",
    "statement.scheduled_principal": "scheduled principal",
    "statement.cash_after_debt_service": "cash after debt service",
    "statement.cash_after_debt_service_margin": "cash after debt service margin",
}


def _statement_gaps(why):
    """[(cause, plain words, input line, input months)] for one cell's stated reason."""
    out = []
    # A reason may join several (one per month); a tail that is only a
    # qualifier of the part before it ("...; no model substitution.") adds nothing.
    for part in [p.strip() for p in str(why or "").split("; ") if p.strip()]:
        for pattern, cause, words in STATEMENT_GAP_WORDS:
            hit = re.search(pattern, part)
            if not hit:
                continue
            line = (hit.groupdict().get("line") or "").strip().rstrip(".")
            months = [m.strip() for m in (hit.groupdict().get("months") or "").split(",") if m.strip()]
            if cause == "zero":
                words = "because " + line + " is zero"
            out.append((cause + (":" + line if line else ""), words, line, months))
            break
    return out or [("other", "the run gives no figure here", "", [])]


def _gap_words(cause, words, line, months):
    if cause.startswith("input:"):
        return ("because the workbook has no " + _and_list(line.split(", ")) + " figure for "
                + _month_runs(months))
    return words


def statement_gap_note(rows, columns, months):
    """The one note under a statement table: every blank cell, grouped by cause.

    `rows` is [(row, column key, reason)] in table order; `columns` the table's
    (key, label) pairs. Same-cause cells share one clause, their months as a
    compact range and their total columns by name.
    """
    causes = {}
    for row, key, why in rows:
        for cause, words, line, inputs in _statement_gaps(why):
            entry = causes.setdefault(cause, {"words": words, "line": line, "inputs": [], "rows": {}})
            entry["inputs"] += inputs
            entry["rows"].setdefault(id(row), [row, []])[1].append(key)
    labels = dict(columns)
    every = [key for key, _label in columns]
    clauses = []
    for cause, entry in causes.items():
        spans = {}
        for row, keys in entry["rows"].values():
            keys = [k for k in every if k in keys]
            spans.setdefault(tuple(keys), []).append(row)
        subjects = []
        for keys, group in spans.items():
            if cause.startswith("cash_"):
                # Name only the cash lines that are blank here: one whose operands
                # are filled keeps its figures when only the total disagrees.
                names = [CASH_LINE_NAMES.get(r.get("group")) or str(r.get("label") or "").strip() for r in group]
                who = "the " + _and_list(names) + (" lines" if len(names) > 1 else " line")
            else:
                who = _and_list([str(r.get("label") or "").strip() for r in group])
            where = []
            if list(keys) != every:
                shown = [k for k in keys if k in months]
                totals = [labels[k] for k in keys if k not in months]
                if shown:
                    where.append(_month_runs(shown))
                if totals:
                    where.append("the " + _and_list(totals) + " column" + ("s" if len(totals) > 1 else ""))
            subjects.append(who + (" for " + " and ".join(where) if where else ""))
        clauses.append(_and_list(subjects) + ", " + _gap_words(cause, entry["words"], entry["line"], entry["inputs"]))
    return ("Not shown: " + "; ".join(clauses) + ".") if clauses else ""


def statement_as_reported_note(rows, columns, months):
    """The note under a statement naming the rows no standard line took.

    Only rows the placement step marked "other" and that carry a figure in at
    least one of the table's `columns` are named. A heading row with no figure
    is left to the gap note, which names it as blank. A month built before
    statement rows carried a role names none, so it prints no note.
    """
    def has_figure(row):
        return any((row['cells'][months.index(key)] if key in months else row.get(key)) is not None
                   for key, _label in columns)
    labels = [str(r.get("label") or "").strip() for r in rows if r.get("role") == "other" and has_figure(r)]
    labels = [label for label in labels if label]
    if not labels:
        return ""
    one = len(labels) == 1
    if any("," in label for label in labels):
        # A label with its own comma ("PP&E, net") would blur a comma-joined list.
        named = labels[0] if one else "; ".join(labels[:-1]) + "; and " + labels[-1]
    else:
        named = _and_list(labels)
    return ("Shown as the borrower reports " + ("it" if one else "them") + ", because "
            + ("it does" if one else "they do") + " not match a standard line: " + named + ".")


def statement_gap_heads(why):
    """The month-free part of each clause the table note prints for this reason."""
    return list(dict.fromkeys(
        _gap_words(*gap).split(" figure for ")[0] if gap[0].startswith("input:") else gap[1]
        for gap in _statement_gaps(why)))


def statement_gap_words(why):
    """One blank cell's reason, for its popup."""
    words = "; ".join(dict.fromkeys(_gap_words(*gap) for gap in _statement_gaps(why)))
    return words[len("because "):] if words.startswith("because ") else words


STATEMENT_TITLES = [("income_review", "Income statement review"),
                    ("cashflow_review", "Cash flow review"),
                    ("balance_review", "Balance sheet review")]


def statement_gaps_text(payload, section):
    """The 'Not shown: ...' sentence for one statement: every blank cell and every
    line left out, grouped by cause. Data quality prints it; the table does not
    (the design system's rule: a page does not list what it lacks)."""
    t = payload['sections'].get(section, {}).get('table')
    if not t:
        return ''
    months = t['months']
    totals = t.get('totals')
    if totals is None:
        year = (t.get('ytd_months') or months or ['? ?'])[-1].split()[-1]
        totals = [{'id': 'ytd', 'label': 'YTD '+year, 'months': t['ytd_months']}] if t.get('flow') and t.get('ytd_months') else []
    columns = [(mo, mo) for mo in months] + [(col['id'], col['label']) for col in totals]
    gaps = []
    for row in t['rows']:
        for key, _label in columns:
            value = row['cells'][months.index(key)] if key in months else row.get(key)
            why = (row.get('unavailable') or {}).get('YTD' if key == 'ytd' else key)
            if value is None:
                why = why or 'No reported value at the named model input/period.'
            if why:
                gaps.append((row, key, why))
    for row in t.get('omitted_rows') or []:
        gaps.extend((row, key, row.get('reason')) for key, _label in columns)
    return statement_gap_note(gaps, columns, months)


def render_table(payload, section, title):
    """One flat statement and its exact print panels; folding never changes values."""
    t = payload['sections'][section].get('table')
    if not t:
        recs = absent_for(payload, section, {'table_absent'})
        return ''.join(absent_note(r) for r in recs) or absent_note(
            {'what': title, 'reason': 'the reporting carries no rows for this statement.'})
    months = t['months']
    scale = _display_scale(t)
    totals = t.get('totals')
    if totals is None:
        year = (t.get('ytd_months') or months or ['? ?'])[-1].split()[-1]
        totals = [{'id': 'ytd', 'label': 'YTD '+year, 'months': t['ytd_months']}] if t.get('flow') and t.get('ytd_months') else []
    columns = [(mo, mo) for mo in months] + [(col['id'], col['label']) for col in totals]
    groups = {r['group'] for r in t['rows'] if r.get('role') == 'child'}
    gaps = []
    prefix = 'statement-' + section

    def col_hops(key):
        col_months = [key] if key in months else next(col['months'] for col in totals if col['id'] == key)
        # One list for the whole column, so each month's file shares one heading.
        return hop_list([{'store': t.get('model_store'), 'path_in_store': t.get('model_path_in_store'),
                          'sheet': t['sheet'], 'url': t.get('model_url'), 'period': mo,
                          'upstream': [dict(u, period=u.get('period') or mo) for u in (t.get('column_sources') or {}).get(mo) or []],
                          'coverage': (t.get('column_coverage') or {}).get(mo) or [], 'coverage_error': t.get('coverage_error')}
                         for mo in col_months])

    def table_html(cols, printing=False):
        # Paper never opens a trace, so the print panels carry figures and row
        # methods only; the per-cell traces live once, in the screen table.
        heading = ''.join('<th class="n">' + esc(label) + '</th>' if printing else
                          '<th class="n" data-col="' + esc(key) + '"><span class="trc" data-hops=\'' + esc(json.dumps(col_hops(key))) +
                          '\' data-calc="' + esc('Reported month '+label if key in months else 'The declared '+label+' statement window.') +
                          '">' + esc(label) + '</span></th>' for key, label in cols)
        body = []
        for index, row in enumerate(t['rows']):
            row_id = prefix + '-row-' + str(index)
            label = esc(row['label'])
            if not printing and row.get('role') == 'standard' and row.get('group') in groups:
                controls = ' '.join(prefix+'-row-'+str(i) for i,r in enumerate(t['rows']) if r.get('role') == 'child' and r.get('group') == row['group'])
                label = '<button type="button" class="statement-toggle" data-statement-group="' + esc(row['group']) + '" aria-expanded="false" aria-controls="' + controls + '">' + label + '</button>'
            cells = []
            for key, _label in cols:
                value = row['cells'][months.index(key)] if key in months else row.get(key)
                unit = (row.get('unit') or 'usd').lower()
                shown = (share(value) if unit in ('pct', '%', 'percent') else ratio(value) if unit in ('x', 'ratio') else
                         '&mdash;' if value is None else f'{value:.1f} days' if unit == 'days' else usd(value/scale))
                trace_key = 'YTD' if key == 'ytd' else key
                why = (row.get('unavailable') or {}).get(trace_key)
                if value is None:
                    why = why or 'No reported value at the named model input/period.'
                if why and not printing:
                    gaps.append((row, key, why))
                covered, requested = row.get(key+'_months_covered'), row.get(key+'_months_requested')
                if covered is not None and covered < (requested or 0):
                    shown += f' <span class="cmp">({covered} of {requested} months carried data)</span>'
                if printing:
                    cells.append('<td class="n' + (' spot' if key not in months else '') + '">' + shown + '</td>')
                    continue
                refs = (row.get('trace_refs') or {}).get(trace_key)
                hops = hop_list(refs_to_hops(refs, payload.get('stores') or {})) if refs is not None else col_hops(key)
                # The row states its method once, on the row. A cell carries only what
                # is particular to its own figure: how a total column is made, or why
                # the figure is not shown. A cell with nothing of its own answers with
                # the row's method.
                calc = ''
                if value is None and why:
                    # A blank cell answers why it is blank, and only that: it was not
                    # arrived at, so it names no method and no source.
                    cells.append('<td class="n' + (' spot' if key not in months else '') + '" data-gap'
                                 ' data-calc="' + esc('Not shown: ' + statement_gap_words(why) + '.') +
                                 '" data-hops=\'[]\'>' + shown + '</td>')
                    continue
                if key not in months:
                    if row.get('ytd_is_closing_balance'):
                        calc += " The closing month's balance, not the sum of monthly balances."
                    elif row.get('kind') in ('stock', 'opening'):
                        calc += ' The exact opening/closing endpoint, not a sum of balances.'
                    elif unit in ('pct','%','percent'):
                        calc += ' The ratio of supporting totals, not the sum of monthly percentages.'
                    elif unit == 'usd':
                        calc += ' The monthly inputs, added up.'
                if why:
                    calc += ' Not shown: ' + statement_gap_words(why) + '.'
                calc = calc.strip()
                cells.append('<td class="n' + (' spot' if key not in months else '') + '"' +
                    (' data-calc="' + esc(calc) + '"' if calc else '') +
                    ' data-hops=\'' + esc(json.dumps(hops, sort_keys=True)) + '\'>' + shown + '</td>')
            attrs = ' data-role="' + esc(row.get('role') or 'other') + '" data-group="' + esc(row.get('group') or '') + '"'
            if not printing:
                # The model line the row reads, so a jump link can name the row it lands on.
                attrs += ' id="' + row_id + '" data-row="' + esc(row.get('model_row_label') or row['label']) + '"'
            body.append('<tr' + attrs + ' data-method="' + mth(_row_method(row)) + '"><td>' + label + '</td>' + ''.join(cells) + '</tr>')
        # The screen table names its latest month: a jump link lands in that column.
        latest = '' if printing or not months else ' data-latest="' + esc(months[-1]) + '"'
        return ('<table class="traced statement-table" data-statement-section="' + section + '"' + latest + ' data-statement-layout="' +
                ('print' if printing else 'screen') + '" data-statement-columns=\'' + esc(json.dumps([key for key,_ in cols])) +
                '\'><thead><tr><th>' + esc(title) + ' ' + _unit_word(scale) + '</th>' + heading + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table>')

    controls = ('<div class="statement-controls"><button type="button" class="btn outline sm" data-statement-view aria-pressed="false">Every line</button>'
                '<span>Open a standard line to see the borrower\'s lines that add up to it.</span></div>') if groups else ''
    screen = '<div class="statement-screen">' + controls + '<div class="statement-frame">' + table_html(columns) + '</div></div>'
    panels = ''.join('<section class="statement-print-panel"><h3>' + esc(title) + ' — columns ' + str(start+1) + '–' +
        str(min(start+6,len(columns))) + ' of ' + str(len(columns)) + '</h3>' + table_html(columns[start:start+6], True) + '</section>'
        for start in range(0,len(columns),6))
    # Lines the run could not fill in any column are left out of the table;
    # the same note names them and says why.
    for row in t.get('omitted_rows') or []:
        gaps.extend((row, key, row.get('reason')) for key, _label in columns)
    # What the table leaves blank or out is said once, in Data quality
    # (statement_gaps_text); each blank cell's own box still says why.
    footnotes = ''
    reported = statement_as_reported_note(t['rows'], columns, months)
    footnotes = ('<p class="statement-as-reported">' + esc(reported) + '</p>' if reported else '') + footnotes
    coverage = [r for r in t['rows'] if r.get('fold_coverage')]
    scope = ''.join('<p class="statement-scope">' + esc(r['label'] + ': ' + r['method']) + '</p>' for r in coverage)
    return '<div class="statement" data-statement="' + section + '">' + screen + '<div class="statement-print">' + panels + '</div>' + scope + footnotes + '</div>'


# The run's own method lines for these rows say how the plugin came by the figure,
# not how it is made. The page prints the reader's words instead, from this one
# place (statement_values.py keeps the run's own line in the payload).
_LEGACY_LEVERAGE = "Quoted from the covenant test result for each month; never worked out again here."
_DAY_METHOD = {
    "statement.dso_days": "Accounts receivable at month end \u00f7 the month's revenue \u00d7 the days in the month.",
    "statement.dpo_days": "Accounts payable at month end \u00f7 the month's operating cost of goods sold \u00d7 the days in the month.",
    "statement.dio_days": "Inventory at month end \u00f7 the month's operating cost of goods sold \u00d7 the days in the month.",
}


def _row_method(row):
    """A statement row's method line, in the reader's words. The days rows' formulas
    live here only, so every run, saved or new, prints the same wording."""
    m = row.get("method") or "As reported."
    if row.get("group") in _DAY_METHOD:
        return _DAY_METHOD[row["group"]]
    if m == _LEGACY_LEVERAGE:
        return "The leverage figure from that month's covenant test."
    return m


def _col_calc(t, col, ytd_head="YTD"):
    if col != ytd_head:
        return f"The borrower's {t['sheet'].lower()} for {col}."
    n = len(t.get("ytd_months") or [])
    return (f"The {n} months of this fiscal year to date, added up. Balances are never "
            f"added this way, so only the flow statements carry this column.")


def render_revenue_quality(payload, stores):
    """The recurring-revenue block, when the module that measures it ran."""
    rq = payload["sections"]["income_review"].get("revenue_quality")
    if not rq:
        return ""
    rows = []
    for leg in (rq.get("waterfall") or []):
        hops = hop_list(refs_to_hops(leg.get("source_ref") or [], stores))
        rows.append(f'      <tr><td>{esc(leg.get("label"))}</td>'
                    f'<td class="n">'
                    f'{trc_raw(by_unit(leg.get("value"), leg.get("unit") or "usd"), leg.get("calc") or leg.get("label"), hops)}'
                    f'</td></tr>')
    table = ("" if not rows else
             '    <div class="tblwrap">\n    <table>\n'
             '      <thead><tr><th>Recurring revenue bridge</th>'
             '<th class="n">US$</th></tr></thead>\n'
             '      <tbody>\n' + "\n".join(rows) + '\n      </tbody>\n    </table>\n'
             '    </div>')
    ret = rq.get("retention") or {}
    bits = []
    if ret.get("gross") is not None:
        bits.append(f'Gross retention <b>{share(ret["gross"])}</b>')
    if ret.get("net") is not None:
        bits.append(f'net retention <b>{share(ret["net"])}</b>')
    basis = f' <span class="small muted">({esc(ret["basis"])})</span>' \
        if ret.get("basis") else ""
    side = ("" if not bits else
            '    <ul class="small" style="margin-top:6px">\n      <li>'
            + ", ".join(bits) + basis + '</li>\n    </ul>')
    return ('  <h3 style="margin-top:12px">Revenue quality</h3>\n'
            '  <div class="grid2">\n' + table + "\n" + side + '\n  </div>')


LIQUIDITY_ORDER = ["cash", "cash-floor", "burn-1m", "burn-3m-avg",
                   "months-to-floor-1m", "months-to-floor-3m"]

# With no cash floor for the month the runway block has nothing to measure months
# against; it prints only the figures it has, and Data quality says so once. "No
# floor" covers more than "no covenant": a minimum-cash covenant whose first step
# comes later, a gap step in force, or a threshold that is not a number all read
# as no floor (three_statement_analysis.resolve_cash_floor), so the sentence says
# only what is true in every case.
NO_FLOOR_WORDS = ("No cash floor is in force or could be read for this month, so "
                  "months to a floor are not worked out.")


def _no_floor(rec):
    """The record a run writes when no cash floor applies to the month (old runs and new)."""
    return (str(rec.get("what") or "") == "Cash floor"
            and rec.get("kind") in ("runway_not_measured", "cash_floor_absent"))


def _months_between(window):
    """'2026-04..2026-06' as its months, oldest first: ['2026-04', '2026-05', '2026-06']."""
    m = re.fullmatch(r"(\d{4})-(\d{2})\.\.(\d{4})-(\d{2})", str(window or ""))
    if not m:
        return []
    y, mo, y2, mo2 = (int(x) for x in m.groups())
    out = []
    while (y, mo) <= (y2, mo2) and len(out) < 36:
        out.append(f"{y:04d}-{mo:02d}")
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return out


def _short_month(period):
    """'2026-04' the way the statement tables head their columns: Apr 2026."""
    full = _pretty_period(period)
    return f"{full[:3]} {full.split()[-1]}" if full and " " in str(full) else full


def _net_change_by_month(payload, label, months, scale):
    """The cash flow statement's own monthly change in cash, in dollars, when the
    review shows the line the burn was read from."""
    t = (payload["sections"].get("cashflow_review") or {}).get("table") or {}
    row = next((r for r in t.get("rows") or []
                if label and (r.get("model_row_label") or r.get("label")) == label), None)
    if row is None:
        return None
    out = []
    for mo in months:
        word = _short_month(mo)
        if word not in (t.get("months") or []):
            return None
        v = row["cells"][t["months"].index(word)]
        if v is None:
            return None
        out.append((word, v * scale))
    return out


def _liquidity_trace(payload, f, figs_by_field):
    """Each runway figure's own box: what it is, its labelled lines, and only the
    sources it reads. The engine's working note stays in the archive for audit; it
    names settings files and variables a reader cannot act on."""
    field, v = f.get("field"), f.get("value")
    hops = f.get("hops") or []
    period = payload.get("identity", {}).get("period")
    month = _pretty_period(period) or "the month"
    mon = _short_month(period) or month
    cash_hops = [h for h in hops if ".." not in str(h.get("period") or "")][:1]
    change = next((h for h in hops if ".." in str(h.get("period") or "")), None)
    window = _months_between(change.get("period")) if change else []
    sheet = str((cash_hops[0].get("sheet") if cash_hops else "") or "balance sheet").lower()
    if field == "cash":
        return f"Cash at the end of {month}, as the {sheet} reports it.", [], cash_hops
    if field == "burn_1m" and v is not None:
        last = dict(change) if change else None
        if last:
            last["period"] = window[-1] if window else last.get("period")
            last["cells"] = str(last.get("cells") or "").split(":")[-1] or None
            ups = [u for u in last.get("upstream") or [] if u.get("period") == last["period"]]
            last["upstream"] = ups or last.get("upstream") or []
        if v < 0:
            steps = [{"l": f"Net change in cash, {mon}", "v": usd(-v)},
                     {"l": "Cash added, last month", "v": usd(-v), "res": True}]
            return (f"{month}'s change in cash from the cash flow statement. Cash grew, "
                    "so the row shows the cash added.", steps, [last] if last else [])
        steps = [{"l": f"Net change in cash, {mon}", "v": usd(-v)},
                 {"l": "Cash burn, last month", "v": usd(v), "res": True}]
        return (f"{month}'s change in cash from the cash flow statement, with the sign "
                "turned: a fall in cash is a burn.", steps, [last] if last else [])
    if field == "burn_3m_avg" and v is not None:
        span = (f"{_pretty_period(window[0])} to {_pretty_period(window[-1])}"
                if len(window) > 1 else month)
        short_span = (f"{_short_month(window[0])}–{_short_month(window[-1])}"
                      if len(window) > 1 else mon)
        scale = float(f.get("scaled_by") or 1.0)
        monthly = _net_change_by_month(payload, change.get("label") if change else None,
                                       window, scale)
        if monthly and abs(-sum(x for _m, x in monthly) / len(monthly) - v) > 1:
            monthly = None      # the review's line is not the one the burn read
        steps = ([{"l": f"Net change in cash, {m}", "v": usd(x)} for m, x in monthly]
                 if monthly else
                 [{"l": f"Average net change in cash, {short_span}", "v": usd(-v)}])
        if v < 0:
            steps.append({"l": "Average cash added", "v": usd(-v), "res": True})
            return (f"The average monthly change in cash over {span}. Cash grew on "
                    "average, so the row shows the cash added.", steps,
                    [change] if change else [])
        steps.append({"l": "Average, with the sign turned", "v": usd(v), "res": True})
        return (f"The average monthly change in cash over {span}, with the sign turned: "
                "a fall in cash is a burn.", steps, [change] if change else [])
    if field and field.startswith("months_to_floor") and v is not None:
        burn = figs_by_field.get("burn_1m" if field.endswith("1m") else "burn_3m_avg") or {}
        cash = figs_by_field.get("cash") or {}
        floor = figs_by_field.get("cash_floor") or {}
        steps = [{"l": "Cash", "v": usd(cash.get("value"))},
                 {"l": "Less the cash floor", "v": usd(floor.get("value"))},
                 {"l": "Divided by the monthly burn", "v": usd(burn.get("value"))},
                 {"l": f.get("label") or "Months to the floor",
                  "v": _steps_text(by_unit(v, "months")), "res": True}]
        return ("Cash above the floor, divided by the monthly burn.", steps,
                cash_hops + ([change] if change else []))
    if field == "cash_floor":
        return (f"The minimum cash this facility must hold at {month}.", [], hops)
    return f.get("calc"), [], hops


def render_liquidity(payload, stores):
    """How long the cash lasts, printed from the run rather than worked out here.

    Both burn bases show side by side because they answer differently and the memo's
    own rule for the liquidity read turns on which of them has a figure. A memo that
    computed its own runway published a third number matching neither archived one
    and traceable to nothing, so this prints the archived figures and each
    one answers when clicked.
    """
    block = payload["sections"]["balance_review"].get("liquidity") or {}
    rows = block.get("rows") or []
    figs = figures_by_id(payload)
    if not rows:
        recs = absent_for(payload, "balance_review", {"liquidity_absent"})
        return "".join(absent_note(r) for r in recs)
    order = {k: i for i, k in enumerate(LIQUIDITY_ORDER)}
    by_field = {f.get("field"): f for f in figs.values()
                if str(f.get("id") or "").startswith("liquidity.")}
    trs = []
    for row in sorted(rows, key=lambda r: (order.get(str(r.get("id")), 99),
                                           str(r.get("id")))):
        if row.get("value") is None:
            # Only figures print. An older run also wrote "Floor unresolved" rows
            # for a deal with no floor; Data quality now says that once.
            continue
        f = figs.get(row.get("figure_id"))
        label = row.get("label")
        text = by_unit(row.get("value"), row.get("unit"))
        if row.get("field") in ("burn_1m", "burn_3m_avg") and row["value"] < 0:
            # A negative burn is cash coming in: say so, with a positive figure.
            label = str(label).replace("Cash burn", "Cash added")
            text = by_unit(-row["value"], row.get("unit"))
        if f is not None:
            calc, steps, hops = _liquidity_trace(payload, f, by_field)
            cell = trc_raw(text, calc, hop_list(hops), steps)
        else:
            cell = trc_raw(text, block.get("calc"),
                           hop_list(refs_to_hops(block.get("source_ref") or [], stores)))
        trs.append(f'      <tr><td>{esc(label)}</td>'
                   f'<td class="n">{cell}</td></tr>')
    gaps = "".join(
        f'  <p class="small muted" style="margin:6px 0 0">'
        f'<b>{esc(a.get("what"))}:</b> {esc(str(a.get("reason") or "").rstrip("."))}.</p>\n'
        for a in absent_for(payload, "balance_review", {"runway_not_measured"})
        if not _no_floor(a))
    return ('  <div class="tblwrap">\n  <table>\n'
            '    <tbody>\n' + "\n".join(trs) + '\n    </tbody>\n  </table>\n  </div>\n'
            + gaps)


def aging_bucket_name(label):
    """An aging bucket the way a reader says it: Current, 1–30 days, Over 90 days."""
    s = str(label or "").strip()
    m = re.fullmatch(r"(\d+)\s*-\s*(\d+)(?:\s*days?)?", s, re.I)
    if m:
        return f"{m.group(1)}–{m.group(2)} days"
    m = re.fullmatch(r"(?:>|over\s*)(\d+)(?:\s*days?)?|(\d+)\s*\+(?:\s*days?)?", s, re.I)
    if m:
        return f"Over {m.group(1) or m.group(2)} days"
    return s[:1].upper() + s[1:]


def render_aging(payload, stores):
    """Receivables and payables by age, when the export was delivered."""
    ag = payload["sections"]["balance_review"].get("aging")
    if not ag:
        return ""
    tables = []
    when = ag.get("as_of") or _pretty_period(payload.get("identity", {}).get("period"))
    for side, title in (("ar", "Receivables"), ("ap", "Payables")):
        block = ag.get(side) or {}
        refs = block.get("source_refs") or []
        # The export's own rows; the model cells the run read for days outstanding
        # belong to that figure, not to a bucket.
        export = [r for r in refs if not r.get("cells")] or refs
        total_refs = [r for r in export if isinstance(r.get("row"), int)] or export
        bucket_refs = [r for r in export if not isinstance(r.get("row"), int)] or export
        bucket_hops = hop_list(refs_to_hops(bucket_refs, stores))
        total_hops = hop_list(refs_to_hops(total_refs, stores))
        both_hops = hop_list(refs_to_hops(bucket_refs + [r for r in total_refs
                                                          if r not in bucket_refs], stores))
        word = title.lower()
        buckets = block.get("buckets") or []
        if not buckets and block.get("total") is None:
            continue
        trs = []
        for b in buckets:
            name = aging_bucket_name(b.get("label"))
            amount = trc_raw(usd(b.get("value")),
                             f"{name} {word} at {when}, as the borrower's aging export "
                             f"lists them.", bucket_hops)
            pct = (trc_raw(share(b.get("pct")),
                           f"{name} {word} as a share of all {word} at {when}.",
                           both_hops,
                           [{"l": name, "v": usd(b.get("value"))},
                            {"l": f"All {word}", "v": usd(block.get("total"))},
                            {"l": "Share", "v": _steps_text(share(b.get("pct"))), "res": True}])
                   if block.get("total") else
                   trc_raw(share(b.get("pct")),
                           f"{name} {word} as a share of all {word} at {when}.", both_hops))
            trs.append(f'      <tr><td>{esc(name)}</td>'
                       f'<td class="n">{amount}</td>'
                       f'<td class="n small">{pct}</td></tr>')
        if block.get("total") is not None:
            total = trc_raw(usd(block["total"]),
                            f"All {word} at {when}: the export's total row. The buckets "
                            f"above add up to it.", total_hops)
            trs.append(f'      <tr><td><b>Total</b></td>'
                       f'<td class="n"><b>{total}</b></td>'
                       f'<td class="n small">&mdash;</td></tr>')
        tables.append('    <div class="tblwrap">\n    <table>\n'
                      f'      <thead><tr><th>{title} by age (US$)</th>'
                      '<th class="n">Amount</th><th class="n">Share</th></tr></thead>\n'
                      '      <tbody>\n' + "\n".join(trs)
                      + '\n      </tbody>\n    </table>\n    </div>')
    if not tables:
        return ""
    # A card's period goes on a grey line under its title, not on the title line.
    as_of = ("" if not ag.get("as_of") else
             f'  <p class="card-period">{esc(ag["as_of"])}</p>\n')
    return ('  <h3 class="sub-h">A/R and A/P aging</h3>\n' + as_of +
            '  <div class="grid2">\n' + "\n".join(tables) + '\n  </div>')


# =============================================================== files producers
FILE_GROUP_WORDS = [
    ("loan_documentation", "Loan documentation"),
    ("underwriting", "Underwriting &amp; diligence"),
    ("monthly_reporting", "Monthly reporting"),
    ("budget", "Budget &amp; forecast"),
    ("borrower_submissions", "All borrower submissions"),
    ("working_analysis", "Working analysis artifacts"),
]
ARCHIVE_ROW_ID = "working_analysis.archived_outputs"


def registry_rows(payload):
    """The registry's rows, with this run's archived outputs collapsed into one.

    The archive holds one file per analysis module, and a reader auditing sources
    needs to know they exist -- not to open six machine files. So they become ONE
    row whose location is described in words, exactly as the spec asks, and the
    count says how many there are.
    """
    docs = payload["sections"]["files_registry"].get("documents") or []
    rows, archived = [], []
    for d in docs:
        if d.get("group") == "working_analysis" and d.get("id") != "working_analysis.model":
            archived.append(d)
            continue
        rows.append(d)
    if archived:
        n = len(archived)
        rows.append({"id": ARCHIVE_ROW_ID, "group": "working_analysis",
                     "name": "Archived analysis outputs",
                     "words": f'{n} analysis result{"" if n == 1 else "s"} from this run, '
                              f'kept with the monitoring workbook in this borrower\'s '
                              f'monitoring folder',
                     "dated": f'{_pretty_period(payload["identity"].get("period"))} run',
                     "url": None, "linked": False})
    rows = _with_month_inputs(payload, rows)
    rows = _collapse_submissions(rows)
    order = {g: i for i, (g, _w) in enumerate(FILE_GROUP_WORDS)}
    return sorted(rows, key=lambda d: (order.get(d.get("group"), len(order)),
                                       str(d.get("name"))))


def _ym(v):
    """A registry date as YYYY-MM, when it is one: "2026-06", "June 2026", "Jun 2026"."""
    s = str(v or "").strip()
    if re.match(r"\d{4}-\d{2}", s):
        return s[:7]
    m = re.fullmatch(r"([A-Za-z]{3})[a-z]*\s+(\d{4})", s)
    if m and m.group(1).title() in MONTH_ABBR:
        return f"{m.group(2)}-{MONTH_ABBR.index(m.group(1).title()) + 1:02d}"
    return None


def _collapse_submissions(rows):
    """Every file the borrower submitted stays listed, one row per file name: the
    latest opens from the name, and the line says how many there are and the months
    they cover. Ninety rows saying the same sentence buried the five that matter."""
    subs = [d for d in rows if d.get("group") == "borrower_submissions"]
    by_name = {}
    for d in subs:
        by_name.setdefault(_registry_name(d), []).append(d)
    out = [d for d in rows if d.get("group") != "borrower_submissions"]
    for name, docs in by_name.items():
        if len(docs) == 1:
            out.append(docs[0])
            continue
        months = sorted(m for m in (_ym(d.get("dated")) for d in docs) if m)
        # "Sep 2024 –" stays on one line when the date column is narrow (phones).
        short = lambda m: _short_month(m).replace(" ", "\u00a0")
        latest = max(docs, key=lambda d: (_ym(d.get("dated")) or "", bool(_web_url(d.get("url")))))
        row = dict(latest, words=f"{len(docs)} files",
                   note=f"{len(docs)} files the borrower submitted; not independently assessed.",
                   dated=(None if not months else
                          html.unescape(_span_words([short(months[0]), short(months[-1])]))
                          .replace(" \u2013", "\u00a0\u2013")
                          if months[0] != months[-1] else short(months[0])))
        out.append(row)
    return out


def _with_month_inputs(payload, rows):
    """A file this month's figures read beyond the statement package -- the aging
    export -- is listed under Monthly reporting too, not only among the borrower's
    submissions."""
    ag = (payload["sections"].get("balance_review") or {}).get("aging") or {}
    refs = list(ag.get("source_refs") or [])
    for side in ("ar", "ap"):
        refs += (ag.get(side) or {}).get("source_refs") or []
    have = {(d.get("store"), d.get("path_in_store")) for d in rows
            if d.get("group") == "monthly_reporting"}
    period = payload.get("identity", {}).get("period")
    added = []
    for r in refs:
        key = (r.get("store"), r.get("path_in_store"))
        if r.get("cells") or not r.get("path_in_store") or key in have:
            continue
        have.add(key)
        twin = next((d for d in rows if (d.get("store"), d.get("path_in_store")) == key), {})
        added.append({"id": "monthly_reporting.aging." + _registry_name(
                          {"name": r["path_in_store"]}),
                      "group": "monthly_reporting",
                      "name": twin.get("name") or r["path_in_store"],
                      "store": r.get("store"), "path_in_store": r["path_in_store"],
                      "sheet": None, "url": twin.get("url") or r.get("url"),
                      "dated": period,
                      "note": "The receivables and payables aging export the aging tables read."})
    return rows + added


def _dated_words(v):
    """What a registry line is dated or covers: a day, a month or a span of months.
    A longer note in the record -- why this file was chosen -- is not a date."""
    if not v:
        return None
    s_ = str(v).strip()
    if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", s_):
        return _pretty_when(s_)
    if len(s_) <= 30:
        return s_
    m = re.search(r"covering (\d{4}-\d{2}) through (\d{4}-\d{2})", s_)
    if m:
        # plain text: the cell escapes it
        return html.unescape(_span_words([_short_month(m.group(1)), _short_month(m.group(2))]))
    return None


def render_files_registry(payload, keyed, empties):
    """The registry as the design system's description table (element 30, as the
    Company card draws it): each document's name with what it is under it, and the
    date it carries or covers on the right."""
    rows = registry_rows(payload)
    if not rows:
        return absent_note({"what": "The source-document registry",
                            "reason": "this run names no document it rests on."})
    out, seen = [], None
    for d in rows:
        if d.get("group") != seen:
            seen = d.get("group")
            head = dict(FILE_GROUP_WORDS).get(seen, str(seen).replace("_", " ").title())
            out.append(f'      <tr class="grp"><td colspan="2">{head}</td></tr>')
        name = esc(_registry_name(d))
        url = _web_url(d.get("url"))
        if url:
            name = (f'<a class="doclink" target="_blank" rel="noopener" '
                    f'href="{esc(url)}">{name}</a>')
        if d.get("id") != ARCHIVE_ROW_ID:
            file_name = os.path.basename(str(d.get("path_in_store") or "").replace("\\", "/")) or _registry_name(d)
            src = {"n": short_file_name(file_name), "f": SEP.join([p for p in (file_name, d.get("sheet")) if p]),
                   "c": f"page {d['page']}" if d.get("page") is not None else "",
                   "q": _registry_box(d)[len(_registry_name(d) + " - "):]}   # a file name may hold " - " itself
            name = (f'<span class="{"srclink" if url else "srcmiss"}"'
                    + (f' data-href="{esc(url)}"' if url else "")
                    + f' title="{esc(_registry_box(d))}"'
                    + f" data-src='{esc(json.dumps(src, sort_keys=True))}'>{name}</span>")
        cell = name
        if d.get("words") and len(str(d["words"])) <= SHORT_WORDS:
            cell += f' <span class="small muted">&mdash; {esc(d["words"])}</span>'
        if not d.get("path_in_store") and d.get("unlocated_reason"):
            cell += ' <span class="small muted">&mdash; not found in the deal\'s folders</span>'
        if d.get("note"):
            note = esc(d["note"])
        elif d.get('group') == 'borrower_submissions':
            note = "Borrower submission; not independently assessed."
        else:
            note = keyed_cell(keyed, "DOCUMENT_NOTES", str(d.get("id")), empties)
        dated = _dated_words(d.get("dated"))
        out.append(f'      <tr><td><div class="cs-name">{cell}</div>'
                   f'<div class="cs-desc">{note}</div></td>'
                   f'<td class="r">{esc(dated) if dated else "&mdash;"}</td></tr>')
    return ('  <div class="cs-scroll"><table class="cs-t reg-t">\n'
            '    <colgroup><col><col class="c-date"></colgroup>\n'
            '    <thead><tr><th>Document</th><th class="r">Dated / covers</th></tr></thead>\n'
            '    <tbody>\n' + "\n".join(out) + '\n    </tbody>\n  </table></div>'
            + render_unlinked(rows, absent_for(payload, "files_registry",
                                               {"document_not_linked"})))


# A registry line names the document the way the reader knows it, then a short
# note, then its date. Where the document is filed is detail a reader needs only to
# go and find a file this memo cannot open, so it sits in the line's click box.
_FOLDER_WORDS = {"source": "the deal's document folder",
                 "store": "this borrower's monitoring folder"}
_STORE_PREFIX = re.compile(r"^(source|store):", re.I)
UNLINKED_LISTED = 10
# A note beside the name stays short. A longer one -- the setup's account of why
# this budget file was chosen over its neighbours runs to several hundred words --
# goes in the click box, where it does not push the table apart.
SHORT_WORDS = 160


def _registry_name(d):
    """The document's own file name. A name the payload recorded as a stored path
    prints as its last part, so no folder reaches the line."""
    name = _STORE_PREFIX.sub("", str(d.get("name") or "")).replace("\\", "/")
    return name.rsplit("/", 1)[-1] or name


def _registry_box(d):
    """What a registry line's click box says: the document, where it is filed, and
    whether this memo can open it."""
    path = str(d.get("path_in_store") or "").replace("\\", "/").strip("/")
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    where = _FOLDER_WORDS.get(d.get("store"), "the deal's folders")
    if not path:
        said = ["Not found in the deal's folders, so this memo names it but cannot open it."]
    elif d.get("store") == "source" and folder:
        said = [f"Filed in {where}, at {folder}."]
    else:
        said = [f"Filed in {where}."]
    # A longer note in the deal record -- the setup's reasons for picking this
    # file -- is not shown: the box says what the file is and where it is filed.
    if d.get("sheet"):
        said.append(f"Sheet: {d['sheet']}.")
    if d.get("page") is not None:
        said.append(f"Page {d['page']}.")
    if path and not _web_url(d.get("url")):
        said.append("This memo holds no web link to it.")
    return _registry_name(d) + " - " + " ".join(said)


def render_unlinked(rows, records=()):
    """The note under the registry: which documents listed above do not open from
    this memo, said once, with the names as a short list. The run's own record of
    the gap gives the note its heading, so the gap is named where it shows."""
    docs = [d for d in rows if d.get("id") != ARCHIVE_ROW_ID]
    shut = [d for d in docs if not _web_url(d.get("url"))]
    if not docs:
        return ""
    if not shut:
        return ""       # nothing is missing, so there is nothing to say
    whats = dict.fromkeys(str(r.get("what") or "").strip().rstrip(".") for r in records)
    lead = "".join(f"<b>{esc(w)}.</b> " for w in whats if w)
    click = "Click a document’s name to see the folder it is filed in."
    if len(shut) == len(docs):
        return (f'\n  <p class="small muted" id="unlinked-files">{lead}None of the '
                'documents listed above opens from this memo, because it holds no web '
                f'link to the folders they are filed in. {click}</p>')
    n = len(shut)
    counts = {}
    for d in shut:
        counts[_registry_name(d)] = counts.get(_registry_name(d), 0) + 1
    names = sorted(counts, key=str.lower)
    items = [f'<li>{esc(k)}{f" ({counts[k]} files)" if counts[k] > 1 else ""}</li>'
             for k in names[:UNLINKED_LISTED]]
    if len(names) > UNLINKED_LISTED:
        more = len(names) - UNLINKED_LISTED
        items.append(f'<li>and {more} more, shown above without a link</li>')
    return (f'\n  <p class="small muted" id="unlinked-files">{lead}{n} of the {len(docs)} '
            f'documents listed above {"does" if n == 1 else "do"} not open from this '
            f'memo, because it holds no web link to the '
            f'folder{"" if n == 1 else "s"} {"it is" if n == 1 else "they are"} filed '
            f'in. {click}</p>\n  <ul class="small muted">' + "".join(items) + '</ul>')


# The families the run's own notes fall into, in the order the tab reads them, with
# the words a credit reader gets for the whole family.
NOTE_FAMILIES = [
    ("links", "Some files this memo names cannot be opened"),
    ("plan", "No plan on file to compare against"),
    ("model", "Lines the monitoring workbook could not settle"),
    ("chart", "Lines missing from the trend chart"),
    ("figure", "Figures held back because their unit is not stated"),
    ("restated", "Months the borrower restated"),
]
_RESTATED_MOVE = re.compile(r"from \$(-?[\d,]+) to \$(-?[\d,]+)")
# Below this many members a family prints each note: two or three link gaps are
# different things and collapsing them loses the answer. At or above it the
# repetition IS the problem -- forty-four restatement lines bury the tab -- so the
# family collapses to one note that says how many there are and how big they get,
# with the detail in the trace. Four keeps a borrower's card inside the five-to-
# eight notes the format asks for.
COLLAPSE_AT = 4
TRACE_MEMBERS = 8


def _family_of(note_id):
    return str(note_id or "").split(".")[0]


def _restated_summary(members):
    """Forty-four restatement lines as one note a reader can act on."""
    months, biggest, big_move = [], None, 0.0
    for m in members:
        lead = str(m.get("lead") or "")
        month = lead.split(" was restated")[0].strip()
        if month:
            months.append(month)
        hit = _RESTATED_MOVE.search(str(m.get("text") or ""))
        if hit:
            try:
                a = float(hit.group(1).replace(",", ""))
                b = float(hit.group(2).replace(",", ""))
            except ValueError:
                continue
            if abs(b - a) >= big_move:
                big_move, biggest = abs(b - a), (month, m.get("text"))
    uniq = sorted(set(months), key=_month_key)
    said = (", ".join(uniq[:-1]) + " and " + uniq[-1]) if len(uniq) > 1 else \
        (uniq[0] if uniq else "earlier months")
    line = (f'The borrower\'s later reporting restates {len(members)} figures across '
            f'{len(uniq)} month{"" if len(uniq) == 1 else "s"} &mdash; {said}. The '
            f'later package is the governing figure, so a comparison that reaches '
            f'back into those months reads differently against an earlier copy of '
            f'the same statement.')
    if biggest and big_move:
        line += (f' The largest single change is {esc(biggest[0])}, '
                 f'{dollars(big_move)}.')
    return line


def _withheld_summary(members):
    names = []
    for m in members:
        t = str(m.get("text") or "")
        names.append(t.split(" is not shown")[0].strip() or "a figure")
    names = sorted(set(names))
    said = (", ".join(names[:-1]) + " and " + names[-1]) if len(names) > 1 else names[0]
    return (f'{len(members)} figures are not shown: {esc(said)}. The record behind '
            f'each of them does not say whether it is a money amount, and this '
            f'borrower\'s statements are not kept in whole dollars, so stating one '
            f'either way could be wrong by a factor of a thousand. Every figure the '
            f'memo does show states its unit.')


FAMILY_SUMMARY = {
    "links": "{n} of the files this memo names cannot be opened from here. Every "
             "figure is unaffected — each still names the file it was read from, "
             "and the trace lists the cases.",
    "model": "{n} lines in the monitoring workbook could not be settled: a name more "
             "than one row uses, or a line the workbook does not carry. A figure that "
             "needed one of them is left off rather than shown as zero.",
    "chart": "{n} lines are missing from the trend chart. The months it does draw are "
             "the ones the workbook carries for the rest of the series.",
    "plan": "{n} notes about the plan this month is measured against; the trace lists "
            "them.",
}


def _generic_summary(fam, members):
    words = FAMILY_SUMMARY.get(fam)
    if words:
        return words.format(n=len(members))
    return f'{len(members)} cases of the same kind; the trace lists them.'


# Who does what, for a run note that has a fix (report-structure.md -> Tab 5).
NOTE_ACTIONS = {
    "links.folder-has-no-address": "The monitor needs that folder's web address connected.",
}
GAP_ACTIONS = {
    "certificate_signature_absent": "Ask the borrower for the signed certificate.",
    "debt_schedule_absent": "Ask the borrower for a schedule of its borrowings.",
}
# Kinds a run no longer writes. A saved run still carries them, and the page they
# described has changed: the Transaction summary states what the sources contain.
RETIRED_GAP_KINDS = {"transaction_element_absent"}
_TERM_WORDS = {"lender / agent": "the lender and agent", "pik rate": "PIK rate",
               "ecf sweep": "ECF sweep"}
_STORED_PATH = re.compile(r"(?:source|store):[^\n]*?/([^/\n]+?\.(?:xlsx|xlsm|xls|csv|pdf|docx|html|pptx))")


def _plain_words(text):
    """A run's sentence with stored addresses cut to the file name, and the old
    'so those rows say so' endings in the words of the cards as they now are."""
    text = _STORED_PATH.sub(lambda m: m.group(1), str(text or ""))
    m = re.search(r"do not state (.+?) for this deal, so (?:those rows say so|the Key "
                  r"terms card leaves them out)\.?$", text)
    if m:
        terms = [_TERM_WORDS.get(t.strip(), t.strip()) for t in m.group(1).split(",")]
        listed = ", ".join(terms[:-1]) + " or " + terms[-1] if len(terms) > 1 else terms[0]
        text = (text[:m.start()] + "do not state " + listed
                + ", so the Key terms card leaves them out.")
    text = re.sub(r" for this borrower, so those rows say so\.$",
                  ", so the Company card leaves them out.", text)
    return text


def line_words(what):
    """A statement line as the reader says it: "total_current_assets" is "total
    current assets", and the run's note on where it is configured is dropped."""
    return re.sub(r"\s*\(.*\)\s*$", "", str(what or "")).replace("_", " ").strip()


def _plain_notes(notes, absent=()):
    """The run's notes as the reader gets them: one note for every statement line
    the workbook lacks, named in words; stored addresses cut to the file name; and,
    where a note has a fix, who does what."""
    out, missing = [], []
    for n in notes:
        nid = str(n.get("id") or "")
        if nid.startswith("model.line-missing."):
            missing.append(nid)
            continue
        text = _plain_words(n.get("text"))
        act = NOTE_ACTIONS.get(nid)
        if act and act not in text:
            text = text.rstrip() + " " + act
        out.append(dict(n, text=text))
    if missing:
        named = [line_words(a.get("what")) for a in absent if a.get("kind") == "line_not_found"]
        missing = list(dict.fromkeys(named)) or [
            nid[len("model.line-missing."):].replace("-", " ") for nid in missing]
        many = len(missing) > 1
        out.append({"id": "model.line-missing", "lead": "Lines not in the workbook",
                    "text": f"The monitoring workbook has no {_and_list(missing)} line"
                            f"{'s' if many else ''}, so any figure that needs "
                            f"{'them' if many else 'it'} is left off rather than shown "
                            f"as zero."})
    return out


def render_data_quality(payload):
    """The run's own mechanical notes, grouped so the count never buries the point.

    A note per affected figure is how a real gap becomes invisible: forty-four
    restatement lines and six withheld figures push the two notes a reader has to
    act on off the bottom of the card. So a family with several members prints ONE
    note that says how many there are and how big they get, and carries every member
    in its trace -- nothing is dropped, and nothing is repeated forty-four times.
    """
    notes = _plain_notes(payload["sections"]["data_quality"].get("notes") or [],
                         payload.get("absent") or [])
    statements = [f'    <li><b>{esc(title)}</b> &mdash; {esc(text)}</li>'
                  for section, title in STATEMENT_TITLES
                  for text in [statement_gaps_text(payload, section)] if text]
    if not notes:
        return "\n".join(['    <li>Every figure in this memo traces to the borrower\'s own '
                          'reporting for the month.</li>'] + statements)
    grouped = {}
    for n in notes:
        grouped.setdefault(_family_of(n.get("id")), []).append(n)
    known = [f for f, _w in NOTE_FAMILIES]
    families = [f for f, _w in NOTE_FAMILIES if f in grouped] + \
               sorted(f for f in grouped if f not in known)
    words = dict(NOTE_FAMILIES)
    out = []
    for fam in families:
        members = grouped[fam]
        if len(members) < COLLAPSE_AT:
            for m in members:
                out.append(f'    <li><b>{esc(m.get("lead"))}</b> '
                           f'&mdash; {esc(m.get("text"))}</li>')
            continue
        head = words.get(fam, str(fam).replace("_", " ").capitalize())
        if fam == "restated":
            body = _restated_summary(members)
        elif fam == "figure":
            body = _withheld_summary(members)
        else:
            body = _generic_summary(fam, members)
        steps = [{"l": str(m.get("text") or ""), "v": ""}
                 for m in members[:TRACE_MEMBERS]]
        rest = len(members) - len(steps)
        if rest > 0:
            steps.append({"l": f'and {rest} more of the same kind', "v": "",
                          "res": True})
        traced = trc_raw(f'<b>{head}</b>',
                         f'{len(members)} cases, each listed below.', [], steps)
        out.append(f'    <li>{traced} &mdash; {body}</li>')
    out.extend(statements)
    out.extend(_unhoused_gaps(payload))
    return "\n".join(out)


def _unhoused_gaps(payload):
    """Gaps the run recorded that no other block on the page has a place for.

    A block states its own absences where it can: a covenant not tested this month
    gets an "n/e" cell, a section with nothing to draw says so in its own words. What
    is left over -- a basis break, a certificate whose signer was never captured, a
    reporting package the model's own record does not name -- would otherwise reach
    no reader at all, and a gap nobody is told about reads exactly like no gap. This
    card is where the run says what it could not do, so they end here.
    """
    housed = set()
    for sec in payload["sections"].values():
        for key in ("figures", "chips", "groups", "table", "history", "grid"):
            if sec.get(key):
                housed.add(key)
    shown = {str(n.get("id") or "") for n in
             (payload["sections"]["data_quality"].get("notes") or [])}
    out = []
    for rec in payload.get("absent") or []:
        kind = str(rec.get("kind") or "")
        if _no_floor(rec):
            out.append(f'    <li><b>Cash floor</b> &mdash; {esc(NO_FLOOR_WORDS)}</li>')
            continue
        if kind in _GAPS_SHOWN_ELSEWHERE or kind in RETIRED_GAP_KINDS or rec.get("id") in shown:
            continue
        what = str(rec.get("what") or "").strip()
        why = _plain_words(str(rec.get("reason") or "").strip())
        if GAP_ACTIONS.get(kind) and GAP_ACTIONS[kind] not in why:
            why = why.rstrip(". ") + ". " + GAP_ACTIONS[kind]
        if not what and not why:
            continue
        lead = what or "This run could not cover everything"
        body = why or "the run recorded it as not covered."
        out.append(f'    <li><b>{esc(lead)}</b> &mdash; {esc(body)}</li>')
    return out


# Kinds whose own block already tells the reader: a covenant with no test this
# month shows "n/e" in the history, a skipped module and an unavailable section
# state themselves where they would have been, a withheld figure and a restated
# month are already a data-quality note.
_GAPS_SHOWN_ELSEWHERE = {
    "covenant_not_tested", "covenant_no_test_this_month", "module_skipped",
    "section_unavailable", "table_absent", "series_absent", "ambiguous_row",
    "unit_unstated", "figure_absent", "line_not_found", "column_absent",
    "column_partial", "partial_months", "coverage_incomplete", "runway_not_measured",
    "facility_absent", "restated", "document_not_linked", "budget_absent",
}




# ============================================================ the prose plumbing
def keyed_ids(payload):
    """Which ids each keyed box is expected to carry on THIS run."""
    cov = [str(g.get("id")) for g in
           (payload["sections"]["covenant_detail"].get("grid") or [])]
    caps = []   # retired: the capital structure card has no Notes column
    docs = [str(d.get("id")) for d in registry_rows(payload)
            if d.get('group') != 'borrower_submissions']
    return {"COVENANT_DELTAS": cov, "COVENANT_DELTA_DETAILS": cov,
            "CAPSTRUCTURE_NOTES": caps, "DOCUMENT_NOTES": docs}


def keyed_cell(keyed, box, row_id, empties):
    """One keyed sentence, or the marked dash that says nobody wrote it."""
    text = (keyed.get(box) or {}).get(row_id)
    if text:
        return text
    empties.append(f"{box}[{row_id}]")
    return f'<span class="muted" data-box="{esc(box)}">&mdash;</span>'


# Block boxes the template sets as paragraphs: a blank-line break the writer used
# becomes a new paragraph, so the text never sits loose with hard breaks.
PARAGRAPH_BOXES = {"AGING_READ"}


def _paragraphs(text):
    parts = [p.strip() for p in re.split(r"(?:\s*<br\s*/?>\s*){2,}|\n\s*\n", text) if p.strip()]
    return ('  <div class="prose-block small">\n'
            + "\n".join(f"    <p>{p}</p>" for p in parts) + '\n  </div>')


def empty_box(name):
    sentence = EMPTY_SENTENCE
    context = BOX_CONTEXT.get(name, "block")
    if context == "inline":
        return f'<span class="small muted" data-box="{name}">{sentence}</span>'
    marker = f'<p class="small muted" data-box="{name}">{sentence}</p>'
    return f'<li>{marker}</li>' if context == "list" else marker


# ------------------------------------------------------------------ the render
def manifest_tokens(template):
    return sorted(set(TOKEN.findall(template)))


def plugin_version(stated=None):
    if stated:
        return stated
    try:
        with open(PLUGIN_JSON, encoding="utf-8") as fh:
            return str(json.load(fh).get("version") or "unknown")
    except (OSError, ValueError):
        return "unknown"


def render(payload, prose, template, run_date, version=None):
    """(html, empty box names). Raises RenderError on an input the operator can fix."""
    tokens = manifest_tokens(template)
    allowed = set(PROSE_TOKENS) | set(KEYED_PROSE) | set(RETIRED_PROSE)
    # Keys opening with "_" are notes riding along in prose.json — the contract
    # block --prose-keys writes, a comment — never boxes, so they render nothing.
    unknown = sorted(k for k in set(prose) - allowed if not k.startswith("_"))
    if unknown:
        raise RenderError(
            "prose.json carries " + ", ".join(unknown) + ", which the memo's format "
            "does not have a place for. The keys it takes are: "
            + ", ".join(PROSE_TOKENS + KEYED_PROSE) + ".")
    expected = keyed_ids(payload)
    keyed, bad = {}, []
    for box in KEYED_PROSE:
        given = prose.get(box) or {}
        if not isinstance(given, dict):
            raise RenderError(f"prose.json's {box} has to be a set of ids and their "
                              f"sentences, one per row of the table it fills.")
        given = {rid: text for rid, text in given.items()
                 if box not in RETIRED_KEYED_BOXES}
        for rid in sorted(given):
            if rid not in expected[box]:
                bad.append(f"{box}[{rid}]")
        keyed[box] = given
    if bad:
        raise RenderError(
            "prose.json names " + ", ".join(bad) + ", which this run has no row for. "
            "Run --prose-keys against this payload to see the ids it expects.")

    stores = payload.get("stores") or {}
    empties = []
    strip = render_strip(payload)
    perf = json.loads(json.dumps(payload["sections"]["snapshot_performance"].get("performance_views") or {"views": []}))
    month_refs = perf.pop("month_refs", None)
    perf_table = HopTable()
    if month_refs is not None:
        perf["links"] = {"months": {month: perf_table.refs(hop_list(refs_to_hops([ref], stores)))
                                     for month, ref in month_refs.items()}}
    for view in perf.get("views") or []:
        for row in view.get("rows") or []:
            for cell in row.get("cells") or []:
                if "source_ref" in cell:
                    cell["trace_hops"] = perf_table.refs(hop_list(refs_to_hops(cell.pop("source_ref"), stores)))
    values = {
        "TITLE": render_title(payload),
        "H1_BORROWER": render_h1(payload),
        "SUB_LINE": render_sub_line(payload, run_date, plugin_version(version)),
        "DEAL_TEAM": render_deal_team(payload),
        "PILLS": render_pills(payload),
        "SUMMARY_UPDATE_LABEL": render_update_label(payload),
        "COVENANT_STRIP": strip,
        "COVENANT_STRIP_REPEAT": strip,
        "SNAP_PERFORMANCE_TEASER": _performance_teaser(payload),
        "PERF_DATA": json.dumps(perf, sort_keys=True).replace("<", "\\u003c"),
        "SNAP_COLLATERAL_TEASER": _collateral_teaser(payload),
        "SNAP_COLLATERAL": render_collateral(payload),
        "COLLATERAL_BASIS": render_collateral_basis(payload),
        "SNAP_KPIS": render_snapshot_kpis(payload),
        "TREND_TITLE": render_trend_title(payload),
        "TREND_RANGE": render_trend_range(payload),
        "TREND_DATA": render_trend_data(payload),
        "TREND_CAPTION": render_trend_caption(payload),
        "TREND_LEAD": render_trend_lead(payload),
        "TREND_EVENTS": render_trend_events(payload),
        "DEAL_COMPANY_REVENUE": render_company_revenue(payload),
        "DEAL_COMPANY_CONCENTRATION": render_company_concentration(payload),
        "DEAL_COMPANY_END_MARKETS": render_company_end_markets(payload),
        "DEAL_COMPANY_OWNERSHIP": render_company_ownership(payload),
        "DEAL_COMPANY_MANAGEMENT": render_company_management(payload),
        "DEAL_TERMS": render_deal_terms(payload, stores),
        "DEAL_TRANSACTION_SOURCES": render_transaction_sources(payload, stores),
        "DEAL_SECURITY_FACTS": render_security_facts(payload, stores),
        "DEAL_SECURITY_SOURCES": render_security_sources(payload, stores),
        "DEAL_CAPSTRUCTURE": render_capstructure(payload, stores, keyed, empties),
        "DEAL_CAP_BASIS": render_cap_basis(payload),
        "DEAL_CAP_SPONSOR": render_cap_sponsor(payload),
        "DEAL_CAP_SECURITY": render_cap_security(payload),
        "COVENANT_PREAMBLE": (esc((payload["sections"]["covenant_detail"].get("preamble") or {}).get("rule_plain"))
                              if (payload["sections"]["covenant_detail"].get("preamble") or {}).get("either_or") else ""),
        "COVENANT_BASIS": basis_note("covenant", render_preamble(payload, stores)),
        "STRESS_BASIS": basis_note("stress", "What a forward read has to agree with: where the agreement's own schedule goes next, and the move that lands each test on its threshold. Open any figure for its arithmetic."
                                   if any((payload["sections"]["covenant_detail"].get("stress_inputs") or {}).get(k)
                                          for k in ("schedule_steps", "breakevens")) else ""),
        "COVENANT_GRID": render_covenant_grid(payload, stores, keyed, empties),
        "STRESS_FACTS": render_stress_facts(payload, stores),
        "COVENANT_HISTORY": render_covenant_history(payload),
        "COVENANT_FAROUT": render_farout(payload, stores),
        "IS_BASIS": _basis_line(payload, "income_review", "flow"),
        "IS_SOURCES": _statement_sources(payload, "income_review"),
        "CF_SOURCES": _statement_sources(payload, "cashflow_review"),
        "BS_SOURCES": _statement_sources(payload, "balance_review"),
        "IS_TABLE": render_table(payload, "income_review", "Income statement"),
        # The heading only claims revenue quality when the block is on the page.
        "IS_RQ_SUFFIX": (' <span class="small muted" style="font-weight:400">'
                         '· incl. revenue quality</span>'
                         if payload["sections"]["income_review"]
                         .get("revenue_quality") else ""),
        "REVENUE_QUALITY": render_revenue_quality(payload, stores),
        "CF_BASIS": _basis_line(payload, "cashflow_review", "cashflow"),
        "CF_TABLE": render_table(payload, "cashflow_review", "Cash flow"),
        "BS_BASIS": _basis_line(payload, "balance_review", "balance"),
        "BS_TABLE": render_table(payload, "balance_review", "Balance sheet"),
        "LIQUIDITY": render_liquidity(payload, stores),
        "AGING": render_aging(payload, stores),
        "FILES_REGISTRY": render_files_registry(payload, keyed, empties),
        "DATA_QUALITY": render_data_quality(payload),
    }
    # The summary card is the page the deal team reads first, so its five blocks
    # are held to their format here rather than discovered broken on the page:
    # each is prose inside a labelled paragraph (block markup would split it),
    # and a block that reads figures must carry at least one.
    badsum = []
    for t in SUMMARY_BOXES:
        written = str(prose.get(t) or "").strip()
        if not written:
            continue
        if re.search(r"<\s*(?:li|ul|ol|p|h\d|div|table)\b", written, re.I):
            badsum.append(f"{t} carries list or block markup; it is a short prose "
                          "paragraph inside a labelled sentence")
        elif t in SUMMARY_NEED_FIGURE and not re.search(r"\d", written):
            badsum.append(f"{t} states no figure; a summary block is a read of "
                          "this period's numbers")
    if badsum:
        raise RenderError("the executive summary does not follow its format: "
                          + "; ".join(badsum) + ". The block contract is in the "
                          "prose file's _contract.summary_blocks.")

    for t in PROSE_TOKENS:
        written = str(prose.get(t) or "").strip()
        if written:
            values[t] = (_paragraphs(written) if BOX_CONTEXT.get(t) == "block"
                         and t in PARAGRAPH_BOXES else prose[t])
            continue
        # Two boxes annotate a block that only exists when its module ran, and one
        # is a list of questions a month may not have: those render nothing rather
        # than telling the reader an absent block was left unwritten.
        gate = COLLAPSE_EMPTY.get(t, "__missing__")
        if gate == "__missing__":
            empties.append(t)
            values[t] = empty_box(t)
        elif gate is None or not str(values.get(gate) or "").strip():
            values[t] = ""
        else:
            empties.append(t)
            values[t] = empty_box(t)
    missing = [t for t in tokens if t not in values]
    if missing:
        raise RenderError(
            "the template declares " + ", ".join(missing) + " and the renderer has "
            "nothing to put there. Either the manifest gained an entry or the payload "
            "lost a key.")
    return share_hops(TOKEN.sub(lambda m: values[m.group(1)], template), perf_table), empties


# A memo's trace boxes cite the same few files thousands of times. Each distinct
# source line is written once, in the #hop-table island, and every box's
# `data-hops` (and each performance cell's `trace_hops`) lists the lines it uses by
# their place in that table. The box reads them back unchanged.
_HOPS_ATTR = re.compile(r"data-hops='([^']*)'")


class HopTable:
    def __init__(self):
        self.rows, self.index = [], {}

    def ref(self, hop):
        if not isinstance(hop, dict):
            return hop
        # The box prints a file line from its short name, cells and hover name; the
        # whole sentence is only read where a line has no short name.
        row = {k: v for k, v in hop.items() if not (k == "t" and "n" in hop)}
        if row.get("months"):
            row["months"] = [{k: v for k, v in m.items()} for m in row["months"]]
        key = json.dumps(row, sort_keys=True)
        if key not in self.index:
            self.index[key] = len(self.rows)
            self.rows.append(row)
        return self.index[key]

    def refs(self, hops):
        return [self.ref(h) for h in hops or []]


def share_hops(page, table):
    """Replace each inline hop list by its references into one table per memo."""
    def swap(m):
        try:
            hops = json.loads(html.unescape(m.group(1)))
        except ValueError:
            return m.group(0)
        if not isinstance(hops, list) or not hops:
            return m.group(0)
        return "data-hops='" + json.dumps(table.refs(hops), separators=(",", ":")) + "'"
    page = _HOPS_ATTR.sub(swap, page)
    island = ('<script type="application/json" id="hop-table">'
              + json.dumps(table.rows, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c")
              + "</script>")
    return page.replace("<body>", "<body>\n" + island, 1)


def prose_contract(payload, template_path):
    """The whole prose contract, riding inside the --prose-keys file.

    The contract keeps writers from inspecting implementation files to learn
    what the keys already know: which box takes
    <li> items, how a deep link is written, which open items the gate will demand
    back. The writer edits the one file this prints, so the contract lives in it.
    """
    kinds = {"list": [], "inline": [], "block": []}
    for box, ctx in BOX_CONTEXT.items():
        kinds[ctx].append(box)
    contract = {
        "how": "Fill every key; values are HTML. Leave a box \"\" when the month "
               "gives it nothing, and say so in your report. Keys opening with "
               "\"_\" (this note) are ignored by the renderer.",
        "list_boxes": {"boxes": sorted(kinds["list"]),
                       "value": "a string of <li>…</li> items and nothing outside "
                                "them"},
        "sentence_boxes": {"boxes": sorted(kinds["inline"]),
                           "value": "sentences that sit inside an existing "
                                    "paragraph — inline tags like <b> only, no "
                                    "<p> or <ul>"},
        "paragraph_boxes": {"boxes": sorted(kinds["block"]),
                            "value": "one or two short paragraphs"},
        "keyed_boxes": {
            "COVENANT_DELTAS": "per covenant id: one clause on WHY the certified "
                               "figure and ours differ — the component that carries "
                               "the gap, named. Our reconstruction governs; do not "
                               "write that the borrower's basis governs, whichever "
                               "way the gap runs. Name the kind of gap first: "
                               "\"Rounding only\", \"No gap\", \"Definitional\" or "
                               "\"Unreconciled\", and put no figure in it",
            "COVENANT_DELTA_DETAILS": "per covenant id, optional: the full explanation "
                                      "behind the clause, which opens from its (i); "
                                      "leave a covenant out when the clause says it all",
            "CAPSTRUCTURE_NOTES": "retired: the capital structure card has no Notes "
                                  "column; leave this box empty",
            "DOCUMENT_NOTES": "per document id: what the document is and what it "
                              "settles, one sentence"},
        "summary_blocks": {
            "what": "the executive summary is the analyst's one-pager for the "
                    "deal team: five labelled prose blocks, each 2-5 sentences, "
                    "written the way a portfolio review reads — the figure, its "
                    "comparator (vs Budget, vs prior year), then the driver. The "
                    "template owns the labels; write only the prose.",
            "cadence": "the renderer titles the first block from the period: a "
                       "March/June/September/December period reads 'Quarterly "
                       "update' and its prose covers the quarter and the year so "
                       "far; any other month reads 'Monthly update' and covers "
                       "the month and the year so far",
            "SUMMARY_UPDATE": "revenue and EBITDA vs Budget and prior year — the "
                              "period first, the cumulative line second — then "
                              "the driver: which segment or brand moved, mix or "
                              "margin, at the finest level the package reports",
            "SUMMARY_LIQUIDITY": "period-end cash against the floor, where the "
                                 "cash came from (earned, borrowed, working "
                                 "capital), months of runway when burning, and "
                                 "the expected direction with its basis",
            "SUMMARY_COLLATERAL": "pledged components and their total, coverage "
                                  "against funded debt, and the prior-year or "
                                  "plan comparison where one is on file",
            "SUMMARY_COVENANTS": "one sentence when everything passes with room; "
                                 "otherwise the failing or governing leg, the "
                                 "certified-vs-model gap, and the nearest tight "
                                 "test with what clearing it takes",
            "SUMMARY_OUTLOOK": "the forward indicators on file (backlog, order "
                               "book, seasonality), the governing question for "
                               "the credit, and the open asks — never a concern "
                               "manufactured to fill the space",
            "numbers": "round to $X.XM / $XXXK in these five blocks; full "
                       "precision lives in the tables, where every figure is "
                       "click-traceable",
            "bad_news": "a miss, a breach or a stretch is written in its home "
                        "block with the same syntax as a beat — there is no "
                        "separate red-flags list, and a fired concern must not "
                        "be left out of its block"},
        "flags": "each item ends with a borrower ask or an open question; a status "
                 "with nothing to ask belongs in its home block, not here. Order the "
                 "items covenant-touching first, then missing required deliverables, "
                 "then the rest; within each, dollar-valued items largest first",
        "data_quality_notes": "each <li> opens with a short bold heading "
                              "(<b>Heading</b> &mdash; ) and, where there is a fix, ends "
                              "with who does what in one clause. The run's own notes print "
                              "above yours: do not repeat them",
        "deep_links": 'a reference to another section is written '
                      '<a class="jumpname" href="#sec-covenant">Covenant detail '
                      '<span class="arw">&#8599;</span></a> — same markup, any '
                      'section id below',
        "language": "lead with the fact and its figure; the banned words and "
                    "patterns are in references/report-structure.md under the "
                    "language contract",
    }
    try:
        with open(template_path, encoding="utf-8") as fh:
            contract["section_ids"] = sorted(
                set(re.findall(r'id="(sec-[a-z0-9-]+)"', fh.read())))
    except OSError:
        pass
    items = (((payload or {}).get("sections") or {}).get("flags") or {}) \
        .get("items") or []
    if items:
        import validate_memo
        needles = []
        for item in items:
            token, forms = validate_memo._flag_needle(item)
            if not token:
                continue
            need = {"write_one_of": sorted(set(forms))}
            if item.get("amount_usd"):
                need["or_its_amount"] = ("any figure within 1% of "
                                         f"{abs(round(float(item['amount_usd']))):,}")
            needles.append(need)
        contract["flags_must_name"] = {
            "rule": "the FLAGS box covers every open item; the gate looks for "
                    "each item's identifying token (or its dollar amount) in "
                    "your prose",
            "items": needles}
    return contract


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--payload")
    ap.add_argument("--prose")
    ap.add_argument("--out")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE)
    ap.add_argument("--run-date", help="the date the memo was prepared, YYYY-MM-DD")
    ap.add_argument("--plugin-version",
                    help="the plugin version to state; read from the plugin otherwise")
    ap.add_argument("--empty-boxes", choices=("allow", "refuse"), default="allow",
                    help="refuse: stop and list every text box left unwritten")
    ap.add_argument("--prose-keys", action="store_true",
                    help="print the keys prose.json may carry, and stop")
    a = ap.parse_args()
    if a.prose_keys:
        out = {t: "" for t in PROSE_TOKENS}
        seeded = {box: {} for box in KEYED_PROSE}
        payload = None
        if a.payload:
            try:
                with open(a.payload, encoding="utf-8") as fh:
                    payload = json.load(fh)
                ids = keyed_ids(payload)
                seeded = {box: {rid: "" for rid in ids[box]} for box in KEYED_PROSE}
            except (OSError, ValueError, KeyError) as e:
                print(f"could not read the payload: {e}", file=sys.stderr)
                return 1
        out.update(seeded)
        out["_contract"] = prose_contract(payload, a.template)
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    for name in ("payload", "prose", "out", "run_date"):
        if not getattr(a, name):
            print(f"--{name.replace('_', '-')} is required", file=sys.stderr)
            return 2
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.run_date):
        print("--run-date is a calendar date, written YYYY-MM-DD", file=sys.stderr)
        return 2
    try:
        with open(a.template, encoding="utf-8") as fh:
            template = fh.read()
        with open(a.payload, encoding="utf-8") as fh:
            payload = json.load(fh)
        relink(payload, payload.get("stores") or {})
        with open(a.prose, encoding="utf-8") as fh:
            prose = json.load(fh)
        out, empties = render(payload, prose, template, a.run_date,
                              a.plugin_version)
    except RenderError as e:
        print(str(e), file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"could not read an input: {e}", file=sys.stderr)
        return 1
    left = [t for t in manifest_tokens(out) if t not in ASSET_TOKENS]
    if left:
        print("the memo still has unfilled places: " + ", ".join(left), file=sys.stderr)
        return 1
    if empties and a.empty_boxes == "refuse":
        print("these text boxes were left unwritten: " + ", ".join(sorted(empties)),
              file=sys.stderr)
        return 1
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(out)
    said = f" — {len(empties)} text box(es) unwritten" if empties else ""
    print(f"OK — memo written to {a.out}{said}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
