"""Command-line entry point: listen, summarize, wait-turns, install-skill."""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
import wave
from collections.abc import Sequence
from pathlib import Path

from meeting_assist import __version__
from meeting_assist.audio import MIC_HINT, AudioSource, DeviceNotFound, DeviceSource, FileSource
from meeting_assist.config import ConfigError, Settings, load_settings
from meeting_assist.context import MeetingContext, derive_keyterms, load_context
from meeting_assist.follow import CursorError, recent_turns, wait_for_turns
from meeting_assist.language import for_code
from meeting_assist.llm import LLM, LLMError, UnknownModelError, create_llm
from meeting_assist.logging_setup import file_logging
from meeting_assist.pipeline import build_pipeline
from meeting_assist.skill import SKILL_NAME, skill_path
from meeting_assist.store import Store
from meeting_assist.stt import DEFAULT_LANGUAGES, create_transcriber
from meeting_assist.summarizer import EmptyTranscript, summarize

log = logging.getLogger(__name__)

RECENT_TURNS = 20


class UsageError(Exception):
    """A problem the user can fix; printed as one line, exit code 1."""


def parse_languages(value: str) -> tuple[str, ...]:
    codes = tuple(code.strip() for code in value.split(",") if code.strip())
    if not codes:
        raise argparse.ArgumentTypeError("expected one or more comma-separated language codes")
    return codes


def _add_model_and_target(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", help="LLM model, e.g. claude-haiku-5-5 or gpt-4.1-mini")
    p.add_argument("--target", metavar="CODE", help="translation target language, e.g. zh-TW")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="meeting-assist",
        description="Live meeting transcription and translation in the terminal.",
    )
    p.add_argument("--version", action="version", version=f"meeting-assist {__version__}")
    sub = p.add_subparsers(dest="command")

    listen = sub.add_parser("listen", help="transcribe and translate a live meeting")
    listen.add_argument("--context", type=Path, help="meeting context Markdown file")
    listen.add_argument("--device", help="input device name substring (default: BlackHole)")
    listen.add_argument("--wav", type=Path, help="replay a mono 16-bit WAV instead of a device")
    listen.add_argument(
        "--mic",
        nargs="?",
        const="",
        metavar="NAME",
        help="also transcribe your microphone; NAME is an input device name substring "
        "(default: the mic setting, else the system default input)",
    )
    listen.add_argument("--mic-wav", type=Path, help="replay a mono 16-bit WAV as the microphone")
    listen.add_argument(
        "--speakers",
        action="store_true",
        help="drop microphone turns that only repeat the meeting audio (no headphones)",
    )
    listen.add_argument("--out", type=Path, help="directory for meeting folders")
    _add_model_and_target(listen)
    listen.add_argument("--no-keyterms", action="store_true", help="skip keyterm derivation")
    listen.add_argument(
        "--languages",
        type=parse_languages,
        default=DEFAULT_LANGUAGES,
        metavar="CODES",
        help="comma-separated language codes to recognise, e.g. en,zh (default: en)",
    )

    summ = sub.add_parser("summarize", help="write summary.md for a recorded meeting")
    summ.add_argument("meeting_dir", type=Path, help="meeting directory written by listen")
    _add_model_and_target(summ)
    summ.add_argument("--force", action="store_true", help="overwrite an existing summary.md")

    wait = sub.add_parser(
        "wait-turns", help="print new transcript turns, waiting for one (used by the skill)"
    )
    wait.add_argument("meeting_dir", type=Path, help="meeting directory written by listen")
    wait.add_argument(
        "--after",
        type=int,
        metavar="N",
        help="wait until there are more than N turns and print the new ones "
        f"(default: print the last {RECENT_TURNS} turns without waiting)",
    )

    skill = sub.add_parser("install-skill", help="install the Claude Code or Codex skill")
    where = skill.add_mutually_exclusive_group()
    where.add_argument("--dest", type=Path, help="skills directory (default: ~/.claude/skills)")
    where.add_argument(
        "--codex", action="store_true", help="install for Codex, into ~/.agents/skills"
    )
    skill.add_argument("--force", action="store_true", help="overwrite an installed skill")
    return p


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    return build_parser().parse_args(argv)


# -- shared helpers ------------------------------------------------------------


def _settings(args: argparse.Namespace) -> Settings:
    overrides = {name: getattr(args, name, None) for name in ("model", "target", "device", "out")}
    try:
        return load_settings(overrides, env=os.environ)
    except ConfigError as exc:
        raise UsageError(str(exc)) from exc


def _llm(settings: Settings) -> LLM:
    try:
        return create_llm(settings.model, settings.keys)
    except (ConfigError, UnknownModelError) as exc:
        raise UsageError(str(exc)) from exc


# -- listen --------------------------------------------------------------------


def _open_source(args: argparse.Namespace, settings: Settings) -> AudioSource:
    try:
        if args.wav:
            return FileSource(args.wav)
        return DeviceSource(settings.device)
    except (DeviceNotFound, ValueError, OSError, wave.Error) as exc:
        name = args.wav or settings.device
        raise UsageError(f"cannot open audio source {name}: {exc}") from exc


def _open_mic(args: argparse.Namespace, settings: Settings) -> AudioSource | None:
    if args.mic_wav is None and args.mic is None:
        return None
    name = args.mic or settings.mic or None
    try:
        if args.mic_wav:
            return FileSource(args.mic_wav)
        return DeviceSource(name, hint=MIC_HINT)
    except (DeviceNotFound, ValueError, OSError, wave.Error) as exc:
        label = args.mic_wav or name or "default input device"
        raise UsageError(f"cannot open microphone {label}: {exc}") from exc


def run_listen(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if args.speakers and args.mic is None and args.mic_wav is None:
        raise UsageError("--speakers needs --mic or --mic-wav")
    if not settings.keys.assemblyai:
        raise UsageError("ASSEMBLYAI_API_KEY is not set (or [keys] assemblyai in config.toml)")
    llm = _llm(settings)
    target = for_code(settings.target)

    context = MeetingContext.empty()
    if args.context is not None:
        try:
            context = load_context(args.context)
        except OSError as exc:
            raise UsageError(f"cannot read context file {args.context}: {exc}") from exc

    source = _open_source(args, settings)
    try:
        mic_source = _open_mic(args, settings)
    except UsageError:
        source.close()
        raise
    store = Store(
        settings.out,
        target=target.code,
        languages=args.languages,
        context_path=args.context,
        mic=mic_source is not None,
    )
    with file_logging(store.meeting_dir / "meeting-assist.log"):
        keyterms = context.keyterms
        if not keyterms and not args.no_keyterms and context.text.strip():
            keyterms = derive_keyterms(context.text, llm)
        print(f"Keyterms: {len(keyterms)}", file=sys.stderr)

        pipeline = build_pipeline(
            source=source,
            llm=llm,
            context=context,
            keyterms=keyterms,
            store=store,
            target=target,
            languages=args.languages,
            api_key=settings.keys.assemblyai,
            transcriber_factory=create_transcriber,
            mic_source=mic_source,
            speakers=args.speakers,
        )
        print(f"Writing to {store.meeting_dir}  (Ctrl-C to stop)", file=sys.stderr)
        pipeline.run()

    reasons = pipeline.abort_reasons()
    for reason in reasons:
        print(f"Stopped early: {reason}", file=sys.stderr)
    print(f"Transcript saved in {store.meeting_dir}", file=sys.stderr)
    return 2 if reasons else 0


# -- summarize -----------------------------------------------------------------


def run_summarize(args: argparse.Namespace) -> int:
    meeting_dir: Path = args.meeting_dir
    if not (meeting_dir / "transcript.jsonl").is_file():
        raise UsageError(f"no transcript.jsonl in {meeting_dir}")
    out_path = meeting_dir / "summary.md"
    if out_path.exists() and not args.force:
        raise UsageError(f"{out_path} already exists; pass --force to overwrite it")
    settings = _settings(args)
    llm = _llm(settings)
    try:
        text = summarize(meeting_dir, llm, for_code(settings.target))
    except EmptyTranscript as exc:
        raise UsageError(str(exc)) from exc
    except LLMError as exc:
        raise UsageError(f"summary request failed: {exc}") from exc
    out_path.write_text(text.rstrip() + "\n", encoding="utf-8")
    print(f"Summary written to {out_path}", file=sys.stderr)
    return 0


# -- wait-turns ----------------------------------------------------------------


def run_wait_turns(args: argparse.Namespace) -> int:
    path: Path = args.meeting_dir / "transcript.jsonl"
    if not path.is_file():
        raise UsageError(f"no transcript.jsonl in {args.meeting_dir}")
    try:
        if args.after is None:
            lines, cursor = recent_turns(path, RECENT_TURNS)
        else:
            lines, cursor = wait_for_turns(path, args.after)
    except CursorError as exc:
        raise UsageError(f"--after {args.after} is too high: {exc}") from exc
    except KeyboardInterrupt:
        return 130
    for line in lines:
        print(line)
    print(f"next: --after {cursor}")
    return 0


# -- install-skill -------------------------------------------------------------

DEFAULT_SKILLS_DIR = Path("~/.claude/skills")
CODEX_SKILLS_DIR = Path("~/.agents/skills")


def run_install_skill(args: argparse.Namespace) -> int:
    default = CODEX_SKILLS_DIR if args.codex else DEFAULT_SKILLS_DIR
    dest_dir: Path = (args.dest or default).expanduser() / SKILL_NAME
    target = dest_dir / "SKILL.md"
    if target.exists() and not args.force:
        raise UsageError(f"{target} already exists; pass --force to overwrite it")
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(skill_path(), target)
    print(f"Skill installed to {target}", file=sys.stderr)
    return 0


# -- entry point ---------------------------------------------------------------

COMMANDS = {
    "listen": run_listen,
    "summarize": run_summarize,
    "wait-turns": run_wait_turns,
    "install-skill": run_install_skill,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 1
    try:
        return COMMANDS[args.command](args)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
