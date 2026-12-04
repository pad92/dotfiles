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
# Usage: cliphist-rofi.sh   (a second press closes the open picker)

set -uo pipefail

THUMB_DIR=${CLIPHIST_THUMB_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/cliphist/thumbs}
THUMB_SIZE=${CLIPHIST_THUMB_SIZE:-256}
ROFI_THEME=${CLIPHIST_ROFI_THEME:-$HOME/.config/rofi/clipboard.rasi}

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
# Only files this script names (<id>-<checksum>.png) are considered.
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

# Decode the chosen line and copy it. The temporary file keeps wl-copy from
# replacing the clipboard with nothing when the decode fails.
copy_selection()
{
    local selection=$1 tmp status=1
    [[ -n $selection ]] || return 1
    tmp=$(mktemp) || return 1
    if printf '%s\n' "$selection" | cliphist decode >"$tmp" && [[ -s $tmp ]]; then
        wl-copy <"$tmp"
        status=$?
    fi
    rm -f -- "$tmp"
    return "$status"
}

main()
{
    local rows selection status

    # The bind toggles: a second press closes the open picker.
    if pkill -x rofi; then
        return 0
    fi

    # The rows go through a file: they hold NUL bytes, which a shell
    # variable cannot keep.
    rows=$(mktemp) || return 1
    if ! build_rows >"$rows"; then
        rm -f -- "$rows"
        return 1
    fi
    # rofi exits non-zero when the picker is closed without a choice.
    if selection=$(rofi -dmenu -i -p Clipboard -show-icons \
        -display-columns 2 -display-column-separator '\t' \
        -theme "$ROFI_THEME" <"$rows"); then
        copy_selection "$selection"
        status=$?
    else
        status=0
    fi
    rm -f -- "$rows"
    return "$status"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
