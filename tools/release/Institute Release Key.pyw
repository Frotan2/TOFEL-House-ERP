"""Local institute release-key wizard. No ERP installation or publication."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

TOOL = Path(__file__).resolve().with_name("create_update_bundle.py")


def create_key(folder: Path, passphrase: str) -> dict:
    """Call the tested signer with a pipe; no secret in argv or environment."""
    if not shutil.which("openssl"):
        raise ValueError("OpenSSL is required on the trusted release workstation.")
    if not TOOL.is_file():
        raise ValueError("The verified institute release tool is missing.")
    secret = passphrase.encode("utf-8")
    if not 16 <= len(secret) <= 4096 or any(c in secret for c in (b"\r", b"\n", b"\0")):
        raise ValueError("Use a passphrase of at least 16 UTF-8 bytes.")
    completed = subprocess.run(
        [sys.executable, "-I", str(TOOL), "init-institute-key", "--out", str(folder),
         "--passphrase-stdin"],
        input=secret, capture_output=True, check=False, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode:
        # Do not expose subprocess logs or arbitrary secret-bearing output.
        raise ValueError("Key creation refused. Use a new private folder outside the repository and check OpenSSL.")
    result = json.loads(completed.stdout)
    if result.get("status") != "institute-key-created-locally" or result.get("channel_enabled") is not False:
        raise ValueError("Unexpected key creation result.")
    return result


def main() -> None:
    root = tk.Tk()
    root.title("The TOEFL House | Release Key")
    root.geometry("660x410")
    root.minsize(620, 400)
    style = ttk.Style(root)
    style.configure("Heading.TLabel", font=("Segoe UI", 18, "bold"))
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Institute release key", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(panel, wraplength=590, justify="left", text=(
        "Create once on the trusted release workstation. The encrypted private key stays offline. "
        "Only the public trust file and its fingerprint go to the central ERP computer. "
        "This does not activate updates or publish software."
    )).pack(anchor="w", pady=(12, 16))
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TH-Release-Key"
    folder = tk.StringVar(value=str(default))
    ttk.Label(panel, text="New private key folder").pack(anchor="w")
    row = ttk.Frame(panel)
    row.pack(fill="x", pady=(4, 12))
    ttk.Entry(row, textvariable=folder).pack(side="left", fill="x", expand=True)
    def choose_parent():
        parent = filedialog.askdirectory(parent=root, title="Choose private local parent folder")
        if parent:
            folder.set(str(Path(parent) / "TH-Release-Key"))
    ttk.Button(row, text="Browse", command=choose_parent).pack(side="right", padx=(8, 0))
    status = tk.StringVar(value="No key created in this session.")
    fingerprint = tk.StringVar(value="")
    ttk.Label(panel, textvariable=status, wraplength=590).pack(anchor="w", pady=(0, 8))
    ttk.Entry(panel, textvariable=fingerprint, state="readonly").pack(fill="x")
    results = queue.Queue()
    running = False
    def copy_fingerprint():
        if fingerprint.get():
            root.clipboard_clear()
            root.clipboard_append(fingerprint.get())
    def finish():
        nonlocal running
        try:
            ok, value = results.get_nowait()
        except queue.Empty:
            root.after(100, finish)
            return
        running = False
        create.configure(state="normal")
        if ok:
            fingerprint.set(value["public_trust_sha256"])
            status.set("Created public trust file: " + value["public_trust_store"])
            copy.configure(state="normal")
        else:
            status.set("Key creation did not complete.")
            messagebox.showerror("Release key", value, parent=root)
    def begin():
        nonlocal running
        if running:
            return
        selected = Path(folder.get()).expanduser()
        if selected.exists() or not selected.parent.is_dir():
            messagebox.showerror("Release key", "Choose a new private folder. Existing keys are never overwritten.", parent=root)
            return
        first = simpledialog.askstring("Protect key", "New passphrase (at least 16 UTF-8 bytes):", show="*", parent=root)
        if first is None:
            return
        second = simpledialog.askstring("Protect key", "Repeat passphrase:", show="*", parent=root)
        if first != second:
            messagebox.showerror("Release key", "Passphrases do not match.", parent=root)
            return
        running = True
        create.configure(state="disabled")
        status.set("Creating encrypted key locally...")
        def worker():
            try:
                results.put((True, create_key(selected, first)))
            except Exception as error:
                # Deliberately avoid raw tracebacks, key bytes and subprocess logs.
                results.put((False, str(error) if isinstance(error, ValueError) else "Key creation failed safely."))
        threading.Thread(target=worker, daemon=True).start()
        root.after(100, finish)
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=14)
    create = ttk.Button(buttons, text="Create institute key", command=begin)
    create.pack(side="left")
    copy = ttk.Button(buttons, text="Copy public fingerprint", command=copy_fingerprint, state="disabled")
    copy.pack(side="left", padx=12)
    def close():
        if not running:
            root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)
    root.mainloop()


if __name__ == "__main__":
    main()
