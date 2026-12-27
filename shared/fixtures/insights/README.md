# Monthly report insight fixtures

Each `*.json` file is one month's inputs to the insight rules and the exact insights they must
produce: code, tone and wording, in order. The backend
(`backend/tests/unit/test_insight_fixtures.py`, rules in `app/modules/reports/insights.py`) and
the phone (`mobile/src/__tests__/insights.test.ts`, rules in `src/domain/insights.ts`) run every
file, so the report reads the same online and offline.

`input` uses the server's field names: `figures` and `previous` are `{income, expense_gross,
refunds, investments}` in paise, and categories are `{key, name, amount_paise}`, largest first.
The expected output was generated from the Python rules. Change a rule in both places and
regenerate the files.
