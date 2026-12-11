import csv
import os
import re
from collections import defaultdict
from datetime import datetime
from flask import Flask, render_template_string

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXPECTED_CSV = os.path.join(BASE_DIR, "p2_expected_cod.csv")
COLLECTIONS_CSV = os.path.join(BASE_DIR, "p2_collections.csv")

TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
)


def natural_sort_key(value: str) -> list[tuple[int, int | str]]:
    """Return a sort key that orders numeric suffixes naturally (e.g., R2 before R10)."""
    parts = re.findall(r"\d+|\D+", value.strip().upper())
    return [(0, int(p)) if p.isdigit() else (1, p) for p in parts]


def parse_amount(raw: str) -> tuple[float | None, str | None]:
    """Strip whitespace, currency symbols (Rs, ₹), and commas; return (float, error)."""
    if raw is None:
        return None, "Empty amount"
    cleaned = raw.strip()
    if not cleaned:
        return None, "Empty amount"
    cleaned = re.sub(r"(?i)\b(?:rs\.?|inr)\b|₹", "", cleaned)
    cleaned = cleaned.replace(",", "").strip()
    try:
        return float(cleaned), None
    except ValueError:
        return None, f"Malformed amount ({raw.strip()})"


def parse_timestamp(raw: str) -> datetime | None:
    """Parse collected_at across common formats and ISO-8601 without crashing."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def fmt_num(value: float) -> str:
    """Format numeric value with commas, dropping .0 for whole numbers."""
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def fmt_diff(value: float) -> str:
    """Format difference with explicit + sign for positive values."""
    if abs(value) < 1e-9:
        return "0"
    prefix = "+" if value > 0 else ""
    return f"{prefix}{fmt_num(value)}"


def load_csv(path: str) -> list[dict[str, str]]:
    """Load a CSV file and strip whitespace from all keys and values."""
    rows: list[dict[str, str]] = []
    with open(path, mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cleaned = {
                (k.strip() if k is not None else ""): (v.strip() if v is not None else "")
                for k, v in row.items()
            }
            rows.append(cleaned)
    return rows


def reconcile() -> dict:
    """Run dynamic, O(N) COD reconciliation strictly following ASSUMPTIONS.md."""
    expected_rows = load_csv(EXPECTED_CSV)
    collection_rows = load_csv(COLLECTIONS_CSV)

    expected_by_shipment: dict[str, dict] = {}
    rider_expected_total: dict[str, float] = defaultdict(float)
    all_riders: set[str] = set()
    mismatches_by_rider: dict[str, list[dict]] = defaultdict(list)

    for row in expected_rows:
        shipment_id = row.get("shipment_id", "").strip().upper()
        rider_id = row.get("rider_id", "").strip().upper()
        if not shipment_id or not rider_id:
            continue
        all_riders.add(rider_id)

        expected_amount, err = parse_amount(row.get("expected_amount", ""))
        if err is not None or expected_amount is None:
            mismatches_by_rider[rider_id].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": 0.0,
                "mode": "-",
                "reason": f"Malformed expected COD amount ({row.get('expected_amount', '')})",
            })
            continue

        if shipment_id in expected_by_shipment:
            expected_by_shipment[shipment_id]["expected_amount"] += expected_amount
        else:
            expected_by_shipment[shipment_id] = {
                "shipment_id": shipment_id,
                "rider_id": rider_id,
                "expected_amount": expected_amount,
            }
        rider_expected_total[rider_id] += expected_amount

    # O(N) deduplication on (rider_id, shipment_id, amount, mode)
    seen_keys: set[tuple[str, str, float, str]] = set()
    deduped_collections: list[dict] = []
    duplicate_audit: list[dict] = []
    parsed_timestamps: list[tuple[datetime, str]] = []

    for row in collection_rows:
        rider_id = row.get("rider_id", "").strip().upper()
        shipment_id = row.get("shipment_id", "").strip().upper()
        mode = row.get("mode", "").strip().upper() or "-"
        collected_at = row.get("collected_at", "").strip()

        if not rider_id or not shipment_id:
            continue

        all_riders.add(rider_id)
        dt = parse_timestamp(collected_at)
        if dt is not None:
            parsed_timestamps.append((dt, collected_at))

        amount, err = parse_amount(row.get("amount", ""))
        if err is not None or amount is None:
            mismatches_by_rider[rider_id].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": 0.0,
                "mode": mode,
                "reason": f"Invalid non-numeric collection amount ({row.get('amount', '')})",
            })
            continue

        dedup_key = (rider_id, shipment_id, amount, mode)
        if dedup_key in seen_keys:
            duplicate_audit.append({
                "rider_id": rider_id,
                "shipment_id": shipment_id,
                "amount": amount,
                "mode": mode,
                "collected_at": collected_at,
            })
            continue

        seen_keys.add(dedup_key)
        deduped_collections.append({
            "rider_id": rider_id,
            "shipment_id": shipment_id,
            "amount": amount,
            "mode": mode,
            "collected_at": collected_at,
        })

    rider_valid_total: dict[str, float] = defaultdict(float)
    rider_cash_total: dict[str, float] = defaultdict(float)
    rider_upi_total: dict[str, float] = defaultdict(float)

    # Group valid (> 0) collections by shipment and by (rider_id, shipment_id)
    # so multiple distinct payments (e.g. split Cash + UPI) are summed cleanly.
    valid_by_shipment: dict[str, list[dict]] = defaultdict(list)
    valid_by_rider_shipment: dict[tuple[str, str], list[dict]] = defaultdict(list)

    for col in deduped_collections:
        rider_id = col["rider_id"]
        shipment_id = col["shipment_id"]
        amount = col["amount"]
        mode = col["mode"]

        if amount <= 0:
            mismatches_by_rider[rider_id].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": amount,
                "mode": mode,
                "reason": f"Invalid negative/zero collection amount ({fmt_num(amount)})",
            })
            continue

        rider_valid_total[rider_id] += amount
        if mode == "CASH":
            rider_cash_total[rider_id] += amount
        elif mode == "UPI":
            rider_upi_total[rider_id] += amount

        valid_by_shipment[shipment_id].append(col)
        valid_by_rider_shipment[(rider_id, shipment_id)].append(col)

    prepaid_audit: list[dict] = []

    # Evaluate every expected shipment
    for shipment_id, exp in expected_by_shipment.items():
        assigned_rider = exp["rider_id"]
        expected_amount = exp["expected_amount"]
        assigned_cols = valid_by_rider_shipment.get((assigned_rider, shipment_id), [])
        all_cols_for_shipment = valid_by_shipment.get(shipment_id, [])

        if abs(expected_amount) < 1e-9:
            if not all_cols_for_shipment:
                prepaid_audit.append(exp)
            elif assigned_cols:
                collected_sum = sum(c["amount"] for c in assigned_cols)
                modes_str = ", ".join(dict.fromkeys(c["mode"] for c in assigned_cols))
                mismatches_by_rider[assigned_rider].append({
                    "shipment_id": shipment_id,
                    "expected": 0.0,
                    "collected": collected_sum,
                    "mode": modes_str,
                    "reason": (
                        f"Unexpected COD collection on Prepaid order "
                        f"(Expected Rs 0, Collected Rs {fmt_num(collected_sum)})"
                    ),
                })
            continue

        if assigned_cols:
            collected_sum = sum(c["amount"] for c in assigned_cols)
            modes_str = ", ".join(dict.fromkeys(c["mode"] for c in assigned_cols))
            variance = collected_sum - expected_amount
            if abs(variance) > 1e-9:
                if variance < 0:
                    reason = (
                        f"Short collection (Expected Rs {fmt_num(expected_amount)}, "
                        f"Collected Rs {fmt_num(collected_sum)}, Variance {fmt_diff(variance)})"
                    )
                else:
                    reason = (
                        f"Over collection (Expected Rs {fmt_num(expected_amount)}, "
                        f"Collected Rs {fmt_num(collected_sum)}, Variance {fmt_diff(variance)})"
                    )
                mismatches_by_rider[assigned_rider].append({
                    "shipment_id": shipment_id,
                    "expected": expected_amount,
                    "collected": collected_sum,
                    "mode": modes_str,
                    "reason": reason,
                })
        else:
            other_cols = [c for c in all_cols_for_shipment if c["rider_id"] != assigned_rider]
            if other_cols:
                wrong_riders = ", ".join(
                    sorted(dict.fromkeys(c["rider_id"] for c in other_cols), key=natural_sort_key)
                )
                reason = f"Missing collection — collected by wrong rider {wrong_riders}"
            else:
                reason = "Uncollected / Missing from collections"
            mismatches_by_rider[assigned_rider].append({
                "shipment_id": shipment_id,
                "expected": expected_amount,
                "collected": 0.0,
                "mode": "-",
                "reason": reason,
            })

    # Evaluate grouped valid collections for unlisted shipments or cross-rider collections
    for (col_rider, shipment_id), cols in valid_by_rider_shipment.items():
        collected_sum = sum(c["amount"] for c in cols)
        modes_str = ", ".join(dict.fromkeys(c["mode"] for c in cols))

        if shipment_id not in expected_by_shipment:
            mismatches_by_rider[col_rider].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": collected_sum,
                "mode": modes_str,
                "reason": "Unlisted shipment ID (not in expected COD)",
            })
        else:
            exp = expected_by_shipment[shipment_id]
            if exp["rider_id"] != col_rider:
                mismatches_by_rider[col_rider].append({
                    "shipment_id": shipment_id,
                    "expected": 0.0,
                    "collected": collected_sum,
                    "mode": modes_str,
                    "reason": (
                        f"Wrong rider & amount mismatch: assigned to {exp['rider_id']} "
                        f"for Rs {fmt_num(exp['expected_amount'])}, collected Rs {fmt_num(collected_sum)}"
                    ),
                })

    sorted_riders = sorted(all_riders, key=natural_sort_key)
    rider_summaries: list[dict] = []
    grand_expected = 0.0
    grand_collected = 0.0
    grand_cash = 0.0
    grand_upi = 0.0
    grand_mismatches = 0

    for rider_id in sorted_riders:
        exp_total = rider_expected_total[rider_id]
        col_total = rider_valid_total[rider_id]
        cash_total = rider_cash_total[rider_id]
        upi_total = rider_upi_total[rider_id]
        diff = col_total - exp_total
        rider_mismatches = sorted(
            mismatches_by_rider[rider_id],
            key=lambda x: natural_sort_key(x["shipment_id"]),
        )

        if abs(diff) < 1e-9:
            diff_class = "diff-zero"
        elif diff < 0:
            diff_class = "diff-short"
        else:
            diff_class = "diff-excess"

        rider_summaries.append({
            "rider_id": rider_id,
            "expected": exp_total,
            "collected": col_total,
            "cash": cash_total,
            "upi": upi_total,
            "diff": diff,
            "diff_class": diff_class,
            "mismatch_count": len(rider_mismatches),
            "mismatches": rider_mismatches,
        })

        grand_expected += exp_total
        grand_collected += col_total
        grand_cash += cash_total
        grand_upi += upi_total
        grand_mismatches += len(rider_mismatches)

    grand_diff = grand_collected - grand_expected
    if abs(grand_diff) < 1e-9:
        grand_diff_class = "diff-zero"
    elif grand_diff < 0:
        grand_diff_class = "diff-short"
    else:
        grand_diff_class = "diff-excess"

    timestamp_min = min(parsed_timestamps, key=lambda x: x[0])[1] if parsed_timestamps else "N/A"
    timestamp_max = max(parsed_timestamps, key=lambda x: x[0])[1] if parsed_timestamps else "N/A"

    return {
        "riders": rider_summaries,
        "totals": {
            "expected": grand_expected,
            "collected": grand_collected,
            "cash": grand_cash,
            "upi": grand_upi,
            "diff": grand_diff,
            "diff_class": grand_diff_class,
            "mismatch_count": grand_mismatches,
        },
        "duplicate_audit": duplicate_audit,
        "prepaid_audit": sorted(prepaid_audit, key=lambda x: natural_sort_key(x["shipment_id"])),
        "timestamp_min": timestamp_min,
        "timestamp_max": timestamp_max,
    }


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Rider COD Cash Reconciliation</title>
  <style>
    :root {
      --bg: #f8fafc;
      --card: #ffffff;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #64748b;
      --green-bg: #dcfce7;
      --green-text: #166534;
      --red-bg: #fee2e2;
      --red-text: #991b1b;
      --blue-bg: #dbeafe;
      --blue-text: #1e40af;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 24px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    .container { max-width: 1100px; margin: 0 auto; }
    h1 { margin: 0 0 4px 0; font-size: 1.65rem; }
    .subtitle { margin: 0 0 20px 0; color: var(--muted); font-size: 0.95rem; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 20px;
      margin-bottom: 20px;
      box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
    }
    h2 { margin: 0 0 14px 0; font-size: 1.15rem; }
    .filter-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      align-items: center;
      margin-bottom: 16px;
    }
    .filter-bar label {
      font-size: 0.88rem;
      font-weight: 600;
      color: #334155;
    }
    .filter-bar select,
    .filter-bar input {
      padding: 7px 10px;
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      font-size: 0.9rem;
      background: #fff;
    }
    .filter-bar input { min-width: 240px; flex: 1; max-width: 360px; }
    .filter-bar button {
      padding: 7px 12px;
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      background: #f1f5f9;
      cursor: pointer;
      font-size: 0.86rem;
    }
    .filter-bar button:hover { background: #e2e8f0; }
    table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
    th, td {
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      text-align: left;
      vertical-align: top;
    }
    th { background: #f1f5f9; font-weight: 600; color: #334155; }
    th.num, td.num { text-align: right; font-variant-numeric: tabular-nums; }
    tr.totals-row td {
      font-weight: 700;
      background: #f8fafc;
      border-top: 2px solid #cbd5e1;
      border-bottom: none;
    }
    .sub-breakdown {
      display: block;
      font-size: 0.78rem;
      color: var(--muted);
      font-weight: 400;
      margin-top: 2px;
    }
    .badge {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 600;
      font-size: 0.85rem;
    }
    .diff-zero { background: var(--green-bg); color: var(--green-text); }
    .diff-short { background: var(--red-bg); color: var(--red-text); }
    .diff-excess { background: var(--blue-bg); color: var(--blue-text); }
    .rider-section { margin-bottom: 18px; }
    .rider-section:last-child { margin-bottom: 0; }
    .rider-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 8px 12px;
      background: #f1f5f9;
      border: 1px solid var(--border);
      border-radius: 6px;
      font-weight: 600;
      margin-bottom: 8px;
    }
    .no-mismatch { color: var(--green-text); font-size: 0.9rem; padding: 6px 12px; }
    .audit-footer { font-size: 0.88rem; color: #334155; }
    .audit-footer ul { margin: 8px 0 0 0; padding-left: 20px; }
    .audit-footer li { margin-bottom: 4px; }
    code { background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 0.86em; }
    .hidden { display: none !important; }
    .filter-bar button.primary {
      background: #1e293b;
      color: #ffffff;
      border-color: #1e293b;
      font-weight: 600;
    }
    .filter-bar button.primary:hover { background: #334155; }
    .filter-banner {
      padding: 9px 12px;
      margin-bottom: 16px;
      border-radius: 6px;
      background: #f1f5f9;
      border: 1px solid var(--border);
      font-size: 0.88rem;
      color: #334155;
      font-weight: 500;
    }
    .filter-banner.empty {
      background: var(--red-bg);
      color: var(--red-text);
      border-color: #fecaca;
    }
    tr.mismatch-row.match-highlight td { background: #fef9c3; }
    .no-results-msg {
      padding: 14px;
      text-align: center;
      color: var(--red-text);
      background: var(--red-bg);
      border-radius: 6px;
      font-weight: 500;
    }
  </style>
</head>
<body>
  <div class="container">
    <h1>Rider COD Cash Reconciliation</h1>
    <p class="subtitle">End-of-day comparison of expected COD vs. valid collections per rider</p>

    <div class="card">
      <div class="filter-bar">
        <label for="riderFilter">Rider:</label>
        <select id="riderFilter">
          <option value="ALL">All Riders ({{ report.riders|length }})</option>
          {% for r in report.riders %}
          <option value="{{ r.rider_id }}">{{ r.rider_id }}</option>
          {% endfor %}
        </select>

        <label for="searchInput">Search:</label>
        <input id="searchInput" type="text" placeholder="Filter by shipment ID or reason (e.g. SF3022, wrong rider)...">
        <button type="button" id="searchBtn" class="primary">Search</button>
        <button type="button" id="resetFilters">Reset</button>
      </div>

      <div id="filterBanner" class="filter-banner">
        Showing all {{ report.riders|length }} riders and {{ report.totals.mismatch_count }} non-matching shipment records
      </div>

      <h2>Per-Rider Reconciliation Summary</h2>
      <table id="summaryTable">
        <thead>
          <tr>
            <th>Rider ID</th>
            <th class="num">Total Expected COD (Rs)</th>
            <th class="num">Total Valid Collected (Rs)</th>
            <th class="num">Difference (Rs)</th>
            <th class="num">Mismatched Shipments</th>
          </tr>
        </thead>
        <tbody>
          {% for r in report.riders %}
          <tr class="summary-row" data-rider="{{ r.rider_id }}">
            <td><strong>{{ r.rider_id }}</strong></td>
            <td class="num">{{ fmt_num(r.expected) }}</td>
            <td class="num">
              <strong>{{ fmt_num(r.collected) }}</strong>
              <span class="sub-breakdown">Cash: Rs {{ fmt_num(r.cash) }} | UPI: Rs {{ fmt_num(r.upi) }}</span>
            </td>
            <td class="num">
              <span class="badge {{ r.diff_class }}">{{ fmt_diff(r.diff) }}</span>
            </td>
            <td class="num">{{ r.mismatch_count }}</td>
          </tr>
          {% endfor %}
          <tr class="totals-row">
            <td>Total</td>
            <td class="num">{{ fmt_num(report.totals.expected) }}</td>
            <td class="num">
              {{ fmt_num(report.totals.collected) }}
              <span class="sub-breakdown">Cash: Rs {{ fmt_num(report.totals.cash) }} | UPI: Rs {{ fmt_num(report.totals.upi) }}</span>
            </td>
            <td class="num">
              <span class="badge {{ report.totals.diff_class }}">{{ fmt_diff(report.totals.diff) }}</span>
            </td>
            <td class="num">{{ report.totals.mismatch_count }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <h2>Non-Matching Shipments Breakdown (Per Rider)</h2>
      <div id="noResultsMsg" class="no-results-msg hidden">No matching shipments or riders found</div>
      {% for r in report.riders %}
      <div class="rider-section" data-rider="{{ r.rider_id }}">
        <div class="rider-header">
          <span>Rider {{ r.rider_id }}</span>
          <span>{{ r.mismatch_count }} {{ "mismatch" if r.mismatch_count == 1 else "mismatches" }}</span>
        </div>
        {% if r.mismatches %}
        <table>
          <thead>
            <tr>
              <th>Shipment ID</th>
              <th class="num">Expected (Rs)</th>
              <th class="num">Collected (Rs)</th>
              <th>Mode</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {% for m in r.mismatches %}
            <tr class="mismatch-row" data-search="{{ (r.rider_id ~ ' ' ~ m.shipment_id ~ ' ' ~ m.mode ~ ' ' ~ m.reason)|lower }}">
              <td><code>{{ m.shipment_id }}</code></td>
              <td class="num">{{ fmt_num(m.expected) }}</td>
              <td class="num">{{ fmt_num(m.collected) }}</td>
              <td>{{ m.mode }}</td>
              <td>{{ m.reason }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% else %}
        <div class="no-mismatch">All shipments reconciled with zero discrepancies.</div>
        {% endif %}
      </div>
      {% endfor %}
    </div>

    <div class="card audit-footer">
      <h2>Audit Note</h2>
      <ul>
        <li>
          <strong>Deduplicated Collection Rows:</strong>
          {% if report.duplicate_audit %}
            {% for d in report.duplicate_audit %}
              <code>{{ d.shipment_id }}</code> under <code>{{ d.rider_id }}</code> (Rs {{ fmt_num(d.amount) }} {{ d.mode }}, {{ d.collected_at }}){% if not loop.last %}; {% endif %}
            {% endfor %}
          {% else %}
            None
          {% endif %}
        </li>
        <li>
          <strong>Prepaid / Zero-Expected Shipments Excluded from Discrepancies:</strong>
          {% if report.prepaid_audit %}
            {% for p in report.prepaid_audit %}
              <code>{{ p.shipment_id }}</code> under <code>{{ p.rider_id }}</code> (expected Rs 0){% if not loop.last %}; {% endif %}
            {% endfor %}
          {% else %}
            None
          {% endif %}
        </li>
        <li>
          <strong>Collection Timestamp Range:</strong>
          <code>{{ report.timestamp_min }}</code> to <code>{{ report.timestamp_max }}</code>
        </li>
      </ul>
    </div>
  </div>

  <script>
    (function () {
      const riderFilter = document.getElementById("riderFilter");
      const searchInput = document.getElementById("searchInput");
      const searchBtn = document.getElementById("searchBtn");
      const resetBtn = document.getElementById("resetFilters");
      const filterBanner = document.getElementById("filterBanner");
      const noResultsMsg = document.getElementById("noResultsMsg");

      const allSummaryRows = Array.from(document.querySelectorAll(".summary-row"));
      const allSections = Array.from(document.querySelectorAll(".rider-section"));
      const allMismatchRows = Array.from(document.querySelectorAll(".mismatch-row"));
      const totalRiders = allSummaryRows.length;
      const totalShipments = allMismatchRows.length;

      function applyFilters() {
        const selectedRider = riderFilter.value;
        const rawQuery = searchInput.value.trim();
        const query = rawQuery.toLowerCase();
        const isFiltered = selectedRider !== "ALL" || query.length > 0;

        let visibleRiders = 0;
        let visibleShipments = 0;

        allSections.forEach((section) => {
          const matchRider = selectedRider === "ALL" || section.dataset.rider === selectedRider;
          const rows = Array.from(section.querySelectorAll(".mismatch-row"));

          if (!matchRider) {
            section.classList.add("hidden");
            rows.forEach((r) => r.classList.remove("match-highlight"));
            return;
          }

          if (!query) {
            section.classList.remove("hidden");
            rows.forEach((r) => {
              r.classList.remove("hidden", "match-highlight");
            });
            visibleRiders++;
            visibleShipments += rows.length;
            return;
          }

          let sectionMatches = 0;
          rows.forEach((r) => {
            const matchesText = r.dataset.search.includes(query);
            r.classList.toggle("hidden", !matchesText);
            r.classList.toggle("match-highlight", matchesText);
            if (matchesText) sectionMatches++;
          });
          section.classList.toggle("hidden", sectionMatches === 0);
          if (sectionMatches > 0) {
            visibleRiders++;
            visibleShipments += sectionMatches;
          }
        });

        allSummaryRows.forEach((row) => {
          const rider = row.dataset.rider;
          const matchRider = selectedRider === "ALL" || rider === selectedRider;
          if (!query) {
            row.classList.toggle("hidden", !matchRider);
          } else {
            const sec = allSections.find((s) => s.dataset.rider === rider);
            const secVisible = sec && !sec.classList.contains("hidden");
            row.classList.toggle("hidden", !(matchRider && secVisible));
          }
        });

        if (!isFiltered) {
          filterBanner.classList.remove("empty");
          noResultsMsg.classList.add("hidden");
          filterBanner.textContent =
            "Showing all " + totalRiders + " riders and " + totalShipments + " non-matching shipment records";
        } else if (visibleShipments === 0 && (query || visibleRiders === 0)) {
          filterBanner.classList.add("empty");
          noResultsMsg.classList.remove("hidden");
          filterBanner.textContent = "No matching shipments or riders found";
        } else {
          filterBanner.classList.remove("empty");
          noResultsMsg.classList.add("hidden");
          const parts = [];
          if (selectedRider !== "ALL") parts.push("Rider: " + selectedRider);
          if (rawQuery) parts.push('Query: "' + rawQuery + '"');
          const context = parts.length ? " (" + parts.join(", ") + ")" : "";
          filterBanner.textContent =
            "Search results: Showing " +
            visibleRiders +
            " rider(s) and " +
            visibleShipments +
            " matching shipment(s)" +
            context;
        }
      }

      riderFilter.addEventListener("change", applyFilters);
      searchInput.addEventListener("input", applyFilters);
      searchInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          applyFilters();
        }
      });
      searchBtn.addEventListener("click", applyFilters);
      resetBtn.addEventListener("click", () => {
        riderFilter.value = "ALL";
        searchInput.value = "";
        applyFilters();
      });

      applyFilters();
    })();
  </script>
</body>
</html>
"""


@app.route("/")
def index():
    report = reconcile()
    return render_template_string(
        HTML_TEMPLATE,
        report=report,
        fmt_num=fmt_num,
        fmt_diff=fmt_diff,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
