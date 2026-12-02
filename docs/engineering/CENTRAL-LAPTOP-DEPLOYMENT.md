# Central laptop deployment (internal candidate)

Reuse one authorized x64 Windows laptop with at least 8 GB RAM (16 GB recommended), virtualization enabled, 30 GB free before Setup, and a dedicated backup disk. Do not erase Windows or install a second database on staff devices.

- Fresh internal Setup offers central server, staff shortcut, or cancel before payload extraction. Staff can simply open https://erp.toeflhouse.com/ instead of downloading Setup.
- Central setup checks the 30 GiB initial disk budget before extracting the large payload, displays actual verification progress, and uses the existing verified image and guarded installation workflow. Windows feature servicing and required restart precede vendor setup; WSL restart precedes Docker installation. Do not bypass Windows administrator or vendor license consent.
- After local installation and Owner setup, Connect Online Access opens a dedicated administrator form. It downloads the pinned Cloudflare release and validates its official SHA-256. Only an authorized operator can provide the secret token for the already configured TOEFL House tunnel. No token is bundled or sent to ERP. The setup tool does not log it; the official service may retain the token locally in Windows service configuration or OS audit records. Restrict access to the central PC and rotate the token after a test host is retired.
- The internal launcher starts in a compact owner view with Open / Start or Install, System health, Server power settings, and site-specific Backup / Online Access / Activate when needed. All guarded maintenance actions remain under Advanced settings and support.
- Server power settings is explicitly opt-in: creates a separate copy of the active Windows power plan, disables AC idle sleep/hibernate and supported laptop lid sleep, preserves battery settings and the original plan. Undo by selecting the old Windows plan. Failures attempt rollback. No auto-login or forced restart. Test the actual laptop lid and AC behavior before real use. Keep the laptop plugged in, ventilated, Windows user signed in and separate backup disk attached. Existing sign-in startup shortcut is reused.
- If another host is already connected to this tunnel, disconnect it before connecting this one. Do not install a second independent database behind the same tunnel.
- Access is deny-by-default at Cloudflare, then individual ERP authentication and role/branch checks. Do not grant everyone, bypass Access, expose local ports, or treat an installed service as proof of public readiness.

## Acceptance (must pass before real records)

1. Fresh Windows 10/11 x64 with no Docker/WSL: verify vendor signatures, feature reboot/resume, WSL restart/resume, Docker license and startup, app import and local login. Repeat with existing Docker, low RAM, limited disk, interrupted download, and partial existing data (preserve).
2. Staff shortcut: no UAC, payload extraction, Docker, registry changes or ERP data; shortcut exact HTTPS destination, repeated run idempotent, conflicting file preserved.
3. Connector: wrong token, missing local ERP, denied UAC, invalid checksum, existing service, cancelled dialog and interrupted connection fail safely. On approved disposable Windows host, verify correct token with dashboard Healthy; ensure no token in ERP logs/support output. Verify expiry/revocation, unauthorized user denial and two authorized role-limited accounts, live Socket.IO, CSRF, attachments and logout.
4. Restart and reconnect; test sleep, outage, daily encrypted backup and restore to isolated host; qualify actual staff devices.
5. Do not promote the internal prerelease until physical qualification and Owner approval. No changes to signed customer release or activation gates.

## Central PC health

The compact System health action runs a bounded, read-only check of local
service readiness, storage location, free disk space, local connector service,
and presence of a backup receipt. It never opens a tunnel, restarts an
intentionally stopped service, verifies an external login, claims a database
restore succeeded, or automatically repairs data. Advanced Check This PC
and Verify Backup remain available. Existing Compose restart policies and the
Windows sign-in launcher remain the recovery mechanisms for ordinary process
failures and signed-in restarts. No auto-login or independent forced repair.
