# Analytics golden fixtures

Each `*.json` file is a small ledger plus the exact numbers it must produce. The backend
(`backend/tests/analytics/test_golden_fixtures.py`) loads every file through the real API and
compares. The mobile app (Task 9) runs the same files against its local SQLite queries, so the
server and the phone cannot drift apart.

Format:

```jsonc
{
  "description": "what this fixture proves",
  "accounts": [{"key": "bank", "type": "BANK", "opening_balance_paise": 0, "opening_balance_on": null}],
  "categories": [{"key": "food", "name": "Food", "kind": "EXPENSE"}],
  "transactions": [
    {"type": "EXPENSE", "amount_paise": 45000, "occurred_on": "2026-08-01",
     "category": "food", "payment_method": "UPI", "from": "bank"}
    // optional: "to", "status" ("POSTED" | "PENDING_APPROVAL" | "SKIPPED"), "deleted": true
  ],
  "expected": {
    "2026-08": {
      "summary": {"income_paise": 0, "...": "every SummaryOut field"},
      "categories": [{"category": "food", "amount_paise": 45000, "count": 1, "share_bps": 10000}],
      "payment_methods": [{"payment_method": "UPI", "amount_paise": 45000, "count": 1, "share_bps": 10000}],
      "cash": {"withdrawals_paise": 0, "spending_paise": 0, "remaining_paise": 0},
      "credit_cards": {"spending_paise": 0, "bill_payments_paise": 0, "outstanding_paise": 0},
      "accounts": [{"account": "bank", "amount_paise": 45000, "count": 1, "share_bps": 10000}]
    }
  }
}
```

Rules every implementation must follow (see `backend/app/modules/analytics/definitions.py`):

- Count only `POSTED`, non-deleted rows, grouped by the local date `occurred_on`.
- Expenses are net of refunds; a refund counts in the month it happens.
- Transfers are never income or spending.
- Ratios are integer basis points, rounded half away from zero; `null` when undefined.
- Lists are sorted by amount (descending), then name.
