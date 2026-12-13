"""Qt adapter for SSHSession: turns its thread callbacks into Qt signals."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from src.models.connection import Connection
from src.protocols.ssh_session import SSHSession


class SSHWorker(QObject):
    """
    Owns one SSHSession and re-emits its callbacks as signals.

    The session runs on its own thread; Qt queues signals emitted there onto
    the receiver's thread, so slots run on the GUI thread. Everything else
    (send, resize, disconnect, join, answer_host_key, get_transport,
    open_sftp) is called on ``.session`` directly.

    Use one SSHWorker per connection attempt.

    Signals
    -------
    connected()                  — shell channel is open
    data_received(bytes)         — raw bytes from the remote shell
    error(str)                   — connection / auth error message
    host_key_prompt(str,str,str) — unknown host key awaiting user approval;
                                   answer with session.answer_host_key()
    finished()                   — session fully closed
    """

    connected = pyqtSignal()
    data_received = pyqtSignal(bytes)
    error = pyqtSignal(str)
    host_key_prompt = pyqtSignal(str, str, str)
    finished = pyqtSignal()

    def __init__(self, connection: Connection, cols: int = 80, rows: int = 24,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.session = SSHSession(
            connection,
            on_connected=self.connected.emit,
            on_data=self.data_received.emit,
            on_error=self.error.emit,
            on_finished=self.finished.emit,
            on_host_key=self.host_key_prompt.emit,
            cols=cols,
            rows=rows,
        )
