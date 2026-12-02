# Python resolver drift: holidays 0.110 (1 December 2026)

Production authorization remains REJECT. No security disposition, financial
policy or acceptance gate changed.

## What failed

PR #204 merged into `improve/central-laptop-installation` as
`e850336ee1a9277066f240ddec4420df2545546a`. Its tree is identical to
`b3efb9c`, which was green on Owned suite, Native lifecycle and Foundation
runtime about an hour earlier. On `e850336` three workflows went red, all
with the same cause:

| Workflow | Run | Failed step | Evidence |
|---|---|---|---|
| Native lifecycle | 46777519997 | `pip-check` | `The package frappe requires python-dateutil~=2.9.0.post0, but 4.0.0 is installed` |
| Foundation runtime | 46777519927 | `python-dependency-check` | `uv pip check` exit 1 |
| Product image | 46777519963 | Build application image | the build's `uv pip check` after `bench get-app` |

Owned suite (46777519915 / 46777526629) and Windows customer package smoke
(46777519917) passed on the same SHA.

## Root cause

- `holidays` **0.110** was uploaded to PyPI at **2026-12-01T21:45:58Z**, just
  before these runs started. Its `requires_dist` moved to
  `python-dateutil<5,>=4`. Every earlier stable release (0.106 to 0.109)
  required `python-dateutil<3,>=2.9.0.post0`.
- ERPNext `4048fb70` declares `holidays~=0.87`. Frappe `988e54f3` declares
  `python-dateutil~=2.9.0.post0`.
- Bench 5.31.0 installs each app with a separate `uv pip install -e <app>`
  (`bench/app.py` `install_app`, or `pip install -e` without uv). The ERPNext
  resolve therefore picked holidays 0.110 and upgraded python-dateutil to
  4.0.0 over Frappe's pin. The fail-closed `pip check` correctly refused the
  environment.

python-dateutil 4.0.0 itself dates from 2026-11-01. The new event was only the
holidays release. Our commit did not cause the failure.

## Local reproduction (pinned uv 0.11.6, `uv pip compile --python-version 3.14`)

| ERPNext get-app resolve | holidays | python-dateutil |
|---|---|---|
| `--exclude-newer 2026-12-01T21:40:00Z` | 0.109 | 2.9.0.post0 |
| current PyPI, unconstrained (what CI hit) | 0.110 | 4.0.0 (conflicts with Frappe) |
| current PyPI, `-c tools/foundation/python-constraints.txt` | 0.109 | 2.9.0.post0 |

With the constraint, the whole declared stack (Frappe + ERPNext + Payments
pyprojects at the pinned commits) resolves coherently: 155 pins, holidays
0.109, python-dateutil 2.9.0.post0.

A sweep then checked every package that ERPNext (19) or Payments (7)
newly introduces on top of Frappe's installed set. Each version that a fresh
resolve would choose was tested against Frappe's installed versions held
fixed. Only two conflicted:

- `holidays` 0.110: the failure above, now constrained.
- `pdfplumber` 0.11.11 (`Pillow>=13.0.0`, uploaded 2026-11-21): benign and
  already proven in CI. The reviewed `secure_frappe_python.py` overlay raises
  Frappe to `Pillow~=13.0.0` and installs Pillow 13.0.0, and the green runs on
  `c4d48ad` and `b3efb9c` resolved it.

Payments introduces no conflict.

## Fix

`tools/foundation/python-constraints.txt` contains exactly one reviewed pin,
`holidays==0.109` (wheel sha256
`7d39c910167116d41fa6aae18d5e72b4541700cdd37743d799c83db3419201b0`). It is
exported as both `UV_CONSTRAINT` and `PIP_CONSTRAINT` in:

- `tools/native/run_native.py` (Native lifecycle environment);
- `tools/foundation/runtime_install.py` (Foundation runtime environment);
- `product/app.Dockerfile`: copied to `/product/python-constraints.txt`, with
  `ENV` set in the builder stage before `bench init`. The runtime stage does
  not inherit the setting.

A constraint narrows resolution only. It never installs a package, does not
touch Frappe's own python-dateutil pin, and leaves every `uv pip check`
mandatory. The file is in the `.dockerignore` allowlist, the audited
Dockerfile COPY set (`test_product_packaging`) and the Native and Product image
path filters. Foundation already watches `tools/foundation/**`.
`tests/foundation/test_python_resolver_constraints_2026_12_01.py` enforces the
exact-pin-only content, the absence of any dateutil override, and the wiring and
pip-check pairing on all three paths. A mutation run confirmed each guard fails
when its wiring is removed.

## Exit

Remove the pin once the pinned ERPNext or Frappe revision is reviewed against a
holidays/python-dateutil 4 combination that passes `pip check`. Do not raise it
by editing this file alone.

## Still required

All five same-revision workflows must pass on the resulting release-branch
SHA. Earlier green runs on `b3efb9c` or `e850336` do not qualify it.
