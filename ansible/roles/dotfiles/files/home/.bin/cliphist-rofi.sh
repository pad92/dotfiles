#!/usr/bin/env bash

# cliphist-rofi.sh - Pick a clipboard history entry, with image previews.
#
# Lists `cliphist list` in rofi. Image entries (`[[ binary data ... WxH ]]`)
# get a thumbnail as their icon, which the theme draws large beside the list
# for the selected entry, so a screenshot can be recognized before it is
# pasted. Other entries get no icon: the preview area stays empty for them.
# The chosen entry is decoded and copied back to the clipboard.
#
# Thumbnails are cached in $CLIPHIST_THUMB_DIR, named after the cliphist id
# and a checksum of the preview line: `cliphist wipe` restarts the ids at 1,
# so the id alone could show an older image. Thumbnails of entries that left
# the history are removed, but only after a successful `cliphist list`.
#
# One run at a time holds a lock: a second press closes the open picker, or
# does nothing while the first run is still building thumbnails. Another open
# rofi menu (launcher, keybinding list) is closed first (rofi-toggle.sh).
#
# Usage: cliphist-rofi.sh

set -uo pipefail

THUMB_DIR=${CLIPHIST_THUMB_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/cliphist/thumbs}
THUMB_SIZE=${CLIPHIST_THUMB_SIZE:-256}
ROFI_THEME=${CLIPHIST_ROFI_THEME:-$HOME/.config/rofi/clipboard.rasi}
LOCK_FILE=${CLIPHIST_ROFI_LOCK:-${XDG_RUNTIME_DIR:-/tmp}/cliphist-rofi.lock}

# The picker's own rofi options; PICKER_PATTERN matches its command line so
# the toggle closes this picker and no other rofi window. -no-custom: typed
# text that matches no row is not returned, since `cliphist decode` would
# read a typed number as an entry id.
ROFI_ARGS=(-dmenu -i -no-custom -p Clipboard)
PICKER_PATTERN="^rofi ${ROFI_ARGS[*]} "
# Starts the picker's rofi after closing another open rofi menu (launcher,
# keybinding list): rofi runs one instance at a time.
ROFI_TOGGLE=${CLIPHIST_ROFI_TOGGLE:-$(dirname -- "${BASH_SOURCE[0]}")/rofi-toggle.sh}

# Descriptor of the held lock, closed for wl-copy (see copy_selection).
LOCK_FD=
# Temporary files removed on exit, including on a signal.
TMP_FILES=()

# Icon from the icon theme for an image whose thumbnail could not be built.
IMAGE_ICON=image-x-generic

# An image entry ends with its dimensions; other binary data has none.
is_image_preview()
{
    [[ $1 =~ ^\[\[\ binary\ data\ .*\ [0-9]+x[0-9]+\ \]\]$ ]]
}

# Thumbnail path of one `id<TAB>preview` line.
thumb_path()
{
    local line=$1 id sum
    id=${line%%$'\t'*}
    sum=$(printf '%s' "$line" | cksum)
    printf '%s/%s-%s.png\n' "$THUMB_DIR" "$id" "${sum%% *}"
}

# Build the thumbnail of one line if it is missing. The file is written under
# a temporary name and renamed, so an interrupted run never leaves a partial
# PNG that later runs would trust.
ensure_thumb()
{
    local line=$1 thumb=$2 tmp
    [[ -s $thumb ]] && return 0
    tmp=$(mktemp "$THUMB_DIR/.thumb.XXXXXX") || return 1
    # [0]: the first frame only, for an animated GIF or WebP.
    if printf '%s\n' "$line" | cliphist decode \
        | magick '-[0]' -thumbnail "${THUMB_SIZE}x${THUMB_SIZE}>" "png:$tmp" 2>/dev/null \
        && [[ -s $tmp ]]; then
        mv -f -- "$tmp" "$thumb"
    else
        rm -f -- "$tmp"
        return 1
    fi
}

# Remove the thumbnails whose name is not in the given list of kept paths.
# Only files this script names are considered: <id>-<checksum>.png, and the
# .thumb.* files an interrupted run left (the lock rules out a live owner).
prune_thumbs()
{
    local -n kept_ref=$1
    local file
    declare -A keep=()
    for file in "${kept_ref[@]}"; do
        keep[$file]=1
    done
    for file in "$THUMB_DIR"/*.png; do
        [[ -f $file ]] || continue
        [[ ${file##*/} =~ ^[0-9]+-[0-9]+\.png$ ]] || continue
        [[ -n ${keep[$file]:-} ]] || rm -f -- "$file"
    done
    for file in "$THUMB_DIR"/.thumb.*; do
        [[ -f $file ]] && rm -f -- "$file"
    done
    return 0
}

# Write the rofi dmenu rows: each history line, followed by its icon for an
# image.
build_rows()
{
    local history line preview thumb icon
    local -a kept=()

    mkdir -p -- "$THUMB_DIR" || return 1
    history=$(cliphist list) || return 1

    while IFS= read -r line; do
        [[ -n $line ]] || continue
        preview=${line#*$'\t'}
        if ! is_image_preview "$preview"; then
            printf '%s\n' "$line"
            continue
        fi
        thumb=$(thumb_path "$line")
        kept+=("$thumb")
        icon=$IMAGE_ICON
        ensure_thumb "$line" "$thumb" && icon=$thumb
        printf '%s\0icon\x1f%s\n' "$line" "$icon"
    done <<<"$history"

    prune_thumbs kept
}

remove_tmp_files()
{
    ((${#TMP_FILES[@]})) && rm -f -- "${TMP_FILES[@]}"
    TMP_FILES=()
}

# Decode the chosen line and copy it. The temporary file keeps wl-copy from
# replacing the clipboard with nothing when the decode fails. wl-copy stays
# in the background to serve the clipboard: it must not inherit the lock,
# or every later press would find the lock held.
copy_selection()
{
    local selection=$1 tmp status=1
    [[ -n $selection ]] || return 1
    tmp=$(mktemp) || return 1
    TMP_FILES+=("$tmp")
    if printf '%s\n' "$selection" | cliphist decode >"$tmp" && [[ -s $tmp ]]; then
        if [[ -n $LOCK_FD ]]; then
            wl-copy <"$tmp" {LOCK_FD}>&-
        else
            wl-copy <"$tmp"
        fi
        status=$?
    fi
    return "$status"
}

pick()
{
    local rows selection

    # The rows go through a file: they hold NUL bytes, which a shell
    # variable cannot keep.
    rows=$(mktemp) || return 1
    TMP_FILES+=("$rows")
    build_rows >"$rows" || return 1
    # rofi exits non-zero when the picker is closed without a choice.
    if selection=$("$ROFI_TOGGLE" "$PICKER_PATTERN" rofi "${ROFI_ARGS[@]}" -show-icons \
        -display-columns 2 -display-column-separator '\t' \
        -theme "$ROFI_THEME" <"$rows"); then
        copy_selection "$selection"
        return
    fi
    return 0
}

main()
{
    local status

    exec {LOCK_FD}>"$LOCK_FILE" || return 1
    if ! flock -n "$LOCK_FD"; then
        # Another run holds the lock: this press closes its picker.
        exec {LOCK_FD}>&-
        LOCK_FD=
        pkill -f -- "$PICKER_PATTERN"
        return 0
    fi

    pick
    status=$?
    remove_tmp_files
    exec {LOCK_FD}>&-
    LOCK_FD=
    return "$status"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    trap remove_tmp_files EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    main "$@"
fi
