#!/usr/bin/env bash
#
# hypr-screenshot.sh - Render the desktop showcase used in the README.
#
# A throwaway Hyprland instance loads the Hyprland config of this repository on
# a virtual headless output of fixed size and opens Waybar, an editor and a
# terminal. That desktop is saved as a still WebP. Every step is also captured
# frame by frame into an animated WebP: the demo starts on the empty desktop,
# opens the windows one by one, moves the terminal across and back, then
# the rofi launcher opens and searches for an application, the keybinding
# list (SUPER + F1) and the clipboard history (SUPER + SHIFT + V) open, Mako
# shows a notification, the logout menu (wlogout) opens, and Hyprlock locks
# the screen. Each menu is also saved as a still (menu-<name>.webp). Every
# file is written atomically, so a failed run never leaves a broken image
# behind.
#
# Nothing personal ends up in the pictures:
#   - clients run in user, mount, UTS and PID namespaces as user "demo" on
#     host "dotfiles", with an empty environment, a throwaway /home/demo built
#     from the configs of this repository, and the repository mounted
#     read-only at ~/.dotfiles; the real /home is hidden and only their own
#     processes are visible;
#   - they get a private D-Bus session bus and runtime directory, so the
#     notification and the launcher never reach the daemons of the session;
#   - the clipboard history is a throwaway cliphist database filled with
#     fixed entries and the desktop still, never the clipboard of the session;
#   - Hyprland starts with an empty environment too (it only keeps the host
#     Wayland socket to open its nested window) and skips its
#     `hyprland.start` hooks, so no gsettings, polkit agent, clipboard watcher
#     or `uwsm app` unit is started;
#   - Waybar shows fixed CPU, memory, volume and Bluetooth values and leaves
#     out the VPN, LACT and headset modules; an unknown module stops the run;
#   - Fastfetch modules that would describe the real machine print fixed
#     made-up values instead: a 1997 PC for the model, CPU, GPU, memory
#     and disk, small fixed figures for the busiest processes, and plausible
#     kernel, package, uptime and load figures; a module the script does not
#     know stops the run;
#   - animations are disabled, the pointer is hidden, the built-in
#     wallpaper is pinned and dwindle always splits to the right, so two
#     runs give the same frames.
# Hyprland opens its nested output as a window on the host until the headless
# output replaces it; that is expected.
#
# Neovim reads its plugins from ~/.local/share/nvim, mounted read-only. A
# missing optional tool skips its part of the demo.
#
# Usage:
#   hypr-screenshot.sh [output.webp]
#
# Environment:
#   OUT              still image (default: $DOTFILES_REPOSITORY/dist/hyprland.webp)
#   DEMO_OUT         animated demo (default: OUT with a -demo suffix; empty: none)
#   DEMO_WIDTH       width of the animated demo in pixels (default: 1280)
#   DEMO_QUERY       text typed in the rofi launcher, a-z and 0-9 (default: fire)
#   MENUS_DIR        directory of the menu stills (default: the directory of
#                    OUT; empty: none). They come from the demo frames, so an
#                    empty DEMO_OUT skips them too.
#   RES              output resolution WIDTHxHEIGHT (default: 1920x1080)
#   WEBP_QUALITY     WebP quality 0-100 (default: 80)
#   EDITOR_FILE      file opened in Neovim, relative to the repository
#                    (default: README.md)
#   SETTLE           seconds to wait after the windows map (default: 2)

set -euo pipefail

STARTUP_TIMEOUT=15 # seconds to wait for the instance, windows and layers
POLL_INTERVAL=0.25
# Nothing reports when a client has redrawn after a key press or when Hyprlock
# has drawn its widgets, so these steps wait a fixed time.
REDRAW_DELAY=0.3
LOCK_DELAY=2.5
# Unix socket paths are limited to 107 bytes.
SOCKET_PATH_MAX=107

# Identity shown in the pictures.
DEMO_USER=demo
DEMO_HOST=dotfiles
DEMO_HOME=/home/$DEMO_USER
SANDBOX_PATH=/usr/local/sbin:/usr/local/bin:/usr/bin:/bin

# Seconds a new or moved window gets to draw before its frame is captured.
WINDOW_DELAY=1

# Frame display times in the demo, in hundredths of a second.
DELAY_EMPTY=100
DELAY_WINDOW_OPEN=100
DELAY_DESKTOP=250
DELAY_MOVE=120
DELAY_LAUNCHER_OPEN=50
DELAY_KEYSTROKE=25
DELAY_SEARCH_RESULT=150
DELAY_NOTIFICATION=250
DELAY_KEYBINDS=200
DELAY_CLIPBOARD=200
DELAY_LOGOUT_MENU=200
DELAY_LOCK=250

REPO="${DOTFILES_REPOSITORY:-${HOME}/.dotfiles}"
OUT="${1:-${OUT:-$REPO/dist/hyprland.webp}}"
DEMO_OUT="${DEMO_OUT-${OUT%.*}-demo.webp}"
DEMO_WIDTH="${DEMO_WIDTH:-1280}"
DEMO_QUERY="${DEMO_QUERY:-fire}"
MENUS_DIR="${MENUS_DIR-$(dirname -- "$OUT")}"
RES="${RES:-1920x1080}"
WEBP_QUALITY="${WEBP_QUALITY:-80}"
EDITOR_FILE="${EDITOR_FILE:-README.md}"
SETTLE="${SETTLE:-2}"
DOTFILES_HOME="$REPO/ansible/roles/dotfiles/files/home"
DOTFILES_TEMPLATES="$REPO/ansible/roles/dotfiles/templates/home"
DOTFILES_DEFAULTS="$REPO/ansible/roles/dotfiles/defaults/main.yml"
HYPR_CONFIG_DIR="$DOTFILES_HOME/.config/hypr"
# Layer namespace of wlogout, also blurred by conf/windowrules.lua.
LOGOUT_NAMESPACE=logout_dialog
TERM_EMU=alacritty

HYPR_PID=""
SIG=""
WORK_DIR=""
DBUS_PID=""
SANDBOX_PID=""
NESTED_WAYLAND=""
FRAME_FILES=()
FRAME_DELAYS=()
STILL_FRAME=""
# Menu name -> index in FRAME_FILES of the frame saved as menu-<name>.webp.
declare -A MENU_FRAMES=()
ICON_THEME_VARS=()

die()
{
    printf 'hypr-screenshot: %s\n' "$*" >&2
    exit 1
}

log()
{
    printf 'hypr-screenshot: %s\n' "$*"
}

has()
{
    command -v "$1" >/dev/null 2>&1
}

# in_list NEEDLE ITEM... - true when NEEDLE is one of the ITEMs.
in_list()
{
    local needle="$1" item
    shift
    for item; do
        [[ $item == "$needle" ]] && return 0
    done
    return 1
}

# Check user input before anything is started.
validate_settings()
{
    [[ $RES =~ ^[1-9][0-9]*x[1-9][0-9]*$ ]] \
        || die "RES must look like 1920x1080, got '$RES'"
    if [[ ! $WEBP_QUALITY =~ ^[0-9]+$ ]] || ((10#$WEBP_QUALITY > 100)); then
        die "WEBP_QUALITY must be an integer from 0 to 100, got '$WEBP_QUALITY'"
    fi
    [[ $SETTLE =~ ^[0-9]+([.][0-9]+)?$ ]] \
        || die "SETTLE must be a number of seconds, got '$SETTLE'"
    [[ $DEMO_WIDTH =~ ^[1-9][0-9]*$ ]] \
        || die "DEMO_WIDTH must be a positive integer, got '$DEMO_WIDTH'"
    # Each character becomes a key name for Hyprland's send_shortcut.
    [[ $DEMO_QUERY =~ ^[a-z0-9]+$ ]] \
        || die "DEMO_QUERY may only hold a-z and 0-9, got '$DEMO_QUERY'"
    [[ $EDITOR_FILE != /* && $EDITOR_FILE != *..* && -f $REPO/$EDITOR_FILE ]] \
        || die "EDITOR_FILE must name a file inside the repository, got '$EDITOR_FILE'"
    [[ -f $HYPR_CONFIG_DIR/hyprland.lua ]] \
        || die "no hyprland.lua in '$HYPR_CONFIG_DIR'"
    # The directory is embedded in a Lua long string.
    [[ $HYPR_CONFIG_DIR != *']==]'* ]] \
        || die "the repository path cannot contain ']==]'"
}

require_tools()
{
    local bin
    for bin in Hyprland hyprctl grim jq dbus-daemon unshare hostname "$TERM_EMU"; do
        has "$bin" || die "required tool '$bin' not found in PATH"
    done
    unshare --user --map-root-user true 2>/dev/null \
        || die "unprivileged user namespaces are disabled; the capture needs them"
    # Only ImageMagick writes animated WebP with exact frame times here.
    if [[ -n $DEMO_OUT ]] && ! has magick; then
        die "the animated demo needs ImageMagick ('magick'); set DEMO_OUT= to skip it"
    fi
}

# Print the first available WebP encoder. cwebp gives the best size/quality.
pick_encoder()
{
    local bin
    for bin in cwebp magick ffmpeg; do
        if has "$bin"; then
            printf '%s\n' "$bin"
            return 0
        fi
    done
    return 1
}

# encode_webp ENCODER SRC_PNG DST_WEBP
encode_webp()
{
    local encoder="$1" src="$2" dst="$3"
    case "$encoder" in
        cwebp) cwebp -quiet -q "$WEBP_QUALITY" -m 6 "$src" -o "$dst" ;;
        magick) magick "$src" -strip -quality "$WEBP_QUALITY" -define webp:method=6 "$dst" ;;
        ffmpeg) ffmpeg -nostdin -loglevel error -y -i "$src" -c:v libwebp \
            -compression_level 6 -quality "$WEBP_QUALITY" "$dst" ;;
        *) return 1 ;;
    esac
}

# Print the ImageMagick arguments for the recorded frames: `-delay D file`...
animation_frame_args()
{
    local i
    for i in "${!FRAME_FILES[@]}"; do
        printf '%s\0' -delay "${FRAME_DELAYS[$i]}" "${FRAME_FILES[$i]}"
    done
}

# encode_animation DST_WEBP
encode_animation()
{
    local frames=()
    mapfile -d '' frames < <(animation_frame_args)
    magick "${frames[@]}" -loop 0 -resize "${DEMO_WIDTH}x" -strip \
        -quality "$WEBP_QUALITY" -define webp:method=6 "$1"
}

# write_atomically DST COMMAND... - run COMMAND with a temporary file next to
# DST as its last argument, then move it over DST only if it is not empty.
write_atomically()
{
    local dst="$1" tmp
    shift
    mkdir -p -- "$(dirname -- "$dst")"
    tmp="$(mktemp --tmpdir="$(dirname -- "$dst")" .hypr-screenshot.XXXXXX.webp)"
    if ! "$@" "$tmp" || [[ ! -s $tmp ]]; then
        rm -f -- "$tmp"
        return 1
    fi
    chmod 0644 "$tmp"
    mv -f -- "$tmp" "$dst"
}

# Write the Lua entry point that loads HYPR_CONFIG_DIR without its startup
# hooks and with animations disabled. write_entry_config DIR DEST
write_entry_config()
{
    local dir="$1" dest="$2"
    cat >"$dest" <<EOF
-- Generated by hypr-screenshot.sh. Loads the dotfiles config for a capture.
local hl = rawget(_G, "hl")
local config_dir = [==[$dir]==]
package.path = config_dir .. "/?.lua;" .. config_dir .. "/?/init.lua;" .. package.path

-- Startup hooks touch the live session (gsettings, polkit, cliphist, uwsm).
local on = hl.on
hl.on = function(event, ...)
  if event ~= "hyprland.start" then
    return on(event, ...)
  end
end
dofile(config_dir .. "/hyprland.lua")
hl.on = on

-- Fixed visuals: no animation mid-capture, no stray pointer, the same
-- built-in wallpaper every run instead of a random one, and new windows split
-- to the right instead of towards the hidden pointer.
hl.config({
  animations = { enabled = false },
  dwindle = { force_split = 2 },
  cursor = { invisible = true },
  misc = { force_default_wallpaper = 2 },
})
EOF
}

# render_template SRC DST NAME=VALUE... - replace each `{{ NAME }}` of an
# Ansible template, and fail if any expression is left.
render_template()
{
    local src="$1" dst="$2" pair text
    shift 2
    text="$(<"$src")"
    for pair in "$@"; do
        text="${text//"{{ ${pair%%=*} }}"/${pair#*=}}"
    done
    [[ $text != *'{{'* && $text != *'{%'* ]] \
        || die "unhandled template expression in $src"
    printf '%s\n' "$text" >"$dst"
}

# load_icon_theme - set ICON_THEME_VARS to the NAME=VALUE pairs of the icon
# theme templates, read from the role defaults so the theme has one source.
load_icon_theme()
{
    local theme
    theme="$(sed -n 's/^dotfiles_icon_theme: *//p' "$DOTFILES_DEFAULTS")"
    theme="${theme//[\"\']/}"
    [[ $theme =~ ^[A-Za-z0-9._+-]+$ ]] \
        || die "no plain dotfiles_icon_theme in $DOTFILES_DEFAULTS"
    # Same derivation as dotfiles_icon_theme_parent in the role defaults.
    ICON_THEME_VARS=("dotfiles_icon_theme=$theme" "dotfiles_icon_theme_parent=${theme%-Dark}")
}

# link_tree SRC DST - make DST a directory of symlinks to the entries of SRC,
# so files can be added to DST without touching SRC.
link_tree()
{
    local src="$1" dst="$2" entry
    mkdir -p -- "$dst"
    for entry in "$src"/* "$src"/.[!.]*; do
        [[ -e $entry ]] || continue
        ln -s -- "$(sandbox_path "$entry")" "$dst/${entry##*/}"
    done
}

# Print where a repository path is seen from inside the sandbox.
sandbox_path()
{
    printf '%s\n' "$DEMO_HOME/.dotfiles/${1#"$REPO"/}"
}

# yaml_list KEY FILE - print the plain items of a top-level YAML list.
yaml_list()
{
    awk -v key="$1:" '
        $0 == key { found = 1; next }
        found && /^[^ #]/ { exit }
        found && /^  - / { sub(/^  - /, ""); print }
    ' "$2"
}

# json_array ITEM... - a JSON array indented for a top-level key.
json_array()
{
    jq -n '$ARGS.positional' --args "$@" | sed '2,$s/^/  /'
}

# Waybar modules that read the state of the real machine, as NAME:VALUE. They
# keep their glyphs, but every placeholder shows VALUE and every state (muted,
# connected, disabled...) shows the same text, so the picture says nothing
# about the host. Their tooltips are off.
WAYBAR_FIXED=(cpu:12 memory:34 pulseaudio:50 bluetooth:on)
# Modules whose state is private to the sandbox (its own runtime directory
# and D-Bus session bus), kept as they are.
WAYBAR_SHOWN=(custom/recording tray)
# Modules about hardware or connections of the real machine, left out.
WAYBAR_DROPPED=(custom/vpn custom/power-profile custom/headsetcontrol)

# waybar_fixed_overrides INCLUDE... - the JSON object that replaces the format
# strings of the WAYBAR_FIXED modules, built from their definitions in the
# INCLUDE files. Waybar gives the main config precedence over its includes.
waybar_fixed_overrides()
{
    jq -s '
        add as $all
        | reduce ($ARGS.positional[] | capture("^(?<name>[^:]+):(?<value>.*)$")) as $e ({};
            ($all[$e.name] // error("Waybar module \($e.name) is not defined")) as $module
            | ($module["format-icons"] | if type == "object" then .default else . end
                | if type == "array" then last else "" end) as $icon
            | ($module.format | gsub("\\{icon\\}"; $icon)
                | gsub("\\{[^{}]*\\}"; $e.value)) as $text
            | . + {($e.name): ($module
                | with_entries(select(.key | startswith("format")) | select(.value | type == "string")
                    | .value = $text)
                + {tooltip: false})})' "$@" --args "${WAYBAR_FIXED[@]}"
}

# render_waybar_config DST - the Waybar config of a host without temperature
# sensors or battery, from the role defaults (no Ansible in the demo), with the
# modules that read the real machine fixed or left out. A module that is not
# listed above stops the run, so a new one cannot leak into the pictures.
render_waybar_config()
{
    local modules=() includes files=() module include overrides
    while IFS= read -r module; do
        if in_list "$module" "${WAYBAR_DROPPED[@]}"; then
            continue
        elif ! in_list "$module" "${WAYBAR_SHOWN[@]}" "${WAYBAR_FIXED[@]%%:*}"; then
            die "unknown Waybar module '$module' in $DOTFILES_DEFAULTS"
        fi
        modules+=("$module")
    done < <(yaml_list dotfiles_waybar_modules_right "$DOTFILES_DEFAULTS" \
        | grep -v -e '{{' -e '^temperature#')
    mapfile -t includes < <(yaml_list dotfiles_waybar_includes "$DOTFILES_DEFAULTS" \
        | grep -v '/temperature\.json$')
    ((${#modules[@]} > 0 && ${#includes[@]} > 0)) \
        || die "no Waybar modules or includes in $DOTFILES_DEFAULTS"
    for include in "${includes[@]}"; do
        files+=("$DOTFILES_HOME/${include#\~/}")
    done
    overrides=$(waybar_fixed_overrides "${files[@]}") \
        || die "cannot fix the Waybar modules from ${files[*]}"
    render_template "$DOTFILES_TEMPLATES/.config/waybar/config.j2" "$1.tmp" \
        "dotfiles_waybar_modules_right_json=$(json_array "${modules[@]}")" \
        "dotfiles_waybar_includes_json=$(json_array "${includes[@]}")"
    jq --argjson fixed "$overrides" '. + $fixed' "$1.tmp" >"$1" \
        || die "cannot add the fixed Waybar modules to $1"
    rm -f -- "$1.tmp"
}

# The Hyprlock background, from the role defaults; the demo reads it in the
# repository mounted at ~/.dotfiles rather than in a deployed copy.
HYPRLOCK_WALLPAPER="$(sed -n '/^dotfiles_hyprlock_wallpaper_source:/{n;s/^ *//p;}' \
    "$DOTFILES_DEFAULTS")"

# Fastfetch modules that describe the session the demo shows, kept as they are.
FASTFETCH_SHOWN=(os wm terminal shell theme break custom)
# Modules that would describe the real machine, as NAME:KEY:VALUE. They become
# custom modules showing the made-up VALUE, so nothing is detected at all. A
# 1997 PC stands in for the real hardware; the software figures stay plausible.
FASTFETCH_HIDDEN=("kernel:Kernel:Linux 6.12.0" "packages:Packages:1024 (pacman)"
    "uptime:Uptime:3 hours, 14 mins" "host:Host:Beige tower PC (1997)"
    "cpu:CPU:Intel Pentium MMX @ 233 MHz" "loadavg:Loadavg:0.42, 0.37, 0.31"
    "gpu:GPU:3dfx Voodoo Graphics (4 MB)" "memory:Memory:256 MiB"
    "disk:Disk:1.2 GiB / 3.2 GiB (37%) - ext4")
# The "top" modules, as SORT:VALUE: the processes they measure would show more
# memory than the 256 MiB above, so they print a fixed line too.
FASTFETCH_TOP=("cpu:nvim (46) - CPU 4%" "memory:alacritty (31) - MEM 24.0 MiB")

# fastfetch_top_line LINES... - one custom module in place of the multi-line
# "top" object LINES (from "{" to "}"), keeping its key, indent and comma.
fastfetch_top_line()
{
    local line indent="" comma="" key="" sort="" entry value=""
    for line in "$@"; do
        [[ $line =~ ^([[:space:]]*)\{[[:space:]]*$ ]] && indent="${BASH_REMATCH[1]}"
        [[ $line =~ ^[[:space:]]*\}(,?)[[:space:]]*$ ]] && comma="${BASH_REMATCH[1]}"
        [[ $line =~ \"key\"[[:space:]]*:[[:space:]]*\"([^\"]*)\" ]] && key="${BASH_REMATCH[1]}"
        [[ $line =~ \"sort\"[[:space:]]*:[[:space:]]*\"([a-z]+)\" ]] && sort="${BASH_REMATCH[1]}"
    done
    for entry in "${FASTFETCH_TOP[@]}"; do
        [[ ${entry%%:*} == "$sort" ]] && value="${entry#*:}"
    done
    [[ -n $key && -n $value ]] || return 1
    printf '%s{ "type": "custom", "key": "%s", "format": "%s" }%s\n' \
        "$indent" "$key" "$value" "$comma"
}

# render_fastfetch_config SRC DST - copy the Fastfetch config SRC to DST with the
# machine modules hidden. Only the module list is checked, one module per line;
# any other module or layout fails, so a module added to the config later
# cannot leak into the pictures unnoticed.
render_fastfetch_config()
{
    local line name entry indent comma known key value
    local in_modules=""
    local -a object=()
    : >"$2"
    while IFS= read -r line || [[ -n $line ]]; do
        if [[ -z $in_modules ]]; then
            # Everything outside the module list is copied as it is.
            if [[ $line =~ \"modules\"[[:space:]]*: ]]; then
                [[ $line =~ \"modules\"[[:space:]]*:[[:space:]]*\[[[:space:]]*$ ]] \
                    || die "the Fastfetch modules in $1 must start on their own line: $line"
                in_modules=1
            fi
        elif ((${#object[@]} > 0)) || [[ $line =~ ^[[:space:]]*\{[[:space:]]*$ ]]; then
            # A multi-line module is read whole; only "top" is known in that form.
            object+=("$line")
            [[ $line =~ ^[[:space:]]*\}(,?)[[:space:]]*$ ]] || continue
            if ! [[ ${object[*]} =~ \"type\"[[:space:]]*:[[:space:]]*\"top\" ]] \
                || ! fastfetch_top_line "${object[@]}" >>"$2"; then
                die "unknown Fastfetch module in $1: ${object[*]}"
            fi
            object=()
            continue
        elif [[ $line =~ ^[[:space:]]*\] ]]; then
            in_modules=""
        elif [[ $line =~ ^[[:space:]]*(//.*)?$ ]]; then
            : # blank line or comment
        elif [[ $line =~ ^[[:space:]]*\{[^{}]*\}[[:space:]]*,?[[:space:]]*$ \
            && $line =~ \"type\"[[:space:]]*:[[:space:]]*\"([a-z]+)\" ]]; then
            name="${BASH_REMATCH[1]}"
            in_list "$name" "${FASTFETCH_SHOWN[@]}" \
                || die "unknown Fastfetch module '$name' in $1"
        elif [[ $line =~ ^([[:space:]]*)\"([a-z]+)\"(,?)[[:space:]]*$ ]]; then
            indent="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}" comma="${BASH_REMATCH[3]}"
            known=""
            for entry in "${FASTFETCH_HIDDEN[@]}"; do
                [[ ${entry%%:*} == "$name" ]] || continue
                key=${entry#*:}
                [[ $key == *:* ]] || die "no stand-in value for the Fastfetch module '$name'"
                value=${key#*:} key=${key%%:*}
                line="$indent{ \"type\": \"custom\", \"key\": \"$key\", \"format\": \"$value\" }$comma"
                known=1
            done
            [[ -n $known ]] || in_list "$name" "${FASTFETCH_SHOWN[@]}" \
                || die "unknown Fastfetch module '$name' in $1"
        else
            die "unsupported line in the Fastfetch modules of $1: $line"
        fi
        printf '%s\n' "$line" >>"$2"
    done <"$1"
}

# build_demo_home DIR - the home directory of the demo user, made of links to
# the repository as mounted in the sandbox and of rendered templates.
build_demo_home()
{
    local home="$1" name
    mkdir -p -- "$home/.config" "$home/.local/share/nvim" "$home/.local/share/dotfiles" \
        "$home/.dotfiles"

    for name in alacritty nvim; do
        ln -s -- "$(sandbox_path "$DOTFILES_HOME/.config/$name")" "$home/.config/$name"
    done
    for name in .bin .zshenv; do
        ln -s -- "$(sandbox_path "$DOTFILES_HOME/$name")" "$home/$name"
    done
    mkdir -p -- "$home/.config/fastfetch"
    render_fastfetch_config "$DOTFILES_HOME/.config/fastfetch/config.jsonc" \
        "$home/.config/fastfetch/config.jsonc"
    # Same place as dotfiles_zsh_dest in the role defaults.
    ln -s -- "$(sandbox_path "$DOTFILES_HOME/zsh")" "$home/.local/share/dotfiles/zsh"

    render_template "$DOTFILES_TEMPLATES/.zshrc.j2" "$home/.zshrc" \
        "ansible_managed=Generated by hypr-screenshot.sh" \
        "dotfiles_zsh_home=$DEMO_HOME/.local/share/dotfiles/zsh"

    load_icon_theme
    # gtk.css stays a link; only settings.ini is rendered next to it.
    link_tree "$DOTFILES_HOME/.config/gtk-3.0" "$home/.config/gtk-3.0"
    render_template "$DOTFILES_TEMPLATES/.config/gtk-3.0/settings.ini.j2" \
        "$home/.config/gtk-3.0/settings.ini" "${ICON_THEME_VARS[@]}"
    render_template "$DOTFILES_TEMPLATES/.gtkrc-2.0.j2" "$home/.gtkrc-2.0" \
        "${ICON_THEME_VARS[@]}"
    mkdir -p -- "$home/.config/mako"
    render_template "$DOTFILES_TEMPLATES/.config/mako/config.j2" \
        "$home/.config/mako/config" "${ICON_THEME_VARS[@]}"

    mkdir -p -- "$home/.config/rofi"
    local rasi
    for rasi in theme launcher keybinds clipboard; do
        render_template "$DOTFILES_TEMPLATES/.config/rofi/$rasi.rasi.j2" \
            "$home/.config/rofi/$rasi.rasi" "${ICON_THEME_VARS[@]}"
    done

    link_tree "$HYPR_CONFIG_DIR" "$home/.config/hypr"
    render_template "$DOTFILES_TEMPLATES/.config/hypr/hyprtoolkit.conf.j2" \
        "$home/.config/hypr/hyprtoolkit.conf" "${ICON_THEME_VARS[@]}"
    render_template "$DOTFILES_TEMPLATES/.config/hypr/hyprlock.conf.j2" \
        "$home/.config/hypr/hyprlock.conf" "dotfiles_home=$DEMO_HOME" \
        "dotfiles_hyprlock_wallpaper=.dotfiles/$HYPRLOCK_WALLPAPER"
    # No host monitors or rules: the generic rule of conf/monitors.lua applies.
    mkdir -p -- "$home/.config/hypr/hosts"
    printf -- '-- Generated by hypr-screenshot.sh\nreturn {}\n' \
        >"$home/.config/hypr/hosts/settings.lua"

    link_tree "$DOTFILES_HOME/.config/waybar" "$home/.config/waybar"
    render_waybar_config "$home/.config/waybar/config"
    # Its style.css imports ../waybar/style.css for the colors.
    link_tree "$DOTFILES_HOME/.config/wlogout" "$home/.config/wlogout"
}

# write_identity DIR - passwd and group files naming only root and the demo user.
write_identity()
{
    local shell=/bin/bash
    [[ -x /usr/bin/zsh ]] && shell=/usr/bin/zsh
    printf 'root:x:0:0::/root:/bin/sh\n%s:x:%d:%d::%s:%s\n' \
        "$DEMO_USER" "$UID" "$(id -g)" "$DEMO_HOME" "$shell" >"$1/passwd"
    printf 'root:x:0:\n%s:x:%d:\n' "$DEMO_USER" "$(id -g)" >"$1/group"
}

# Session bus config without service directories: nothing is started on
# demand (portals, for one), so no daemon outlives the instance.
write_dbus_config()
{
    cat >"$1" <<'EOF'
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
EOF
}

# The sandbox runs as root of a new user namespace to set the hostname and
# mounts, then drops to the demo user and runs every command read from a FIFO.
write_sandbox_scripts()
{
    cat >"$WORK_DIR/sandbox-init.sh" <<'EOF'
set -eu
work="$1" repo="$2" nvim_data="$3" host="$4" home="$5" uid="$6" gid="$7"
shift 7
hostname "$host"
mount --bind "$work/passwd" /etc/passwd
mount --bind "$work/group" /etc/group
# Stage the sources before /home, which may hold them, is covered.
mkdir -p "$work/stage/repo" "$work/stage/nvim"
mount --bind "$repo" "$work/stage/repo"
[ -z "$nvim_data" ] || mount --bind "$nvim_data" "$work/stage/nvim"
mount -t tmpfs -o mode=0755 tmpfs /home
mkdir "$home"
mount --bind "$work/home" "$home"
mount --bind "$work/stage/repo" "$home/.dotfiles"
mount -o remount,bind,ro "$home/.dotfiles"
if [ -n "$nvim_data" ]; then
    mount --bind "$work/stage/nvim" "$home/.local/share/nvim"
    mount -o remount,bind,ro "$home/.local/share/nvim"
fi
exec unshare --user --map-user="$uid" --map-group="$gid" -- \
    env -i "$@" bash "$work/sandbox-run.sh" "$work/clients.fifo" "$work/sandbox.ready"
EOF
    cat >"$WORK_DIR/sandbox-run.sh" <<'EOF'
cd "$HOME/.dotfiles" || exit 1
: >"$2"
while IFS= read -r command; do
    bash -c "$command" </dev/null >/dev/null 2>&1 &
done <"$1"
wait
EOF
}

# Print the environment of the clients, the only variables they receive.
sandbox_env()
{
    printf '%s\n' \
        "HOME=$DEMO_HOME" \
        "USER=$DEMO_USER" \
        "LOGNAME=$DEMO_USER" \
        "SHELL=$(awk -F: -v u="$DEMO_USER" '$1 == u { print $7 }' "$WORK_DIR/passwd")" \
        "PATH=$SANDBOX_PATH" \
        "LANG=C.UTF-8" \
        "XDG_RUNTIME_DIR=$WORK_DIR" \
        "XDG_SESSION_TYPE=wayland" \
        "XDG_CURRENT_DESKTOP=Hyprland" \
        "WAYLAND_DISPLAY=$NESTED_WAYLAND" \
        "HYPRLAND_INSTANCE_SIGNATURE=$SIG" \
        "DBUS_SESSION_BUS_ADDRESS=$1"
}

# Print the instance signature owned by PID, from `hyprctl instances -j`.
instance_for_pid()
{
    hyprctl instances -j 2>/dev/null \
        | jq -r --argjson pid "$1" '.[] | select(.pid == $pid) | .instance' 2>/dev/null
}

# hctl ARGS... - hyprctl bound to the showcase instance.
hctl()
{
    hyprctl -i "$SIG" "$@"
}

monitor_names()
{
    hctl monitors -j | jq -r '.[].name'
}

client_count_is()
{
    (($(hctl clients -j | jq '[.[] | select(.mapped)] | length') >= $1))
}

# layer_mapped NAMESPACE - true when a layer surface of NAMESPACE is shown.
layer_mapped()
{
    hctl layers -j \
        | jq -e --arg ns "$1" '[.. | objects | select(.namespace? == $ns)] | length > 0' >/dev/null
}

layer_gone()
{
    ! layer_mapped "$1"
}

# wait_until DESCRIPTION COMMAND... - poll COMMAND until it succeeds.
wait_until()
{
    local what="$1" deadline
    shift
    deadline=$((SECONDS + STARTUP_TIMEOUT))
    until "$@"; do
        ((SECONDS < deadline)) || die "timed out waiting for $what"
        sleep "$POLL_INTERVAL"
    done
}

# active_window_x - left edge of the focused window.
active_window_x()
{
    hctl activewindow -j | jq -er '.at[0]'
}

# active_window_moved FROM_X - true once the focused window no longer starts
# at FROM_X, so a move has been applied by the layout.
active_window_moved()
{
    local x
    x="$(active_window_x)" && [[ $x != "$1" ]]
}

# move_window OUTPUT DIRECTION - move the focused window and capture it.
move_window()
{
    local from
    from="$(active_window_x)" || die "no focused window to move"
    [[ $(hctl dispatch "hl.dsp.window.move({ direction = \"$2\" })") == ok ]] \
        || die "Hyprland rejected the move '$2'"
    wait_until "the window to move $2" active_window_moved "$from"
    demo_frame "$1" "$DELAY_MOVE"
}

# send_key KEY - type KEY into the focused surface of the instance.
send_key()
{
    [[ $(hctl dispatch "hl.dsp.send_shortcut({ mods = \"\", key = \"$1\" })") == ok ]] \
        || die "Hyprland rejected key '$1'"
}

# Runs as the EXIT trap under errexit, so no step may fail.
cleanup()
{
    if [[ -n $SANDBOX_PID ]]; then
        # unshare ignores SIGTERM while it waits, and the namespace's PID 1
        # has no handlers; with --kill-child, killing unshare ends them all.
        kill -KILL "$SANDBOX_PID" 2>/dev/null || true
        wait "$SANDBOX_PID" 2>/dev/null || true
    fi
    if [[ -n $DBUS_PID ]]; then
        kill "$DBUS_PID" 2>/dev/null || true
    fi
    if [[ -n $HYPR_PID ]]; then
        if [[ -n $SIG ]]; then
            hctl dispatch 'hl.dsp.exit()' >/dev/null 2>&1 || true
        fi
        local deadline=$((SECONDS + 5))
        while kill -0 "$HYPR_PID" 2>/dev/null && ((SECONDS < deadline)); do
            sleep "$POLL_INTERVAL"
        done
        # setsid made Hyprland a group leader: this also stops Xwayland.
        kill -TERM -- "-$HYPR_PID" 2>/dev/null || true
        wait "$HYPR_PID" 2>/dev/null || true
    fi
    # The sandbox mounts lived in its own namespace: these are plain files here.
    if [[ -n $WORK_DIR ]]; then
        rm -rf -- "$WORK_DIR" || true
    fi
    return 0
}

# build_hypr_home DIR - the home of the nested compositor, which only reads
# hyprtoolkit.conf from it (include/toolkit.lua).
build_hypr_home()
{
    mkdir -p -- "$1/.config/hypr"
    load_icon_theme
    render_template "$DOTFILES_TEMPLATES/.config/hypr/hyprtoolkit.conf.j2" \
        "$1/.config/hypr/hyprtoolkit.conf" "${ICON_THEME_VARS[@]}"
}

start_instance()
{
    local host_runtime="${XDG_RUNTIME_DIR:-/run/user/$UID}"
    write_entry_config "$HYPR_CONFIG_DIR" "$WORK_DIR/showcase.lua"
    build_hypr_home "$WORK_DIR/hypr-home"

    # The host Wayland socket is the one variable kept: without it Hyprland
    # would try to drive the GPU and seat instead of nesting.
    env -i PATH="$SANDBOX_PATH" HOME="$WORK_DIR/hypr-home" LANG=C.UTF-8 \
        XDG_RUNTIME_DIR="$host_runtime" WAYLAND_DISPLAY="${WAYLAND_DISPLAY:?not in a Wayland session}" \
        HYPRLAND_NO_RT=1 WLR_LIBINPUT_NO_DEVICES=1 \
        setsid Hyprland --config "$WORK_DIR/showcase.lua" >"$WORK_DIR/hyprland.log" 2>&1 &
    HYPR_PID=$!

    local deadline=$((SECONDS + STARTUP_TIMEOUT))
    until SIG="$(instance_for_pid "$HYPR_PID")" && [[ -n $SIG ]]; do
        if ! kill -0 "$HYPR_PID" 2>/dev/null || ((SECONDS >= deadline)); then
            cat "$WORK_DIR/hyprland.log" >&2
            die "the showcase Hyprland instance did not start"
        fi
        sleep "$POLL_INTERVAL"
    done

    local wl_socket
    wl_socket="$(hyprctl instances -j | jq -r --arg sig "$SIG" '.[] | select(.instance == $sig) | .wl_socket')"
    [[ -n $wl_socket ]] || die "no Wayland socket for instance $SIG"
    NESTED_WAYLAND="$host_runtime/$wl_socket"
    log "instance $SIG"
}

# Start the private D-Bus bus and the namespaced client runner. Clients see a
# runtime directory that only exposes this instance, so the clients' IPC
# sockets and Waybar's Hyprland module stay inside it.
start_sandbox()
{
    local host_runtime="${XDG_RUNTIME_DIR:-/run/user/$UID}" socket_path nvim_data=""
    socket_path="$WORK_DIR/hypr/$SIG/.socket2.sock"
    ((${#socket_path} <= SOCKET_PATH_MAX)) \
        || die "work directory path too long for Unix sockets: $WORK_DIR"
    mkdir -p -- "$WORK_DIR/hypr"
    ln -s -- "$host_runtime/hypr/$SIG" "$WORK_DIR/hypr/$SIG"

    local address
    write_dbus_config "$WORK_DIR/dbus.conf"
    address="$(env -i PATH="$SANDBOX_PATH" dbus-daemon --config-file="$WORK_DIR/dbus.conf" \
        --fork --nopidfile --print-address=1 --print-pid=3 3>"$WORK_DIR/dbus.pid")" \
        || die "could not start a private D-Bus session bus"
    DBUS_PID="$(<"$WORK_DIR/dbus.pid")"

    write_identity "$WORK_DIR"
    build_demo_home "$WORK_DIR/home"
    write_sandbox_scripts
    [[ -d $HOME/.local/share/nvim ]] && nvim_data="$HOME/.local/share/nvim"
    mkfifo "$WORK_DIR/clients.fifo"

    local env_vars=()
    mapfile -t env_vars < <(sandbox_env "$address")
    env -i PATH="$SANDBOX_PATH" \
        unshare --user --map-root-user --mount --uts --pid --fork --kill-child --mount-proc -- \
        bash "$WORK_DIR/sandbox-init.sh" "$WORK_DIR" "$REPO" "$nvim_data" \
        "$DEMO_HOST" "$DEMO_HOME" "$UID" "$(id -g)" "${env_vars[@]}" \
        >"$WORK_DIR/sandbox.log" 2>&1 &
    SANDBOX_PID=$!
    # Read-write keeps the open from blocking until the runner reads.
    exec {CLIENTS_FD}<>"$WORK_DIR/clients.fifo"

    local deadline=$((SECONDS + STARTUP_TIMEOUT))
    until [[ -e $WORK_DIR/sandbox.ready ]]; do
        if ! kill -0 "$SANDBOX_PID" 2>/dev/null || ((SECONDS >= deadline)); then
            cat "$WORK_DIR/sandbox.log" >&2
            die "the client sandbox did not start"
        fi
        sleep "$POLL_INTERVAL"
    done
}

# Replace the nested output, sized after the host window, with a headless
# output of a fixed resolution so the capture is reproducible.
use_headless_output()
{
    local before name output=""
    before="$(monitor_names)"
    hctl output create headless >/dev/null || die "could not create a headless output"

    local deadline=$((SECONDS + STARTUP_TIMEOUT))
    while [[ -z $output ]]; do
        output="$(monitor_names | grep -vxF -- "$before" | head -n 1 || true)"
        [[ -n $output ]] && break
        ((SECONDS < deadline)) || die "the headless output did not appear"
        sleep "$POLL_INTERVAL"
    done

    while read -r name; do
        [[ $name == "$output" ]] || hctl output remove "$name" >/dev/null 2>&1 || true
    done < <(monitor_names)

    hctl eval "hl.monitor({ output = \"$output\", mode = \"$RES@60\", position = \"0x0\", scale = 1 })" >/dev/null
    wait_until "$output to switch to $RES" output_has_resolution "$output"
    printf '%s\n' "$output"
}

output_has_resolution()
{
    hctl monitors -j \
        | jq -e --arg name "$1" --arg res "$RES" \
            '.[] | select(.name == $name) | "\(.width)x\(.height)" == $res' >/dev/null
}

# spawn COMMAND... - start COMMAND as the demo user, from ~/.dotfiles.
spawn()
{
    local quoted
    printf -v quoted '%q ' "$@"
    printf '%s\n' "$quoted" >&"$CLIENTS_FD"
}

# populate OUTPUT - open the desktop step by step, one frame per step, and
# leave the full desktop as the still frame (STILL_FRAME).
populate()
{
    local output="$1" windows=0

    if has waybar; then
        spawn waybar
        wait_until "Waybar" layer_mapped waybar
    fi
    # Mako only maps a surface once a notification arrives.
    has mako && spawn mako
    # Drop the config-load and start-hyprland banners of Hyprland itself.
    hctl dismissnotify >/dev/null 2>&1 || true
    demo_frame "$output" "$DELAY_EMPTY"

    # One client at a time, so they always open in the same order.
    if has nvim; then
        spawn "$TERM_EMU" -e nvim "$DEMO_HOME/.dotfiles/$EDITOR_FILE"
        windows=$((windows + 1))
        wait_until "the editor window" client_count_is "$windows"
        demo_frame "$output" "$DELAY_WINDOW_OPEN"
    fi
    # A login-like shell: the zshrc greets with fastfetch when SHLVL is 1.
    spawn env SHLVL=0 "$TERM_EMU"
    windows=$((windows + 1))
    wait_until "the terminal window" client_count_is "$windows"

    hctl dismissnotify >/dev/null 2>&1 || true
    sleep "$SETTLE"
    STILL_FRAME=${#FRAME_FILES[@]}
    capture_frame "$output" "$DELAY_DESKTOP"
}

# demo_move OUTPUT - move the focused terminal to the other half of the
# screen, then back to its place, so the following steps run over the same
# layout as the still. The direction comes from its position, so the moves
# stay valid whatever side the layout opened it on.
demo_move()
{
    local output="$1" x there back
    client_count_is 2 || { log "only one window, skipping the moves"; return 0; }
    x="$(active_window_x)" || die "no focused window to move"
    if ((x < ${RES%x*} / 2)); then
        there=r back=l
    else
        there=l back=r
    fi
    move_window "$output" "$there"
    move_window "$output" "$back"
}

# demo_frame OUTPUT DELAY - let a new or moved window draw, then capture it.
# Only the animation uses these frames, so a still-only run skips them.
demo_frame()
{
    [[ -n $DEMO_OUT ]] || return 0
    sleep "$WINDOW_DELAY"
    capture_frame "$@"
}

# capture_frame OUTPUT DELAY - grab the output as the next demo frame.
capture_frame()
{
    local file
    file="$WORK_DIR/frame-$(printf '%02d' "${#FRAME_FILES[@]}").png"
    WAYLAND_DISPLAY="$NESTED_WAYLAND" grim -o "$1" "$file" || die "grim capture failed"
    FRAME_FILES+=("$file")
    FRAME_DELAYS+=("$2")
}

demo_launcher()
{
    local output="$1" i
    has rofi || { log "rofi not found, skipping the search"; return 0; }

    spawn rofi -show drun -theme "$DEMO_HOME/.config/rofi/launcher.rasi"
    wait_until "rofi" layer_mapped rofi
    sleep "$REDRAW_DELAY"
    capture_frame "$output" "$DELAY_LAUNCHER_OPEN"

    for ((i = 0; i < ${#DEMO_QUERY}; i++)); do
        send_key "${DEMO_QUERY:i:1}"
        sleep "$REDRAW_DELAY"
        capture_frame "$output" "$DELAY_KEYSTROKE"
    done
    FRAME_DELAYS[-1]="$DELAY_SEARCH_RESULT"
    MENU_FRAMES[launcher]=$((${#FRAME_FILES[@]} - 1))

    send_key Escape
    wait_until "rofi to close" layer_gone rofi
}

# show_menu OUTPUT NAME DELAY COMMAND... - open a rofi menu in the sandbox,
# capture it as the menu still NAME, then close it.
show_menu()
{
    local output="$1" name="$2" delay="$3"
    shift 3
    spawn "$@"
    wait_until "the $name menu" layer_mapped rofi
    sleep "$REDRAW_DELAY"
    capture_frame "$output" "$delay"
    MENU_FRAMES[$name]=$((${#FRAME_FILES[@]} - 1))
    send_key Escape
    wait_until "the $name menu to close" layer_gone rofi
}

# The keybinding list of SUPER + F1, read from the nested instance.
demo_keybinds()
{
    has rofi || { log "rofi not found, skipping the keybinding list"; return 0; }
    show_menu "$1" keybinds "$DELAY_KEYBINDS" "$DEMO_HOME/.bin/hypr-keybinds.sh"
}

# seed_clipboard IMAGE - fill the demo's cliphist database: a few commands
# and IMAGE last, so the picker opens on it and shows its preview.
seed_clipboard()
{
    local db="$WORK_DIR/home/.cache/cliphist/db" entry
    mkdir -p -- "$(dirname -- "$db")"
    for entry in \
        "git clone https://gitlab.com/pad92/dotfiles.git ~/.dotfiles" \
        "make install TAGS=dotfiles_deploy" \
        "hyprctl reload" \
        "rofi -show drun"; do
        printf '%s' "$entry" | cliphist -db-path "$db" store || return 1
    done
    cliphist -db-path "$db" store <"$1"
}

# The clipboard history of SUPER + SHIFT + V, with the desktop still as its
# latest entry.
demo_clipboard()
{
    local output="$1"
    if ! has rofi || ! has cliphist; then
        log "rofi or cliphist not found, skipping the clipboard history"
        return 0
    fi
    seed_clipboard "${FRAME_FILES[$STILL_FRAME]}" || die "could not fill the demo clipboard history"
    show_menu "$output" clipboard "$DELAY_CLIPBOARD" "$DEMO_HOME/.bin/cliphist-rofi.sh"
}

demo_notification()
{
    local output="$1"
    if ! has mako || ! has notify-send; then
        log "mako or notify-send not found, skipping the notification"
        return 0
    fi

    spawn notify-send --app-name=Steam --icon=steam "Download complete" "Your game is ready to play"
    wait_until "the notification" layer_mapped notifications
    sleep "$REDRAW_DELAY"
    capture_frame "$output" "$DELAY_NOTIFICATION"

    # The notification lasts 10 s on the overlay layer: close it so the next
    # frames (logout menu, lock screen) do not show it.
    if has makoctl; then
        spawn makoctl dismiss --all
        wait_until "the notification to close" layer_gone notifications
    fi
}

# logout_menu_command - the wlogout command of the $mod + Delete binding
# (utils.logout in config.lua), without its "pkill -x wlogout ||" toggle, so the
# demo shows the menu with the same grid and margins.
logout_menu_command()
{
    sed -n 's/^ *logout = ".*|| *\(wlogout [^"]*\)",$/\1/p' "$HYPR_CONFIG_DIR/config.lua" \
        | grep -x 'wlogout[ A-Za-z0-9-]*' \
        || die "no plain wlogout command in utils.logout of config.lua"
}

demo_logout_menu()
{
    local output="$1" command
    has wlogout || { log "wlogout not found, skipping the logout menu"; return 0; }

    command="$(logout_menu_command)" || return 1
    # The hidden pointer still hovers a button, which would show it
    # highlighted: park it in the corner, outside the centered grid.
    [[ $(hctl dispatch 'hl.dsp.cursor.move({ x = 0, y = 0 })') == ok ]] \
        || die "Hyprland rejected the pointer move"
    local -a args
    read -ra args <<<"$command"
    spawn "${args[@]}"
    wait_until "the logout menu" layer_mapped "$LOGOUT_NAMESPACE"
    sleep "$REDRAW_DELAY"
    capture_frame "$output" "$DELAY_LOGOUT_MENU"
    MENU_FRAMES[logout]=$((${#FRAME_FILES[@]} - 1))

    send_key Escape
    wait_until "the logout menu to close" layer_gone "$LOGOUT_NAMESPACE"
}

demo_lock()
{
    local output="$1"
    has hyprlock || { log "hyprlock not found, skipping the lock screen"; return 0; }

    spawn hyprlock
    sleep "$LOCK_DELAY"
    capture_frame "$output" "$DELAY_LOCK"
}

main()
{
    case "${1:-}" in
        -h | --help)
            sed -n '3,/^$/{s/^# \{0,1\}//;p}' "${BASH_SOURCE[0]}"
            return 0
            ;;
    esac

    validate_settings
    require_tools
    local encoder output
    encoder="$(pick_encoder)" || die "no WebP encoder found (need cwebp, magick or ffmpeg)"

    # Short on purpose: client sockets live under it (see SOCKET_PATH_MAX).
    WORK_DIR="$(mktemp -d /tmp/hshot.XXXXXX)"
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    start_instance
    start_sandbox
    output="$(use_headless_output)"
    log "capturing output $output"
    populate "$output"

    write_atomically "$OUT" encode_webp "$encoder" "${FRAME_FILES[$STILL_FRAME]}" \
        || die "WebP encoding with '$encoder' failed"
    log "saved $RES still ($encoder, WebP q$WEBP_QUALITY) to $OUT"

    [[ -n $DEMO_OUT ]] || return 0
    demo_move "$output"
    demo_launcher "$output"
    demo_keybinds "$output"
    demo_clipboard "$output"
    demo_notification "$output"
    demo_logout_menu "$output"
    demo_lock "$output"
    write_atomically "$DEMO_OUT" encode_animation \
        || die "animated WebP encoding failed"
    log "saved ${#FRAME_FILES[@]}-frame demo (${DEMO_WIDTH}px wide) to $DEMO_OUT"
    write_menu_stills "$encoder"
}

# write_menu_stills ENCODER - save each captured menu as MENUS_DIR/menu-<name>.webp.
write_menu_stills()
{
    local name
    [[ -n $MENUS_DIR ]] || return 0
    for name in "${!MENU_FRAMES[@]}"; do
        write_atomically "$MENUS_DIR/menu-$name.webp" encode_webp "$1" \
            "${FRAME_FILES[${MENU_FRAMES[$name]}]}" \
            || die "WebP encoding of the $name menu failed"
        log "saved the $name menu to $MENUS_DIR/menu-$name.webp"
    done
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
