## flake-hunter

**12 flaky** · 1 likely fixed · 0 suspect · 1 broken · 300 tests over 412 runs and 72 commits (2026-09-01 to 2026-10-12)

| Test | Flake score (90% CI) | Flakes / runs | Evidence | Strongest effect |
| --- | --- | --- | --- | --- |
| `tests.unit.test_cache::test_cold_start_reports_miss` | 29.5% (26.0% to 33.0%) | 135 / 410 | retry, 61 commits | flakes 68% (135/198) when it runs after tests.unit.test_cache::test_warm_cache_populates, 0% (0/212) otherwise |
| `tests.integration.test_registry::test_fetch_remote_index` | 14.2% (11.7% to 17.0%) | 65 / 410 | retry, 27 commits | flakes 52% (64/123) in the 02:00 UTC hour, 0% (1/287) otherwise |
| `tests.integration.test_invoices::test_invoice_totals` | 6.4% (4.6% to 8.4%) | 29 / 410 | retry, 21 commits | none found |
| `tests.integration.test_refunds::test_partial_refund` | 6.4% (4.6% to 8.4%) | 29 / 410 | retry, 22 commits | none found |
| `tests.integration.test_orders::test_create_order` | 5.5% (3.9% to 7.4%) | 25 / 410 | retry, 20 commits | none found |
| `tests.integration.test_orders::test_cancel_order` | 5.3% (3.7% to 7.1%) | 24 / 410 | retry, 19 commits | none found |
| `tests.unit.test_upload::test_progress_callback_fires_within_deadline` | 5.3% (3.7% to 7.1%) | 24 / 410 | retry, 19 commits | flakes 17% (24/139) on windows, 0% (0/271) otherwise |
| `tests.unit.test_proc::test_rounds_nested_keys` | 1.6% (0.8% to 2.7%) | 7 / 410 | retry, 6 commits | none found |
| `tests.unit.test_retry::test_rejects_large_payload` | 1.4% (0.6% to 2.4%) | 6 / 410 | retry, 6 commits | none found |
| `tests.unit.test_config::test_caches_unknown_enum` | 1.2% (0.5% to 2.1%) | 5 / 410 | retry, 5 commits | none found |
| `tests.integration.test_accounts::test_accepts_long_lines` | 1.0% (0.4% to 1.8%) | 4 / 410 | retry, 4 commits | none found |
| `tests.unit.test_queue::test_sorts_utc_offsets` | 0.3% (<0.1% to 0.8%) | 1 / 410 | same-commit, 1 commit | none found |

**Broken, not flaky** (fails consistently; fix it, do not quarantine it):
- `tests.unit.test_dates::test_parse_german_month_names` since f99ddceb1be0 (2026-09-28)

**Likely fixed** (no flakes since, and a clean streak that long would be unlikely by chance):
- `tests.integration.test_scheduler::test_retry_backoff_jitter`: 0 flakes in 237 runs since 2026-09-18, old rate 15.0%

**Fail together** (likely one shared cause):
- C1: `test_invoice_totals`, `test_cancel_order`, `test_create_order`, `test_partial_refund`; Jaccard 0.76, 18 runs where all failed; shared failure `psycopg.OperationalError: connection to server at "<ip>", port <n> failed: Connection refused`

2 runs where most tests failed at once were set aside as outages, not flakes.

[Open the dashboard](https://chasebuilds.github.io/flake-hunter/)

<sub>flake-hunter 0.1.0. Flake score: posterior mean of the per-run flake rate, Beta(0.5, 49.5) prior.</sub>
