#!/usr/bin/env bash
# power-on-battery.sh exits 0 on the machine's battery and 1 on external power
# or without a battery, from a stand-in power_supply tree.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT="$ROOT_DIR/ansible/roles/dotfiles/files/home/.bin/power-on-battery.sh"
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

fail()
{
    printf 'FAIL: %s\n' "$1" >&2
    exit 1
}

# supply NAME TYPE [ONLINE] [SCOPE]; an empty value leaves the file out.
supply()
{
    mkdir -p "$TEST_DIR/$1"
    printf '%s\n' "$2" > "$TEST_DIR/$1/type"
    [[ -z ${3:-} ]] || printf '%s\n' "$3" > "$TEST_DIR/$1/online"
    [[ -z ${4:-} ]] || printf '%s\n' "$4" > "$TEST_DIR/$1/scope"
}

# expect CASE STATUS: runs the script on the current tree.
expect()
{
    local status=0
    POWER_SUPPLY_ROOT=$TEST_DIR sh "$SCRIPT" 2> "$TEST_DIR.err" || status=$?
    [[ $status == "$2" ]] || fail "$1: exit $status, expected $2"
    [[ ! -s $TEST_DIR.err ]] || fail "$1: wrote to stderr: $(cat "$TEST_DIR.err")"
}

reset()
{
    rm -rf -- "${TEST_DIR:?}"/*
}

# The PadsP5560 layout: ACPI mains, the battery, three UCSI USB-C ports.
supply AC Mains 0
supply BAT0 Battery
for port in 1 2 3; do
    supply "ucsi-source-psy-USBC000:00$port" USB 0 System
done
expect "unplugged laptop" 0

printf '1\n' > "$TEST_DIR/AC/online"
expect "mains adapter" 1

printf '0\n' > "$TEST_DIR/AC/online"
printf '1\n' > "$TEST_DIR/ucsi-source-psy-USBC000:002/online"
expect "USB-C charger" 1

# A peripheral on its charger or with its own battery is not the machine.
reset
supply BAT0 Battery
supply hidpp_battery_0 Battery "" Device
supply mouse-dock USB 1 Device
expect "charging mouse" 0

# An unreadable supply state proves nothing: the battery case wins.
reset
supply BAT0 Battery
supply AC Mains
expect "mains state unknown" 0

# A desktop has no battery: hypridle never acts there in battery-only mode.
reset
supply AC Mains 1
expect "desktop" 1
reset
expect "no power supply at all" 1
supply hidpp_battery_0 Battery "" Device
expect "desktop with a wireless mouse" 1

printf 'power-on-battery: ok\n'
