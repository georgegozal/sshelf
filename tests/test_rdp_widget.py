"""RDP tab: the info card stays readable at any font size and tab width.

Run with:  python -m unittest discover -s tests
(needs PyQt6; runs offscreen, no display required)
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, QPoint, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel  # noqa: E402

from src.models.connection import Connection  # noqa: E402
from src.plugins.rdp import widget as rdp_widget  # noqa: E402
from src.protocols import rdp_client  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv)


class _IdleWorker(QObject):
    """Stands in for RDPWorker: never launches a client."""

    connected = pyqtSignal()
    error = pyqtSignal(str)
    disconnected = pyqtSignal(str)

    def __init__(self, conn):
        super().__init__()
        self._proc = None

    def run(self): ...
    def disconnect(self): ...


def clipped_labels(point_size: int, tab_width: int) -> list[str]:
    """Show an RDP tab (xfreerdp missing, apt machine) and return the text
    of every label that is cut off or runs past the tab's edges."""
    font = QFont(_app.font())
    font.setPointSize(point_size)
    _app.setFont(font)
    rdp_client.install_hint.cache_clear()
    conn = Connection(protocol="rdp", host="win.example.com", username="alice",
                      rdp_domain="CORP")
    with mock.patch.object(sys, "platform", "linux"), \
         mock.patch.object(rdp_client.shutil, "which",
                           side_effect=lambda n: "/usr/bin/apt" if n == "apt" else None), \
         mock.patch.object(rdp_widget, "RDPWorker", _IdleWorker):
        tab = rdp_widget.RDPWidget(conn, db=mock.Mock())
    tab.resize(tab_width, 700)
    tab.show()
    _app.processEvents()
    try:
        bad = []
        for lbl in tab.findChildren(QLabel):
            if not lbl.isVisible() or not lbl.text():
                continue
            left = lbl.mapTo(tab, QPoint(0, 0)).x()
            if left < 0 or left + lbl.width() > tab.width():
                bad.append(lbl.text())
            elif lbl.wordWrap():
                if lbl.height() < lbl.heightForWidth(lbl.width()):
                    bad.append(lbl.text())
            elif lbl.width() < lbl.sizeHint().width():
                bad.append(lbl.text())
        return bad
    finally:
        tab.shutdown()
        tab.deleteLater()
        _app.processEvents()


class InfoCardIsNeverClipped(unittest.TestCase):
    def test_large_font_in_a_wide_tab(self):
        self.assertEqual(clipped_labels(point_size=20, tab_width=1200), [])

    def test_large_font_in_a_narrow_tab(self):
        self.assertEqual(clipped_labels(point_size=20, tab_width=420), [])


if __name__ == "__main__":
    unittest.main()
