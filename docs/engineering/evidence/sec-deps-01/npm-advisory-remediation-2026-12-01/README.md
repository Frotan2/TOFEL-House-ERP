# npm advisory remediation 2026-12-01: cross-spawn, engine.io, react-router

## Basis

Foundation runtime run `46712827447` (push `818127c`, branch
`arena/a095c2ca-tofel-house-erp`) failed the fail-closed SEC-DEPS-01 gate:

```
STACK-ADVISORY-UNTRIAGED (matches=4; full set):
npm:cross-spawn 1250823, npm:engine.io 1250824, npm:react-router 1250825,
npm:react-router 1250827
```

`Foundation contract tests` passed in the same run, so the failure is
exclusively the dependency-advisory gate: four newly published GitHub/npm
advisory ids that postdate the 2026-09-23 disposition register and every
earlier dated delta. Per the 2026-10-24 precedent
(`../npm-advisory-remediation-2026-10-24/README.md`), new advisories with a
published patched release inside the existing dependency ranges are removed by
raising the reviewed lock overlays, not by adding triage labels.

## Findings and remediation

`npm-advisory-bulk-vulnerable-versions.json` is the live npm bulk advisory
response for the exact installed baseline versions
(cross-spawn 7.0.3/7.0.6, engine.io 6.6.11, react-router 8.4.0). It contains
the four new advisories plus `npm 1104664` (GHSA-3xgq-45jj-v275, cross-spawn
ReDoS), which was already dispositioned `BUILD_ONLY` in the immutable
2026-09-23 register and is not part of this remediation.

| Package | npm id | GHSA | Severity | Vulnerable range | Installed copies | Patched release applied |
| --- | --- | --- | --- | --- | --- | --- |
| cross-spawn | 1250823 | GHSA-ghv9-86vm-4v8m | critical | `>=7.0.0 <7.1.0` | education frontend 7.0.3; HRMS frontend 7.0.6; banking frontend 7.0.6 | 7.1.0 |
| engine.io | 1250824 | GHSA-v775-f652-7rv6 | high | `<6.6.12` | Frappe realtime root 6.6.11 | 6.6.12 |
| react-router | 1250825 | GHSA-2rq8-3rm6-2w8f | high | `>=8.0.0 <8.5.1` | banking frontend 8.4.0 | 8.5.1 |
| react-router | 1250827 | GHSA-qhgm-jj2j-75wj | high | `>=8.0.0 <8.5.1` | banking frontend 8.4.0 | 8.5.1 |

- **cross-spawn 7.1.0** (npm 1250823): command injection on Windows when
  spawning batch files (CWE-78). The base register already classifies the
  package's only runtime consumer class as build tooling
  (`BUILD_ONLY`: "consumed by one-shot esbuild/vite production bundle over
  repository-owned source; no runtime import path"), and a patched release
  exists, so every reviewed lock resolves cross-spawn to 7.1.0 instead of
  relying on that disposition. Dependencies (`path-key ^3.1.0`,
  `shebang-command ^2.0.0`, `which ^2.0.1`) and engines (`node >= 8`) are
  identical to 7.0.3/7.0.6, so no other graph entry changes.
- **engine.io 6.6.12** (npm 1250824): Socket.IO Engine.IO denial of service via
  an unhandled upgrade error (CWE-248). engine.io is the production realtime
  edge, so this copy is runtime-reachable: the reviewed realtime overlay pins
  the resolution to 6.6.12 and `manifest.json` raises `fixed_minimums.engine.io`
  from 6.6.7 to 6.6.12, keeping the post-install verification fail-closed at
  the new floor. Dependencies and engines are identical to 6.6.11.
- **react-router 8.5.1** (npm 1250825/1250827): unauthenticated SSR
  route-manifest expansion denial of service (CWE-400/CWE-407) and prototype
  pollution via the vendored turbo-stream deserializer (CWE-1321). The banking
  frontend lock resolves `react-router@^8.3.0` to 8.5.1, which is inside the
  existing caret range. Dependencies (`@remix-run/route-pattern ^0.22.1`,
  `cookie-es ^3.1.1`) and engines (`node >= 22.22.0`, unchanged from 8.4.0)
  are identical, and the banking tree already resolves react 19.3.0, satisfying
  the unchanged peer range `react >= 19.2.7`.

### Files changed

- `tools/foundation/education-locks/frontend/yarn.lock`: cross-spawn 7.0.3 → 7.1.0.
- `tools/foundation/hrms-locks/frontend/yarn.lock`: cross-spawn 7.0.6 → 7.1.0.
- `tools/foundation/banking-locks/banking/yarn.lock`: cross-spawn 7.0.6 → 7.1.0,
  react-router 8.4.0 → 8.5.1.
- `tools/foundation/realtime-locks/package.json` + `yarn.lock`: engine.io
  resolution 6.6.11 → 6.6.12 (frozen install).
- Each overlay `manifest.json`: refreshed `security_sha256` digests, purpose
  note with the npm advisory ids and GHSAs; realtime `fixed_minimums.engine.io`
  raised to 6.6.12.

No `package.json` dependency or engine constraint changed in any shipped
application; every uplift stays inside the reviewed Yarn 1.22.22 frozen
ranges, matching the 2026-10-24 uplift rules.

## Verification status

- OFFLINE CONTRACTS (VERIFIED PASS, local, this revision): the dated pin
  contract `tests/security/test_npm_advisory_pins_2026_12_01.py` plus the
  existing overlay integrity/fail-closed suites
  (`tests/security/test_realtime_locks_2026_10_18.py`,
  `tests/security/test_security_locks.py`,
  `tests/security/test_education_locks_2026_10_17.py`,
  `tests/security/test_npm_advisory_pins_2026_10_24.py`) pass.
- RUNTIME AUDIT (pending at write time): Foundation runtime must re-run the
  `audit_stack.py` bulk advisory audit on this exact revision and report zero
  untriaged matches. The four npm ids above must no longer appear anywhere in
  the audit annotations or the job summary.
- RELEASE GATE (pending): the exact-source-revision product image gate
  ("Require release checks on the same source revision") stays blocked until
  the rerun Foundation runtime (and native lifecycle on the same revision)
  succeed; qualification is then obtained on the same commit per the release
  process. No gate, disposition, or check was relaxed in this change.

### First-review outcome (recorded 2026-12-01)

Foundation runtime 46725802710 on `c4d48adc97a9dd93224426d8e9c865fd403d3e2e`
succeeded with zero untriaged matches; Owned suite 46725802454/46725817714 and
Native lifecycle 46725802639 succeeded on the same revision. PR #202 then
merged as `9d2c2a86d6be96c2acc25f3aa54016f08de2c770` (tree-identical to
`c4d48ad`).

## Second review — six advisories published later on 2026-12-01

Foundation runtime
[46735490757](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46735490757)
on the integrated candidate `9d2c2a8` failed closed again:
`STACK-ADVISORY-UNTRIAGED (matches=6)` — npm:minimatch 1251034, npm:terser
1251040, npm:websocket-driver 1251024/1251025/1251026, npm:ws 1251030. All six
GitHub advisories were published between 18:06 and 18:35 UTC that day. Product
image 46735490635 passed every acceptance stage and then failed only at
"Require release checks on the same source revision", because Foundation was
red. Owned suite, Native lifecycle and Windows customer package smoke were
green on `9d2c2a8`.

| npm id | GHSA | Package | Installed | Vulnerable | Resolution |
|---|---|---|---|---|---|
| 1251030 | GHSA-37g9-w4hg-h9qr (high) | ws | 8.21.3 | >=8.0.0 <8.23.0 | resolution 8.23.1 in all five overlays |
| 1251025 | GHSA-v36f-rjg3-3v46 (critical) | websocket-driver | 0.7.5 | <0.8.0 | 0.8.3 (HRMS frontend) |
| 1251024 | GHSA-c4gv-fww2-jp3r (high) | websocket-driver | 0.7.5 | <0.8.0 | 0.8.3 |
| 1251026 | GHSA-9g4r-f5gq-qjrr (high) | websocket-driver | 0.7.5 | <0.8.0 | 0.8.3 |
| 1251040 | GHSA-6jpm-p5cq-9q44 (moderate) | terser | 5.51.2 | >=5.0.0 <5.51.3 | 5.51.4 (HRMS frontend) |
| 1251034 | GHSA-c859-jr93-m5j4 (moderate) | minimatch | 9.0.3, 10.2.6 | >=7.4.0 <=11.0.7 | no in-range release; `advisory-delta-2026-12-01` BUILD_ONLY |

websocket-driver 0.8.3 also clears npm 1251046/1251047 (GHSA-7487-9gcw-9w8w,
GHSA-v674-7268-hvqh, first patched 0.8.1), which the hosted audit had not yet
indexed. It raises the `websocket-extensions` floor to >=0.2.0, which resolves
0.3.0 in place of 0.1.4. ws 8.23.1 is the 8.23.0 security fix plus upstream
frame/header validation fixes.

### How the locks were produced

The locks were not hand-edited. Real Yarn 1.22.22 regenerated them from the
reviewed `package.json` files. The terser and websocket-driver entries were
removed so Yarn re-resolved them inside their declared ranges (`^5.17.4`,
`>=0.5.1`). For the sandbox only, the realtime lock's `registry.yarnpkg.com`
host was rewritten to `registry.npmjs.org`. The committed realtime lock keeps
the upstream host. The resulting diffs are exactly:

- ws entry (all five overlays): `ws@8.23.1, <existing ranges>` 8.23.1, sha1
  `7e32c1948f0a77872fa2fd0580970683986b5fdc`;
- HRMS frontend only: terser 5.51.4 (`b3874fdb…`), websocket-driver 0.8.3
  (`02a073a3…`), websocket-extensions 0.3.0 (`c91b2cf9…`).

`yarn install --frozen-lockfile --ignore-scripts` on every final overlay then
succeeded without modifying the lock. It installed a single copy of
each patched package (ws 8.23.1 everywhere; terser 5.51.4, websocket-driver
0.8.3 and websocket-extensions 0.3.0 in the HRMS frontend). Engines are
unchanged or broader (`ws` node >=10.0.0, terser >=10, websocket-driver
>=0.10.0).

Other consequential pins refreshed: every overlay `manifest.json`
`security_sha256` value with a dated purpose note; realtime
`fixed_minimums.ws` 8.21.0 → 8.23.0, so `secure_realtime.py` now refuses an
installed 8.21.3; `secure_deepmerge.EDUCATION_WITHOUT_DEEPMERGE` for the new
Education lock. A repository-wide search for the old digests found no other
pins.

### Local gate replay (sandbox, not hosted evidence)

A bulk advisory query over every package version in the five final overlay
locks (1342 packages, 1636 versions) returned 101 matches. The SEC-DEPS-01
loader (register plus all deltas) covers all of them: 100 closed, plus the
existing owner-open showdown `BROWSER_SELF_DENIAL` record, which the green
Foundation run on `c4d48ad` already reported. There were **0 untriaged**. This
replay covers only the overlay trees. The hosted Foundation audit of the
whole stack remains the gate. The before/after responses are in
`npm-advisory-bulk-second-review.json`.

### Verification status (second review)

- OFFLINE CONTRACTS: see `tests/security/test_npm_advisory_pins_2026_12_01.py`
  (`SecondReviewPinTests`) and the updated exact-pin suites.
- HOSTED: Foundation runtime, Native lifecycle, Owned suite, Windows customer
  package smoke and Product image must all pass on the resulting single
  revision. Earlier green runs on `c4d48ad`/`9d2c2a8` do not qualify it.
- Production authorization remains REJECT / NO-GO.
