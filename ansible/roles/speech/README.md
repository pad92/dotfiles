# speech

Adds Piper neural voices to speech-dispatcher, one per language: French
(`fr_FR-upmc-medium`, speaker jessica) and English (`en_US-lessac-medium`).
Firefox reads pages aloud through speech-dispatcher (Web Speech API, Reader
View narration), so it uses these voices. espeak-ng speaks every other
language.

## Requirements

- Arch Linux, with `20_apps` selected. That group installs `speech-dispatcher`,
  `espeak-ng` and `piper-tts`, and `site.yml` runs the role only then.
- The `packages` role adds the onnxruntime variant that `piper-tts` needs:
  the CUDA one when `09_nvidia_modern` is selected, the CPU one otherwise. The
  variants conflict, so a host that already has the other one gets a pacman
  conflict to resolve by hand. Piper runs on the CPU in both cases.
- Network access to `huggingface.co` on the first run.
- No privilege escalation: the role writes in the home directory.

## Role Variables

| Variable                | Default                                                                           | Description                                                                          |
| :---------------------- | :-------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------- |
| `speech_config_dir`     | `XDG_CONFIG_HOME`, else `user_dir ~ '/.config'`, followed by `/speech-dispatcher` | User speech-dispatcher configuration.                                                |
| `speech_voice_dir`      | `XDG_DATA_HOME`, else `user_dir ~ '/.local/share'`, followed by `/piper-voices`   | Voice files.                                                                         |
| `speech_voice_revision` | a commit of `rhasspy/piper-voices`                                                | Revision the voices come from. A branch name is refused.                             |
| `speech_voice_base_url` | `https://huggingface.co/rhasspy/piper-voices/resolve/<revision>`                  | Where the voices are downloaded from.                                                |
| `speech_voices`         | French and English voices                                                         | One entry per language: `language`, `name`, `path`, `model_sha256`, `config_sha256`. |
| `speech_sample_rate`    | `22050`                                                                           | Sample rate of every voice, passed to `pw-play`.                                     |
| `speech_stop_command`   | `pkill --exact --uid <user> speech-dispatch`                                      | Command run when the configuration or a voice changes.                               |

## Behavior

The role downloads each voice model (`.onnx`) and its configuration
(`.onnx.json`) with `get_url` and a SHA-256 checksum. A file whose checksum
matches is kept, and a download that does not match fails the run. The role
then reads each configuration and stops if a voice uses another sample rate
than `speech_sample_rate`. The module plays Piper's raw samples with that
rate, so a mismatch would play the voice too fast or too slow. A voice with
several speakers speaks with the first one (id 0): for `fr_FR-upmc-medium`,
jessica rather than pierre.

It writes three files in `speech_config_dir`:

- `speechd.conf` replaces `/etc/speech-dispatcher/speechd.conf` for the user.
  It repeats the active system settings, sends each voice's language to
  `piper-generic` and keeps espeak-ng as the default module. speech-dispatcher
  stops detecting modules as soon as one `AddModule` line exists, so espeak-ng
  is declared next to Piper.
- `modules/piper-generic.conf` pipes the text to `piper-speak` with the voice
  and the rate. speech-dispatcher rewrites parts of the command beyond its own
  `$DATA`, `$VOICE` and `$RATE` (a `${var%%...}` expansion came out empty), so
  the command does nothing else.
- `piper-speak` (`0755`) checks the voice name, turns the rate (0 to 200,
  written `100.00`) into Piper's `--length-scale`, and pipes Piper's raw
  samples to `pw-play --raw`.

speech-dispatcher reads its configuration only when it starts. When a file
changes, a handler stops the user's instance, and the client library starts it
again on the next request. Removing a voice from `speech_voices` does not
delete its files.

To go back to espeak-ng alone, remove `speech_config_dir`.

## Tags

`speech` runs the role, and `dotfiles` runs it with the other home roles. See
[Running](../../README.md#running) for the commands.

## Dependencies

None. The packages come from the `packages` role.

## Example Playbook

```yaml
- name: Configure the Linux workstations
  hosts: all
  become: true
  roles:
    - role: speech
      become: false
      when:
        - packages_action | default('install') != 'plan'
        - "'20_apps' in (packages_selected_groups | default([]))"
      tags: [dotfiles, speech]
```

## License

Unlicense

## Author Information

pad
