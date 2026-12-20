#!/usr/bin/env bash

# mako-dismiss-all.sh - Dismiss every Mako notification, the newest last.
#
# `makoctl restore` brings back the notification dismissed last. `makoctl
# dismiss --all` closes notifications in display order, and with sort=-time
# that order starts with the newest: a restore after it would bring back the
# oldest one. Closing them one at a time by ascending id (the order Mako hands
# out ids) leaves the newest at the top of the history instead.
#
# `makoctl list` also reports notifications hidden by do-not-disturb, so they
# are dismissed as well, as with --all.
#
# Usage: mako-dismiss-all.sh
#
# Exit status: 0 when every listed notification was dismissed, 1 when Mako
# could not be queried or a dismissal failed (a notification can expire
# between the listing and its dismissal).

set -uo pipefail

main()
{
    local ids id status=0

    ids=$(makoctl list -j | jq -r 'sort_by(.id) | .[].id') || return 1
    for id in $ids; do
        makoctl dismiss -n "$id" || status=1
    done
    return "$status"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
