"""Database: saved connections and their passwords.

Run with:  python -m unittest discover -s tests
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.models.connection import Connection
from src.storage import keychain
from src.storage.database import Database


class FakeKeyring:
    """In-memory stand-in for the OS keyring."""

    def __init__(self):
        self.secrets: dict[tuple[str, str], str] = {}

    def set_password(self, service, user, password):
        self.secrets[(service, user)] = password

    def get_password(self, service, user):
        return self.secrets.get((service, user))

    def delete_password(self, service, user):
        del self.secrets[(service, user)]


class SavedPasswordFollowsTheForm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(keychain, "_keyring", FakeKeyring(),
                                        create=True),
                      mock.patch.object(keychain, "_AVAILABLE", True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.db = Database(Path(tmp.name) / "connections.db")
        self.addCleanup(self.db._conn.close)

    def save(self, conn: Connection) -> int:
        return self.db.save_connection(conn).id

    def test_saved_password_is_loaded_back(self):
        conn_id = self.save(Connection(host="pi.local", password="s3cret"))
        self.assertEqual(self.db.get_connection(conn_id).password, "s3cret")

    def test_cleared_password_stays_cleared(self):
        conn_id = self.save(Connection(host="pi.local", password="s3cret"))
        conn = self.db.get_connection(conn_id)
        conn.password = ""
        self.save(conn)
        self.assertEqual(self.db.get_connection(conn_id).password, "")

    def test_changed_password_replaces_the_old_one(self):
        conn_id = self.save(Connection(host="pi.local", password="old"))
        conn = self.db.get_connection(conn_id)
        conn.password = "new"
        self.save(conn)
        self.assertEqual(self.db.get_connection(conn_id).password, "new")




class AppDataDirFollowsThePlatform(unittest.TestCase):
    home = Path("/home/u")

    def test_macos(self):
        from src.storage.database import app_data_dir
        self.assertEqual(app_data_dir("darwin", {}, self.home),
                         self.home / "Library" / "Application Support" / "sshelf")

    def test_windows_uses_appdata(self):
        from src.storage.database import app_data_dir
        self.assertEqual(app_data_dir("win32", {"APPDATA": "/r"}, self.home),
                         Path("/r") / "sshelf")

    def test_linux_defaults_to_dot_config(self):
        from src.storage.database import app_data_dir
        self.assertEqual(app_data_dir("linux", {}, self.home),
                         self.home / ".config" / "sshelf")

    def test_linux_honours_xdg_config_home(self):
        from src.storage.database import app_data_dir
        self.assertEqual(app_data_dir("linux", {"XDG_CONFIG_HOME": "/x"}, self.home),
                         Path("/x") / "sshelf")

    def test_linux_ignores_relative_xdg_config_home(self):
        from src.storage.database import app_data_dir
        self.assertEqual(app_data_dir("linux", {"XDG_CONFIG_HOME": "rel"}, self.home),
                         self.home / ".config" / "sshelf")

    def test_linux_never_uses_the_install_dir(self):
        from src.storage.database import app_data_dir
        self.assertNotEqual(app_data_dir("linux", {}, self.home),
                            self.home / ".local" / "share" / "sshelf")


if __name__ == "__main__":
    unittest.main()
