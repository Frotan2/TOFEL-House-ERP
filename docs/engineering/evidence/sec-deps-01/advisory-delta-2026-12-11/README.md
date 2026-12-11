# Advisory delta 2026-12-11 - orjson (PYSEC-2026-4403/4405/4406) and css-what (npm 1252497/1252498/1252499)

## Why this delta exists

Foundation runtime gate run **48721944371**, job **149770214145**, on
**bf870b41cdb843af31941abbef3a94377edd9b31** (PR #227), failed with:

```
STACK-ADVISORY-UNTRIAGED (matches=6; full set): py:orjson@3.11.9 PYSEC-2026-4403,
py:orjson@3.11.9 PYSEC-2026-4405, py:orjson@3.11.9 PYSEC-2026-4406,
npm:css-what 1252497, npm:css-what 1252498, npm:css-what 1252499
```

The advisory feeds moved after the last green run (2026-12-09, run 48230391227).
Neither finding was covered by the immutable 2026-09-23 register or any earlier
dated delta. This directory is the additive, dated record; the register is not
edited.

## Sources consulted (all fetched 2026-12-11)

| Source | Takeaway |
| --- | --- |
| `pypi.org/pypi/orjson/json` | Latest release 3.13.0; four PYSEC records with `fixed_in: []` - no fixed release exists. `PYSEC-2026-4404` (GHSA-gxwc-9pfr-x84p) affects only **3.12.0 and 3.13.0** per the GitHub advisory summary, which is why the gate did not flag it against the installed 3.11.9; it needs no disposition here and is recorded for completeness. |
| GitHub advisory API (`gh api /advisories/<id>`) | `GHSA-8w9h-qcf8-jg86` / `GHSA-xx49-6mph-j9xm` / `GHSA-x24x-6cph-g679` (orjson) and `GHSA-4x64-245j-54h4` / `GHSA-2xp8-p559-r942` / `GHSA-9j36-46c5-8qff` (css-what, medium) with CVE-2026-141401 / 141400 / 141399; all orjson GHSAs carry `severity: unknown`, no CVSS. |
| `registry.npmjs.org/-/npm/v1/security/advisories/bulk` (POST, css-what) | 1252497/1252498/1252499, moderate, installed 6.1.0, fixed 8.1.0. |
| CERT/CC VU#691395 interim guidance (via the advisory disclosures) | Keep JSON nesting **under 200 levels** while no upstream fix exists; validate dumps input; do not enable `OPT_SERIALIZE_NUMPY`. |
| Trail of Bits disclosure (via advisory text) | Move untrusted-input `loads` to a parser without the shared key cache (stdlib `json`); a supported fork (`meteorjson`) exists to 2027-05-31. |
| Pinned app sources at the matrix commits | frappe `988e54f3c4c291e2077a83809663f123731abe76` (v16.33.1), erpnext `4048fb70`, education `93bc7075`, hrms `a4768b44`, payments `cca07d9f` - tarballs from codeload, each file's git blob SHA-1 verified against the pinned tree before use. |

## orjson: what was patched and why it closes the findings

`orjson~=3.11.5` is a direct dependency of the pinned Frappe `pyproject.toml`
(line 54), resolving to the installed **3.11.9** (pins replay:
`advisory-delta-2026-10-09/python-pins-replay.txt` line 163).

Exhaustive `orjson.loads` inventory across all five pinned app trees
(tests excluded):

| Site | Input | Disposition action |
| --- | --- | --- |
| `frappe/app.py` `make_form_dict` | raw HTTP JSON request bodies, incl. guest endpoints | patched |
| `frappe/utils/data.py` `validate_json_string` | form/document value strings | patched |
| `frappe/utils/data.py` `parse_json` | form/document/API value strings | patched |
| `frappe/utils/__init__.py` `get_safe_filters` | desk/API request filters (`frappe/client.py`) | patched |
| `frappe/utils/__init__.py` `safe_json_loads` | ERPNext Serial No exclusion/batch settings | patched |
| `frappe/utils/safe_exec.py` `SAFE_ORJSON.loads` | Server Script inputs (no scripts defined by this product) | patched |
| `frappe/__init__.py` installed-apps global | DB global written by operators | left (operator-controlled keys) |
| `frappe/modules/import_file.py` module JSON | on-disk module files from pinned apps | left (trusted files) |
| `frappe/utils/__init__.py` `as_json` round-trips (3 sites) | internally built dicts, bench CLI only | left (internal keys) |
| `frappe/utils/__init__.py` `safe_json_loads` fallback | returns original string on parse failure | n/a |

"Patch" = `tools/foundation/secure_frappe_orjson.py`, byte-verified
(UPSTREAM_SHA256 -> REVIEWED_SHA256, anchor-count == 1 per edit, refuses any
other content):

| File | UPSTREAM sha256 | REVIEWED sha256 |
| --- | --- | --- |
| `frappe/app.py` | `1e910e76bcbf596dc708dbd4d8f682f6a6e37368971afcca5f4512efeaa845f9` | `628598eef755a2e6954ca4296540d2c5597bdbd0d547da1e9388e04be43bcf64` |
| `frappe/utils/data.py` | `432faeec793c21a62085e311979ac6201b31b1cc0cee9e7310b6d75053063d24` | `743ff72e2939f8677468c33bce2d4d76053c767797ed27c74851a7e3a2af7049` |
| `frappe/utils/__init__.py` | `38add6b24e51727c56002dbe84fc7bce7269aa606265813a2d44a896b7556d85` | `709766520b3ec88630dbceec983f5fd29a584ab3a444886cf2ecb2541e892464` |
| `frappe/utils/safe_exec.py` | `2a86cdc80f81b672b7babd2adb783213f0aa619f9229a6cff293c3cdfa35a1d5` | `0503d7f08b1788a6fc70a67bb9955a4b9749d57faeb6323fd4d6f4dc920745bf` |

Wiring (mirrors `secure_markdown.py`):

- `product/app.Dockerfile` - COPY into `/product`, RUN apply + `--verify`
  after the markdown/sidebar guards.
- `tools/native/run_native.py` - apply before build; `--verify` in the final
  integrity block; the reviewed frappe changed-file allowlist now reads
  `frappe/app.py`, `frappe/public/js/frappe/ui/sidebar/sidebar.js`,
  `frappe/utils/__init__.py`, `frappe/utils/data.py`,
  `frappe/utils/safe_exec.py`, `frappe/utils/weasyprint.py`, `pyproject.toml`.
- `tools/foundation/runtime_install.py` - apply before build, `--verify`
  after build (the same span `secure_markdown.py` uses).
- Path filters: `product-image.yml`, `native-lifecycle.yml`
  (`foundation-runtime.yml` already covers `tools/foundation/**` and
  `docs/engineering/evidence/sec-deps-01/**`).
- `.dockerignore` allowlist + `tests/foundation/test_product_packaging.py`
  COPY-source set.

### Disposition reasoning

- **PYSEC-2026-4403 -> MITIGATED.** The key cache is only poisoned through
  `orjson.loads`. Every attacker-influenced call site now parses with stdlib
  `json` (no shared cache), so a colliding key can no longer be injected into
  the cache that remaining trusted sites read. The remaining sites parse only
  operator/schema-controlled keys (table above).
- **PYSEC-2026-4405 -> NOT_REACHABLE.** The defect requires a *released*
  `memoryview` argument. No pinned call site passes a `memoryview` (grep:
  zero `memoryview` references in the pinned trees outside unrelated code),
  the script sandbox does not expose the `memoryview` builtin, and the
  product defines no Server Scripts. `SAFE_ORJSON.loads` is patched anyway as
  defense in depth.
- **PYSEC-2026-4406 -> MITIGATED.** The dumps-side defect needs nesting deep
  enough to exhaust reserved closing-bracket space. Every untrusted parse
  entry point now refuses nesting >= 200 levels (CERT/CC VU#691395 interim
  bound, `UNTRUSTED_JSON_MAX_DEPTH = 199`), so attacker-shaped input cannot
  reach `orjson.dumps` (response path: `frappe/utils/response.py`
  `orjson_dumps`) with a hostile depth. `OPT_SERIALIZE_NUMPY` is never used
  and no pinned app imports numpy. Residual (stated plainly): a System
  Manager Server Script that hand-builds >= 200-deep structures could still
  reach the dumps defect - this product defines no such scripts - and would
  require a future re-review if scripts are ever introduced.

## css-what: build-only chain

Verified in the pinned Frappe lockfiles (matrix-pinned `yarn.lock` sha256
`4e39da1b...`):

```
frappe package.json  cssnano ^5.0.0
  -> yarn.lock       postcss-svgo 5.1.0
    -> yarn.lock     svgo 2.8.0
      -> yarn.lock   css-select 4.3.0
        -> yarn.lock css-what 6.1.0   (advisories 1252497/1252498/1252499)
```

cssnano is the PostCSS minifier used by the provider-side asset build
(`bench build` / esbuild postcss toolchain) over pinned repository sources.
The product runtime never loads css-what: `product/web.cjs` imports only
Node builtins, the Desk server is Python, and customer startup restores
prebuilt assets without invoking a compiler (product/app.Dockerfile build
comment). No other pinned app lockfile contains css-what, so the reviewed
installed inventory is exactly `6.1.0`. All three advisories are fixed only
in 8.1.0 - a major bump across the pinned legacy consumer ranges - which is
the same "no forced major across legacy consumers" basis used by earlier
BUILD_ONLY records (glob 2026-12-06, minimatch 2026-12-01).

## Reassessment triggers

- Any orjson release with a non-empty `fixed_in` (re-check PyPI).
- Any pinned Frappe upgrade (`secure_frappe_orjson.py` refuses unreviewed
  bytes and forces re-anchoring).
- Any new `orjson.loads`/`orjson.dumps` call site in the pinned apps.
- Any change to the cssnano/svgo/css-select consumer graph or installed
  css-what version.
- Any decision to enable Server Scripts (would re-open the SAFE_ORJSON
  residual boundaries stated above).
