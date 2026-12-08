// Small signed Windows download launcher. The embedded plan is immutable after
// Authenticode signing. It only retrieves an exact SHA-256-pinned signed offline
// Setup EXE; that existing Setup owns all prerequisite and installation work.
// Never accept a dynamic URL, update channel, credential, or executable argument.
#if INTERNAL_ONLINE_SETUP && TEST_BUILD
#error Internal distribution must never include test-only probes.
#endif
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal sealed class OnlinePlan {
    internal readonly Uri Url;
    internal readonly string Digest;
    internal readonly long Bytes;
    internal readonly string Signer;

    private OnlinePlan(Uri url, string digest, long bytes, string signer) {
        Url = url; Digest = digest; Bytes = bytes; Signer = signer;
    }
    internal static OnlinePlan Read() {
        using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("TOEFLHouse.OnlinePlan")) {
            if (resource == null) throw new InvalidDataException("The signed download plan is missing.");
            using (StreamReader reader = new StreamReader(resource, new UTF8Encoding(false, true))) {
                string[] rows = reader.ReadToEnd().TrimEnd('\r', '\n').Split('\n');
#if INTERNAL_ONLINE_SETUP
                const string planVersion = "TH_INTERNAL_ONLINE_PLAN_V1";
#else
                const string planVersion = "TH_ONLINE_PLAN_V1";
#endif
                if (rows.Length != 5 || rows[0].TrimEnd('\r') != planVersion)
                    throw new InvalidDataException("The download plan format is invalid.");
                for (int i = 1; i < rows.Length; i++) {
                    rows[i] = rows[i].TrimEnd('\r');
                    if (rows[i] != rows[i].Trim() || rows[i].Length > 600)
                        throw new InvalidDataException("The download plan has invalid fields.");
                }
                Uri url;
                if (!Uri.TryCreate(rows[1], UriKind.Absolute, out url) ||
                    url.UserInfo.Length != 0 || url.Query.Length != 0 || url.Fragment.Length != 0)
                    throw new InvalidDataException("Invalid published installer address.");
                bool approved = url.Scheme == Uri.UriSchemeHttps &&
                    url.Host.Equals("github.com", StringComparison.OrdinalIgnoreCase) &&
                    System.Text.RegularExpressions.Regex.IsMatch(url.AbsolutePath,
                        @"^/Frotan2/TOFEL-House-ERP/releases/download/[A-Za-z0-9][A-Za-z0-9._-]{0,95}/TOEFL-House-ERP-Setup\.exe$",
                        System.Text.RegularExpressions.RegexOptions.IgnoreCase);
#if TEST_BUILD
                approved |= url.Scheme == Uri.UriSchemeHttp &&
                    (url.Host == "127.0.0.1" || url.Host == "localhost");
#endif
#if INTERNAL_ONLINE_SETUP
                approved = approved && url.IsDefaultPort && System.Text.RegularExpressions.Regex.IsMatch(url.AbsolutePath,
                    @"^/Frotan2/TOFEL-House-ERP/releases/download/internal-setup-[a-f0-9]{12}/TOEFL-House-ERP-Setup\.exe$");
                bool identityValid = rows[4] == "INTERNAL_UNSIGNED";
#else
                bool identityValid = IsHex(rows[4], 40);
#endif
                if (!approved || !IsHex(rows[2], 64) || !identityValid)
                    throw new InvalidDataException("The installer identity is invalid.");
                long bytes;
                if (!long.TryParse(rows[3], NumberStyles.None, CultureInfo.InvariantCulture, out bytes) ||
                    bytes < 1 || bytes >= 2147483648L)
                    throw new InvalidDataException("The installer length is invalid.");
                return new OnlinePlan(url, rows[2].ToLowerInvariant(), bytes, rows[4].ToUpperInvariant());
            }
        }
    }
    static bool IsHex(string text, int n) {
        if (text.Length != n) return false;
        foreach (char c in text)
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
                  (c >= 'A' && c <= 'F'))) return false;
        return true;
    }
}

internal static class InstallerTrust {
    private static readonly Guid Action = new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct FileInfo {
        public uint Size;
        [MarshalAs(UnmanagedType.LPWStr)] public string FilePath;
        public IntPtr FileHandle;
        public IntPtr KnownSubject;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct TrustData {
        public uint Size;
        public IntPtr PolicyCallback;
        public IntPtr SIPClient;
        public uint UIChoice;
        public uint RevocationChecks;
        public uint UnionChoice;
        public IntPtr FileInfo;
        public uint StateAction;
        public IntPtr StateData;
        public IntPtr UrlReference;
        public uint ProviderFlags;
        public uint UIContext;
    }
    [DllImport("wintrust.dll", ExactSpelling = true, PreserveSig = true)]
    private static extern uint WinVerifyTrust(IntPtr window, ref Guid action, IntPtr data);
    internal static void VerifySignedInstaller(string path, string expectedThumbprint) {
        FileInfo file = new FileInfo {
            Size = (uint)Marshal.SizeOf(typeof(FileInfo)), FilePath = path,
            FileHandle = IntPtr.Zero, KnownSubject = IntPtr.Zero
        };
        IntPtr filePtr = IntPtr.Zero, dataPtr = IntPtr.Zero;
        try {
            filePtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(FileInfo)));
            Marshal.StructureToPtr(file, filePtr, false);
            TrustData trust = new TrustData {
                Size = (uint)Marshal.SizeOf(typeof(TrustData)),
                UIChoice = 2, // WTD_UI_NONE
                RevocationChecks = 1, // WTD_REVOKE_WHOLECHAIN
                UnionChoice = 1, // WTD_CHOICE_FILE
                FileInfo = filePtr,
                ProviderFlags = 0x40 // WTD_REVOCATION_CHECK_CHAIN
            };
            dataPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(TrustData)));
            Marshal.StructureToPtr(trust, dataPtr, false);
            Guid action = Action;
            uint status = WinVerifyTrust(IntPtr.Zero, ref action, dataPtr);
            if (status != 0) throw new InvalidDataException("The installer publisher signature could not be verified.");
            using (X509Certificate2 certificate = new X509Certificate2(X509Certificate.CreateFromSignedFile(path))) {
                if (!string.Equals(certificate.Thumbprint, expectedThumbprint,
                    StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("The signed installer was issued by a different publisher.");
            }
        } finally {
            if (dataPtr != IntPtr.Zero) Marshal.FreeHGlobal(dataPtr);
            if (filePtr != IntPtr.Zero) Marshal.FreeHGlobal(filePtr);
        }
    }
}

internal sealed class SetupRequirementException : Exception {
    internal SetupRequirementException(string message) : base(message) { }
}

internal static class OnlineDownloader {
    private const long GiB = 1024L * 1024L * 1024L;
    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatus {
        public uint Length, Load;
        public ulong TotalPhysical, AvailablePhysical, TotalPageFile, AvailablePageFile;
        public ulong TotalVirtual, AvailableVirtual, AvailableExtendedVirtual;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GlobalMemoryStatusEx(ref MemoryStatus status);

    internal static void RequireDiskCapacity(long free, long pendingDownload) {
        if (pendingDownload < 0 || pendingDownload >= 2147483648L ||
            free < 30L * GiB + pendingDownload)
            throw new SetupRequirementException("Free at least 30 GiB for ERP plus space for the remaining download, then click Retry.");
    }

    // Read-only checks before downloading a large package. The factory worker
    // still independently verifies virtualization, Windows features and storage.
    internal static void CheckHostCapacity(OnlinePlan plan, string root) {
        if (!Environment.Is64BitOperatingSystem ||
            !String.Equals(Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE"), "AMD64", StringComparison.OrdinalIgnoreCase))
            throw new SetupRequirementException("This installer requires 64-bit Windows on an Intel or AMD PC.");
        using (var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion")) {
            int build;
            if (key == null || !Int32.TryParse(Convert.ToString(key.GetValue("CurrentBuildNumber")), out build) ||
                build < 19045 || (build >= 22000 && build < 22631))
                throw new SetupRequirementException("Update Windows to a supported version, then reopen Setup.");
        }
        var memory = new MemoryStatus();
        memory.Length = (uint)Marshal.SizeOf(typeof(MemoryStatus));
        if (!GlobalMemoryStatusEx(ref memory))
            throw new SetupRequirementException("Setup could not verify the computer's memory. Contact support.");
        // Same visible-memory tolerance as the Windows prerequisite worker.
        if (memory.TotalPhysical < 7UL * 1024UL * 1024UL * 1024UL)
            throw new SetupRequirementException("ERP needs at least 8 GB RAM. Use a compatible central computer.");
        string full = Path.GetFullPath(root);
        RejectReparse(full);
        string folder = Path.Combine(full, "Downloads");
        RejectReparse(folder);
        string file = Path.Combine(folder, "TOEFL-House-ERP-Setup-" + plan.Digest.Substring(0, 16) + ".exe");
        RejectReparse(file); RejectReparse(file + ".part");
        long already = File.Exists(file) && new FileInfo(file).Length == plan.Bytes ? plan.Bytes :
            File.Exists(file + ".part") ? Math.Min(plan.Bytes, new FileInfo(file + ".part").Length) : 0;
        var drive = new DriveInfo(Path.GetPathRoot(full));
        if (!drive.IsReady) throw new SetupRequirementException("The installation drive is unavailable.");
        RequireDiskCapacity(drive.AvailableFreeSpace, plan.Bytes - already);
    }
    private static void RejectReparse(string path) {
        if (File.Exists(path) || Directory.Exists(path)) {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("An unsafe linked download directory or file was found. Contact support.");
        }
    }
    internal static string Destination(OnlinePlan plan, string root) {
        string full = Path.GetFullPath(root);
        RejectReparse(full);
        string downloads = Path.Combine(full, "Downloads");
        RejectReparse(downloads);
        Directory.CreateDirectory(downloads);
        return Path.Combine(downloads, "TOEFL-House-ERP-Setup-" + plan.Digest.Substring(0, 16) + ".exe");
    }
    internal static string Download(OnlinePlan plan, string root, BackgroundWorker worker) {
        string destination = Destination(plan, root), part = destination + ".part";
        RejectReparse(destination); RejectReparse(part);
        // A verified cached installer is safe to reuse, without downloading.
        if (File.Exists(destination)) {
            try {
                VerifyDigest(destination, plan);
            } catch (InvalidDataException) {
                // A corrupt digest-named cache would otherwise prevent every retry.
                // Remove ONLY this untrusted download; never an installed site.
                File.Delete(destination);
                throw new InvalidDataException("The cached download was damaged and removed. Click Retry to try again.");
            }
#if !TEST_BUILD && !INTERNAL_ONLINE_SETUP
            // Trust failures are not treated as ordinary cache corruption.
            // Preserve the file for trusted support; never execute it.
            InstallerTrust.VerifySignedInstaller(destination, plan.Signer);
#endif
            return destination;
        }
        long offset = File.Exists(part) ? new FileInfo(part).Length : 0;
        if (offset > plan.Bytes) {
            // An oversized partial is unrecoverable with HTTP Range.
            File.Delete(part);
            throw new InvalidDataException("The partial download was invalid and removed. Click Retry to try again.");
        }
        if (offset != plan.Bytes) {
            // TLS 1.2 required by GitHub. HttpWebRequest handles HTTPS redirects,
            // but the resulting address must remain HTTPS. Never send secrets.
            ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(plan.Url);
            request.Method = "GET";
            request.Timeout = 30000;
            request.ReadWriteTimeout = 30000;
            request.AllowAutoRedirect = true;
            request.MaximumAutomaticRedirections = 5;
            request.AutomaticDecompression = DecompressionMethods.None;
            request.UserAgent = "TOEFL-House-ERP-Signed-Online-Setup/1";
            if (offset != 0) request.AddRange(offset);
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse()) {
                if (response.ResponseUri.Scheme != Uri.UriSchemeHttps) {
#if TEST_BUILD
                    if (response.ResponseUri.Scheme != Uri.UriSchemeHttp ||
                        (response.ResponseUri.Host != "127.0.0.1" &&
                         response.ResponseUri.Host != "localhost"))
#endif
                        throw new InvalidDataException("The download did not use a trusted HTTPS channel.");
                }
                bool resumed = response.StatusCode == HttpStatusCode.PartialContent;
                if (offset != 0 && resumed) {
                    string expectedStart = "bytes " + offset.ToString(CultureInfo.InvariantCulture) + "-";
                    string range = response.Headers[HttpResponseHeader.ContentRange] ?? "";
                    if (!range.StartsWith(expectedStart, StringComparison.Ordinal) ||
                        !range.EndsWith("/" + plan.Bytes.ToString(CultureInfo.InvariantCulture), StringComparison.Ordinal))
                        throw new InvalidDataException("The server returned an invalid resume range.");
                } else if (response.StatusCode != HttpStatusCode.OK) {
                    throw new InvalidDataException("The server returned an invalid installer response.");
                } else {
                    offset = 0; // Server ignored Range: restart, never append its full response.
                }
                FileMode mode = resumed && offset != 0 ? FileMode.Open : FileMode.Create;
                using (FileStream target = new FileStream(part, mode, FileAccess.Write, FileShare.None))
                using (Stream source = response.GetResponseStream()) {
                    if (offset > 0) target.Position = offset;
                    byte[] buffer = new byte[128 * 1024]; long current = offset;
                    int count, previousPercent = -1;
                    while ((count = source.Read(buffer, 0, buffer.Length)) > 0) {
                        if (worker != null && worker.CancellationPending)
                            throw new OperationCanceledException("Download cancelled. The partial download was retained.");
                        current += count;
                        if (current > plan.Bytes) throw new InvalidDataException("The server sent too much data.");
                        target.Write(buffer, 0, count);
                        int percent = (int)(100 * current / plan.Bytes);
                        if (worker != null && percent != previousPercent) {
                            worker.ReportProgress(percent);
                            previousPercent = percent;
                        }
                    }
                    target.Flush(true);
                    if (current != plan.Bytes)
                        throw new IOException("Download interrupted. Open Setup again to resume.");
                }
            }
        }
        try {
            VerifyDigest(part, plan);
        } catch (InvalidDataException) {
            // Only this digest-named, untrusted .part is discarded. An invalid
            // complete cache must not trap nontechnical users in a failed retry.
            File.Delete(part);
            throw new InvalidDataException("The download failed verification and was discarded. Open Setup again to retry.");
        }
        if (worker != null && worker.CancellationPending)
            throw new OperationCanceledException("Download cancelled before installation.");
#if !TEST_BUILD && !INTERNAL_ONLINE_SETUP
        InstallerTrust.VerifySignedInstaller(part, plan.Signer);
#endif
        if (worker != null && worker.CancellationPending)
            throw new OperationCanceledException("Download cancelled before installation.");
        // Do not replace existing files or any previously installed Customer site.
        File.Move(part, destination);
        return destination;
    }
    internal static FileStream LockVerifiedInstaller(string file, OnlinePlan plan) {
        RejectReparse(file);
        // Keep the verified bytes open without write/delete sharing through
        // process creation. Never execute a path swapped after verification.
        var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read);
        try {
            if (stream.Length != plan.Bytes)
                throw new InvalidDataException("Installer length changed.");
            using (SHA256 sha = SHA256.Create()) {
                string actual = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                if (actual != plan.Digest) throw new InvalidDataException("Installer integrity changed.");
            }
#if !TEST_BUILD && !INTERNAL_ONLINE_SETUP
            InstallerTrust.VerifySignedInstaller(file, plan.Signer);
#endif
            return stream;
        } catch { stream.Dispose(); throw; }
    }

    private static void VerifyDigest(string file, OnlinePlan plan) {
        RejectReparse(file);
        FileInfo info = new FileInfo(file);
        if (info.Length != plan.Bytes) throw new InvalidDataException("Downloaded installer length does not match the publisher record.");
        using (SHA256 sha = SHA256.Create())
        using (FileStream stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            string actual = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
            if (actual != plan.Digest)
                throw new InvalidDataException("The downloaded installer failed its SHA-256 integrity check.");
        }
    }
}

public sealed class OnlineSetup : Form {
    readonly OnlinePlan plan;
    readonly string root;
    readonly bool existing;
    readonly Label status = new Label();
    readonly ProgressBar progress = new ProgressBar();
    readonly Button start = new Button();
    readonly Button cancel = new Button();
    readonly BackgroundWorker worker = new BackgroundWorker();
    bool cancelRequested;

    internal OnlineSetup(OnlinePlan plan, string root, bool existing) {
        this.plan = plan; this.root = root; this.existing = existing;
        Text = "The TOEFL House | Online Setup";
        ClientSize = new System.Drawing.Size(560, 270);
        Font = new System.Drawing.Font("Segoe UI", 10);
        BackColor = System.Drawing.Color.White;
        AutoScaleMode = AutoScaleMode.Font;
        MinimizeBox = false;
        try { Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(24, 16, 24, 16), ColumnCount = 1, RowCount = 4 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 60));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
        var heading = new Label { Dock = DockStyle.Fill, Text = "Welcome to TOEFL House ERP", Font = new System.Drawing.Font("Segoe UI", 18, System.Drawing.FontStyle.Bold), ForeColor = System.Drawing.Color.FromArgb(228, 6, 19), TextAlign = System.Drawing.ContentAlignment.MiddleLeft };
        status.Dock = DockStyle.Fill;
        status.Text = existing
            ? "Setup will open the verified package for your existing ERP. The protected updater will check authorization and backup before changing anything."
            : "Setup downloads and installs the verified application and its required components. Internet access is required. Existing ERP data is preserved.";
        progress.Dock = DockStyle.Fill;
        progress.Margin = new Padding(0, 6, 0, 10);
        progress.Minimum = 0; progress.Maximum = 100;
        start.Text = existing ? "Update" : "Install"; start.Width = 112; start.Height = 36;
        cancel.Text = "Cancel"; cancel.Width = 112; cancel.Height = 36;
        var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false };
        buttons.Controls.Add(cancel); buttons.Controls.Add(start);
        layout.Controls.Add(heading, 0, 0); layout.Controls.Add(status, 0, 1); layout.Controls.Add(progress, 0, 2); layout.Controls.Add(buttons, 0, 3);
        Controls.Add(layout);
        AcceptButton = start;
        worker.WorkerReportsProgress = true; worker.WorkerSupportsCancellation = true;
        worker.DoWork += (sender, args) => {
            try {
                RequireSameRoute();
                OnlineDownloader.CheckHostCapacity(plan, root);
                if (worker.CancellationPending) { args.Cancel = true; return; }
                string file = OnlineDownloader.Download(plan, root, worker);
                // Recheck downloaded bytes off the UI thread, retain the
                // read lock until the worker completion handler launches it.
                var locked = OnlineDownloader.LockVerifiedInstaller(file, plan);
                if (worker.CancellationPending) { locked.Dispose(); args.Cancel = true; return; }
                args.Result = locked;
            } catch (OperationCanceledException) { args.Cancel = true; }
        };
        worker.ProgressChanged += (sender, args) => {
            progress.Value = Math.Max(0, Math.Min(100, args.ProgressPercentage));
            status.Text = progress.Value == 100
                ? "Download complete. Verifying the application before installation..."
                : "Downloading application: " + progress.Value + "%";
        };
        worker.RunWorkerCompleted += (sender, args) => {
            start.Enabled = true; cancel.Enabled = true; cancel.Text = "Close";
            if (args.Error != null) {
                status.Text = "Setup could not complete the download. Your ERP data is unchanged.";
                start.Text = "Retry";
                // Keep a support-safe reason without exposing credentials or URLs.
                if (args.Error is SetupRequirementException)
                    status.Text = args.Error.Message;
                else if (args.Error is InvalidDataException)
                    status.Text = "The application could not be verified, or an existing ERP needs its own launcher. No installation was changed.";
                else if (args.Error is WebException || args.Error is IOException)
                    status.Text = "Check your internet connection and available disk space, then click Retry. Your ERP data is unchanged.";

            } else if (args.Cancelled) {
                status.Text = "Download paused. Click Resume to continue where you stopped.";
                start.Text = "Resume";
            } else {
                try {
                    status.Text = existing ? "Package verified. Opening protected update..." : "Application verified. Starting installation...";
                    using (var locked = (FileStream)args.Result) {
                        if (cancelRequested) {
                            status.Text = "Download paused. Click Resume to continue.";
                            start.Text = "Resume";
                            return;
                        }
                        RequireSameRoute();
                        string file = locked.Name;
#if INTERNAL_ONLINE_SETUP
                        // Explicit Install consent was already given in this window.
                        Process.Start(new ProcessStartInfo(file, "--online-install") { UseShellExecute = true });
#else
                        // The signed offline installer independently verifies its
                        // embedded servicing bundle, publisher, Owner and backup.
                        // Preserve its existing confirmation and refusal paths.
                        Process.Start(new ProcessStartInfo(file) { UseShellExecute = true });
#endif
                    }
                    Close();
                } catch (Exception error) {
                    MessageBox.Show(error.Message, "Unable to start verified installer", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
            }
        };
        start.Click += (sender, args) => {
            start.Enabled = false; cancel.Enabled = true; cancel.Text = "Pause";
            progress.Value = 0;
            cancelRequested = false;
            status.Text = "Checking this computer...";
            worker.RunWorkerAsync();
        };
        cancel.Click += (sender, args) => {
            if (worker.IsBusy) { cancelRequested = true; worker.CancelAsync(); cancel.Enabled = false; }
            else Close();
        };
        FormClosing += (sender, args) => {
            if (worker.IsBusy) { cancelRequested = true; worker.CancelAsync(); args.Cancel = true; }
        };
    }
    private void RequireSameRoute() {
        if (DetermineRoute(root, plan) != existing)
            throw new InvalidDataException("Installation state changed. Close Setup and reopen it. No installer was launched.");
    }

    private static void RefuseLinkedRoutePath(string path) {
        if ((File.Exists(path) || Directory.Exists(path)) &&
            (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("An unsafe linked installation path was found. No installer was launched.");
    }

    private static bool DetectInstallation(string root, string desktop, bool allowManagedUpdate) {
        string target = Path.Combine(root, "Customer");
        RefuseLinkedRoutePath(root);
        RefuseLinkedRoutePath(target);
        if (File.Exists(target))
            throw new InvalidDataException("The customer installation path is not a directory.");
        bool managed = Directory.Exists(target);
        // Older portable/customer-kit installations may reside on the Desktop.
        // Always refuse these, including when a managed installation also exists.
        // Detect only actual ERP data, not a source checkout with the same name.
        foreach (string name in new string[] { "TOEFL-House-ERP", "TOFEL-House-ERP", "TOEFL House ERP" }) {
            string data = Path.Combine(desktop, name, "product", "data");
            if (File.Exists(Path.Combine(data, "secrets", "db.env")) ||
                Directory.Exists(Path.Combine(data, "sites")) ||
                Directory.Exists(Path.Combine(data, ".installation-claim")))
                throw new InvalidDataException("Existing portable ERP data was detected on the Desktop. Use the installed launcher or contact support.");
        }
        if (managed && !allowManagedUpdate)
            throw new InvalidDataException("Existing TOEFL House installation detected. Use the existing launcher. No download or reinstall was attempted.");
        return managed;
    }

    private static void RefuseExistingInstallation(string root) {
        DetectInstallation(root, Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), false);
    }

    // Launch only the already installed local ERP, never an unsigned update.
    // No extraction, download, elevation, repair or database mutation by Setup.
    private static string ExistingLauncherPath(string root, string desktop) {
        if (!DetectInstallation(root, desktop, true))
            throw new InvalidDataException("The existing installation is no longer present.");
        string target = Path.Combine(root, "Customer");
        string product = Path.Combine(target, "product");
        string windows = Path.Combine(product, "windows");
        string script = Path.Combine(windows, "TOEFL House ERP.ps1");
        foreach (string path in new string[] { root, target, product, windows, script })
            RefuseLinkedRoutePath(path);
        if (!File.Exists(script))
            throw new InvalidDataException("Existing ERP data was preserved, but its launcher is missing. Use authorized recovery support. Do not reinstall or remove data.");
        return script;
    }

#if INTERNAL_ONLINE_SETUP
    private static string ClassifyInternalState(string target, OnlinePlan plan, out bool resumeUnclaimed) {
        resumeUnclaimed = false;
        string product = Path.Combine(target, "product");
        string data = Path.Combine(product, "data");
        string siteConfig = Path.Combine(data, "sites", "toeflhouse.localhost", "site_config.json");
        string dbEnv = Path.Combine(data, "secrets", "db.env");
        string claim = Path.Combine(data, ".installation-claim");
        bool hasData = File.Exists(siteConfig) || File.Exists(dbEnv) || File.Exists(claim);
        if (!hasData) {
            bool emptyData = true;
            if (Directory.Exists(data)) {
                try {
                    if ((File.GetAttributes(data) & FileAttributes.ReparsePoint) != 0) emptyData = false;
                    else emptyData = Directory.GetFileSystemEntries(data).Length == 0;
                } catch (Exception) { emptyData = false; }
            }
            if (emptyData) {
                resumeUnclaimed = true;
                return "An unfinished TOEFL House ERP setup was detected with no institute data yet.\r\n\r\n" +
                    "Select OK to resume installation using the existing launcher. No files will be deleted.";
            }
            return "Partial TOEFL House ERP data was detected and preserved.\r\n\r\n" +
                "Select OK to open the existing launcher so you can check health or contact support. No records will be overwritten.";
        }
        string installedVersion = "";
        string installedRev = "";
        string manifestPath = Path.Combine(product, "release", "manifest.json");
        try {
            if (File.Exists(manifestPath) && (File.GetAttributes(manifestPath) & FileAttributes.ReparsePoint) == 0) {
                string text = File.ReadAllText(manifestPath);
                var vm = Regex.Match(text, "\"release_version\"\\s*:\\s*\"([A-Za-z0-9._+-]{1,40})\"");
                if (vm.Success) installedVersion = vm.Groups[1].Value;
                var rm = Regex.Match(text, "\"source_revision\"\\s*:\\s*\"([a-f0-9]{12,40})\"");
                if (rm.Success) installedRev = rm.Groups[1].Value;
            }
        } catch (Exception) { }
        string tagMatch = "";
        string planUrl = plan.Url != null ? plan.Url.AbsoluteUri : "";
        var tm = Regex.Match(planUrl, "internal-setup-([a-f0-9]{12})/");
        if (tm.Success) tagMatch = tm.Groups[1].Value;
        bool sameBuild = !String.IsNullOrEmpty(tagMatch) && !String.IsNullOrEmpty(installedRev) &&
            installedRev.StartsWith(tagMatch, StringComparison.OrdinalIgnoreCase);
        bool olderOrDifferent = !String.IsNullOrEmpty(tagMatch) && !String.IsNullOrEmpty(installedRev) && !sameBuild;
        string details = !String.IsNullOrEmpty(installedVersion)
            ? "Installed version: " + installedVersion + (!String.IsNullOrEmpty(installedRev) ? " (" + installedRev.Substring(0, Math.Min(12, installedRev.Length)) + ")" : "") + "\r\n"
            : "";
        if (olderOrDifferent) {
            return "State: Existing installation (different build detected)\r\n" + details +
                "This installer targets build: " + tagMatch + "\r\n\r\n" +
                "To protect institute records, unsigned internal Setup never overwrites an existing installation automatically. " +
                "Select OK to open your installed ERP (where you can run Back Up Now, Verify Backup, System health, Connect Online Access, or signed updates).";
        }
        if (sameBuild) {
            return "State: TOEFL House ERP is already installed and up to date.\r\n" + details + "\r\n" +
                "Select OK to open the existing ERP launcher now. No files or records will be replaced.";
        }
        return "TOEFL House ERP is already installed. Open the existing ERP now? You can check for approved updates or use its support options. No files or records will be replaced.";
    }

    private static void OpenInstalledERP(string root, string desktop, OnlinePlan plan) {
        ExistingLauncherPath(root, desktop);
        string target = Path.Combine(root, "Customer");
        bool resumeUnclaimed;
        string message = ClassifyInternalState(target, plan, out resumeUnclaimed);
        if (MessageBox.Show(
            message,
            resumeUnclaimed ? "TOEFL House ERP - Resume Setup" : "TOEFL House ERP",
            MessageBoxButtons.OKCancel, MessageBoxIcon.Information)
            != DialogResult.OK) return;
        string script = ExistingLauncherPath(root, desktop);
        string powershell = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),
            "WindowsPowerShell", "v1.0", "powershell.exe");
        string args = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + script + "\"" +
            (resumeUnclaimed ? " -AutoInstall" : "");
        var start = new ProcessStartInfo(powershell, args) {
            WorkingDirectory = target, UseShellExecute = false, CreateNoWindow = true
        };
        start.EnvironmentVariables.Remove("PSModulePath");
        start.EnvironmentVariables["TH_MANAGEMENT_LAUNCH"] = "1";
        using (Process process = Process.Start(start)) {
            if (process == null || (process.WaitForExit(3000) && process.ExitCode != 0))
                throw new InvalidDataException("Windows could not open the existing ERP. No installation was changed.");
        }
    }
#endif

    private static bool DetermineRoute(string root, OnlinePlan plan) {
#if INTERNAL_ONLINE_SETUP || TEST_BUILD
        // Unsigned factory distribution is never update authority.
        RefuseExistingInstallation(root);
        return false;
#else
        bool managed = DetectInstallation(root,
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), true);
        if (managed) {
            // The online bootstrap itself must authenticate to the exact
            // publisher before routing an existing installation.
            InstallerTrust.VerifySignedInstaller(Application.ExecutablePath, plan.Signer);
        }
        return managed;
#endif
    }
    [STAThread]
    public static int Main(string[] args) {
        try {
            OnlinePlan plan = OnlinePlan.Read();
#if TEST_BUILD
            // Disposable CI only. Production builds never compile this entry.
            // Neither Authenticode policy nor launch is bypassable in production.
            if (args.Length == 2 && args[0] == "--probe-capacity") {
                long free;
                if (!Int64.TryParse(args[1], out free)) return 1;
                try { OnlineDownloader.RequireDiskCapacity(free, plan.Bytes); return 0; }
                catch (SetupRequirementException) { return 1; }
            }
            if (args.Length == 2 && args[0] == "--probe-download") {
                OnlineDownloader.Download(plan, args[1], null);
                Console.WriteLine("TEST_ONLY_NO_LAUNCH: download integrity verified");
                return 0;
            }
            if (args.Length == 3 && args[0] == "--probe-existing-launcher") {
                Console.WriteLine(ExistingLauncherPath(args[1], args[2]));
                return 0;
            }
            if (args.Length == 3 && args[0] == "--probe-managed-route") {
                bool managed = DetectInstallation(args[1], args[2], true);
                Console.WriteLine(managed ? "TEST_ONLY_UPDATE_ROUTE" : "TEST_ONLY_FRESH_ROUTE");
                return 0;
            }
            if (args.Length == 2 && args[0] == "--probe-installation") {
                RefuseExistingInstallation(args[1]);
                Console.WriteLine("TEST_ONLY_NO_LAUNCH: no installation found");
                return 0;
            }
#endif
            if (args.Length != 0) throw new InvalidDataException("Unsupported setup arguments.");
            string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TOEFL House ERP");
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
#if INTERNAL_ONLINE_SETUP
            string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            if (DetectInstallation(root, desktop, true)) {
                OpenInstalledERP(root, desktop, plan);
                return 0;
            }
#endif
            bool existing = DetermineRoute(root, plan);
            Application.Run(new OnlineSetup(plan, root, existing));
            return 0;
        } catch (Exception error) {
#if TEST_BUILD
            if ((args.Length == 2 && (args[0] == "--probe-download" || args[0] == "--probe-installation")) ||
                (args.Length == 3 && (args[0] == "--probe-managed-route" || args[0] == "--probe-existing-launcher"))) {
                Console.Error.WriteLine("Synthetic operation refused: " + error.Message);
                return 1;
            }
#endif
            MessageBox.Show(error.Message, "TOEFL House Online Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
