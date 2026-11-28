#!/usr/bin/env python3
"""Interactive Terminal User Interface (TUI) Application for RBXForge (Phase 13).

Provides:
- TUIApp: coordinates keyboard events, state synchronization, RBXForge WebSocket
  callbacks, and screen rendering.
- run_tui: entry point running TUIApp within TerminalScreen context.

Standard library only. No external packages.
"""

import sys
import threading
import time

from cli.tui_engine import Ansi, Key, TerminalScreen
from cli.tui_layout import TUIState, TUILayout


class TUIApp:
    """Manages the full TUI lifecycle, dispatching user inputs to RBXForge."""

    def __init__(self, rbx, screen=None):
        self.rbx = rbx
        self.state = TUIState()
        self.state.host = getattr(rbx, "host", "127.0.0.1")
        self.state.port = getattr(rbx, "port", 7676)
        self.screen = screen or TerminalScreen()
        self.layout = TUILayout(self.state)
        self.running = False
        self._lock = threading.Lock()

        # Hook into RBXForge callbacks
        self._orig_log = self.rbx.log
        self._orig_error = self.rbx.error
        self._orig_on_open = self.rbx.on_open
        self._orig_on_close = self.rbx.on_close

    def attach_hooks(self):
        """Intercept RBXForge logging and connection callbacks."""
        def hooked_log(message):
            try:
                self._orig_log(message)
            except Exception:
                pass
            with self._lock:
                self.state.add_message("tool" if "tool" in message.lower() else "studio", message)
            self._sync_state_from_rbx()
            if self.running:
                self.screen.draw()

        def hooked_error(message):
            try:
                self._orig_error(message)
            except Exception:
                pass
            with self._lock:
                self.state.add_message("error", message)
            if self.running:
                self.screen.draw()

        def hooked_on_open(conn, path, headers):
            self._orig_on_open(conn, path, headers)
            with self._lock:
                self.state.connected = True
                self.state.add_message("studio", "Roblox Studio plugin connected")
            self._sync_state_from_rbx()
            if self.running:
                self.screen.draw()

        def hooked_on_close(conn):
            self._orig_on_close(conn)
            with self._lock:
                self.state.connected = False
                self.state.add_message("studio", "Roblox Studio plugin disconnected")
            if self.running:
                self.screen.draw()

        self.rbx.log = hooked_log
        self.rbx.error = hooked_error
        self.rbx.on_open = hooked_on_open
        self.rbx.on_close = hooked_on_close

    def detach_hooks(self):
        """Restore original RBXForge callbacks."""
        self.rbx.log = self._orig_log
        self.rbx.error = self._orig_error
        self.rbx.on_open = self._orig_on_open
        self.rbx.on_close = self._orig_on_close

    def _sync_state_from_rbx(self):
        """Sync history, metrics, and locks from rbx instance."""
        with self._lock:
            # Check connection
            with getattr(self.rbx, "connection_lock", threading.Lock()):
                self.state.connected = getattr(self.rbx, "connection", None) is not None

            # History
            history = getattr(self.rbx, "history", None)
            if history:
                summary = history.summary(limit=3)
                entries = [f"{e.tool} -> {e.target_path}" for e in summary.get("entries", [])]
                self.state.update_history(
                    entries,
                    can_undo=summary.get("can_undo", False),
                    can_redo=summary.get("can_redo", False),
                )

    def execute_command(self, line):
        """Execute a user command or AI prompt."""
        line = line.strip()
        if not line:
            return

        with self._lock:
            self.state.add_message("user", line)

        parts = line.split()
        cmd = parts[0].lower()

        if cmd in ("quit", "exit", "q"):
            self.running = False
            return
        elif cmd == "ping":
            self.rbx.send_ping()
        elif cmd == "undo":
            self.rbx.history_undo({})
        elif cmd == "redo":
            self.rbx.history_redo({})
        elif cmd == "lint":
            self.rbx.lint_project({})
        elif cmd == "profile":
            self.rbx.profile_scene({})
        elif cmd == "repair":
            self.rbx.repair_scene({})
        elif cmd == "status":
            with getattr(self.rbx, "connection_lock", threading.Lock()):
                conn = getattr(self.rbx, "connection", None)
            if conn:
                self.state.add_message("studio", f"Connected on {self.state.host}:{self.state.port}")
            else:
                self.state.add_message("studio", f"Disconnected (listening on {self.state.host}:{self.state.port})")
        elif cmd == "help":
            self.state.add_message("studio", "Commands: ping, status, undo, redo, lint, profile, repair, orchestrate <goal>, quit")
            self.state.add_message("studio", "Or enter any natural-language prompt for the AI agent.")
        elif cmd == "orchestrate":
            goal = " ".join(parts[1:]) if len(parts) > 1 else "Build scene"
            self.state.orchestration_stage = "analyze"
            if self.running:
                self.screen.draw()
            # Execute orchestration
            try:
                self.rbx.orchestrate_scene({"goal": goal})
            finally:
                self.state.orchestration_stage = None
        else:
            # Natural language prompt for AI Agent
            self.rbx.ask(line)

        self._sync_state_from_rbx()

    def run(self):
        """Main interactive loop."""
        self.attach_hooks()
        self._sync_state_from_rbx()
        self.state.add_message("ai", "Welcome to RBXForge v1.0.0. Enter a prompt or type 'help'.")
        self.running = True

        try:
            while self.running:
                # Layout & render
                self.screen.refresh_size()
                self.layout.render(self.screen.buffer)
                self.screen.draw()

                # Read next keyboard input (non-blocking with 0.05s timeout)
                key = self.screen.reader.read_key(timeout=0.05)
                if key is None:
                    continue

                if key in (Key.CTRL_C, Key.CTRL_D):
                    self.running = False
                    break
                elif key == Key.CTRL_L:
                    with self._lock:
                        self.state.messages.clear()
                elif key == Key.CTRL_U:
                    self.execute_command("undo")
                elif key == Key.CTRL_R:
                    self.execute_command("redo")
                elif key == Key.BACKSPACE:
                    with self._lock:
                        if self.state.input_text:
                            self.state.input_text = self.state.input_text[:-1]
                elif key == Key.ENTER:
                    cmd_to_run = self.state.input_text
                    with self._lock:
                        self.state.input_text = ""
                    self.execute_command(cmd_to_run)
                elif isinstance(key, str) and len(key) == 1 and key.isprintable():
                    with self._lock:
                        self.state.input_text += key
        finally:
            self.detach_hooks()


def run_tui(rbx):
    """Entry point to launch TUI dashboard if stdin is a TTY."""
    if not hasattr(sys.stdin, "isatty") or not sys.stdin.isatty():
        return False

    screen = TerminalScreen()
    with screen:
        app = TUIApp(rbx, screen=screen)
        app.run()
    return True
