# General aliases

if command -v tofu &>/dev/null; then
    alias terraform="tofu"
fi

## Medias Sync
_mediasync="${HOME}/.local/bin/mediasync"
[ -x "$_mediasync" ] && alias mediasync="$_mediasync"
unset _mediasync

## Backup
# --force-delete lifts the rsync --max-delete guard: renaming or removing a
# large tree locally is mirrored on the NAS in one run.
[ -f "${HOME}/.bin/backup.sh" ] && \
  alias backup="${HOME}/.bin/backup.sh --force-delete"
