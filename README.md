# flake-hunter

Find the flaky tests in your CI history, say how sure you are, and say *when* they flake.

[![CI](https://github.com/chasebuilds/flake-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/chasebuilds/flake-hunter/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

flake-hunter reads the JUnit XML your test runner already writes, from many CI runs at
once, and finds the tests that pass and fail on the same code. Each one gets a flake score
with a credible interval, the conditions it fails under (an OS, an hour of the day, a slow
runner, the test that ran before it), the tests it fails together with, and its failure
messages grouped into signatures. Out come a quarantine list, a Markdown summary for the
job page, a badge, a JSON report and a single-file dashboard.

![The dashboard: overview, tests table, a test's drill-down and the run heatmap](docs/media/hero.gif)

**[Try the demo](https://chasebuilds.github.io/flake-hunter/)**: the dashboard for a seeded
synthetic history of 412 CI runs on linux, windows and macos, with flaky tests planted in it.

## Quickstart

Python 3.11 or newer. No dependencies outside the standard library.

```sh
git clone https://github.com/chasebuilds/flake-hunter
cd flake-hunter
python -m pip install .

flake-hunter demo flake-demo          # write a synthetic CI history to try it on
flake-hunter scan flake-demo/history --runs flake-demo/runs.csv --out flake-demo/report
```

`flake-demo/report/` then holds `report.html` (open it in a browser), `summary.md`,
`quarantine.yaml`, `quarantine.json`, `badge.svg` and `report.json`.

On your own reports:

```sh
flake-hunter scan ci-reports/ --since 2026-09-01 --branch main --fail-on-new-flakes \
  --baseline quarantine.json
```

| Option | What it does |
| --- | --- |
| `--runs FILE` | runs.csv sidecar with run metadata (see below) |
| `--name-pattern REGEX` | named groups pull metadata out of each report's path |
| `--since TIME` | only runs that started at or after this (ISO 8601) |
| `--branch NAME` | only runs on this branch |
| `--min-runs N` | tests with fewer results are listed as too few runs (default 5) |
| `--out DIR` | output directory (default `flake-report`) |
| `--format LIST` | any of `html,json,md,yaml,badge`, or `all` (default) |
| `--baseline FILE` | an earlier `quarantine.json` or `report.json`; flaky tests not in it are new |
| `--fail-on-new-flakes` | exit 1 when a flaky test is not in the baseline |
| `--prior A,B` | Beta prior for the flake rate (default `0.5,49.5`) |
| `--max-file-mb N` | refuse report files larger than this (default 512) |
| `--strict` | stop at the first unreadable report instead of skipping it |

Exit codes: `0` done, `1` new flaky tests with `--fail-on-new-flakes`, `2` bad arguments or
input (a malformed runs.csv, a bad pattern), `3` no readable report at all.

## Input formats

Any JUnit-style XML: a bare `<testsuite>` or a `<testsuites>` wrapper, nested suites,
`<failure>`, `<error>`, `<skipped>`, and the rerun elements Surefire and pytest-rerunfailures
write (`flakyFailure`, `rerunFailure` and friends, read as a pass that needed a retry).
A test reported twice in one run, failed and then passed, is read the same way: that is how
`gotestsum --rerun-fails` and some Jest and NUnit setups record a rerun.
Committed samples, each covered by tests: [pytest](examples/variants/pytest.xml),
[Jest with jest-junit](examples/variants/jest-junit.xml),
[Maven Surefire](examples/variants/surefire.xml),
[gotestsum](examples/variants/gotestsum.xml) and
[NUnit converted to JUnit](examples/variants/nunit-converted.xml).
Test ids are `classname::name`, with the duplicate prefixes Jest and NUnit add removed.

The parser drives expat directly and refuses DOCTYPE and entity declarations outright, so
billion-laughs and external-entity files fail fast instead of expanding. It also caps file
size, nesting depth and the stored failure text.

### Run metadata

JUnit files do not say which commit, branch, OS or job they came from, so flake-hunter
takes that from one of three places. When several give the same field, the stronger one
wins.

1. **A runs.csv sidecar** (`--runs`), strongest. One row per report file, directory or glob,
   relative to the CSV's folder. Columns: `file`, then any of `run_id`, `attempt`,
   `commit`, `branch`, `os`, `job`, `started_at` (ISO 8601 or epoch seconds).
   ```csv
   file,run_id,attempt,commit,branch,os,job,started_at
   history/7340007-1,7340007,1,475eb46c5296,main,macos,test,2026-09-01T12:06:20Z
   history/7340004-1/junit-unit.xml,7340004,1,475eb46c5296,main,windows,test,1788264407
   ```
   The demo's full file is [examples/demo/runs.csv](examples/demo/runs.csv). It names all
   824 report files of the demo history; only the first run's two are committed, in
   [examples/demo/history/](examples/demo/history/), so
   `flake-hunter scan examples/demo/history --runs examples/demo/runs.csv` reads one run
   with its full metadata. `flake-hunter demo` writes all 824, byte for byte the same.
2. **A filename pattern** (`--name-pattern`): a regex with named groups `run_id`,
   `commit`, `branch`, `os`, `job`, `started`, `attempt`, matched against each report's path
   relative to the input directory, with forward slashes.
   ```sh
   flake-hunter scan reports/ --name-pattern '(?P<run_id>\d+)-(?P<os>\w+)-(?P<commit>[0-9a-f]{7,40})\.xml$'
   ```
3. **The directory layout**: `key=value` segments anywhere in that relative path, in
   directory names or in the file name split on `__` or `,`. Short aliases work
   (`run`, `sha`, `ref`, `runner_os`, ...).
   ```text
   reports/run=812,attempt=2,os=windows,sha=4f7f505aef9e/junit.xml
   reports/run=813/os=linux/job=unit__sha=62e338d74ff1.xml
   ```

After those, `<property>` elements inside the report fill any gaps (Surefire writes some),
and then fallbacks: the run id is the first directory under the input (or the file name),
attempt 1, the rest unknown. Without commits the tool cannot tell a flake from a code
change, so it says so in a warning, and the start time orders the runs.

## What it finds

The demo history is seeded (`random.Random(7)`, 300 tests, 412 runs, 72 commits,
123,600 results), and six problems are planted in it. All six come back, and
[tests/test_demo.py](tests/test_demo.py) asserts every number below.

| Planted | What flake-hunter reports |
| --- | --- |
| A test that depends on another test running first | `test_cold_start_reports_miss`: score **29.5%** (90% CI 26.0% to 33.0%). Flakes **135/198** when it runs after `test_warm_cache_populates`, **0/212** otherwise. Its "late in the file" effect is marked as explained by that. |
| A network test that times out during the nightly run | `test_fetch_remote_index`: flakes **64/123** in the 02:00 UTC hour, **1/287** otherwise; all **65** failures are timeouts. The nightly job and the Saturday effect are both marked as explained by the hour. |
| A timing test that fails on loaded windows runners | `test_progress_callback_fires_within_deadline`: **24/139** on windows, **0/271** elsewhere. Slow runs stay significant inside windows (**18/35** vs **6/104**), so both effects are real. |
| Four tests sharing a flaky database fixture | Cluster **C1**: all four, mean Jaccard **0.76**, all failed together in **18** runs, one shared signature `psycopg.OperationalError: connection to server at "<ip>", port <n> failed`. |
| A test that broke and stayed broken | `test_parse_german_month_names`: **broken**, not flaky, since 2026-09-28; its **140** failing runs are left out of every flake number. |
| A flaky test that got fixed | `test_retry_backoff_jitter`: **likely fixed** after 2026-09-18, **0** flakes in **237** runs at an old rate of **15.0%** (a chance below 1 in a billion). |

It also flags the **5** tests planted with a quiet 0.6% flake rate, and nothing else: **12
flaky** in all, **286** stable, no false suspects. The **2** outage runs, where most tests
failed at once, are set aside instead of counted against every test.

## How it scores

**What counts as flaky.** A *context* is one commit on one OS in one job. A test that passed
and failed in the same context, or failed and then passed on retry inside one run, ran the
same code twice and got two answers. That is the strong evidence, and only that makes a
test **flaky**. A pass and a fail on the same commit in different jobs or OSes is also a
same-commit flip. A failure between two passes on *other* commits (a blip) is weaker:
the code changed in between, so blips alone only make a test **suspect**.

Other statuses: **broken** (failing on every result for the last three or more commits
it ran on, or failing at least 90% of the time on one OS and job while passing on the
others, with no in-run flips), **likely fixed**, **stable** and **too few runs**. Earlier
broken stretches that were later fixed are left out of the score, and the test is judged
on the rest.

**The flake score** is the posterior mean of a test's per-run flake rate. A run is a flake
when the test failed or needed a retry in it; runs in a broken stretch and outage runs (over
30% of at least 20 tests failing) are left out. With `k` flakes in `n` runs and a
`Beta(a, b)` prior:

```text
score = (k + a) / (n + a + b)          90% credible interval: Beta(k + a, n - k + b) quantiles
```

The default prior is **Beta(0.5, 49.5)**: a mean of 1%, worth 50 runs of evidence. It
pulls a test with one failure in three runs down to 2.8% instead of calling it 33% flaky,
and it barely moves a test with hundreds of runs. Change it with `--prior`. The interval
is equal-tailed, from a regularized incomplete beta (continued fraction) and bisection.

**Likely fixed** needs at least 20 clean runs after the last flake, at least 5 flakes before
it, and a clean streak that would be unlikely if nothing had changed. If the `k` flakes
among `n` runs were spread at random (a permutation test, so no rate has to be assumed),
the chance that all `k` land before the last `m` runs is `C(n - m, k) / C(n, k)`, and it
must be below 0.001. **Trend** compares flake rates in the first and second half of the
history with a Fisher exact test (p < 0.01).

## Effects and clusters

**Effects.** For each flaky test, flake-hunter compares the flake rate in each level of each
factor against the rest, with a two-sided Fisher exact test:

| Factor | Levels |
| --- | --- |
| `os`, `job` | each runner OS and job name |
| `hour`, `weekday` | the run's start time in UTC |
| `load` | slow run: the top 25% of runs by load within the same OS and job |
| `order` | early or late in its file |
| `after` | which test ran just before it in the same file |

A run's *load* is the median, over every test in the run, of that test's time divided by
its own median time on the same OS and job. It measures how slow the whole runner was,
not the flaky test's own (possibly timed-out) duration. Effects need at least 3 flake events.

Each test gets dozens of comparisons (24 hours, 7 weekdays, every OS, job and preceding
test), so its p-values get a Bonferroni correction over all of them, and an effect is
significant only below 0.05 after it. The correction is per test, not across tests: with
many flaky tests, expect the odd chance effect among the weaker ones. Then the confounding
check: each weaker effect is tested again inside and outside the strongest one's level,
with those two p-values Bonferroni-corrected in turn. If it is significant in neither, it
is reported as *explained by* the stronger effect (the nightly job is explained by the
02:00 hour); if it holds in one, it is kept with that stratum shown (slow runs inside
windows). Cells with small expected counts carry a warning.

**Clusters.** Two tests are linked when the Jaccard index of their failing-run sets is at
least 0.4 over at least 3 shared failing runs; clusters are the connected groups (single
linkage, so the dashboard shows each cluster's minimum pairwise Jaccard too). A cluster
usually means one cause (a fixture, a service, a shared resource), so fix it once.

**Signatures.** Failure messages are normalized (numbers, hex ids, UUIDs, times, dates,
IPs, URLs, temp and file paths become placeholders) and hashed into 8-character ids
(BLAKE2b), so `took 87 ms` and `took 112 ms` are one signature.

## Outputs

| File | For |
| --- | --- |
| `report.html` | one self-contained page: tiles, flakiest tests with sparklines, run heatmap, effects, clusters, signatures and a drill-down per test. Light and dark, works on a phone, makes no network requests. |
| `quarantine.yaml`, `quarantine.json` | the flaky tests with score, interval, reason and evidence, to feed a skip or retry list ([example](examples/demo/out/quarantine.yaml)) |
| `summary.md` | a short Markdown table for `$GITHUB_STEP_SUMMARY` or a PR comment ([example](examples/demo/out/summary.md)) |
| `badge.svg` | a shields-style badge with the flaky count ([example](examples/demo/out/badge.svg)) |
| `report.json` | everything: per-test rows, runs, history, effects, clusters, signatures ([example](examples/demo/out/report.json)) |

## GitHub Actions

There is no published action or PyPI package; copy this. In the workflow that runs your
tests, upload the JUnit file with the run's metadata in the artifact name:

```yaml
      - name: Note the start time
        id: t
        run: echo "s=$(date +%s)" >> "$GITHUB_OUTPUT"
        shell: bash
      # ... run the tests, writing junit.xml ...
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: run=${{ github.run_id }},attempt=${{ github.run_attempt }},sha=${{ github.sha }},os=${{ runner.os }},job=${{ github.job }},started=${{ steps.t.outputs.s }}
          path: junit.xml
          retention-days: 30
```

Artifact names must be unique within a run: if your matrix has more axes than the OS (a
Python version, a shard), add them to `job=`, for example `job=test-py${{ matrix.python }}`.
Then a scheduled workflow collects the last runs and hunts:

```yaml
name: flake-hunter
on:
  schedule: [{ cron: "0 6 * * 1" }]
  workflow_dispatch:
permissions:
  contents: read
  actions: read
jobs:
  hunt:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: python -m pip install "git+https://github.com/chasebuilds/flake-hunter"
      - name: Download test reports from the last 100 CI runs
        env: { GH_TOKEN: "${{ github.token }}" }
        run: |
          mkdir -p history
          for id in $(gh run list --workflow ci.yml --branch main --limit 100 --json databaseId --jq '.[].databaseId'); do
            gh run download "$id" --dir "history/$id" || true
          done
      - name: Hunt
        run: |
          flake-hunter scan history --out flake-report \
            --baseline .github/quarantine.json --fail-on-new-flakes
      - if: always()
        run: cat flake-report/summary.md >> "$GITHUB_STEP_SUMMARY"
      - if: always()
        uses: actions/upload-artifact@v4
        with: { name: flake-report, path: flake-report }
```

The branch filter is on `gh run list`, since the artifact name carries no branch (branch
names can hold a `/`, which artifact names cannot). Commit a `quarantine.json` as the
baseline to fail only on *new* flaky tests. This repo's
own [CI](.github/workflows/ci.yml) runs the tool on its synthetic history and writes the
summary to the job page.

## Performance

Measured with [tools/bench.py](tools/bench.py) on the seeded generator, Python 3.14 on
Windows 11, a Ryzen 5 7600X, median of 3 warm runs:

| History | Load and parse | Analyze | Render HTML | Total |
| --- | --- | --- | --- | --- |
| 300 tests, 412 runs, 824 files, **123,600** results | 0.93 s | 0.50 s | under 0.01 s | **1.42 s** |
| 1,000 tests, 414 runs, 828 files, **414,000** results | 1.80 s | 1.62 s | 0.01 s | **3.39 s** |

The whole CLI on the 123,600-result demo (start, scan, write all six outputs) takes 1.6 s
warm. The first run after writing the files took 5.0 s, most of it the operating system's
first read of 824 new files. Analysis is linear in results plus a pairwise pass over tests
that failed at least 3 times, for clusters. The dashboard is 337 KB for the demo.

## Limitations

- **It needs commits.** Without a commit per run it cannot separate a flake from a code
  change; it warns, and only retries inside a run count as strong evidence.
- **A regression on one OS can pass for flakiness.** A pass on linux and a failure on
  windows on the same commit count as a same-commit flip. A test that always fails on one
  OS and job is called broken, but one that starts failing there halfway through the
  history can be flagged flaky; its OS effect and the heatmap make that easy to spot.
- **Effects are associations.** The confounding check handles one level of nesting (the
  strongest effect); two interacting causes beyond that can still be mislabeled. The
  `after` factor only sees the test right before, in the same file, so a polluter three
  tests earlier shows up weaker or not at all.
- **Quiet flakes need history.** A test that flakes once in 400 runs looks like one with a
  1-in-400 rate; it is flagged (one same-commit flip is real evidence) but its interval is
  wide. Nothing can find a flake that never failed in the window.
- **Retried passes need the runner to record them.** pytest-rerunfailures and Surefire do;
  runners that rerun silently and report only the final pass hide flakes from any tool.
- **The planted-truth results are on synthetic data.** They show the method recovers known
  causes, not how often real suites behave like the generator.
- Times are in UTC. The hour effect is the hour the run started, not when the test ran.

## Project structure

```text
src/flake_hunter/
  junit.py         streaming, hardened JUnit XML reader
  meta.py          runs.csv, name pattern and key=value path metadata
  loader.py        finds reports, groups them into runs, applies --since and --branch
  analysis.py      statuses, flake score, effects, clusters, signatures
  stats.py         beta quantiles, Fisher exact, Jaccard, Bonferroni (stdlib math only)
  signatures.py    failure message normalization
  outputs.py       quarantine YAML/JSON, Markdown summary, badge
  html_report.py   single-file dashboard (assets/ holds its HTML, CSS and JS)
  synth.py         the seeded synthetic history with planted truths
  showcase.py      builds examples/demo and docs/index.html
  cli.py           flake-hunter scan / demo
examples/          demo outputs, runs.csv, a history sample and five runner variants
docs/              the live demo dashboard, social image, favicon and hero GIF
tools/             make_examples.py, bench.py, capture.mjs (screenshots and GIF frames)
tests/             pytest suite
```

## Tests

```sh
python -m pip install -e ".[dev]"
python -m pytest
ruff check .
```

The suite has over 850 tests: statistics checked against hand-computed values (beta
quantiles, Fisher exact tables, the permutation streak), hostile XML (entity bombs,
external entities, deep nesting, truncated and huge files, odd encodings), every runner
variant, metadata precedence, the CLI's exit codes, the planted truths above, and the
committed `examples/` and `docs/index.html`, which must match a fresh build byte for byte.
Hygiene tests keep the repository free of local paths and long secret-like literals.

## License

MIT, see [LICENSE](LICENSE). Copyright (c) 2026 chasebuilds.
