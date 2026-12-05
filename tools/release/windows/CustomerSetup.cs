// Small Windows GUI self-extractor. Payload is appended by the provider builder.
// An existing installation is serviced only by its separately authenticated
// updater. Factory extraction never replaces an existing site's data.
// The online-assisted internal kit compiles with /define:INTERNAL_UNSIGNED_SETUP.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

public class CustomerSetup {
    const int FooterSize = 48;
    const int MaxPayloadEntries = 4096;
    const long MaxUnpackedBytes = 48L * 1024 * 1024 * 1024;
    [STAThread]
    static void Main(string[] args) {
        bool verifyOnly = args.Length == 1 && args[0] == "--verify-payload";
        bool serviceRequested = args.Length == 1 && args[0] == "--service-existing";
        Application.EnableVisualStyles();
        string staging = null;
        Form progress = null;
        try {
            if (args.Length != 0 && !verifyOnly && !serviceRequested)
                throw new Exception("Unknown installer action.");
            if (verifyOnly) { VerifyExecutablePayload(); return; }
            string exe = Application.ExecutablePath;
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string parent = Path.Combine(localAppData, "TOEFL House ERP");
            string target = Path.Combine(parent, "Customer");
            bool existing = Directory.Exists(target);
#if INTERNAL_UNSIGNED_SETUP
            if (!existing && !serviceRequested) {
                var mode = ChooseInstallationMode();
                if (mode == DialogResult.Cancel) return;
                if (mode == DialogResult.No) {
                    string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                    CreateStaffShortcut(desktop);
                    MessageBox.Show("Staff shortcut ready. Open TOEFL House ERP Online on your desktop after the central server is connected and your administrator grants access. No local ERP was installed.", "TOEFL House ERP", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
            }
#endif
            if (serviceRequested && !existing)
                throw new Exception("No existing ERP installation was found. No site was created.");
            if (serviceRequested && !SupportsEmbeddedServicing())
                throw new Exception("This internal Setup cannot update an existing ERP. Use the existing launcher and an approved signed update. No installation was changed.");
            byte[] expected = new byte[32];
            long length;
            using (FileStream input = File.OpenRead(exe)) {
                long footer = FindFooter(input);
                input.Position = footer;
                using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true)) {
                    if (Encoding.ASCII.GetString(reader.ReadBytes(8)) != "THSETUP1") throw new Exception("Invalid installer.");
                    length = reader.ReadInt64();
                    expected = reader.ReadBytes(32);
                }
                if (length <= 0 || length > footer) throw new Exception("Invalid installer payload.");
                string digest = BitConverter.ToString(expected).Replace("-", "").ToLowerInvariant();
                if (existing) {
                    if ((new DirectoryInfo(target).Attributes & FileAttributes.ReparsePoint) != 0)
                        throw new Exception("The existing installation path is redirected. It was preserved.");
                    string receipt = Path.Combine(target, ".payload-sha256");
                    string serviced = Path.Combine(target, ".servicing-setup-sha256");
                    bool sameFactory = File.Exists(receipt) && File.ReadAllText(receipt).Trim() == digest;
                    if (sameFactory ||
                        (!serviceRequested && File.Exists(serviced) &&
                         File.ReadAllText(serviced).Trim() == FileDigest(exe))) {
                        // Reopen the identical published payload. Before any site
                        // or installation claim exists, resume the guarded first
                        // installation. Existing or partial sites are launch-only.
                        Launch(target, sameFactory && !serviceRequested && CanResumeUnclaimedSetup(target));
                        return;
                    }
                    if (!SupportsEmbeddedServicing()) {
                        // Factory-only internal EXEs cannot carry an authenticated
                        // servicing bundle. Do not allocate staging space or offer
                        // an update that this executable cannot authorize.
                        if (MessageBox.Show(
                            "An existing TOEFL House ERP installation was found. This internal Setup is for fresh installation only; it cannot update or repair your existing database. Open your existing ERP launcher to check for updates or use Repair with authorized support? No files will be replaced by Setup.",
                            "Existing TOEFL House ERP", MessageBoxButtons.YesNo,
                            MessageBoxIcon.Information, MessageBoxDefaultButton.Button2) == DialogResult.Yes)
                            Launch(target, false);
                        return;
                    }
                    if (!serviceRequested && MessageBox.Show(
                        "Update the existing TOEFL House ERP on this PC? The protected updater requires the authorized Owner, a verified encrypted backup and rollback protection. Application services may briefly close; your database is not reinstalled.",
                        "TOEFL House ERP update", MessageBoxButtons.YesNo,
                        MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                        return;
                }
#if INTERNAL_UNSIGNED_SETUP
                if (!existing) {
                    var drive = new DriveInfo(Path.GetPathRoot(localAppData));
                    if (!drive.IsReady) throw new Exception("The Windows installation drive is unavailable.");
                    RequireFreshInstallDisk(drive.AvailableFreeSpace);
                }
#endif
                Directory.CreateDirectory(parent);
                staging = CreateStagingDirectory(localAppData);
                string payload = Path.Combine(staging, "payload.zip");
                progress = new Form();
                progress.Text = "TOEFL House ERP setup";
                // The logo icon compiled into this EXE; appearance only.
                try { progress.Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
                progress.ClientSize = new System.Drawing.Size(580, 165);
                progress.Font = new System.Drawing.Font("Segoe UI", 11);
                progress.BackColor = System.Drawing.Color.White;
                progress.FormBorderStyle = FormBorderStyle.FixedDialog;
                progress.MaximizeBox = false; progress.MinimizeBox = false;
                progress.StartPosition = FormStartPosition.CenterScreen;
                progress.ControlBox = false;
                Label label = new Label();
                label.Text = existing ? "Preparing the protected update. Please wait..." : "Preparing your installation. Please wait...";
                label.Dock = DockStyle.Fill; label.TextAlign = System.Drawing.ContentAlignment.MiddleCenter;
                var fileProgress = new ProgressBar { Dock = DockStyle.Bottom, Height = 18, Minimum = 0, Maximum = 100 };
                progress.Controls.Add(label);
                progress.Controls.Add(fileProgress);
                progress.Show(); Application.DoEvents();
                input.Position = footer - length;
                using (SHA256 hash = SHA256.Create())
                using (FileStream output = File.Create(payload)) {
                    byte[] buffer = new byte[1024 * 1024]; long remaining = length;
                    while (remaining > 0) {
                        int count = input.Read(buffer, 0, (int)Math.Min(buffer.Length, remaining));
                        if (count == 0) throw new Exception("Truncated installer.");
                        output.Write(buffer, 0, count); hash.TransformBlock(buffer, 0, count, buffer, 0);
                        remaining -= count;
                        fileProgress.Value = (int)((length - remaining) * 100L / length);
                        label.Text = "Step 1 of 2 — Verifying installer files: " + fileProgress.Value + "%";
                        Application.DoEvents();
                    }
                    hash.TransformFinalBlock(new byte[0], 0, 0);
                    if (BitConverter.ToString(hash.Hash) != BitConverter.ToString(expected)) throw new Exception("Installer integrity check failed.");
                }
                label.Text = "Step 2 of 2 — Preparing verified application files...";
                fileProgress.Style = ProgressBarStyle.Marquee;
                Application.DoEvents();
                string extracted = Path.Combine(staging, "p"); Directory.CreateDirectory(extracted);
                ExtractPayload(payload, extracted);
                // The Windows prerequisite check needs the post-extraction disk
                // budget. Release the duplicate ZIP before the launcher starts.
                File.Delete(payload);
                // Every extracted file came from the payload whose SHA-256 was
                // just verified against this Setup EXE, so the internal kit no
                // longer copies the browser download marker onto them. The Owner
                // (2026-11-28) removed the manual Windows policy/Unblock step.
                if (!File.Exists(Path.Combine(extracted, "product", "windows", "TOEFL House ERP.ps1")))
                    throw new Exception("Installer application is missing.");
                if (existing) {
                    if (!HasServicingPayload(extracted))
                        throw new Exception("An existing installation was preserved. This package has no authenticated existing-site servicing bundle. Use the existing ERP shortcut.");
                    label.Text = "Applying the protected update. Keep this PC and the backup drive connected.";
                    Application.DoEvents();
                    ServiceExisting(target, extracted, exe);
                    // A convenience receipt only: the authenticated updater's
                    // completed journal remains the authority for image identity.
                    File.WriteAllText(Path.Combine(target, ".servicing-setup-sha256"), FileDigest(exe));
                    Launch(target, false);
                    return;
                }
                File.WriteAllText(Path.Combine(extracted, ".payload-sha256"), digest);
                input.Position = 0;
                using (SHA256 hash = SHA256.Create()) {
                    string setupDigest = BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
                    File.WriteAllText(Path.Combine(extracted, ".setup-sha256"), setupDigest);
                }
                // Atomic publish: interrupted extraction cannot look installed.
                Directory.Move(extracted, target);
                Launch(target, true);
            }
        } catch (Exception error) {
            Environment.ExitCode = 1;
            if (verifyOnly) Console.Error.WriteLine(error.Message);
            else MessageBox.Show(error.Message, "TOEFL House ERP setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
        } finally {
            if (progress != null) progress.Dispose();
            try { if (staging != null && Directory.Exists(staging)) Directory.Delete(staging, true); } catch { /* An interrupted staging directory is never published. */ }
        }
    }
    public static bool SupportsEmbeddedServicing() {
#if INTERNAL_UNSIGNED_SETUP
        return false;
#else
        return true;
#endif
    }

    public static void RequireFreshInstallDisk(long availableBytes) {
        if (availableBytes < 30L * 1024 * 1024 * 1024)
            throw new Exception("This central computer needs at least 30 GB of free space on the Windows installation drive. Free space first, then reopen Setup. No files have been installed.");
    }
    private static DialogResult ChooseInstallationMode() {
        using (var dialog = CreateInstallationWizard()) return dialog.ShowDialog();
    }

    // One predictable welcome/review sequence. No extraction or shortcut
    // creation happens until the operator explicitly confirms the final page.
    public static Form CreateInstallationWizard() {
        var dialog = new Form {
            Text = "TOEFL House ERP | Setup",
            StartPosition = FormStartPosition.CenterScreen,
            ClientSize = new System.Drawing.Size(620, 395),
            MinimumSize = new System.Drawing.Size(636, 434),
            FormBorderStyle = FormBorderStyle.FixedDialog,
            MaximizeBox = false, MinimizeBox = false,
            AutoScaleMode = AutoScaleMode.Font,
            Font = new System.Drawing.Font("Segoe UI", 10),
            BackColor = System.Drawing.Color.White
        };
        try { dialog.Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(24, 18, 24, 16), ColumnCount = 1, RowCount = 4 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 72));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 40));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
        var heading = new Label { Dock = DockStyle.Fill, Text = "Welcome to TOEFL House ERP", Font = new System.Drawing.Font("Segoe UI", 19, System.Drawing.FontStyle.Bold), ForeColor = System.Drawing.Color.FromArgb(228, 6, 19), TextAlign = System.Drawing.ContentAlignment.MiddleLeft };
        var detail = new Label { Dock = DockStyle.Fill, Text = "Step 1 of 2  •  Choose installation type" };
        var choices = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 4 };
        choices.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        choices.RowStyles.Add(new RowStyle(SizeType.Absolute, 34));
        choices.RowStyles.Add(new RowStyle(SizeType.Absolute, 56));
        choices.RowStyles.Add(new RowStyle(SizeType.Absolute, 34));
        choices.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        var central = new RadioButton { Name = "CentralRole", Text = "Install central ERP", Dock = DockStyle.Fill, Checked = true, AccessibleDescription = "Install the local ERP and its required components on one dedicated computer." };
        var centralDetail = new Label { Text = "For the main institute computer. Requires 8 GB RAM, 30 GiB free space and Windows administrator approval.", Dock = DockStyle.Fill, Padding = new Padding(22, 0, 0, 0) };
        var staff = new RadioButton { Name = "StaffRole", Text = "Create staff login shortcut", Dock = DockStyle.Fill, AccessibleDescription = "Create a browser shortcut without installing the server." };
        var staffDetail = new Label { Text = "For staff computers. No local database or additional software is installed.", Dock = DockStyle.Fill, Padding = new Padding(22, 0, 0, 0) };
        choices.Controls.Add(central, 0, 0); choices.Controls.Add(centralDetail, 0, 1);
        choices.Controls.Add(staff, 0, 2); choices.Controls.Add(staffDetail, 0, 3);
        var review = new Label { Name = "ReviewText", Dock = DockStyle.Fill, Visible = false, TextAlign = System.Drawing.ContentAlignment.MiddleLeft };
        var body = new Panel { Dock = DockStyle.Fill };
        body.Controls.Add(review); body.Controls.Add(choices);
        var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false };
        var cancel = new Button { Name = "CancelSetup", Text = "Cancel", Width = 100, Height = 36, DialogResult = DialogResult.Cancel };
        var next = new Button { Name = "NextSetup", Text = "Next >", Width = 112, Height = 36 };
        var back = new Button { Name = "BackSetup", Text = "< Back", Width = 100, Height = 36, Enabled = false };
        buttons.Controls.Add(cancel); buttons.Controls.Add(next); buttons.Controls.Add(back);
        layout.Controls.Add(heading, 0, 0); layout.Controls.Add(detail, 0, 1); layout.Controls.Add(body, 0, 2); layout.Controls.Add(buttons, 0, 3);
        dialog.Controls.Add(layout);
        bool reviewing = false;
        back.Click += delegate {
            reviewing = false; review.Visible = false; choices.Visible = true;
            heading.Text = "Welcome to TOEFL House ERP"; detail.Text = "Step 1 of 2  •  Choose installation type";
            next.Text = "Next >"; back.Enabled = false;
        };
        next.Click += delegate {
            if (!reviewing) {
                reviewing = true; choices.Visible = false; review.Visible = true;
                heading.Text = central.Checked ? "Ready to install" : "Ready to connect";
                detail.Text = "Step 2 of 2  •  Review and confirm";
                review.Text = central.Checked
                    ? "Setup will verify and prepare the application files, install required Windows components and guide you through first use.\r\n\r\nWindows may request administrator approval, a restart or acceptance of Docker's own terms. Existing ERP data will not be overwritten."
                    : "Setup will create a desktop shortcut for the institute's private online ERP. No server, database or prerequisite software will be installed.";
                next.Text = central.Checked ? "Install" : "Create shortcut"; back.Enabled = true;
                return;
            }
            dialog.DialogResult = central.Checked ? DialogResult.Yes : DialogResult.No;
            dialog.Close();
        };
        dialog.AcceptButton = next; dialog.CancelButton = cancel;
        return dialog;
    }
    public static void CreateStaffShortcut(string desktop) {
        if (String.IsNullOrWhiteSpace(desktop) || !Directory.Exists(desktop))
            throw new Exception("Windows Desktop folder is not available. Open https://erp.toeflhouse.com in your browser instead.");
        string path = Path.Combine(desktop, "TOEFL House ERP Online.url");
        const string content = "[InternetShortcut]\r\nURL=https://erp.toeflhouse.com/\r\n";
        if (File.Exists(path)) {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 || File.ReadAllText(path) != content)
                throw new Exception("A different desktop shortcut already exists. It was preserved.");
            return;
        }
        using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
            byte[] bytes = Encoding.ASCII.GetBytes(content);
            stream.Write(bytes, 0, bytes.Length);
        }
    }
    public static bool CanResumeUnclaimedSetup(string target) {
        // This is only a launch hint. The Windows worker still checks all
        // local sites, credentials and Docker storage before any installation.
        string data = Path.Combine(target, "product", "data");
        try {
            if (!Directory.Exists(data)) return !File.Exists(data);
            if ((new DirectoryInfo(data).Attributes & FileAttributes.ReparsePoint) != 0) return false;
            // Conservative: any prior state, including an alternate site,
            // claim, secrets, or journal, requires the normal launcher.
            return Directory.GetFileSystemEntries(data).Length == 0;
        } catch (Exception) { return false; }
    }
    public static bool HasServicingPayload(string extracted) {
        string bootstrap = Path.Combine(extracted, "product", "updates", "bootstrap");
        string release = Path.Combine(extracted, "product", "release");
        foreach (string name in new string[] {
            "Service Existing TOEFL House ERP.ps1", "Update TOEFL House ERP.ps1",
            "Owner Host Servicing.ps1", "bootstrap.json", "bootstrap.sig.json",
            "enrollment.json", "enrollment.sig.json" })
            if (!File.Exists(Path.Combine(bootstrap, name))) return false;
        foreach (string name in new string[] { "index.json", "update.json", "update.json.sig", "toefl-house-erp-app.tar" })
            if (!File.Exists(Path.Combine(release, name))) return false;
        return true;
    }
    static string FileDigest(string path) {
        using (FileStream input = File.OpenRead(path))
        using (SHA256 hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }
    static string PowerShellLiteral(string value) { return "'" + value.Replace("'", "''") + "'"; }
    public static ProcessStartInfo CreateServicingStartInfo(string target, string extracted, string installer) {
        string product = Path.Combine(target, "product");
        string bootstrap = Path.Combine(extracted, "product", "updates", "bootstrap");
        string script = Path.Combine(bootstrap, "Service Existing TOEFL House ERP.ps1");
        string oldLauncher = Path.Combine(product, "windows", "TOEFL House ERP.ps1");
        // Verify before executing the new script. All three signatures must be
        // valid and belong to the already trusted installed publisher.
        string command = "$ErrorActionPreference='Stop';" +
            "$old=Get-AuthenticodeSignature -LiteralPath " + PowerShellLiteral(oldLauncher) + ";" +
            "$exe=Get-AuthenticodeSignature -LiteralPath " + PowerShellLiteral(installer) + ";" +
            "$bridge=Get-AuthenticodeSignature -LiteralPath " + PowerShellLiteral(script) + ";" +
            "if($old.Status -ne 'Valid' -or $exe.Status -ne 'Valid' -or $bridge.Status -ne 'Valid'){throw 'A required publisher signature is invalid.'};" +
            "$pin=$old.SignerCertificate.Thumbprint;" +
            "if($exe.SignerCertificate.Thumbprint -ne $pin -or $bridge.SignerCertificate.Thumbprint -ne $pin){throw 'The updater publisher does not match this installation.'};" +
            "& " + PowerShellLiteral(script) +
            " -TargetProductRoot " + PowerShellLiteral(product) +
            " -OfflineBundleRoot " + PowerShellLiteral(Path.Combine(extracted, "product", "release")) +
            " -BootstrapRoot " + PowerShellLiteral(bootstrap) + " -OwnerApprovalAccepted;" +
            "if($LASTEXITCODE){exit $LASTEXITCODE}";
        ProcessStartInfo start = new ProcessStartInfo();
        start.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
        start.Arguments = "-NoLogo -NoProfile -NonInteractive -STA -WindowStyle Hidden -Command \"" + command + "\"";
        start.WorkingDirectory = target; start.UseShellExecute = false; start.CreateNoWindow = true;
        start.EnvironmentVariables.Remove("PSModulePath");
        start.EnvironmentVariables.Remove("PSExecutionPolicyPreference");
        start.RedirectStandardOutput = true; start.RedirectStandardError = true;
        return start;
    }
    static void ServiceExisting(string target, string extracted, string installer) {
        using (Process updater = new Process()) {
            updater.StartInfo = CreateServicingStartInfo(target, extracted, installer);
            // The updater stores its durable result in product/data/updates.
            // Drain both streams so a hidden child cannot block on a full pipe.
            updater.OutputDataReceived += delegate(object sender, DataReceivedEventArgs data) { };
            updater.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs data) { };
            if (!updater.Start()) throw new Exception("Windows could not start the protected updater.");
            updater.BeginOutputReadLine(); updater.BeginErrorReadLine();
            while (!updater.WaitForExit(100)) Application.DoEvents();
            updater.WaitForExit();
            if (updater.ExitCode != 0)
                throw new Exception("The protected update stopped. Open the existing ERP launcher and copy its safe support status. No database was replaced.");
        }
    }
    public static string CreateStagingDirectory(string localAppData) {
        // Keep staging on the installation volume without repeating the product
        // directory or using a 32-character hex name in every extraction path.
        string id = Convert.ToBase64String(Guid.NewGuid().ToByteArray())
            .TrimEnd('=').Replace('+', '-').Replace('/', '_');
        string path = Path.Combine(localAppData, ".th-" + id);
        if (File.Exists(path) || Directory.Exists(path))
            throw new IOException("Setup could not reserve its staging folder.");
        DirectoryInfo directory = Directory.CreateDirectory(path);
        if ((directory.Attributes & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Setup refused a redirected staging folder.");
        return directory.FullName;
    }
    // Provider validation of the actual assembled EXE: no GUI, extraction,
    // service changes, prerequisite installers or customer profile writes.
    static void VerifyExecutablePayload() {
        using (FileStream input = File.OpenRead(Application.ExecutablePath)) {
            long footer = FindFooter(input);
            input.Position = footer + 8;
            long length; byte[] expected;
            using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true)) {
                length = reader.ReadInt64(); expected = reader.ReadBytes(32);
            }
            if (length <= 0 || length > footer) throw new Exception("Invalid installer payload.");
            input.Position = footer - length;
            using (SHA256 hash = SHA256.Create()) {
                byte[] buffer = new byte[1024 * 1024]; long remaining = length;
                while (remaining > 0) {
                    int count = input.Read(buffer, 0, (int)Math.Min(buffer.Length, remaining));
                    if (count == 0) throw new Exception("Truncated installer.");
                    hash.TransformBlock(buffer, 0, count, buffer, 0); remaining -= count;
                }
                hash.TransformFinalBlock(new byte[0], 0, 0);
                if (BitConverter.ToString(hash.Hash) != BitConverter.ToString(expected)) throw new Exception("Installer integrity check failed.");
            }
        }
    }
    public static long FindFooter(FileStream input) {
        using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true)) {
            if (input.Length < FooterSize) throw new Exception("Incomplete installer.");
            long last = input.Length - FooterSize;
            input.Position = last;
            if (Encoding.ASCII.GetString(reader.ReadBytes(8)) == "THSETUP1") return last;
            // Authenticode appends a certificate table after the payload. Locate
            // the unsigned end via the PE security directory, allowing alignment.
            if (input.Length < 64) throw new Exception("Invalid installer.");
            input.Position = 60; int pe = reader.ReadInt32();
            if (pe < 64 || pe > input.Length - 256) throw new Exception("Invalid installer.");
            input.Position = pe;
            if (reader.ReadUInt32() != 0x00004550) throw new Exception("Invalid installer.");
            long optional = pe + 24; input.Position = optional;
            ushort magic = reader.ReadUInt16();
            if (magic != 0x20b && magic != 0x10b) throw new Exception("Invalid installer.");
            input.Position = optional + (magic == 0x20b ? 112 : 96) + 32;
            long certificate = reader.ReadUInt32(); long size = reader.ReadUInt32();
            if (certificate < FooterSize || size < 8 || certificate + size > input.Length) throw new Exception("Invalid signature table.");
            for (int padding = 0; padding < 8; padding++) {
                long position = certificate - FooterSize - padding;
                if (position < 0) continue;
                input.Position = position;
                if (Encoding.ASCII.GetString(reader.ReadBytes(8)) == "THSETUP1") return position;
            }
            throw new Exception("Installer payload is missing.");
        }
    }
    public static void ExtractPayload(string payload, string extracted) {
        string prefix = Path.GetFullPath(extracted) + Path.DirectorySeparatorChar;
        HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        using (ZipArchive archive = ZipFile.OpenRead(payload)) {
            if (archive.Entries.Count > MaxPayloadEntries)
                throw new Exception("Installer archive contains too many files.");
            // Validate the entire index before writing the first file.
            // Reject Windows aliases such as "name.", "name " and device paths,
            // as well as archive expansion beyond a bounded customer disk budget.
            long expanded = 0;
            foreach (ZipArchiveEntry entry in archive.Entries) {
                string raw = entry.FullName;
                if (string.IsNullOrEmpty(raw) || raw.Contains("\\") ||
                    entry.Length < 0 || entry.Length > MaxUnpackedBytes - expanded)
                    throw new Exception("Unsafe installer archive.");
                expanded += entry.Length;
                foreach (string segment in raw.TrimEnd('/').Split('/')) {
                    if (string.IsNullOrEmpty(segment) || segment == "." || segment == ".." ||
                        segment.TrimEnd(' ', '.') != segment || IsDeviceName(segment))
                        throw new Exception("Unsafe installer archive path.");
                }
                string name = raw.Replace('/', Path.DirectorySeparatorChar);
                string path;
                try { path = Path.GetFullPath(Path.Combine(extracted, name)); }
                catch (PathTooLongException error) {
                    throw new PathTooLongException("Setup cannot stage this Windows path: " + prefix + name, error);
                }
                if (Path.IsPathRooted(name) || name.Contains(":") || !path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
                    !names.Add(path) || ((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000)
                    throw new Exception("Unsafe installer archive.");
            }
            foreach (ZipArchiveEntry entry in archive.Entries) {
                string path = Path.GetFullPath(Path.Combine(extracted, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                try {
                    if (entry.Name.Length == 0) Directory.CreateDirectory(path);
                    else { Directory.CreateDirectory(Path.GetDirectoryName(path)); entry.ExtractToFile(path); }
                } catch (PathTooLongException error) {
                    throw new PathTooLongException("Setup cannot stage this Windows path: " + path, error);
                }
                Application.DoEvents();
            }
        }
    }
    static bool IsDeviceName(string segment) {
        string stem = segment.Split('.')[0].ToUpperInvariant();
        if (stem == "CON" || stem == "PRN" || stem == "AUX" || stem == "NUL")
            return true;
        if (stem.Length == 4 && (stem.StartsWith("COM") || stem.StartsWith("LPT")) &&
            stem[3] >= '1' && stem[3] <= '9')
            return true;
        return false;
    }
    public static ProcessStartInfo CreateLauncherStartInfo(string target, bool install) {
        string script = Path.Combine(target, "product", "windows", "TOEFL House ERP.ps1");
        ProcessStartInfo start = new ProcessStartInfo();
        start.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
        // The launcher files are the integrity-verified payload of this EXE.
        start.Arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + script + "\"" + (install ? " -AutoInstall" : "");
        start.WorkingDirectory = target; start.UseShellExecute = false; start.CreateNoWindow = true;
        // Let Windows PowerShell build its own module search path. A caller
        // running PowerShell 7 can otherwise supply incompatible modules.
        start.EnvironmentVariables.Remove("PSModulePath");
        return start;
    }

    static void Launch(string target, bool install) {
#if INTERNAL_UNSIGNED_SETUP
        // An early policy refusal from hidden Windows PowerShell would otherwise
        // leave the operator with an extracted package and no visible launcher.
        using (Process launcher = Process.Start(CreateLauncherStartInfo(target, install))) {
            if (launcher == null || (launcher.WaitForExit(3000) && launcher.ExitCode != 0))
                throw new Exception("Windows could not open the ERP launcher. The verified files are in place. Restart this computer, then open TOEFL House ERP Setup again.");
        }
#else
        Process.Start(CreateLauncherStartInfo(target, install));
#endif
    }
}
