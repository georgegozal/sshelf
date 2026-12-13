"""RDP session worker — launches xfreerdp / mstsc as a subprocess."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from src.models.connection import Connection


def find_xfreerdp() -> Optional[str]:
    """Return the path to xfreerdp3 or xfreerdp, whichever is found first."""
    for name in ("xfreerdp3", "xfreerdp"):
        path = shutil.which(name)
        if path:
            return path
    return None


def _mstsc_path() -> Optional[str]:
    """Return the path to mstsc.exe on Windows."""
    sysroot = os.environ.get("SYSTEMROOT", r"C:\Windows")
    candidate = Path(sysroot) / "system32" / "mstsc.exe"
    return str(candidate) if candidate.exists() else None


# (package manager, install command) — first one present on this machine wins.
_LINUX_INSTALL_HINTS = (
    ("apt",    "sudo apt install freerdp3-x11   (older releases: freerdp2-x11)"),
    ("dnf",    "sudo dnf install freerdp"),
    ("pacman", "sudo pacman -S freerdp"),
    ("zypper", "sudo zypper install freerdp"),
)


@lru_cache(maxsize=1)  # the package manager doesn't change mid-run
def install_hint() -> str:
    """The FreeRDP install command for this OS / package manager only."""
    if sys.platform == "darwin":
        return "brew install freerdp"
    for manager, command in _LINUX_INSTALL_HINTS:
        if shutil.which(manager):
            return command
    return "your distribution's freerdp package (provides xfreerdp)"


_LOG_PREFIX = re.compile(r"^(\[[^\]]*\]\s*)+(-\s*)?")
_LOG_TAIL_BYTES = 64 * 1024
_REASON_LINES = 4


def _failure_reason(client_log: BinaryIO) -> str:
    """The client's last error/warning lines, without FreeRDP's log prefix.

    xfreerdp writes why it failed (certificate changed, NLA required,
    auth failure, ...) to stderr; without this the user only sees an
    exit code. Only the log's tail is read: a long session can leave MBs.
    """
    size = client_log.seek(0, os.SEEK_END)
    client_log.seek(max(0, size - _LOG_TAIL_BYTES))
    lines = client_log.read().decode("utf-8", "replace").splitlines()
    if size > _LOG_TAIL_BYTES:
        lines = lines[1:]  # first line was cut mid-way by the seek
    picked = [line for line in lines
              if "[ERROR]" in line or "[WARN]" in line] or lines
    return "\n".join(_LOG_PREFIX.sub("", line).strip()
                     for line in picked[-_REASON_LINES:] if line.strip())


class RDPWorker(QObject):
    """
    Manages an RDP session by launching an external client in a subprocess.

    Platforms
    ---------
    macOS / Linux : xfreerdp3 or xfreerdp (must be installed separately)
    Windows       : mstsc.exe (built-in); spawns with a temporary .rdp file
    """

    connected    = pyqtSignal()
    error        = pyqtSignal(str)
    disconnected = pyqtSignal(str)

    def __init__(self, connection: Connection) -> None:
        super().__init__()
        self._conn    = connection
        self._proc:   Optional[subprocess.Popen] = None
        self._running = False
        self._tmp_rdp: Optional[str] = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def disconnect(self) -> None:
        self._running = False
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Main entry point — runs inside QThread
    # ------------------------------------------------------------------

    def run(self) -> None:
        try:
            args = self._build_args()
        except RuntimeError as exc:
            self.error.emit(str(exc))
            return

        # Client diagnostics go to an anonymous temp file (not a pipe, which
        # could fill and block the client) so a failure can be explained.
        with tempfile.TemporaryFile() as client_log:
            try:
                self._proc = subprocess.Popen(
                    args,
                    # No terminal in a GUI app: a client prompt (e.g. "certificate
                    # changed, accept? Y/T/N") must read EOF and refuse, not hang.
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=client_log,
                )
            except FileNotFoundError as exc:
                self.error.emit(f"Could not launch RDP client: {exc}")
                return
            except OSError as exc:
                self.error.emit(str(exc))
                return

            self._running = True
            self.connected.emit()

            # Block until the process exits
            ret = self._proc.wait()
            reason = _failure_reason(client_log) if ret != 0 else ""

        # Clean up temp file if we created one
        if self._tmp_rdp:
            try:
                os.unlink(self._tmp_rdp)
            except OSError:
                pass
            self._tmp_rdp = None

        if self._running:
            msg = f"RDP session ended (exit code {ret})."
            if reason:
                msg += "\n" + reason
            self.disconnected.emit(msg)
        self._running = False

    # ------------------------------------------------------------------
    # Build the command-line arguments
    # ------------------------------------------------------------------

    def _build_args(self) -> list[str]:
        conn = self._conn
        port = conn.port if conn.port else 3389

        if sys.platform == "win32":
            return self._build_mstsc_args(conn, port)

        # macOS / Linux — try xfreerdp
        xfreerdp = find_xfreerdp()
        if not xfreerdp:
            raise RuntimeError(
                f"xfreerdp not found. Install it with:\n  {install_hint()}"
            )
        return self._build_xfreerdp_args(xfreerdp, conn, port)

    def _build_xfreerdp_args(
        self, xfreerdp: str, conn: Connection, port: int
    ) -> list[str]:
        args = [xfreerdp]
        args += [f"/v:{conn.host}:{port}"]
        if conn.username:
            args += [f"/u:{conn.username}"]
        if conn.rdp_domain:
            args += [f"/d:{conn.rdp_domain}"]
        if conn.password:
            # Pin NLA so a server that refuses it can't downgrade to the
            # TLS-only auto-logon, which hands it the plaintext password.
            args += [f"/p:{conn.password}", "/sec:nla"]
        args += [f"/w:{conn.rdp_width}", f"/h:{conn.rdp_height}"]
        args += [f"/bpp:{conn.rdp_color_depth}"]
        # Trust on first use: remember the server certificate, refuse if it
        # later changes. Never /cert:ignore — that lets a network MITM
        # impersonate the server and harvest the credentials sent below.
        args += ["/clipboard", "+auto-reconnect", "/cert:tofu"]
        return args

    def _build_mstsc_args(self, conn: Connection, port: int) -> list[str]:
        mstsc = _mstsc_path()
        if not mstsc:
            raise RuntimeError("mstsc.exe not found.")

        # Write a temporary .rdp file (mstsc can't accept password on CLI)
        rdp_lines = [
            "screen mode id:i:2",
            f"desktopwidth:i:{conn.rdp_width}",
            f"desktopheight:i:{conn.rdp_height}",
            f"session bpp:i:{conn.rdp_color_depth}",
            f"full address:s:{conn.host}:{port}",
            "redirectclipboard:i:1",
        ]
        if conn.username:
            rdp_lines.append(f"username:s:{conn.username}")
        if conn.rdp_domain:
            rdp_lines.append(f"domain:s:{conn.rdp_domain}")

        fd, tmp = tempfile.mkstemp(suffix=".rdp", prefix="sshelf_")
        with os.fdopen(fd, "w") as f:
            f.write("\r\n".join(rdp_lines) + "\r\n")
        self._tmp_rdp = tmp

        return [mstsc, tmp]
