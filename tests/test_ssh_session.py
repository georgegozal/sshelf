"""SSHSession against a real SSH server running in-process on localhost.

Run with:  python -m unittest discover -s tests
"""

from __future__ import annotations

import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import paramiko

from src.models.connection import Connection
from src.protocols import ssh_core
from src.protocols.ssh_session import SSHSession

USER, PASSWORD = "alice", "secret"
WAIT = 10  # seconds; generous so slow CI does not flake


class _Server(paramiko.ServerInterface):
    def __init__(self) -> None:
        self.shell_ready = threading.Event()

    def check_auth_password(self, username, password):
        ok = (username, password) == (USER, PASSWORD)
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED_OPEN_REQUEST

    def check_channel_pty_request(self, *args):
        return True

    def check_channel_window_change_request(self, *args):
        return True

    def check_channel_shell_request(self, channel):
        self.shell_ready.set()
        return True


class SSHServer:
    """Accepts connections on 127.0.0.1; each shell greets, then echoes."""

    def __init__(self) -> None:
        self.key = paramiko.Ed25519Key.from_private_key_file(
            str(_write_ed25519_key()))
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self.port = self._sock.getsockname()[1]
        self._transports: list[paramiko.Transport] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        transport = paramiko.Transport(client)
        self._transports.append(transport)
        transport.add_server_key(self.key)
        server = _Server()
        try:
            transport.start_server(server=server)
        except (paramiko.SSHException, EOFError, OSError):
            return
        chan = transport.accept(WAIT)
        if chan is None or not server.shell_ready.wait(WAIT):
            return
        chan.sendall(b"hello\r\n")
        try:
            while True:
                data = chan.recv(1024)
                if not data:
                    return
                chan.sendall(data)
        except OSError:
            return

    def close(self) -> None:
        self._sock.close()
        for t in self._transports:
            t.close()


def _write_ed25519_key() -> Path:
    # paramiko cannot generate Ed25519 keys itself; use cryptography directly.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    pem = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    path = Path(tempfile.mkdtemp()) / "host_key"
    path.write_bytes(pem)
    return path


class Recorder:
    """Collects SSHSession callbacks; answers host-key prompts with *trust*."""

    def __init__(self, trust: bool | None = True) -> None:
        self.trust = trust
        self.connected = threading.Event()
        self.finished = threading.Event()
        self.errors: list[str] = []
        self.data = b""
        self.data_changed = threading.Condition()
        self.prompts: list[tuple[str, str, str]] = []
        self.session: SSHSession | None = None

    def make(self, conn: Connection, **kw) -> SSHSession:
        self.session = SSHSession(
            conn,
            on_connected=self.connected.set,
            on_data=self._on_data,
            on_error=self.errors.append,
            on_finished=self.finished.set,
            on_host_key=self._on_host_key,
            **kw,
        )
        return self.session

    def _on_data(self, chunk: bytes) -> None:
        with self.data_changed:
            self.data += chunk
            self.data_changed.notify_all()

    def _on_host_key(self, host: str, keytype: str, fp: str) -> None:
        self.prompts.append((host, keytype, fp))
        if self.trust is not None:
            self.session.answer_host_key(self.trust)

    def wait_for_data(self, needle: bytes) -> bool:
        with self.data_changed:
            return self.data_changed.wait_for(lambda: needle in self.data, WAIT)


class SessionTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.server = SSHServer()
        self.addCleanup(self.server.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.known_hosts = Path(tmp.name) / "known_hosts"

        # Only our temp known_hosts exists; the real ~/.ssh is never touched.
        known_hosts = self.known_hosts

        def load_system_host_keys(client, filename=None):
            if filename is None and known_hosts.exists():
                client.get_host_keys().load(str(known_hosts))

        for patch in (
            mock.patch.object(ssh_core, "KNOWN_HOSTS", self.known_hosts),
            mock.patch.object(paramiko.SSHClient, "load_system_host_keys",
                              load_system_host_keys),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def conn(self, password: str = PASSWORD, **kw) -> Connection:
        return Connection(host="127.0.0.1", port=self.server.port,
                          username=USER, password=password, **kw)

    def host_entry(self) -> str:
        return f"[127.0.0.1]:{self.server.port}"

    def run_session(self, rec: Recorder, conn: Connection) -> SSHSession:
        session = rec.make(conn)
        session.start()
        self.addCleanup(lambda: (session.disconnect(), session.join(WAIT)))
        return session


class FirstConnection(SessionTestCase):
    def test_trusted_host_key_connects_and_is_remembered(self):
        rec = Recorder(trust=True)
        session = self.run_session(rec, self.conn())

        self.assertTrue(rec.connected.wait(WAIT), rec.errors)
        host, keytype, fp = rec.prompts[0]
        self.assertEqual(host, self.host_entry())
        self.assertEqual(keytype, "ssh-ed25519")
        self.assertEqual(fp, ssh_core.fingerprint(self.server.key))
        self.assertIn(self.host_entry(), self.known_hosts.read_text())

        self.assertTrue(rec.wait_for_data(b"hello"))
        session.send("ping\n")
        self.assertTrue(rec.wait_for_data(b"ping\n"))

    def test_known_host_connects_without_asking(self):
        self.known_hosts.write_text(
            f"{self.host_entry()} ssh-ed25519 {self.server.key.get_base64()}\n")
        rec = Recorder(trust=False)
        self.run_session(rec, self.conn())
        self.assertTrue(rec.connected.wait(WAIT), rec.errors)
        self.assertEqual(rec.prompts, [])

    def test_rejected_host_key_aborts_and_is_not_saved(self):
        rec = Recorder(trust=False)
        self.run_session(rec, self.conn())
        self.assertTrue(rec.finished.wait(WAIT))
        self.assertFalse(rec.connected.is_set())
        self.assertEqual(len(rec.errors), 1)
        self.assertIn("not trusted", rec.errors[0])
        self.assertFalse(self.known_hosts.exists())

    def test_no_prompt_callback_refuses_unknown_host(self):
        errors: list[str] = []
        done = threading.Event()
        session = SSHSession(self.conn(), on_connected=lambda: None,
                             on_data=lambda b: None, on_error=errors.append,
                             on_finished=done.set)
        session.start()
        self.assertTrue(done.wait(WAIT))
        self.assertIn("not trusted", errors[0])

    def test_startup_command_runs_after_connect(self):
        rec = Recorder()
        self.run_session(rec, self.conn(startup_command="echo started"))
        self.assertTrue(rec.wait_for_data(b"echo started\n"))


class Failures(SessionTestCase):
    def test_changed_host_key_warns_loudly(self):
        other = paramiko.Ed25519Key.from_private_key_file(str(_write_ed25519_key()))
        self.known_hosts.write_text(
            f"{self.host_entry()} ssh-ed25519 {other.get_base64()}\n")
        rec = Recorder()
        self.run_session(rec, self.conn())
        self.assertTrue(rec.finished.wait(WAIT))
        self.assertEqual(rec.prompts, [])
        self.assertIn("host key for", rec.errors[0])
        self.assertIn("has changed", rec.errors[0])
        self.assertIn("ssh-keygen -R", rec.errors[0])

    def test_wrong_password_reports_authentication_failure(self):
        rec = Recorder()
        self.run_session(rec, self.conn(password="wrong"))
        self.assertTrue(rec.finished.wait(WAIT))
        self.assertTrue(rec.errors[0].startswith("Authentication failed"),
                        rec.errors)

    def test_refused_port_reports_network_error(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()  # nothing listens here now
        rec = Recorder()
        self.run_session(rec, Connection(host="127.0.0.1", port=port,
                                         username=USER, password=PASSWORD))
        self.assertTrue(rec.finished.wait(WAIT))
        self.assertTrue(rec.errors[0].startswith("Network error"), rec.errors)


class Lifecycle(SessionTestCase):
    def test_disconnect_ends_the_session_and_join_returns(self):
        rec = Recorder()
        session = self.run_session(rec, self.conn())
        self.assertTrue(rec.connected.wait(WAIT), rec.errors)
        session.disconnect()
        self.assertTrue(session.join(WAIT))
        self.assertTrue(rec.finished.is_set())
        self.assertFalse(session.running)

    def test_disconnect_releases_a_pending_host_key_prompt(self):
        rec = Recorder(trust=None)  # never answers
        session = self.run_session(rec, self.conn())
        for _ in range(WAIT * 20):
            if rec.prompts:
                break
            threading.Event().wait(0.05)
        self.assertTrue(rec.prompts, "host key prompt never arrived")
        session.disconnect()
        self.assertTrue(session.join(WAIT))
        self.assertFalse(rec.connected.is_set())
        self.assertFalse(self.known_hosts.exists())

    def test_join_before_start_returns_immediately(self):
        session = Recorder().make(self.conn())
        self.assertTrue(session.join(0))


class DescribeError(unittest.TestCase):
    def test_messages(self):
        cases = [
            (ssh_core.UnknownHostKeyError("Host key for h is not trusted"),
             "Host key for h is not trusted"),
            (paramiko.AuthenticationException("bad"), "Authentication failed: bad"),
            (paramiko.SSHException("boom"), "SSH error: boom"),
            (socket.gaierror(-2, "Name unknown"), "Cannot resolve host 'h.example'"),
            (ConnectionRefusedError(111, "refused"), "Network error"),
            (ValueError("odd"), "Unexpected error: odd"),
        ]
        for exc, expected in cases:
            with self.subTest(exc=type(exc).__name__):
                self.assertIn(expected, ssh_core.describe_error(exc, "h.example"))


if __name__ == "__main__":
    unittest.main()
