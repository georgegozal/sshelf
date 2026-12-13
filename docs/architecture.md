# Architecture

## Overview

sshelf follows a layered architecture with a clear separation between storage, protocol handling, UI, and optional plugins.

```
┌──────────────────────────────────────────────────────────────┐
│                          UI layer                            │
│  MainWindow  ConnectionTree  TerminalWidget  CommandPalette  │
│  SplitView   SnippetsPanel   SFTPPanel       TunnelPanel     │
└────────────────────┬─────────────────────────────────────────┘
                     │
┌────────────────────▼─────────────────────────────────────────┐
│                     Protocol layer                           │
│         SSHWorker  LocalTunnelWorker  RemoteTunnelWorker     │
│                  (QThread + paramiko)                        │
└────────────────────┬─────────────────────────────────────────┘
                     │
┌────────────────────▼─────────────────────────────────────────┐
│                     Storage layer                            │
│            Database (SQLite)   Keychain (macOS)              │
└──────────────────────────────────────────────────────────────┘
                     │
┌────────────────────▼─────────────────────────────────────────┐
│               Optional protocol plugins                      │
│        src/plugins/rdp/   src/plugins/vnc/                   │
│   (disabled by default; enable in Preferences → Features)    │
└──────────────────────────────────────────────────────────────┘
```

---

## Layer descriptions

### Storage layer

| Module | Responsibility |
|--------|---------------|
| `src/storage/database.py` | SQLite CRUD for connections, preferences, snippets, and tunnel rules |
| `src/storage/keychain.py` | Thin wrapper around the `keyring` library for macOS Keychain access |

`Database` is created once in `src/app.py` and passed down to every widget that needs it. There is no global state or singleton.

Passwords are **never written to SQLite**. `save_connection()` blanks the password column and writes to Keychain. `all_connections()` / `get_connection()` populate the password from Keychain when the DB column is empty.

### Protocol layer

`SSHSession` (`src/protocols/ssh_session.py`) is the one SSH session implementation, shared by the Qt and GTK UIs. It owns the paramiko `SSHClient`, the interactive shell channel and its own background thread, and reports through plain callbacks (`on_connected`, `on_data`, `on_error`, `on_finished`, `on_host_key`) invoked on that thread. It imports no GUI toolkit; `tests/test_ssh_session.py` drives it against an in-process paramiko server.

Methods (safe to call from the UI thread):

| Method | Purpose |
|--------|---------|
| `start()` | Begin connecting on the session thread |
| `send(data)` | Write keystrokes to the channel |
| `resize(cols, rows)` | Resize the remote PTY |
| `answer_host_key(trusted)` | Answer an `on_host_key` prompt; the session thread blocks until then |
| `disconnect()` | Close the channel, stop the read loop, release any pending prompt |
| `join(timeout)` | Wait for the session thread to end |
| `open_sftp()` / `get_transport()` | SFTP and transport on the existing connection (tunnels, mounts) |

Connect failures are turned into user-facing text by `ssh_core.describe_error(exc)`, which the CLI uses too.

Each UI adapts the callbacks to its own main loop:

- **Qt:** `SSHWorker` (`src/protocols/ssh.py`) owns one `SSHSession` (as `.session`) and re-emits the callbacks as the signals `connected`, `data_received(bytes)`, `error(str)`, `host_key_prompt(str, str, str)` and `finished`. Qt queues them onto the GUI thread. It holds no other logic; callers use `.session` for everything else.
- **GTK:** `TerminalView` wraps each callback in `GLib.idle_add`.

`LocalTunnelWorker` and `RemoteTunnelWorker` (`src/protocols/tunnel_worker.py`) run in separate QThreads and use the paramiko transport from an existing `SSHSession` to forward ports.

### UI layer

#### MainWindow

The top-level window. It owns:
- `ConnectionTree` (left panel)
- `QTabWidget` (right panel) with a permanent **Home tab** at index 0 and closable **terminal tabs** at index ≥ 1
- `QSystemTrayIcon` menu bar icon with recent connections and quick-connect
- Broadcast input toggle — when active, keystrokes are mirrored to all open terminal panes

Tab lifecycle:
```
double-click host  (or select via Cmd+P palette)
      │
      ▼
_open_terminal(conn)
      │  creates SplitView → TerminalWidget + starts SSHWorker
      │  adds tab to QTabWidget
      ▼
SSHWorker.finished ──► SplitView.all_closed ──► removeTab + deleteLater
      or
user clicks × Disconnect ──► _on_disconnect ──► waits for thread ──► removeTab
      or
user clicks ✕ on tab ──► _on_tab_close_requested ──► shutdown + removeTab
```

#### SplitView

`SplitView` (`src/ui/split_view.py`) is the tab content widget. It holds one or more `TerminalWidget` panes inside a horizontal `QSplitter`. Each pane has a ⊞ button that opens a new SSH session to the same host in a new pane. When all panes close, `all_closed` is emitted and `MainWindow` removes the tab.

#### TerminalWidget

A `QWidget` that combines the SSH session lifecycle (`SSHWorker` → `SSHSession`) with the terminal display (`_PyteTerminal`). It also hosts a side panel with three tabs: snippets (⚡), SFTP (📁), and port forwarding (🔀).

```
SSHWorker ──data_received──► _PyteTerminal.feed()
                                    │
                              pyte.ByteStream
                                    │
                              _Screen (pyte.HistoryScreen)
                                    │
                         QTimer 16 ms ──► _render()
                                    │
                          QPlainTextEdit (document)
```

Disconnect lifecycle (safe shutdown, no thread-destroy crash):

```
user clicks × Disconnect
      │
      ├─ if thread already done (error state)
      │      → _do_close() immediately (emit disconnected)
      │
      └─ if thread still running
             → worker.disconnect() (closes socket)
             → _on_finished fires in main thread
                   → thread.wait(2000)   ← join before deleteLater
                   → _do_close()
```

#### CommandPalette

A VSCode-style `QDialog` (`src/ui/command_palette.py`) opened with `Cmd+P`. It lists all saved connections plus app-level commands and filters them with fuzzy matching (every word in the query must appear as a substring of the item label). Arrow keys navigate; Enter activates; Escape closes.

#### ConnectionTree

A `QTreeWidget` with two-level hierarchy: group headers → connection items. Emits:
- `connection_selected` on single-click (updates Home tab detail panel)
- `connection_activated` on double-click / Enter (opens terminal tab)
- `selection_cleared` when nothing is selected

Live green/red health dots on each item are updated via `set_health(conn_id, status)`.

---

## Data flow: opening a connection

```
1. User double-clicks a host in ConnectionTree  (or activates via Cmd+P palette)
2. connection_activated(conn) signal → MainWindow._open_terminal(conn)
3. _open_terminal(conn):
     a. Check if a tab for conn.id already exists → switch to it
     b. Create SplitView(conn) → SplitView creates TerminalWidget
     c. addTab to QTabWidget
     d. TerminalWidget.start_connection()
4. start_connection():
     a. Create SSHWorker (which creates an SSHSession at the terminal's size)
     b. Connect its signals to TerminalWidget slots
     c. worker.session.start()
5. SSHSession._run() (on the session thread):
     a. paramiko.SSHClient.connect(host, port, ...)
     b. open_session() → invoke_shell(term="xterm-256color")
     c. on_connected → SSHWorker emits connected
     d. loop: channel.recv() → on_data → SSHWorker emits data_received(bytes)
6. data_received → _PyteTerminal.feed(raw)
7. QTimer fires every 16 ms → _render() updates QPlainTextEdit
```

---

## Key design decisions

**Why `QPlainTextEdit` as terminal display?**
Using an existing Qt widget gives us text selection, scrollback, and clipboard for free. The downside is that we drive it with rich `QTextCharFormat` runs rather than a GPU-accelerated custom painter, which is fine for typical terminal output volumes.

**Why pyte instead of a custom ANSI parser?**
pyte implements a proper VT100/xterm state machine including alt-screen mode (mode 1049), which is required for vim, htop, less, etc. Rolling a correct parser from scratch is a multi-month project.

**Why a permanent Home tab?**
The Home tab shows connection details on single-click without destroying terminal sessions. It avoids the classic "I clicked the wrong host and killed my SSH session" problem.

**Why `keyring` instead of direct Keychain API calls?**
`keyring` provides a cross-platform interface and handles the macOS Keychain authorization dialog automatically. If someone runs sshelf on Linux, passwords stay in the Secret Service instead of failing silently.

**Why `SplitView` wraps `TerminalWidget` instead of using it directly?**
This isolates the split-pane logic from the terminal emulator itself. `TerminalWidget` knows nothing about being one of several panes; `SplitView` aggregates health signals and handles the ⊞ button without touching terminal internals.

**Why `session.join()` in `_on_finished`, reconnect and shutdown?**
The session thread emits Qt signals through `SSHWorker` until it ends. Joining it (`join(2)`) before any `deleteLater()` guarantees no signal is emitted from a deleted `SSHWorker`. Reconnect never reuses a worker: the old one is muted (`blockSignals`), disconnected, joined and deleted, and a fresh `SSHWorker` + `SSHSession` serves the new attempt.

---

## Optional protocol plugins

RDP and VNC support lives in `src/plugins/` and is **disabled by default**.  Only SSH is active out of the box.

```
src/plugins/
├── reconnect_bar.py  # make_reconnect_bar() — red "session ended" bar used by both tabs
├── rdp/
│   ├── __init__.py   # exports RDPWidget
│   ├── widget.py     # RDPWidget — status panel, reconnect bar
│   └── worker.py     # RDPWorker — launches xfreerdp / mstsc subprocess
└── vnc/
    ├── __init__.py   # exports VNCWidget
    ├── widget.py     # VNCWidget + _VNCCanvas — live framebuffer display
    └── worker.py     # VNCWorker — pure-Python RFB 3.8 client
```

Enable a protocol in **Preferences → Optional Protocols**.  When enabled, the protocol appears in the connection dialog's Protocol dropdown.  The plugin code is loaded lazily (`from src.plugins.rdp import RDPWidget`) — it is never imported when the plugin is disabled.

**RDP requirements:** `xfreerdp3` or `xfreerdp`, or the built-in `mstsc.exe` on Windows. When xfreerdp is missing, the RDP tab, the launch error, and the RDP notes in the Qt and GTK connection and preferences dialogs show only the install command for this machine. That logic is in `src/protocols/rdp_client.py` (`find_xfreerdp()`, `install_hint()`, `requirement_note()`), which has no Qt import so the GTK build can use it too:

| Platform | Command |
|---|---|
| macOS | `brew install freerdp` |
| Debian / Ubuntu (apt) | `sudo apt install freerdp3-x11` (older releases: `freerdp2-x11`) |
| Fedora (dnf) | `sudo dnf install freerdp` |
| Arch (pacman) | `sudo pacman -S freerdp` |
| openSUSE (zypper) | `sudo zypper install freerdp` |

xfreerdp runs with no stdin and its stderr captured to a temp file. When it exits non-zero, its last few `[ERROR]` / `[WARN]` lines are added to the reconnect bar's message, so the user sees why (certificate changed, NLA refused, bad password) and not just an exit code.

**VNC requirements:** none — the worker is a pure-Python RFB 3.8 implementation.

---

## Terminal side panel features

The right-side panel inside each SSH terminal tab contains three optional sub-panels.  Each can be disabled individually in **Preferences → Terminal Features**.

### ⚡ Commands (Snippets)

`src/ui/snippets_panel.py` — a list of saved commands you can send to the terminal with a double-click or the **Send** button.

**Use case:** store frequently-typed commands (`sudo systemctl restart nginx`, `docker ps -a`, etc.) and send them in one click instead of typing.  Snippets can be **global** (visible in every session) or **per-connection**.

Snippets are stored in the `snippets` table in SQLite.  Export and import are available via the ↑ / ↓ buttons in the panel header (JSON format).

### 📁 SFTP file browser

`src/ui/sftp_panel.py` — a two-pane file manager (local ↔ remote) that opens an SFTP session on the existing SSH connection 800 ms after connect.

### 🔀 Port forwarding (SSH Tunnels)

`src/ui/tunnel_panel.py` — manages SSH port-forwarding rules for the session.

**What is port forwarding?**  SSH can forward TCP ports through the encrypted SSH connection, without exposing those ports directly to the network.

| Direction | What it does | Example |
|-----------|-------------|---------|
| **Local** | `localhost:LOCAL_PORT` → `REMOTE_HOST:REMOTE_PORT` (via SSH host) | Access a remote database (`db.internal:5432`) from `localhost:5432` — the DB is behind the firewall, but the SSH host can reach it. |
| **Remote** | `SSH_HOST:REMOTE_PORT` → `localhost:LOCAL_PORT` | Expose your local dev server (`localhost:3000`) on port `8080` of the remote server so colleagues can preview it. |

Tunnel rules are stored in the `tunnels` table and started/stopped by `LocalTunnelWorker` / `RemoteTunnelWorker` in `src/protocols/tunnel_worker.py`.

---

## JSON backup and restore

**File → Export Connections as JSON…** serialises all saved connections to a portable JSON file.  Passwords can optionally be included (plain text — use with care).

**File → Import Connections from JSON…** reads the file back and adds new connections to the database.  Connections that already exist (same name + host) are skipped.

The JSON format is:

```json
{
  "version": "1.0",
  "app": "sshelf",
  "exported_at": "2026-03-12T10:00:00",
  "connections": [
    {
      "name": "My Server",
      "group": "Production",
      "protocol": "ssh",
      "host": "example.com",
      "port": 0,
      "username": "deploy",
      ...
    }
  ]
}
```

Command snippets have their own JSON export/import via the ↑ / ↓ buttons in the ⚡ Commands panel.
