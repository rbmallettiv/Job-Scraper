"""External data signals — DoD contract awards from USAspending.gov.

USAspending.gov is the federal government's official spending transparency
portal. No API key required. We cache results in the dod_contracts table so
the dashboard is responsive — the user refreshes on demand or via the
"Refresh all" button on the /intel page.
"""
import json
from datetime import date, timedelta

import requests

from .database import get_conn

USASPENDING_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"


def fetch_dod_contracts(company_name: str, months_back: int = 18,
                        limit: int = 5) -> dict:
    """Fetch top DoD contract awards for a company. Returns dict with
    total_amount (float), num_awards (int), top_awards (list).

    Raises on network / API errors so the caller can decide whether to swallow.
    """
    today = date.today()
    start_date = (today - timedelta(days=months_back * 30)).isoformat()
    end_date = today.isoformat()

    body = {
        "filters": {
            "recipient_search_text": [company_name],
            "agencies": [
                {"type": "awarding", "tier": "toptier",
                 "name": "Department of Defense"}
            ],
            "time_period": [{"start_date": start_date, "end_date": end_date}],
            "award_type_codes": ["A", "B", "C", "D"],  # DoD contract types
        },
        "fields": [
            "Award ID", "Recipient Name", "Award Amount", "Description",
            "Period of Performance Start Date",
            "Period of Performance Current End Date",
            "Awarding Agency",
        ],
        "limit": limit,
        "page": 1,
        "sort": "Award Amount",
        "order": "desc",
    }

    r = requests.post(USASPENDING_URL, json=body, timeout=20)
    r.raise_for_status()
    data = r.json()
    results = data.get("results", []) or []

    total = sum((row.get("Award Amount") or 0) for row in results)
    top = [
        {
            "id": row.get("Award ID") or "",
            "amount": row.get("Award Amount") or 0,
            "description": (row.get("Description") or "")[:240],
            "agency": row.get("Awarding Agency") or "",
            "start": row.get("Period of Performance Start Date") or "",
            "end": row.get("Period of Performance Current End Date") or "",
        }
        for row in results
    ]

    return {
        "total_amount": float(total),
        "num_awards": len(results),
        "top_awards": top,
    }


def refresh_company_contracts(company_name: str) -> dict:
    """Fetch + cache DoD contracts for one company. Returns the intel dict."""
    intel = fetch_dod_contracts(company_name)
    with get_conn() as c:
        c.execute("""
            INSERT INTO dod_contracts
              (company_name, total_amount, num_awards, top_awards_json, fetched_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(company_name) DO UPDATE SET
                total_amount = excluded.total_amount,
                num_awards = excluded.num_awards,
                top_awards_json = excluded.top_awards_json,
                fetched_at = CURRENT_TIMESTAMP
        """, (company_name, intel["total_amount"], intel["num_awards"],
              json.dumps(intel["top_awards"])))
    return intel


def get_cached_intel(company_name: str) -> dict | None:
    """Return cached DoD intel for a company, or None if never fetched."""
    with get_conn() as c:
        row = c.execute(
            "SELECT * FROM dod_contracts WHERE company_name = ?",
            (company_name,)
        ).fetchone()
    if not row:
        return None
    return {
        "company_name": row["company_name"],
        "total_amount": row["total_amount"],
        "num_awards": row["num_awards"],
        "top_awards": json.loads(row["top_awards_json"] or "[]"),
        "fetched_at": row["fetched_at"],
    }


def format_money(amount: float) -> str:
    """Pretty-print a USD amount: 1234567.89 -> $1.2M, 1234567890 -> $1.2B."""
    if amount >= 1_000_000_000:
        return f"${amount / 1_000_000_000:.1f}B"
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.1f}M"
    if amount >= 1_000:
        return f"${amount / 1_000:.0f}K"
    return f"${amount:.0f}"
