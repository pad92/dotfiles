#!/usr/bin/env bash

# Tests for ~/.bin/cliphist-rofi.sh with fake cliphist, magick, rofi, pkill
# and wl-copy on the PATH. Nothing touches the real clipboard or history.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TEST_DIR=$(mktemp -d)
cleanup()
{
    [[ -f ${MOCK:-}/servers ]] && xargs -r kill <"$MOCK/servers" 2>/dev/null
    rm -rf -- "$TEST_DIR"
}
trap cleanup EXIT

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

MOCK=$TEST_DIR/mock
mkdir -p "$TEST_DIR/bin" "$MOCK/data"
export MOCK PATH="$TEST_DIR/bin:$PATH"

# cliphist: `list` prints $MOCK/history, `decode` prints $MOCK/data/<id>.
cat >"$TEST_DIR/bin/cliphist" <<'EOF'
#!/usr/bin/env bash
case $1 in
    list)
        [[ -n ${MOCK_LIST_FAIL:-} ]] && exit 1
        cat "$MOCK/history"
        ;;
    decode)
        IFS= read -r line
        id=${line%%$'\t'*}
        [[ -f $MOCK/data/$id ]] && cat "$MOCK/data/$id"
        ;;
esac
EOF
# magick: copies stdin to the output file and logs each call.
cat >"$TEST_DIR/bin/magick" <<'EOF'
#!/usr/bin/env bash
printf 'magick\n' >>"$MOCK/magick.log"
[[ -n ${MOCK_MAGICK_FAIL:-} ]] && { cat >/dev/null; exit 1; }
out=${!#}
cat >"${out#png:}"
EOF
# rofi: keeps its stdin and arguments, prints the chosen line.
cat >"$TEST_DIR/bin/rofi" <<'EOF'
#!/usr/bin/env bash
cat >"$MOCK/rofi.in"
printf '%s\n' "$*" >"$MOCK/rofi.args"
[[ -n ${MOCK_ROFI_CANCEL:-} ]] && exit 1
printf '%s\n' "$MOCK_ROFI_CHOICE"
EOF
# pgrep and pkill see one other rofi menu (the launcher) while
# $MOCK/other-rofi exists, and never a real rofi.
cat >"$TEST_DIR/bin/pkill" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$MOCK/pkill.args"
[[ $1 == -x ]] && rm -f -- "$MOCK/other-rofi"
exit 0
EOF
cat >"$TEST_DIR/bin/pgrep" <<'EOF'
#!/usr/bin/env bash
[[ $1 == -x && $2 == rofi && -e $MOCK/other-rofi ]]
EOF
# wl-copy: like the real one, leaves a background process serving the
# clipboard; it inherits every descriptor wl-copy was given.
cat >"$TEST_DIR/bin/wl-copy" <<'EOF'
#!/usr/bin/env bash
cat >"$MOCK/copied"
sleep 30 </dev/null >/dev/null 2>&1 &
printf '%s\n' "$!" >>"$MOCK/servers"
EOF
chmod +x "$TEST_DIR"/bin/*

export CLIPHIST_THUMB_DIR=$TEST_DIR/thumbs
export CLIPHIST_ROFI_THEME=$TEST_DIR/clipboard.rasi
export CLIPHIST_ROFI_LOCK=$TEST_DIR/lock
export TMPDIR=$TEST_DIR/tmp
mkdir -p "$TMPDIR"
# shellcheck source=../ansible/roles/dotfiles/files/home/.bin/cliphist-rofi.sh
source "$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/cliphist-rofi.sh"
set +e # each check below handles errors

IMG=$'12\t[[ binary data 35 KiB png 740x252 ]]'
TXT=$'11\thello world'
BIN=$'10\t[[ binary data 3 KiB ]]'
printf '%s\n' "$IMG" "$TXT" "$BIN" >"$MOCK/history"
printf 'PNGDATA' >"$MOCK/data/12"
printf 'hello world' >"$MOCK/data/11"

# Image rows are "line NUL icon US path"; print them as "line|icon".
rows_as_text()
{
    # tr, not sed: busybox sed (the Alpine CI image) has no \x00 escape.
    tr '\000\037' '|#' <"$1" | sed 's/|icon#/|/'
}

# --- Rows: thumbnail for images, no icon for the rest ------------------------
build_rows >"$TEST_DIR/rows" || fail "build_rows failed on a valid history"
thumb=$(thumb_path "$IMG")
[[ $thumb == "$CLIPHIST_THUMB_DIR"/12-*.png ]] || fail "unexpected thumbnail path: $thumb"
[[ $(<"$thumb") == PNGDATA ]] || fail "the thumbnail was not built from the decoded image"
expected="$IMG|$thumb
$TXT
$BIN"
[[ $(rows_as_text "$TEST_DIR/rows") == "$expected" ]] \
    || fail "unexpected rows: $(rows_as_text "$TEST_DIR/rows")"
[[ $(grep -c . "$MOCK/magick.log") == 1 ]] || fail "magick ran for a non-image entry"
printf 'PASS: cliphist-rofi rows and thumbnails\n'

# --- A cached thumbnail is reused ----------------------------------------------
build_rows >/dev/null || fail "second build_rows failed"
[[ $(grep -c . "$MOCK/magick.log") == 1 ]] || fail "the cached thumbnail was rebuilt"
printf 'PASS: cliphist-rofi thumbnail cache\n'

# --- An id reused after `cliphist wipe` does not show the old thumbnail -------
reused=$'12\t[[ binary data 80 KiB png 1920x1080 ]]'
[[ $(thumb_path "$reused") != "$thumb" ]] || fail "a reused id maps to the old thumbnail"
printf 'PASS: cliphist-rofi reused ids\n'

# --- Stale thumbnails go, unrelated files stay ---------------------------------
stale=$CLIPHIST_THUMB_DIR/9-123.png
leftover=$CLIPHIST_THUMB_DIR/.thumb.Ab12Cd
touch "$stale" "$leftover" "$CLIPHIST_THUMB_DIR/notes.png" "$CLIPHIST_THUMB_DIR/keep.txt"
MOCK_LIST_FAIL=1 build_rows >/dev/null && fail "build_rows ignored a cliphist list failure"
[[ -f $stale ]] || fail "a thumbnail was pruned after cliphist list failed"
build_rows >/dev/null
[[ ! -e $stale ]] || fail "the stale thumbnail was kept"
[[ ! -e $leftover ]] || fail "an interrupted run's .thumb file was kept"
[[ -f $thumb ]] || fail "the live thumbnail was pruned"
[[ -f $CLIPHIST_THUMB_DIR/notes.png && -f $CLIPHIST_THUMB_DIR/keep.txt ]] \
    || fail "a file the script did not name was pruned"
printf 'PASS: cliphist-rofi pruning\n'

# --- A failed thumbnail falls back to an icon and leaves no partial file -------
rm -f -- "$thumb"
MOCK_MAGICK_FAIL=1 build_rows >"$TEST_DIR/rows" || fail "build_rows failed on a bad image"
[[ $(rows_as_text "$TEST_DIR/rows" | head -n1) == "$IMG|image-x-generic" ]] \
    || fail "a failed thumbnail did not fall back to image-x-generic"
[[ -z $(find "$CLIPHIST_THUMB_DIR" -name '.thumb.*') ]] || fail "a partial thumbnail was left"
[[ ! -e $thumb ]] || fail "a failed thumbnail was kept"
printf 'PASS: cliphist-rofi thumbnail failure\n'

# --- main: the choice is decoded and copied ------------------------------------
rm -f -- "$MOCK/copied"
MOCK_ROFI_CHOICE=$TXT main || fail "main failed on a text choice"
[[ $(<"$MOCK/copied") == "hello world" ]] || fail "the chosen text was not copied"
grep -q -- '-dmenu' "$MOCK/rofi.args" || fail "rofi did not run in dmenu mode"
# Without -no-custom, a typed number would be decoded as an entry id.
grep -qw -- '-no-custom' "$MOCK/rofi.args" || fail "rofi accepts typed text as a choice"
grep -qF -- "-theme $CLIPHIST_ROFI_THEME" "$MOCK/rofi.args" || fail "rofi did not get the theme"
# The icon metadata must reach rofi intact, NUL byte included.
# Captured first: with pipefail, grep -q exiting early can SIGPIPE the writer
# and fail the pipeline although the row matched.
rofi_rows=$(rows_as_text "$MOCK/rofi.in")
grep -q "^12"$'\t'".*|/" <<<"$rofi_rows" || fail "rofi did not get the thumbnail rows"

rm -f -- "$MOCK/copied"
MOCK_ROFI_CHOICE=$IMG main || fail "main failed on an image choice"
[[ $(<"$MOCK/copied") == PNGDATA ]] || fail "the chosen image was not copied"
[[ -z $(ls -A "$TMPDIR") ]] || fail "temporary files were left: $(ls -A "$TMPDIR")"
# wl-copy's background server outlives the run; it must not keep the lock.
flock -n "$CLIPHIST_ROFI_LOCK" true || fail "the lock is still held after the copy"
printf 'PASS: cliphist-rofi copy\n'

# --- Nothing is copied on cancel, empty decode or toggle -----------------------
rm -f -- "$MOCK/copied" "$MOCK/rofi.in"
MOCK_ROFI_CANCEL=1 main || fail "closing the picker reported an error"
[[ ! -e $MOCK/copied ]] || fail "closing the picker changed the clipboard"

MOCK_ROFI_CHOICE=$BIN main && fail "an entry that decodes to nothing reported success"
[[ ! -e $MOCK/copied ]] || fail "an empty decode replaced the clipboard"

printf 'PASS: cliphist-rofi cancel and empty decode\n'

# --- A second press closes this picker only, and starts no second run ---------
rm -f -- "$MOCK/rofi.in" "$MOCK/pkill.args"
exec {held}>"$CLIPHIST_ROFI_LOCK"
flock -n "$held" || fail "the test could not take the lock"
main || fail "the toggle press reported an error"
exec {held}>&-
[[ ! -e $MOCK/rofi.in ]] || fail "a second press opened another picker"
mapfile -t pkill_args <"$MOCK/pkill.args"
[[ ${pkill_args[0]} == -f && ${pkill_args[1]} == -- ]] \
    || fail "pkill does not match the command line: ${pkill_args[*]}"
# The pattern must match the picker rofi as main runs it, and no other rofi.
[[ "rofi $(<"$MOCK/rofi.args")" =~ ${pkill_args[2]} ]] \
    || fail "the toggle pattern does not match the picker: ${pkill_args[2]}"
[[ "rofi -show drun" =~ ${pkill_args[2]} ]] && fail "the toggle pattern matches any rofi"
MOCK_ROFI_CANCEL=1 main || fail "a press after the lock was released failed"
[[ -e $MOCK/rofi.in ]] || fail "the picker did not open once the lock was free"
printf 'PASS: cliphist-rofi toggle\n'

# --- Another rofi menu open: it closes, then the picker opens ------------------
rm -f -- "$MOCK/rofi.in" "$MOCK/pkill.args"
touch "$MOCK/other-rofi"
MOCK_ROFI_CANCEL=1 main || fail "opening over another menu reported an error"
[[ ! -e $MOCK/other-rofi ]] || fail "the other rofi menu was not closed"
[[ $(<"$MOCK/pkill.args") == $'-x\nrofi' ]] || fail "the other menu was not closed by name: $(<"$MOCK/pkill.args")"
[[ -e $MOCK/rofi.in ]] || fail "the picker did not open after the other menu closed"
printf 'PASS: cliphist-rofi replaces another menu\n'
