#!/bin/sh
# Copy the checksum of the pinned RTK archive from the release's checksums.txt
# into the agent_cli defaults. Renovate runs it as a post-upgrade task, after
# it has set agent_cli_rtk_version to VERSION (see renovate.json).
#
# Usage: update_rtk_checksum.sh VERSION
#
# RTK_DEFAULTS and RTK_RELEASES_URL override the defaults file and the release
# download URL; the tests point them at local files.
set -eu

fail() {
	echo "update_rtk_checksum: $*" >&2
	exit 1
}

[ $# -eq 1 ] || fail "usage: update_rtk_checksum.sh VERSION"
version=$1
case $version in
'' | *[!0-9A-Za-z.+-]*) fail "invalid version: $version" ;;
esac

defaults=${RTK_DEFAULTS:-ansible/roles/agent_cli/defaults/main.yml}
releases=${RTK_RELEASES_URL:-https://github.com/rtk-ai/rtk/releases/download}

grep -Fqx "agent_cli_rtk_version: $version" "$defaults" ||
	fail "agent_cli_rtk_version is not $version in $defaults"
asset=$(sed -n 's/^agent_cli_rtk_asset: *//p' "$defaults")
[ -n "$asset" ] || fail "no agent_cli_rtk_asset in $defaults"

sums=$(curl -fsSL --proto '=https,file' "$releases/v$version/checksums.txt") ||
	fail "cannot download checksums.txt of v$version"
# sha256sum prints "<hash>  <file>", or "<hash> *<file>" in binary mode.
digest=$(printf '%s\n' "$sums" |
	awk -v asset="$asset" '$2 == asset || $2 == "*" asset { print $1 }')
case $digest in
'' | *[!0-9a-f]*) fail "no single sha256 for $asset in checksums.txt of v$version" ;;
esac
[ ${#digest} -eq 64 ] || fail "malformed sha256 for $asset: $digest"

# Write through a temporary file so a failure leaves the defaults untouched,
# then copy it back with cat to keep the file's mode.
tmp=$(mktemp "${defaults}.XXXXXX")
trap 'rm -f "$tmp"' EXIT
sed "s/^agent_cli_rtk_checksum: .*/agent_cli_rtk_checksum: sha256:$digest/" \
	"$defaults" >"$tmp"
grep -qx "agent_cli_rtk_checksum: sha256:$digest" "$tmp" ||
	fail "no agent_cli_rtk_checksum line in $defaults"
cat "$tmp" >"$defaults"
