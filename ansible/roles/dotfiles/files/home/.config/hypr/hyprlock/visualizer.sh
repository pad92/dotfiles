#!/bin/sh
# Prints the current frame of the audio visualizer for its hyprlock label, and
# starts visualizer.py when it is not running. No other process is started on
# the hot path: the label sources this script up to 20 times a second.
#
# hyprlock redraws every monitor each time a label command ends, even when its
# output is the same. In silence the script therefore waits for a sound, for at
# most SILENCE_WAIT seconds: hyprlock runs all label commands on one thread, so
# a longer wait would hold back the other labels.

[ -n "${XDG_RUNTIME_DIR:-}" ] || exit 0
state_dir="$XDG_RUNTIME_DIR/hyprlock-visualizer"
# Not derived from $0, which is the shell when the label sources this script.
daemon=${HYPRLOCK_VISUALIZER_DAEMON:-"$HOME/.config/hypr/hyprlock/visualizer.py"}
SILENCE_WAIT=0.25

# The daemon is alive when its pid file names a process that started at the
# recorded time: the pid alone may since belong to another process.
alive() {
    pid='' start='' stat=''
    [ -r "$state_dir/pid" ] || return 1
    { IFS= read -r pid; IFS= read -r start; } < "$state_dir/pid"
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    case "$start" in ''|*[!0-9]*) return 1 ;; esac
    { IFS= read -r stat < "/proc/$pid/stat"; } 2> /dev/null || return 1
    # Field 22 is the start time. The command name before it, in parentheses,
    # may hold spaces, so split after its closing parenthesis.
    set -f
    # shellcheck disable=SC2086 # the fields are split on purpose
    set -- ${stat##*) }
    [ $# -ge 20 ] || return 1
    shift 19
    [ "$1" = "$start" ]
}

if ! alive; then
    # Started in the background rather than with setsid -f, which busybox
    # does not know.
    setsid "$daemon" < /dev/null > /dev/null 2>&1 &
    exit 0
fi

# True when the frame is empty: a frame with bars starts with a <span> tag.
silent() {
    first=''
    { IFS= read -r first < "$state_dir/frame"; } 2> /dev/null
    [ -z "$first" ]
}

if silent && [ -p "$state_dir/wake" ]; then
    # Opened for reading and writing, which never blocks, and before the second
    # check: the daemon writes the frame first, then to this pipe.
    exec 3<> "$state_dir/wake"
    if silent; then
        # A shell without read -t (dash) fails at once and does not wait.
        # shellcheck disable=SC3045
        IFS= read -r -t "$SILENCE_WAIT" _ <&3 2> /dev/null
    fi
    exec 3>&-
fi

# The frame holds several lines, one per row of the bars. Every line is read,
# including a last one without a trailing newline.
[ -r "$state_dir/frame" ] || exit 0
while IFS= read -r line || [ -n "$line" ]; do
    printf '%s\n' "$line"
done < "$state_dir/frame"
