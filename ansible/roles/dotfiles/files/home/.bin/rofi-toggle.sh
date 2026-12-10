#!/usr/bin/env bash

# rofi-toggle.sh - Open a rofi menu, or close it when it is already open.
#
# rofi runs one instance at a time (its pid file lock): a menu started while
# another one is open would exit at once, as if it had been closed. So a
# press of a menu binding:
#   - closes this menu when it is open (its rofi command line matches
#     PATTERN, an extended regex for `pgrep -f`);
#   - otherwise closes any other rofi menu, waits until it is gone, then runs
#     COMMAND.
#
# Usage: rofi-toggle.sh PATTERN COMMAND [ARGUMENT...]
#
# Exit status: COMMAND's, 0 when the menu was closed, 2 on a usage error, 3
# when another rofi menu did not exit in time. rofi itself exits 1 when a
# menu is closed without a choice, so 3 stays distinct from it.

set -uo pipefail

# How long to wait for another rofi to exit, in tenths of a second.
WAIT_STEPS=${ROFI_TOGGLE_WAIT_STEPS:-20}

main()
{
    if (($# < 2)); then
        printf 'Usage: %s PATTERN COMMAND [ARGUMENT...]\n' "${0##*/}" >&2
        return 2
    fi
    local pattern=$1 step
    shift

    if pgrep -f -- "$pattern" >/dev/null; then
        pkill -f -- "$pattern"
        return 0
    fi

    if pgrep -x rofi >/dev/null; then
        pkill -x rofi
        for ((step = 0; step < WAIT_STEPS; step++)); do
            pgrep -x rofi >/dev/null || break
            sleep 0.1
        done
        if pgrep -x rofi >/dev/null; then
            printf '%s: another rofi menu is still open\n' "${0##*/}" >&2
            return 3
        fi
    fi

    exec "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
