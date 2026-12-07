# Documentation and release authority

**Documentation language:** English is the canonical interface and reference
language. Maintained Dari operator guides are localized supporting instructions;
English control labels are retained so operators can identify the same actions.
Approved legal names and immutable identifiers may retain their original script.

## Current operating model

The current engineering delivery target is one dedicated Ubuntu LTS server
with the qualified Docker Compose stack and authorized browser-only staff
access. Follow [owner-controlled local installation](LINUX-OWNER-INSTALL.md) or
[automated Linux installation](LINUX-AUTOMATED-INSTALL.md), and
[Linux deployment](LINUX-DEPLOYMENT.md) for a disposable synthetic trial. The actual host, access path and recovery ceremony remain
unqualified until independently evidenced. The Owner's historical
Windows/Tailscale deployment decisions are preserved; changing a live site,
choosing hosting or authorizing production requires separate approval.

The optional Windows Setup EXE is a separate internal delivery/maintenance
channel, not the Linux installation procedure. Do not mix platform receipts,
installation instructions or acceptance results. Until successful platform
acceptance and authorized activation, the site refuses real operational use.
An unsigned TEST artifact, passing CI or historical release decision is not
proof of physical-host acceptance. Signed updates and emergency recovery
have separate authorization rules.

## Sources of truth

| Question | Authoritative source |
| --- | --- |
| Installed behavior and state | Exact installed build, server-enforced native schema, guarded application code and local activation status |
| Owner-approved business policies | `docs/owner-decisions.json` and explicitly approved superseding decisions |
| Fresh installation | [Owner-controlled local installation](LINUX-OWNER-INSTALL.md), [Automated Linux installation](LINUX-AUTOMATED-INSTALL.md) and [Linux deployment](LINUX-DEPLOYMENT.md) (synthetic only); optional Windows: [New institute PC](INSTALL-NEW-INSTITUTE-PC.md) and [Customer delivery](CUSTOMER-DELIVERY.md) |
| Daily operation | [Daily use guide](../product/windows/DAILY%20USE%20GUIDE.txt) and [Owner handbook](../product/windows/OWNER%20HANDBOOK.txt) |
| Existing installations | [Customer updates](CUSTOMER-UPDATES.md); preserve site, credentials, database volumes and backups |
| Engineering release evidence | Exact-head GitHub Actions results and independent acceptance of the selected platform; never a dated status claim |

## Maintained reading path

**Linux administrator — start here:** [Owner-controlled local installation](LINUX-OWNER-INSTALL.md), [Automated Linux installation](LINUX-AUTOMATED-INSTALL.md), [Linux deployment](LINUX-DEPLOYMENT.md) and [production readiness checklist](PRODUCTION-READINESS.md).

**Optional Windows operator — start here:** [New institute computer installation](INSTALL-NEW-INSTITUTE-PC.md),
[Owner Handbook](../product/windows/OWNER%20HANDBOOK.txt),
[Daily Use Guide](../product/windows/DAILY%20USE%20GUIDE.txt),
[Customer delivery](CUSTOMER-DELIVERY.md), and
[Customer updates](CUSTOMER-UPDATES.md).

**Engineering:** [Product and native ownership](PRODUCT.md),
[Architecture decisions](DECISIONS.md),
[Configuration plane](CONFIGURATION-PLANE.md),
[Opening balances and migration](OPENING-BALANCES-MIGRATION.md),
[Role-based work desks](ROLE-DESKS.md),
[Academic assessment](ACADEMIC-ASSESSMENT.md),
[Class operations](CLASS-OPERATIONS.md),
[Placement specification](PLACEMENT-SPEC.md),
and [Integration contracts](engineering/INTEGRATION-CONTRACTS.md).

**Engineering acceptance reference (not operator instructions):** [Release candidate scope](engineering/RELEASE-CANDIDATE.md),
[Acceptance criteria](engineering/ACCEPTANCE.md),
[Acceptance matrix](engineering/ACCEPTANCE-MATRIX.md),
[Owner no-code setup](engineering/CUSTOMER-NO-CODE-OPERATING-SETUP.md),
[Customer delivery requirements](engineering/SINGLE-FILE-CUSTOMER-DELIVERY.md),
and [Safe updates](engineering/SAFE-UPDATES.md).
The candidate scope/matrix may include dated baseline findings: **the current
release decision must be recomputed from the actual installed build and
exact-head evidence**, never copied from a dated matrix.

## Historical engineering records (not customer instructions)

Dated reports under `docs/engineering/*-20*.md` and evidence under
`docs/engineering/evidence/` document experiments, adversarial findings,
prior release candidates, and reproducible security/finance checks. They
are retained for provenance and independent review, **not** interpreted as
the live Owner database or as a description of the latest branch head.
In particular, references to legacy migrations, imported cohorts, old prices
or synthetic invoices do **not** imply that this institute has any historical
ERP records. The fresh customer package must contain **zero** student,
enrollment, attendance, invoice, payment, salary, grading and demo records.

Do not delete the underlying audit evidence, Git history, security regression
fixtures, migration compatibility code or recovery protocols merely to make
the repository appear short. Remove or consolidate only content with verified
replacement coverage and verified absence of runtime/test references.

## Editorial and implementation standards

**Product independence and privacy.** Published documentation, packaged guides,
interface strings, examples and source comments must describe the product,
not the development conversation. Use generic device classes and supported
requirements rather than personal device brands, local account names, personal
paths, assistant names, chat excerpts or session-specific instructions. Record
business decisions as approved, versioned requirements, not quotations from
informal correspondence. Historical evidence may retain necessary technical
facts, exact source revisions and test results, with identifiers minimized and
provenance distinguished from independent verification. Do not silently convert
historical results into current release status.

**Release consistency.** Operator manuals link to the trusted release index
instead of embedding outdated installer URLs, hashes or build dates. A physical
acceptance record identifies its own exact release and checksum. Candidate-only
features must be labeled until the installed release is independently qualified.
The packaging process uses an explicit maintained source for each operator guide;
it must not discover a historical engineering report by filename pattern.

1. **One purpose per guide.** Write current behavior and bounded limitations;
   do not append dated status updates or contradictory progress diaries to
   customer-facing manuals.
2. **Operational truth before aspiration.** Explicitly distinguish designed,
   implemented, statically tested, native-integration tested, Windows-accepted,
   and production-authorized features.
3. **No fake business history.** Test data belongs only in disposable fixtures
   and isolated acceptance environments, never in customer initial datasets.
4. **No code for ordinary policies.** Customer workflows use forms, numeric
   inputs, controlled choices and reviewed effective dates; internal JSON and
   identifiers must not be exposed as mandatory operator steps.
5. **Native financial and academic authorities.** Do not create parallel
   ledgers or rewrite submitted financial records or earlier grade snapshots.
6. **Traceable changes.** Source edits require focused regression tests,
   exact-head checks and review; do not force-update `main` or clear the
   production hold to hide a failing gate.
7. **No invented facts.** Do not invent staff email addresses, classrooms,
   stock balances, signed installers, physical restore results, timestamps,
   financial amounts or success metrics.

For documentation defects, update the authoritative guide and the
regression contract rather than adding a new dated report that restates it.
