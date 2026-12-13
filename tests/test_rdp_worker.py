"""RDP worker: the xfreerdp command line handed to the OS.

Run with:  python -m unittest discover -s tests
(needs PyQt6, e.g. the sshelf venv's python)
"""

from __future__ import annotations

import sys
import unittest
from typing import NamedTuple
from unittest import mock

from src.models.connection import Connection
from src.plugins.rdp import worker as rdp_worker
from src.protocols import rdp_client
from src.plugins.rdp.worker import RDPWorker


class Launch(NamedTuple):
    """What one worker run handed to the OS, and what it told the UI."""

    argv: list[str]
    popen_kwargs: dict
    disconnected: list[str]


def launch(conn: Connection, *, exit_code: int = 0,
           client_stderr: bytes = b"") -> Launch:
    """Run the worker on Linux with a fake xfreerdp that writes
    `client_stderr` to whatever stderr it was given, then exits."""
    calls = []

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        err = kwargs.get("stderr")
        if client_stderr and hasattr(err, "write"):
            err.write(client_stderr)
            err.flush()
        proc = mock.Mock()
        proc.wait.return_value = exit_code
        return proc

    worker = RDPWorker(conn)
    disconnected: list[str] = []
    worker.disconnected.connect(disconnected.append)
    with mock.patch.object(sys, "platform", "linux"), \
         mock.patch.object(rdp_client.shutil, "which",
                           side_effect=lambda name: f"/usr/bin/{name}"), \
         mock.patch.object(rdp_worker.subprocess, "Popen",
                           side_effect=fake_popen):
        worker.run()
    assert len(calls) == 1, calls
    argv, kwargs = calls[0]
    return Launch(argv, kwargs, disconnected)


def rdp_conn(**overrides) -> Connection:
    fields = dict(protocol="rdp", host="win.example.com", username="alice")
    fields.update(overrides)
    return Connection(**fields)


class XfreerdpCertificatePolicy(unittest.TestCase):
    def test_server_certificate_is_never_ignored(self):
        argv = launch(rdp_conn(password="s3cret")).argv
        self.assertNotIn("/cert:ignore", argv)

    def test_server_certificate_is_trusted_on_first_use(self):
        argv = launch(rdp_conn()).argv
        self.assertIn("/cert:tofu", argv)


class XfreerdpSecurityNegotiation(unittest.TestCase):
    def test_saved_password_is_only_sent_over_nla(self):
        argv = launch(rdp_conn(password="s3cret")).argv
        self.assertIn("/sec:nla", argv)

    def test_without_saved_password_server_picks_security(self):
        argv = launch(rdp_conn()).argv
        self.assertFalse([a for a in argv if a.startswith("/sec:")])


class XfreerdpNeverPromptsInvisibly(unittest.TestCase):
    """sshelf shows no terminal, so xfreerdp must not wait on stdin
    (certificate-changed Y/T/N, missing username, ...)."""

    def test_client_gets_no_stdin(self):
        run = launch(rdp_conn(password="s3cret"))
        self.assertIs(run.popen_kwargs.get("stdin"),
                      rdp_worker.subprocess.DEVNULL)


class FailedSessionExplainsWhy(unittest.TestCase):
    CERT_CHANGED = (
        b"[12:00:01:000] [4242:4243] [INFO][com.freerdp.client] connecting\n"
        b"[12:00:01:100] [4242:4243] [ERROR][com.freerdp.crypto] - "
        b"The host key for win.example.com:3389 has changed\n"
        b"[12:00:01:101] [4242:4243] [ERROR][com.freerdp.core] - "
        b"ERRCONNECT_TLS_CONNECT_FAILED\n"
    )

    def test_client_error_output_reaches_the_user(self):
        run = launch(rdp_conn(), exit_code=131, client_stderr=self.CERT_CHANGED)
        self.assertEqual(len(run.disconnected), 1)
        msg = run.disconnected[0]
        self.assertIn("exit code 131", msg)
        self.assertIn("host key for win.example.com:3389 has changed", msg)
        self.assertIn("ERRCONNECT_TLS_CONNECT_FAILED", msg)

    def test_long_session_log_still_ends_with_the_error(self):
        chatter = b"[12:00:00:000] [1:1] [WARN][com.freerdp.channels] noise\n"
        run = launch(rdp_conn(), exit_code=131,
                     client_stderr=chatter * 20_000 + self.CERT_CHANGED)
        msg = run.disconnected[0]
        self.assertIn("ERRCONNECT_TLS_CONNECT_FAILED", msg)
        self.assertLessEqual(msg.count("\n"), 4)

    def test_clean_exit_shows_no_client_chatter(self):
        run = launch(rdp_conn(), exit_code=0,
                     client_stderr=b"[INFO][com.freerdp.client] bye\n")
        self.assertEqual(run.disconnected, ["RDP session ended (exit code 0)."])


def missing_client_error(platform: str, tools: set[str]) -> str:
    """Run the worker where xfreerdp is absent and only `tools` exist."""
    errors: list[str] = []
    worker = RDPWorker(rdp_conn())
    worker.error.connect(errors.append)
    rdp_client.install_hint.cache_clear()  # each test fakes a different machine
    which = lambda name: f"/usr/bin/{name}" if name in tools else None
    with mock.patch.object(sys, "platform", platform), \
         mock.patch.object(rdp_client.shutil, "which", side_effect=which), \
         mock.patch.object(rdp_worker.subprocess, "Popen") as popen:
        worker.run()
    popen.assert_not_called()
    assert len(errors) == 1, errors
    return errors[0]


class MissingClientHintFitsThisMachine(unittest.TestCase):
    def test_debian_family_gets_only_the_apt_command(self):
        msg = missing_client_error("linux", {"apt"})
        self.assertIn("sudo apt install freerdp", msg)
        for other in ("brew", "pacman", "dnf", "macOS"):
            self.assertNotIn(other, msg)

    def test_arch_gets_only_the_pacman_command(self):
        msg = missing_client_error("linux", {"pacman"})
        self.assertIn("sudo pacman -S freerdp", msg)
        self.assertNotIn("apt", msg)

    def test_fedora_gets_only_the_dnf_command(self):
        msg = missing_client_error("linux", {"dnf"})
        self.assertIn("sudo dnf install freerdp", msg)
        self.assertNotIn("apt", msg)

    def test_macos_gets_only_homebrew(self):
        msg = missing_client_error("darwin", {"brew"})
        self.assertIn("brew install freerdp", msg)
        self.assertNotIn("apt", msg)

    def test_unknown_linux_still_names_the_package(self):
        msg = missing_client_error("linux", set())
        self.assertIn("xfreerdp not found", msg)
        self.assertIn("freerdp", msg.split("found", 1)[1])
        self.assertNotIn("brew", msg)


if __name__ == "__main__":
    unittest.main()
