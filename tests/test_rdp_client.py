"""RDP client lookup: what the dialogs tell the user about xfreerdp / mstsc.

Run with:  python -m unittest discover -s tests
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock

from src.protocols import rdp_client


def note_on(platform: str, tools: set[str]) -> str:
    """requirement_note() on a machine where only `tools` are on PATH."""
    rdp_client.install_hint.cache_clear()  # each test fakes a different machine
    which = lambda name: f"/usr/bin/{name}" if name in tools else None
    with mock.patch.object(sys, "platform", platform), \
         mock.patch.object(rdp_client.shutil, "which", side_effect=which):
        return rdp_client.requirement_note()


class RequirementNoteFitsThisMachine(unittest.TestCase):
    def test_debian_without_client_gets_only_the_apt_command(self):
        note = note_on("linux", {"apt"})
        self.assertIn("xfreerdp", note)
        self.assertIn("sudo apt install freerdp", note)
        for other in ("brew", "pacman", "dnf", "mstsc"):
            self.assertNotIn(other, note)

    def test_macos_without_client_gets_only_homebrew(self):
        note = note_on("darwin", {"brew"})
        self.assertIn("brew install freerdp", note)
        self.assertNotIn("apt", note)
        self.assertNotIn("mstsc", note)

    def test_installed_client_needs_no_install_command(self):
        note = note_on("linux", {"apt", "xfreerdp3"})
        self.assertIn("xfreerdp", note)
        self.assertNotIn("install", note.lower())

    def test_windows_uses_mstsc(self):
        note = note_on("win32", set())
        self.assertIn("mstsc", note)
        self.assertNotIn("xfreerdp", note)


class UsableWithoutQt(unittest.TestCase):
    """The GTK build imports this module; it must not drag PyQt6 in."""

    def test_import_loads_no_qt(self):
        import subprocess
        probe = ("import sys, src.protocols.rdp_client; "
                 "sys.exit(any(m.startswith('PyQt') for m in sys.modules))")
        result = subprocess.run([sys.executable, "-c", probe])
        self.assertEqual(result.returncode, 0, "importing rdp_client loaded Qt")


if __name__ == "__main__":
    unittest.main()
