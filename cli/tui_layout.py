#!/usr/bin/env python3
"""Multi-pane TUI layout and widgets for RBXForge (Phase 13B).

Provides:
- TUIState: live observable state container for the dashboard.
- TUILayout: renderer composing split-pane dashboard onto TerminalBuffer:
  - Header: App version, bridge status, listening port.
  - Left Pane: Scrollable AI conversation log, orchestration progress bar,
    and prompt input line.
  - Right Pane:
    - Studio Connection & Pulse Card
    - Scene Diagnostics & Draw Call Budget Card
    - Session History & Undo/Redo Card
    - Operational Concurrency & Lock Sync Card
  - Footer: Keyboard shortcuts helper.

Standard library only. No external packages.
"""

import datetime
from cli.tui_engine import Ansi


class TUIState:
    """Observable state container shared between RBXForge backend and TUI."""

    def __init__(self):
        # Connection
        self.connected = False
        self.host = "127.0.0.1"
        self.port = 7676
        self.place_name = "Roblox Studio"
        self.plugin_version = "0.1.0"
        self.ping_ms = 0.0

        # Conversation & Orchestration
        self.messages = []  # list of {"role": str, "text": str, "time": str}
        self.orchestration_stage = None  # None or "analyze" | "plan" | "build" | "verify" | "profile"
        self.orchestration_goal = None
        self.status_line = "Ready"

        # Diagnostics & Budgets
        self.triangle_count = 0
        self.triangle_budget = 50000
        self.draw_calls = 0
        self.draw_call_budget = 100
        self.lint_issues_count = 0

        # Session History
        self.history_entries = []  # list of strings
        self.can_undo = False
        self.can_redo = False

        # Operational Locks
        self.held_locks = []
        self.vector_clock = 0

        # Input
        self.input_text = ""
        self.cursor_pos = 0
        self.scroll_offset = 0

    def add_message(self, role, text):
        """Append a message to the conversation log."""
        t_str = datetime.datetime.now().strftime("%H:%M:%S")
        self.messages.append({
            "role": role,
            "text": str(text),
            "time": t_str,
        })
        # Reset scroll to bottom on new message
        self.scroll_offset = 0

    def update_metrics(self, triangles=None, draw_calls=None, lint_issues=None):
        if triangles is not None:
            self.triangle_count = int(triangles)
        if draw_calls is not None:
            self.draw_calls = int(draw_calls)
        if lint_issues is not None:
            self.lint_issues_count = int(lint_issues)

    def update_history(self, entries, can_undo=False, can_redo=False):
        self.history_entries = list(entries or [])
        self.can_undo = bool(can_undo)
        self.can_redo = bool(can_redo)


class TUILayout:
    """Renders the dashboard components onto a TerminalBuffer."""

    def __init__(self, state):
        self.state = state

    def render(self, buf):
        """Draw complete UI frame into buffer."""
        buf.clear()
        width = buf.width
        height = buf.height

        if width < 50 or height < 15:
            self._render_compact_fallback(buf, width, height)
            return

        self._render_header(buf, width)
        self._render_footer(buf, width, height)

        # Split width: Left pane ~62%, Right pane ~38%
        left_w = max(30, int(width * 0.62))
        right_w = width - left_w
        main_h = height - 2  # rows 1 to height-2

        self._render_left_pane(buf, row=1, col=0, width=left_w, height=main_h)
        self._render_right_pane(buf, row=1, col=left_w, width=right_w, height=main_h)

    def _render_compact_fallback(self, buf, width, height):
        buf.put_string(0, 0, "RBXForge: Terminal too small (<50x15)", style=Ansi.BOLD + Ansi.BRIGHT_RED)
        buf.put_string(1, 0, f"Status: {'CONNECTED' if self.state.connected else 'DISCONNECTED'}", style=Ansi.GREEN if self.state.connected else Ansi.GRAY)
        buf.put_string(height - 1, 0, f"> {self.state.input_text}", style=Ansi.BRIGHT_WHITE)

    def _render_header(self, buf, width):
        # Top banner background
        title = "⚒ RBXForge v1.0.0 "
        buf.put_string(0, 1, title, style=Ansi.BOLD + Ansi.BRIGHT_CYAN)

        mode_str = "Autonomous AI Studio Bridge"
        if width > 75:
            buf.put_string(0, len(title) + 3, f"│ {mode_str}", style=Ansi.GRAY)

        status_style = Ansi.BOLD + Ansi.BRIGHT_GREEN if self.state.connected else Ansi.BOLD + Ansi.BRIGHT_YELLOW
        status_text = f"● CONNECTED: {self.state.host}:{self.state.port}" if self.state.connected else f"○ WAITING: {self.state.host}:{self.state.port}"
        buf.put_string(0, max(0, width - len(status_text) - 2), status_text, style=status_style)

    def _render_footer(self, buf, width, height):
        r = height - 1
        shortcuts = " [Enter] Submit   [Ctrl+U] Undo   [Ctrl+R] Redo   [Ctrl+L] Clear   [Ctrl+C] Quit"
        buf.put_string(r, 0, shortcuts, max_len=width, style=Ansi.GRAY)

    def _render_left_pane(self, buf, row, col, width, height):
        buf.draw_box(row, col, width, height, title="Conversation & Orchestrator", style=Ansi.BOLD + Ansi.BRIGHT_WHITE, border_style=Ansi.CYAN)

        inner_row = row + 1
        inner_col = col + 2
        inner_w = width - 4
        inner_h = height - 2

        # 1. Pipeline progression bar (if orchestrating)
        orch_offset = 0
        if self.state.orchestration_stage:
            stages = ["analyze", "plan", "build", "verify", "profile"]
            stage_parts = []
            for s in stages:
                if s == self.state.orchestration_stage:
                    stage_parts.append(f"{Ansi.BOLD}{Ansi.BRIGHT_GREEN}[{s.upper()}]{Ansi.RESET}")
                else:
                    stage_parts.append(f"{Ansi.GRAY}{s}{Ansi.RESET}")
            flow = " ➔ ".join(stage_parts)
            buf.put_string(inner_row, inner_col, f"Stage: {flow}", max_len=inner_w)
            inner_row += 1
            orch_offset += 1
            # Divider
            for c in range(col + 1, col + width - 1):
                buf.put_char(inner_row, c, "┄", Ansi.GRAY)
            inner_row += 1
            orch_offset += 1

        # 2. Input line at bottom of left pane
        input_row = row + height - 2
        for c in range(col + 1, col + width - 1):
            buf.put_char(input_row - 1, c, "─", Ansi.CYAN)

        prompt_prefix = "RBXForge > "
        buf.put_string(input_row, inner_col, prompt_prefix, style=Ansi.BOLD + Ansi.BRIGHT_CYAN)
        input_avail_w = inner_w - len(prompt_prefix)
        visible_input = self.state.input_text
        if len(visible_input) > input_avail_w:
            visible_input = visible_input[-(input_avail_w - 1):]
        buf.put_string(input_row, inner_col + len(prompt_prefix), visible_input, max_len=input_avail_w, style=Ansi.BRIGHT_WHITE)

        # 3. Message display area
        msg_area_h = input_row - 1 - inner_row
        if msg_area_h <= 0:
            return

        wrapped_lines = []
        for msg in self.state.messages:
            role = msg.get("role", "ai").upper()
            t = msg.get("time", "")
            text = msg.get("text", "")

            # Badge styling
            if role == "USER":
                badge = f"{t} [USER] "
                badge_style = Ansi.BOLD + Ansi.BRIGHT_WHITE
                text_style = Ansi.WHITE
            elif role == "AI":
                badge = f"{t} [AI] "
                badge_style = Ansi.BOLD + Ansi.BRIGHT_CYAN
                text_style = Ansi.BRIGHT_CYAN
            elif role == "TOOL":
                badge = f"{t} [TOOL] "
                badge_style = Ansi.BOLD + Ansi.BRIGHT_YELLOW
                text_style = Ansi.YELLOW
            elif role == "ERROR":
                badge = f"{t} [ERR] "
                badge_style = Ansi.BOLD + Ansi.BRIGHT_RED
                text_style = Ansi.RED
            else:
                badge = f"{t} [{role}] "
                badge_style = Ansi.BOLD + Ansi.GRAY
                text_style = Ansi.GRAY

            # Word wrap into inner_w
            words = text.split(" ")
            line_buf = badge
            for w in words:
                sep = "" if line_buf == badge or line_buf.endswith(" ") else " "
                if len(line_buf) + len(w) + len(sep) <= inner_w:
                    line_buf += sep + w
                else:
                    wrapped_lines.append((line_buf, badge_style if line_buf.startswith(badge) else text_style))
                    line_buf = "    " + w
            if line_buf.strip():
                wrapped_lines.append((line_buf, badge_style if line_buf.startswith(badge) else text_style))

        # Render visible slice (tail)
        if len(wrapped_lines) > msg_area_h:
            visible_slice = wrapped_lines[-msg_area_h:]
        else:
            visible_slice = wrapped_lines

        for idx, (l_text, l_style) in enumerate(visible_slice):
            buf.put_string(inner_row + idx, inner_col, l_text, max_len=inner_w, style=l_style)

    def _render_right_pane(self, buf, row, col, width, height):
        card_w = width
        # Vertical card partitioning
        c1_h = 5  # Studio Connection
        c2_h = 6  # Diagnostics
        c3_h = 6  # Session History
        c4_h = max(4, height - (c1_h + c2_h + c3_h))  # Locks & Sync

        # Card 1: Studio Connection
        buf.draw_box(row, col, card_w, c1_h, title="Studio Bridge", style=Ansi.BOLD + Ansi.BRIGHT_WHITE, border_style=Ansi.GRAY)
        c1_inner = row + 1
        st_color = Ansi.BRIGHT_GREEN if self.state.connected else Ansi.GRAY
        buf.put_string(c1_inner, col + 2, f"Status:  {'CONNECTED' if self.state.connected else 'STANDBY'}", max_len=card_w - 4, style=st_color)
        buf.put_string(c1_inner + 1, col + 2, f"Target:  {self.state.place_name}", max_len=card_w - 4, style=Ansi.WHITE)
        buf.put_string(c1_inner + 2, col + 2, f"Ping:    {self.state.ping_ms:.1f} ms", max_len=card_w - 4, style=Ansi.GRAY)

        # Card 2: Scene Diagnostics & Budgets
        r2 = row + c1_h
        buf.draw_box(r2, col, card_w, c2_h, title="Scene Health", style=Ansi.BOLD + Ansi.BRIGHT_WHITE, border_style=Ansi.GRAY)
        c2_inner = r2 + 1
        tri_ratio = (self.state.triangle_count / self.state.triangle_budget) if self.state.triangle_budget else 0.0
        buf.put_string(c2_inner, col + 2, f"Tris: {self.state.triangle_count:,}/{self.state.triangle_budget:,}", max_len=card_w - 4, style=Ansi.WHITE)
        buf.draw_progress_bar(c2_inner + 1, col + 2, min(card_w - 4, 18), tri_ratio, style=Ansi.BRIGHT_CYAN)

        dc_ratio = (self.state.draw_calls / self.state.draw_call_budget) if self.state.draw_call_budget else 0.0
        buf.put_string(c2_inner + 2, col + 2, f"DrawCalls: {self.state.draw_calls}/{self.state.draw_call_budget}", max_len=card_w - 4, style=Ansi.WHITE)
        lint_str = f"Lint: {self.state.lint_issues_count} issues" if self.state.lint_issues_count > 0 else "Lint: Clean"
        buf.put_string(c2_inner + 3, col + 2, lint_str, max_len=card_w - 4, style=Ansi.BRIGHT_GREEN if self.state.lint_issues_count == 0 else Ansi.BRIGHT_RED)

        # Card 3: Session History & Undo
        r3 = r2 + c2_h
        buf.draw_box(r3, col, card_w, c3_h, title="Session History", style=Ansi.BOLD + Ansi.BRIGHT_WHITE, border_style=Ansi.GRAY)
        c3_inner = r3 + 1
        undo_str = f"Undo: {'[Available]' if self.state.can_undo else 'None'}"
        redo_str = f"Redo: {'[Available]' if self.state.can_redo else 'None'}"
        buf.put_string(c3_inner, col + 2, f"{undo_str}  {redo_str}", max_len=card_w - 4, style=Ansi.BRIGHT_CYAN if self.state.can_undo else Ansi.GRAY)

        recent = self.state.history_entries[-2:] if self.state.history_entries else ["(no mutations yet)"]
        for idx, entry in enumerate(recent):
            buf.put_string(c3_inner + 1 + idx, col + 2, f"• {entry}", max_len=card_w - 4, style=Ansi.GRAY)

        # Card 4: Operational Locks & Concurrency
        r4 = r3 + c3_h
        buf.draw_box(r4, col, card_w, c4_h, title="Locks & Sync", style=Ansi.BOLD + Ansi.BRIGHT_WHITE, border_style=Ansi.GRAY)
        c4_inner = r4 + 1
        lock_status = f"Held: {len(self.state.held_locks)}" if self.state.held_locks else "Held: None"
        buf.put_string(c4_inner, col + 2, lock_status, max_len=card_w - 4, style=Ansi.WHITE)
        clock_str = f"Clock: Lamport #{self.state.vector_clock}"
        buf.put_string(c4_inner + 1, col + 2, clock_str, max_len=card_w - 4, style=Ansi.GRAY)
