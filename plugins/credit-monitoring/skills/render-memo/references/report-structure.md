# Monitoring report — structure (synthesis output)

The monthly monitor renders ONE self-contained HTML report per period, in a FIXED five-tab structure so every
borrower and every month reads the same way. Mirror the fixed tab structure, layout, section order,
class names and inline CSS from the shipped memo template, and build the deal's report by replacing
the data. That replacement covers the `<head>` too: set the document `<title>` to `<Borrower> —
Monitoring Report — <Month YYYY>` — it labels the browser tab, and because it never shows on the page
it is the example datum most often left behind (the Header rule under Section order restates it where
it renders).

Two invariants hold throughout:
- Every fact lives in EXACTLY ONE place. The Overview states conclusions and DEEP-LINKS (anchor `href`,
  e.g. a Performance metric → `#sec-is`) to the detail section that holds the numbers — the template JS
  makes anchors work across tabs. A figure you repeat does not yet have a home. Detail sections carry
  PLAIN NAMES — no letter prefixes ("A ·", "F ·") in headings, prose references, or trace-box text.
- Surface & flag; NEVER a credit recommendation. The Evidence discipline below bounds every claim.

## Time windows — keep analysis and statement history separate

- **Analysis window = calendar year-to-date** — January of the current year through the current period.
  You READ and reason across this whole path (direction, inflection, volatility, cumulative), not
  two-point MoM/YoY snapshots. It GROWS through the year (Oct → Jan–Oct).
- **Legacy display window = trailing 5 months** ending at the current period, retained for existing consumers.
- **Statement history** uses `statement_windows(current_period, fiscal_year_start_month)`: prior fiscal-year
  flow months plus current fiscal-year months; balance sheets show prior fiscal quarter ends plus current
  fiscal months. Complete FY/TTM/YTD summaries are typed: sum flows, use exact position endpoints,
  compute ratios from their operands. Do not duplicate TTM when it equals YTD or invent missing history.

Compute both with `references/period_windows.py` — `windows(current_period)` returns the display months,
the YTD analysis months, the `t3m_pair`, the complete quarters, the fiscal years and the trailing
windows with their annualisation factors. Never hand-roll the month math.

## Like-for-like comparison windows

Every comparison in the memo pairs a window with the window that is genuinely comparable to it. Two
rules govern, and both are resolved by `period_windows.py` — never hand-rolled:

- **A trailing window compares against the SAME CALENDAR WINDOW A YEAR EARLIER, never the sequential
  preceding window.** T3M (Mar–May) compares against Mar–May of the prior year, not Dec–Feb. Sequential
  trailing windows are not like-for-like for a seasonal borrower: they read a seasonal swing as
  performance. `period_windows.py` returns this as `t3m_pair`.
- **A quarter compares against the same quarter a year earlier** (Q1 2026 vs Q1 2025), for the same
  reason. Only COMPLETE quarters are shown; a quarter closes on its third month. If the prior-year
  comparable predates the model's history the comparison shows "—".

**A percentage is suppressed, not printed, when it would mislead.** Two cases, both handled in
`performance_views.py` and both rendered as words rather than a ratio:
- the comparison crosses zero → show "sign change" and the two levels;
- the base is below 1% of that window's own revenue → show the
  dollar move and "off a near-zero base", never a misleading percentage.

A column is tagged not-like-for-like when its window SPANS a `basis_breaks` entry, or when the two
windows it compares sit on opposite sides of one. A window lying wholly on the old basis is a faithful
reading of that basis and carries no tag — tagging every window that merely reaches back before the
break buries the one column that actually mixes the two.

## Layout — five tabs on a wide page

The report renders as FIVE FIXED TABS in one file, switched by a sticky tab bar directly under the
header banner. Tabs, order and ids are fixed so `#tab=` hashes are stable across borrowers:

| Tab | id | Holds |
|---|---|---|
| Overview | `tab-overview` | covenant strip · performance + collateral boxes · short executive summary · trend chart |
| Deal summary | `tab-deal` | company · key terms · transaction summary · security summary · capital structure |
| Covenants | `tab-covenants` | covenant strip (repeated) · covenant detail & stress |
| Financial performance | `tab-financials` | income statement, cash flow and balance sheet reviews |
| Files & audit | `tab-files` | source-document registry · data quality · flags & follow-ups |

Overview is the default. The template JS owns switching: a click on ANY in-page anchor first activates
the tab that CONTAINS its target, then the browser jumps — deep links keep working across tabs, so the
one-home-per-fact invariant holds across the whole file. Print shows every tab in order and hides the
bar.

**Jump links (the ↗ arrow) land on the figure they name.** Every link that carries the arrow
names its target, and a click opens the tab, scrolls the target to the middle of the screen and
lights it the way a traced cell lights (`.jump-hit`). The light goes on the next click or Escape.
- A link to a statement row names the model lines it reads (`data-jump-row`, `|`-separated) or
  the standard line (`data-jump-group`). Each screen statement row carries its model line as
  `data-row`, each month heading its month as `data-col`, and the table its latest month as
  `data-latest`, so the link lands on that row in the latest month.
- A link to the covenant grid names `covenant` and lights every covenant's row: the test and this
  month's result.
- A link that names no row, such as a deep link written in prose, lights its section heading.
- Names match case and spacing aside. A row the target section does not show gets no arrow: its
  name prints unlinked. `validate_memo.py` refuses a memo whose arrow link names a row no table
  carries.

The page uses the full width of a desktop screen (`.wrap` caps at 1760px). Sections pair side by side
in `.hrow` grid rows exactly where the example pairs them — Transaction summary beside Security
summary, the statement reviews (Company runs full width, Key terms under it) — and every pairing
collapses to one column below 1280px. A wide table scrolls inside its own `.tblwrap`; the page itself
never scrolls horizontally.

## Basis notes and keyboard traces

Collateral metrics, Covenant detail & stress, Covenant history and Forward stress have
an (i) when there is basis text. Hover or click opens it; Enter or Space opens it from
the keyboard, and Escape closes it. Focus alone does not open it. Agreement entries
show date and name, and each opens its full setup text. Either/or rules, the funded-debt
denominator and Covenant history's legend stay visible. Data quality keeps missing
certificate signer/date findings; the covenant section does not repeat them.

Tab reaches each figure table once; arrows choose a figure, Home/End reach row edges,
and Enter/Space opens the same trace box as a mouse click. Focus stays on the figure;
arrows update an open trace, Tab reaches its file links and Escape returns to the figure.
Prose figures and summary chips are separate Tab stops. Performance view changes retain
keyboard access. Printing opens every memo box and basis note, hides controls and trace
boxes, then restores the reader's collapsed boxes afterwards.

## Section order (fixed)

### Header — above the tab bar, visible on every tab
Borrower, period (latest reporting month), fund, prepared date, deal team. The prepared line STOPS at
the date — the plugin version is carried in an HTML comment, never printed for the deal team.
Pills carry the house view at a glance, from `our_view`: the watchlist pill with its trajectory ("On
watchlist · Stable", or "Not on watch · Improving"). The banner states the view; the Executive summary
carries the reasoning. A field the deal context does not carry renders no pill — never a guess. The
  header is the design system's dark masthead (`.masthead`, full bleed) with a neutral eyebrow line
  ("Portfolio Monitoring · Credit Monitoring Fund") above the title; the watchlist pill is a status pill
  (`.pill[data-tone]`), the other views a neutral `.badge`.

The document `<title>` is always `<Borrower> — Monitoring Report — <Month YYYY>` — it is the first
thing the reader's browser shows, and the example's own title is example data like any other figure.

The deal team renders as one line under the prepared line, from deal-context `static.deal_team`
(proposed at setup and confirmed by the analyst). Render it only when the list is present and
non-empty; omit the whole line otherwise — never an empty "Deal team:" label. These are the deal
names the memo is allowed to show. `memo_payload.settled_deal_team` drops a list whose
`static.deal_team_provenance` says the analyst did not confirm it, and drops any entry carrying an
officer title; the run records the removal, so the data-quality card says why the line is missing.

The header is plain text and does not ship a logo chip. Keep the memo neutral and let the content
carry the report.

### Tab 1 — Overview: the monthly monitoring view

#### 1.1 Covenant status strip — FIRST on the tab, never hidden
The strip sits OUTSIDE any collapsible so covenant status never hides. Order within the strip:
- ONE chip per covenant of the agreement, all the SAME size and weight. An either/or group's
  governing chip (e.g. "§6.8(b) either/or — Compliant") and a covenant tested on its own (a
  liquidity minimum, a backstop) are peers, so both get the large status-bordered chip. A
  minimum-cash test rendered smaller or plainer than its neighbours reads as the lesser covenant,
  and it is not one.
- The group's chip carries the GROUP's verdict as the engine settled it — never a leg's "Breach", and
  never a verdict the strip derives for itself while the detail section prints another.
- Name a group by its SECTION of the agreement ("§6.7(b)"), which is what the reader holds. The group's
  id in `covenant-spec.json` (`s6_7_b`) never reaches the page — not on a chip, not in the Key terms
  covenant row, not as a covenant's sub-label on the detail grid.
- Leg-level chips (Pass / At-risk / Breach per leg) NEST beneath their group's chip, smaller and
  indented. The smaller size says "part of the chip above"; it never means "less important".
- ONE governing chip, never two. The compliance certificate's own verdict — and how many tests our
  figures do not reconcile to it — is the strip's HEADER clause ("— June 2026 · borrower certified
  compliant · one test unreconciled"), not a second large chip beside the group's; on a borrower whose
  covenants all sit in one section the two said the same word about the same section.
- Include ONLY covenants whose next scheduled test falls within 12 months of the current period.
  Far-out covenants (next test > 12 months away, e.g. a leverage test first measured next year) appear
  ONLY in the Covenant detail section's closing block, never in the strip. Links to the Covenant
  detail & stress section.
- A chip states the covenant, not its formula: the payload shortens each name for the chip (the
  "either/or leg" tag and a trailing parenthetical come off), and keeps the full name for the grid.

#### 1.2 Performance & collateral metrics: two full-width boxes, Performance first, OPEN
Performance sits first at the full page width, because its Monthly view has six level columns, and
Collateral sits beneath it, also full width. Both render OPEN by default —
the persistent header bar with its ONE teaser figure stays, a reader may still collapse a box, and
print force-expands (see Style). ALL content is kept — the box pattern hides nothing. Teasers:
Performance → YTD revenue vs prior year %; Collateral → the senior hard-asset coverage ratio.

A row of KPI tiles (design system element 7) sits under the section heading, above the two boxes:
net revenue so far this year against the same months a year earlier, each cash component, and every
coverage cut against the debt the lien secures. The row wraps onto a second line rather than drop a
tile: the Collateral box does not repeat the cuts, so a cut left out of the row is nowhere on the page.
A cash component is one whose label or model line holds the word "cash", unless the collateral map
sets `"cash": true` or `false` on it. Each value traces as it does in its box. A cut under 1.00x takes the danger tone and the pill "Under 1×", one under 1.25x the warning
tone and "Under 1.25×": the tone always travels with its word. A tile whose figure the run did not
produce is left out.

- **Performance** — the box title is the single word "Performance"; no qualifier, no
  parenthetical, no basis note beside it, and NO footnote block beneath the table. What each column
  means belongs in its trace box, where the reader can click for it.

  **FOUR TOGGLED VIEWS over the same rows.** Which time basis is the right one is company- and
  situation-specific: a seasonal borrower is misread month to month, a borrower mid-inflection is
  misread on a full fiscal year, and a borrower whose prior-year comparable month happened to be
  unusual is flattered or punished by YoY alone. So the box offers all four and lets the reader choose.
  A segmented control switches views; `monthly` is the default.

  | View | Columns | The change beneath a level |
  |---|---|---|
  | Monthly | the month · the month before · the same month a year earlier · Budget for the month · T3M · the same T3M a year earlier | the month, or the T3M, against that column |
  | Quarterly | the last 8 complete quarters, oldest first | against the same quarter a year earlier |
  | Annual | the last complete fiscal years · current YTD · Budget YTD · YTD annualised | against the year, or the same months, a year earlier; the plan column: the actual over the plan's months against the plan |
  | Annualised | LTM · L6M annualised · L3M annualised · YTD annualised | none |

  Every view prints LEVELS. A comparison column (the month before, the same month a year earlier,
  the plan, the same three months a year earlier) prints its own level and, beneath it in small type,
  the reported window's change against it; the reported window's own columns print the level alone.
  The four Monthly changes are the MoM, YoY, T3M-against-prior-year-T3M and against-plan changes the
  view always carried.

  **Budget YTD** ("Budget 2026 YTD", named for the memo's year) follows the year-to-date column. It
  prints the year-to-date plan budget-vs-actual read (`memo_payload.plan_figures(archive, "YTD")`)
  over that result's own `ytd_months`, with the actual over the same months against it. A plan
  covering fewer months than the year to date keeps the column's name, compares its own months only,
  and is flagged like a reporting-basis change: amber header, asterisk, and a line under the table
  naming the months and the matching actual ("the plan starts in April, so this compares April to
  June only, $38.7M actual against a $46.6M plan"). The note under the table holds one line per
  flagged column. With no plan month inside the year to date, or no plan on file, the column drops and
  the data quality list says why; December has no year-to-date column, so no Budget YTD either. A
  Budget YTD cell traces to the plan's own months and budget workbook cells and borrows no other
  month. Never clip the months of an already aggregated plan total. If its full window does
  not fit within calendar YTD (for example an explicit prior-year start), omit Budget YTD and
  name both windows and the unsplittable total in the absence/data-quality reason. The budget
  engine's explicit-start comparison remains unchanged; no partial total is invented.
  Rows are the same in every view: net revenue, gross profit, EBITDA and
  operating expense, each margin following its parent as a sub-row (the share as the level, the
  change in basis points).

  **Pre-compute every view in Python; the toggle only swaps what is displayed.** Run
  `references/performance_views.py --borrower-config <cfg> --out <perf.json>` and embed the payload.
  The browser performs NO arithmetic: a number computed in a `<script>` tag is neither gated by the
  validator nor traceable to a model cell, and the same inputs must reproduce the same memo. The
  payload follows the usual trace stores — method once per ROW, window definition once per COLUMN,
  operands per CELL — so it stays a few tens of KB even with four views. Its money figures are already
  in dollars — the engine converts from the model's declared unit, and each converted row's method line
  says so — as is the plan behind the vs-Budget column, which the engine converts alongside them. Embed
  the payload unchanged; scaling it again is the thousand-fold error in the other direction.

  No shading on any column, in any view: shading implied a "primary" basis, which is the judgment this
  toggle hands back to the reader. Colour green/red = favourable/unfavourable, on the change line
  beneath a level only, never on the level itself: a red May figure would read as May being bad when
  it is June against May that fell. The engine writes each change's colour (`tone`). Opex against an
  earlier period is neutral (it grows with revenue); opex and its share of revenue against the plan
  are red above plan and green below, judged on the size of the spend, since some workbooks store
  costs as negative numbers. A change the page prints as zero is grey and reads "+0", never "-0".
  Budget cells are "—" and the column is omitted when no budget is on file.
  A line the plan does not have (gross profit, operating expense) leaves the cells it feeds empty,
  never $0 and never another line's figure; each empty cell's trace says why, and the box states
  each reason once under the table. Operating expense with no group named in the borrower's settings
  is no figure in any column, with its reason stated the same way.
  Revenue and EBITDA mappings remain required. Missing or unavailable actual gross profit does
  not remove the box: gross profit and gross margin show "—" with a clear unavailable reason in
  every affected view/window, while supported revenue, EBITDA and configured expense figures stay.
  Never substitute zero, infer cost of goods sold, or guess a gross profit mapping. A real stated
  zero remains zero. A plan-only gross profit cannot imply an actual comparison: its dependent
  cells are unavailable too. Unavailable cells carry their reason, not partial or unrelated source
  hops; supported cells retain their own exact month windows and sources.
  Links to the Income statement review.

- **Collateral metrics** — per-deal, driven by `collateral-map.json`. Track the pledged
  asset lines that appear on the financials + coverage ratios vs funded debt. Component columns:
  level · MoM · YoY · vs Budget — moves shown as DOLLAR deltas WITH the percentage alongside, e.g.
  "+6,796 (+174%)" (dollar first: collateral is recovery math and dollar deltas are additive across
  components; a % on a de-minimis base reads as noise). The vs-Budget column compares each pledged
  component to the pinned budget's balance-sheet plan for the same month, read by `memo_payload.py`
  through budget-map `balance_sheet_rows` (keys match the collateral-map component labels) and traced
  to the budget workbook's own cells; INPUT-GATED — when the pinned budget has no balance-sheet section
  or budget-map carries no `balance_sheet_rows`, the column shows "—" and the box carries ONE note
  saying so, never a per-cell flag. A budget that plans only some of the components shows those, and
  each empty vs-Budget cell's trace names the rest and why (no footnote under the table); the total
  row is compared against plan only when every component it counts is planned. The box opens with
  "Pledged assets, tracked through the financials" and an (i) for the lien: a facts list (element 12)
  with a sources line when the collateral map carries `security_facts` and `security_sources`, the
  map's `security_summary` sentence otherwise. Links to the Balance sheet review. Liabilities
  (deferred revenue, etc.) are NEVER collateral; show inventory only if the borrower has it.

#### 1.3 Executive summary — the analyst's one-pager for the deal team

ONE card, five labelled prose blocks in a FIXED order, laid out as a facts list (element 12): the
label on the left, its prose on the right, a rule between blocks — the period update, then Liquidity,
Collateral, Covenants, Outlook — written the way a portfolio review reads to partners: the figure,
its comparator (vs Budget, vs prior year), then the driver. Prose, not bullets. Each block runs 2–5
sentences; each label deep-links to the section holding its detail, and anything longer belongs in
that detail section. The template owns the labels and the renderer sets the first block's cadence —
the writer writes only the prose.

- **Monthly update / Quarterly update** (`SUMMARY_UPDATE`) — the renderer titles this block from the
  period: a March/June/September/December period reads "Quarterly update" and its prose covers the
  quarter and the year so far; any other month reads "Monthly update" and covers the month and the
  year so far. Content: revenue and EBITDA vs Budget and prior year — the period first, the
  cumulative line second — then the driver attribution: which segment or brand moved, mix or margin,
  at the finest level the package reports (a package with brand-level revenue names brands; one
  without names mix and margin).
- **Liquidity** (`SUMMARY_LIQUIDITY`) — period-end cash against the floor, WHERE the cash came from
  (earned, borrowed, working capital — a balance can rise while every dollar is financing), months of
  runway when burning, and the expected direction with its basis (the plan, or the borrower's own
  guidance, named as such).
- **Collateral** (`SUMMARY_COLLATERAL`) — pledged components and their total, coverage against funded
  debt, and the prior-year or plan comparison where one is on file.
- **Covenants** (`SUMMARY_COVENANTS`) — one sentence when everything passes with room. Otherwise: the
  failing or governing leg with this period's figures, the certified-vs-model gap and which basis
  governs, and the nearest tight test with what clearing it takes.
- **Outlook** (`SUMMARY_OUTLOOK`) — the forward indicators the deal file carries (backlog, order
  book, seasonality and its timing), the governing question for the credit over the next test dates,
  and the open asks. Never a concern manufactured to fill the space.

**Numbers in these five blocks round to $X.XM / $XXXK.** Full precision lives in the tables, where
every figure is click-traceable; eight digits in a summary sentence is noise.

**Bad news lives in its home block, with the same syntax as good news.** There is no separate
red-flags list: a covenant miss is written in Covenants, a burn problem in Liquidity, a revenue miss
in the update — stated plainly, with figures and one consequence clause, exactly as a beat would be.

**Diagnosis is the summary's purpose.** Each block carries at least one read the tables do not state
directly — the quality of a comparator, a plan-shape artifact (months that cannot miss because their
plan columns are actuals), a move the reporting cannot yet explain and what would resolve it. A
summary that only restates table rows has failed, whatever its length.

**Analyst focus items are answered INSIDE these blocks, unlabeled.** No "you asked" list, no separate
focus block, no marker chips — the answer sits where the subject lives, as ordinary prose. An item the
period's data cannot answer says so in its natural block and goes to Flags as an open question. The
write-back still records each item's one-line finding for next run's continuity.

**The quiet-month pattern:** a performing credit with wide headroom produces SHORT blocks — one or
two sentences each — and stops. A quiet month must look quiet; that is what makes a loud month
legible. A concern is never manufactured to fill the space.

**Neutral worked example** — match this register and density:

> "**Covenants:** The model and certificate agree that all tests pass with more than 20% headroom."
> · "**Liquidity:** Cash is $5.0M against a $2.0M floor; $2.0M came from this month's draw, so
> operating cash generation remains the next test."

**Monitoring lenses — the completeness rule for the whole card.** Four lenses, FORWARD-looking
over the next 12 months / next two test dates: **Covenant · Liquidity · Performance · Revenue base**.
A fired trigger MUST be written into its home block — Covenant → Covenants, Liquidity → Liquidity,
Performance and Revenue base → the update (or Outlook when the concern is forward) — and a lens whose
colour CHANGED month over month leads its block's sentence with the movement ("liquidity moved from
amber to red this month: ..."). Colours come from this table — the same facts must fire the same
triggers every month:

| Lens | Red | Amber | Green |
|---|---|---|---|
| Covenant | Actual uncured breach; or projected breach within the next 2 test dates on current run-rate (for an either/or: BOTH legs projected to fail) | Headroom < 15% on any covenant at the latest test; or a no-cure test within 12 months that the current run-rate fails | All pass with ≥ 15% headroom and no projected breach within 12 months on run-rate |
| Liquidity | Cash below floor; or months-to-floor < 6 on BOTH burn bases; or an obligation inside 6 months that run-rate cash cannot cover | Months-to-floor < 12 on EITHER burn basis; or the cash build is financing-driven; or amort/maturity inside 12 months not covered by run-rate FCF | Months-to-floor > 12 on both bases, no uncovered obligation inside 12 months |
| Performance | T3M EBITDA (or the deal's primary profitability metric) negative AND worse than the prior-year window | Behind plan YTD on revenue or EBITDA beyond the materiality floor; or margin trend negative ≥ 3 months | At or ahead of plan, margins stable |
| Revenue base | Like-for-like trailing revenue contracting (T3M vs prior-year T3M, or LTM below prior FY) AND a planned growth driver absent or concentration rising | Trailing revenue flat; or > 50% concentration in one brand/customer/counterparty; or revenue behind plan beyond floor | Growing like-for-like, concentration stable, on plan |

An either/or covenant passing through one leg is the structure WORKING — single-leg reliance alone
never fires a trigger; what matters is whether the surviving leg is projected to hold. Lens colours are
model-proposed from these rules; the name-level watchlist and trajectory stay analyst-owned in
`our_view` and render as the header pills. No RAG grid renders anywhere.

#### 1.4 Trend chart
The window is 18 months, or the borrower config's `analysis.trend_months`. That is a whole number, or `"term"`.
A term opens at the deal's first advance, the earliest funding on the debt-service spec, else
at the agreement's date. Months of the window before the model's first month draw empty
(`trend_chart.lead_months`). One line under the chart then says where the model starts against the
first advance. The heading names the count, lead months included.

**The view**. The chart opens on the latest 18 months of the window, ending at the
run's month. From and To over the chart take any range of the window's months, typed as MM/YYYY;
"2/2022" and "02/22" read too. A month outside the window snaps to the nearest it holds. An entry that
reads as no month goes back to the last good one, with a hint under the boxes. A From after the To
swaps them. The legend sits on the same row, on the right, with a muted line under it on how the
boxes open. A slider under the chart moves a range of the same
length back to the window's first month; the arrow keys move it too. Each follows the other, and the
heading names the months on view. The columns narrow as the range grows. The flags and the axis follow
the view. No count of the events off the view prints over the chart. Printed,
the chart shows the latest 18 months.

ONE chart. Net revenue draws as bars. EBITDA, the model's own line, draws as narrower bars
in front of them, on the same axis. They are one colour (the system's chart token), a profit or a loss. The EBITDA margin is
a line on its own scale, which shares the money axis's zero and prints no labels. Adjusted EBITDA draws as an outlined bar
in each month that has one. The chart draws no gross profit and no operating expense. Both stay in the payload, as do the quarter totals. Mark any basis break with a dashed vertical
rule. A series the chart cannot draw gets one data-quality note that names it by its legend name: "The
trend chart's EBITDA line is not drawn: …".

Hovering a month shows net revenue, EBITDA, Adjusted EBITDA where the deal has it, and EBITDA
margin, each with its figure. Under each line a YoY row prints the change, muted,
then the same month a year earlier right under the figure: "(-12.3%) $11.40M". The margin's row
prints the change in points: "(-7.5 pts) 11.2%". A month with no month a year earlier reads "YoY —"; a line up from a loss
prints no percent. `memo_payload.trend_yoy` works out each one with its trace (`trend_chart.yoy`).

**EBITDA, then Adjusted EBITDA under it**. Every box, the month's hover, the
pinned month and each event's box, shows EBITDA. Where the deal has Adjusted EBITDA, the line under it
shows Adjusted EBITDA: "LTM EBITDA", then "LTM Adjusted EBITDA". The deal has it only from its files or
its record (`memo_payload.adjusted_basis`), the first of:
- the add-backs on the deal record, `capital_structure.ebitda_adjustments`. Adjusted EBITDA is the
  model's EBITDA plus each add-back over the same months;
- the fund's own template's add-back rows, which the capital structure read where the record holds
  none, the same way;
- a model Income Statement row the package labels Adjusted EBITDA. Adjusted EBITDA is that row.

A margin, a growth rate, a ratio or a pro forma row is no Adjusted EBITDA row. The chart's own EBITDA
row may carry that label. Then the package reports only Adjusted EBITDA: the EBITDA line takes that
name, and no second line prints. With none of these, no box prints Adjusted EBITDA. Nothing else
makes one, not a covenant definition's words.

Hovering or tapping an Adjusted EBITDA figure shows how it was reached, in numbers:
"LTM EBITDA $12.00M + Stock-based compensation $2.40M = LTM Adjusted EBITDA $14.40M". Each add-back
takes its recorded name. Under it, a Sources link opens a short list, one line per add-back: "Stock-based
compensation · Package Jun 2025, IS row 41". The tip stays open while the pointer is
on it. A figure the package labels Adjusted EBITDA says so, and that the files do not itemise its
add-backs. An add-back stated as an LTM amount counts only in the box whose twelve months
end on its month. A month or a window the add-backs do not cover prints EBITDA, and Adjusted EBITDA
as not on file. Its hover says why.

The multiple divides by Adjusted EBITDA where the box has it, else by EBITDA. Its label says which:
"Pro forma debt / Adjusted EBITDA" or "Pro forma debt / EBITDA". `trend_chart.event_ebitda`
names the EBITDA line; `adj_ebitda` and `adj_formula` hold each month's Adjusted EBITDA and its hover.
Every label says its words in full: "LTM Adjusted EBITDA", "Pro forma total debt", "Debt / EBITDA" at
close, "LTM revenue". No "Adj.", no "PF", no "rev.".

**Event boxes.** Each amendment, waiver and advance in the window has one box. It shows only on a
click; the chart draws no box above the plot. An advance up to five days after an
amendment is that amendment's funding and shares its box.
A box holds the LTM revenue with its growth on the LTM a year earlier. Then LTM EBITDA, and LTM
Adjusted EBITDA under it where the deal has it. Each is the twelve months to the
month end before the event, off the model. A line the sources give no figure for does not print
(show what the sources contain): no "not in the model", no "not on file".
Beside the LTM EBITDA, a box shows the figure a document stated at the time. The
LTM revenue shows one only where the document states revenue. It reads "LTM EBITDA $12.00M · certificate then $11.50M (p. 6)".
The deal setting `config/stated-ltm.json` lists each one: `period_end`, `ebitda`, `revenue`, `kind`,
`source_ref` (`file` in the deal documents, `page`) and `note`. A box takes the entry whose
`period_end` is its LTM-to month. With no file, no stated figure prints. The pop-out traces it to its
file and page.
An advance adds five lines:
- the existing debt: the model's balance-sheet debt at the month end before, net of OID. The rows
  are the ones the capital structure's check line adds up (`snapshot_leverage.debt_rows`);
- the amount advanced, the debt-service spec's funding;
- the pro forma total debt: the existing debt plus the amount advanced. Hovering it shows the sum in
  the box's own figures, "$80.00M existing debt + $5.00M advanced = $85.00M". A
  box missing either figure shows no sum;
- that debt over LTM Adjusted EBITDA where the box has it, else over LTM EBITDA;
- our loan's principal after it: its schedule's month end before, plus the advance.

A figure with no source, or a month before the model's first, leaves its line out of the box and the
pop-out. The deal's first advance reads the deal record's revenue, EBITDA, total debt and multiple at
close. Where the deal records add-backs, Adjusted EBITDA at close adds those of the twelve months
to the figure's month. The multiple is then total debt over it. Otherwise the multiple is the deal
record's own.

**Flags.** Each amendment in the covenant spec's `amendments_reflected` gets a purple rule and a flag on the month it
was signed. The flag reads `A-5` for the Fifth Amendment, by the number the document gives itself.
Waivers and consents read `W-1`, `W-2` in date order, and an amendment with no number reads a bare `A`.
An advance flag reads `$`, in teal. The advances take the top row of flags, the amendments and
waivers the row under it. The legend names the two rows; the margin prints no label for them. In its row, a flag that would touch the one
before it sits a step higher. Hovering a flag names its date and label.

**Event boxes**. A click on a flag opens its box on the plot beside the flag, inside the chart card,
like the month's hover. This holds for advances, amendments and waivers alike. A box is 360px wide at
most, the design system's figure pop-up. Each one opened after it sits a step lower.
Any mix of boxes stays open together. Only a box's own × closes it. A hover, a click on a bar or a
flag, the slider and another box leave it open where it is. A box moves by its head, anywhere on the
page, and keeps its place. Only its head, × and "Full terms"
take the mouse, so the bars under it still show their month. The month's hover draws above every box.

**EBITDA margin**. Each point of the margin line prints its figure, one decimal,
above the point, or under it near the top of the plot. The month's hover still shows it.

**The terms table**. An amendment's or a waiver's box ends with its terms table.
Its rows are Maturity date, Cash interest, PIK and Minimum liquidity, then each financial covenant in
force. Every row prints its value Before and After the document, in short values. A Change column
says "Unchanged", or a few words: "Extended 3 years", "−25 bp", "−10 points", "Removed", "New". A
change the record gives no After words reads "Amended", and its After cell "not on file". A
row the document did not change reads the value in force off the chain (`amendment_terms_chain`).
That is the last earlier change's new value, else the next later change's old one. Else it is the
covenant record's own threshold at the date. A value none of those states prints "not on file", and
the pop-out names what was searched. The other changes print on one line between dots.

**The box, condensed**. An amendment's box heads "A-1 · First Amendment · Apr 14 2023".
Every event's day prints as "Mar 5 2025", in the box, the flag's hover, the pop-out, the printed table
and the line under the chart. So does every day in the terms, the changes and the documents' names
It reads "Jun 30 2025", never "30 Jun '25" or "6/30/2025" (`memo_payload.day_dates`). An amendment's Advanced line names the day its advance funded. An
advance whose funding the debt-service spec marks estimated heads "Advance · funding date not on file".
Under it: "Shown at Mar 1 2023, the date the record holds in its place".
A legacy covenant's row reads "Senior leverage
(legacy)". A step schedule prints between arrows, each step with its dates ("5.50x to Jun '24 → 5.00x
Jul–Sep '24"). A month's year prints as 'YY, a day whole. An unchanged row is muted. The pop-out keeps the full words.

**Hover and pin.** Hovering a month shows its net revenue, EBITDA and margin, and names each event of
the month. A click on the month pins its box, with each event's lines in full. It stays while the mouse moves
away, until its × or Esc closes it. A click on another month moves the pin. A pinned box moves by
its month's head or an event's head in it, as an event box does. While a box is
pinned, a pointer that rests a second on another month shows its hover over every open box. Moving
off hides it. A box's "Full terms" opens the pop-out. The link prints only where the pop-out adds to
the box: a terms table or other changes, a linked document, a figure with a source trail, or more
than one advance. Otherwise it would repeat the box, and the box ends without it. The pop-out holds every figure of
the box, traced, and each advance with its spec note. Then the terms table, each row naming the
document, section and page of its value. Then every change of the covenant record's
`amendments_reflected[].changed` in full, with its section and page. It links the document.

**On paper.** Nothing can be clicked. So every event of the window prints in a table under the
chart, oldest first: its date, label, figures and the terms it changed.

**Text, axis and note.** Every word and figure on the chart is at least 11px on screen, whatever
width it is drawn at; it is redrawn when the width changes. Month labels thin out on a narrow chart
rather than overlap. The money axis carries its unit: "$15.0M", and "$15M" where the chart is drawn
under 500px wide. So no note under the chart repeats the unit or the file the Sources line names. The
note prints only a basis break; with none, nothing prints there.

A visible Sources line closes the chart and names the model; an (i) beside it opens how the chart is
drawn as a facts list (Data, EBITDA margin, Flags, LTM figures, Pro forma total debt). The payload works out and places every figure (`trend_chart.events`,
`trend_chart.amendments`); the chart formats and positions them. `validate_memo.py` holds each flag,
each box's figures and each box's labels to the payload.

### Tab 2 — Deal summary: the static deal record

The deal as underwritten and documented — it changes on amendment or restructure, not month to month.
Sources: deal-context `static.*` plus the executed documents, and every element cites its document. A
field the sources do not carry renders "not on file" (muted text, or the warning callout, `.callout[data-tone="warning"]`, for the
security summary) — NEVER invented, never estimated, never padded from general knowledge. Layout:
Company full width with Key terms under it, Transaction summary beside Security summary, Capital
structure full width.

- **Company** — the report layout: one lead paragraph on what the company does (prose
  `DEAL_COMPANY_PROFILE`), then each section with its text on the left and its table on the right,
  the heading level with the top of the table; it stacks below 760px. **Business model:** prose
  `COMPANY_BUSINESS_MODEL` beside a table card, "Revenue by business channel", the month on a grey
  line under the title and the total on the right; one row per channel with its record description
  under the name, its revenue in dollars and its share, each figure traced to the month's detail file
  (`borrower-config.detail_files`, read by `detail_shares.py`). With no detail file the record's
  channels print with their descriptions and no figures. **Customers and end markets:** prose
  `COMPANY_CUSTOMERS` and the customer concentration bar (the five largest customers and the largest
  single customer: the month's customer detail file, or else `customers.concentration_figures` as the
  deal record copies them from the underwriting memo, with their year and document), beside the end
  markets table (market and description, then its demand drivers). **Ownership and structure:** a
  facts list (element 12). **Management:** a table, each officer with the title under the name. Each
  section closes with one sources line, set right, documents separated by semicolons. A section the
  deal record does not carry is left out; the card prints no "not on file" lines. The prose boxes do
  not repeat the tables' figures.
- **Key terms** — the deal's economics as label:value rows from `static.facility`, in ONE table so
  every value lines up. Each row cites the document setup read the term from
  (`static.facility.term_sources`): the credit agreement, an amendment, a separate security or
  guaranty agreement, a fee letter, a closing workbook or the IC memo, never the agreement by
  default. Where several documents state a term, the fund's order of precedence (borrower-config
  `term_source_precedence`, else: later executed amendment, separate executed agreement on the
  subject, credit agreement, closing documents, deal memo, setup's estimate) picks the one the row
  shows; its box lists the others, says which agree and what each outranked one says, and the row
  reads "sources differ" when they disagree. Precedence decides only between documents that state
  the same thing: parts that different documents state (a fee letter's fee types, a sources and uses'
  closing fees) layer into one value, marked by `component`, and a higher document that is silent on
  a part does not outrank a lower one's figure. Setup's own estimate is never a row's value. A term with no recorded document cites the deal record
  alone; a row with no value cites nothing; a recorded source the memo cannot use is reported, not
  dropped. Each term is in one of three states: a stated value; "None." only when an executed
  document says so (else it prints the third state); "not stated in the documents on file", which
  links nothing. A blank field is "not on file in the deal file" (the record has not recorded it
  yet). An estimate setup worked out is never the row's value: the row reads "not stated in the
  documents on file" and only its box shows the estimate and its basis, labelled as not a term.
  The rows: borrowers, lenders / agent, guarantors, closing date, facility and
  accordions, maturity, amortization, cash interest rate, PIK rate, OID / closing fees, ongoing fees,
  exit or success fee, prepayment protection, ECF sweep, distributions basket, collateral, borrowing
  base (or "none" with the underwriting basis), and ONE financial-covenants summary row that
  deep-links to the Covenants tab — thresholds live there, not here. This card replaces the old
  collapsed Exposure box.
  When setup lays the card out (`static.facility.key_terms_card`), it reads as the facility in one
  strip of headline terms (label, value, grey note), then groups two to a row in the order a reader
  asks: Facility and repayment, Parties, Pricing and fees, Security and covenants. Each row is a
  label, a short value and a grey line under it. Closing fees are a table of fees whose total row
  sums them, with any note under the total naming the total. A term the record does not carry is
  left out rather than printed as "not on file". One sources line closes the card, set right,
  documents separated by semicolons. Values sit in cells and chips, so they carry no underline; the
  cell tints on hover.
- **Transaction summary** — ONE paragraph in the fixed house pattern: facility and structure (each
  tranche and accordion with its fee mechanics) → lenders and agent → use of proceeds → pro forma
  leverage at close with its EBITDA basis → security and guarantees. The writer reads the whole deal
  record and the documents, not only `static.facility`, cites the executed documents and the
  underwriting memo, and states what they contain. An element no source states is left out of the
  paragraph; there is no "not on file" callout. A right-aligned sources line
  closes the card.
- **Security summary** — who holds the loan and at what basis, as a facts list (element 12) of what
  the executed documents state: held at close (par), cost (par, or the stated percentage of par net
  of any OID per the fee letter), any stated principal, mark or enterprise value, and the holder. The
  holder restates the EXECUTED LOAN DOCUMENTS — the agreement's parties clause and any assignment —
  never inferred from fund names; the split across fund vehicles is said to be not stated unless a
  document states it. A figure no document states is left out, never estimated. No "as of" suffix
  on the heading and no sourcing callout; a right-aligned sources line closes the card.
- **Capital structure** — DEDUCED, said on the basis line, never in the heading. One card, laid out
  as the agreed design: the text column on the left (the basis line, the debt and leverage read in
  `DEAL_LEVERAGE_CONTEXT`, and the sponsor's equity at closing where the deal record holds
  `static.sponsor_equity_at_close`), the "Claims on the company" card on the right, the sources line
  under it, and the security package below.
  - The card's title line names the period and the twelve months' EBITDA the multiples divide by:
    "TTM" and the model row's own name, or "TTM Covenant EBITDA" when the leverage covenant is on
    Covenant EBITDA and its certified ratio reproduces funded debt over that sum within 0.5%.
  - A multiple's trace names the certified figure and the maximum only when the covenant tests the
    same debt. When the covenant tests net debt, the trace says the multiple is gross and names the
    net test's certified figure as the net test's.
  - One table of claims at the month end, columns Layer · Ranking · period · × EBITDA, every column
    holding for every row: each loan, ours first (its short name, the instrument's first clause; the
    rate line `facility.rate_line` and maturity under it; its month-end balance: its principal off
    its debt-service schedule, or the balance sheet's funded debt (the figure the leverage test
    uses) when no other lender is named and the two agree within 0.5%, or when no schedule is on
    file; its ranking in two words, second lien and unsecured read before first lien, "senior
    secured" read as no rank; its multiple of EBITDA); "Other funded debt on the balance sheet" when
    the balance sheet exceeds our principal and the named loans, all at the month end, by more than
    0.5%, never folded into our loan and never negative; the total only with more than one debt row;
    "Capital leases" as a memo row with no multiple when the balance sheet carries lease
    liabilities outside funded debt; equity at book as the residual, labelled an accounting value,
    with no multiple. No Notes column, no capitalization row, no equity market value.
  - Without `facility.rate_line`, the loan's line under its name is the rate's first clause, never
    the record's whole rate text.
  - The amount funded at closing is never set against a month-end balance: on an amortizing loan
    the gap is repayment, not unexplained debt. It sits in the balance's trace.
  - Security package: Lien (with the guarantor), Collateral as a one-column list, Account control
    and Documents, from `facility.security_package`; without it, the security sentence.
  - Sources lines are right-aligned, names separated by semicolons. The card's line names the
    documents its figures came from, each a link where the run has its address: the balance sheet,
    the debt-service schedule when a balance comes from it, the compliance certificate, and the
    deal record.

### Tab 3 — Covenants

The covenant status strip repeats at the top of the tab (same chips as Overview — the strip is
template-identical in both places), then:

- **Covenant detail & stress** — FINANCIAL COVENANTS ONLY. The grid seats the covenants that carry a
  `primitive` in the spec; reference-only entries (reporting, affirmative, negative obligations) get no
  grid seat, no chip and no list. An obligation appears in the memo only when BROKEN, and then in Flags
  & follow-ups (a missed deliverable in tier 2, a breached negative covenant in tier 1). One closing
  line may say that is where obligations are tracked.

  The grid: certified-vs-model, BOTH sides assessed, each with its own status and headroom (engine
  emits `status`/`headroom_*` and `cert_status`/`cert_headroom_*`); each side's headroom is a
  headroom bar (design system element 17) on the reference scale of −40% to +40%, hatched past
  either end. A Δ column explains each gap in one clause that names its kind (rounding only, no gap,
  definitional or unreconciled) and holds no figure; the writer's fuller explanation, when there is
  one (`COVENANT_DELTA_DETAILS`), opens from an (i) beside it. No tinted box: amber is the at-risk
  tone. The Result column uses the status words below (Pass, At-risk, Breach, Unresolved), and a
  covenant with no result this period reads "Not tested". OR-logic explicit. Breaches and at-risk
  tests first. A missing certificate or a covenant absent from it is stated as a finding, not skipped.
  Covenants whose next scheduled test is MORE THAN 12 MONTHS out render only in a compact closing
  block titled "Not tested within the next 12 months" — one row each, no stress rows, no strip chip;
  with none, the block is left out.

  **Covenant history — its own COLLAPSED block inside this section.** One matrix: a row per financial
  covenant, a column per test date from that covenant's first test, each cell a pass / at-risk / breach
  chip tracing to its test's required and actual. Lead with the tally per covenant ("breached 11 of 18
  tests since Sep 2024"). The model side always shows; the certified side appears for months whose
  certificate has been transcribed, and when history is model-side only the block says so once.
  Not-evaluable months render "n/e", never pass or breach. The matrix is history, not news — collapsed
  by default, and nothing in it seats the strip.

  **Forward stress — SITUATION-AWARE, from a confirmed menu.** The room the tightest test has today is the
  grid's headroom, so it is not repeated here, and the block's (i) shows only when the block holds a
schedule step or a breakeven. Scenarios are DERIVED, never invented:
  (a) unchanged run-rate; (b) the plan met exactly; (c) one scenario per PRESSURED thesis pillar in
  deal-context, built by removing that pillar's planned contribution from the plan; (d) the breakevens.
  Cap: four. The monthly run puts this menu to the analyst in its run-start question (monthly-monitor
  owns that ask) and renders what was confirmed. Assumption discipline: every scenario names its
  assumptions; where a needed input exists in NO document (e.g. marketing spend by brand), the scenario
  shows BOUNDS, each computed from the plan's own ratios (gross-margin flow-through vs
  contribution-margin flow-through), both disclosed — never one silently-assumed number. Every scenario
  row traces its arithmetic.

### Tab 4 — Financial performance

The income statement and cash flow reviews stack in the left column; the balance sheet review takes
the right. Each review keeps its full content:

- **Income statement review** (folds Revenue quality) — the fiscal statement-history table with typed
  summaries, then **Key observations (year-to-date)** — a handful of substantive bullets read across the
  whole YTD path, NOT a line-by-line table. For recurring-revenue deals include the ARR bridge, retention
  (organic vs combined across any basis break) and the deferred-revenue read.

- **Cash flow review** — fiscal statement history with typed summaries, then Key observations (YTD).
  Describe the supplied model's basis, not an assumed derivation. Opening and closing cash are endpoint
  positions, never summed; flag any reported net change that does not reconcile to the cash move.

- **Balance sheet review** (folds Liquidity & runway + collateral detail) — fiscal statement history
  (NO summary columns — balances do not sum) then Key observations (YTD), then liquidity/runway (burn on the
  YTD operating figure, months-to-floor, deferred-revenue cushion, one-time distortions flagged) and the
  collateral coverage detail.

Statement controls fold only supported breakdowns; rows no standard line takes stay visible, carry no
per-row tag, and are named once in a note under the table as shown as the borrower reports them. A
heading row with no figure is not named there; the table's gap note names it as blank.
Every line reveals all detail; print always includes every row in six-column panels regardless of
screen state. Preserve stored signs and exact cell traces. Missing operands/definitions stay unavailable
with reasons. Cash after debt service (defined) is a separate display measure, never engine free cash
flow. Its optional `shared_definitions.statement_cash_after_debt_service_ref` must name an existing
flow definition bound to the declared guarded model formula; do not invent a payment basis. Without a
usable definition no month can be filled, so its six lines are left out of the table and Data quality
names them and says why.

**What a statement table does not show is said in Data quality, not under the table.** Each blank cell
keeps its own reason in its box. The lines and columns a table leaves blank or out are named once per
statement in Data quality ("Income statement review — Not shown: …"), grouped by cause. A note under
the table listing what is missing is a list of what the sources lack, which the OS design system's
report rules leave out. Rows shown as the borrower reports them keep their
one note under the table: that note says what IS shown.

**Each review opens with its heading and a grey line, and closes with its sources.** The grey line
under the heading gives the months shown, the summary columns and the unit ("Jan 2025 – Jun 2026,
monthly, with FY2025, TTM and YTD 2026 · All figures in US dollars"). How a summary column is made lives in that
column's own box; the source file goes in one right-aligned "Sources:" line that closes the review
(the design system's rule). The review carries no method or lineage sentence and no
"open any figure" hint.
Leverage quotes only a unique configured covenant identity at its exact date/window/primitive; no
model fallback for a missing declared test. Working-capital days quote archived points, not a new
render-time calculation. Ratios and days never inherit money scaling.

### Tab 5 — Files & audit

- **Source documents** — the audit registry: EVERY original resource the report rests on, grouped —
  loan documentation · underwriting & diligence · monthly reporting · budget & forecast · working
  analysis artifacts — one row per document: the linked name (the same store URL
  the figure traces already resolve — no new URL derivation), what it is in one sentence written for
  a credit reader, and what it is dated or covers. A document the report relies on but cannot link is
  still listed, with its location described in words. The registry lists sources; it repeats no
  figures. It is the design system's description table (element 30, as the Company card draws it):
  the name with what it is under it, the date on the right. "Dated / covers" is a day, a month or a
  span of months, never the deal record's note on why a file was chosen. Every file this month's
  figures read is listed under Monthly reporting, the aging export included. The borrower's other
  submissions follow, one row per file name with how many there are and the months they cover.
- **The page footer** is one line: "Sources: every document this report rests on, each with its
  link, is listed under Source documents ↗", the link jumping to this registry. It names no list of
  its own.
- **Source text carries no em-dash.** A source's hover, its box line and a month's source line read
  "file - place": "1_Credit_Agreement.pdf - section FINANCIAL COVENANT, page 9".
- **Data quality** — restatements, extraction/format limits, definition gaps (certificate
  vs model), basis breaks, budget absence, derived-CF reconciliation, capitalization policy. Honest but
  quarantined — the Overview only inherits a caveat if it changes a conclusion.
  Each note is written for the credit reader: name the figures it affects and what to trust, in plain
  words. File names and month labels are fine; engine, module, config-key and file-format names are not
  (a reader cannot act on "path_in_store" or "aging_rows_do_not_sum_to_total"). When a note has a
  fix, say who does what in one clause — "ask the borrower for the signed certificate", "the monitor
  needs the folder connected" — never a config edit or a command. Each note opens with a short bold
  heading, and a fact is said once: the run's notes print first, and the analyst's notes do not
  repeat them. A note about a part of the page names what that part shows now.

- **Flags & follow-ups** — numbered open items, each a borrower ask or an unresolved question, in THREE
  TIERS: (1) items touching covenant compliance or covenant trajectory; (2) missing REQUIRED deliverables
  (agreement-mandated reporting not received); (3) everything else. Within each tier, items with a dollar
  amount sort DESCENDING by amount; unvalued items follow the valued ones in severity order. Sort keys come
  from the carry-forward items' `category` and `amount_usd` fields when present; where absent, classify
  from the item text. Numbering runs continuously across tiers. Each item ends with an ask or an open
  question; a status with nothing to ask belongs in its home block. The list carries no sentence
  explaining its order.

## Language contract — every reader-facing sentence

The memo is read by credit professionals under time pressure. The register is concise business
prose: facts first, numbers attached, one consequence clause, stop. The contract governs ALL prose —
summary, Key observations, covenant clauses, Data quality notes, Flags.

- Lead every sentence with the fact and its number; the consequence follows in at most one clause.
- Executive summary budget: five blocks of 2–5 sentences each; a quiet month runs one or two per
  block. If it runs longer, cut commentary, never facts.
- BANNED — intensifiers and emotion: "notably", "critically", "importantly", "concerning",
  "alarming", "comfort", "impressive", "striking". The number carries the weight; adverbs add none.
- BANNED — contrastive antithesis and negative parallelism: "not X, but Y", "X — but it is also Y",
  "passing today, however...", "it is less about X than Y". State each fact once, directly. Two
  facts that pull in opposite directions are two sentences; the reader can hold both.
- BANNED — preamble and throat-clearing: "it is worth noting", "the real story is", "what matters
  here". Delete and start with the fact.
- BANNED — commentary ABOUT a number in place of the number: "flattering", "artifact", "masks",
  "overstates", "understates", "the one bright spot", "paints a picture". State the two facts and let
  the reader collide them. Before: "May's +16.8% YoY is the one flattering number and it's an
  artifact — May 2025 was last year's trough." After: "May is +16.8% YoY, however last May was a
  trough month."
- BANNED — desk shorthand that does not decode literally: "the ask", "understates the ask", "prints",
  "lands", "paces to", "run-rate math". Write what is meant. Before: "the -4.7% YTD miss understates
  the ask." After: "January–March plan columns are actuals, so only April (-2.2%) and May (-18.9%)
  were real forecast tests; both missed."
- No corporate doublespeak: "headwinds", "softness", "challenged" — name the actual movement and
  its size instead.
- Worked example. Before: "Cash is not the near-term issue, but it is borrowed cash." After:
  "Cash $5.0M vs the $2.0M floor; $2.0M of the balance is this month's draw."

**Trend corroboration (applies to every trend claim).** A sentence asserting a trend (rising, falling,
five straight months, drifting) pairs with a corroborating fact from ANOTHER statement, module, or the
covenant schedule when one exists — the driver line behind it, the cash consequence, the covenant test it
approaches. Where the outputs surface no companion fact, the plain trend statement stands alone; a
companion is never invented to fill the pairing. Causes are still cited or asked, never asserted
(Evidence discipline).

## Statement reviews — how to write Key observations

**The admission test — every bullet passes all three or it does not render:**
1. It states a MOVEMENT or a LEVEL against a benchmark (plan, covenant, own history, prior year).
2. It clears the materiality floor.
3. It carries a consequence or an ask in the same breath.

**The evergreen test:** a sentence that could appear unchanged in ANY month's memo regardless of the
numbers is not an observation — it is a methodology statement, and it lives in Data quality & basis
notes, stated once. "Ending cash ties to the balance sheet by construction" and "this is a derived
indirect statement" are the canonical offenders: true by definition, informative never. A borderline
fact ("investing was zero all five months") earns its seat only with the implication attached ("no
capex while burning — the entire outflow is opex and working capital"). The Step 4b fact-check pass
applies this test and deletes what fails it.

Read the FULL analysis-window series for every line of the statement, then surface only the handful that
matter, each a real analytical read grounded in the path — for example: a line negative or positive EVERY
month with no inflection; the single line that IS the driver (revenue up but EBITDA flat because R&D/S&M
absorbed the gross-profit gain); a monotonic build (deferred revenue rising every month); a within-year
trough a MoM view misses (cash near the covenant floor in month X); the TRUE run-rate on a YTD basis (e.g.
operating burn) versus a misleading single month; a cost capitalized rather than expensed showing up
across statements. Keep it to the material few, not every line.

Cross-statement articulation belongs here, in this prose — net income → cash flow & equity;
Δ working capital → operating cash; ending cash → balance-sheet cash — not in separate tie-note boxes.

## Comparison discipline

LEAD with the YTD path (the analysis window). When you must compare two points, choose the LIKE-FOR-LIKE
one in this order: same-month prior year (no basis break) → sequential month (same basis) → trailing
window (same basis). When an acquisition/divestiture breaks the basis, SAY SO ONCE in Data quality, tag
affected comparisons inline ("basis break"), and never lead with a number the reader must discount.
Seasonal borrowers: sequential moves are noise — prefer YoY or seasonal-window comparisons.

## Evidence discipline (what synthesis may assert)

- **Causes are cited or asked — never invented.** Every causal claim ("driven by", "due to", "consistent
  with PIK/timing/seasonality") points at a specific module-output fact (a line-read record, a bridge
  component, a variance row, a covenant figure). If no output contains the cause, ASK: state the
  unexplained move, name candidates as candidates, and put the question in Flags & follow-ups.
- **Aggregate deltas reconcile before they get a story.** Any MoM/YoY/YTD move you narrate is first
  decomposed against per-line records (line_read for BS/IS aggregates; mom_bridge for net income; CF
  totals for cash), naming the lines that cover the bulk. A delta whose components cannot be identified is
  reported as UNRECONCILED — a finding, not a licence to guess.
- **"New"/"first-time" claims carry their evidence** — only from a module flag, after checking that
  record's `prior`/`last_observed`/`run`. If history is short, write "first appearance in the model window
  (model starts <month>)", never "nil previously" off a zero baseline.
- **"Debt" states its basis** — name the rows behind any figure labelled debt and, where covenant-spec
  defines Indebtedness/Total_Debt, reconcile to it (both figures, gap explained). A debt figure that
  ignores an existing covenant definition may not appear in the Overview.

## Judgment pass over the full series (not just fired flags)

Deterministic line-read flags are a FLOOR, not the ceiling. Before writing, read the per-line monthly
`series`, the full `line_read` records, and the additive signal blocks — `ratio_trends`,
`working_capital_divergence`, `reclassifications`, `emerging_trends`, `performance_review`,
`balance_sheet_yoy`, `ebitda_addback_register`, `funded_debt` — and narrate the developing / interrupted /
relational stories point-in-time rules miss, each still bounded by the Evidence discipline. Routing:
- **Covenant detail & stress (covenant/leverage):** `funded_debt`, leverage incl. Debt/Gross-Profit, `ebitda_addback_register`.
- **Balance sheet review:** `balance_sheet_yoy` levels, `working_capital_divergence`.
- **Income statement review:** `performance_review` (MoM / YoY / YTD-vs-PY / TTM-vs-PY), led by the
  like-for-like lens; revenue-mix and margin `ratio_trends`.
- **Cash flow / statement notes:** `emerging_trends`, `reclassifications` — as business facts.

## Style
- **Palette & look (fixed for every borrower):** the OS design system (`os.css`),
  inlined whole into the template: shadcn zinc, Geist, light and dark. Indigo marks only what the
  reader acts on (links, the selected tab and view, a traced cell). Every status is a glyph and the
  memo's own word with a tone: pass → success, at-risk → warning, breach → danger, unresolved (to
  confirm) → info, not tested → neutral — status pills (`.pill[data-tone]`), covenant chips
  (`.covchips` > `.covchip[data-tone]`, legs in `.covlegs`), callouts (`.callout[data-tone]`), and a
  KPI tile (`.kpi`) per collateral coverage cut. The tab bar is the system's underline
  tabs, the Performance time basis its segmented tabs; trace boxes, chart tooltips and event boxes
  are system popovers. Trend-chart colours are the system's chart tokens, read through CSS so dark
  mode redraws them. Copy the template's CSS/JS verbatim; never restyle per deal.
- **Collapse mechanics:** the two Overview metric boxes are collapsible cards (persistent header bar + teaser figure,
  chevron, body hidden until click) per the example's pattern. The chevron is a VISIBLE affordance —
  at least 16px, rotating on expand — not a decorative dot; a reader who cannot see
  that a box opens never opens it. The covenant strip is NEVER collapsible.
  `@media print` force-expands every collapsible (IC memos get printed); the trace-init JS runs on the
  full DOM so collapsed content keeps working traces when expanded.
- deal-context `static.business_profile` is a diagnostic LENS everywhere, never a section.
- Findings are business facts ("the warranty reserve has not moved in five months"), never rule/tag jargon.
- Source every figure (file + period); where certified and model values both exist, label which is which.
- **Write every MONEY figure in dollars.** Three of the borrowers keep their model in thousands, so a
  money figure in a module's `results` may be a thousandth of what it means: 9,750 for $9,750,000. Each
  output's envelope says which — `reporting_unit.scale`, how many dollars one figure stands for — so
  multiply a money figure by it before it reaches the page. **Multiply nothing else.** A result says what
  kind of quantity it is in its own `unit` field: `usd` is money and scales, while `ratio`, `%`, `x` and
  `days` do not — a gross margin of 0.35 multiplied by a thousand claims a 350x margin, which is the same
  class of error in the other direction. The engines' own prose (headlines, notes) is already in dollars,
  whatever the model's unit. A memo that understates a borrower a thousand-fold reads as a collapsing
  business. This rule governs figures written in PROSE. The engine-rendered statement tables display in
  the borrower's own reporting unit and say so in the corner header ("($000)") and the grey line under the heading, and
  the collateral table displays in $MM — the payload behind them, and every trace, stays exact dollars.

### Figure traces — ONE interaction, THREE visual patterns

The archived module JSONs carry per-figure `source_ref` and `calc` notes. Surfaced figures USE that
trace, all the way to the ORIGINAL files. Nothing traceable ever looks like a hyperlink.

- Trace data lives in INVISIBLE spans (no underline, no color — plain text): `span.trc` for a computed
  figure (`data-calc` context, `data-steps` labeled value lines, `data-hops` source lines), `span.srclink` for a
  direct-source figure (`data-href` + sheet/cells detail in `title`; NEVER a raw `<a href>` — host pages
  restyle and navigate real anchors), `span.srcmiss` when the source is known but its store link is
  unresolved.
- `data-hops` is written as an inline list of source lines. The renderer writes each distinct line once,
  in the memo's `#hop-table` JSON island, and leaves in `data-hops` the lines' places in that table;
  the box reads them back with `window.hopRows`.
- The CONTAINER is the control; init JS classifies each span's context:
  - in a TABLE CELL → the whole td/th is clickable (`.tcell`): hover tints the cell, click opens the
    box, the open cell stays highlighted;
  - in a STAT TILE (the coverage KPI tiles) → the value is the control, same behavior;
  - in PROSE (a sentence or bullet — no cell to highlight) → the span itself carries a thin neutral
    dashed mark (`.pmark`), the ONLY text-level marker in the memo.
  Selection feedback is per CONTAINER, not per row: hovering highlights the individual cell / chip
  (prose marks tint on hover), and the container whose box is open keeps a `.trc-sel` highlight until
  the box closes (click-away or Esc).
- The box is WRITTEN FOR THE MEMO READER — an analyst who knows the borrower's source files and knows
  NOTHING about how the memo is produced. Cite what the READER can open: the source document, the model
  workbook, the memo's own sections. Never name plugin internals in box text: no config/spec/map/archive
  file names (borrower-config, covenant-spec.json, certified-values, source-map, module JSONs), no engine
  or script names, no run mechanics ("at setup", "at synthesis", "module", "transcribed to...").
- Two box variants, one design:
  - COMPUTED figure — heading "How this figure was arrived at": a one-line context sentence, then THE
    CALCULATION AS A FEW LABELED VALUE LINES (component → value, result line last, never more than ~4
    lines), plain business language from the module's `calc` note — never formula/tag jargon; then each
    hop — the model cell (sheet!cells from `source_ref`), then the borrower's own document, READ OFF
    the ref's `upstream` entries (`store` + `path_in_store`, and `sheet` or `section` where present).
    The module resolved that hop when it produced the figure; rendering re-derives nothing.
  - DIRECT-SOURCE figure — heading "Source": the CITATION ONLY — file + where in it (sheet/section/page,
    from the span's `title`) — and the file link. No boilerplate sentence; when the location detail is
    uncertain, the file link alone is enough.
- URLs via `monitor_lib.store_link` — the envelope's `stores[<store>].url_base` and the ref's
  `path_in_store`, as the SharePoint address that OPENS the file (`monitor_lib.store_url` for a
  path). A memo link opens the file the way a dashboard link does; the plain path address
  downloads it, and put the workbook in the reader's Downloads folder. The box's hop links
  ("Open: <file>") and the section jump chips are the ONLY real anchors in the memo; nothing
  bare-navigates — a reader always gets the box first, the file one click deeper. The one
  exception is the Source documents registry, whose rows ARE the linked names (Tab 5): a
  document's name there opens the document.

### Coverage is a contract — EVERY number answers when clicked

A number that answers nothing when clicked is a DEFECT, not a style choice. The data is stored once per
ROW and once per COLUMN so the payload stays small; the template JS composes each cell's answer.

- Statement tables (`table.traced`): clicking ANY cell composes its trace from two stores — the row
  (`<tr data-method>` states HOW the line is computed; computed rows — subtotals, ratios, bridges, every
  derived-CF line — also carry `data-steps`, the CURRENT month's arithmetic as labeled value lines,
  result last) and the month column header (a `trc` naming the model column + the package file that
  supplied it, from source-map). A row with no `data-method` is transcribed — the box states "As reported:
  transcribed from the file linked below", or "transcribed as the borrower reported it" and that the
  memo holds no link to that file. Never store per-cell payloads.
- The YTD header states the sum rule and defers to the month headers for provenance.
- A figure COMPUTED outside the tables — covenant model values, stress breakevens, headroom, burn,
  months-to-floor, coverage ratios, retention — carries its own standalone `trc` with its calculation
  steps; certified/package-stated values are `srclink`s to their file.
- SNAPSHOT boxes: Exposure value cells hold `srclink`s to the executed documents deal-context names for
  them (per-figure sources captured at setup — LSA, fee letter, IC memo); the funded debt cell is ONE
  trace whose box shows the model sum AND the certified Indebtedness with both hops (one cell = one box —
  a cell never holds two competing traces). The Performance box is a traced table in every view — COLUMN
  headers carry the window definition (which months, and what it is compared against, from
  period_windows.py) + the model hop, metric rows carry `data-method`, and each cell carries its own
  operands from the pre-computed payload. Switching view re-composes the cells from that payload and
  re-binds the traces; a view the reader has not opened yet still answers when they do. The Collateral component table is
  traced the same way (rows = collateral-map component reads; columns = level / MoM / YoY / vs Budget,
  the moves as dollar-with-% pairs; the vs-Budget cells hop to the pinned budget workbook via budget-map
  `balance_sheet_rows`); its coverage tiles are traces. Covenant chips stay internal links —
  their values live in the Covenant detail & stress section.
- Covenant THRESHOLDS and stress schedules `srclink` to the credit-agreement/amendment section they come
  from (the same terms covenant-setup distilled into covenant-spec.json). The trend chart ends with a
  visible sources line to the model; how the chart is drawn opens from an (i) beside it as a facts
  list.
- A prose figure that merely RESTATES a table cell inherits the table's coverage — do not re-link it
  (every fact lives in exactly one place).

### Degradation — never a broken or guessed link

- An output whose envelope carries no `stores` → no link resolves; Data quality carries
  ONE note, written for the reader: "Figures name their source file but do not open it — this
  borrower's files are in a folder the monitor does not know." Instead of flagging every figure.
- A figure whose ref names no store (the envelope has others) → `srcmiss`: the container still answers (the box names the
  file, no link) + a Data quality flag.
- A ref with no `upstream` → the trace stops at the model cell + ONE Data quality note:
  "Figures trace to the model but not through to the borrower's own monthly file for this month." The
  module records the gap; the renderer reports it rather than trying to close it.
- A trace hop whose file cannot be resolved renders as a PLAIN-TEXT hop line naming the file (`h: null` —
  the calculation steps still show).

The report never restates lineage prose — the trace answers "which file?" and "how computed?" directly.
