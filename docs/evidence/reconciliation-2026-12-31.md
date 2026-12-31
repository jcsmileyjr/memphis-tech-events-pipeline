# BI reconciliation, 2026-12-31 (Ticket B4)

Real run of `python scripts/reconcile_bi.py compare --key 2026-12-31`, output as printed.

- **BigQuery side:** marts in `analytics_kafka`, built by a successful DAG run the same day.
- **Dashboard side:** the API reading the local database `memphis_recon`, loaded from snapshot `clean/2026-12-31`.
- **Allowed difference:** zero.

```text
events in memphis_recon rows=486 sha256=a0226681b81fc929bdea255581f8c9a05071bf429c07a9de592dc9db4355f634
events in star_kafka    rows=486 sha256=a0226681b81fc929bdea255581f8c9a05071bf429c07a9de592dc9db4355f634
```

| Number | BigQuery mart | Dashboard | Match |
|---|---|---|---|
| total events | 486 | 486 | yes |
| AI events 2025-09 | 3 | 3 | yes |
| AI events 2025-10 | 7 | 7 | yes |
| AI events 2025-11 | 2 | 2 | yes |
| AI events 2025-12 | 2 | 2 | yes |
| AI events 2026-01 | 2 | 2 | yes |
| AI events 2026-02 | 5 | 5 | yes |
| AI events 2026-03 | 11 | 11 | yes |
| AI events 2026-04 | 14 | 14 | yes |
| AI events 2026-05 | 2 | 2 | yes |
| AI events 2026-06 | 11 | 11 | yes |
| AI events 2026-07 | 7 | 7 | yes |
| AI events 2026-08 | 9 | 9 | yes |
| AI events 2026-09 | 7 | 7 | yes |
| AI events 2026-10 | 7 | 7 | yes |
| AI events 2026-11 | 12 | 12 | yes |
| AI events 2026-12 | 6 | 6 | yes |
| AI events 2027-01 | 4 | 4 | yes |
| AI events 2027-02 | 0 | 0 | yes |

**RESULT: PASS. All 19 numbers match exactly.**

This compares the BigQuery marts that Metabase reads with the API that the dashboard reads. It does not
compare against Supabase's live data.
