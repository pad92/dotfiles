# Speaks text through speech-dispatcher, which uses the Piper voices set up by
# the speech role and espeak-ng for other languages.
#   voice [-l LANG] [TEXT...]
#   make && echo 'c est fini' | voice
# Without TEXT, reads standard input. LANG defaults to $VOICE_LANG, else fr.
# Waits until the text is spoken, so the next command runs after it.
voice() {
  local lang=${VOICE_LANG:-fr}
  local text

  while (( $# )); do
    case $1 in
      -l)
        if (( $# < 2 )); then
          print -u2 'voice: -l needs a language code'
          return 2
        fi
        lang=$2
        shift 2
        ;;
      -h | --help)
        print 'Usage: voice [-l LANG] [TEXT...]  (reads stdin without TEXT)'
        return 0
        ;;
      --)
        shift
        break
        ;;
      *) break ;;
    esac
  done

  if (( $# )); then
    text="$*"
  else
    text=$(cat) || return 1
  fi

  # Nothing to say is not an error: `cmd | voice` must not fail on empty output.
  [[ -n ${text//[[:space:]]/} ]] || return 0

  if ! whence spd-say >/dev/null; then
    print -u2 'voice: spd-say not found (install speech-dispatcher)'
    return 127
  fi

  # "--" keeps a text that starts with "-" from being read as an option.
  spd-say --wait --language "$lang" -- "$text"
}
