"""Which RDP client this machine has, and how to install it if missing.

No Qt or GTK imports: the Qt plugin, both connection dialogs and both
preferences dialogs share it.
"""

from __future__ import annotations

import shutil
import sys
from functools import lru_cache
from typing import Optional


def find_xfreerdp() -> Optional[str]:
    """Return the path to xfreerdp3 or xfreerdp, whichever is found first."""
    for name in ("xfreerdp3", "xfreerdp"):
        path = shutil.which(name)
        if path:
            return path
    return None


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


def requirement_note() -> str:
    """What RDP sessions use on this machine, for dialogs and tooltips."""
    if sys.platform == "win32":
        return "Uses the built-in Remote Desktop client (mstsc.exe)."
    if find_xfreerdp():
        return "Uses xfreerdp, which is available on this machine."
    return f"Requires xfreerdp. Install it with:\n{install_hint()}"
