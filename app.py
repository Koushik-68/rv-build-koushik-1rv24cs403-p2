import csv
import os
from collections import defaultdict
from flask import Flask, render_template_string

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXPECTED_CSV = os.path.join(BASE_DIR, "p2_expected_cod.csv")
COLLECTIONS_CSV = os.path.join(BASE_DIR, "p2_collections.csv")


def parse_amount(raw: str) -> float:
    """Strip whitespace and commas from numeric strings and convert to float."""
    cleaned = raw.strip().replace(",", "")
    return float(cleaned)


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
            cleaned = {k.strip(): (v.strip() if v is not None else "") for k, v in row.items()}
            rows.append(cleaned)
    return rows


def reconcile() -> dict:
    """Run full COD reconciliation strictly following ASSUMPTIONS.md."""
    expected_rows = load_csv(EXPECTED_CSV)
    collection_rows = load_csv(COLLECTIONS_CSV)

    expected_by_shipment: dict[str, dict] = {}
    rider_expected_total: dict[str, float] = defaultdict(float)
    all_riders: set[str] = set()

    for row in expected_rows:
        shipment_id = row["shipment_id"]
        rider_id = row["rider_id"]
        expected_amount = parse_amount(row["expected_amount"])
        expected_by_shipment[shipment_id] = {
            "shipment_id": shipment_id,
            "rider_id": rider_id,
            "expected_amount": expected_amount,
        }
        rider_expected_total[rider_id] += expected_amount
        all_riders.add(rider_id)

    # Deduplicate exact duplicate collection entries on (rider_id, shipment_id, amount, mode)
    seen_keys: set[tuple[str, str, float, str]] = set()
    deduped_collections: list[dict] = []
    duplicate_audit: list[dict] = []
    timestamps: list[str] = []

    for row in collection_rows:
        rider_id = row["rider_id"]
        shipment_id = row["shipment_id"]
        amount = parse_amount(row["amount"])
        mode = row["mode"].upper()
        collected_at = row.get("collected_at", "")
        if collected_at:
            timestamps.append(collected_at)

        all_riders.add(rider_id)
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
    mismatches_by_rider: dict[str, list[dict]] = defaultdict(list)

    valid_collections_by_shipment: dict[str, list[dict]] = defaultdict(list)
    valid_by_rider_shipment: dict[tuple[str, str], list[dict]] = defaultdict(list)

    for col in deduped_collections:
        rider_id = col["rider_id"]
        shipment_id = col["shipment_id"]
        amount = col["amount"]
        mode = col["mode"]

        if amount < 0:
            # Reject negative collection amount; exclude from valid collected total
            mismatches_by_rider[rider_id].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": amount,
                "mode": mode,
                "reason": f"Invalid negative collection amount ({fmt_num(amount)})",
            })
            continue

        rider_valid_total[rider_id] += amount
        if mode == "CASH":
            rider_cash_total[rider_id] += amount
        elif mode == "UPI":
            rider_upi_total[rider_id] += amount

        valid_collections_by_shipment[shipment_id].append(col)
        valid_by_rider_shipment[(rider_id, shipment_id)].append(col)

    prepaid_audit: list[dict] = []

    # Check every expected shipment
    for shipment_id, exp in expected_by_shipment.items():
        assigned_rider = exp["rider_id"]
        expected_amount = exp["expected_amount"]
        assigned_cols = valid_by_rider_shipment.get((assigned_rider, shipment_id), [])

        if expected_amount == 0 and not assigned_cols:
            prepaid_audit.append(exp)
            continue

        if assigned_cols:
            collected_sum = sum(c["amount"] for c in assigned_cols)
            modes_str = ", ".join(dict.fromkeys(c["mode"] for c in assigned_cols))
            if abs(collected_sum - expected_amount) > 1e-9:
                if collected_sum < expected_amount:
                    reason = (
                        f"Short collection (Expected Rs {fmt_num(expected_amount)}, "
                        f"Collected Rs {fmt_num(collected_sum)})"
                    )
                else:
                    reason = (
                        f"Excess collection (Expected Rs {fmt_num(expected_amount)}, "
                        f"Collected Rs {fmt_num(collected_sum)})"
                    )
                mismatches_by_rider[assigned_rider].append({
                    "shipment_id": shipment_id,
                    "expected": expected_amount,
                    "collected": collected_sum,
                    "mode": modes_str,
                    "reason": reason,
                })
        else:
            other_cols = valid_collections_by_shipment.get(shipment_id, [])
            if other_cols:
                wrong_riders = ", ".join(dict.fromkeys(c["rider_id"] for c in other_cols))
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

    # Check valid collections for unlisted shipments or wrong-rider collections
    for col in deduped_collections:
        if col["amount"] < 0:
            continue
        col_rider = col["rider_id"]
        shipment_id = col["shipment_id"]
        amount = col["amount"]
        mode = col["mode"]

        if shipment_id not in expected_by_shipment:
            mismatches_by_rider[col_rider].append({
                "shipment_id": shipment_id,
                "expected": 0.0,
                "collected": amount,
                "mode": mode,
                "reason": "Unlisted shipment ID (not in expected COD)",
            })
        else:
            exp = expected_by_shipment[shipment_id]
            if exp["rider_id"] != col_rider:
                mismatches_by_rider[col_rider].append({
                    "shipment_id": shipment_id,
                    "expected": 0.0,
                    "collected": amount,
                    "mode": mode,
                    "reason": (
                        f"Wrong rider & amount mismatch (assigned to {exp['rider_id']} "
                        f"for Rs {fmt_num(exp['expected_amount'])}, collected Rs {fmt_num(amount)})"
                    ),
                })

    sorted_riders = sorted(all_riders)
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
        rider_mismatches = sorted(mismatches_by_rider[rider_id], key=lambda x: x["shipment_id"])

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
        "prepaid_audit": prepaid_audit,
        "timestamp_min": min(timestamps) if timestamps else "N/A",
        "timestamp_max": max(timestamps) if timestamps else "N/A",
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
      --header-bg: #1e293b;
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
    .container {
      max-width: 1080px;
      margin: 0 auto;
    }
    h1 {
      margin: 0 0 4px 0;
      font-size: 1.65rem;
    }
    .subtitle {
      margin: 0 0 20px 0;
      color: var(--muted);
      font-size: 0.95rem;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 20px;
      margin-bottom: 20px;
      box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
    }
    h2 {
      margin: 0 0 14px 0;
      font-size: 1.15rem;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.92rem;
    }
    th, td {
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      text-align: left;
      vertical-align: top;
    }
    th {
      background: #f1f5f9;
      font-weight: 600;
      color: #334155;
    }
    th.num, td.num {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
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
    .rider-section {
      margin-bottom: 18px;
    }
    .rider-section:last-child {
      margin-bottom: 0;
    }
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
    .no-mismatch {
      color: var(--green-text);
      font-size: 0.9rem;
      padding: 6px 12px;
    }
    .audit-footer {
      font-size: 0.88rem;
      color: #334155;
    }
    .audit-footer ul {
      margin: 8px 0 0 0;
      padding-left: 20px;
    }
    .audit-footer li {
      margin-bottom: 4px;
    }
    code {
      background: #f1f5f9;
      padding: 1px 5px;
      border-radius: 4px;
      font-size: 0.86em;
    }
  </style>
</head>
<body>
  <div class="container">
    <h1>Rider COD Cash Reconciliation</h1>
    <p class="subtitle">End-of-day comparison of expected COD vs. valid collections per rider</p>

    <div class="card">
      <h2>Per-Rider Reconciliation Summary</h2>
      <table>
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
          <tr>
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
      {% for r in report.riders %}
      <div class="rider-section">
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
            <tr>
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
