# Changelog

Notable changes to Credit Monitoring are recorded here.

## [Unreleased]

### Added

- In a Claude Tag channel, a review of a new month first adds that month to the borrower's financial workbook, as in Cowork. The channel used to stop and ask for the month to be added in Cowork.
- In a Claude Tag channel, an existing borrower's setup can be changed in the thread, for example to point it at a new approved budget. Claude asks its questions in the thread and saves the updated settings to the borrower's folder in SharePoint. Setting up a new borrower, a new store or covenants still runs only in Cowork.
- Each Key terms row cites the document its value was read from, such as an amendment, a fee letter or the credit agreement. It no longer cites the credit agreement by default.
- When several documents state the same term, the row shows the one that ranks highest: a later amendment, then a separate agreement on that subject, the credit agreement, closing documents, then the deal memo. The row's box lists the other documents and reads "sources differ" when they disagree. A borrower can set its own order with `term_source_precedence` in its borrower config.
- A Key terms row's box names the page and clause, or the sheet and cells, where the term was read. Its link opens a PDF on that page and a workbook on that cell where the viewer supports it.
- Setup records every document that states a facility term, with its kind, date, what it says and where it says it, so the memo can rank and cite them.
- Setup fills every Key terms field, including borrowers, lenders and agent, PIK rate, amortization, prepayment, excess-cash-flow sweep and borrowing base, and asks once whether your fund ranks its documents in a different order. For an existing borrower, setup adds the missing fields from the documents on file without asking its questions again.
- The memo's Company card shows each customer's, end market's and service line's share of the month, worked out each month from the borrower's own customer-level and line-level detail files. Shares are largest first, total 100.0%, and each one traces to its file and cell. A customer whose status is not in good standing is tinted. With no detail file for the month, the share reads "not reported by the borrower"; nothing is estimated.
- Setup records where the borrower's monthly detail files are and how to read them (`detail_files` in the borrower config), and lists each end market's customers. A new check names any customer that no end market lists, or that two list.
- For a borrower that sends no customer-level detail file, setup can copy the customer concentration figures from the underwriting memo, and the Company card draws them as a bar.
- Setup can record three optional deal-record fields for the capital structure card: the loan's rate line, the security package in parts, and the sponsor's equity at closing. Without them the card prints the deal record's sentences and leaves out the sponsor line.
- The collateral map can lay out the lien in parts (`security_facts`, `security_sources`). The Collateral box's (i) then shows them as a list with a sources line.

### Changed

- Monitoring memos are about a third smaller. Printed statements no longer carry each figure's trace, which paper never shows, so a six-borrower portfolio dashboard fits the hosted page limit again.
- A review no longer patches an engine while it runs. When a figure looks wrong, the review keeps the shipped engine's answer and names the suspected defect in its exceptions.
- The portfolio dashboard, the monitoring memo and the folder guide have a new look: grey neutrals, the Geist typeface, and light and dark modes that follow your system setting. Purple marks only what you can click. Each status shows a symbol and a word in one of four tones. Wording, figures and behaviour are unchanged.
- Key terms print as one table, so every value starts at the same place.
- Key terms rows show one of three states: the value a document states, "None." only when a signed document says the deal has no such term, or "not stated in the documents on file". A setup estimate is never a row's value; it appears only in the row's box, marked as not a contractual term.
- A Key terms row that the deal record has not filled in yet says so, and the memo says that running setup again fills it.
- On the portfolio dashboard, a page that fails to open says why in plain words when the live data names the kind of failure. A month that cannot be shown says so and asks you to tell the team.
- In the memo's Company card, a fact the deal record holds in parts prints one labelled line per part, and a list prints one line per item with its notes under it. The documents a fact cites are named once, in its source box, and setup's editing notes no longer show.
- A figure's box names each source file once, by its short name, then the sheet and cell or the page and section, then the months it was read for. Folder paths and status words no longer show. The borrower's documents come first; our own model follows in grey, marked "Our model".
- What a statement table leaves blank or out is said once per statement in Data quality, in plain words, grouped by cause, with its months as a short range. A blank cell's box gives the same reason. Numbered footnotes under the table, in the run's technical wording, are gone.
- In the memo's Deal summary, a long term prints as a headline with up to a few short bullets. A cut line ends in "… more", and the cell's box holds the full text. A list in brackets prints as sub-bullets.
- Company card labels read in plain words, for example "Revenue stream" in place of a field name.
- In the Files & audit tab, each document line names the file by its own name, then a short note and its date. Where the file is filed, and any long note, open in the line's box. A note under the list says which documents do not open from the memo.
- A statement row's box states how the figure was made once, in plain words, such as "As the borrower reported it on its income statement". A total's box says in which months the lines under it add up to it.
- Statement rows that match no standard line no longer carry an "unplaced" tag. One note under the table names them as shown as the borrower reports them.
- When a borrower's covenant terms define no cash after debt service figure, the six cash-after-debt-service lines are left out of the cash flow table. Data quality names them and says why. They used to print as blank rows.
- Statement intros say "All figures in US dollars".
- A figure's box names the input each source supplies when the figure uses more than one, and says a ratio as the division it is, naming the rows. One input read from each month's file prints as one line with a link per month.
- A blank statement cell's box says only why the figure is not shown. It no longer names a method or a source.
- Every figure box in the memo has one layout: a title naming the figure and its period, how it was made, then a Sources block with one line per file. Each line gives a short name you recognise, such as "Jun 2026 package" or "Credit agreement", with the cells or page beside it; hover for the exact file name. Our model prints as one grey line per sheet.
- The Company card runs at full width with Key terms under it. Each fact prints its statements, then any table, then a short "Sources:" line. A list of like items, such as management or fees, prints as a table. Operating KPIs and headcount are no longer printed on the card.
- The memo's Company card reads as a report: a lead paragraph, then Business model, Customers and end markets, Ownership and structure, and Management, each with its text beside its table. Each section has one sources line.
- In the Company card, revenue by channel shows each channel's dollars and share for the month, customer concentration is a bar, and ownership is a list of facts. The card no longer prints "not on file" lines.
- Memo section headings are larger, with a rule and space above each one after the first. Figure boxes have a little more room inside and between their title and body.
- The memo's Key terms card can lead with a strip of five headline terms, then four groups: Facility and repayment, Parties, Pricing and fees, and Security and covenants. Setup lays it out in the deal record (`static.facility.key_terms_card`); a deal record without that layout keeps one row per term.
- In the Key terms card, closing fees print as a table whose total row adds up the fees. When the deal record's total does not match that sum, the card says so under it. One sources line closes the card.
- The memo's Transaction summary and Security summary state what the sources contain. The Security summary is a list of facts (held at close, cost, any stated balance or mark, and the holder) in place of the eight-column table. Neither card prints "not on file", a warning box or an "as of" note; each closes with a sources line.
- The memo's capital structure is one card: the basis line, the debt and leverage read, and the sponsor's equity at closing on the left, and "Claims on the company" on the right. The claims table names the month and the twelve months' EBITDA it divides by, with Layer, Ranking, balance and × EBITDA columns. The security package prints below as Lien, Collateral, Account control and Documents.
- Every link with the ↗ arrow in the memo lands on the figure it names and highlights it. A Performance or Collateral row opens the statement review on that line's cell for the latest month; the Key terms link highlights each covenant's test and result; a link in the text highlights its section heading. A row the statement review does not show prints its name without an arrow.
- The memo's Overview leads its metrics with a row of tiles: year-to-date revenue, each cash line and each coverage cut. The row wraps onto a second line when there are more than four tiles, and the executive summary is a two-column list.
- In the covenant grid, each side's headroom is a bar, the Result column says Pass, At-risk, Breach or Not tested, and the note is one clause with the fuller text behind an (i). The covenant strip drops "click for detail", and the empty "Not tested within the next 12 months" block and the repeated room-on-the-tightest-test row are gone.
- The memo's trend chart reads at every width: its text is at least 11px, month labels thin out on a narrow chart, and the money axis shows its unit. It ends with a visible sources line, with how it is drawn behind an (i), in place of "Show sources". A flag's box opens on the chart beside the flag and prints only the lines the sources give a figure for.
- In the Financial performance tab, each Liquidity & runway figure opens its own box with the months it uses, in place of the engine's working note.
- Aging buckets read Current, 1–30 days through Over 90 days, and a Share cell shows its own division. The days rows state their formula, and the Leverage row says it is the covenant test's figure. Balance sheet review titles are titles only, with the period on a grey line under them.
- Each Financial performance review opens with its heading and a grey line giving the months shown, the summary columns and the unit, and closes with a sources line. The method and lineage sentences and the "open any figure" hint are gone.
- In the Liquidity & runway block, a negative burn reads as cash added. Statement tables have more room in each cell.
- The Files & audit tab is written for the reader. Source documents lists each file's name with what it is under it and its date or months on the right. The borrower's other submissions are one row per file name, with a count and the months they cover, and the aging export is listed under Monthly reporting. The budget row is dated by the months it covers.
- Data quality names missing statement lines in words, shows a stored file address as the file name only, and says who does what where there is a fix, such as asking the borrower for a signed certificate. It says each fact once.

### Fixed

- A Performance box change that rounds to zero is grey and reads "+0". It used to print a red "-0 bps" or a green "+0.0%".
- Interest coverage stays positive when a package records interest only as a cash outflow on the cash flow statement.
- Total operating expenses and opex to revenue show as unavailable, with the reason, for a borrower with no operating expense rows. They used to show 0.
- When the model has no net income for both months, the memo says the net income bridge was not built, as a watch item. It used to say the bridge failed to tie.
- The receivables and payables check runs for a borrower whose package has no cost line. Payable days are left out with a note naming the missing line; everything else still reports.
- When a file a review needs cannot be opened, the memo and the module's results name it by its place in the connected folder (`store:...`), not by its full path on the computer that ran the review.
- A setting changed after a review was accepted, such as a corrected budget map, is used by the borrower's next review. Finishing that review no longer stops on it. A setting changed while a review runs still stops it.
- The box that opens from a figure in a statement table says how the figure was made once. It used to print the same sentence twice.
- A statement figure copied as reported now says where it came from only when its box links that file. When the box links no file, it says the memo holds no link to it. It used to point at a package below that was not there.
- When setup names the borrower's total debt line, the memo's capital structure shows total funded debt. It used to be missing for that borrower.
- A Key terms row no longer links a document that its readable folder does not hold. The memo names the document as missing instead.
- Margin and growth rows in the statements fill in when the financial workbook uses the same row name more than once. They used to be blank.
- The Transaction summary no longer says that no document states the agent, the use of proceeds or the leverage at close only because a deal record field is empty. It used to contradict the paragraph above it.
- The capital structure no longer reports repayment on an amortizing loan as unexplained debt. Our loan shows its month-end balance, and total capitalisation is no longer shown.
- Balance-sheet debt beyond our loan and the named lenders is its own row, never part of our loan. A second-lien or unsecured loan is no longer ranked first lien.
- A gross leverage multiple is no longer set beside a net-debt covenant's certified figure. The capital structure card's title names the EBITDA row it divides by, capital leases return as a memo row, and the sources line links the documents the figures came from.
- A third collateral coverage cut no longer drops off the Overview.
- A deal with no cash floor no longer shows "Floor unresolved" rows or a note asking you to check setup. Data quality says once that months to a floor are not worked out.
- The check on a finished memo accepts the new Overview and Company card. It used to refuse a memo whose cash tile printed in millions, or whose Company card showed revenue, customer or end-market shares. It now checks the revenue and end-market tables against the run row by row.

## [1.7.1] - 2026-11-10

### Changed

- Reworded code comments and examples to use the fictional sample's figures and folder layout.
- Removed an unused folder-connection reference; `references/runtime/cowork/files.md` covers it.

## [1.7.0] - 2026-11-03

Versions between 1.3.3 and 1.7.0 were internal and were not public releases; this entry covers the memo changes since 1.3.3.

### Added

- The memo's trend chart can cover the deal's whole term, from the first advance, when the borrower's settings ask for it. It opens on the latest 18 months, with From and To boxes and a slider to move back in time.
- The trend chart marks each amendment, waiver and advance on its month. A click opens its box: LTM revenue, revenue growth and EBITDA to the month end before it, and for an advance the amount, pro forma debt and leverage. Hovering a month adds its change on a year earlier.
- Each box shows EBITDA, and Adjusted EBITDA under it where the deal record or the model carries it. Hovering Adjusted EBITDA writes out the add-backs with their sources. A month's box can be pinned and moved.

### Known limitations

- An advance's box reads "not on file" for existing and pro forma debt.

## [1.3.3] - 2026-11-02

Versions between 1.1.0 and 1.3.3 were internal and were not public releases; this entry covers everything since 1.1.0.

### Added

- Workbook Source Register and an explicit refresh workflow for supported workbook edits, with preserved originals.
- Expandable financial statement lines, calculation explanations and period-matched Budget YTD comparisons.
- Runtime prerequisites check before workbook work, with recovery guidance. The plugin never installs software automatically.
- Instructions for administrator-configured Claude Tag channels, including links from memo figure traces to files in SharePoint. Public onboarding remains Claude Cowork only.

### Fixed

- Missing budget lines are not treated as zero; monthly comparisons show levels and changes.
- Unconfirmed judgments are withheld and conflicting covenant evidence remains unresolved.
- Saved-review paths and dashboard views preserve accepted history.
- A trace step that names a review's own record copy of a workbook opens the borrower's workbook instead, so a re-saved record copy no longer stops the next review.

### Documentation

- Updated the guides, limitations and contributor requirements for the new reports, runtime prerequisites and Cowork scope.

## [1.1.0] - 2026-09-21

### Added

- Sample-first onboarding: a completed June 2026 sample (six fictional borrowers — workbook, memo, and portfolio dashboard) viewable with no plugin install or review run, via the new `sample-output/` guide.

### Documentation

- Restored the "Advanced: the portfolio dashboard" README section and its cross-link from the two-outputs paragraph, so this candidate does not regress the walkthrough public `main` merged separately.
- Pinned the sample ZIP download to the `v1.1.0` release it will ship under, instead of `releases/latest`. The `v1.0.0` release contains only `credit-monitoring.plugin` and `SHA256SUMS.txt` — the sample ZIP was never published there, so this link resolves once `v1.1.0` itself is published, not before.

## [1.0.0]

Initial public release.

### Added

- Claude Cowork workflow for organizing borrower reporting and signed loan documents.
- Financial workbook and review-ready monitoring memo outputs.
- Optional portfolio dashboard derived from selected completed reviews.
- Read-only source-folder handling and separate writable output selection.
- Evidence links, missing-information flags, and analyst-review boundaries.
- Application-preserved run manifests with integrity checks before reuse.
- Deterministic plugin packaging and published SHA-256 verification.

### Supported scope

- Claude Cowork is the supported v1 environment.
- Updating a hosted dashboard at the same link is not supported in v1.
- See [Limitations](docs/LIMITATIONS.md) for the complete current scope.

[Unreleased]: https://github.com/100xopensource/100x-credit-monitoring/compare/v1.7.1...HEAD
[1.7.1]: https://github.com/100xopensource/100x-credit-monitoring/releases/tag/v1.7.1
[1.7.0]: https://github.com/100xopensource/100x-credit-monitoring/releases/tag/v1.7.0
[1.3.3]: https://github.com/100xopensource/100x-credit-monitoring/releases/tag/v1.3.3
[1.1.0]: https://github.com/100xopensource/100x-credit-monitoring/releases/tag/v1.1.0
[1.0.0]: https://github.com/100xopensource/100x-credit-monitoring/releases/tag/v1.0.0
