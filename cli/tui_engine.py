#!/usr/bin/env python3
"""Pure standard-library ANSI terminal engine for RBXForge TUI (Phase 13A).

Provides:
- Ansi: ANSI escape sequence constants (colors, styles, cursor, buffer).
- TerminalBuffer: double-buffered 2D text canvas supporting box drawing,
  clipping, styling, and flicker-free rendering.
- Key: symbolic key event representations.
- KeyReader: non-blocking, multi-byte VT100/ANSI keyboard input parser.
- TerminalScreen: context manager managing raw mode, alternate screen buffer,
  cursor visibility, and signal-safe terminal restoration.

Standard library only. No external packages.
"""

import os
import signal
import sys
import threading
import time

try:
    import termios
    import tty
    import select
    HAS_TERMIOS = True
except ImportError:
    HAS_TERMIOS = False


# --------------------------------------------------------------------------- #
# ANSI Escape Sequences
# --------------------------------------------------------------------------- #

class Ansi:
    ESC = "\x1b"
    CSI = "\x1b["

    # Buffer & Cursor
    ALT_BUFFER_ON = "\x1b[?1049h"
    ALT_BUFFER_OFF = "\x1b[?1049l"
    CURSOR_HIDE = "\x1b[?25l"
    CURSOR_SHOW = "\x1b[?25h"
    CLEAR_SCREEN = "\x1b[2J"
    CURSOR_HOME = "\x1b[H"

    # Formatting & Styles
    RESET = "\x1b[0m"
    BOLD = "\x1b[1m"
    DIM = "\x1b[2m"
    ITALIC = "\x1b[3m"
    UNDERLINE = "\x1b[4m"

    # Standard & High-Intensity Foreground Colors
    BLACK = "\x1b[30m"
    RED = "\x1b[31m"
    GREEN = "\x1b[32m"
    YELLOW = "\x1b[33m"
    BLUE = "\x1b[34m"
    MAGENTA = "\x1b[35m"
    CYAN = "\x1b[36m"
    WHITE = "\x1b[37m"

    GRAY = "\x1b[90m"
    BRIGHT_RED = "\x1b[91m"
    BRIGHT_GREEN = "\x1b[92m"
    BRIGHT_YELLOW = "\x1b[93m"
    BRIGHT_BLUE = "\x1b[94m"
    BRIGHT_MAGENTA = "\x1b[95m"
    BRIGHT_CYAN = "\x1b[96m"
    BRIGHT_WHITE = "\x1b[97m"

    # Background Colors
    BG_BLACK = "\x1b[40m"
    BG_BLUE = "\x1b[44m"
    BG_GRAY = "\x1b[100m"

    @staticmethod
    def goto(row, col):
        """1-based row and column cursor positioning."""
        return f"\x1b[{max(1, int(row))};{max(1, int(col))}H"

    @staticmethod
    def strip(text):
        """Remove ANSI escape sequences from text for accurate length calculation."""
        import re
        return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


# --------------------------------------------------------------------------- #
# Key Codes & Input Parser
# --------------------------------------------------------------------------- #

class Key:
    UP = "UP"
    DOWN = "DOWN"
    LEFT = "LEFT"
    RIGHT = "RIGHT"
    HOME = "HOME"
    END = "END"
    PAGE_UP = "PAGE_UP"
    PAGE_DOWN = "PAGE_DOWN"
    ENTER = "ENTER"
    BACKSPACE = "BACKSPACE"
    DELETE = "DELETE"
    TAB = "TAB"
    ESCAPE = "ESCAPE"
    CTRL_C = "CTRL_C"
    CTRL_D = "CTRL_D"
    CTRL_L = "CTRL_L"
    CTRL_U = "CTRL_U"
    CTRL_R = "CTRL_R"
    CTRL_Z = "CTRL_Z"


class KeyReader:
    """Non-blocking keyboard reader decoding ANSI/VT100 key sequences."""

    def __init__(self, in_stream=None):
        self.in_stream = in_stream or sys.stdin
        try:
            self.fd = self.in_stream.fileno() if hasattr(self.in_stream, "fileno") else None
        except Exception:
            self.fd = None

    def read_key(self, timeout=0.05):
        """Read a single key or key sequence within timeout (seconds).

        Returns:
            Key constant, or single character string, or None if timed out.
        """
        if not HAS_TERMIOS or self.fd is None:
            return None

        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return None

        try:
            ch = os.read(self.fd, 1).decode("utf-8", errors="ignore")
        except Exception:
            return None

        if not ch:
            return None

        # Control keys
        if ch == "\x03":
            return Key.CTRL_C
        elif ch == "\x04":
            return Key.CTRL_D
        elif ch == "\x0c":
            return Key.CTRL_L
        elif ch == "\x15":
            return Key.CTRL_U
        elif ch == "\x12":
            return Key.CTRL_R
        elif ch == "\x1a":
            return Key.CTRL_Z
        elif ch in ("\r", "\n"):
            return Key.ENTER
        elif ch in ("\x7f", "\x08"):
            return Key.BACKSPACE
        elif ch == "\t":
            return Key.TAB

        # Escape sequences
        if ch == "\x1b":
            # Check if there is more input waiting
            r, _, _ = select.select([self.fd], [], [], 0.03)
            if not r:
                return Key.ESCAPE

            seq = os.read(self.fd, 8).decode("utf-8", errors="ignore")
            if seq.startswith("["):
                body = seq[1:]
                if body == "A":
                    return Key.UP
                elif body == "B":
                    return Key.DOWN
                elif body == "C":
                    return Key.RIGHT
                elif body == "D":
                    return Key.LEFT
                elif body in ("H", "1~"):
                    return Key.HOME
                elif body in ("F", "4~"):
                    return Key.END
                elif body == "3~":
                    return Key.DELETE
                elif body == "5~":
                    return Key.PAGE_UP
                elif body == "6~":
                    return Key.PAGE_DOWN
            return Key.ESCAPE

        return ch


# --------------------------------------------------------------------------- #
# Terminal 2D Canvas Buffer
# --------------------------------------------------------------------------- #

class TerminalBuffer:
    """Double-buffered text matrix supporting styled clipping and rendering."""

    def __init__(self, width=80, height=24):
        self.width = max(10, width)
        self.height = max(5, height)
        self.clear()

    def clear(self):
        """Clear canvas with empty spaces."""
        self.cells = [[" " for _ in range(self.width)] for _ in range(self.height)]
        self.styles = [["" for _ in range(self.width)] for _ in range(self.height)]

    def resize(self, width, height):
        """Resize canvas dimensions and clear."""
        self.width = max(10, width)
        self.height = max(5, height)
        self.clear()

    def put_char(self, row, col, char, style=""):
        """Put a single character with optional style at 0-indexed (row, col)."""
        if 0 <= row < self.height and 0 <= col < self.width:
            self.cells[row][col] = char
            self.styles[row][col] = style

    def put_string(self, row, col, text, max_len=None, style=""):
        """Write a string horizontally, clipping to canvas bounds."""
        if not (0 <= row < self.height):
            return
        if col >= self.width:
            return

        visible = Ansi.strip(text)
        limit = len(visible) if max_len is None else min(len(visible), max_len)
        limit = min(limit, self.width - col)

        for i in range(limit):
            target_col = col + i
            if target_col >= 0:
                self.cells[row][target_col] = visible[i]
                self.styles[row][target_col] = style

    def draw_box(self, row, col, width, height, title=None, style="", border_style=""):
        """Draw a Unicode box with optional title: ┌─┐│└─┘."""
        if width < 2 or height < 2:
            return

        r2 = min(row + height - 1, self.height - 1)
        c2 = min(col + width - 1, self.width - 1)
        if row >= self.height or col >= self.width or r2 < 0 or c2 < 0:
            return

        # Corners
        self.put_char(row, col, "┌", border_style)
        self.put_char(row, c2, "┐", border_style)
        self.put_char(r2, col, "└", border_style)
        self.put_char(r2, c2, "┘", border_style)

        # Horizontal borders
        for c in range(col + 1, c2):
            self.put_char(row, c, "─", border_style)
            self.put_char(r2, c, "─", border_style)

        # Vertical borders
        for r in range(row + 1, r2):
            self.put_char(r, col, "│", border_style)
            self.put_char(r, c2, "│", border_style)

        # Title
        if title:
            title_str = f" {title} "
            self.put_string(row, col + 2, title_str, max_len=width - 4, style=style)

    def draw_progress_bar(self, row, col, width, ratio, style=Ansi.BRIGHT_CYAN, empty_style=Ansi.GRAY):
        """Draw an ASCII/Unicode progress bar: [■■■■□□□□□□]."""
        if width < 4:
            return
        inner_width = width - 2
        clamped_ratio = max(0.0, min(1.0, float(ratio)))
        filled = int(round(inner_width * clamped_ratio))

        self.put_char(row, col, "[", empty_style)
        for i in range(inner_width):
            if i < filled:
                self.put_char(row, col + 1 + i, "■", style)
            else:
                self.put_char(row, col + 1 + i, "□", empty_style)
        self.put_char(row, col + width - 1, "]", empty_style)

    def render(self):
        """Compile the entire 2D matrix into a single escape-coded render string."""
        lines = []
        for r in range(self.height):
            row_chunks = []
            curr_style = None
            for c in range(self.width):
                char = self.cells[r][c]
                style = self.styles[r][c]
                if style != curr_style:
                    if curr_style:
                        row_chunks.append(Ansi.RESET)
                    if style:
                        row_chunks.append(style)
                    curr_style = style
                row_chunks.append(char)
            if curr_style:
                row_chunks.append(Ansi.RESET)
            lines.append("".join(row_chunks))
        return Ansi.CURSOR_HOME + "\n".join(lines)


# --------------------------------------------------------------------------- #
# Terminal Context Manager
# --------------------------------------------------------------------------- #

class TerminalScreen:
    """Manages raw terminal mode, alternate screen buffer, and signal safety."""

    def __init__(self, out_stream=None, in_stream=None):
        self.out_stream = out_stream or sys.stdout
        self.in_stream = in_stream or sys.stdin
        self.is_tty = hasattr(self.in_stream, "isatty") and self.in_stream.isatty()
        self.old_attr = None
        self.running = False
        self._lock = threading.Lock()
        self.width, self.height = self.get_size()
        self.buffer = TerminalBuffer(self.width, self.height)
        self.reader = KeyReader(self.in_stream)
        self._orig_sigwinch = None

    def get_size(self):
        """Determine terminal columns and rows."""
        try:
            sz = os.get_terminal_size()
            return sz.columns, sz.lines
        except Exception:
            return 80, 24

    def enter(self):
        """Enter raw mode, switch to alternate screen, and hide cursor."""
        if not self.is_tty or not HAS_TERMIOS:
            return self

        with self._lock:
            self.running = True
            try:
                self.old_attr = termios.tcgetattr(self.in_stream.fileno())
                tty.setraw(self.in_stream.fileno())
            except Exception:
                pass

            # Setup alternate buffer and hide cursor
            self.out_stream.write(Ansi.ALT_BUFFER_ON + Ansi.CURSOR_HIDE + Ansi.CLEAR_SCREEN)
            self.out_stream.flush()

            # Listen to window resize signal
            if hasattr(signal, "SIGWINCH"):
                try:
                    self._orig_sigwinch = signal.signal(signal.SIGWINCH, self._on_resize)
                except Exception:
                    pass
        return self

    def exit(self):
        """Restore normal terminal settings, buffer, and cursor."""
        with self._lock:
            if not self.running:
                return
            self.running = False

            if hasattr(signal, "SIGWINCH") and self._orig_sigwinch is not None:
                try:
                    signal.signal(signal.SIGWINCH, self._orig_sigwinch)
                except Exception:
                    pass

            # Restore cursor and alternate buffer
            try:
                self.out_stream.write(Ansi.ALT_BUFFER_OFF + Ansi.CURSOR_SHOW + Ansi.RESET)
                self.out_stream.flush()
            except Exception:
                pass

            # Restore termios attributes
            if HAS_TERMIOS and self.old_attr is not None:
                try:
                    termios.tcsetattr(self.in_stream.fileno(), termios.TCSADRAIN, self.old_attr)
                except Exception:
                    pass

    def __enter__(self):
        return self.enter()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.exit()

    def _on_resize(self, signum, frame):
        """Handle SIGWINCH signal."""
        self.refresh_size()

    def refresh_size(self):
        """Update buffer dimensions on resize."""
        w, h = self.get_size()
        if w != self.width or h != self.height:
            self.width = w
            self.height = h
            self.buffer.resize(w, h)

    def draw(self):
        """Render and flush the buffer to stdout."""
        with self._lock:
            if not self.running:
                return
            content = self.buffer.render()
            self.out_stream.write(content)
            self.out_stream.flush()
