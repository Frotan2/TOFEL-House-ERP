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
