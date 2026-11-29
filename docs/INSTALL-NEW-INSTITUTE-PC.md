# Install and start TOEFL House ERP on the institute computer

For a **new** computer with no previous TOEFL House ERP. No update or migration
steps apply. Three short sessions: **prepare keys**, **install**, **activate**.

**Do not enter real students, payments or salaries until Session 3 succeeds.**
Until then the ERP refuses real operation by design.

| Item | Value |
| --- | --- |
| Installer download (sign in to GitHub) | [TOEFL-House-ERP-Offline-Setup-TEST-fbe4ec8…](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46160509937/artifacts/15270638125). Available until 26 Feb 2027; keep a copy on a USB stick. |
| Correct SHA-256 of `TOEFL-House-ERP-Setup-TEST.exe` | `df35bca8c70ba64f440d63606b33da176c3e70c862bb09b85a1ebeaf6da765d9` ([GitHub confirmation](https://github.com/Frotan2/TOFEL-House-ERP/attestations/73481776)) |
| Source revision | `fbe4ec8f4280e240bb4e34daa26506186a54acf7` |

**You need:**
- **The ERP computer:**
  - Windows 10 or 11, 64-bit, with at least 8 GB RAM and 30 GB free on C:.
  - A Windows account that is an administrator.
  - Internet during installation.
- **A backup disk** that stays connected. Use a second internal disk, or an
  external USB hard disk or SSD. A flash stick is not accepted.
- **Two other laptops:** one for the **Course Owner** and one for the **General Manager**.
- **Two USB sticks:** one each for the Owner and the General Manager.

**One computer only (default).** The ERP accepts connections only from its own
computer, so staff take turns on the ERP computer, each with their own account.
No network, firewall or certificate setup is needed. If staff must use other
computers, see "Optional" at the end.

---

## Session 1: Prepare the two signing laptops (15 minutes each)

The Course Owner and the General Manager each do this on **their own** laptop,
never on the ERP computer.

1. Open **Windows PowerShell** from the Start menu. Paste this, press Enter, and
   approve any prompts:

   ```
   winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements; winget install -e --id Git.Git --accept-source-agreements --accept-package-agreements
   ```

   **Owner only:** also run this line, which installs Kleopatra for the backup key:

   ```
   winget install -e --id GnuPG.Gpg4win --accept-source-agreements --accept-package-agreements
   ```
2. Create your signing key. Paste this line and type a passphrase twice when
   asked:

   ```
   & "C:\Program Files\Git\usr\bin\openssl.exe" genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -aes-256-cbc -out "$HOME\Desktop\toefl-signing-key.pem"
   ```

   Move `toefl-signing-key.pem` from the Desktop to **your own USB stick**.
   Never give it or the passphrase to anyone.
3. **Owner only:** create the backup recovery key.
   - Open **Kleopatra → File → New OpenPGP Key Pair**. Enter your name and
     email, and set a passphrase.
   - Right-click the new key → **Export**. Save `recovery-public.asc` to your USB stick.
   - Right-click the key → **Backup Secret Keys**. Save a copy to your USB
     stick, and a second copy to another USB stick kept in a different safe
     place. **Without it, backups can never be restored.**

## Session 2: Install on the ERP computer (about 1–2 hours, mostly waiting)

1. Download and unzip the installer. Open the folder that contains
   `TOEFL-House-ERP-Setup-TEST.exe`, type `powershell` in the File Explorer
   address bar and press Enter. In the window that opens, paste:

   ```
   Get-FileHash .\TOEFL-House-ERP-Setup-TEST.exe
   ```

   The result must match the SHA-256 in the table above. Capital letters do not
   matter. **If it differs, stop.**
2. In the same window, paste the line below. It lets this internal build run,
   because it has no paid code-signing certificate:

   ```
   Unblock-File .\TOEFL-House-ERP-Setup-TEST.exe; Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force
   ```
3. Double-click `TOEFL-House-ERP-Setup-TEST.exe`.
   - Approve the Windows prompt and accept the Docker licence. Skip any Docker sign-in.
   - If Windows asks to restart, restart and sign in again. Setup continues by itself.
   - It is finished when the window says "TOEFL House ERP is ready. Opening in
     your browser." A **TOEFL House ERP** shortcut is then on the desktop, and
     the ERP starts automatically whenever you sign in.
4. **First sign-in.**
   - In the ERP window, click **View Administrator Login** and note the password.
   - Sign in at `http://127.0.0.1:8000/` as `Administrator`.
   - In the setup wizard, choose English, Afghanistan, Asia/Kabul and AFN, then
     enter your own name, email and password and the institute's company name.
5. **Protect Administrator and create the Owner.**
   - Go to **User list → Administrator → Change Password**, set a new password
     and keep it sealed.
   - Go to **User list → Add User** and enter the Owner's email and name →
     **Save** → tick the role **Course Owner** → **Save**.
6. **Backup.** Sign in as the Owner and go to **Configuration → Backup & Recovery
   → Save and validate backup settings**. Enter:
   - Change reason: `Initial backup setup`.
   - Nightly time: `02:30`.
   - Keep count: `3`.
   - Retention: **Delete valid older sets beyond keep count**.
   - Recovery public key: paste the full text of `recovery-public.asc` (open it in Notepad).
   - Key custody: where the two secret-key USB sticks are kept.
   - Recovery quorum: `2`.

   Save, then click **Turn backup On**. In the ERP window, click **Back Up Now**,
   choose the backup disk, then click **Verify Backup**. It must say verified.

## Session 3: Activate (Owner and General Manager together, about 1 hour)

Do all steps in one sitting. The request is valid for 8 hours.

1. **ERP window → Back Up Now → Verify Backup.** Activation needs a backup from
   the last 24 hours.
2. **Export the public keys.** The Owner and the General Manager each, on their
   own laptop:
   - Copy the **Approval Signing** folder from the ERP computer by USB. It is at
     `%LOCALAPPDATA%\TOEFL House ERP\Customer\Approval Signing`.
   - Open `tools\release\Sign Internal Activation.pyw` and fill in:
     - **Your role.**
     - **Choose your private RSA key:** the file on your USB stick.
     - **Choose approved OpenSSL:** `C:\Program Files\Git\usr\bin\openssl.exe`.
     - **Choose output folder:** your USB stick.
     - **Passphrase.**
   - Click **Export my public key** and enter your full name and a key ID
     (`owner-2026` or `gm-2026`). Use exactly the same name and key ID below.
3. **Register the keys.** On the ERP computer, open **Apply Approvals → Register
   public keys**. Choose both public files, type each SHA-256 as its owner reads
   it from their screen, then click **Review and register**.
4. **Create the request.** Click **Activation Request** and enter:
   - **Host evidence reference:** `Institute PC fresh install <date>; single-computer use`.
   - **Source revision** and **installer SHA-256:** from the table above.
   - **Both names and key IDs.**

   Tick the five boxes only after checking each of these:

   | Box | Why it is true |
   | --- | --- |
   | Windows host acceptance | Session 2 finished. The ERP opens again after a restart. |
   | Staff devices / excluded access | One-computer use: the ERP accepts no connections from other devices. If you use other computers, complete "Optional" first. |
   | Separate key custody | Each signer holds only their own key and passphrase. |
   | Isolated recovery evidence | Existing evidence is reused, so do not restore on this PC: the [Windows separate-database recovery](engineering/RELEASE-READINESS-2026-11-11.md) and the [restore test on this exact release](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46160529864). |
   | Backup disk physically separate | Session 2, step 6. |

   Click **Save unsigned request**, save it to a USB stick, and note the request SHA-256.
5. **Sign.** The Owner and the General Manager each:
   - Open the signing tool and click **Choose activation request**.
   - Type the request SHA-256.
   - Choose your role, key, OpenSSL and output folder, and enter your passphrase.
   - Click **Sign my approval**.
6. **Apply.** On the ERP computer:
   - Click **Apply Approvals** and choose the request and both signature files.
   - Tick the confirmation and click **Verify and apply**.

   A success message means the ERP is live. If anything is refused or the
   request expires, nothing changes: restart this session from step 1. Keys
   that are already registered do not need registering again.

## Start working

1. **Courses.** The Owner opens **Academic Setup**, checks programs, levels,
   fees and classes, and clicks **Initialize new course catalog**.
2. **Staff accounts.** For each person:
   - Go to **User list → Add User** → email and name → **Save** → tick their
     role → **Save**.
   - Then go to **User Permission → Add**: the user, Allow = **Branch**, and
     their branch.

   Roles: Owner = **Course Owner**, General Manager = **General Manager**,
   Academic manager = **Academic Manager**, Finance = **Finance Manager**,
   Reception = **Reception** (must have a branch), Teacher = **Instructor**.
   Never give one person both the "prepare" and the "approve" role in the same
   process.
3. **Every day:**
   - Double-click **TOEFL House ERP** → **Open / Start**.
   - Each person signs in with their own account and works on their own desk.
     **How to Use** opens the daily guide.
4. **Backups:**
   - The backup runs automatically at 02:30. In the evening, leave the computer
     on or asleep and signed in (locked is fine), with the backup disk connected.
     **Do not shut it down.**
   - Each morning, click **Verify Backup**.
5. **Problems:** click **Check This PC** → **Copy Safe Support Status** and send
   only that text to support.

## Never

- Never run the installer again over a working installation, reset Docker, or
  delete its data.
- Never put a signing key or recovery key on the ERP computer, and never send
  keys or passwords by email or chat.
- Never use Administrator, or someone else's account, for daily work.

## Not needed for this installation

These are for updating an existing installation only:
- the 3.6 GB Customer package and the Offline runtime;
- **Check for Updates** and **Install Update**;
- servicing scripts, update bundles and update approvals;
- any migration, import or restore;
- the HP ENVY test-computer guides (`OWNER ACCEPTANCE GUIDE.txt`, `VALIDATION.md`).

## Optional: staff on other computers

Only if staff must use their own computers. Do this before Session 3. An IT
person clicks **Private HTTPS** in the ERP window and follows
`%LOCALAPPDATA%\TOEFL House ERP\Customer\product\windows\Private HTTPS Setup.md`.
Two staff devices must then open the private `https://` address without a
warning, and a guest network must not be able to reach it.
