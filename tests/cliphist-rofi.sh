#!/usr/bin/env bash

# Tests for ~/.bin/cliphist-rofi.sh with fake cliphist, magick, rofi, pkill
# and wl-copy on the PATH. Nothing touches the real clipboard or history.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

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
cat >"$TEST_DIR/bin/pkill" <<'EOF'
#!/usr/bin/env bash
exit "${MOCK_PKILL_STATUS:-1}"
EOF
cat >"$TEST_DIR/bin/wl-copy" <<'EOF'
#!/usr/bin/env bash
cat >"$MOCK/copied"
EOF
chmod +x "$TEST_DIR"/bin/*

export CLIPHIST_THUMB_DIR=$TEST_DIR/thumbs
export CLIPHIST_ROFI_THEME=$TEST_DIR/clipboard.rasi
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
    sed 's/\x00icon\x1f/|/' "$1"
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
touch "$stale" "$CLIPHIST_THUMB_DIR/notes.png" "$CLIPHIST_THUMB_DIR/keep.txt"
MOCK_LIST_FAIL=1 build_rows >/dev/null && fail "build_rows ignored a cliphist list failure"
[[ -f $stale ]] || fail "a thumbnail was pruned after cliphist list failed"
build_rows >/dev/null
[[ ! -e $stale ]] || fail "the stale thumbnail was kept"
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
grep -qF -- "-theme $CLIPHIST_ROFI_THEME" "$MOCK/rofi.args" || fail "rofi did not get the theme"
# The icon metadata must reach rofi intact, NUL byte included.
grep -qaP '^12\t.*\x00icon\x1f/' "$MOCK/rofi.in" || fail "rofi did not get the thumbnail rows"

rm -f -- "$MOCK/copied"
MOCK_ROFI_CHOICE=$IMG main || fail "main failed on an image choice"
[[ $(<"$MOCK/copied") == PNGDATA ]] || fail "the chosen image was not copied"
printf 'PASS: cliphist-rofi copy\n'

# --- Nothing is copied on cancel, empty decode or toggle -----------------------
rm -f -- "$MOCK/copied" "$MOCK/rofi.in"
MOCK_ROFI_CANCEL=1 main || fail "closing the picker reported an error"
[[ ! -e $MOCK/copied ]] || fail "closing the picker changed the clipboard"

MOCK_ROFI_CHOICE=$BIN main && fail "an entry that decodes to nothing reported success"
[[ ! -e $MOCK/copied ]] || fail "an empty decode replaced the clipboard"

rm -f -- "$MOCK/rofi.in"
MOCK_PKILL_STATUS=0 main || fail "the toggle press reported an error"
[[ ! -e $MOCK/rofi.in ]] || fail "a second press opened another picker"
printf 'PASS: cliphist-rofi cancel, empty decode and toggle\n'
