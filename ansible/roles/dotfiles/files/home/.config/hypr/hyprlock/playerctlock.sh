#!/usr/bin/env bash

set -u

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit 1
readonly SCRIPT_DIR
readonly EMPTY_FILE="$SCRIPT_DIR/empty.png"
readonly MAX_ART_BYTES=$((10 * 1024 * 1024))
readonly MAX_METADATA_CHARS=120
readonly CACHE_MAX_AGE_MINUTES=60
readonly CACHE_RETENTION_MINUTES=1440
readonly FAILURE_RETRY_MINUTES=5
readonly MAX_CACHE_FILES=100
readonly MAX_CACHE_ARTIFACTS=300
# The hyprlock labels update together: the first one queries playerctl, the
# others read its snapshot while it is fresh.
readonly SNAPSHOT_MAX_AGE_SECONDS=2
readonly SNAPSHOT_SEPARATOR=$'\x1f'
readonly -a METADATA_KEYS=(
    playerName status xesam:title xesam:artist xesam:album xesam:url mpris:artUrl mpris:length
)
declare -A METADATA=()

usage()
{
    echo "Usage: $0 --title | --arturl | --artist | --length | --status | --album | --source"
}

# Fills METADATA from one playerctl call, or from the snapshot of a label that
# ran less than SNAPSHOT_MAX_AGE_SECONDS ago. Call it outside $(...), so the
# values reach the functions below.
load_metadata()
{
    local snapshot="" output="" format="" key now mtime fresh=0

    if prepare_art_dir; then
        snapshot="$ART_DIR/metadata"
        if [[ -f $snapshot && ! -L $snapshot ]]; then
            printf -v now '%(%s)T' -1
            mtime=$(stat -c %Y -- "$snapshot" 2>/dev/null) || mtime=0
            (( now - mtime >= 0 && now - mtime <= SNAPSHOT_MAX_AGE_SECONDS )) && fresh=1
        fi
    fi

    if (( fresh )); then
        IFS= read -r -d '' output < "$snapshot" || true
    else
        for key in "${METADATA_KEYS[@]}"; do
            format+="{{ $key }}$SNAPSHOT_SEPARATOR"
        done
        output=$(timeout 2s playerctl metadata --format "${format}end" 2>/dev/null) || output=""
        if [[ -n $snapshot ]] && printf '%s' "$output" > "$snapshot.$$"; then
            mv -f -- "$snapshot.$$" "$snapshot" || rm -f -- "$snapshot.$$"
        fi
    fi

    # Without a player, or with a truncated snapshot, every field stays empty.
    [[ $output == *"${SNAPSHOT_SEPARATOR}end" ]] || return 0
    for key in "${METADATA_KEYS[@]}"; do
        METADATA[$key]=${output%%"$SNAPSHOT_SEPARATOR"*}
        output=${output#*"$SNAPSHOT_SEPARATOR"}
    done
}

get_metadata()
{
    printf '%s\n' "${METADATA[$1]-}"
}

get_status()
{
    get_metadata status
}

escape_metadata()
{
    local value=$1

    value=${value//$'\r'/ }
    value=${value//$'\n'/ }
    value=${value//$'\t'/ }
    if (( ${#value} > MAX_METADATA_CHARS )); then
        value="${value:0:MAX_METADATA_CHARS}…"
    fi
    value=${value//&/\&amp;}
    value=${value//</\&lt;}
    value=${value//>/\&gt;}
    printf '%s\n' "$value"
}

get_web_source_info()
{
    local media_url authority host port label
    local -a host_labels

    media_url=${1,,}
    case "$media_url" in
        http://*|https://*) ;;
        *) return 1 ;;
    esac

    authority=${media_url#*://}
    authority=${authority%%[/?#]*}
    authority=${authority##*@}
    case "$authority" in
        \[*\]*) return 1 ;;
        *:*)
            host=${authority%%:*}
            port=${authority#*:}
            [[ $port =~ ^[0-9]{1,5}$ ]] || return 1
            (( 10#$port >= 1 && 10#$port <= 65535 )) || return 1
            ;;
        *) host=$authority ;;
    esac
    host=${host%.}
    [[ $host != *. ]] || return 1
    host=${host#www.}

    (( ${#host} <= 253 )) || return 1
    IFS=. read -r -a host_labels <<< "$host"
    (( ${#host_labels[@]} > 0 )) || return 1
    for label in "${host_labels[@]}"; do
        (( ${#label} <= 63 )) || return 1
        [[ $label =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || return 1
    done

    case "$host" in
        deezer.com|*.deezer.com) printf 'Deezer \uE077 \n' ;;
        music.youtube.com) echo "YouTube Music  " ;;
        youtube.com|*.youtube.com|youtu.be) echo "YouTube  " ;;
        soundcloud.com|*.soundcloud.com) echo "SoundCloud  " ;;
        twitch.tv|*.twitch.tv) echo "Twitch  " ;;
        netflix.com|*.netflix.com) echo "Netflix 󰝆 " ;;
        primevideo.com|*.primevideo.com) echo "Prime Video  " ;;
        disneyplus.com|*.disneyplus.com) echo "Disney+ 󰿎 " ;;
        music.apple.com) echo "Apple Music  " ;;
        bandcamp.com|*.bandcamp.com) echo "Bandcamp  " ;;
        tidal.com|*.tidal.com) echo "Tidal  " ;;
        vimeo.com|*.vimeo.com) echo "Vimeo  " ;;
        *) printf '%s  \n' "$(escape_metadata "$host")" ;;
    esac
}

get_source_info()
{
    local player_name media_url

    player_name=$(get_metadata "playerName")
    case "${player_name,,}" in
        *firefox*)
            media_url=$(get_metadata "xesam:url")
            get_web_source_info "$media_url" || echo "Firefox  "
            ;;
        *chromium*|*chrome*)
            media_url=$(get_metadata "xesam:url")
            get_web_source_info "$media_url" || echo "Chrome  "
            ;;
        *) echo "" ;;
    esac
}

# Sets ART_DIR to a private directory of the user; -O compares the owner with
# the effective user without starting stat.
prepare_art_dir()
{
    if [[ -n ${XDG_RUNTIME_DIR:-} && -d $XDG_RUNTIME_DIR && ! -L $XDG_RUNTIME_DIR \
        && -w $XDG_RUNTIME_DIR && -O $XDG_RUNTIME_DIR ]]; then
        ART_DIR="$XDG_RUNTIME_DIR/hyprlock-mpris"
    else
        ART_DIR="${TMPDIR:-/tmp}/hyprlock-mpris-$EUID"
    fi

    [[ ! -L $ART_DIR ]] || return 1
    umask 077
    if [[ ! -e $ART_DIR ]]; then
        mkdir -m 700 -- "$ART_DIR" || return 1
    fi
    [[ -d $ART_DIR && ! -L $ART_DIR && -O $ART_DIR ]] || return 1
    # On each call, cache hit or not: an older or hand-made directory may be
    # readable by others.
    chmod 700 -- "$ART_DIR"
}

# Removes old and excess cache files. Only a conversion or a failure adds one,
# so it runs on that path, not on each label update. It runs before the cache
# lock is taken: it may delete the lock file of an old entry.
prune_art_dir()
{
    local cache_file
    local -a excess_cache_files

    find "$ART_DIR" -maxdepth 1 -type f -name 'mpris_artUrl_*' \
        -mmin "+$CACHE_RETENTION_MINUTES" -delete 2>/dev/null || true

    mapfile -t excess_cache_files < <(
        find "$ART_DIR" -maxdepth 1 -type f -name 'mpris_artUrl_*.png' \
            -printf '%T@ %f\n' 2>/dev/null | sort -nr | awk -v keep="$MAX_CACHE_FILES" 'NR > keep { print $2 }'
    )
    for cache_file in "${excess_cache_files[@]}"; do
        rm -f -- "$ART_DIR/$cache_file" "$ART_DIR/$cache_file.lock" \
            "$ART_DIR/$cache_file.failed" "$ART_DIR/$cache_file.source"
    done

    mapfile -t excess_cache_files < <(
        find "$ART_DIR" -maxdepth 1 -type f -name 'mpris_artUrl_*' \
            -printf '%T@ %f\n' 2>/dev/null | sort -nr \
            | awk -v keep="$MAX_CACHE_ARTIFACTS" 'NR > keep { print $2 }'
    )
    for cache_file in "${excess_cache_files[@]}"; do
        rm -f -- "$ART_DIR/$cache_file"
    done
}

# Creates WORK_DIR, removed on exit, for a download or a conversion.
start_work()
{
    prune_art_dir || return 1
    WORK_DIR=$(mktemp -d "$ART_DIR/mpris_artUrl.XXXXXXXXXX") || return 1
    trap 'rm -rf -- "$WORK_DIR"' EXIT
    trap 'exit 1' HUP INT TERM
}

lock_cache_file()
{
    local lock_file=$1

    command -v flock >/dev/null 2>&1 || return 1
    exec {CACHE_LOCK_FD}>"$lock_file" || return 1
    flock -w 2 "$CACHE_LOCK_FD"
}

file_url_path()
{
    local path=""

    # Most players give a plain path: without an escape, a query, a fragment
    # or a character urlsplit strips, bash reads it the way Python would,
    # without starting an interpreter on each label update. urlsplit strips
    # tab, CR and LF anywhere, but other control characters and spaces only
    # before the scheme, which the case below already excludes.
    case $1 in
        file://localhost/*) path=${1#file://localhost} ;;
        file:///*) path=${1#file://} ;;
    esac
    if [[ -n $path && $path != *[%?#$'\t\r\n']* ]]; then
        printf '%s' "$path"
        return
    fi
    python3 -c '
import re
import sys
from urllib.parse import unquote, urlsplit

url = urlsplit(sys.argv[1])
if url.scheme != "file" or url.netloc not in ("", "localhost") or not url.path.startswith("/"):
    raise ValueError("unsupported local artwork URL")
if re.search(r"%(?![0-9A-Fa-f]{2})", url.path):
    raise ValueError("malformed escape in local artwork URL")

path = unquote(url.path, errors="strict")
if chr(0) in path:
    raise ValueError("NUL byte in local artwork path")
print(path, end="")
' "$1"
}

fallback_artwork()
{
    local stale_file=${1:-}
    local failure_file=${2:-}

    [[ -z $failure_file ]] || touch -- "$failure_file"
    if [[ -n $stale_file && -s $stale_file ]]; then
        echo "$stale_file"
    else
        echo "$EMPTY_FILE"
    fi
}

get_artwork()
{
    local url source_path cache_key art_file mime converter file_size
    local source_stamp stamp_file cached_stamp
    local stale_art_file="" failure_file=""

    # hyprlock asks every 3 s: an empty URL or a valid cache entry answers
    # without cleaning the cache or creating a work directory.
    url=$(get_metadata "mpris:artUrl")
    [[ -n $url ]] || { echo "$EMPTY_FILE"; return; }
    prepare_art_dir || { echo "$EMPTY_FILE"; return; }

    case "$url" in
        file://localhost/*|file:///*)
            source_path=$(file_url_path "$url" 2>/dev/null) || { echo "$EMPTY_FILE"; return; }
            ;;
        https://*)
            cache_key=$(printf '%s' "$url" | sha256sum) || { echo "$EMPTY_FILE"; return; }
            art_file="$ART_DIR/mpris_artUrl_${cache_key%% *}.png"
            failure_file="$art_file.failed"
            [[ ! -s $art_file ]] || stale_art_file=$art_file
            if [[ -n $stale_art_file ]] \
                && find "$art_file" -mmin "-$CACHE_MAX_AGE_MINUTES" -print -quit 2>/dev/null | grep -q .; then
                echo "$art_file"
                return
            fi
            if [[ -e $failure_file ]] \
                && find "$failure_file" -mmin "-$FAILURE_RETRY_MINUTES" -print -quit 2>/dev/null | grep -q .; then
                fallback_artwork "$stale_art_file"
                return
            fi

            start_work || { fallback_artwork "$stale_art_file"; return; }
            if ! lock_cache_file "$art_file.lock"; then
                fallback_artwork "$stale_art_file"
                return
            fi
            if [[ -s $art_file ]] \
                && find "$art_file" -mmin "-$CACHE_MAX_AGE_MINUTES" -print -quit 2>/dev/null | grep -q .; then
                echo "$art_file"
                return
            fi
            if [[ -e $failure_file ]] \
                && find "$failure_file" -mmin "-$FAILURE_RETRY_MINUTES" -print -quit 2>/dev/null | grep -q .; then
                fallback_artwork "$stale_art_file"
                return
            fi

            source_path="$WORK_DIR/download"
            if ! curl -fsS --location \
                --proto '=https' --proto-redir '=https' \
                --connect-timeout 2 --max-time 5 --max-filesize "$MAX_ART_BYTES" \
                --output "$source_path" -- "$url"; then
                fallback_artwork "$stale_art_file" "$failure_file"
                return
            fi
            ;;
        *)
            echo "$EMPTY_FILE"
            return
            ;;
    esac

    if [[ $url == file://* ]]; then
        cache_key=$(printf '%s' "$url" | sha256sum) || { echo "$EMPTY_FILE"; return; }
        art_file="$ART_DIR/mpris_artUrl_${cache_key%% *}.png"
        stamp_file="$art_file.source"
        [[ ! -s $art_file ]] || stale_art_file=$art_file
        if [[ ! -f $source_path || ! -r $source_path ]]; then
            fallback_artwork "$stale_art_file"
            return
        fi

        source_stamp=$(stat -c '%y:%s' -- "$source_path" 2>/dev/null) \
            || { fallback_artwork "$stale_art_file"; return; }
        cached_stamp=$(cat -- "$stamp_file" 2>/dev/null || true)
        if [[ -n $stale_art_file && $cached_stamp == "$source_stamp" ]]; then
            echo "$art_file"
            return
        fi

        start_work || { fallback_artwork "$stale_art_file"; return; }
        if ! lock_cache_file "$art_file.lock"; then
            fallback_artwork "$stale_art_file"
            return
        fi
        if [[ ! -f $source_path || ! -r $source_path ]]; then
            fallback_artwork "$stale_art_file"
            return
        fi
        source_stamp=$(stat -c '%y:%s' -- "$source_path" 2>/dev/null) \
            || { fallback_artwork "$stale_art_file"; return; }
        cached_stamp=$(cat -- "$stamp_file" 2>/dev/null || true)
        if [[ -s $art_file && $cached_stamp == "$source_stamp" ]]; then
            echo "$art_file"
            return
        fi
    fi

    [[ -f $source_path && -r $source_path ]] \
        || { fallback_artwork "$stale_art_file" "$failure_file"; return; }
    file_size=$(stat -c %s -- "$source_path" 2>/dev/null) \
        || { fallback_artwork "$stale_art_file" "$failure_file"; return; }
    (( file_size > 0 && file_size <= MAX_ART_BYTES )) \
        || { fallback_artwork "$stale_art_file" "$failure_file"; return; }

    mime=$(file --brief --mime-type -- "$source_path" 2>/dev/null) \
        || { fallback_artwork "$stale_art_file" "$failure_file"; return; }
    case "$mime" in
        image/gif|image/jpeg|image/png|image/webp) ;;
        *) fallback_artwork "$stale_art_file" "$failure_file"; return ;;
    esac

    if command -v magick >/dev/null 2>&1; then
        converter=magick
    elif command -v convert >/dev/null 2>&1; then
        converter=convert
    else
        fallback_artwork "$stale_art_file" "$failure_file"
        return
    fi

    if MAGICK_TMPDIR="$WORK_DIR" timeout --kill-after=1s 5s "$converter" \
        -limit memory 64MiB -limit map 128MiB -limit disk 128MiB \
        -limit time 4 -limit thread 2 -limit width 16384 \
        -limit height 16384 -limit list-length 2 \
        "${source_path}[0]" -resize '150x150^' -gravity center \
        -crop 150x150+0+0 +repage "PNG:$WORK_DIR/art.png" 2>/dev/null \
        && [[ -s $WORK_DIR/art.png ]] \
        && mv -f -- "$WORK_DIR/art.png" "$art_file"; then
        [[ -z $failure_file ]] || rm -f -- "$failure_file"
        if [[ -n ${stamp_file:-} ]]; then
            printf '%s\n' "$source_stamp" > "$WORK_DIR/source_stamp"
            mv -f -- "$WORK_DIR/source_stamp" "$stamp_file"
        fi
        echo "$art_file"
    else
        fallback_artwork "$stale_art_file" "$failure_file"
    fi
}

if (( $# != 1 )); then
    usage
    exit 1
fi

load_metadata

case "$1" in
    --title)
        title=$(get_metadata "xesam:title")
        [[ -n $title ]] && escape_metadata "$title"
        ;;
    --arturl)
        get_artwork
        ;;
    --artist)
        artist=$(get_metadata "xesam:artist")
        [[ -n $artist ]] && printf ' %s\n' "$(escape_metadata "$artist")"
        ;;
    --length)
        length=$(get_metadata "mpris:length")
        if [[ $length =~ ^[0-9]+$ ]]; then
            awk -v duration="$length" 'BEGIN { printf " %.2f m\n", duration / 60000000 }'
        fi
        ;;
    --status)
        case "$(get_status)" in
            Playing) echo "" ;;
            Paused) echo "" ;;
            *) echo "" ;;
        esac
        ;;
    --album)
        album=$(get_metadata "xesam:album")
        if [[ -n $album ]]; then
            escape_metadata "$album"
        elif [[ -n $(get_status) ]]; then
            echo "No album"
        fi
        ;;
    --source)
        get_source_info
        ;;
    *)
        echo "Invalid option: $1" >&2
        usage >&2
        exit 1
        ;;
esac

exit 0
