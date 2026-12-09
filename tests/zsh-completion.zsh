#!/usr/bin/env zsh

set -euo pipefail
ROOT_DIR=${0:A:h:h}
ZSH_TREE=$ROOT_DIR/ansible/roles/dotfiles/files/home/zsh
TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$TEST_DIR"' EXIT

fail() { print -u2 "FAIL: $1"; exit 1; }

# Every bundled completion must be a completion function. _hugo once held a
# bare $(...) line and was never loaded.
for file in $ZSH_TREE/completions/_*(N); do
  read -r first < $file
  [[ $first == '#compdef '* || $first == '#autoload'* ]] \
    || fail "${file:t} does not start with #compdef"
done

# A bundled copy must not hide the completion shipped by zsh or a package:
# the old _ansible only knew `ansible` and hid zsh's own, which covers every
# Ansible CLI.
default_fpath=($(zsh -fc 'print -r -- $fpath'))
for file in $ZSH_TREE/completions/_*(N); do
  for dir in $default_fpath; do
    [[ -e $dir/${file:t} ]] && fail "completions/${file:t} hides $dir/${file:t}"
  done
done

# Isolated HOME with a copy of the zsh tree. compinit -i drops fpath
# directories that are group or world writable, as a CI checkout can be, so
# the copy gets the permissions the dotfiles role deploys.
# The tree is not at the default dotfiles_zsh_dest: init.zsh must use the ZSH
# that .zshrc sets and not put its own path back.
umask 022
mkdir -p "$TEST_DIR/elsewhere"
cp -R "$ZSH_TREE" "$TEST_DIR/elsewhere/zsh"
chmod -R go-w "$TEST_DIR/elsewhere/zsh"
cat > "$TEST_DIR/.zshrc" <<'EOF'
ZSH="${HOME}/elsewhere/zsh"
ZSH_THEME="pad"
plugins=(httpie)
_dotfiles_generic_help_commands=(dottest-generic)
source "${ZSH}/init.zsh"
EOF

# Fake tools: sops generates its own zsh completion; dottest-bash only ships a
# self-contained bash completion; dottest-helper's bash completion needs the
# bash-completion helpers, which zsh lacks.
mkdir -p "$TEST_DIR/bin" "$TEST_DIR/bash-completions"
cat > "$TEST_DIR/bin/sops" <<'EOF'
#!/bin/sh
[ "$1 $2" = 'completion zsh' ] || exit 1
printf '#compdef sops\n_dottest_sops() { compadd encrypt; }\ncompdef _dottest_sops sops\n'
EOF
print -r -- '#!/bin/sh' > "$TEST_DIR/bin/dottest-bash"
cp "$TEST_DIR/bin/dottest-bash" "$TEST_DIR/bin/dottest-helper"
cp "$TEST_DIR/bin/dottest-bash" "$TEST_DIR/bin/dottest-link"
cp "$TEST_DIR/bin/dottest-bash" "$TEST_DIR/bin/dottest-generic"
chmod +x "$TEST_DIR"/bin/*
cat > "$TEST_DIR/bash-completions/dottest-bash" <<'EOF'
_dottest_bash() { COMPREPLY=($(compgen -W 'alpha beta' -- "${COMP_WORDS[COMP_CWORD]}")); }
complete -F _dottest_bash dottest-bash
EOF
# Packages share one file between several commands through symlinks (pscap).
ln -s dottest-bash "$TEST_DIR/bash-completions/dottest-link"
cat > "$TEST_DIR/bash-completions/dottest-helper" <<'EOF'
_dottest_helper() { local cur prev words cword; _init_completion || return; }
complete -F _dottest_helper dottest-helper
EOF

start_zsh() {
  HOME=$TEST_DIR ZDOTDIR=$TEST_DIR PATH="$TEST_DIR/bin:$PATH" \
    DOTFILES_BASH_COMPLETION_DIR=$TEST_DIR/bash-completions zsh -i -c '
    print -r -- "${_comps[http]:-NONE} ${fpath[(i)$ZSH/plugins/httpie]} ${fpath[(i)'"${default_fpath[1]}"']}" \
      "${_comps[sops]:-NONE} ${_comps[dottest-bash]:-NONE} ${_comps[dottest-helper]:-NONE}" \
      "${_comps[dottest-link]:-NONE} ${_comps[dottest-generic]:-NONE} ${_comps[dottest-new]:-NONE}"' \
    2>/dev/null | tail -n 1
}

for run in first cached; do
  result=(${(z)$(start_zsh)})
  [[ ${result[1]} == _httpie ]] \
    || fail "$run start: plugin completions are not on fpath before compinit (got: $result)"
  (( result[2] > result[3] )) \
    || fail "$run start: plugin directories come before the zsh and package completions"
  [[ ${result[4]} != NONE ]] \
    || fail "$run start: sops has no completion (packaged or generated)"
  [[ ${result[5]} == _dotfiles_bash_completion ]] \
    || fail "$run start: a bash-only completion is not loaded through bashcompinit (got: $result)"
  [[ ${result[6]} == NONE ]] \
    || fail "$run start: a bash completion that needs bash-completion helpers was loaded"
  [[ ${result[7]} == _dotfiles_bash_completion ]] \
    || fail "$run start: a symlinked bash completion is not loaded (got: $result)"
  [[ ${result[8]} == _gnu_generic ]] \
    || fail "$run start: a command without completion does not fall back to _gnu_generic (got: $result)"
done
[[ -s $TEST_DIR/.zcache/bash-completions ]] \
  || fail 'the list of usable bash completions was not cached'

# A package that installs a completion after the dump was built must be seen
# on the next start, not 24 hours later: the dump is cached at this point.
sleep 1
print -r -- '#compdef dottest-new' > "$TEST_DIR/elsewhere/zsh/completions/_dottest-new"
result=(${(z)$(start_zsh)})
[[ ${result[9]} == _dottest-new ]] \
  || fail "a completion added to fpath is ignored while the dump is cached (got: $result)"

# Host names: ssh_config syntax, Includes and known_hosts formats.
SSH_HOME=$TEST_DIR/ssh-home
mkdir -p "$SSH_HOME/.ssh/conf.d"
cat > "$SSH_HOME/.ssh/config" <<'EOF'
Host *
    ServerAliveInterval 30
host lower-host
Host=equal-host
  Host indented-host multi-a !negated wild-* q?
Match originalhost match-host user foo
Include conf.d/*
Include ~/.ssh/abs.conf
Include nomatch/* many/*
EOF
# More included files than a file cap would allow, after a pattern that
# matches nothing on the same line.
mkdir -p "$SSH_HOME/.ssh/many"
for i in {1..20}; do print -r -- "Host many-$i" > "$SSH_HOME/.ssh/many/$i"; done
print -r -- 'kh2-host ssh-ed25519 AAAA' > "$SSH_HOME/.ssh/known_hosts2"
printf 'Host included-host\nInclude conf.d/loop\n' > "$SSH_HOME/.ssh/conf.d/loop"
printf 'HOST abs-host\n' > "$SSH_HOME/.ssh/abs.conf"
cat > "$SSH_HOME/.ssh/known_hosts" <<'EOF'
kh-a,kh-b ssh-ed25519 AAAA
[kh-port]:2222 ssh-ed25519 AAAA
|1|hashed=|xyz= ssh-ed25519 AAAA
@cert-authority *.example.test ssh-ed25519 AAAA
@revoked kh-revoked ssh-ed25519 AAAA
EOF
hosts=(${(f)"$(HOME=$SSH_HOME zsh -fc '
  source <(sed -n "/^_dotfiles_hosts() {/,/^}/p" "$1"); _dotfiles_hosts; print -rl -- $reply' \
  _ "$ZSH_TREE/init/completion.zsh")"})
for name in lower-host equal-host indented-host multi-a match-host included-host abs-host kh-a kh-b kh-port kh2-host many-{1..20}; do
  (( ${hosts[(Ie)$name]} )) || fail "host completion misses $name"
done
for name in '!negated' 'wild-*' 'q?' negated '*.example.test' kh-revoked '[kh-port]:2222'; do
  (( ${hosts[(Ie)$name]} )) && fail "host completion offers $name"
done
included=(${(M)hosts:#included-host})
(( $#included == 1 )) || fail 'an Include loop repeats hosts'

print 'PASS: zsh registers plugin, generated, bash-only and ssh host completions without hiding the packaged ones'
