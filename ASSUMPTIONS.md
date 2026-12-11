# Reconciliation Assumptions

This document records the explicit reconciliation rules and edge-case decisions for `p2_expected_cod.csv` (26 shipment rows) and `p2_collections.csv` (27 collection rows).

## 1. Duplicate Collection Rows
- **Affected rows:**
  - `SF3005` under `R1` for `2100` `UPI` (appears twice in `p2_collections.csv`: `2026-12-05 20:06` on lines 3 and 27)
  - `SF3009` under `R5` for `299` `CASH` (appears twice in `p2_collections.csv`: `2026-12-05 12:56` on line 15 and `2026-12-05 19:00` on line 25)
- **Decision:** Deduplicate exact duplicate collection entries on `(rider_id, shipment_id, amount, mode)` so each collection is counted only once.

## 2. Zero-Expected / Prepaid Shipments
- **Affected row:**
  - `SF3100` under `R2` with `expected_amount = 0` in `p2_expected_cod.csv` and absent from `p2_collections.csv`
- **Decision:** Treat `expected_amount = 0` as a Prepaid order requiring Rs 0 COD collection; do not flag as missing or overdue.

## 3. Negative Collection Amount
- **Affected row:**
  - `SF3007` under `R4` with `amount = -200` `UPI` in `p2_collections.csv` (while assigned rider `R3` validly collected `799` `UPI` matching `expected_amount = 799`)
- **Decision:** Treat negative amounts (`< 0`) as invalid/erroneous entries. Exclude `-200` from `R4`'s valid collected total and flag `SF3007` under `R4` as `Invalid negative collection amount (-200)`.

## 4. Cross-Rider Collection & Amount Mismatch
- **Affected row:**
  - `SF3022` assigned to `R3` with `expected_amount = 299` in `p2_expected_cod.csv`, but collected by `R1` for `1,250` `CASH` in `p2_collections.csv`
- **Decision:** Attribute the physical `1,250` collected to `R1`'s total collected, and flag `SF3022` as a mismatch under **both** riders:
  - Under `R3`: `Missing collection — collected by wrong rider R1`
  - Under `R1`: `Wrong rider & amount mismatch: assigned to R3 for Rs 299, collected Rs 1,250`

## 5. Short / Partial Collection
- **Affected row:**
  - `SF3003` assigned to `R4` with `expected_amount = 499` in `p2_expected_cod.csv`, collected by `R4` as `399` `CASH` in `p2_collections.csv`
- **Decision:** Credit `399` to `R4`'s collected total (resulting in a `-100` shortfall) and flag `SF3003` under `R4` as `Short collection (Expected Rs 499, Collected Rs 399)`.

## 6. Uncollected Shipments
- **Affected rows:**
  - `SF3023` assigned to `R4` with `expected_amount = 299` (absent from `p2_collections.csv`)
  - `SF3024` assigned to `R5` with `expected_amount = 299` (absent from `p2_collections.csv`)
- **Decision:** Count as Rs 0 collected under their assigned riders (`R4` and `R5` respectively) and flag as `Uncollected / Missing from collections`.

## 7. Unlisted Shipment ID
- **Affected row:**
  - `SF3999` collected by `R3` for `650` `CASH` in `p2_collections.csv`, absent from `p2_expected_cod.csv`
- **Decision:** Include `650` in `R3`'s total collected and flag `SF3999` under `R3` as `Unlisted shipment ID (not in expected COD)`.

## 8. Number Formatting, Payment Modes, and Data Loading
- Strip commas from numeric strings before parsing (e.g., `"1,250"` on `SF3022` -> `1250`).
- Sum both `CASH` and `UPI` into `total_collected`, while also showing a `CASH` vs `UPI` breakdown per rider.
- Load `p2_expected_cod.csv` and `p2_collections.csv` using relative paths from the repository root (no hardcoded absolute paths).
