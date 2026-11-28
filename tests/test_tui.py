#!/usr/bin/env python3
"""Unit and integration tests for RBXForge TUI Engine and Layout (Phase 13).

Tests:
- ANSI sequences and ANSI strip utility.
- TerminalBuffer clipping, character placement, string rendering.
- Box drawing with Unicode characters, title placement, progress bars.
- Double-buffered matrix rendering efficiency and style escapes.
- KeyReader sequence parsing (control keys, escape arrow sequences).
- TerminalScreen size detection, safety handlers, and context manager.
"""

import io
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cli.tui_engine import Ansi, TerminalBuffer, Key, KeyReader, TerminalScreen


class TestAnsiAndBuffer(unittest.TestCase):
    def test_ansi_strip(self):
        colored = f"{Ansi.BOLD}{Ansi.CYAN}Hello {Ansi.BRIGHT_GREEN}World{Ansi.RESET}"
        stripped = Ansi.strip(colored)
        self.assertEqual(stripped, "Hello World")

    def test_ansi_goto(self):
        pos = Ansi.goto(5, 12)
        self.assertEqual(pos, "\x1b[5;12H")
        # Bounds checking to at least 1
        pos_zero = Ansi.goto(0, -3)
        self.assertEqual(pos_zero, "\x1b[1;1H")

    def test_buffer_initialization_and_clear(self):
        buf = TerminalBuffer(width=40, height=10)
        self.assertEqual(buf.width, 40)
        self.assertEqual(buf.height, 10)
        self.assertEqual(len(buf.cells), 10)
        self.assertEqual(len(buf.cells[0]), 40)
        self.assertEqual(buf.cells[0][0], " ")

    def test_buffer_put_char_and_clipping(self):
        buf = TerminalBuffer(width=20, height=8)
        buf.put_char(2, 3, "X", Ansi.RED)
        self.assertEqual(buf.cells[2][3], "X")
        self.assertEqual(buf.styles[2][3], Ansi.RED)

        # Out-of-bounds put_char must be safely ignored
        buf.put_char(-1, 0, "Y")
        buf.put_char(0, 25, "Z")
        buf.put_char(10, 5, "W")

    def test_buffer_put_string_and_clipping(self):
        buf = TerminalBuffer(width=20, height=6)
        buf.put_string(1, 2, "RBXForge", style=Ansi.CYAN)
        rendered_row = "".join(buf.cells[1])
        self.assertIn("RBXForge", rendered_row)
        self.assertEqual(buf.styles[1][2], Ansi.CYAN)

        # Clipping at right edge
        buf.put_string(2, 15, "LongStringToClip")
        self.assertEqual("".join(buf.cells[2][15:20]), "LongS")

    def test_buffer_draw_box(self):
        buf = TerminalBuffer(width=25, height=8)
        buf.draw_box(1, 1, 20, 5, title="Status", style=Ansi.BOLD, border_style=Ansi.GRAY)

        # Corners
        self.assertEqual(buf.cells[1][1], "┌")
        self.assertEqual(buf.cells[1][20], "┐")
        self.assertEqual(buf.cells[5][1], "└")
        self.assertEqual(buf.cells[5][20], "┘")

        # Title
        rendered_title_line = "".join(buf.cells[1])
        self.assertIn("Status", rendered_title_line)

    def test_buffer_draw_progress_bar(self):
        buf = TerminalBuffer(width=30, height=5)
        buf.draw_progress_bar(1, 2, 12, 0.5)
        # width 12: '[' + 10 inner + ']' -> 0.5 ratio = 5 filled, 5 empty
        row_str = "".join(buf.cells[1][2:14])
        self.assertEqual(row_str, "[■■■■■□□□□□]")

    def test_buffer_render_output(self):
        buf = TerminalBuffer(width=10, height=3)
        buf.put_string(0, 0, "ABC", style=Ansi.GREEN)
        output = buf.render()
        self.assertTrue(output.startswith(Ansi.CURSOR_HOME))
        self.assertIn("ABC", output)
        self.assertIn(Ansi.GREEN, output)
        self.assertIn(Ansi.RESET, output)


class TestKeyReader(unittest.TestCase):
    def test_key_constants(self):
        self.assertEqual(Key.UP, "UP")
        self.assertEqual(Key.ENTER, "ENTER")
        self.assertEqual(Key.CTRL_C, "CTRL_C")

    def test_key_reader_with_none_fd(self):
        reader = KeyReader(in_stream=io.StringIO())
        self.assertIsNone(reader.read_key(timeout=0.01))


class TestTerminalScreen(unittest.TestCase):
    def test_terminal_screen_initialization(self):
        out = io.StringIO()
        inp = io.StringIO()
        screen = TerminalScreen(out_stream=out, in_stream=inp)
        self.assertFalse(screen.is_tty)
        self.assertGreaterEqual(screen.width, 10)
        self.assertGreaterEqual(screen.height, 5)

    def test_terminal_screen_context_manager_safety(self):
        out = io.StringIO()
        inp = io.StringIO()
        screen = TerminalScreen(out_stream=out, in_stream=inp)
        # In non-TTY, entering and exiting should complete cleanly without error
        with screen as s:
            self.assertIsNotNone(s)
            s.refresh_size()
        self.assertFalse(screen.running)


from cli.tui_layout import TUIState, TUILayout


class TestTUILayout(unittest.TestCase):
    def test_state_message_and_metrics_updates(self):
        state = TUIState()
        state.add_message("user", "Build a fortress")
        state.add_message("ai", "Planning structure...")
        self.assertEqual(len(state.messages), 2)
        self.assertEqual(state.messages[0]["role"], "user")
        self.assertEqual(state.messages[1]["role"], "ai")

        state.update_metrics(triangles=15000, draw_calls=45, lint_issues=2)
        self.assertEqual(state.triangle_count, 15000)
        self.assertEqual(state.draw_calls, 45)
        self.assertEqual(state.lint_issues_count, 2)

        state.update_history(["create_part Workspace/Wall", "modify_instance Workspace/Wall"], can_undo=True)
        self.assertTrue(state.can_undo)
        self.assertFalse(state.can_redo)
        self.assertEqual(len(state.history_entries), 2)

    def test_layout_render_compact_fallback(self):
        state = TUIState()
        layout = TUILayout(state)
        buf = TerminalBuffer(width=40, height=10)
        layout.render(buf)
        rendered = buf.render()
        self.assertIn("Terminal too small", rendered)

    def test_layout_render_standard(self):
        state = TUIState()
        state.connected = True
        state.add_message("user", "create a red cube")
        state.add_message("ai", "Created cube at Workspace/Cube")
        state.orchestration_stage = "build"
        state.update_metrics(triangles=800, draw_calls=12, lint_issues=0)
        state.update_history(["create_part Workspace/Cube"], can_undo=True)

        layout = TUILayout(state)
        buf = TerminalBuffer(width=90, height=26)
        layout.render(buf)
        rendered = buf.render()

        self.assertIn("RBXForge v1.0.0", rendered)
        self.assertIn("CONNECTED", rendered)
        self.assertIn("Conversation & Orchestrator", rendered)
        self.assertIn("create a red cube", rendered)
        self.assertIn("Created cube at Workspace/Cube", rendered)
        self.assertIn("BUILD", rendered)
        self.assertIn("Scene Health", rendered)
        self.assertIn("Session History", rendered)
        self.assertIn("Locks & Sync", rendered)


from cli.tui import TUIApp, run_tui


class FakeRBXForTUI:
    def __init__(self):
        self.host = "127.0.0.1"
        self.port = 7676
        self.connection = None
        self.connection_lock = threading.Lock()
        self.asked_prompts = []
        self.logs = []
        self.errors = []
        self.orchestrated_goals = []
        self.history = FakeHistory()

    def log(self, msg):
        self.logs.append(msg)

    def error(self, msg):
        self.errors.append(msg)

    def on_open(self, conn, path, headers):
        with self.connection_lock:
            self.connection = conn

    def on_close(self, conn):
        with self.connection_lock:
            self.connection = None

    def send_ping(self):
        self.log("ping sent")

    def ask(self, prompt):
        self.asked_prompts.append(prompt)
        self.log(f"AI OK: answered {prompt}")

    def history_undo(self, params):
        self.log("history_undo executed")

    def history_redo(self, params):
        self.log("history_redo executed")

    def lint_project(self, params):
        self.log("lint_project executed")

    def profile_scene(self, params):
        self.log("profile_scene executed")

    def repair_scene(self, params):
        self.log("repair_scene executed")

    def orchestrate_scene(self, params):
        self.orchestrated_goals.append(params.get("goal"))
        self.log("orchestrate_scene completed")


class FakeHistory:
    def summary(self, limit=3):
        return {
            "entries": [],
            "can_undo": True,
            "can_redo": False,
        }


import threading


class TestTUIApp(unittest.TestCase):
    def test_app_initialization_and_hook_lifecycle(self):
        fake_rbx = FakeRBXForTUI()
        app = TUIApp(fake_rbx)
        self.assertEqual(app.state.host, "127.0.0.1")
        self.assertEqual(app.state.port, 7676)
        self.assertFalse(app.state.connected)

        app.attach_hooks()
        # Logging through rbx should add message to state
        fake_rbx.log("hello from studio")
        self.assertTrue(any("hello from studio" in m["text"] for m in app.state.messages))

        # Connection open hook
        fake_rbx.on_open("dummy_conn", "/", {})
        self.assertTrue(app.state.connected)

        # Connection close hook
        fake_rbx.on_close("dummy_conn")
        self.assertFalse(app.state.connected)

        app.detach_hooks()

    def test_app_execute_commands(self):
        fake_rbx = FakeRBXForTUI()
        app = TUIApp(fake_rbx)
        app.attach_hooks()

        # Help
        app.execute_command("help")
        self.assertTrue(any("Commands:" in m["text"] for m in app.state.messages))

        # Ping
        app.execute_command("ping")
        self.assertIn("ping sent", fake_rbx.logs)

        # Undo / Redo
        app.execute_command("undo")
        self.assertIn("history_undo executed", fake_rbx.logs)
        app.execute_command("redo")
        self.assertIn("history_redo executed", fake_rbx.logs)

        # Diagnostics & healing
        app.execute_command("lint")
        self.assertIn("lint_project executed", fake_rbx.logs)
        app.execute_command("profile")
        self.assertIn("profile_scene executed", fake_rbx.logs)
        app.execute_command("repair")
        self.assertIn("repair_scene executed", fake_rbx.logs)

        # Orchestrate
        app.execute_command("orchestrate Build an arena")
        self.assertIn("Build an arena", fake_rbx.orchestrated_goals)

        # Natural language AI prompt
        app.execute_command("create a blue sphere")
        self.assertIn("create a blue sphere", fake_rbx.asked_prompts)

        # Quit
        app.running = True
        app.execute_command("quit")
        self.assertFalse(app.running)

        app.detach_hooks()

    def test_run_tui_non_tty_returns_false(self):
        fake_rbx = FakeRBXForTUI()
        orig_isatty = getattr(sys.stdin, "isatty", None)
        try:
            sys.stdin.isatty = lambda: False
            result = run_tui(fake_rbx)
            self.assertFalse(result)
        finally:
            if orig_isatty is not None:
                sys.stdin.isatty = orig_isatty


if __name__ == "__main__":
    unittest.main()

