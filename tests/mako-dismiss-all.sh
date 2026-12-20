#!/usr/bin/env bash

# Tests for ~/.bin/mako-dismiss-all.sh with a fake makoctl on the PATH, so the
# running Mako is never touched.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT="$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/mako-dismiss-all.sh"
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

# --- Fake makoctl -------------------------------------------------------------
# It follows what Mako 1.11 did on a live session with sort=-time:
#   - $SHOWN holds one notification per line, "<id> <summary>", in display
#     order (newest first); `list -j` prints them in that order;
#   - each dismissed notification goes to the top of $HISTORY;
#   - `dismiss --all` dismisses in display order;
#   - `restore` moves the top of $HISTORY back to $SHOWN.
# Every call is logged to $CALLS. FAKE_LIST_FAILS=1 makes `list` fail, as when
# Mako is not running.
mkdir -p "$TEST_DIR/bin"
cat >"$TEST_DIR/bin/makoctl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CALLS"
dismiss()
{
    grep "^$1 " "$SHOWN" | cat - "$HISTORY" >"$HISTORY.new"
    mv -f -- "$HISTORY.new" "$HISTORY"
    grep -v "^$1 " "$SHOWN" >"$SHOWN.new" || true
    mv -f -- "$SHOWN.new" "$SHOWN"
}
case "$*" in
    "list -j")
        [ "${FAKE_LIST_FAILS:-0}" = 1 ] && exit 1
        jq -Rn '[inputs | capture("^(?<id>[0-9]+) (?<summary>.*)$") | .id |= tonumber]' <"$SHOWN"
        ;;
    "dismiss -n "*)
        grep -q "^$3 " "$SHOWN" || exit 1
        dismiss "$3"
        ;;
    "dismiss --all")
        for id in $(cut -d' ' -f1 "$SHOWN"); do dismiss "$id"; done
        ;;
    restore)
        [ -s "$HISTORY" ] || exit 1
        head -n1 "$HISTORY" | cat - "$SHOWN" >"$SHOWN.new"
        mv -f -- "$SHOWN.new" "$SHOWN"
        sed -i 1d "$HISTORY"
        ;;
    *) exit 9 ;;
esac
EOF
chmod +x "$TEST_DIR/bin/makoctl"
export PATH="$TEST_DIR/bin:$PATH"
export SHOWN="$TEST_DIR/shown" HISTORY="$TEST_DIR/history" CALLS="$TEST_DIR/calls"

reset_state()
{
    printf '%s\n' "$@" >"$SHOWN"
    sed -i '/^$/d' "$SHOWN"
    : >"$HISTORY"
    : >"$CALLS"
}

# --- The fake reproduces the live defect: --all then restore gives the oldest -
reset_state "3 newest" "2 middle" "1 oldest"
makoctl dismiss --all
makoctl restore
[ "$(cat "$SHOWN")" = "1 oldest" ] || fail "the fake makoctl no longer models Mako's history order"

# --- Every notification is dismissed, and a restore brings back the newest ----
reset_state "3 newest" "2 middle" "1 oldest"
"$SCRIPT" || fail "dismissing three notifications failed"
[ ! -s "$SHOWN" ] || fail "notifications are still shown: $(cat "$SHOWN")"
makoctl restore
[ "$(cat "$SHOWN")" = "3 newest" ] || fail "restore brought back '$(cat "$SHOWN")' instead of the newest"

# --- Ids are compared as numbers, not text (10 is newer than 9) ---------------
reset_state "10 newest" "9 older"
"$SCRIPT" || fail "dismissing ids 9 and 10 failed"
makoctl restore
[ "$(cat "$SHOWN")" = "10 newest" ] || fail "id 10 was not dismissed last: $(cat "$SHOWN")"

# --- No notification: nothing is dismissed ------------------------------------
reset_state
"$SCRIPT" || fail "an empty stack is not a failure"
[ "$(cat "$CALLS")" = "list -j" ] || fail "unexpected makoctl calls: $(cat "$CALLS")"

# --- Mako unreachable: fail without dismissing anything -----------------------
reset_state "1 only"
set +e
FAKE_LIST_FAILS=1 "$SCRIPT"
status=$?
set -e
[ "$status" -eq 1 ] || fail "an unreachable Mako exited with $status, expected 1"
[ "$(cat "$CALLS")" = "list -j" ] || fail "something was dismissed without a listing: $(cat "$CALLS")"

printf 'mako-dismiss-all: all checks passed\n'
