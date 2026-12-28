"""Colour handling in the terminal and the app theme."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pyte.graphics  # noqa: E402
from PyQt6.QtGui import QPalette  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLineEdit, QToolBar  # noqa: E402

from src.app import Application  # noqa: E402
from src.ui import terminal_widget  # noqa: E402
from src.ui.themes import get_theme  # noqa: E402


class TerminalColourTests(unittest.TestCase):
    def setUp(self):
        self.theme = get_theme("Dracula")
        terminal_widget.apply_terminal_theme(self.theme)
        self.addCleanup(terminal_widget.apply_terminal_theme, get_theme("One Dark"))

    def test_ansi_yellow_uses_the_theme_yellow(self):
        for table, code, expected in (
            (pyte.graphics.FG_ANSI, 33, self.theme.yellow),
            (pyte.graphics.BG_ANSI, 43, self.theme.yellow),
            (pyte.graphics.FG_AIXTERM, 93, self.theme.bright_yellow),
            (pyte.graphics.BG_AIXTERM, 103, self.theme.bright_yellow),
        ):
            with self.subTest(code=code):
                self.assertEqual(
                    terminal_widget._pyte_color(table[code], True), expected
                )

    def test_bright_magenta_background_uses_the_theme_colour(self):
        name = pyte.graphics.BG_AIXTERM[105]
        self.assertEqual(
            terminal_widget._pyte_color(name, False), self.theme.bright_magenta
        )


class DarkThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _hint_contrast(self, edit):
        pal = edit.palette()
        hint = pal.color(QPalette.ColorRole.PlaceholderText)
        base = pal.color(QPalette.ColorRole.Base)

        def lum(channel):
            c = channel / 255
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        def rel(rgb):
            return 0.2126 * lum(rgb[0]) + 0.7152 * lum(rgb[1]) + 0.0722 * lum(rgb[2])

        a = hint.alphaF()
        shown = [
            h * a + b * (1 - a)
            for h, b in zip(hint.getRgb()[:3], base.getRgb()[:3])
        ]
        hi, lo = sorted((rel(shown), rel(base.getRgb()[:3])), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    def _toolbar_edit(self):
        bar = QToolBar()
        bar.setStyleSheet("QToolBar { spacing: 6px; }")
        edit = QLineEdit()
        bar.addWidget(edit)
        bar.show()
        self.addCleanup(bar.close)
        self._bar = bar
        return edit

    def test_hints_are_readable_when_started_dark(self):
        Application.apply_theme("dark")
        self.addCleanup(Application.apply_theme, "system")
        self.assertGreaterEqual(self._hint_contrast(self._toolbar_edit()), 4.5)

    def test_hints_are_readable_after_switching_to_dark(self):
        Application.apply_theme("light")
        edit = self._toolbar_edit()
        Application.apply_theme("dark")
        self.addCleanup(Application.apply_theme, "system")
        self.app.processEvents()
        self.assertGreaterEqual(self._hint_contrast(edit), 4.5)


if __name__ == "__main__":
    unittest.main()
