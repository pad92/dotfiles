#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT="$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/hypr-keybinds.sh"
HYPR_DIR="$ROOT_DIR/ansible/roles/dotfiles/files/home/.config/hypr"
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

# --- Fake Hyprland tools -----------------------------------------------------
# hyprctl prints $FAKE_BINDS (or fails when FAKE_HYPRCTL_FAIL=1); rofi records
# its arguments and stdin so the test sees what the user would see, then exits
# with $FAKE_ROFI_STATUS (default 1: closed without a choice). pgrep finds no
# process unless FAKE_LIST_OPEN=1, so rofi-toggle.sh never sees a real rofi.
mkdir -p "$TEST_DIR/bin"
cat >"$TEST_DIR/bin/hyprctl" <<'EOF'
#!/usr/bin/env bash
[ "${FAKE_HYPRCTL_FAIL:-0}" = 1 ] && exit 3
[ "$*" = "binds -j" ] || exit 4
# A file holds binds too large for the environment.
if [ -n "${FAKE_BINDS_FILE:-}" ]; then cat "$FAKE_BINDS_FILE"; else printf '%s' "$FAKE_BINDS"; fi
EOF
cat >"$TEST_DIR/bin/rofi" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >"$LAUNCHER_ARGS"
cat >"$LAUNCHER_INPUT"
exit "${FAKE_ROFI_STATUS:-1}"
EOF
cat >"$TEST_DIR/bin/pgrep" <<'EOF'
#!/usr/bin/env bash
[ "${FAKE_LIST_OPEN:-0}" = 1 ] && [ "$1" = -f ] && printf '%s\n' "$3" >"$PGREP_PATTERN" && exit 0
exit 1
EOF
cat >"$TEST_DIR/bin/pkill" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$PKILL_LOG"
EOF
# notify-send must not reach a real notification daemon during tests.
cat >"$TEST_DIR/bin/notify-send" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$NOTIFY_LOG"
EOF
chmod +x "$TEST_DIR/bin/"*
export PATH="$TEST_DIR/bin:$PATH"
export LAUNCHER_ARGS="$TEST_DIR/launcher-args" LAUNCHER_INPUT="$TEST_DIR/launcher-input"
export NOTIFY_LOG="$TEST_DIR/notify.log"
export PGREP_PATTERN="$TEST_DIR/pgrep-pattern" PKILL_LOG="$TEST_DIR/pkill.log"

# Fields mirror `hyprctl binds -j` from Hyprland 0.57 with the Lua config.
export FAKE_BINDS='[
  {"modmask": 65, "submap": "", "key": "Q", "keycode": 0, "catch_all": false,
   "has_description": true, "description": "Close window",
   "dispatcher": "HL.Dispatcher(close)", "arg": "7"},
  {"modmask": 76, "submap": "", "key": "Return", "keycode": 0, "catch_all": false,
   "has_description": true, "description": "All three",
   "dispatcher": "HL.Dispatcher(exec_cmd)", "arg": "8"},
  {"modmask": 72, "submap": "", "key": "", "keycode": 10, "catch_all": false,
   "has_description": true, "description": "Move to 1 (stay)",
   "dispatcher": "HL.Dispatcher(move)", "arg": "9"},
  {"modmask": 72, "submap": "", "key": "", "keycode": 90, "catch_all": false,
   "has_description": false, "description": "",
   "dispatcher": "HL.Dispatcher(move)", "arg": "10"},
  {"modmask": 0, "submap": "", "key": "", "keycode": 200, "catch_all": false,
   "has_description": false, "description": "",
   "dispatcher": "exec", "arg": "kitty"},
  {"modmask": 64, "submap": "", "key": "mouse:272", "keycode": 0, "catch_all": false,
   "has_description": true, "description": "Move window",
   "dispatcher": "HL.Dispatcher(drag)", "arg": "11"},
  {"modmask": 0, "submap": "resize", "key": "", "keycode": 0, "catch_all": true,
   "has_description": false, "description": "",
   "dispatcher": "submap", "arg": "reset"},
  {"modmask": 0, "submap": "", "key": "XF86AudioMute", "keycode": 0, "catch_all": false,
   "has_description": true, "description": "",
   "dispatcher": "HL.Dispatcher(exec_cmd)", "arg": "12"}
]'

# --- Each bind becomes one readable line --------------------------------------
expected='SUPER + SHIFT + Q  —  Close window
SUPER + CTRL + ALT + Return  —  All three
SUPER + ALT + 1  —  Move to 1 (stay)
SUPER + ALT + KP_0  —  move
code:200  —  exec kitty
SUPER + Left click  —  Move window
[resize] Any key  —  submap reset
XF86AudioMute  —  exec_cmd'

actual=$("$SCRIPT" --print) || fail "--print failed on valid binds"
[ "$actual" = "$expected" ] || fail "unexpected list:
--- expected
$expected
--- actual
$actual"

# --- Without --print the same list goes to rofi in dmenu mode -----------------
# Closing the list without a choice is the normal way out, not an error.
HOME="$TEST_DIR/home" "$SCRIPT" || fail "closing the list exited non-zero"
expected_args="-dmenu -i -no-custom -p Keybindings -theme $TEST_DIR/home/.config/rofi/keybinds.rasi"
[ "$(cat "$LAUNCHER_ARGS")" = "$expected_args" ] || fail "rofi was not started as the themed dmenu list: $(cat "$LAUNCHER_ARGS")"
[ "$(cat "$LAUNCHER_INPUT")" = "$expected" ] || fail "rofi did not receive the bind list"
HOME="$TEST_DIR/home" FAKE_ROFI_STATUS=0 "$SCRIPT" || fail "a chosen line exited non-zero"
: >"$NOTIFY_LOG"
HOME="$TEST_DIR/home" FAKE_ROFI_STATUS=143 "$SCRIPT" || fail "a list closed by another press exited non-zero"
[ ! -s "$NOTIFY_LOG" ] || fail "closing the list by another press notified an error"

# --- A second press closes the open list instead of opening another ----------
rm -f "$LAUNCHER_INPUT"
# hyprctl failing proves the close does not wait for the bind list.
HOME="$TEST_DIR/home" FAKE_LIST_OPEN=1 FAKE_HYPRCTL_FAIL=1 "$SCRIPT" || fail "closing the open list failed"
[ ! -e "$LAUNCHER_INPUT" ] || fail "a second press opened the list again"
pattern=$(cat "$PGREP_PATTERN")
[ "$(cat "$PKILL_LOG")" = "-f -- $pattern" ] || fail "the open list was not closed: $(cat "$PKILL_LOG")"
# The pattern matches this list's rofi and not the other menus.
grep -Eq -- "$pattern" <<<"rofi $expected_args" || fail "the toggle pattern misses the list: $pattern"
if grep -Eq -- "$pattern" <<<"rofi -dmenu -i -no-custom -p Clipboard -show-icons"; then
    fail "the toggle pattern also matches the clipboard picker"
fi

# --- Failures exit non-zero and tell the user ---------------------------------
expect_error()
{
    local label="$1" pattern="$2" status
    shift 2
    : >"$NOTIFY_LOG"
    set +e
    "$@" >/dev/null 2>"$TEST_DIR/stderr"
    status=$?
    set -e
    [ "$status" -eq 1 ] || fail "$label: exit status $status, expected 1"
    grep -q -- "$pattern" "$TEST_DIR/stderr" || fail "$label: stderr lacks '$pattern'"
    grep -q -- "$pattern" "$NOTIFY_LOG" || fail "$label: no notification with '$pattern'"
}

expect_error "hyprctl failure" "is Hyprland running" env FAKE_HYPRCTL_FAIL=1 "$SCRIPT" --print
expect_error "invalid JSON" "could not be read" env FAKE_BINDS='not json' "$SCRIPT" --print
expect_error "no binds" "no keybindings" env FAKE_BINDS='[]' "$SCRIPT" --print
# rofi failing (any status but 0 and 1) is reported, not taken for a close.
expect_error "rofi failure" "rofi failed (status 3)" env HOME="$TEST_DIR/home" FAKE_ROFI_STATUS=3 "$SCRIPT"

# --- Only rofi's status counts, not printf's SIGPIPE ---------------------------
# A list larger than the pipe buffer and a menu that exits without reading it
# kill printf with SIGPIPE (141); pipefail must not turn that into a failure.
cat >"$TEST_DIR/bin/quick-toggle" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$TEST_DIR/bin/quick-toggle"
jq -n '[range(3000) | {modmask: 64, submap: "", key: "K\(.)", keycode: 0,
  catch_all: false, has_description: true, description: ("bind number \(.) " * 3),
  dispatcher: "HL.Dispatcher(exec_cmd)", arg: "1"}]' >"$TEST_DIR/big-binds.json"
: >"$NOTIFY_LOG"
FAKE_BINDS_FILE="$TEST_DIR/big-binds.json" HYPR_KEYBINDS_ROFI_TOGGLE="$TEST_DIR/bin/quick-toggle" "$SCRIPT" ||
    fail "a menu that exits before reading the list was reported as a failure"
[ ! -s "$NOTIFY_LOG" ] || fail "a menu that exits early notified an error: $(cat "$NOTIFY_LOG")"

# --- The toggle pattern quotes the theme path ----------------------------------
odd_theme="$TEST_DIR/keys(v2)+.rasi"
rm -f "$PGREP_PATTERN"
HYPR_KEYBINDS_ROFI_THEME=$odd_theme FAKE_LIST_OPEN=1 "$SCRIPT" || fail "closing a list with an odd theme path failed"
pattern=$(cat "$PGREP_PATTERN")
grep -Eq -- "$pattern" <<<"rofi -dmenu -i -no-custom -p Keybindings -theme $odd_theme" ||
    fail "the toggle pattern misses a theme path with regex metacharacters: $pattern"
if grep -Eq -- "$pattern" <<<"rofi -dmenu -i -no-custom -p Keybindings -theme $TEST_DIR/keysv2.rasi"; then
    fail "the toggle pattern treats the theme path as a regex: $pattern"
fi

rm -f "$LAUNCHER_INPUT"
expect_error "hyprctl failure before the list" "is Hyprland running" env FAKE_HYPRCTL_FAIL=1 "$SCRIPT"
[ ! -e "$LAUNCHER_INPUT" ] || fail "rofi was opened although hyprctl failed"

set +e
"$SCRIPT" --bogus >/dev/null 2>&1
status=$?
set -e
[ "$status" -eq 2 ] || fail "an unknown option exited with $status, expected 2"

# --- The shipped keybindings are all described; F1 and D open their menus ---
# The real config is loaded against a stub `hl` that records every bind, so a
# new bind without a description fails here instead of showing up as a bare
# dispatcher name in the list.
# Alpine (the CI image) installs the interpreter as lua5.4 only.
LUA=$(command -v lua || command -v lua5.4) ||
    fail "lua or lua5.4 is required to check keybindings.lua"
HOME="$TEST_DIR" "$LUA" - "$HYPR_DIR" <<'EOF' || fail "keybindings.lua check failed"
local hypr_dir = arg[1]
package.path = hypr_dir .. "/?.lua;" .. package.path

-- Any hl.dsp.* chain is callable and returns a marker of its own path.
local function dispatcher(path)
  return setmetatable({}, {
    __index = function(_, key) return dispatcher(path .. "." .. key) end,
    __call = function(_, args) return { path = path, args = args } end,
  })
end

local binds = {}
_G.hl = {
  dsp = dispatcher("dsp"),
  bind = function(keys, action, opts)
    binds[#binds + 1] = { keys = keys, action = action, opts = opts or {} }
  end,
}

local config = require("config")
require("conf.keybindings")

local errors = {}
if #binds == 0 then errors[#errors + 1] = "no bind was registered" end
for _, bind in ipairs(binds) do
  local description = bind.opts.description
  if type(description) ~= "string" or description == "" then
    errors[#errors + 1] = "bind without description: " .. bind.keys
  end
end

local f1 = {}
for _, bind in ipairs(binds) do
  if bind.keys == config.mainMod .. " + F1" then f1[#f1 + 1] = bind end
end
if #f1 ~= 1 then
  errors[#errors + 1] = "expected one SUPER + F1 bind, found " .. #f1
elseif f1[1].action.path ~= "dsp.exec_cmd" or f1[1].action.args ~= config.utils.keybinds then
  errors[#errors + 1] = "SUPER + F1 does not run config.utils.keybinds"
elseif not tostring(config.utils.keybinds):find("hypr-keybinds.sh", 1, true) then
  errors[#errors + 1] = "config.utils.keybinds does not point to hypr-keybinds.sh"
end

-- SUPER + D toggles the rofi launcher with the shared theme, and its
-- applications, terminal ones included, start through UWSM.
local menu = tostring(config.apps.menu)
for _, needle in ipairs({
  "rofi-toggle.sh '^rofi -show drun '",
  "rofi -show drun",
  "/.config/rofi/launcher.rasi",
  "-run-command 'uwsm app -- {cmd}'",
  "-run-shell-command 'uwsm app -T -- {cmd}'",
}) do
  if not menu:find(needle, 1, true) then
    errors[#errors + 1] = "config.apps.menu lacks " .. needle
  end
end
local menu_binds = 0
for _, bind in ipairs(binds) do
  if bind.keys == config.mainMod .. " + D" then
    menu_binds = menu_binds + 1
    if bind.action.path ~= "dsp.exec_cmd" or bind.action.args ~= config.apps.menu then
      errors[#errors + 1] = "SUPER + D does not run config.apps.menu"
    end
  end
end
if menu_binds ~= 1 then errors[#errors + 1] = "expected one SUPER + D bind, found " .. menu_binds end

if #errors > 0 then
  io.stderr:write(table.concat(errors, "\n") .. "\n")
  os.exit(1)
end
EOF

printf 'hypr-keybinds: all checks passed\n'
