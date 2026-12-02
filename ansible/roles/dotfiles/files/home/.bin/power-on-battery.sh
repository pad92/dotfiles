#!/bin/sh
# Exits 0 when the machine runs on its own battery, 1 when an external supply
# powers it or when it has no battery. hypridle runs its idle actions behind
# this test when dotfiles_hypridle_battery_only is true.
#
# Only an online mains or USB supply proves external power. A supply whose
# state cannot be read proves nothing, so the battery case wins: the screen
# then locks and turns off as on battery. Supplies with the Device scope
# (a mouse, a headset) are not the machine's own.

root=${POWER_SUPPLY_ROOT:-/sys/class/power_supply}
battery=false

for supply in "$root"/*; do
    [ -r "$supply/type" ] || continue
    read -r scope 2>/dev/null < "$supply/scope" || scope=
    [ "$scope" = Device ] && continue
    read -r type < "$supply/type" || continue
    case $type in
        Mains | USB)
            read -r online 2>/dev/null < "$supply/online" || online=
            [ "$online" = 1 ] && exit 1
            ;;
        Battery) battery=true ;;
    esac
done

[ "$battery" = true ]
