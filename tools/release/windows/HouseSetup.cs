// TOEFL House ERP - the single universal Windows launcher.
//
// ONE executable performs the whole lifecycle. It extracts the verified
// payload it carries and then asks the payload's own lifecycle engine what
// this computer needs:
//
//   no installation          -> fresh installation
//   older installation       -> in-place upgrade (backup, migrate, verify)
//   same version             -> repair (or open when healthy)
//   newer installation       -> safe refusal, nothing is changed
//   interrupted operation    -> resume from the journal
//
// The installer never decides policy itself: product\host_lifecycle.py owns
// the decision, the backup, the migration, the rollback and the evidence.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("TOEFL House ERP Setup")]
[assembly: System.Reflection.AssemblyProduct("TOEFL House ERP")]
[assembly: System.Reflection.AssemblyCompany("TOEFL House")]

public static class Program
{
    const int FooterSize = 48;
    const int MaxPayloadEntries = 20000;
    const long MaxUnpackedBytes = 16L * 1024 * 1024 * 1024;
    const string ProductName = "TOEFL House ERP";
    const string InstallerVersion = "2026.12.08";

    static string StagingPath = null;
    static bool ExistingInstallation = false;
    static string InstallRoot = null;

    [STAThread]
    public static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            if (args.Length == 1 && args[0] == "--verify-payload")
            {
                VerifyExecutablePayload();
                Console.WriteLine("installer payload verified");
                return 0;
            }
            if (args.Length == 1 && args[0] == "--self-test")
            {
                return SelfTest();
            }
            bool dailyOpen = false;
            if (args.Length == 1 && args[0] == "-Open")
            {
                dailyOpen = true;
            }
            else if (args.Length != 0)
            {
                throw new Exception("This Setup does not accept command-line options.");
            }

            InstallRoot = ResolveInstallRoot();
            ExistingInstallation = InstallationExists();
            // The daily shortcut must not extract a multi-gigabyte installer,
            // refresh code, or apply an upgrade. Use the existing verified
            // daily launcher, which owns local-engine and image checks.
            if (dailyOpen) {
                if (!ExistingInstallation) throw new Exception("No verified installed ERP was found.");
                string launcher = Path.Combine(InstallRoot, "TOEFL House ERP.vbs");
                if (!File.Exists(launcher) || (File.GetAttributes(launcher) & FileAttributes.ReparsePoint) != 0)
                    throw new Exception("The installed daily launcher is missing or redirected.");
                string wscript = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "wscript.exe");
                Process.Start(new ProcessStartInfo(wscript, Quote(launcher)) { WorkingDirectory = InstallRoot, UseShellExecute = false, CreateNoWindow = true });
                return 0;
            }
            // This rewrite is not production-qualified. Do not execute its
            // mutating lifecycle outside a disposable hosted rehearsal.
            if (Environment.GetEnvironmentVariable("GITHUB_ACTIONS") != "true" ||
                Environment.GetEnvironmentVariable("TH_ACCEPTANCE") != "1")
                throw new Exception("Experimental lifecycle Setup: disposable CI only. No installation was changed.");
            // Everything below is reachable only under that guard: there is no
            // operator on the runner, so the invocation itself is the consent
            // and the engine's exit code is the verdict. A customer Setup
            // always shows its dialogs; this one must never wait for a click
            // that cannot come.
            bool interactive = false;
            if (!ExistingInstallation && Directory.Exists(InstallRoot))
                throw new Exception("An incomplete installation folder exists. It was preserved; no fresh install was attempted.");
            string mode;
            if (!ExistingInstallation)
            {
                mode = "install";
                if (!Confirm("Welcome to TOEFL House ERP",
                        "This computer does not have TOEFL House ERP yet.\r\n\r\n" +
                        "Setup will install the ERP system, start it, and open it for you. " +
                        "No technical knowledge is needed.",
                        "Install ERP")) return 0;
            }
            else
            {
                mode = "servicing";
            }

            StagingPath = ExtractPayload();
            string engine = Path.Combine(StagingPath, "product", "host_lifecycle.py");
            if (!File.Exists(engine))
                throw new Exception("The Setup package is incomplete: its lifecycle engine is missing.");
            string python = FindPython(StagingPath);
            // Never store the location of a disposable download as a daily shortcut target.
            if (mode == "servicing")
            {
                // One decision: upgrade, repair, refuse a downgrade or finish
                // an interrupted operation. Nothing is reinstalled.
                return RunCommand(python, engine, "upgrade", InstallRoot, interactive);
            }
            return RunCommand(python, engine, "install", InstallRoot, interactive);
        }
        catch (Exception error)
        {
            Environment.ExitCode = 1;
            // The hosted rehearsal has no operator to dismiss an error
            // dialog: the build's -Wait on --verify-payload/--self-test would
            // never return. Record the cause next to the EXE so the invoking
            // step can report it, and return the failure code.
            if (Environment.GetEnvironmentVariable("GITHUB_ACTIONS") == "true" &&
                Environment.GetEnvironmentVariable("TH_ACCEPTANCE") == "1")
            {
                Console.Error.WriteLine("Setup failed: " + error.Message);
                try
                {
                    File.WriteAllText(Application.ExecutablePath + ".error.txt", error.ToString());
                }
                catch (Exception) { }
                return 1;
            }
            MessageBox.Show(error.Message, ProductName + " Setup",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            CleanupStaging();
        }
    }

    // ------------------------------------------------------------------
    // Layout
    // ------------------------------------------------------------------

    public static bool InstallationExists()
    {
        string data = Path.Combine(InstallRoot, "product", "data");
        return File.Exists(Path.Combine(data, "secrets", "db.env"))
            && File.Exists(Path.Combine(data, "sites", "toeflhouse.localhost", "site_config.json"));
    }

    public static string ResolveInstallRoot()
    {
        // One identity for every installation and every future Setup. A Setup
        // published today and a Setup published next year resolve the same
        // folder, which is what makes an in-place upgrade possible at all.
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (string.IsNullOrEmpty(local))
            throw new Exception("This Windows account has no local application folder.");
        // Exactly the folder every previously published Setup created:
        //   %LOCALAPPDATA%\TOEFL House ERP\Customer\product\data
        // Upgrading therefore always lands on the existing data, and a future
        // Setup resolves the same folder without asking the operator anything.
        string root = Path.Combine(Path.Combine(local, ProductName), "Customer");
        if (Directory.Exists(Path.Combine(Path.Combine(local, ProductName), "App")))
            throw new Exception("An alternate ERP installation folder exists. Both locations were preserved; no installation was attempted.");
        if (Directory.Exists(root))
        {
            FileAttributes attributes = File.GetAttributes(root);
            if ((attributes & FileAttributes.ReparsePoint) != 0)
                throw new Exception("The TOEFL House ERP installation folder is redirected. " +
                    "It was preserved and nothing was changed.");
        }
        return root;
    }

    public static string FindPython(string staging)
    {
        string bundled = Path.Combine(staging, "runtime", "python.exe");
        if (!File.Exists(bundled))
            throw new Exception("The Setup package is incomplete: it has no application runtime. " +
                "Download a complete Setup from the official release page.");
        return bundled;
    }

    // ------------------------------------------------------------------
    // Payload
    // ------------------------------------------------------------------

    static string ExtractPayload()
    {
        string exe = Application.ExecutablePath;
        long footer;
        long length;
        byte[] expected;
        using (FileStream input = File.OpenRead(exe))
        {
            footer = FindFooter(input);
            input.Position = footer;
            using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true))
            {
                if (Encoding.ASCII.GetString(reader.ReadBytes(8)) != "THSETUP1")
                    throw new Exception("This Setup file is damaged.");
                length = reader.ReadInt64();
                expected = reader.ReadBytes(32);
            }
            if (length <= 0 || length > footer)
                throw new Exception("This Setup file is damaged.");
            string digest = BitConverter.ToString(expected).Replace("-", "").ToLowerInvariant();
            string marker = Path.Combine(InstallRoot, "data", "lifecycle", "payload-" + digest + ".ok");
            // A verified payload is staged once per identity, so opening Setup
            // again never re-extracts a gigabyte of application code.
            if (File.Exists(marker))
            {
                string cached = Path.Combine(InstallRoot, "data", "lifecycle", "payload-" + digest);
                if (Directory.Exists(Path.Combine(cached, "product")))
                    return cached;
            }
            string parent = Path.GetDirectoryName(InstallRoot);
            Directory.CreateDirectory(parent);
            string staging = Path.Combine(parent, ".setup-" + Guid.NewGuid().ToString("N").Substring(0, 12));
            Directory.CreateDirectory(staging);
            StagingPath = staging;
            string payload = Path.Combine(staging, "payload.zip");
            using (Form progress = CreateProgressWindow())
            {
                progress.Show();
                Application.DoEvents();
                input.Position = footer - length;
                using (SHA256 hash = SHA256.Create())
                using (FileStream output = File.Create(payload))
                {
                    byte[] buffer = new byte[1024 * 1024];
                    long remaining = length;
                    while (remaining > 0)
                    {
                        int count = input.Read(buffer, 0, (int)Math.Min(buffer.Length, remaining));
                        if (count == 0) throw new Exception("This Setup file is truncated.");
                        output.Write(buffer, 0, count);
                        hash.TransformBlock(buffer, 0, count, buffer, 0);
                        remaining -= count;
                        Application.DoEvents();
                    }
                    hash.TransformFinalBlock(new byte[0], 0, 0);
                    if (BitConverter.ToString(hash.Hash) != BitConverter.ToString(expected))
                        throw new Exception("This Setup file failed its integrity check. Download it again.");
                }
                string extracted = Path.Combine(staging, "payload");
                Directory.CreateDirectory(extracted);
                ExtractArchive(payload, extracted);
                File.Delete(payload);
                string cachedRoot = Path.Combine(InstallRoot, "data", "lifecycle", "payload-" + digest);
                Directory.CreateDirectory(Path.GetDirectoryName(cachedRoot));
                if (!Directory.Exists(cachedRoot))
                {
                    try { Directory.Move(extracted, cachedRoot); }
                    catch (IOException) { cachedRoot = extracted; }
                }
                try
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(marker));
                    string setupDigest;
                    using (SHA256 hash = SHA256.Create())
                    using (FileStream raw = File.OpenRead(exe))
                        setupDigest = BitConverter.ToString(hash.ComputeHash(raw)).Replace("-", "").ToLowerInvariant();
                    File.WriteAllText(marker, setupDigest + Environment.NewLine);
                }
                catch (IOException) { /* the payload stays usable; only caching is best effort */ }
                return cachedRoot;
            }
        }
    }

    static Form CreateProgressWindow()
    {
        Form form = new Form();
        form.Text = ProductName + " Setup";
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        form.ClientSize = new Size(560, 120);
        form.Font = new Font("Segoe UI", 11);
        form.BackColor = Color.White;
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false; form.MinimizeBox = false; form.ControlBox = false;
        Label label = new Label();
        label.Text = "Preparing the verified application files. Please wait...";
        label.Dock = DockStyle.Fill;
        label.TextAlign = ContentAlignment.MiddleCenter;
        form.Controls.Add(label);
        return form;
    }

    public static long FindFooter(FileStream input)
    {
        using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true))
        {
            if (input.Length < FooterSize) throw new Exception("This Setup file is incomplete.");
            long last = input.Length - FooterSize;
            input.Position = last;
            if (Encoding.ASCII.GetString(reader.ReadBytes(8)) == "THSETUP1") return last;
            if (input.Length < 64) throw new Exception("This Setup file is invalid.");
            input.Position = 60;
            int pe = reader.ReadInt32();
            if (pe < 64 || pe > input.Length - 256) throw new Exception("This Setup file is invalid.");
            input.Position = pe;
            if (reader.ReadUInt32() != 0x00004550) throw new Exception("This Setup file is invalid.");
            long optional = pe + 24;
            input.Position = optional;
            ushort magic = reader.ReadUInt16();
            if (magic != 0x20b && magic != 0x10b) throw new Exception("This Setup file is invalid.");
            input.Position = optional + (magic == 0x20b ? 112 : 96) + 32;
            long certificate = reader.ReadUInt32();
            long size = reader.ReadUInt32();
            if (certificate < FooterSize || size < 8 || certificate + size > input.Length)
                throw new Exception("This Setup signature table is invalid.");
            for (int padding = 0; padding < 8; padding++)
            {
                long position = certificate - FooterSize - padding;
                if (position < 0) continue;
                input.Position = position;
                if (Encoding.ASCII.GetString(reader.ReadBytes(8)) == "THSETUP1") return position;
            }
            throw new Exception("This Setup does not contain an application payload.");
        }
    }

    public static void ExtractArchive(string archivePath, string destination)
    {
        string prefix = Path.GetFullPath(destination) + Path.DirectorySeparatorChar;
        HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        using (ZipArchive archive = ZipFile.OpenRead(archivePath))
        {
            if (archive.Entries.Count > MaxPayloadEntries)
                throw new Exception("This Setup package contains too many files.");
            long expanded = 0;
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                string raw = entry.FullName;
                if (string.IsNullOrEmpty(raw) || raw.Contains("\\") ||
                    entry.Length < 0 || entry.Length > MaxUnpackedBytes - expanded)
                    throw new Exception("This Setup package is unsafe.");
                expanded += entry.Length;
                foreach (string segment in raw.TrimEnd('/').Split('/'))
                {
                    if (string.IsNullOrEmpty(segment) || segment == "." || segment == ".." ||
                        segment.TrimEnd(' ', '.') != segment || IsDeviceName(segment))
                        throw new Exception("This Setup package contains an unsafe path.");
                }
                string name = raw.Replace('/', Path.DirectorySeparatorChar);
                string path = Path.GetFullPath(Path.Combine(destination, name));
                if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
                    Path.IsPathRooted(name) || name.Contains(":") || !names.Add(path) ||
                    ((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000)
                    throw new Exception("This Setup package contains an unsafe path.");
            }
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                string path = Path.GetFullPath(Path.Combine(destination,
                    entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                if (entry.Name.Length == 0) Directory.CreateDirectory(path);
                else
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    entry.ExtractToFile(path, true);
                }
                Application.DoEvents();
            }
        }
    }

    static bool IsDeviceName(string segment)
    {
        string stem = segment.Split('.')[0].ToUpperInvariant();
        if (stem == "CON" || stem == "PRN" || stem == "AUX" || stem == "NUL") return true;
        if (stem.Length == 4 && (stem.StartsWith("COM") || stem.StartsWith("LPT")) &&
            stem[3] >= '1' && stem[3] <= '9') return true;
        return false;
    }

    static void VerifyExecutablePayload()
    {
        using (FileStream input = File.OpenRead(Application.ExecutablePath))
        {
            long footer = FindFooter(input);
            input.Position = footer + 8;
            long length;
            byte[] expected;
            using (BinaryReader reader = new BinaryReader(input, Encoding.UTF8, true))
            {
                length = reader.ReadInt64();
                expected = reader.ReadBytes(32);
            }
            if (length <= 0 || length > footer) throw new Exception("Invalid installer payload.");
            input.Position = footer - length;
            using (SHA256 hash = SHA256.Create())
            {
                byte[] buffer = new byte[1024 * 1024];
                long remaining = length;
                while (remaining > 0)
                {
                    int count = input.Read(buffer, 0, (int)Math.Min(buffer.Length, remaining));
                    if (count == 0) throw new Exception("Truncated installer.");
                    hash.TransformBlock(buffer, 0, count, buffer, 0);
                    remaining -= count;
                }
                hash.TransformFinalBlock(new byte[0], 0, 0);
                if (BitConverter.ToString(hash.Hash) != BitConverter.ToString(expected))
                    throw new Exception("Installer integrity check failed.");
            }
        }
    }

    // ------------------------------------------------------------------
    // Running the lifecycle engine
    // ------------------------------------------------------------------

    /// <summary>Runs the payload engine and shows its progress and verdict.</summary>
    public static int RunCommand(string python, string engine, string command, string root, bool interactive)
    {
        List<string> failed = new List<string>();
        using (Form window = CreateLifecycleWindow())
        {
            Label status = (Label)window.Controls["statusLabel"];
            TextBox log = (TextBox)window.Controls["logBox"];
            window.Show();
            Application.DoEvents();

            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = python;
            start.Arguments = Quote(engine) + " --root " + Quote(root) + " " + command;
            start.WorkingDirectory = StagingPath;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            start.StandardOutputEncoding = Encoding.UTF8;
            start.StandardErrorEncoding = Encoding.UTF8;
            start.EnvironmentVariables.Remove("PSModulePath");
            // The explicitly scoped hosted rehearsal uses only this loopback
            // endpoint. A customer installation never uses the test engine.
            if (start.EnvironmentVariables["GITHUB_ACTIONS"] != "true" ||
                start.EnvironmentVariables["TH_ACCEPTANCE"] != "1" ||
                start.EnvironmentVariables["DOCKER_HOST"] != "tcp://127.0.0.1:2375")
                start.EnvironmentVariables.Remove("DOCKER_HOST");
            start.EnvironmentVariables.Remove("DOCKER_CONTEXT");

            string payload = null;
            using (Process process = new Process())
            {
                process.StartInfo = start;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs data)
                {
                    if (data.Data == null) return;
                    string line = data.Data;
                    if (line.StartsWith("TH_HOST"))
                    {
                        payload = line.Substring("TH_HOST".Length);
                        return;
                    }
                    if (line.StartsWith("[setup]"))
                    {
                        string text = line.Substring(7).Trim();
                        window.BeginInvoke((MethodInvoker)delegate { status.Text = text; });
                    }
                    else if (line.Length > 0)
                    {
                        failed.Add(line);
                        if (failed.Count > 200) failed.RemoveAt(0);
                    }
                };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs data)
                {
                    if (data.Data != null && data.Data.Length > 0 && failed.Count < 400) failed.Add(data.Data);
                };
                if (!process.Start())
                    throw new Exception("Windows could not start the ERP lifecycle engine.");
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                while (!process.WaitForExit(150))
                    Application.DoEvents();
                process.WaitForExit();
                window.Hide();
                Application.DoEvents();
                int code = process.ExitCode;
                Result result = ParseResult(payload);
                return Report(result, code, failed, interactive);
            }
        }
    }

    public sealed class Result
    {
        public string Status = "";
        public string Summary = "";
        public string Version = "";
        public string FromVersion = "";
        public string Backup = "";
        public string Code = "";
        public string Detail = "";
    }

    public static Result ParseResult(string payload)
    {
        Result result = new Result();
        if (string.IsNullOrEmpty(payload)) return result;
        try
        {
            // A deliberately tiny JSON reader: the engine document is flat.
            foreach (string key in new string[] { "status", "summary", "version",
                                                  "from_version", "backup", "code", "detail" })
            {
                string value = ReadString(payload, key);
                if (value == null) continue;
                switch (key)
                {
                    case "status": result.Status = value; break;
                    case "summary": result.Summary = value; break;
                    case "version": result.Version = value; break;
                    case "from_version": result.FromVersion = value; break;
                    case "backup": result.Backup = value; break;
                    case "code": result.Code = value; break;
                    case "detail": result.Detail = value; break;
                }
            }
        }
        catch (Exception) { }
        return result;
    }

    static string ReadString(string json, string key)
    {
        string needle = "\"" + key + "\":\"";
        int start = json.IndexOf(needle, StringComparison.Ordinal);
        if (start < 0) return null;
        StringBuilder value = new StringBuilder();
        int index = start + needle.Length;
        while (index < json.Length)
        {
            char character = json[index];
            if (character == '"') return value.ToString();
            if (character == '\\' && index + 1 < json.Length)
            {
                index++;
                char escaped = json[index];
                switch (escaped)
                {
                    case 'n': value.Append('\n'); break;
                    case 'r': value.Append('\r'); break;
                    case 't': value.Append('\t'); break;
                    case 'u':
                        if (index + 4 < json.Length)
                        {
                            value.Append((char)Convert.ToInt32(json.Substring(index + 1, 4), 16));
                            index += 4;
                        }
                        break;
                    default: value.Append(escaped); break;
                }
            }
            else value.Append(character);
            index++;
        }
        return null;
    }

    static int Report(Result result, int exitCode, List<string> diagnostics, bool interactive)
    {
        string summary = result.Summary;
        if (string.IsNullOrEmpty(summary)) summary = DefaultSummary(result, exitCode);
        if (!interactive)
        {
            // The hosted rehearsal reads the exit code; a modal verdict window
            // would wait for a click that never comes, and the browser tab it
            // would open has no reader either.
            Console.WriteLine(summary);
            if (!string.IsNullOrEmpty(result.Code)) Console.WriteLine("Reference: " + result.Code);
            if (exitCode != 0) Console.WriteLine("Setup failed (exit code " + exitCode + ").");
            return exitCode;
        }
        bool success = exitCode == 0 || exitCode == 10 || exitCode == 11;
        if (success)
        {
            if (result.Status == "opened" || result.Status == "already-open")
            {
                OpenBrowser();
                if (result.Status == "already-open")
                    return exitCode;
            }
            using (Form done = CreateDoneWindow(summary, result, diagnostics, exitCode == 10))
                done.ShowDialog();
            if (exitCode == 10 || result.Status == "installed" || result.Status == "opened")
                OpenBrowser();
            return exitCode;
        }
        MessageBoxIcon icon = exitCode == 20 ? MessageBoxIcon.Warning : MessageBoxIcon.Error;
        string text = summary;
        if (!string.IsNullOrEmpty(result.Code)) text += "\r\n\r\nReference: " + result.Code;
        using (Form problem = CreateProblemWindow(text, result, diagnostics))
            problem.ShowDialog();
        return exitCode;
    }

    static string DefaultSummary(Result result, int exitCode)
    {
        if (exitCode == 0) return "TOEFL House ERP is ready.";
        if (exitCode == 10) return "TOEFL House ERP was upgraded. All records were verified.";
        if (exitCode == 11) return "TOEFL House ERP is already up to date and healthy.";
        if (exitCode == 20) return "Setup stopped safely. Nothing was changed.";
        if (exitCode == 21) return "The upgrade was rolled back. Your data is unchanged.";
        if (exitCode == 22) return "The upgrade stopped and needs support. A verified backup is kept.";
        return "Setup stopped. Your existing ERP data was not changed.";
    }

    static void OpenBrowser()
    {
        try { Process.Start(new ProcessStartInfo("http://127.0.0.1:8000/") { UseShellExecute = true }); }
        catch (Exception) { }
    }

    public static void CleanupStaging()
    {
        if (StagingPath == null || StagingPath.Length == 0) return;
        try
        {
            if (Directory.Exists(StagingPath) && StagingPath.Contains(".setup-"))
                Directory.Delete(StagingPath, true);
        }
        catch (Exception) { /* an interrupted staging folder is never an installation */ }
    }

    static string Quote(string value) { return "\"" + value + "\""; }

    // ------------------------------------------------------------------
    // Windows
    // ------------------------------------------------------------------

    public static Form CreateLifecycleWindow()
    {
        Form form = new Form();
        form.Text = ProductName + " Setup";
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        form.ClientSize = new Size(640, 300);
        form.Font = new Font("Segoe UI", 10);
        form.BackColor = Color.White;
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false; form.MinimizeBox = false;
        form.ControlBox = false;
        Label heading = new Label();
        heading.Text = ProductName;
        heading.Font = new Font("Segoe UI", 18, FontStyle.Bold);
        heading.ForeColor = Color.FromArgb(228, 6, 19);
        heading.SetBounds(24, 16, 560, 36);
        Label status = new Label();
        status.Name = "statusLabel";
        status.Text = "Checking this computer...";
        status.SetBounds(26, 58, 590, 44);
        TextBox log = new TextBox();
        log.Name = "logBox";
        log.Multiline = true;
        log.ReadOnly = true;
        log.ScrollBars = ScrollBars.Vertical;
        log.SetBounds(26, 108, 590, 172);
        log.BackColor = Color.FromArgb(247, 249, 252);
        form.Controls.Add(heading);
        form.Controls.Add(status);
        form.Controls.Add(log);
        return form;
    }

    static Form CreateDoneWindow(string summary, Result result, List<string> diagnostics, bool upgraded)
    {
        Form form = new Form();
        form.Text = ProductName + " Setup";
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        form.ClientSize = new Size(560, 240);
        form.Font = new Font("Segoe UI", 10);
        form.BackColor = Color.White;
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false; form.MinimizeBox = false;
        Label heading = new Label();
        heading.Text = upgraded ? "Upgrade complete" : "Setup complete";
        heading.Font = new Font("Segoe UI", 15, FontStyle.Bold);
        heading.ForeColor = Color.FromArgb(228, 6, 19);
        heading.SetBounds(22, 16, 500, 30);
        Label text = new Label();
        text.Text = summary;
        text.SetBounds(24, 52, 512, 96);
        Button open = new Button();
        open.Text = "Open ERP";
        open.SetBounds(250, 176, 130, 36);
        Button details = new Button();
        details.Text = "Details";
        details.SetBounds(392, 176, 130, 36);
        Button close = new Button();
        close.Text = "Close";
        close.SetBounds(110, 176, 130, 36);
        open.Click += delegate(object sender, EventArgs eventArgs) { form.DialogResult = DialogResult.OK; };
        details.Click += delegate(object sender, EventArgs eventArgs)
        {
            StringBuilder builder = new StringBuilder();
            if (!string.IsNullOrEmpty(result.Version)) builder.AppendLine("Version: " + result.Version);
            if (!string.IsNullOrEmpty(result.FromVersion)) builder.AppendLine("Upgraded from: " + result.FromVersion);
            if (!string.IsNullOrEmpty(result.Backup)) builder.AppendLine("Verified backup: " + result.Backup);
            builder.AppendLine();
            foreach (string line in diagnostics) builder.AppendLine(line);
            MessageBox.Show(form, builder.ToString(), "Setup details",
                MessageBoxButtons.OK, MessageBoxIcon.Information);
        };
        close.Click += delegate(object sender, EventArgs eventArgs) { form.DialogResult = DialogResult.Cancel; };
        form.Controls.Add(heading); form.Controls.Add(text);
        form.Controls.Add(open); form.Controls.Add(details); form.Controls.Add(close);
        form.AcceptButton = open;
        return form;
    }

    static Form CreateProblemWindow(string summary, Result result, List<string> diagnostics)
    {
        Form form = new Form();
        form.Text = ProductName + " Setup";
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        form.ClientSize = new Size(560, 260);
        form.Font = new Font("Segoe UI", 10);
        form.BackColor = Color.White;
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false; form.MinimizeBox = false;
        Label heading = new Label();
        heading.Text = "Setup needs attention";
        heading.Font = new Font("Segoe UI", 15, FontStyle.Bold);
        heading.ForeColor = Color.FromArgb(228, 6, 19);
        heading.SetBounds(22, 16, 500, 30);
        Label text = new Label();
        text.Text = summary;
        text.SetBounds(24, 52, 512, 120);
        Button details = new Button();
        details.Text = "Details";
        details.SetBounds(290, 204, 120, 36);
        Button close = new Button();
        close.Text = "Close";
        close.SetBounds(422, 204, 120, 36);
        details.Click += delegate(object sender, EventArgs eventArgs)
        {
            StringBuilder builder = new StringBuilder();
            if (!string.IsNullOrEmpty(result.Code)) builder.AppendLine("Reference: " + result.Code);
            if (!string.IsNullOrEmpty(result.Detail)) builder.AppendLine(result.Detail);
            builder.AppendLine();
            foreach (string line in diagnostics) builder.AppendLine(line);
            MessageBox.Show(form, builder.ToString(), "Setup details",
                MessageBoxButtons.OK, MessageBoxIcon.Information);
        };
        close.Click += delegate(object sender, EventArgs eventArgs) { form.DialogResult = DialogResult.Cancel; };
        form.Controls.Add(heading); form.Controls.Add(text);
        form.Controls.Add(details); form.Controls.Add(close);
        form.AcceptButton = close;
        return form;
    }

    static bool Confirm(string title, string message, string acceptText)
    {
        // Reaching Confirm already implies the disposable-rehearsal guard in
        // Main (GITHUB_ACTIONS + TH_ACCEPTANCE): the runner's own invocation
        // is the consent, and nobody is there to click the button.
        if (Environment.GetEnvironmentVariable("GITHUB_ACTIONS") == "true" &&
            Environment.GetEnvironmentVariable("TH_ACCEPTANCE") == "1")
            return true;
        using (Form dialog = new Form())
        {
            dialog.Text = title;
            try { dialog.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
            dialog.ClientSize = new Size(560, 280);
            dialog.Font = new Font("Segoe UI", 10);
            dialog.BackColor = Color.White;
            dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
            dialog.StartPosition = FormStartPosition.CenterScreen;
            dialog.MaximizeBox = false; dialog.MinimizeBox = false;
            Label heading = new Label();
            heading.Text = title;
            heading.Font = new Font("Segoe UI", 16, FontStyle.Bold);
            heading.ForeColor = Color.FromArgb(228, 6, 19);
            heading.SetBounds(22, 16, 500, 32);
            Label text = new Label();
            text.Text = message;
            text.SetBounds(24, 56, 512, 140);
            Button accept = new Button();
            accept.Name = "AcceptSetup";
            accept.Text = acceptText;
            accept.SetBounds(286, 220, 130, 38);
            accept.DialogResult = DialogResult.OK;
            Button cancel = new Button();
            cancel.Name = "CancelSetup";
            cancel.Text = "Cancel";
            cancel.SetBounds(424, 220, 100, 38);
            cancel.DialogResult = DialogResult.Cancel;
            dialog.Controls.Add(heading); dialog.Controls.Add(text);
            dialog.Controls.Add(accept); dialog.Controls.Add(cancel);
            dialog.AcceptButton = accept;
            dialog.CancelButton = cancel;
            return dialog.ShowDialog() == DialogResult.OK;
        }
    }

    // ------------------------------------------------------------------
    // Provider self-test: proves the compiled launcher without Windows GUIs.
    // ------------------------------------------------------------------

    static int SelfTest()
    {
        string folder = Path.Combine(Path.GetTempPath(), "th-selftest-" + Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(folder);
            string archive = Path.Combine(folder, "payload.zip");
            using (ZipArchive zip = ZipFile.Open(archive, ZipArchiveMode.Create))
            {
                using (StreamWriter writer = new StreamWriter(
                    zip.CreateEntry("product/version.txt").Open(), new UTF8Encoding(false)))
                    writer.Write("2026.12.01");
            }
            string extracted = Path.Combine(folder, "payload");
            Directory.CreateDirectory(extracted);
            ExtractArchive(archive, extracted);
            if (!File.Exists(Path.Combine(extracted, "product", "version.txt")))
                throw new Exception("self-test: extraction failed");
            int bodyLength;
            using (FileStream stream = File.Create(Path.Combine(folder, "footer.txt")))
            {
                byte[] body = Encoding.ASCII.GetBytes("stub-bytes-0123456789");
                bodyLength = body.Length;
                stream.Write(body, 0, body.Length);
                BinaryWriter writer = new BinaryWriter(stream);
                writer.Write(Encoding.ASCII.GetBytes("THSETUP1"));
                writer.Write((long)16);
                writer.Write(new byte[32]);
                writer.Flush();
            }
            using (FileStream stream = File.OpenRead(Path.Combine(folder, "footer.txt")))
            {
                // FindFooter returns the offset where the magic sits, i.e.
                // exactly the body length that was written above.
                if (FindFooter(stream) != bodyLength) throw new Exception("self-test: footer discovery failed");
            }
            Result parsed = ParseResult("{\"status\":\"upgraded\",\"version\":\"2026.12.01\"," +
                "\"from_version\":\"2026.11.01\",\"summary\":\"Upgraded \\\"safely\\\" now\"}");
            if (parsed.Status != "upgraded" || parsed.Version != "2026.12.01" ||
                parsed.FromVersion != "2026.11.01" || parsed.Summary != "Upgraded \"safely\" now")
                throw new Exception("self-test: result parsing failed");
            foreach (string name in new string[] { "a/../b.txt", "..\\x.txt", "con.txt", "trail. " })
            {
                // ZipFile.Open(..., Create) refuses an existing file; the
                // archive from the previous step is still on disk here.
                if (File.Exists(archive)) File.Delete(archive);
                using (ZipArchive zip = ZipFile.Open(archive, ZipArchiveMode.Create))
                    zip.CreateEntry(name);
                string destination = Path.Combine(folder, "unsafe");
                Directory.CreateDirectory(destination);
                bool refused = false;
                try { ExtractArchive(archive, destination); }
                catch (Exception) { refused = true; }
                File.Delete(archive);
                if (!refused) throw new Exception("self-test: unsafe path was accepted");
                using (ZipArchive zip = ZipFile.Open(archive, ZipArchiveMode.Create))
                {
                    using (StreamWriter writer = new StreamWriter(
                        zip.CreateEntry("product/version.txt").Open(), new UTF8Encoding(false)))
                        writer.Write("2026.12.01");
                }
            }
            if (ResolveInstallRoot() == null || ResolveInstallRoot().IndexOf("TOEFL House ERP") < 0)
                throw new Exception("self-test: stable install root failed");
            Console.WriteLine("launcher self-test passed");
            return 0;
        }
        finally
        {
            try { if (Directory.Exists(folder)) Directory.Delete(folder, true); } catch (Exception) { }
        }
    }
}
