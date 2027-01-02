"""
Slack Archiver - the window.

Paste your Slack token, pick a folder, click the big button. Click it again any time later to add
new messages to the same archive. Start it by double-clicking "Start Slack Archiver" (Windows)
or "Start Slack Archiver.command" (Mac), or run:  python slack_archiver_gui.py
"""

import logging
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import app_settings

APP_DIR = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(APP_DIR, "README.md")
ICON = os.path.join(APP_DIR, "icon.ico")
TOKEN_HELP_URL = "https://api.slack.com/apps"
DEFAULT_OUT = os.path.join(os.path.expanduser("~"), "Documents", "Slack Archive")


class QueueLogHandler(logging.Handler):
    """Sends log lines from the worker thread to the window."""

    def __init__(self, q):
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.q.put(("log", record.levelno, self.format(record)))


def open_path(path):
    """Open a file or folder with the computer's default app."""
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.worker = None
        self.stop_event = threading.Event()
        self.started_at = None
        self.refresh_job = None

        settings = app_settings.load()
        self.token = tk.StringVar(value=settings.get("token", ""))
        self.out_dir = tk.StringVar(value=settings.get("output_dir", DEFAULT_OUT))
        self.remember = tk.BooleanVar(value=settings.get("remember_token", True))
        self.show_token = tk.BooleanVar(value=False)
        self.with_files = tk.BooleanVar(value=settings.get("download_files", True))
        self.build_viewer = tk.BooleanVar(value=settings.get("build_viewer", True))
        self.include_dms = tk.BooleanVar(value=settings.get("include_dms", True))
        self.full = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Ready.")

        root.title("Slack Archiver")
        root.minsize(640, 560)
        root.geometry("760x680")
        self._build_ui()
        self._refresh_buttons()
        self.out_dir.trace_add("write", lambda *_: self._refresh_soon())
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self._poll_queue)

        if not self.token.get():
            self._log("Welcome! Paste your Slack token (see README.md for how to get one), choose a folder, "
                      "then click the big button.")
        else:
            self._log("Your token and folder from last time are filled in. Click the big button to fetch new messages.")

    # ------------------------------------------------------------------ layout

    def _build_ui(self):
        pad = {"padx": 12, "pady": 4}
        main = ttk.Frame(self.root, padding=8)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)

        # 1. Token
        box1 = ttk.LabelFrame(main, text=" 1.  Your Slack token ", padding=8)
        box1.grid(row=0, column=0, sticky="ew", **pad)
        box1.columnconfigure(0, weight=1)
        self.token_entry = ttk.Entry(box1, textvariable=self.token, show="•")
        self.token_entry.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Checkbutton(box1, text="Show", variable=self.show_token,
                        command=self._toggle_token).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(box1, text="Paste", width=7, command=self._paste_token).grid(row=0, column=3, padx=(8, 0))
        ttk.Checkbutton(box1, text="Remember on this computer", variable=self.remember).grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        help_link = ttk.Label(box1, text="How do I get a token?", foreground="#1264a3", cursor="hand2")
        help_link.grid(row=1, column=1, columnspan=3, sticky="e", pady=(6, 0))
        help_link.bind("<Button-1>", lambda e: self._open_readme())

        # 2. Folder
        box2 = ttk.LabelFrame(main, text=" 2.  Where to save the archive ", padding=8)
        box2.grid(row=1, column=0, sticky="ew", **pad)
        box2.columnconfigure(0, weight=1)
        ttk.Entry(box2, textvariable=self.out_dir).grid(row=0, column=0, sticky="ew")
        ttk.Button(box2, text="Browse…", command=self._browse).grid(row=0, column=1, padx=(8, 0))
        self.folder_hint = ttk.Label(box2, text="", foreground="#616061")
        self.folder_hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # Options
        box3 = ttk.LabelFrame(main, text=" Options ", padding=8)
        box3.grid(row=2, column=0, sticky="ew", **pad)
        ttk.Checkbutton(box3, text="Download attachments (photos, PDFs, files…)",
                        variable=self.with_files).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(box3, text="Build the offline viewer when done",
                        variable=self.build_viewer).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(box3, text="Include direct messages and group DMs",
                        variable=self.include_dms).grid(row=0, column=1, sticky="w", padx=(24, 0))
        ttk.Checkbutton(box3, text="Re-download everything (slow; picks up old edits)",
                        variable=self.full).grid(row=1, column=1, sticky="w", padx=(24, 0))

        # 3. Go
        actions = ttk.Frame(main)
        actions.grid(row=3, column=0, sticky="ew", padx=12, pady=(10, 4))
        style = ttk.Style()
        style.configure("Big.TButton", font=("TkDefaultFont", 11, "bold"), padding=(16, 8))
        self.go_btn = ttk.Button(actions, text="Start archive", style="Big.TButton", command=self.start)
        self.go_btn.pack(side="left")
        self.stop_btn = ttk.Button(actions, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        self.folder_btn = ttk.Button(actions, text="Open folder", command=self._open_folder)
        self.folder_btn.pack(side="right")
        self.viewer_btn = ttk.Button(actions, text="Open viewer", command=self._open_viewer)
        self.viewer_btn.pack(side="right", padx=(0, 8))

        # Progress + log
        prog = ttk.Frame(main)
        prog.grid(row=4, column=0, sticky="ew", padx=12, pady=(6, 2))
        prog.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(prog, textvariable=self.status).grid(row=1, column=0, sticky="w", pady=(4, 0))

        main.rowconfigure(5, weight=1)
        self.log_box = ScrolledText(main, height=12, wrap="word", state="disabled",
                                    font=("Consolas" if sys.platform == "win32" else "Menlo", 9))
        self.log_box.grid(row=5, column=0, sticky="nsew", padx=12, pady=(4, 8))
        self.log_box.tag_configure("warn", foreground="#a05a00")
        self.log_box.tag_configure("error", foreground="#c0002a")
        self.log_box.tag_configure("good", foreground="#007a5a")

    # ------------------------------------------------------------------ small actions

    def _toggle_token(self):
        self.token_entry.configure(show="" if self.show_token.get() else "•")

    def _paste_token(self):
        try:
            self.token.set(self.root.clipboard_get().strip())
        except tk.TclError:
            messagebox.showinfo("Slack Archiver", "The clipboard is empty. Copy your token in Slack first.")

    def _browse(self):
        start = self.out_dir.get() if os.path.isdir(self.out_dir.get()) else os.path.expanduser("~")
        folder = filedialog.askdirectory(initialdir=start, title="Choose a folder for the Slack archive")
        if folder:
            self.out_dir.set(os.path.normpath(folder))

    def _open_readme(self):
        if os.path.exists(README):
            open_path(README)
        else:
            webbrowser.open(TOKEN_HELP_URL)

    def _paths(self):
        from archiver import ArchivePaths
        return ArchivePaths(self.out_dir.get().strip() or DEFAULT_OUT)

    def _open_folder(self):
        root = self._paths().root
        if os.path.isdir(root):
            open_path(root)
        else:
            messagebox.showinfo("Slack Archiver", "That folder doesn't exist yet. It's created on the first archive.")

    def _open_viewer(self):
        paths = self._paths()
        index = os.path.join(paths.viewer_dir, "index.html")
        if os.path.exists(index):
            webbrowser.open(Path(index).as_uri())
        elif paths.has_archive():
            messagebox.showinfo("Slack Archiver", "The viewer hasn't been built yet. Tick 'Build the offline viewer' "
                                                  "and click Update archive.")
        else:
            messagebox.showinfo("Slack Archiver", "There's no archive in this folder yet. Click 'Start archive' first.")

    def _refresh_soon(self):
        """Wait for a pause in typing, because checking a network folder on every keystroke makes the box stutter."""
        if self.refresh_job:
            self.root.after_cancel(self.refresh_job)
        self.refresh_job = self.root.after(300, self._refresh_buttons)

    def _refresh_buttons(self):
        busy = self.worker is not None
        try:
            paths = self._paths()
            exists = paths.has_archive()
        except Exception:
            paths, exists = None, False
        self.go_btn.configure(text="Update archive" if exists else "Start archive",
                              state="disabled" if busy else "normal")
        self.stop_btn.configure(state="normal" if busy else "disabled")
        self.viewer_btn.configure(state="normal" if paths and os.path.exists(
            os.path.join(paths.viewer_dir, "index.html")) else "disabled")
        self.folder_hint.configure(
            text="This folder already has an archive. Updating only fetches what's new." if exists
            else "A new archive will be created here (the folder is created if needed).")

    def _log(self, text, tag=None):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n", tag)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _save_settings(self):
        data = app_settings.load()
        data.update(output_dir=self.out_dir.get().strip(), remember_token=self.remember.get(),
                    download_files=self.with_files.get(), build_viewer=self.build_viewer.get(),
                    include_dms=self.include_dms.get())
        if self.remember.get() and self.token.get().strip():
            data["token"] = self.token.get().strip()
        elif not self.remember.get():
            data.pop("token", None)
        try:
            app_settings.save(data)
        except OSError as e:
            self._log(f"Couldn't save settings: {e}", "warn")

    # ------------------------------------------------------------------ run

    def start(self):
        token = self.token.get().strip()
        out = self.out_dir.get().strip()
        if not token:
            messagebox.showwarning("Slack Archiver", "Paste your Slack token in box 1 first.\n\n"
                                                     "Click 'How do I get a token?' for step-by-step help.")
            return
        if not out:
            messagebox.showwarning("Slack Archiver", "Choose a folder to save the archive in (box 2).")
            return
        if self.full.get() and not messagebox.askyesno(
                "Slack Archiver", "Re-download everything? This can take a long time on big workspaces.\n\n"
                                  "(Normally you don't need this: Update fetches new messages and new thread replies.)"):
            return

        self._save_settings()
        self.stop_event.clear()
        self.started_at = time.time()
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status.set("Starting…")
        self._log("")
        options = dict(token=token, out_dir=out, full=self.full.get(), include_dms=self.include_dms.get(),
                       with_files=self.with_files.get(), build_viewer=self.build_viewer.get())
        self.worker = threading.Thread(target=self._work, args=(options,), daemon=True)
        self.worker.start()
        self._refresh_buttons()

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self.status.set("Stopping after the current step… (everything saved so far is kept)")

    def _work(self, options):
        """Runs on the worker thread. Talks to the window only through self.q."""
        handler = QueueLogHandler(self.q)
        log = logging.getLogger("slack_archiver")
        log.addHandler(handler)
        try:
            import archiver
            archiver.archive(**options, should_stop=self.stop_event.is_set,
                             progress=lambda stage, done, total: self.q.put(("progress", stage, done, total)))
            self.q.put(("done", "ok", None))
        except Exception as e:
            import archiver
            if isinstance(e, archiver.Cancelled):
                self.q.put(("done", "stopped", None))
            elif isinstance(e, archiver.ArchiveError):
                self.q.put(("done", "error", str(e)))
            else:
                log.error("%s", traceback.format_exc().rstrip())
                self.q.put(("done", "error", f"Something went wrong: {e}\n\nSee the log in the window for details. "
                                             "Running Update again usually continues where it stopped."))
        finally:
            log.removeHandler(handler)

    def _poll_queue(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    _, level, text = item
                    self._log(text, "error" if level >= logging.ERROR else "warn" if level >= logging.WARNING else None)
                elif kind == "progress":
                    self._on_progress(*item[1:])
                elif kind == "done":
                    self._on_done(*item[1:])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _on_progress(self, stage, done, total):
        if self.stop_event.is_set():
            return
        if total:
            if str(self.progress.cget("mode")) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self.progress["value"] = 100 * done / total
            self.status.set(f"{stage}: {done:,} of {total:,}")
        else:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            self.status.set(stage + "…")

    def _on_done(self, outcome, message):
        self.worker = None
        self.progress.stop()
        self.progress.configure(mode="determinate")
        minutes = (time.time() - self.started_at) / 60 if self.started_at else 0
        took = f" (took {minutes:.0f} min)" if minutes >= 1 else ""
        if outcome == "ok":
            self.progress["value"] = 100
            self.status.set("Done" + took + ". Click 'Open viewer' to browse, or 'Update archive' any time later.")
            self._log("Finished" + took + ".", "good")
        elif outcome == "stopped":
            self.status.set("Stopped. Everything saved so far is kept; click Update archive to continue.")
            self._log("Stopped. Everything saved so far is kept.", "warn")
        else:
            self.progress["value"] = 0
            self.status.set("Stopped because of a problem (see below).")
            self._log(message, "error")
            messagebox.showerror("Slack Archiver", message)
        self._refresh_buttons()

    def on_close(self):
        if self.worker is not None and not messagebox.askyesno(
                "Slack Archiver", "Archiving is still running. Quit anyway?\n\n"
                                  "Everything saved so far is kept; the next Update continues from there."):
            return
        self._save_settings()
        self.stop_event.set()
        self.root.destroy()
        if self.worker is not None:
            self.worker.join(timeout=5)  # let it save what it has; the window is already gone


def main():
    if sys.platform == "win32":
        import ctypes
        try:  # crisp text on high-DPI screens
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    packaged = getattr(sys, "frozen", False)  # running as Slack Archiver.exe, where APP_DIR is a temporary folder
    os.chdir(os.path.dirname(sys.executable) if packaged else APP_DIR)
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)
    root = tk.Tk()
    if sys.platform == "win32":
        try:
            root.iconbitmap(default=ICON)
        except tk.TclError:  # only the picture is missing; the app works without it
            pass
    try:
        import archiver  # noqa: F401  - fail early with a clear message if requirements are missing
        import viewer_builder  # noqa: F401
    except ImportError as e:
        root.withdraw()
        messagebox.showerror("Slack Archiver", f"A required package is missing: {e.name}\n\n"
                                               "Start the app with the 'Start Slack Archiver' file, which installs "
                                               "everything automatically, or run:\n\n"
                                               "    python -m pip install -r requirements.txt")
        return
    if packaged:  # or programs opened from here could load DLLs from the temporary folder, and it couldn't be removed
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
