# Recurrence fixtures

The schedule math in `backend/app/modules/recurring/schedule.py` and
`mobile/src/domain/recurrence.ts` must agree exactly. Both test suites run every file here.

- `NN_*.json`: a `rule` (frequency, day_of_month, start_on, end_on), `windows` of
  `occurrences(rule, from, to, cap)` with the full `expected` list (or count, first and last
  for long ones), and `next` cases of `next_occurrence(rule, after)`.
- `ids.json`: occurrence ids, `uuid5(namespace, "<rule id>:<YYYY-MM-DD>")`. The phone and the
  server create the same id for the same occurrence, so creating it twice is a no-op.

The namespace is fixed forever; changing it would duplicate every existing occurrence.
