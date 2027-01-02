# meeting-assist

Live meeting transcription and translation in the terminal, with a skill
for Claude Code and Codex that suggests what to say next.

`meeting-assist listen` captures the audio of a meeting playing on your Mac,
streams it to AssemblyAI for transcription with speaker labels, translates
each finished turn with Claude or ChatGPT, shows both in the terminal, and
saves a transcript. `meeting-assist summarize` writes minutes afterwards.
The bundled skill follows the live transcript in Claude Code or Codex and
suggests a reply after each turn.

## Requirements

- macOS. Audio capture uses a macOS virtual audio device; there is no
  Linux or Windows support.
- Python 3.14.
- An [AssemblyAI](https://www.assemblyai.com/) API key.
- An [Anthropic](https://console.anthropic.com/) or
  [OpenAI](https://platform.openai.com/) API key, depending on the model you
  pick.
- [BlackHole](https://existential.audio/blackhole/) 2ch:
  `brew install --cask blackhole-2ch`.

## Install

```
uv tool install meeting-assist
```

or `pipx install meeting-assist`. To work on the source instead:

```
git clone https://github.com/xy13m/meeting-assist
cd meeting-assist
uv sync --all-groups
uv run meeting-assist --help
```

## One-time audio setup

The tool reads whatever is played into BlackHole. Route the meeting audio
there while still hearing it yourself:

1. Open Audio MIDI Setup (Applications > Utilities).
2. Click `+` at the bottom left and choose "Create Multi-Output Device".
3. Tick your real output (speakers or headphones) and "BlackHole 2ch".
   Tick "Drift Correction" for BlackHole.
4. Either set this Multi-Output Device as the system output (menu bar sound
   icon), or pick it as the speaker in your meeting app's audio settings.

While a Multi-Output Device is the system output, the keyboard volume keys
do nothing. Selecting it only inside the meeting app avoids that.

### Google Meet

Meet needs no separate integration: the tool records whatever is played
into BlackHole. In Chrome, click the arrow next to the microphone icon
during the meeting and pick the Multi-Output Device as the speaker. If your
browser lists only the system default speaker, as some Firefox versions do,
set the Multi-Output Device as the system output instead.

Speakers are labelled `A`, `B`, and so on. Participant names are not read
from Meet.

### Your microphone

By default only the meeting audio is captured. Add `--mic` to transcribe
your own microphone too. Your turns are labelled `Me`, translated, saved,
and passed to the skill like everyone else's.

`--mic` opens a second AssemblyAI session for the whole meeting, so
transcription costs about twice as much. It is off unless you pass it.

If you listen on laptop speakers instead of headphones, the microphone
also hears the other participants. Add `--speakers`: a microphone turn
whose words mostly match what the meeting audio said at the same moment
is dropped as an echo and logged in `meeting-assist.log`. Limits:

- your own turns appear about three seconds late;
- when you and someone else talk at once, your turn may contain some of
  their words;
- remote speech that the meeting-audio session did not pick up (too
  quiet, say) has nothing to match against, so its echo shows up as yours;
- after either session reconnects, its timestamps can run one to three
  seconds late, so echoes may be kept and the transcript order may be off
  by a line or two until the meeting ends.

## Configuration

Settings come from four places. Later ones override earlier ones.

1. `~/.config/meeting-assist/config.toml`:

   ```toml
   [keys]
   assemblyai = "..."
   anthropic = "..."
   openai = "..."

   [defaults]
   model = "claude-haiku-5-5"
   target = "zh-TW"
   device = "BlackHole"
   mic = ""
   out = "~/meetings"
   ```

2. A `.env` file in the current directory (keys only, same variable names as
   below).
3. Environment variables: `ASSEMBLYAI_API_KEY`, `ANTHROPIC_API_KEY`,
   `OPENAI_API_KEY`, `MEETING_ASSIST_MODEL`, `MEETING_ASSIST_TARGET`,
   `MEETING_ASSIST_DEVICE`, `MEETING_ASSIST_MIC`, `MEETING_ASSIST_OUT`.
4. Command-line flags: `--model`, `--target`, `--device`, `--out`.

Built-in defaults: model `claude-haiku-5-5`, target `zh-TW`, device
`BlackHole`, output directory `meetings/` under the current directory.
`MEETING_ASSIST_CONFIG` points at a different config file.

`mic` names the input device that `--mic` uses when given without a name;
empty means the system default input. It does not turn the microphone on
by itself.

The provider is chosen from the model name: `claude-*` uses Anthropic;
`gpt-*`, `chatgpt-*` and the `o1`/`o3`/`o4` series use OpenAI. For any other
name write `anthropic/<model>` or `openai/<model>`.

The target language takes an IETF-style code such as `zh-TW`, `ja`, or `en`.
When the target is Traditional Chinese, Mandarin recognised in Simplified
characters is converted to Traditional (Taiwan vocabulary), and turns spoken
mostly in Chinese are not sent to the translator. Other targets translate
every turn.

## Listen

```
meeting-assist listen
meeting-assist listen --context meeting.md
meeting-assist listen --context meeting.md --languages en,zh --target zh-TW
```

Write a context file before the meeting: agenda, participants, product
names, acronyms, anything that helps. The whole file goes into the
translator's system prompt, and its first heading is passed to the
recogniser as a hint. An optional `## Keyterms` bullet list is sent to the
recogniser as-is; without one, the LLM derives up to 100 keyterms from the
text (skip that with `--no-keyterms`). Without `--context` there are no
keyterms and the translator works from the transcript alone.

Options:

| Flag | Meaning |
|---|---|
| `--context FILE` | Meeting context Markdown file. Copied into the meeting directory as `meeting.md`. |
| `--languages CODES` | Comma-separated AssemblyAI language codes to recognise. Default `en`. |
| `--wav FILE` | Replay a mono 16-bit WAV instead of a device, at real-time pace. |
| `--device NAME` | Input device name substring. |
| `--mic [NAME]` | Also transcribe your microphone. NAME is an input device name substring; without it, the `mic` setting or the system default input. |
| `--mic-wav FILE` | Replay a mono 16-bit WAV as the microphone. |
| `--speakers` | Drop microphone turns that only repeat the meeting audio. Use when not on headphones. Needs `--mic` or `--mic-wav`. |
| `--out DIR` | Directory that meeting folders are created in. |
| `--model NAME` | LLM for translation and keyterm derivation. |
| `--target CODE` | Translation target language. |
| `--no-keyterms` | Do not derive keyterms from the context file. |

`--languages` steers the recogniser towards the languages you list; it does
not block the others. The default is `en`. For a meeting in Korean pass
`--languages ko`; for English mixed with Mandarin or Korean pass
`--languages en,zh` or `--languages en,ko`. List only the languages you
expect: AssemblyAI warns that with several codes, speech in one can be
transcribed as another, especially accented speech. Its
[language table](https://www.assemblyai.com/docs/streaming/multilingual-transcription)
has the accepted codes. To translate into Korean, pass `--target ko`.

Whether a turn
skips translation is decided from its text: the recogniser's per-turn
language label is stored but not trusted, because in testing it marked
plain English turns as `zh`.

Speaker labels shown live are provisional. AssemblyAI can send corrected
labels when the session ends. If it does, `transcript.md` is rewritten with
them on exit, and `transcript.jsonl` keeps the corrections as `revision`
records.

Press Ctrl-C to stop. The exit code is 0 normally, 1 for a configuration or
setup problem, and 2 when the connection to AssemblyAI could not be
recovered (the transcript so far is still saved).

### Output files

Each run creates `<out>/<YYYYMMDD-HHMMSS>/` containing:

- `transcript.jsonl`: one record per line, flushed immediately. The first
  line is a `meta` record with the target language and recognised
  languages; then `turn`, `translation`, and `revision` records in the order
  they happened. See CLAUDE.md for the exact shapes.
- `transcript.md`: readable transcript, one block per turn with its
  translation.
- `meeting.md`: a copy of the context file, when one was given.
- `meeting-assist.log`: warnings from the run (reconnects, turns whose
  formatted text never arrived, translation failures).

## Summarize

```
meeting-assist summarize meetings/20260915-100000
```

Reads `transcript.jsonl` and `meeting.md`, asks the LLM for minutes, and
writes `summary.md` with a `## Summary` section and an `## Action items`
section in the target language. It only runs when you ask; `listen` never
calls it. Pass `--force` to replace an existing `summary.md`, `--model` to
use a different model than the default (for example
`--model claude-sonnet-5-6`), `--target` for a different language.

## Reply suggestions with Claude Code

The package ships a Claude Code skill. Install it once:

```
meeting-assist install-skill
```

This copies `SKILL.md` to `~/.claude/skills/meeting-assist/`. Pass
`--dest .claude/skills` to install it into one project instead, and
`--force` to replace an installed copy.

During a meeting, start Claude Code in the directory where you run
`meeting-assist listen` (so `meetings/` is next to it) and run
`/meeting-assist`. It picks the newest meeting directory, or pass one. It
reads `meeting.md` for context, watches `transcript.jsonl`, and prints a
one-line summary plus a suggested reply for each complete turn. Fragments
of a turn still in progress get a one-line placeholder. `/meeting-assist
stop` ends the watch.

Every turn wakes Claude Code once, so an hour-long meeting is a few hundred
requests against your Claude Code quota. Suggestions appear about ten
seconds after the speaker stops. The skill cannot hear you: the CLI records
system audio only.

## Reply suggestions with Codex

The same skill works in the Codex CLI. Install it for Codex:

```
meeting-assist install-skill --codex
```

This copies `SKILL.md` to `~/.agents/skills/meeting-assist/`. During a
meeting, start Codex in the directory where you run `meeting-assist listen`
and run `$meeting-assist`:

```
codex --sandbox read-only
```

The skill only reads files, and what people say in the meeting goes to the
model, so the read-only sandbox is a sensible limit.

Codex has no way to be woken when a turn arrives. The skill runs
`meeting-assist wait-turns` instead, a command that exits when there is a
new turn, and runs it again after each suggestion. Codex therefore shows
"Working" for the whole meeting. If it stops waiting, send `$meeting-assist`
again. You can type a question at any time; it answers and goes on waiting.
To end the watch, press Esc and then run `/stop`, which ends the waiting
command.

## Cost

AssemblyAI bills connection time. At its December 2026 list prices that is
$0.42 per hour with speaker labels, or $0.47 when a context file's heading
is sent as a prompt; keyterms are included.

In a December 2026 test without a context file, translating a turn cost
about $0.0001 with Claude Haiku 5.5 and $0.002 with Claude Sonnet 5.6. The
context file is sent with every turn, so a long one raises that.

Start the tool when the meeting starts and
stop it when it ends.

## Roadmap

Not in this version:

- Automatic context generation from calendars, Confluence, Jira, or local
  folders. Write `meeting.md` by hand.
- A web UI.
- Reply suggestions inside the CLI. They stay in the skill.
- Audio capture on Linux or Windows.

## Development

```
uv sync --all-groups
uv run pytest                 # unit tests, no network
uv run pytest -m integration  # one real run on a generated WAV; needs both keys
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv build
```

CLAUDE.md lists the behaviours a change must not break.

### Releasing

Bump `version` in `pyproject.toml`, commit, then push a tag with the same
number prefixed by `v`:

```
git tag v0.2.0
git push origin v0.2.0
```

The Release workflow checks the tag against `pyproject.toml`, runs the
checks above, uploads to PyPI, and creates a GitHub Release with the built
files. Tags that do not match the declared version fail before anything is
published.

## License

MIT.
