# Install TOEFL House ERP on the institute computer

**Optional Windows delivery only.** For the primary Linux server trial, use
[Linux deployment](LINUX-DEPLOYMENT.md). Do not apply Windows installation or
acceptance steps to Linux, or reinstall an existing site.

For one designated central computer without existing ERP data. A compatible
laptop, Mini PC or desktop may be used. Obtain the verified internal
**TOEFL-House-ERP-Setup.exe** from the [release index](https://github.com/Frotan2/TOFEL-House-ERP/releases),
a USB flash drive and a separate physical backup disk.

The computer needs 64-bit Windows 10 version 22H2 or Windows 11 version 23H2 or
newer, on an Intel or AMD processor with virtualization turned on, at least
8 GB RAM (16 GB recommended), 30 GiB free on the installation drive, an administrator account and internet during
installation. Setup checks hardware and required software and explains
anything missing. Set the Windows time zone to Kabul (UTC+04:30) in
Settings > Time & language > Date & time before the first backup. No
command window, separate dependency installation or signing laptops are needed.

Use practice records only until the last setup step is finished. Until then
the ERP refuses real business use.

## 1. Install

Obtain the Setup EXE from the institute's trusted GitHub build and confirm
the EXE's SHA-256 against its trusted build record before opening it.
Double-click **TOEFL-House-ERP-Setup.exe** on the designated central PC
and click **Install**. Setup handles required components and displays progress.
No installation type or feature selection is needed. Staff use a browser
and do not run Setup.

Both published internal installers require internet if WSL or Docker Desktop
is missing. Full Setup contains the ERP runtime, not the vendor installers.
Setup completes WSL before downloading Docker; interrupted vendor transfers
can resume during the same attempt when the server supports HTTP Range.
A new setup invocation may need to download them again. A supported 8 GB
central PC is required; a 4 GB staff PC should use the browser instead.

For internal institute use, prefer **TOEFL-House-ERP-Online-Setup.exe**
when published with its matching checksum. This small unsigned installer
downloads the exact CI-attested factory package and checks its SHA-256
and length before starting installation. It is not an authorized updater. If an existing managed installation is detected,
Setup offers to open the installed launcher without downloading or replacing files.
The larger Setup EXE is retained for support and recovery; staff do not need either installer.
- If Windows shows "Windows protected your PC", use **More info → Run anyway**
  only after confirming the file's origin and integrity. This internal build
  has no publisher certificate. Setup separately checks its embedded payload.
- Approve the Windows prompts and accept the Docker licence. Skip any Docker sign-in.
- If Windows asks to restart, restart and sign in. Setup continues by itself.

When installation finishes, the setup steps open by themselves. The
**TOEFL House ERP** shortcut is on the desktop, and the ERP starts automatically
whenever you sign in.

## 2. The four setup steps

Have a **USB flash drive** and the **backup disk** (a second internal disk, or
an external USB hard disk) ready.

1. **Institute and Owner.** Enter the institute's name, your name, your
   email and a password. This becomes the Owner account you sign in with.
2. **Recovery kit.** Choose a recovery passphrase (at least 16 characters,
   for example four or five words) and write it on paper. Save the recovery kit
   on the USB flash drive and keep it away from the computer.
3. **Backup disk.** Choose the backup disk and click **Back Up Now**. The first
   encrypted backup is made and checked. Afterwards it runs every night at 2:30.
4. **Activate.** Enter your Owner password once more, tick the confirmation and
   click **Activate**. The ERP checks the installation and today's backup,
   records who activated it, and enables local operational use subject to
   completed host acceptance and approved institute policies.

If you click **Later**, nothing is lost. Click **Activate for Daily Use** in the
ERP window (or **Open / Start**) to continue where you stopped.

## 3. Staff access and central computer operation

Create individual ERP accounts and assign approved roles and branch access.
Staff use a browser at the approved private HTTPS address, without installing
ERP or creating a separate database on their computers. For a verified build
that includes **Connect Online Access**, an authorized administrator connects
the designated host using the official Cloudflare tunnel credential, then
verifies the connection and allowed/denied users before distributing
`https://erp.toeflhouse.com/`. Do not share the tunnel credential or grant
public access. The existing **Private HTTPS** option is a separately managed
local-network deployment. For details and qualification requirements, see
[central deployment](engineering/CENTRAL-LAPTOP-DEPLOYMENT.md).

Keep the central computer plugged in, ventilated and signed in. Where present,
**Server power settings** offers a separate, reversible AC-only power plan.
Battery settings are retained. Test lid closure and restart on the actual host;
Windows sign-in is still required after restart. **System health** reports local
observations, not proof of online login or successful backup recovery.

## Every day

- Double-click **TOEFL House ERP → Open / Start**. Each person signs in with
  their own account. **How to Use** opens the daily guide.
- Backups are scheduled for 02:30 Kabul time. Leave the Windows user signed
  in, with the computer on or able to wake, Docker available and the backup
  disk connected. Each morning click **Verify Backup**. If verification fails,
  correct the reported problem and run **Back Up Now**.
- Use **Advanced settings and support** where available to access **Stop**,
  **Verify Backup**, **Check This PC** and **Copy Safe Support Status**. Stop
  safely shuts down ERP; stored data remains. Share only the safe status with
  authorized support.

If installation was interrupted before creating any local ERP data, opening
the same Setup again can resume the guarded installation. If there is existing
or partial site data, it opens the existing launcher or refuses safely.
Never reinstall over a working installation or delete ERP data. Use the
authenticated update procedure for an existing installation. Keep the
recovery kit and passwords off email and chat.
