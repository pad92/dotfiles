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

voice -l fr_FR bonjour
expect_call 'region underscore' '--wait|--language|fr|--|bonjour'
VOICE_LANG=en-US voice hello
expect_call 'region dash' '--wait|--language|en|--|hello'
print 'PASS: voice drops the region from the language code'

if voice -l '' texte 2>/dev/null; then fail 'voice accepted an empty language'; fi
if voice -l '$(x)' texte 2>/dev/null; then fail 'voice accepted an invalid language'; fi
(( ${#calls} == 0 )) || fail 'an invalid language reached spd-say'
print 'PASS: voice rejects an invalid language code'

if head -c 100001 /dev/zero | tr '\0' a | voice 2>/dev/null; then
  fail 'voice accepted a text over 100000 bytes'
fi
(( ${#calls} == 0 )) || fail 'an oversized text reached spd-say'
head -c 100000 /dev/zero | tr '\0' a | voice
(( ${#calls} == 1 )) || fail 'a 100000-byte text was not spoken'
calls=()
print 'PASS: voice refuses texts over 100000 bytes before spd-say fails on them'

# Without TEXT on a terminal, voice must print its usage, not wait on cat.
# The pty shell inherits errexit, hence "||" to still print the status.
zmodload zsh/zpty
zpty voicetty "source ${(q)ROOT_DIR}/ansible/roles/dotfiles/files/home/zsh/functions/speech.zsh; voice || print STATUS=\$?; sleep 5"
out=''
for _ in {1..50}; do
  zpty -r -t voicetty line 2>/dev/null && out+=$line
  [[ $out == *STATUS=* ]] && break
  sleep 0.1
done
zpty -d voicetty
[[ $out == *Usage:* && $out == *STATUS=2* ]] || fail "voice on a terminal: got '$out'"
print 'PASS: voice prints its usage when run alone on a terminal'

unfunction spd-say
path=()
set +e
voice texte 2>/dev/null
rc=$?
set -e
(( rc == 127 )) || fail "missing spd-say returned $rc instead of 127"
print 'PASS: voice reports a missing spd-say with status 127'
