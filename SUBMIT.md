# P2: Rider COD Cash Reconciliation — Submission

## How to run
- **Command:** `python app.py` (run `pip install -r requirements.txt` or `pip install flask` first if Flask is not installed)
- **URL:** `http://127.0.0.1:5000`

## My first prompt
- **Tool:** Gemini + Claude
- **Exact verbatim prompt:**

> Do NOT write any application code yet. Read `p2_expected_cod.csv` and `p2_collections.csv` in this folder to verify all row IDs, and create ONLY a file named `ASSUMPTIONS.md` in the root directory implementing MY exact reconciliation calls below (plus any additional row IDs beyond row 28 if present in the CSVs—list them explicitly by real `shipment_id` and `rider_id`):
>
> My Reconciliation Decisions:
> 1. Duplicate Collection Rows (`SF3005` under `R1` for `2100` UPI; `SF3009` under `R5` for `299` CASH): Deduplicate exact duplicate collection entries for the same `(rider_id, shipment_id, amount, mode)` so each collection is counted only once.
> 2. Zero-Expected / Prepaid Shipments (`SF3100` under `R2` with `expected_amount = 0` in `p2_expected_cod.csv` and absent from `p2_collections.csv`): Treat `expected_amount = 0` as a Prepaid order requiring Rs 0 COD collection; do not flag as missing or overdue.
> 3. Negative Collection Amount (`SF3007` under `R4` with `amount = -200` UPI in `p2_collections.csv`, while assigned rider `R3` collected `799` UPI): Treat negative amounts (`< 0`) as invalid/erroneous entries—exclude `-200` from `R4`'s valid collected total and flag `SF3007` under `R4` as `Invalid negative collection amount (-200)`.
> 4. Cross-Rider Collection & Amount Mismatch (`SF3022` assigned to `R3` for `299` in `p2_expected_cod.csv`, but collected by `R1` for `1,250` CASH in `p2_collections.csv`): Attribute the physical `1,250` collected to `R1`'s total collected, and flag `SF3022` as a mismatch under BOTH `R3` (`Missing collection — collected by wrong rider R1`) and `R1` (`Wrong rider & amount mismatch: assigned to R3 for Rs 299, collected Rs 1,250`).
> 5. Short / Partial Collection (`SF3003` assigned to `R4` for `499`, collected by `R4` as `399` CASH): Credit `399` to `R4`'s collected total (resulting in a `-100` shortfall) and flag `SF3003` under `R4` as `Short collection (Expected Rs 499, Collected Rs 399)`.
> 6. Uncollected Shipments (`SF3023` assigned to `R4` for `299`; `SF3024` assigned to `R5` for `299`, both absent from `p2_collections.csv`): Count as Rs 0 collected under their assigned riders and flag as `Uncollected / Missing from collections`.
> 7. Unlisted Shipment ID (`SF3999` collected by `R3` for `650` CASH, absent from `p2_expected_cod.csv`): Include `650` in `R3`'s total collected and flag `SF3999` under `R3` as `Unlisted shipment ID (not in expected COD)`.
> 8. Number Formatting & Modes: Strip commas from numeric strings (e.g., `"1,250"` on `SF3022` -> `1250`), sum both `CASH` and `UPI` into `total_collected` (while also showing a Cash vs UPI breakdown), and load CSVs via relative paths from the repo root.
>
> After creating ONLY `ASSUMPTIONS.md`, initialize git (if not already initialized), stage ONLY `ASSUMPTIONS.md` (no code files yet), and commit it with message: "Commit 1: Declare reconciliation assumptions in ASSUMPTIONS.md".

## Assumptions I made
- **Duplicate collection rows deduplicated on `(rider_id, shipment_id, amount, mode)`:** `SF3005` (`R1`, `2100`, `UPI`) and `SF3009` (`R5`, `299`, `CASH`) each appear twice in `p2_collections.csv`; only one entry per unique tuple is counted.
- **Zero-expected Prepaid shipment treated as Rs 0 COD required:** `SF3100` (`R2`, `expected_amount = 0` in `p2_expected_cod.csv`, absent from `p2_collections.csv`) is reconciled with Rs 0 difference and not flagged as missing.
- **Negative collection entry rejected from valid totals and flagged:** `SF3007` (`R4`, `-200`, `UPI`) is excluded from `R4`'s valid collected total and flagged under `R4`, while assigned rider `R3` validly collected `799` (`UPI`).
- **Cross-rider collection & amount mismatch flagged under both riders:** `SF3022` (assigned to `R3` for `299`, collected by `R1` for `1,250` `CASH`) credits `1,250` to `R1`'s physical collected total and flags `SF3022` under both `R3` (missing collection — collected by wrong rider `R1`) and `R1` (wrong rider & amount mismatch).
- **Short collection credited at actual collected amount and flagged:** `SF3003` (`R4`: expected `499`, collected `399` `CASH`) credits `399` to `R4` (`-100` shortfall) and is flagged under `R4`.
- **Uncollected shipments counted as Rs 0 collected and flagged:** `SF3023` (`R4`, `299`) and `SF3024` (`R5`, `299`) are absent from `p2_collections.csv` and flagged under `R4` and `R5` respectively.
- **Unlisted shipment ID credited to collecting rider and flagged:** `SF3999` (`R3`, `650`, `CASH`) is absent from `p2_expected_cod.csv`, credited to `R3`'s collected total, and flagged under `R3`.
- **Numeric parsing, payment modes, and relative paths:** Commas and currency symbols are stripped before parsing, both `CASH` and `UPI` are summed into `total_collected` with a Cash vs. UPI breakdown, and CSVs are loaded relative to `app.py`.

## One thing the AI got wrong and how I caught it
When reviewing the initial setup and reconciliation logic against the raw CSV rows, I caught two issues:
1. Ensuring `ASSUMPTIONS.md` was isolated as Commit #1 with zero application code files before generating `app.py`, as required by the declare-first rule.
2. Ensuring cross-rider shipment `SF3022` (assigned to `R3` for `299`, collected by `R1` for `1,250`) was flagged under **both** `R3` (`Missing collection — collected by wrong rider R1`) and `R1` (`Wrong rider & amount mismatch`) rather than under only one rider, and generalizing the reconciliation engine so all rules work dynamically for any rider or shipment ID rather than hardcoded IDs.

## One bug I hit and how I fixed it
1. **Number & timestamp parsing bug:** `p2_collections.csv` contained comma-formatted numbers such as `"1,250"` on `SF3022` (and spreadsheet viewers displayed `collected_at` timestamps as `########`), which would fail naive `float()` parsing or single-format timestamp parsing. I fixed this by stripping commas and currency symbols (`Rs`, `₹`) in `parse_amount()` and supporting multiple timestamp formats (plus ISO-8601) in `parse_timestamp()`.
2. **Git history reset:** An initial `README.md` commit on GitHub conflicted with the requirement that Commit #1 contain strictly `ASSUMPTIONS.md` alone, so the repository history was reset so `ASSUMPTIONS.md` is the sole file in Commit #1.

## What I would do with more time
- Add browser-based CSV file upload and schema validation so finance can upload daily exports directly.
- Add configurable shift/cutoff date filtering using `collected_at`.
- Add separate Cash vs. UPI settlement reconciliation sheets for bank deposit vs. payment-gateway matching.
- Add `pytest` unit tests covering every edge-case row (`SF3003`, `SF3005`, `SF3007`, `SF3009`, `SF3022`, `SF3023`, `SF3024`, `SF3100`, `SF3999`) plus synthetic scale tests (10,000+ rows).
- Add CSV and PDF export buttons for finance sign-off.
