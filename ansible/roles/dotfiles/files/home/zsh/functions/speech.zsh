# Speaks text through speech-dispatcher, which uses the Piper voices set up by
# the speech role and espeak-ng for other languages.
#   voice [-l LANG] [TEXT...]
#   make && echo 'c est fini' | voice
# Without TEXT, reads standard input. LANG defaults to $VOICE_LANG, else fr;
# a region is dropped (fr_FR, en-US), since the voices are set per language.
# Waits until the text is spoken, so the next command runs after it.
voice() {
  local lang=${VOICE_LANG:-fr}
  local text
  # Up to this many bytes: Linux caps one argument at 128 KiB.
  local max_bytes=100000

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

  # speechd.conf maps bare language codes, so fr_FR would fall back to
  # espeak-ng instead of the Piper voice.
  lang=${${lang%%[-_.]*}:l}
  if [[ -z $lang || $lang == *[^a-z]* ]]; then
    print -u2 'voice: invalid language code'
    return 2
  fi

  if (( $# )); then
    text="$*"
  elif [[ -t 0 ]]; then
    # cat would wait silently for input typed on the terminal.
    print -u2 'Usage: voice [-l LANG] [TEXT...]  (reads stdin without TEXT)'
    return 2
  else
    text=$(cat) || return 1
  fi

  # Nothing to say is not an error: `cmd | voice` must not fail on empty output.
  [[ -n ${text//[[:space:]]/} ]] || return 0

  if (( $(print -rn -- "$text" | wc -c) > max_bytes )); then
    print -u2 "voice: text longer than $max_bytes bytes"
    return 1
  fi

  if ! whence spd-say >/dev/null; then
    print -u2 'voice: spd-say not found (install speech-dispatcher)'
    return 127
  fi

  # "--" keeps a text that starts with "-" from being read as an option.
  spd-say --wait --language "$lang" -- "$text"
}
