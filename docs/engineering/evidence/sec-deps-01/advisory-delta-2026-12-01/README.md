# Minimatch escape advisory assessment (1 December 2026)

Production authorization remains REJECT. The 2026-09-23 register and every
earlier delta are unchanged.

[GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4)
(CVE-2026-140006, npm 1251034, moderate) says `minimatch.escape()` output can
match more or less than the literal input. It affects minimatch
`>=7.4.0, <=11.0.7`; the first fix is 11.0.8. The advisory was published at
2026-12-01T18:06Z. Foundation runtime
[46735490757](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46735490757)
on `9d2c2a86d6be96c2acc25f3aa54016f08de2c770` failed closed on it, together
with five other new advisories. Those five (ws, websocket-driver, terser) are
**fixed by real lock uplifts**, not dispositions; see
`../npm-advisory-remediation-2026-12-01/README.md`.

## Why this one advisory is a disposition and not an uplift

The matching installed copies sit in consumer ranges that cannot reach 11.0.8
without a major-version change of the consumer's dependency:

| Installed | Overlay | Consumer chain (pinned lock) |
|---|---|---|
| 9.0.3 | Education frontend | `glob` 10.3.10 ← `sucrase` (Tailwind config loader) |
| 10.2.6 | ERPNext banking | `eslint`, `@eslint/config-array`, `@typescript-eslint/typescript-estree` |
| 10.2.6 | HRMS frontend | `glob` 11.1.0 ← `workbox-build` (service-worker generation) |

The 3.1.2, 3.1.5 and 5.1.9 copies are below 7.4.0 and are not affected.

The reachability class is the same one that the
[2026-10-31 delta](../advisory-delta-2026-10-31/README.md) established for
GHSA-g3hv-75wg-m249 in the same package and the same copies:

- Every consumer is a provider-side asset build or lint tool. Each runs on
  repository-owned source with fixed patterns. No student or staff input ever
  reaches `minimatch.escape()` or a glob pattern.
- Pinned Frappe 988e54f3 realtime executes a transitive production graph with
  neither glob nor minimatch. `tools/native/security_acceptance.py` resolves
  that installed graph and fails Native acceptance if either package enters it.
- Product ingress `product/web.cjs` imports only `node:http` and
  `node:child_process`.

Only this advisory ID and its verified aliases (`CVE-2026-140006`, `1251034`)
receive a `BUILD_ONLY` record. This is build-tool reachability analysis, not
a patched-version claim. It must be reassessed if the runtime graph, ingress
imports, consumers or build-input trust change, or when the pinned consumers
accept a patched minimatch line. The record does not authorize deployment,
previously built binaries or any other advisory.
