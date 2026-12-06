(() => {
'use strict';
const R = JSON.parse(document.getElementById('data').textContent);
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ESC[c]);
const pct = (x, nd = 1) => (x == null ? 'n/a' : x > 0 && x < 0.001 ? '<0.1%' : (x * 100).toFixed(nd) + '%');
const pl = (n, word) => `${num(n)} ${word}${n === 1 ? '' : 's'}`;
const day = (s) => (s ? s.slice(0, 10) : 'n/a');
const num = (n) => Number(n).toLocaleString('en-US');
const pfmt = (p) => (p == null ? 'n/a' : p < 0.0001 ? 'p < 0.0001' : 'p = ' + p.toFixed(4));
// a small probability in words: percentages stop meaning anything below 0.1%
const odds = (p) => (p >= 0.001 ? pct(p, 2) : p < 1e-9 ? 'below 1 in a billion' : p < 1e-6 ? `about 1 in ${num(Math.round(1 / p / 1e6))} million` : `about 1 in ${num(Math.round(1 / p))}`);
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

const tests = R.tests;
const byId = new Map(tests.map((t) => [t.id, t]));
const sigs = new Map(R.signatures.map((s) => [s.id, s]));
const runs = R.runs;
const hist = R.history || {};
const ST = R.summary.statuses;
const WORD = { flaky: 'flaky', fixed: 'likely fixed', suspect: 'suspect', broken: 'broken', stable: 'stable', insufficient: 'too few runs' };
const OUTCOME = { P: 'passed', F: 'failed', R: 'passed after an in-run retry', S: 'skipped', B: 'failed (broken stretch)', '.': 'did not run' };
const S = { view: 'overview', q: '', status: 'all', sort: { key: 'score', dir: -1 }, rows: 40 };

const TIPS = {
  who: '<span class="t">flake-hunter</span>Finds flaky tests in CI history: tests that both pass and fail on the same code.',
  data: `<span class="t">What was read</span>${num(R.input.records)} test results from ${num(R.input.files)} report files: ${num(R.summary.runs)} runs, ${num(R.summary.commits)} commits, ${num(R.summary.tests)} tests.`,
  score: `<span class="t">Flake score</span>The chance that one run of this test flakes (fails, or needs a retry), estimated with a Beta(${R.settings.prior_a}, ${R.settings.prior_b}) prior, so a test with few runs is pulled toward the 1% prior mean. Runs in broken stretches and outage runs are left out.`,
  ci: '<span class="t">90% credible interval</span>Given the data and the prior, the true flake rate lies in this range with 90% probability. A wide bar means few runs.',
  flips: '<span class="t">Same-commit flips</span>Commits on which this test both passed and failed. Same code, different result: the strongest evidence of flakiness.',
  evidence: '<span class="t">Evidence</span><b>retry</b>: passed and failed in the same commit, OS and job (or needed an in-run retry). <b>same-commit</b>: passed and failed on one commit across OS or jobs. <b>cross-commit</b>: isolated failures between passes on other commits; weaker, since the code changed.',
  trend: '<span class="t">Trend</span>Flake rate in the first half of its runs vs the second half (Fisher exact, p &lt; 0.01). <b>fixed</b>: no flakes for at least 20 runs, and if its flakes were spread at random over all its runs, a clean streak that long would happen less than 0.1% of the time.',
  jaccard: '<span class="t">Jaccard</span>Runs where both failed, divided by runs where either failed. 1 means they always fail together.',
  sig: '<span class="t">Signature</span>The failure message with numbers, paths, hex ids, UUIDs and timestamps stripped, so the same failure groups together.',
  load: '<span class="t">Run load</span>A run counts as slow when its tests ran slower than usual for that OS and job (the median of each test\'s time over its own median), top 25%.',
  pooled: '<span class="t">Pooled, descriptive</span>Flake rate across every flaky and fixed test, by factor. Flakes of one test are not independent, so the per-test effects below carry the significance tests.',
  heat: '<span class="t">Heatmap</span>One row per test, one column per run in time order. The strip on top is the runner OS; a dark tick marks an outage run that was set aside.',
  mass: '<span class="t">Outage runs</span>Runs where more than 30% of tests failed at once. These are infrastructure failures, not flaky tests, and are left out of every score.',
  effectp: '<span class="t">Significance</span>Fisher exact test of this level against all other runs, two-sided, then Bonferroni-corrected for every comparison made for this test (not across tests). A weaker effect must also hold inside or outside the strongest one (corrected for the two looks), or it is marked as explained by it. Small counts are flagged: treat them as a hint.',
};

const split = (id) => {
  const i = id.lastIndexOf('::');
  return i > 0 ? [id.slice(0, i), id.slice(i + 2)] : ['', id];
};
const testLink = (id, extra = '') => {
  const [owner, name] = split(id);
  const nice = esc(name).replace(/([_/.])/g, '$1<wbr>');
  return `<button type="button" class="testlink" data-test="${esc(id)}">${nice}${owner ? `<small>${esc(owner)}</small>` : ''}${extra}</button>`;
};
const pill = (status) => `<span class="pill ${esc(status)}">${esc(WORD[status] || status)}</span>`;
const tip = (key) => `<i class="i" tabindex="0" data-tip="${key}" aria-label="More about this">?</i>`;
const color = (ch) => ({ P: '--c-pass', F: '--c-fail', R: '--c-retry', B: '--c-broken', S: '--c-skip' })[ch];

function spark(id, n = 60) {
  const h = hist[id];
  if (!h) return '<span class="note">all passed</span>';
  const xs = [];
  for (let i = h.length - 1; i >= 0 && xs.length < n; i--) if (h[i] !== '.') xs.push(h[i]);
  xs.reverse();
  const w = xs.length * 3;
  const rects = xs.map((c, i) => {
    const tall = c === 'F' || c === 'R' || c === 'B';
    const hh = tall ? 14 : c === 'S' ? 4 : 6;
    return `<rect x="${i * 3}" y="${14 - hh}" width="2" height="${hh}" rx=".6" fill="var(${color(c)})"/>`;
  }).join('');
  return `<svg class="spark" width="${w}" height="14" viewBox="0 0 ${w} 14" role="img" aria-label="Last ${xs.length} results">${rects}</svg>`;
}

function ciBar(t, max) {
  const x = (v) => Math.min(100, (v / max) * 100);
  return `<span class="ci" data-tip="ci"><span class="w" style="left:${x(t.ci[0])}%;width:${Math.max(1.5, x(t.ci[1]) - x(t.ci[0]))}%"></span><span class="d" style="left:${x(t.score)}%"></span></span>`;
}

const flaggedMax = () => Math.max(0.05, ...tests.filter((t) => t.status !== 'stable').map((t) => t.ci[1]));

function effectLine(e) {
  const where = { os: `on ${e.level}`, job: `in job ${e.level}`, hour: `in the ${e.level} UTC hour`, weekday: `on ${e.level}`, load: `in ${e.level}s`, order: `when it runs ${e.level} in its file`, after: 'when it runs after ' }[e.factor];
  const lvl = e.factor === 'after' ? `${where}<span class="mono">${esc(split(e.level)[1])}</span>` : esc(where);
  return `flakes <b>${pct(e.rate, 0)}</b> (${e.k}/${e.n}) ${lvl}, ${pct(e.rest_rate, 0)} (${e.rest_k}/${e.rest_n}) otherwise`;
}

function findings() {
  const out = [];
  const eff = [];
  for (const t of tests) for (const e of t.effects || []) if (e.significant) eff.push([t, e]);
  eff.sort((a, b) => a[1].p_adj - b[1].p_adj);
  const seen = new Set();
  for (const [t, e] of eff) {
    if (seen.has(t.id)) continue;
    seen.add(t.id);
    out.push(['E', `${testLink(t.id)}<p>${effectLine(e)}. <span class="note">${pfmt(e.p_adj)}${e.small ? ', small counts' : ''}</span></p>`]);
    if (out.length >= 5) break;
  }
  for (const c of R.clusters.slice(0, 3)) {
    const s = c.shared_signatures.length ? sigs.get(c.shared_signatures[0]) : null;
    out.push(['C', `<p><b>${c.size} tests fail together</b> (${esc(c.id)}, Jaccard ${c.mean_jaccard.toFixed(2)}, all failed in ${c.runs_all} runs): ${c.members.map((m) => `<span class="mono">${esc(split(m)[1])}</span>`).join(', ')}.${s ? ` Shared failure: <span class="mono">${esc(s.pattern)}</span>` : ''}</p>`]);
  }
  for (const t of tests.filter((x) => x.status === 'broken').slice(0, 3)) {
    const where = t.broken_since ? `since ${esc(t.broken_since.commit || 'an unknown commit')} (${day(t.broken_since.date)})` : `on ${esc(t.broken_envs.join(', '))}`;
    out.push(['B', `${testLink(t.id)}<p>Broken ${where}: ${t.broken_since ? 'every run fails' : 'fails there and passes elsewhere'}. Not flaky, so not quarantined: fix it.</p>`]);
  }
  for (const t of tests.filter((x) => x.status === 'fixed').slice(0, 3)) {
    const f = t.fixed_after;
    out.push(['F', `${testLink(t.id)}<p>Likely fixed: 0 flakes in ${f.clean_runs} runs since ${day(f.date)}${f.commit ? ` (${esc(f.commit)})` : ''}. It flaked ${pct(f.old_rate)} of runs before; if its flakes were spread at random, a clean streak that long had a chance ${odds(f.chance_if_unfixed)}.</p>`]);
  }
  const mass = R.summary.mass_failure_runs.length;
  if (mass) out.push(['O', `<p>${pl(mass, 'outage run')} where most tests failed at once ${mass === 1 ? 'was' : 'were'} set aside ${tip('mass')}</p>`]);
  return out;
}

function flakesPerDay() {
  const counts = new Map();
  for (const t of tests) {
    if (t.status !== 'flaky' && t.status !== 'fixed') continue;
    const h = hist[t.id];
    if (!h) continue;
    for (let i = 0; i < h.length; i++) {
      if ((h[i] === 'F' || h[i] === 'R') && runs[i].started && !runs[i].mass_failure) {
        const d = runs[i].started.slice(0, 10);
        counts.set(d, (counts.get(d) || 0) + 1);
      }
    }
  }
  const days = runs.filter((r) => r.started).map((r) => r.started.slice(0, 10));
  if (!days.length) return [];
  const first = new Date(days[0] + 'T00:00:00Z');
  const last = new Date(days[days.length - 1] + 'T00:00:00Z');
  const out = [];
  for (let d = first; d <= last; d = new Date(d.getTime() + 86400000)) {
    const k = d.toISOString().slice(0, 10);
    out.push([k, counts.get(k) || 0]);
  }
  return out;
}

function columns(items, label, valueTip) {
  const max = Math.max(...items.map((x) => x.v), 1e-9);
  return `<div class="cols" role="img" aria-label="${esc(label)}">${items.map((x) => `<div class="c${x.low ? ' lowc' : ''}" data-tip="${esc(valueTip(x))}"><i style="height:${(x.v / max) * 100}%"></i><span>${esc(x.short)}</span></div>`).join('')}</div>`;
}

function bars(items, c = 'var(--me)') {
  const max = Math.max(...items.map((x) => x.v), 1e-9);
  return `<div class="bars">${items.map((x) => `<div class="brow" data-tip="${esc(x.tip)}"><span>${esc(x.label)}</span><span class="track"><span class="fill" style="width:${(x.v / max) * 100}%;--c:${x.c || c}"></span></span><span class="val num">${esc(x.val)}</span></div>`).join('')}</div>`;
}

// ---------- views ----------
function overview() {
  const s = R.summary;
  const flaky = tests.filter((t) => t.status === 'flaky');
  const max = flaggedMax();
  const top = flaky.slice(0, 8);
  const daily = flakesPerDay();
  const f = findings();
  return `
  <div class="head"><div><h1>${flaky.length ? `${flaky.length} flaky test${flaky.length === 1 ? '' : 's'} found` : 'No flaky tests found'}</h1>
  <p class="sub">${num(s.tests)} tests over ${num(s.runs)} CI runs and ${num(s.commits)} commits${s.first_run ? `, ${day(s.first_run)} to ${day(s.last_run)}` : ''}. A test is flaky when it both passed and failed on the same commit.</p></div>
  <span class="tag">${esc(s.os.join(' · ') || 'runners unknown')}</span></div>
  <div class="tiles">
    <div class="card tile solid lift" data-tip="flips"><span class="lbl">Flaky</span><span class="big num">${ST.flaky}</span><span class="note">pass and fail on the same commit</span></div>
    <div class="card tile lift" data-tip="trend"><span class="lbl">Likely fixed</span><span class="big num">${ST.fixed}</span><span class="note">flaky before, clean since</span></div>
    <div class="card tile lift"><span class="lbl">Broken, not flaky</span><span class="big num">${ST.broken}</span><span class="note">fails consistently: fix, do not quarantine</span></div>
    <div class="card tile lift" data-tip="mass"><span class="lbl">Flake events</span><span class="big num">${num(s.flake_events)}</span><span class="note">${pl(s.mass_failure_runs.length, 'outage run')} set aside</span></div>
  </div>
  <div class="grid2">
    <section class="card panel-card solid-read"><div class="row-head"><h2>Flakiest tests ${tip('score')}</h2><a class="pill flat" href="#tests">All tests</a></div>
      ${top.length ? `<table class="toplist"><tbody>${top.map((t) => `<tr><td>${testLink(t.id)}</td><td class="sp">${spark(t.id, 32)}</td><td class="n"><div class="scorecell"><span class="num">${pct(t.score)}</span>${ciBar(t, max)}</div></td></tr>`).join('')}</tbody></table>` : '<p class="empty">Nothing flaky. Every test that failed did so on every run of its commit.</p>'}
    </section>
    <section class="card panel-card solid-read"><h2>What it found</h2>
      ${f.length ? `<ul class="find">${f.map(([k, h]) => `<li class="card"><span class="k">${k}</span><div>${h}</div></li>`).join('')}</ul>` : '<p class="note">No effects, clusters or broken tests to report.</p>'}
    </section>
  </div>
  ${daily.length > 1 ? `<section class="card panel-card"><div class="row-head"><h2>Flakes per day</h2><span class="note">flaky and fixed tests, outage runs left out</span></div>
    ${columns(daily.map(([d, v]) => ({ v, short: d.slice(8), tip: '' , d })), 'Flakes per day', (x) => `${x.d}: ${x.v} flake${x.v === 1 ? '' : 's'}`)}</section>` : ''}`;
}

function filtered() {
  const q = S.q.trim().toLowerCase();
  let xs = tests.filter((t) => (S.status === 'all' || t.status === S.status) && (!q || t.id.toLowerCase().includes(q)));
  const k = S.sort.key;
  const val = (t) => (k === 'name' ? t.id : k === 'last' ? t.last_flake || '' : t[k] ?? -1);
  xs = xs.slice().sort((a, b) => {
    const x = val(a), y = val(b);
    if (x < y) return -S.sort.dir;
    if (x > y) return S.sort.dir;
    return a.id < b.id ? -1 : 1;
  });
  if (k === 'score' && S.sort.dir === -1 && S.status === 'all') {
    const rank = { flaky: 0, fixed: 1, suspect: 2, broken: 3, stable: 4, insufficient: 5 };
    xs.sort((a, b) => rank[a.status] - rank[b.status] || b.score - a.score || (a.id < b.id ? -1 : 1));
  }
  return xs;
}

function testsView() {
  const xs = filtered();
  const max = flaggedMax();
  const shown = xs.slice(0, 400);
  const th = (key, label, cls = '', t = '') => `<th class="${cls}"><button type="button" data-sort="${key}" aria-sort="${S.sort.key === key ? (S.sort.dir === -1 ? 'descending' : 'ascending') : 'none'}">${label}</button>${t ? ' ' + tip(t) : ''}</th>`;
  const chips = ['all', 'flaky', 'fixed', 'suspect', 'broken', 'stable', 'insufficient']
    .filter((s) => s === 'all' || ST[s])
    .map((s) => `<button type="button" class="pill ${s === 'all' ? 'flat' : s}" data-status="${s}" aria-pressed="${S.status === s}">${s === 'all' ? 'all' : WORD[s]} <span class="num">${s === 'all' ? tests.length : ST[s]}</span></button>`).join('');
  return `
  <div class="head"><div><h1>Tests</h1><p class="sub">Every test, flakiest first. Click a test for its history, effects and evidence.</p></div></div>
  <div class="filters" role="group" aria-label="Filter by status">${chips}</div>
  <section class="card panel-card solid-read"><div class="scroll"><table class="tests">
    <thead><tr>${th('name', 'Test')}<th class="hide-sm">Status</th>${th('score', 'Flake score, 90% CI', '', 'score')}${th('flakes', 'Flakes / runs', 'n')}${th('flip_commits', 'Flip commits', 'n hide-sm', 'flips')}<th class="hide-sm">Evidence ${tip('evidence')}</th><th class="hide-sm">Trend</th>${th('last', 'Last flake', 'n hide-sm')}<th class="hide-sm">Recent results</th></tr></thead>
    <tbody>${shown.map((t) => `<tr>
      <td class="namecell">${testLink(t.id)}</td><td class="hide-sm">${pill(t.status)}</td>
      <td><div class="scorecell"><span class="num">${pct(t.score)}</span>${ciBar(t, max)}</div></td>
      <td class="n num">${t.flakes} / ${t.scored_runs}</td><td class="n num hide-sm">${t.flip_commits}</td>
      <td class="hide-sm">${esc(t.evidence)}</td><td class="hide-sm">${esc(t.trend)}</td><td class="n num hide-sm">${day(t.last_flake)}</td><td class="hide-sm">${spark(t.id)}</td></tr>`).join('')}</tbody>
  </table></div>${xs.length > shown.length ? `<p class="hint note">Showing ${shown.length} of ${xs.length}; filter to narrow.</p>` : ''}${xs.length ? '' : '<p class="empty">No test matches this filter.</p>'}</section>`;
}

function heatRows() {
  const q = S.q.trim().toLowerCase();
  return tests.filter((t) => hist[t.id] && (!q || t.id.toLowerCase().includes(q)) && (S.status === 'all' || t.status === S.status));
}

function heatmapView() {
  const rows = heatRows();
  const legend = [['P', 'pass'], ['F', 'fail'], ['R', 'retry pass'], ['B', 'broken'], ['S', 'skip']]
    .map(([c, l]) => `<span><i class="sw" style="--c:var(${color(c)})"></i>${l}</span>`).join('');
  const oses = R.summary.os.map((o) => `<span><i class="sw" style="--c:var(${osVar(o)})"></i>${esc(o)}</span>`).join('');
  return `
  <div class="head"><div><h1>Heatmap ${tip('heat')}</h1><p class="sub">Tests with any failure, flakiest first, across all ${runs.length} runs in time order. Hover a cell for the run; click a row to open the test.</p></div>
  <div class="filters"><button type="button" class="pill flat" data-rows="40" aria-pressed="${S.rows === 40}">top 40</button><button type="button" class="pill flat" data-rows="0" aria-pressed="${S.rows === 0}">all ${rows.length}</button></div></div>
  <section class="card panel-card solid-read"><div class="row-head"><div class="legend">${legend}</div><div class="legend">${oses}</div></div>
  <div class="heatwrap" id="heatwrap"><canvas id="heat" role="img" aria-label="Test by run heatmap"></canvas></div></section>`;
}

const osVar = (o) => ({ linux: '--os-linux', windows: '--os-windows', macos: '--os-macos' })[o] || '--os-other';

function drawHeat() {
  const cv = $('#heat');
  if (!cv) return;
  const wrap = $('#heatwrap');
  let rows = heatRows();
  if (S.rows) rows = rows.slice(0, S.rows);
  const narrow = wrap.clientWidth < 600;
  const labelW = narrow ? 112 : 250;
  const n = runs.length;
  const cw = Math.max(narrow ? 2 : 2, Math.floor(((wrap.clientWidth - labelW - 4) / n) * 100) / 100);
  const rh = 14;
  const top = 14;
  const W = Math.ceil(labelW + cw * n + 4);
  const H = top + rows.length * rh + 4;
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W * dpr);
  cv.height = Math.round(H * dpr);
  cv.style.width = W + 'px';
  cv.style.height = H + 'px';
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const col = {};
  for (const c of 'PFRBS') col[c] = cssVar(color(c));
  for (let i = 0; i < n; i++) {
    g.fillStyle = cssVar(osVar(runs[i].os));
    g.fillRect(labelW + i * cw, 2, Math.max(1, cw - (cw > 3 ? 0.5 : 0)), 6);
    if (runs[i].mass_failure) { g.fillStyle = cssVar('--ink'); g.fillRect(labelW + i * cw, 9, Math.max(1, cw), 3); }
  }
  g.font = `11px ${cssVar('--f-num')}`;
  g.textBaseline = 'middle';
  const ink = cssVar('--ink');
  rows.forEach((t, r) => {
    const y = top + r * rh;
    const name = split(t.id)[1];
    g.fillStyle = ink;
    let label = name;
    while (label.length > 3 && g.measureText(label).width > labelW - 10) label = label.slice(0, -2);
    if (label !== name) label = label.slice(0, -1) + '…';
    g.fillText(label, 2, y + rh / 2);
    const h = hist[t.id];
    for (let i = 0; i < n; i++) {
      const c = h[i];
      if (c === '.') continue;
      g.fillStyle = col[c];
      g.fillRect(labelW + i * cw, y + 1, Math.max(1, cw - (cw > 3 ? 0.6 : 0)), rh - 2);
    }
  });
  cv._layout = { rows, labelW, cw, rh, top };
}

function heatHit(ev) {
  const cv = $('#heat');
  const L = cv && cv._layout;
  if (!L) return null;
  const rect = cv.getBoundingClientRect();
  const x = ev.clientX - rect.left, y = ev.clientY - rect.top;
  const r = Math.floor((y - L.top) / L.rh);
  const t = L.rows[r];
  if (!t || y < L.top) return null;
  const i = Math.floor((x - L.labelW) / L.cw);
  return { t, i: x < L.labelW ? -1 : i };
}

function effectsView() {
  const E = R.effects;
  const mk = (rows, fn) => rows.filter((x) => x.runs).map(fn);
  const lowN = 10;
  const osBars = bars(mk(E.os, (x) => ({ label: x.level, v: x.rate, val: `${pct(x.rate)}`, c: `var(${osVar(x.level)})`, tip: `${x.level}: ${x.flakes} flakes in ${num(x.runs)} runs` })));
  const jobBars = bars(mk(E.job, (x) => ({ label: x.level, v: x.rate, val: pct(x.rate), tip: `${x.level}: ${x.flakes} flakes in ${num(x.runs)} runs` })));
  const loadBars = E.load.some((x) => x.runs) ? bars(mk(E.load, (x) => ({ label: x.level.replace(' run', ''), v: x.rate, val: pct(x.rate), tip: `${x.level}: ${x.flakes} flakes in ${num(x.runs)} runs` }))) : '<p class="note">No test durations in the reports.</p>';
  const hours = E.hour.length ? columns(E.hour.map((x) => ({ v: x.rate || 0, short: x.level.slice(0, 2), low: x.runs < lowN, ...x })), 'Flake rate by hour of day', (x) => `${x.level} UTC: ${x.flakes} flakes in ${num(x.runs)} runs (${pct(x.rate)})${x.runs < lowN ? ', few runs' : ''}`) : '<p class="note">No start times.</p>';
  const wdays = E.weekday.length ? columns(E.weekday.map((x) => ({ v: x.rate || 0, short: x.level, low: x.runs < lowN, ...x })), 'Flake rate by weekday', (x) => `${x.level}: ${x.flakes} flakes in ${num(x.runs)} runs (${pct(x.rate)})`) : '<p class="note">No start times.</p>';
  const rows = [];
  for (const t of tests) for (const e of t.effects || []) if (e.significant) rows.push([t, e]);
  rows.sort((a, b) => a[1].p_adj - b[1].p_adj);
  return `
  <div class="head"><div><h1>Effects</h1><p class="sub">When do flakes happen? Pooled rates across the ${E.tests} flaky and fixed tests, then the per-test effects that survive a Bonferroni correction.</p></div></div>
  <div class="grid2">
    <section class="card panel-card"><h2>By runner OS ${tip('pooled')}</h2>${osBars}</section>
    <section class="card panel-card"><h2>By run load ${tip('load')}</h2>${loadBars}<h2 style="margin-top:14px">By job</h2>${jobBars}</section>
    <section class="card panel-card"><h2>By hour of day (UTC)</h2>${hours}<p class="hint note">Grey columns have fewer than ${lowN} runs.</p></section>
    <section class="card panel-card"><h2>By day of week</h2>${wdays}</section>
  </div>
  <section class="card panel-card solid-read"><h2>Significant effects by test ${tip('effectp')}</h2>
  ${rows.length ? `<div class="scroll"><table><thead><tr><th>Test</th><th>Factor</th><th>Effect</th><th class="n">Adjusted p</th></tr></thead><tbody>${rows.map(([t, e]) => `<tr><td style="min-width:220px">${testLink(t.id)}</td><td>${esc(e.label)}</td><td>${effectLine(e)}${e.small ? ' <span class="pill warn">small counts</span>' : ''}</td><td class="n num">${pfmt(e.p_adj)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="note">No per-test effect is significant after correction.</p>'}</section>`;
}

const events = (id) => {
  const h = hist[id] || '';
  const s = new Set();
  for (let i = 0; i < h.length; i++) if ((h[i] === 'F' || h[i] === 'R') && !runs[i].mass_failure) s.add(i);
  return s;
};
const jac = (a, b) => {
  let inter = 0;
  for (const x of a) if (b.has(x)) inter++;
  const u = a.size + b.size - inter;
  return u ? inter / u : 0;
};

function clustersView() {
  if (!R.clusters.length) {
    return `<div class="head"><div><h1>Clusters</h1><p class="sub">Tests that fail in the same runs.</p></div></div><p class="card panel-card empty">No group of tests fails together often enough (Jaccard of at least ${R.settings.cluster_jaccard} over ${R.settings.cluster_min_co}+ shared runs).</p>`;
  }
  const cards = R.clusters.map((c) => {
    const ev = c.members.map(events);
    const s = c.shared_signatures.map((id) => sigs.get(id)).filter(Boolean);
    const cell = (j) => `background:color-mix(in srgb, var(--me) ${Math.round(15 + j * 85)}%, var(--ink-3))`;
    const m = c.members.length <= 8 ? `<table class="matrix" aria-label="Pairwise Jaccard"><tbody>${c.members.map((a, i) => `<tr><th>${i + 1}</th>${c.members.map((b, k) => { if (i === k) return `<td class="self" aria-label="${esc(split(a)[1])}">${i + 1}</td>`; const j = jac(ev[i], ev[k]); return `<td style="${cell(j)}" data-tip="${esc(`${split(a)[1]} and ${split(b)[1]}: Jaccard ${j.toFixed(2)}`)}">${j.toFixed(2)}</td>`; }).join('')}</tr>`).join('')}</tbody></table>` : '';
    return `<section class="card panel-card solid-read"><div class="row-head"><h2>${esc(c.id)} · ${c.size} tests</h2><span class="note num">Jaccard ${c.mean_jaccard.toFixed(2)} mean, ${c.min_jaccard.toFixed(2)} min ${tip('jaccard')}</span></div>
      <p>Failed together in <b>${c.runs_all}</b> runs; at least one failed in ${c.runs_any}. One cause is likely: a shared fixture, service or resource.</p>
      <div class="cl-body"><ol class="evidence">${c.members.map((x) => `<li>${testLink(x)} ${pill(c.statuses[x])}</li>`).join('')}</ol>
      ${m ? `<div class="scroll">${m}</div>` : ''}</div>
      ${s.length ? `<h3 style="margin-top:12px">Shared failure ${tip('sig')}</h3>${s.map((x) => `<p class="sig">${esc(x.pattern)}</p>`).join('')}` : ''}</section>`;
  }).join('');
  return `<div class="head"><div><h1>Clusters</h1><p class="sub">Tests that fail in the same runs, grouped by co-failure (Jaccard of their failing runs). A cluster usually means one root cause, not several flaky tests.</p></div></div><div class="clusters">${cards}</div>`;
}

function signaturesView() {
  const q = S.q.trim().toLowerCase();
  const xs = R.signatures.filter((s) => !q || s.pattern.toLowerCase().includes(q) || s.top_tests.some((t) => t.id.toLowerCase().includes(q)));
  return `<div class="head"><div><h1>Signatures ${tip('sig')}</h1><p class="sub">Failure messages normalized and grouped. One signature across many tests points at one cause.</p></div></div>
  <section class="card panel-card solid-read"><div class="scroll"><table class="sigs"><thead><tr><th>Signature</th><th class="n">Failures</th><th class="n">Tests</th><th>Top tests</th></tr></thead><tbody>
  ${xs.slice(0, 200).map((s) => `<tr><td class="sigcell"><details class="sigrow"><summary class="sig">${esc(s.pattern)}</summary><p class="note mono">example: ${esc(s.example)}</p></details></td><td class="n num">${s.count}<span class="only-sm"> failures</span></td><td class="n num">${s.tests}<span class="only-sm"> test${s.tests === 1 ? '' : 's'}</span></td><td>${s.top_tests.slice(0, 3).map((t) => testLink(t.id, ` <small>${t.count} failure${t.count === 1 ? '' : 's'}</small>`)).join('')}${s.tests > 3 ? `<span class="note more">and ${s.tests - 3} more</span>` : ''}</td></tr>`).join('')}
  </tbody></table></div>${xs.length ? '' : '<p class="empty">No failures to group.</p>'}</section>`;
}

// ---------- drill-down ----------
function evidenceList(t) {
  const li = [];
  if (t.retry_flips) li.push(`Passed and failed on the same commit in the same OS and job in <b>${num(t.retry_flips)}</b> case${t.retry_flips === 1 ? '' : 's'}.`);
  if (t.flip_commits) li.push(`Passed and failed on <b>${t.flip_commits}</b> of ${t.eligible_commits} commits with two or more results (flip rate ${pct(t.flip_rate)}).`);
  if (t.retried_passes) li.push(`Needed an in-run retry in ${pl(t.retried_passes, 'run')}.`);
  if (t.blips) li.push(`${pl(t.blips, 'isolated failure')} between passes on other commits (weaker evidence: the code changed).`);
  if (t.broken_runs) li.push(`${pl(t.broken_runs, 'failing run')} in a broken stretch (every run failed for ${R.settings.broken_min_commits}+ commits in a row) are left out of the score.`);
  if (t.broken_since) li.push(`Broken since <span class="mono">${esc(t.broken_since.commit || 'unknown commit')}</span> (${day(t.broken_since.date)}): every run fails. Fix it; quarantine would hide a real failure.`);
  if (t.broken_envs && t.broken_envs.length) li.push(`Fails every run on ${esc(t.broken_envs.join(', '))} and passes elsewhere: a platform bug, not a flake.`);
  if (t.fixed_after) li.push(`No flakes in the ${t.fixed_after.clean_runs} runs since ${day(t.fixed_after.date)} (it flaked ${pct(t.fixed_after.old_rate)} of runs before). If its flakes were spread at random over all its runs, a clean streak that long would have a chance ${odds(t.fixed_after.chance_if_unfixed)}, so it is likely fixed.`);
  if (t.example_commits && t.example_commits.length) li.push(`Example flip commits: ${t.example_commits.map((c) => `<span class="mono">${esc(c)}</span>`).join(', ')}.`);
  if (!li.length) li.push('No failure outside broken stretches and outage runs.');
  return `<ul class="evidence">${li.map((x) => `<li>${x}</li>`).join('')}</ul>`;
}

function effectCard(e) {
  const ex = e.explained_by;
  const verdict = e.significant ? '<span class="pill bad">significant</span>' : ex ? `<span class="pill flat" data-tip="${esc(`Tested again inside and outside ${ex.level}, this effect does not hold in either group (best p = ${ex.p_without.toFixed(3)} after correcting for both groups). It rode along with the stronger effect.`)}">explained by ${esc(ex.factor === 'after' ? 'run order' : ex.level)}</span>` : '<span class="pill flat">not significant</span>';
  return `<div class="card effect" style="${e.significant ? '' : 'opacity:.72'}"><div><b>${esc(e.label)}</b> ${verdict} ${e.small ? '<span class="pill warn">small counts</span>' : ''}</div>
  <div>${effectLine(e)}</div>
  <div class="cmp"><span>${e.factor === 'after' ? 'after it' : esc(e.level)}</span><span class="track"><i style="width:${e.rate * 100}%;--c:var(--c-fail)"></i></span><span class="num">${pct(e.rate)}</span></div>
  <div class="cmp"><span>otherwise</span><span class="track"><i style="width:${e.rest_rate * 100}%;--c:var(--ink-3)"></i></span><span class="num">${pct(e.rest_rate)}</span></div>
  ${e.stratum ? `<div class="note">${e.stratum.inside ? 'Within' : 'Outside'} ${esc(e.stratum.level)} runs: ${pct(e.stratum.rate, 0)} (${e.stratum.k}/${e.stratum.n}) vs ${pct(e.stratum.rest_rate, 0)} (${e.stratum.rest_k}/${e.stratum.rest_n}), ${pfmt(e.stratum.p_adj ?? e.stratum.p)}${e.stratum.strata > 1 ? ` after ${e.stratum.strata} strata` : ''}.</div>` : ''}
  <div class="note num">${pfmt(e.p)} raw, ${pfmt(e.p_adj)} after ${e.comparisons} comparisons ${tip('effectp')}</div></div>`;
}

function openTest(id, push = true) {
  const t = byId.get(id);
  if (!t) return;
  const sheet = $('#sheet');
  const [owner, name] = split(id);
  const eff = (t.effects || []).slice(0, 6);
  sheet.innerHTML = `
    <button class="iconbtn close" type="button" aria-label="Close" data-close><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
    <div>${pill(t.status)} <span class="pill flat" data-tip="evidence">evidence: ${esc(t.evidence)}</span></div>
    <h2 class="tid" id="sheetTitle">${esc(name)}</h2><p class="note mono" style="margin:0">${esc(owner)}</p>
    <section class="kv">
      <div class="card" data-tip="score"><div class="lbl">Flake score</div><div class="v num">${pct(t.score)}</div><div class="note num">90% CI ${pct(t.ci[0])} to ${pct(t.ci[1])}</div></div>
      <div class="card"><div class="lbl">Flakes / scored runs</div><div class="v num">${t.flakes} / ${t.scored_runs}</div><div class="note num">${t.skips} skipped</div></div>
      <div class="card" data-tip="flips"><div class="lbl">Same-commit flips</div><div class="v num">${t.flip_commits}</div><div class="note num">of ${t.eligible_commits} commits with 2+ results</div></div>
      <div class="card" data-tip="trend"><div class="lbl">Trend</div><div class="v">${esc(t.trend)}</div><div class="note num">${day(t.first_flake)} to ${day(t.last_flake)}</div></div>
    </section>
    <section><h3>History, every run in time order</h3><canvas class="hist" id="histc" height="40" aria-label="Result history"></canvas>
      <div class="legend" style="margin-top:6px">${[['P', 'pass'], ['F', 'fail'], ['R', 'retry pass'], ['B', 'broken'], ['S', 'skip']].map(([c, l]) => `<span><i class="sw" style="--c:var(${color(c)})"></i>${l}</span>`).join('')}<span class="note">bottom strip: runner OS</span></div></section>
    <section><h3>Why it is listed</h3>${evidenceList(t)}</section>
    ${eff.length ? `<section><h3>Effects</h3><div style="display:grid;gap:8px">${eff.map(effectCard).join('')}</div></section>` : ''}
    ${t.duration ? `<section><h3>Duration</h3><p>Median <b class="num">${t.duration.fail_median}s</b> on failing runs vs <b class="num">${t.duration.pass_median}s</b> on passes (${t.duration.ratio}x)${t.timeouts ? `; ${pl(t.timeouts, 'failure')} ${t.timeouts === 1 ? 'mentions' : 'mention'} a timeout` : ''}.</p></section>` : ''}
    ${t.signatures.length ? `<section><h3>Failure signatures ${tip('sig')}</h3>${t.signatures.map((s) => `<div class="card" style="padding:10px 12px;margin-bottom:6px"><span class="pill flat num">${s.count}x</span> <span class="sig">${esc((sigs.get(s.id) || {}).pattern || s.id)}</span></div>`).join('')}</section>` : ''}
    ${t.partners.length ? `<section><h3>Fails together with ${tip('jaccard')}</h3><table><tbody>${t.partners.map((p) => `<tr><td>${testLink(p.id)}</td><td class="n num">Jaccard ${p.jaccard.toFixed(2)}</td><td class="n num">${p.together} runs</td></tr>`).join('')}</tbody></table></section>` : ''}`;
  sheet.classList.add('on');
  $('#back').classList.add('on');
  document.body.style.overflow = 'hidden';
  drawHist(t);
  sheet.scrollTop = 0;
  $('[data-close]', sheet).focus({ preventScroll: true });
  if (push) history.replaceState(null, '', `#${S.view}/${encodeURIComponent(id)}`);
}

function drawHist(t) {
  const cv = $('#histc');
  if (!cv) return;
  const W = cv.parentElement.clientWidth;
  const H = 40;
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W * dpr);
  cv.height = Math.round(H * dpr);
  cv.style.width = W + 'px';
  cv.style.height = H + 'px';
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const n = runs.length;
  const cw = W / n;
  const h = hist[t.id];
  for (let i = 0; i < n; i++) {
    const c = h ? h[i] : 'P';
    if (c !== '.') {
      g.fillStyle = cssVar(color(c));
      const tall = c === 'F' || c === 'R' || c === 'B';
      g.fillRect(i * cw, tall ? 0 : 14, Math.max(0.8, cw - (cw > 3 ? 0.5 : 0)), tall ? 30 : 16);
    }
    g.fillStyle = cssVar(osVar(runs[i].os));
    g.fillRect(i * cw, 34, Math.max(0.8, cw), 5);
  }
  cv._t = t;
}

function closeSheet() {
  if (!$('#sheet').classList.contains('on')) return;
  $('#sheet').classList.remove('on');
  $('#back').classList.remove('on');
  document.body.style.overflow = '';
  history.replaceState(null, '', `#${S.view}`);
}

// ---------- shell ----------
const VIEWS = { overview, tests: testsView, heatmap: heatmapView, effects: effectsView, clusters: clustersView, signatures: signaturesView };

function render(view, focus = false) {
  if (!VIEWS[view]) view = 'overview';
  S.view = view;
  const stage = $('#stage');
  stage.innerHTML = `<div class="view">${VIEWS[view]()}</div>`;
  $$('.dock button').forEach((b) => b.setAttribute('aria-current', b.dataset.view === view ? 'page' : 'false'));
  if (view === 'heatmap') requestAnimationFrame(drawHeat);
  if (focus) stage.focus({ preventScroll: true });
}

function route() {
  const raw = location.hash.slice(1);
  const [view, enc] = raw.split('/');
  render(VIEWS[view] ? view : 'overview');
  if (enc) {
    let id = null;
    try { id = decodeURIComponent(enc); } catch { id = null; }
    if (id && byId.has(id)) openTest(id, false);
  } else closeSheet();
}

const tipEl = $('#tip');
function showTip(html, x, y) {
  tipEl.innerHTML = html;
  tipEl.classList.add('on');
  const r = tipEl.getBoundingClientRect();
  const left = Math.min(window.innerWidth - r.width - 10, Math.max(10, x + 14));
  const top = y + r.height + 24 > window.innerHeight ? y - r.height - 12 : y + 16;
  tipEl.style.left = left + 'px';
  tipEl.style.top = Math.max(8, top) + 'px';
}
const hideTip = () => tipEl.classList.remove('on');
const tipHtml = (el) => { const k = el.dataset.tip; return TIPS[k] || esc(k); };

document.addEventListener('mouseover', (ev) => {
  const el = ev.target.closest('[data-tip]');
  if (el && el.dataset.tip) showTip(tipHtml(el), ev.clientX, ev.clientY);
  else if (!ev.target.closest('#heat, #histc')) hideTip();
});
document.addEventListener('focusin', (ev) => {
  const el = ev.target.closest('[data-tip]');
  if (el && el.dataset.tip) { const r = el.getBoundingClientRect(); showTip(tipHtml(el), r.left, r.bottom); } else hideTip();
});
document.addEventListener('mousemove', (ev) => {
  if (ev.target.id === 'heat') {
    const hit = heatHit(ev);
    if (!hit) { hideTip(); return; }
    if (hit.i < 0) { showTip(`<span class="t">${esc(split(hit.t.id)[1])}</span>${pill(hit.t.status)} score ${pct(hit.t.score)}`, ev.clientX, ev.clientY); return; }
    const r = runs[hit.i];
    if (!r) { hideTip(); return; }
    const c = hist[hit.t.id][hit.i];
    showTip(`<span class="t">${esc(split(hit.t.id)[1])}</span><span class="r"><span>run</span><span class="v">${esc(r.run_id)} #${r.attempt}</span></span><span class="r"><span>commit</span><span class="v">${esc(r.commit || 'unknown')}</span></span><span class="r"><span>runner</span><span class="v">${esc(r.os || '?')} / ${esc(r.job || '?')}</span></span><span class="r"><span>started</span><span class="v">${esc((r.started || 'unknown').replace('T', ' ').replace('Z', ''))}</span></span><span class="r"><span>result</span><span class="v">${esc(OUTCOME[c])}</span></span>${r.mass_failure ? '<span class="r"><span>outage run, set aside</span></span>' : ''}`, ev.clientX, ev.clientY);
  } else if (ev.target.id === 'histc' && ev.target._t) {
    const rect = ev.target.getBoundingClientRect();
    const i = Math.floor(((ev.clientX - rect.left) / rect.width) * runs.length);
    const r = runs[i];
    if (!r) return;
    const h = hist[ev.target._t.id];
    showTip(`<span class="r"><span>run</span><span class="v">${esc(r.run_id)} #${r.attempt}</span></span><span class="r"><span>commit</span><span class="v">${esc(r.commit || 'unknown')}</span></span><span class="r"><span>runner</span><span class="v">${esc(r.os || '?')}</span></span><span class="r"><span>started</span><span class="v">${esc((r.started || 'unknown').replace('T', ' ').replace('Z', ''))}</span></span><span class="r"><span>result</span><span class="v">${esc(OUTCOME[h ? h[i] : 'P'])}</span></span>`, ev.clientX, ev.clientY);
  }
});
document.addEventListener('mouseleave', hideTip);

document.addEventListener('click', (ev) => {
  const link = ev.target.closest('[data-test]');
  if (link) { hideTip(); openTest(link.dataset.test); return; }
  if (ev.target.closest('[data-close]') || ev.target.id === 'back') { closeSheet(); return; }
  if (ev.target.id === 'heat') {
    const hit = heatHit(ev);
    if (hit) { hideTip(); openTest(hit.t.id); }
    return;
  }
  const v = ev.target.closest('.dock button');
  if (v) { closeSheet(); location.hash = v.dataset.view; return; }
  const st = ev.target.closest('[data-status]');
  if (st) { S.status = st.dataset.status; render(S.view); return; }
  const so = ev.target.closest('[data-sort]');
  if (so) {
    const k = so.dataset.sort;
    S.sort = S.sort.key === k ? { key: k, dir: -S.sort.dir } : { key: k, dir: k === 'name' ? 1 : -1 };
    render(S.view);
    const again = $(`[data-sort="${k}"]`);
    if (again) again.focus();
    return;
  }
  const rw = ev.target.closest('[data-rows]');
  if (rw) { S.rows = Number(rw.dataset.rows); render(S.view); return; }
  const tipped = ev.target.closest('[data-tip]');
  if (tipped && (ev.pointerType === 'touch' || matchMedia('(hover: none)').matches)) showTip(tipHtml(tipped), ev.clientX, ev.clientY);
  else if (!tipped) hideTip();
});

document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') { if ($('#sheet').classList.contains('on')) closeSheet(); hideTip(); }
  if (ev.key === 'Tab' && $('#sheet').classList.contains('on')) {
    const f = $$('#sheet button, #sheet [tabindex="0"], #sheet summary');
    if (!f.length) return;
    if (ev.shiftKey && document.activeElement === f[0]) { ev.preventDefault(); f[f.length - 1].focus(); } else if (!ev.shiftKey && document.activeElement === f[f.length - 1]) { ev.preventDefault(); f[0].focus(); }
  }
  if (ev.key === '/' && document.activeElement.tagName !== 'INPUT') { ev.preventDefault(); $('#q').focus(); }
});

let qTimer = 0;
$('#q').addEventListener('input', (ev) => {
  clearTimeout(qTimer);
  qTimer = setTimeout(() => {
    S.q = ev.target.value;
    if (S.view === 'overview' && S.q) location.hash = 'tests';
    else render(S.view);
  }, 120);
});

const root = document.documentElement;
const store = { get() { try { return localStorage.getItem('fh-theme'); } catch { return null; } }, set(v) { try { localStorage.setItem('fh-theme', v); } catch { /* private mode */ } } };
const saved = store.get();
if (saved === 'light' || saved === 'dark') root.dataset.theme = saved;
$('#theme').addEventListener('click', () => {
  const dark = root.dataset.theme ? root.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  root.dataset.theme = dark ? 'light' : 'dark';
  store.set(root.dataset.theme);
  if (S.view === 'heatmap') drawHeat();
  const t = $('#histc');
  if (t && t._t) drawHist(t._t);
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (S.view === 'heatmap') drawHeat(); });
let rz = 0;
window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { if (S.view === 'heatmap') drawHeat(); const t = $('#histc'); if (t && t._t) drawHist(t._t); }, 120); });
window.addEventListener('hashchange', route);

$('#span').textContent = `${num(R.summary.runs)} runs · ${num(R.summary.tests)} tests`;
$('#foot').textContent = `flake-hunter ${R.tool.version} · prior Beta(${R.settings.prior_a}, ${R.settings.prior_b}) · ${num(R.input.records)} results from ${num(R.input.files)} files${R.input.skipped_files.length ? ` · ${pl(R.input.skipped_files.length, 'unreadable file')} skipped` : ''}`;
route();
window.__fh = { R, openTest, closeSheet, render, S };
root.dataset.ready = '1';
})();
