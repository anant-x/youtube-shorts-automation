#!/usr/bin/env python3
from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText


WORK_DIR = Path(__file__).resolve().parent
RUN_SCRIPT = WORK_DIR / "run.sh"


class ShortsGui(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("YouTube Shorts Automation")
        self.geometry("900x580")
        self.minsize(760, 460)

        self.process: subprocess.Popen[str] | None = None
        self.events: queue.Queue[tuple[str, str | int]] = queue.Queue()

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._pump_events)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self, padding=(18, 16, 18, 10))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)

        title = ttk.Label(
            header,
            text="YouTube Shorts Automation",
            font=("Helvetica", 18, "bold"),
        )
        title.grid(row=0, column=0, sticky="w")

        controls = ttk.Frame(header)
        controls.grid(row=0, column=2, sticky="e")

        self.upload_button = ttk.Button(
            controls,
            text="Upload",
            command=self.start_upload,
            width=12,
        )
        self.upload_button.grid(row=0, column=0, padx=(0, 8))

        self.stop_button = ttk.Button(
            controls,
            text="Stop",
            command=self.stop_upload,
            state=tk.DISABLED,
            width=10,
        )
        self.stop_button.grid(row=0, column=1, padx=(0, 8))

        clear_button = ttk.Button(
            controls,
            text="Clear",
            command=self.clear_log,
            width=10,
        )
        clear_button.grid(row=0, column=2)

        self.status_var = tk.StringVar(value="Idle")
        status = ttk.Label(header, textvariable=self.status_var)
        status.grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))

        log_frame = ttk.Frame(self, padding=(18, 0, 18, 18))
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.log = ScrolledText(
            log_frame,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Menlo", 12),
            padx=12,
            pady=12,
        )
        self.log.grid(row=0, column=0, sticky="nsew")

    def start_upload(self) -> None:
        if self.process is not None:
            return

        if not RUN_SCRIPT.exists():
            messagebox.showerror("Missing run.sh", f"Could not find {RUN_SCRIPT}")
            return

        self.clear_log()
        self._append_log(f"$ {RUN_SCRIPT}\n\n")
        self.status_var.set("Running")
        self.upload_button.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)

        env = os.environ.copy()
        path_parts = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
            env.get("PATH", ""),
        ]
        env["PATH"] = os.pathsep.join(part for part in path_parts if part)

        popen_kwargs: dict[str, object] = {}
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True

        try:
            self.process = subprocess.Popen(
                [str(RUN_SCRIPT)],
                cwd=WORK_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **popen_kwargs,
            )
        except OSError as exc:
            self.process = None
            self.status_var.set("Failed")
            self.upload_button.configure(state=tk.NORMAL)
            self.stop_button.configure(state=tk.DISABLED)
            messagebox.showerror("Could not start upload", str(exc))
            return

        threading.Thread(target=self._read_process_output, daemon=True).start()

    def stop_upload(self) -> None:
        if self.process is None:
            return

        self.status_var.set("Stopping")
        try:
            if os.name != "nt":
                os.killpg(self.process.pid, signal.SIGTERM)
            else:
                self.process.terminate()
        except ProcessLookupError:
            pass

    def clear_log(self) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    def _read_process_output(self) -> None:
        assert self.process is not None
        assert self.process.stdout is not None

        for line in self.process.stdout:
            self.events.put(("line", line))

        exit_code = self.process.wait()
        self.events.put(("done", exit_code))

    def _pump_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if kind == "line":
                self._append_log(str(payload))
            elif kind == "done":
                self._finish_run(int(payload))

        self.after(100, self._pump_events)

    def _append_log(self, text: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _finish_run(self, exit_code: int) -> None:
        self.process = None
        self.upload_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)

        if exit_code == 0:
            self.status_var.set("Done")
            self._append_log("\nDone.\n")
        else:
            self.status_var.set("Failed")
            self._append_log(f"\nExited with code {exit_code}.\n")

    def _on_close(self) -> None:
        if self.process is not None:
            should_close = messagebox.askyesno(
                "Upload running",
                "Stop the current upload and close the app?",
            )
            if not should_close:
                return
            self.stop_upload()
        self.destroy()


def main() -> int:
    app = ShortsGui()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
