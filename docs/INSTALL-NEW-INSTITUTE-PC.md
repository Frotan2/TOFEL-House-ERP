# Install TOEFL House ERP on the institute computer

For a **new** computer. You need one file, **TOEFL-House-ERP-Setup-TEST.exe**,
and a backup disk: a second internal disk, or an external USB hard disk or SSD.

The computer needs Windows 10 or 11 (64-bit), at least 8 GB RAM, 30 GB free on
C:, an administrator account and internet during installation. Nothing else is
needed: no command window, keys, signing laptops or second person.

Use practice records only until step 5 is finished. Until then the ERP refuses
real business use.

## 1. Install

Double-click **TOEFL-House-ERP-Setup-TEST.exe**.
- If Windows shows "Windows protected your PC", click **More info → Run anyway**.
  This internal build has no paid publisher certificate. Setup checks the
  integrity of every file itself before it installs anything.
- Approve the Windows prompts and accept the Docker licence. Skip any Docker sign-in.
- If Windows asks to restart, restart and sign in. Setup continues by itself.

Setup is finished when the window says **TOEFL House ERP is ready**. The
**TOEFL House ERP** shortcut is on the desktop, and the ERP starts automatically
whenever you sign in.

## 2. First sign-in (the setup wizard)

1. In the ERP window, click **View Administrator Login** and note the password.
2. Sign in on the browser page that opened, as `Administrator`.
3. The setup wizard asks for the institute's details: language, country,
   time zone, currency and company name. It also asks for **your own name,
   email and password**. That account becomes the **Course Owner**.
4. Sign in again with your own Owner account. Use it, not Administrator, from now on.

## 3. Backups

1. Go to **Configuration → Backup & Recovery** and click **Create and save
   recovery kit**. Save the file on a USB stick and keep the stick away from the
   computer. Then save the backup settings and click **Turn backup On**.
2. In the ERP window click **Back Up Now** and choose the backup disk. Then click
   **Verify Backup**; it must say verified.

## 4. Single computer or network

**Single computer** is the standard, fully supported setup. Staff take turns on
this computer, each with their own account. You don't need to do anything.

Staff on other computers is optional. An IT person can set it up later with
**Private HTTPS** in the ERP window.

## 5. Activate for daily use

In the ERP window click **Activate for Daily Use**.

The button works after a verified backup from today. Enter the Course Owner
email and password, tick the confirmation and click **Activate**. The ERP checks
the installation and today's backup, and records who activated it. It then
opens ready for the institute's real records.

## Every day

- Double-click **TOEFL House ERP → Open / Start**. Each person signs in with
  their own account. **How to Use** opens the daily guide.
- Backups run automatically every night. Leave the computer on or asleep, with
  the backup disk connected. Each morning click **Verify Backup**.
- **Stop** shuts the ERP down safely. Your data stays.
- If something goes wrong, click **Check This PC → Copy Safe Support Status**
  and send that text to support.

**Never** run Setup again over a working installation, and never delete the
ERP's data. Keep the recovery kit and passwords off email and chat.
