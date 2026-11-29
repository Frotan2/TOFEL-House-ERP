# Install TOEFL House ERP on the institute computer

For a **new** computer. You need one file, **TOEFL-House-ERP-Setup-TEST.exe**,
a USB flash drive and a backup disk: a second internal disk, or an external
USB hard disk or SSD.

The computer needs 64-bit Windows 10 version 22H2 or Windows 11 version 23H2 or
newer, on an Intel or AMD processor with virtualization turned on, at least
8 GB RAM, 30 GB free on C:, an administrator account and internet during
installation. Setup checks hardware and required software and explains
anything missing. Set the Windows time zone to Kabul (UTC+04:30) in
Settings > Time & language > Date & time before the first backup. No
command window, separate dependency installation or signing laptops are needed.

Use practice records only until the last setup step is finished. Until then
the ERP refuses real business use.

## 1. Install

Obtain the Setup EXE from the institute's trusted GitHub build and confirm
the EXE's SHA-256 against its trusted build record before opening it.
Double-click **TOEFL-House-ERP-Setup-TEST.exe**.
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
   records who activated it, and opens ready for real records.

If you click **Later**, nothing is lost. Click **Activate for Daily Use** in the
ERP window (or **Open / Start**) to continue where you stopped.

Staff work on this computer, each with their own account, which the Owner adds
in the ERP. Other computers on the network are optional. An IT person can set
them up later with **Private HTTPS**.

## Every day

- Double-click **TOEFL House ERP → Open / Start**. Each person signs in with
  their own account. **How to Use** opens the daily guide.
- Backups are scheduled for 02:30 Kabul time. Leave the Windows user signed
  in, with the computer on or able to wake, Docker available and the backup
  disk connected. Each morning click **Verify Backup**. If verification fails,
  correct the reported problem and run **Back Up Now**.
- **Stop** shuts the ERP down safely. Your data stays.
- If something goes wrong, click **Check This PC → Copy Safe Support Status**
  and send that text to support.

If installation was interrupted before creating any local ERP data, opening
the same Setup again can resume the guarded installation. If there is existing
or partial site data, it opens the existing launcher or refuses safely.
Never reinstall over a working installation or delete ERP data. Use the
authenticated update procedure for an existing installation. Keep the
recovery kit and passwords off email and chat.
