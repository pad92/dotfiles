#!/usr/bin/env python3
"""Feeds the audio visualizer label at the bottom of hyprlock.

visualizer.sh starts this daemon from the label. It runs cava, turns each
frame into ROWS lines of Pango markup (stacked block characters colored by
height, like a Winamp spectrum) and writes it to
$XDG_RUNTIME_DIR/hyprlock-visualizer/frame. When a sound follows a silence it
also writes to the wake pipe, on which visualizer.sh waits. It stops cava and
exits once no hyprlock process of the user is left.
"""

import fcntl
import json
import math
import os
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

# Must match the label in hyprlock.conf (the carousel lock screen has none).
# At 48 pt the block glyphs of JetBrains Mono stack without a gap between rows,
# and six rows (516 px) fill about the bottom third of a 1440 px screen.
FONT_SIZE_PT = 48
LETTER_SPACING_PT = 2
ROWS = 6
# JetBrains Mono advance: 600 units of a 1000-unit em. Pango renders points at
# 96 dpi.
ADVANCE_EM = 0.6
PT_TO_PX = 96 / 72
# Extra bars past the edge, which hyprlock clips, so the line always spans
# the whole width.
EXTRA_BARS = 2
FALLBACK_WIDTH = 1920
MAX_BARS = 512
# Width of one bar, measured with PangoCairo: hinting rounds the glyph advance
# to whole pixels and truncates the letter spacing (48 pt: 38 + 2 px).
CELL_PX = round(FONT_SIZE_PT * ADVANCE_EM * PT_TO_PX) + int(
    LETTER_SPACING_PT * PT_TO_PX
)
# The label of hyprlock.conf reads a frame every 50 ms (cmd[update:50]): cava
# would compute five frames a second that nobody shows at 25.
FRAMERATE = 20
# Seconds of silence after which cava stops computing until a sound comes
# back. Silence renders an empty frame, so the screen does not change.
SLEEP_SECONDS = 2

STEPS = 8
MAX_LEVEL = ROWS * STEPS
# An empty cell is a no-break space: hyprlock's text_trim strips ordinary
# spaces, which would shift the centered bars.
EMPTY = "\u00a0"
GLYPHS = EMPTY + "▁▂▃▄▅▆▇█"
# Winamp-style spectrum: the color follows the height of the row, bottom row
# first, so quiet bars stay green and only loud ones reach the red. Gruvbox
# Dark, kept in sync with hyprlock.conf. One color per row.
ROW_COLORS = ("#b8bb26", "#b8bb26", "#fabd2f", "#fabd2f", "#fe8019", "#fb4934")
# Faint: the strip is a backdrop behind the clock and the music block.
ALPHA = "20%"

CHECK_INTERVAL_SECONDS = 1.0


def parse_frame(line):
    """Returns the bar levels of a cava ascii frame such as "0;3;24;"."""
    try:
        return [
            min(max(int(value), 0), MAX_LEVEL)
            for value in line.split(";")
            if value.strip()
        ]
    except ValueError:
        return None


def cell(level, row):
    """Returns the glyph and color of a bar at row (0 is the bottom)."""
    full, part = divmod(level, STEPS)
    if row < full:
        return GLYPHS[STEPS], ROW_COLORS[row]
    if row == full and part:
        return GLYPHS[part], ROW_COLORS[row]
    return EMPTY, None


# The glyph and the color of every cell, by row then level, worked out once:
# a frame is rendered 20 times a second.
GLYPH_TABLE = tuple(
    tuple(cell(level, row)[0] for level in range(MAX_LEVEL + 1)) for row in range(ROWS)
)
COLOR_TABLE = tuple(
    tuple(cell(level, row)[1] for level in range(MAX_LEVEL + 1)) for row in range(ROWS)
)
SPAN_OPEN = {
    color: f'<span foreground="{color}" fgalpha="{ALPHA}">' for color in ROW_COLORS
}


def render_row(levels, row):
    """Returns the markup of one row. Neighboring cells of the same color
    share one span."""
    glyphs, colors = GLYPH_TABLE[row], COLOR_TABLE[row]
    parts = []
    current = None
    for level in levels:
        color = colors[level]
        if color != current:
            if current is not None:
                parts.append("</span>")
            if color is not None:
                parts.append(SPAN_OPEN[color])
            current = color
        parts.append(glyphs[level])
    if current is not None:
        parts.append("</span>")
    return "".join(parts)


def render(levels):
    """Returns the ROWS lines of markup of one frame, top row first, or ""
    when every bar is silent."""
    if not any(levels):
        return ""
    rows = "\n".join(render_row(levels, row) for row in reversed(range(ROWS)))
    return f'<span letter_spacing="{LETTER_SPACING_PT * 1024}">{rows}</span>'


def bar_count(width_px):
    """Returns how many bars fill a line of width_px logical pixels."""
    if width_px <= 0:
        return 1
    return min(math.ceil(width_px / CELL_PX) + EXTRA_BARS, MAX_BARS)


def widest_monitor(monitors):
    """Returns the widest width in pixels among `hyprctl monitors -j` entries.

    The width is not divided by the monitor scale: hyprlock passes font_size
    to Pango unscaled, so on a scaled output the glyphs may cover as few
    pixels as at scale 1. Too many bars only get clipped, too few would leave
    part of the edge empty.
    """
    widths = []
    for monitor in monitors:
        try:
            width, height = float(monitor["width"]), float(monitor["height"])
            transform = int(monitor.get("transform") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        # Odd transforms rotate the output by 90 or 270 degrees.
        widths.append(height if transform % 2 else width)
    return max(widths, default=FALLBACK_WIDTH)


def monitor_width():
    try:
        result = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        return widest_monitor(json.loads(result.stdout))
    except (OSError, subprocess.SubprocessError, ValueError):
        return FALLBACK_WIDTH


def cava_config(bars):
    return f"""[general]
bars = {bars}
framerate = {FRAMERATE}
sleep_timer = {SLEEP_SECONDS}

[output]
method = raw
raw_target = /dev/stdout
data_format = ascii
ascii_max_range = {MAX_LEVEL}
bar_delimiter = 59
frame_delimiter = 10
"""


def is_hyprlock(entry):
    """Tells whether a /proc entry is a hyprlock process of the user."""
    try:
        return (
            entry.stat().st_uid == os.getuid()
            and (entry / "comm").read_text().strip() == "hyprlock"
        )
    except OSError:
        return False


def find_hyprlock():
    """Returns the /proc entry of a hyprlock process of the user, or None."""
    # Tests point HYPRLOCK_VISUALIZER_PROC at a fake process table.
    proc = Path(os.environ.get("HYPRLOCK_VISUALIZER_PROC") or "/proc")
    for entry in proc.iterdir():
        if entry.name.isdigit() and is_hyprlock(entry):
            return entry
    return None


def runtime_dir():
    """Returns the private state directory, or None when it is unsafe."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.path.isdir(base) or os.path.islink(base):
        return None
    path = Path(base) / "hyprlock-visualizer"
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
    except OSError:
        return None
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.getuid():
        return None
    path.chmod(0o700)
    return path


def start_time(pid="self"):
    """Returns the start time of a process, field 22 of /proc/<pid>/stat.

    visualizer.sh compares it with the pid file, so a reused pid does not
    pass for a live daemon.
    """
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    # The command name in parentheses may hold spaces: split after it.
    return fields.rsplit(")", 1)[1].split()[19]


def write_atomic(path, text):
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Daemon:
    def __init__(self, state_dir):
        self.state_dir = state_dir
        self.frame_path = state_dir / "frame"
        self.pid_path = state_dir / "pid"
        self.wake_path = state_dir / "wake"
        self.hyprlock = None
        self.cava = None
        self.last_frame = None

    def write_frame(self, markup):
        if markup != self.last_frame:
            write_atomic(self.frame_path, markup + "\n")
            # Only when a silence ends: with bars on screen the label does not
            # wait. The frame is written first, so a woken label finds it.
            if markup and not self.last_frame:
                self.wake_label()
            self.last_frame = markup

    def create_wake_pipe(self):
        """Without the pipe the label still works, it just never waits."""
        try:
            if not stat.S_ISFIFO(self.wake_path.lstat().st_mode):
                self.wake_path.unlink()
        except FileNotFoundError:
            pass
        try:
            os.mkfifo(self.wake_path, 0o600)
        except FileExistsError:
            pass
        except OSError as error:
            print(f"hyprlock-visualizer: no wake pipe: {error}", file=sys.stderr)

    def wake_label(self):
        """Ends the wait of a label, if one is waiting. Nothing stays in the
        pipe otherwise: opening it fails while nobody holds it open."""
        try:
            fd = os.open(self.wake_path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            return
        try:
            os.write(fd, b"\n")
        except OSError:
            pass
        finally:
            os.close(fd)

    def hyprlock_running(self):
        """Looks at the known hyprlock first: the whole process table is only
        searched at the start and once that process is gone."""
        if self.hyprlock is None or not is_hyprlock(self.hyprlock):
            self.hyprlock = find_hyprlock()
        return self.hyprlock is not None

    def cleanup(self, *_args):
        if self.cava and self.cava.poll() is None:
            self.cava.terminate()
            try:
                self.cava.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.cava.kill()
        for path in (self.frame_path, self.pid_path, self.wake_path):
            path.unlink(missing_ok=True)
        sys.exit(0)

    def idle(self):
        """Without cava, keeps the pid alive so the label does not respawn us."""
        while self.hyprlock_running():
            time.sleep(CHECK_INTERVAL_SECONDS)

    def start_cava(self):
        """Returns the running cava, or None when it is missing or fails to
        start. The caller then idles: exiting would remove the pid file and
        the label would start a new daemon, failing the same way, every
        frame."""
        cava = shutil.which("cava")
        if cava is None:
            return None
        config = self.state_dir / "cava.conf"
        try:
            write_atomic(config, cava_config(bar_count(monitor_width())))
            return subprocess.Popen(
                [cava, "-p", str(config)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            print(f"hyprlock-visualizer: cannot start cava: {error}", file=sys.stderr)
            return None

    def run(self):
        signal.signal(signal.SIGTERM, self.cleanup)
        signal.signal(signal.SIGINT, self.cleanup)
        self.create_wake_pipe()
        write_atomic(self.pid_path, f"{os.getpid()}\n{start_time()}\n")
        self.write_frame("")

        self.cava = self.start_cava()
        if self.cava is None:
            self.idle()
            self.cleanup()

        selector = selectors.DefaultSelector()
        selector.register(self.cava.stdout, selectors.EVENT_READ)
        buffer = b""
        next_check = time.monotonic() + CHECK_INTERVAL_SECONDS
        while True:
            if selector.select(timeout=CHECK_INTERVAL_SECONDS):
                chunk = os.read(self.cava.stdout.fileno(), 65536)
                if not chunk:
                    # cava failed (no audio backend, say): stay alive without
                    # bars rather than let the label respawn us every frame.
                    self.write_frame("")
                    self.idle()
                    break
                buffer += chunk
                *lines, buffer = buffer.split(b"\n")
                # Only the newest complete frame matters.
                if lines:
                    levels = parse_frame(lines[-1].decode("ascii", "replace"))
                    if levels is not None:
                        self.write_frame(render(levels))
            if time.monotonic() >= next_check:
                if not self.hyprlock_running():
                    break
                next_check = time.monotonic() + CHECK_INTERVAL_SECONDS
        self.cleanup()


def close_inherited_fds():
    """Closes every descriptor past stderr.

    hyprlock runs label commands with the write ends of its output pipes left
    open past stderr. A daemon that kept them would hold the pipes open, so
    hyprlock would wait forever for the first label command to finish and
    never refresh its labels again.
    """
    os.closerange(3, os.sysconf("SC_OPEN_MAX"))


def main():
    close_inherited_fds()
    state_dir = runtime_dir()
    if state_dir is None:
        return 1
    # Held for the daemon's lifetime, so no context manager.
    lock = open(state_dir / "lock", "w")  # noqa: SIM115
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    Daemon(state_dir).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
