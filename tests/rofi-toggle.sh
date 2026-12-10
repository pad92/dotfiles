#!/usr/bin/env bash

# Tests for ~/.bin/rofi-toggle.sh with fake pgrep and pkill on the PATH, so
# no real rofi is looked up or signalled.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT="$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/rofi-toggle.sh"
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

# --- Fake process table -------------------------------------------------------
# $RUNNING holds one process per line: "<name><TAB><command line>".
# pgrep -x NAME / -f REGEX match it; pkill removes the matching lines, unless
# FAKE_PKILL_IGNORED=1 (a process that does not exit), and logs its arguments.
# The command run by the script appends its arguments to $RAN.
mkdir -p "$TEST_DIR/bin"
cat >"$TEST_DIR/bin/pgrep" <<'EOF'
#!/usr/bin/env bash
case $1 in
    -x) awk -F '\t' -v n="$2" '$1 == n { found = 1 } END { exit !found }' "$RUNNING" ;;
    -f) cut -f2 "$RUNNING" | grep -Eq -- "$3" ;;
    *) exit 9 ;;
esac
EOF
cat >"$TEST_DIR/bin/pkill" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$PKILL_LOG"
[ "${FAKE_PKILL_IGNORED:-0}" = 1 ] && exit 0
case $1 in
    -x) awk -F '\t' -v n="$2" '$1 != n' "$RUNNING" >"$RUNNING.new" ;;
    -f) awk -F '\t' -v r="$3" '$2 !~ r' "$RUNNING" >"$RUNNING.new" ;;
esac
mv -f -- "$RUNNING.new" "$RUNNING"
EOF
cat >"$TEST_DIR/bin/menu" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$RAN"
exit "${FAKE_MENU_STATUS:-0}"
EOF
# The wait loop must not slow the test down.
cat >"$TEST_DIR/bin/sleep" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$TEST_DIR/bin/"*
export PATH="$TEST_DIR/bin:$PATH"
export RUNNING="$TEST_DIR/running" PKILL_LOG="$TEST_DIR/pkill.log" RAN="$TEST_DIR/ran"

LAUNCHER='^rofi -show drun '
reset_state()
{
    : >"$RUNNING"
    : >"$PKILL_LOG"
    : >"$RAN"
}

# --- Nothing open: the menu opens, nothing is signalled ------------------------
reset_state
"$SCRIPT" "$LAUNCHER" menu -show drun || fail "opening the menu failed"
[ "$(cat "$RAN")" = "-show drun" ] || fail "the menu did not run with its arguments: $(cat "$RAN")"
[ ! -s "$PKILL_LOG" ] || fail "something was signalled with no rofi open: $(cat "$PKILL_LOG")"

# --- The same menu open: it closes, no new menu opens --------------------------
reset_state
printf 'rofi\trofi -show drun -theme launcher.rasi\n' >"$RUNNING"
"$SCRIPT" "$LAUNCHER" menu -show drun || fail "closing the menu failed"
[ ! -s "$RAN" ] || fail "a second press opened the menu again"
[ "$(cat "$PKILL_LOG")" = "-f -- $LAUNCHER" ] || fail "the open menu was not closed by its pattern: $(cat "$PKILL_LOG")"

# --- Another rofi menu open: it closes first, then this menu opens -------------
reset_state
printf 'rofi\trofi -dmenu -i -no-custom -p Clipboard -show-icons\n' >"$RUNNING"
"$SCRIPT" "$LAUNCHER" menu -show drun || fail "replacing the other menu failed"
[ "$(cat "$PKILL_LOG")" = "-x rofi" ] || fail "the other menu was not closed: $(cat "$PKILL_LOG")"
[ "$(cat "$RAN")" = "-show drun" ] || fail "the menu did not open after the other one closed"

# --- Another rofi that does not exit: fail with 3, never run a second rofi -----
reset_state
printf 'rofi\trofi -dmenu -p Clipboard\n' >"$RUNNING"
set +e
FAKE_PKILL_IGNORED=1 "$SCRIPT" "$LAUNCHER" menu -show drun 2>"$TEST_DIR/stderr"
status=$?
set -e
[ "$status" -eq 3 ] || fail "a rofi that stays open exited with $status, expected 3"
[ ! -s "$RAN" ] || fail "the menu ran while another rofi held the lock"
grep -q 'still open' "$TEST_DIR/stderr" || fail "no message about the rofi that stayed open"

# --- The menu's own status is kept (rofi exits 1 when closed without a choice) --
reset_state
set +e
FAKE_MENU_STATUS=1 "$SCRIPT" "$LAUNCHER" menu
status=$?
set -e
[ "$status" -eq 1 ] || fail "the menu's exit status was not kept: $status"

# --- Missing arguments are a usage error --------------------------------------
set +e
"$SCRIPT" "$LAUNCHER" >/dev/null 2>&1
status=$?
set -e
[ "$status" -eq 2 ] || fail "a missing command exited with $status, expected 2"

printf 'rofi-toggle: all checks passed\n'
