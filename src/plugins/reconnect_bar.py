"""Red "session ended — Reconnect" bar shared by the RDP and VNC tabs."""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton


def make_reconnect_bar(
    text: str,
    on_reconnect: Callable[[], None],
    label_style: str = "color: white;",
) -> tuple[QWidget, QLabel]:
    """Build the hidden bar; return it and the label that shows the error."""
    bar = QWidget()
    # Grows with the message: client errors can span several lines.
    bar.setMinimumHeight(36)
    bar.setStyleSheet("background: #c0392b; color: white;")
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(12, 6, 12, 6)

    err_lbl = QLabel(text)
    err_lbl.setStyleSheet(label_style)
    err_lbl.setWordWrap(True)
    err_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lay.addWidget(err_lbl, 1)

    btn = QPushButton("↺  Reconnect")
    btn.setStyleSheet(
        "background: rgba(255,255,255,0.2); color: white; "
        "border: 1px solid rgba(255,255,255,0.4); padding: 2px 10px;"
    )
    btn.clicked.connect(on_reconnect)
    lay.addWidget(btn)

    bar.setVisible(False)
    return bar, err_lbl
