#!/usr/bin/env zsh

set -euo pipefail
ROOT_DIR=${0:A:h:h}
source "$ROOT_DIR/ansible/roles/dotfiles/files/home/zsh/functions/speech.zsh"

typeset -a calls
spd-say() { calls+=("${(j:|:)@}"); }

fail() { print -u2 "FAIL: $1"; exit 1; }
expect_call() {
  (( ${#calls} == 1 )) || fail "$1: ${#calls} spd-say calls instead of 1"
  [[ ${calls[1]} == "$2" ]] || fail "$1: got '${calls[1]}', want '$2'"
  calls=()
}

unset VOICE_LANG
echo 'c est fini' | voice
expect_call 'stdin' '--wait|--language|fr|--|c est fini'
print 'PASS: voice speaks standard input in French by default'

printf 'ligne une\nligne deux\n' | voice
expect_call 'multiline' $'--wait|--language|fr|--|ligne une\nligne deux'
print 'PASS: voice sends multi-line input as one message'

voice -l en build done
expect_call 'args' '--wait|--language|en|--|build done'
print 'PASS: voice speaks its arguments in the language given by -l'

VOICE_LANG=de voice hallo
expect_call 'env' '--wait|--language|de|--|hallo'
print 'PASS: VOICE_LANG sets the default language'

voice -- -l est un texte
expect_call 'dashdash' '--wait|--language|fr|--|-l est un texte'
print 'PASS: voice treats text after -- as text, even with leading dashes'

printf ' \n\t\n' | voice
(( ${#calls} == 0 )) || fail 'blank input reached spd-say'
print 'PASS: voice ignores blank input without failing'

if voice -l 2>/dev/null; then fail 'voice -l without a code succeeded'; fi
print 'PASS: voice rejects -l without a language code'

unfunction spd-say
path=()
set +e
voice texte 2>/dev/null
rc=$?
set -e
(( rc == 127 )) || fail "missing spd-say returned $rc instead of 127"
print 'PASS: voice reports a missing spd-say with status 127'
