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
         mock.patch.object(rdp_worker.shutil, "which",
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


if __name__ == "__main__":
    unittest.main()
