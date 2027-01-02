# CLAUDE.md

Invariants for changing meeting-assist. README.md explains setup and use.

## Layout

```
src/meeting_assist/
  cli.py          listen / summarize / wait-turns / install-skill
  config.py       defaults < config.toml < .env < environment < flags
  events.py       the only types stages exchange
  pipeline.py     routes events; depends on protocols only
  echo.py         EchoFilter: drops microphone turns that echo the meeting audio
  audio.py        FileSource, DeviceSource (sounddevice, imported lazily)
  stt/            Transcriber protocol; assemblyai.py is the only SDK importer
  llm/            LLM protocol; anthropic.py and openai.py are the only SDK importers
  language.py     TargetLanguage policy; the only importer of opencc
  transcript.py   jsonl record shapes, reader, Markdown block
  store.py        per-meeting files
  follow.py       waits for new turns; behind `wait-turns`
  translator.py   ordered single worker
  summarizer.py   summary.md
  display.py      rich terminal output
  skill/SKILL.md  the Claude Code and Codex skill shipped in the wheel
```

`.claude/skills/meeting-assist` is a symlink to `src/meeting_assist/skill`.
Edit the skill there only.

## Boundaries

- `tests/test_boundaries.py` fails if `assemblyai`, `anthropic`, `openai`,
  `opencc`, or `sounddevice` is imported anywhere but its boundary module.
- The pipeline talks to `stt.Transcriber`, `llm.LLM`, and
  `language.TargetLanguage`. Adding a provider means one module in `llm/`
  plus one entry in `_PREFIXES` in `llm/__init__.py`; the pipeline does not
  change. Adding a target language with special handling means one class in
  `language.py` and a case in `for_code`.
- Only tests under `tests/stt/` may import AssemblyAI types. Every other
  test uses `FakeLLM`, the fakes in `tests/stt/fakes.py`, or our own events.

## Behaviour that must survive

- Audio chunks are mono int16 PCM, 50 ms. `sample_rate` is whatever the
  source reports and is passed to AssemblyAI unchanged; nothing resamples.
- A `FinalTurn` is emitted exactly once per turn order, from the formatted
  end-of-turn message. The unformatted end-of-turn is held and emitted, with
  a warning in the log, only if no formatted version arrived by the time a
  later turn finalises, a reconnect happens, or the session ends.
- Reconnects (on an error, a server-initiated TerminationEvent, or a silent
  websocket close detected through the SDK's private `_stop_event`) share
  one consecutive-failure budget and offset turn orders so they stay unique
  within a run. A successful Begin resets the budget.
- Turn orders are unique within a run. The microphone session
  (`listen --mic`) starts at `MIC_ORDER_BASE` (1,000,000) through
  `TranscriberSettings.order_base`, has speaker labels off, and labels
  every turn `ME_SPEAKER` (`Me`). Turn order is not speech order across
  sessions: wherever turns are listed, sort with `transcript.time_order`
  (`started_at`, then `turn_order`).
- System audio is the primary source. If it gives up, the run stops; if
  the microphone gives up or its thread raises, the status bar and the
  log say so and system audio keeps going.
- `EchoFilter` is pass-through unless `--speakers`. Then microphone
  partials are not shown, and a microphone final turn is held until it
  matches a system-audio turn (dropped, logged, never written to
  `transcript.jsonl`) or `hold` seconds pass after it ends. A system turn
  that ended more than `lead` (0.5 s) before the microphone turn started
  is never a match: a reply often repeats the question's words.
- Each session anchors its timestamps at the wall-clock time of Begin.
  After a reconnect the audio queued during the gap is streamed first, so
  that session's timestamps run late by about the gap. Known, not fixed.
- `--mic` keeps a second billed AssemblyAI session open for the whole
  meeting, so it is opt-in on every run; the `mic` setting only names
  the device.
- Speaker revisions arrive at session end. `transcript.md` is appended live
  and rewritten with revised labels on close through a temp file, fsync,
  and rename; `transcript.jsonl` keeps the raw sequence including revision
  records.
- The translator is one ordered worker: output order must match speech
  order. Do not parallelise it without adding reordering.
- Whether a turn skips translation is decided by
  `TargetLanguage.is_already_target(text)`, never from AssemblyAI's per-turn
  `language_code`: that label marked plain English turns as `zh` in live
  tests. Only Chinese targets ever skip; `zh-TW` also converts Simplified to
  Traditional before any stage sees the text.
- Keyterm derivation runs before the AssemblyAI session opens, so no
  billed time is spent waiting on the LLM. AssemblyAI bills connection
  time: never leave a session open while idle.
- `listen` opens the audio source before it creates the meeting directory,
  so a missing device leaves nothing behind.
- `wait-turns` is how Codex follows a meeting: it has no Monitor tool, so
  the skill blocks on this command and runs it again with the cursor from
  its last line, `next: --after N`. N counts turn records in file order; it
  is not a `turn_order`. A line still being written is not counted. The
  skill quotes the command and that last line, so change them together.
- `summarize` never runs on its own at the end of `listen`.
- Unit tests must not touch the network. Anything that does is marked
  `integration` and excluded by default.
- `max_tokens` in `LLM.complete` is the room for the reply. Claude models
  that think first count thinking against it, so `llm/anthropic.py` adds
  `THINKING_ROOM` and asks for low effort. A refusal or a reply without
  text raises `LLMError`; it must never be stored as a translation.
- The default model is `claude-haiku-5-5`, chosen for latency. Changing a
  default is a product decision, not a refactor.

## transcript.jsonl: the contract with the skill

`skill/SKILL.md` greps the file for the literal `"type": "turn"` and reads
the fields of those lines, and reads the first line for `target` and `mic`. Records
are written with `json.dumps(record, ensure_ascii=False)` and its default
separators, which is what puts the space after the colon. Do not change the
separators. Changing any shape below means updating SKILL.md, this file,
and `tests/test_skill.py`.

```
{"type": "meta", "version": 1, "started_at": ISO, "target": "zh-TW", "languages": ["en"], "mic": false}
{"type": "turn", "turn_order": int, "speaker": str, "text": str, "started_at": ISO, "ended_at": ISO, "language": str | null}
{"type": "translation", "turn_order": int, "text": str, "error": str | null}
{"type": "revision", "turn_order": int, "speaker": str}
```

`meta` is always the first line. `mic` was added without a version bump;
readers treat a missing `mic` as false. A `revision` may precede the
`turn` it refers to when the turn was held (unformatted fallback) until
shutdown.

## Packaging

- The sdist target uses `only-include`, not `include`: walking the
  `.claude/skills/meeting-assist` symlink made hatchling drop the real
  `skill/` directory. CI checks that the wheel contains
  `meeting_assist/skill/SKILL.md`.

## Releasing

- The version is declared once, in `pyproject.toml`. `__version__` reads it
  from the installed metadata; `tests/test_version.py` fails if a second
  copy appears.
- `.github/workflows/release.yml` runs on tags matching `v*`. It fails
  unless the tag equals `v` plus the pyproject version, re-runs every check
  from CI, publishes to PyPI through trusted publishing (the `pypi`
  environment, no API token), then creates a GitHub Release with the wheel
  and sdist attached. The Release is created only after PyPI accepted the
  upload.
- `uv version` prints colour codes even when piped; the workflow passes
  `--color never` before comparing.
- Who may push a `v*` tag is enforced in the repository settings, not in
  the workflow: a tag ruleset lets only admins create, move, or delete
  `v*` tags, and the `pypi` environment requires a reviewer's approval
  before the publish job runs. Both need the repository to stay public
  (GitHub Free does not offer them on private repositories).

## Checks

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv build
```
