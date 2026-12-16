#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

mkdir -p "$TEST_DIR/bin"
cat > "$TEST_DIR/bin/awww" <<'EOF'
#!/bin/sh

[ "$1" = "query" ] || exit 1
cat <<'OUTPUT'
: eDP-1: 1920x1080, scale: 2, currently displaying: image: /tmp/one.jpg
: DP-1: 2560x1440, scale: 1, currently displaying: image: /tmp/two.jpg
: HDMI-A-1: 1280x720, scale: 1.5, currently displaying: image: /tmp/three.jpg
OUTPUT
EOF
chmod +x "$TEST_DIR/bin/awww"

export PATH="$TEST_DIR/bin:$PATH"
# shellcheck source=../ansible/roles/dotfiles/files/home/.bin/awww.sh
source "$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/awww.sh"

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

MONITORS=()
MONITOR_SIZES=()
get_monitors

[[ ${MONITORS[*]} == "eDP-1 DP-1 HDMI-A-1" ]] \
    || fail "monitor names were not parsed correctly"
[[ ${MONITOR_SIZES[*]} == "3840x2160 2560x1440 1920x1080" ]] \
    || fail "monitor scales were not applied to render dimensions"

printf 'PASS: awww monitor scale parsing\n'

# Values are read by validate_config in the sourced script.
# shellcheck disable=SC2034
WALLPAPER_SOURCE=local
# shellcheck disable=SC2034
LOCAL_WALLPAPER_DIRS=()
# shellcheck disable=SC2034
REMOTE_WALLPAPER_DIRS=()
# shellcheck disable=SC2034
AWWW_BLURRED_BACKGROUND=false
# shellcheck disable=SC2034
AWWW_METADATA_OVERLAY=false
if validate_config; then
    fail "an empty local wallpaper source passed validation"
fi

printf 'PASS: awww rejects invalid source configuration\n'

# shellcheck disable=SC2034
WALLPAPER_SOURCE=auto
# shellcheck disable=SC2034
LOCAL_WALLPAPER_DIRS=("$TEST_DIR")
# shellcheck disable=SC2034
REMOTE_WALLPAPER_DIRS=("$TEST_DIR/remote")
# shellcheck disable=SC2034
REMOTE_FS_TYPES=""
# shellcheck disable=SC2034
REMOTE_PROBE_TIMEOUT=3
# shellcheck disable=SC2034
REMOTE_SCAN_TIMEOUT=15
# shellcheck disable=SC2034
REMOTE_APPLY_TIMEOUT=10
if validate_config; then
    fail "an invalid remote source passed validation in auto mode"
fi

printf 'PASS: awww rejects invalid remote configuration in auto mode\n'

# The blurred background is computed on a reduced image: the render still has
# the dimensions of the monitor, even when the reduction does not give whole
# pixels (10 % of 1366x768) and when no reduction applies (a blur of 3).
if command -v magick >/dev/null 2>&1; then
    export XDG_CACHE_HOME="$TEST_DIR/cache"
    # Values are read by prepare_display_image in the sourced script.
    # shellcheck disable=SC2034
    {
        ACTIVE_WALLPAPER_SOURCE=local
        AWWW_BLURRED_BACKGROUND=true
        AWWW_METADATA_OVERLAY=false
        AWWW_METADATA_DATE_FORMAT=""
        AWWW_METADATA_FONT=""
        AWWW_METADATA_FONT_SIZE=0
        AWWW_METADATA_MARGIN=0
        AWWW_RENDER_CACHE_DIR="$TEST_DIR/cache/awww/rendered"
        AWWW_RENDER_CACHE_MAX_AGE_DAYS=30
        AWWW_RENDER_CACHE_MAX_BYTES=2147483648
        AWWW_RENDER_THREADS=1
        AWWW_RENDER_NICE=0
    }
    magick -size 640x480 gradient:red-blue "$TEST_DIR/photo.png"
    for AWWW_BACKGROUND_BLUR in 30 3; do
        prepare_display_image 1366x768 "$TEST_DIR/photo.png" \
            || fail "a blur of $AWWW_BACKGROUND_BLUR did not render"
        rendered=$(magick identify -format '%wx%h' "$DISPLAY_IMAGE")
        [[ $rendered == 1366x768 ]] \
            || fail "a blur of $AWWW_BACKGROUND_BLUR rendered at $rendered, not 1366x768"
    done
    printf 'PASS: awww renders the blurred background at the monitor size\n'
else
    printf 'SKIP: awww blurred render (magick is not installed)\n'
fi
