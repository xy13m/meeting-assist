import json
from pathlib import Path

import pytest
from assemblyai.streaming.v3 import StreamingError, StreamingEvents

from meeting_assist import __version__, cli, transcript
from meeting_assist.audio import DeviceNotFound
from meeting_assist.events import FinalTurn
from meeting_assist.stt.assemblyai import AssemblyAITranscriber
from tests.conftest import T0, FakeLLM, write_wav
from tests.stt.fakes import FakeClient


@pytest.fixture
def env(monkeypatch, tmp_path: Path):
    """Isolated config: no config file, no .env, keys set, cwd in tmp_path."""
    for name in (
        "MEETING_ASSIST_MODEL",
        "MEETING_ASSIST_TARGET",
        "MEETING_ASSIST_OUT",
        "MEETING_ASSIST_DEVICE",
        "MEETING_ASSIST_MIC",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MEETING_ASSIST_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "a")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "b")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def fake_llm(monkeypatch):
    llm = FakeLLM(["你好。"] * 20)
    monkeypatch.setattr(cli, "create_llm", lambda model, keys: llm)
    return llm


def test_parse_args_listen_defaults():
    ns = cli.parse_args(["listen"])
    assert ns.command == "listen"
    assert ns.context is None
    assert ns.device is None
    assert ns.wav is None
    assert ns.out is None
    assert ns.model is None
    assert ns.target is None
    assert ns.no_keyterms is False
    assert ns.languages == ("en",)
    assert ns.mic is None
    assert ns.mic_wav is None
    assert ns.speakers is False


def test_parse_args_listen_flags():
    ns = cli.parse_args(
        [
            "listen",
            "--context",
            "m.md",
            "--wav",
            "a.wav",
            "--no-keyterms",
            "--out",
            "x",
            "--model",
            "gpt-4.1-mini",
            "--target",
            "ja",
            "--device",
            "Loopback",
            "--languages",
            " en , zh ",
        ]
    )
    assert ns.context == Path("m.md")
    assert ns.wav == Path("a.wav")
    assert ns.no_keyterms is True
    assert ns.out == Path("x")
    assert ns.model == "gpt-4.1-mini"
    assert ns.target == "ja"
    assert ns.device == "Loopback"
    assert ns.languages == ("en", "zh")


def test_parse_args_rejects_empty_languages():
    with pytest.raises(SystemExit):
        cli.parse_args(["listen", "--languages", ","])


def test_no_command_prints_help_and_exits_1(capsys):
    assert cli.main([]) == 1
    assert "listen" in capsys.readouterr().err


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert f"meeting-assist {__version__}" in capsys.readouterr().out


def test_listen_requires_assemblyai_key(env, monkeypatch, capsys):
    monkeypatch.delenv("ASSEMBLYAI_API_KEY")
    assert cli.main(["listen"]) == 1
    assert "ASSEMBLYAI_API_KEY" in capsys.readouterr().err


def test_listen_requires_the_provider_key(env, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert cli.main(["listen"]) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_listen_reports_unknown_model(env, capsys):
    assert cli.main(["listen", "--model", "mistral-large"]) == 1
    assert "mistral-large" in capsys.readouterr().err


def test_listen_reports_bad_config_file(env, monkeypatch, capsys):
    bad = env / "bad.toml"
    bad.write_text("[keys\n")
    monkeypatch.setenv("MEETING_ASSIST_CONFIG", str(bad))
    assert cli.main(["listen"]) == 1
    assert "bad.toml" in capsys.readouterr().err


def test_listen_reports_missing_context_file(env, fake_llm, capsys):
    missing = env / "does-not-exist.md"
    assert cli.main(["listen", "--context", str(missing)]) == 1
    err = capsys.readouterr().err
    assert str(missing) in err and "Traceback" not in err


def test_listen_reports_missing_device(env, fake_llm, monkeypatch, capsys):
    def boom(*a, **k):
        raise DeviceNotFound("No input device matching 'BlackHole'")

    monkeypatch.setattr(cli, "DeviceSource", boom)
    assert cli.main(["listen"]) == 1
    assert "No input device" in capsys.readouterr().err
    assert not (env / "meetings").exists()  # nothing created before the source opened


def test_listen_reports_bad_wav_file(env, fake_llm, capsys):
    not_wav = env / "notes.txt"
    not_wav.write_text("this is not a wav file")
    assert cli.main(["listen", "--wav", str(not_wav)]) == 1
    err = capsys.readouterr().err
    assert "notes.txt" in err and "Traceback" not in err


def test_listen_runs_without_context_and_skips_keyterm_derivation(env, fake_llm, monkeypatch):
    def must_not_derive(*a, **k):
        raise AssertionError("derive_keyterms must not run without a context file")

    monkeypatch.setattr(cli, "derive_keyterms", must_not_derive)
    monkeypatch.setattr(cli, "create_transcriber", make_factory(FakeClient))
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    assert cli.main(["listen", "--wav", str(wav)]) == 0


def make_factory(client_cls):
    def factory(settings, client_factory=None):
        return AssemblyAITranscriber(settings, client_factory=client_cls)

    return factory


def test_listen_no_keyterms_flag_skips_derivation(env, fake_llm, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "derive_keyterms", lambda text, llm: calls.append(text) or [])
    monkeypatch.setattr(cli, "create_transcriber", make_factory(FakeClient))
    ctx = env / "m.md"
    ctx.write_text("# Sync\nNotes.\n")
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    assert cli.main(["listen", "--wav", str(wav), "--context", str(ctx), "--no-keyterms"]) == 0
    assert calls == []
    assert cli.main(["listen", "--wav", str(wav), "--context", str(ctx)]) == 0
    assert calls == ["# Sync\nNotes.\n"]


def test_listen_writes_meeting_dir_log_and_meta(env, fake_llm, monkeypatch, capsys):
    monkeypatch.setattr(cli, "create_transcriber", make_factory(FakeClient))
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    out = env / "out"
    assert cli.main(["listen", "--wav", str(wav), "--out", str(out), "--target", "ja"]) == 0
    meeting_dir = next(out.iterdir())
    assert (meeting_dir / "meeting-assist.log").exists()
    meta = json.loads((meeting_dir / "transcript.jsonl").read_text().splitlines()[0])
    assert meta["target"] == "ja"
    assert meta["languages"] == ["en"]
    err = capsys.readouterr().err
    assert str(meeting_dir) in err


def test_listen_reports_early_stop_and_exits_2(env, fake_llm, monkeypatch, capsys):
    class AlwaysFailingClient(FakeClient):
        def connect(self, params):
            self.handlers[StreamingEvents.Error](self, StreamingError("boom"))

    def factory(settings, client_factory=None):
        from dataclasses import replace

        return AssemblyAITranscriber(
            replace(settings, max_reconnects=0), client_factory=AlwaysFailingClient
        )

    monkeypatch.setattr(cli, "create_transcriber", factory)
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    assert cli.main(["listen", "--wav", str(wav)]) == 2
    err = capsys.readouterr().err
    assert "Stopped early" in err and "gave up reconnecting" in err


def test_parse_args_mic_forms():
    assert cli.parse_args(["listen", "--mic"]).mic == ""
    assert cli.parse_args(["listen", "--mic", "PodMic"]).mic == "PodMic"
    ns = cli.parse_args(["listen", "--mic-wav", "me.wav", "--speakers"])
    assert ns.mic_wav == Path("me.wav") and ns.speakers is True


def test_speakers_without_mic_is_a_usage_error(env, fake_llm, capsys):
    assert cli.main(["listen", "--speakers"]) == 1
    assert "--speakers" in capsys.readouterr().err
    assert not (env / "meetings").exists()


def test_listen_reports_missing_mic_and_closes_the_system_source(
    env, fake_llm, monkeypatch, capsys
):
    opened = []

    class FakeDevice:
        sample_rate = 16000
        dropped = 0

        def __init__(self, name, hint=None):
            if name == "NoSuchMic":
                raise DeviceNotFound("No input device matching 'NoSuchMic'")
            self.closed = False
            opened.append(self)

        def close(self):
            self.closed = True

    monkeypatch.setattr(cli, "DeviceSource", FakeDevice)
    assert cli.main(["listen", "--mic", "NoSuchMic"]) == 1
    assert "NoSuchMic" in capsys.readouterr().err
    assert not (env / "meetings").exists()
    assert [d.closed for d in opened] == [True]


def recording_factory(built):
    def factory(settings, client_factory=None):
        built.append(settings)
        return AssemblyAITranscriber(settings, client_factory=FakeClient)

    return factory


def test_listen_without_mic_builds_one_transcriber(env, fake_llm, monkeypatch):
    built = []
    monkeypatch.setattr(cli, "create_transcriber", recording_factory(built))
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    assert cli.main(["listen", "--wav", str(wav)]) == 0
    assert [s.speaker for s in built] == [None]


def test_listen_with_mic_wav_builds_two_transcribers_and_marks_meta(env, fake_llm, monkeypatch):
    built = []
    monkeypatch.setattr(cli, "create_transcriber", recording_factory(built))
    wav = env / "a.wav"
    mic = env / "me.wav"
    write_wav(wav, 16000, 1600)
    write_wav(mic, 48000, 4800)
    assert cli.main(["listen", "--wav", str(wav), "--mic-wav", str(mic)]) == 0
    assert [(s.speaker, s.sample_rate) for s in built] == [(None, 16000), ("Me", 48000)]
    meeting_dir = next((env / "meetings").iterdir())
    meta = json.loads((meeting_dir / "transcript.jsonl").read_text().splitlines()[0])
    assert meta["mic"] is True


def test_listen_mic_without_name_uses_the_mic_setting(env, fake_llm, monkeypatch):
    names = []

    class FakeDevice:
        def __init__(self, name, hint=None):
            names.append(name)
            raise DeviceNotFound("stop here")

    monkeypatch.setattr(cli, "DeviceSource", FakeDevice)
    wav = env / "a.wav"
    write_wav(wav, 16000, 1600)
    monkeypatch.setenv("MEETING_ASSIST_MIC", "PodMic")
    assert cli.main(["listen", "--wav", str(wav), "--mic"]) == 1
    monkeypatch.delenv("MEETING_ASSIST_MIC")
    assert cli.main(["listen", "--wav", str(wav), "--mic"]) == 1
    assert names == ["PodMic", None]


# -- summarize -----------------------------------------------------------------


def write_meeting_dir(root: Path) -> Path:
    from meeting_assist import transcript
    from meeting_assist.events import FinalTurn
    from tests.conftest import T0

    d = root / "20260912-100000"
    d.mkdir(parents=True)
    records = [
        transcript.meta_record(T0, "zh-TW", ("en",)),
        transcript.turn_record(FinalTurn(0, "A", "Hello there.", T0, T0)),
    ]
    (d / "transcript.jsonl").write_text("".join(transcript.encode(r) for r in records))
    return d


def test_parse_args_summarize():
    ns = cli.parse_args(["summarize", "meetings/x", "--model", "gpt-4.1-mini", "--force"])
    assert ns.command == "summarize"
    assert ns.meeting_dir == Path("meetings/x")
    assert ns.model == "gpt-4.1-mini"
    assert ns.force is True


def test_summarize_writes_summary_md(env, fake_llm, capsys):
    fake_llm.responses = ["## Summary\n\nShort.\n\n## Action items\n\n- none\n"]
    d = write_meeting_dir(env / "meetings")
    assert cli.main(["summarize", str(d)]) == 0
    assert (d / "summary.md").read_text() == "## Summary\n\nShort.\n\n## Action items\n\n- none\n"
    assert str(d / "summary.md") in capsys.readouterr().err


def test_summarize_refuses_to_overwrite_without_force(env, fake_llm, capsys):
    fake_llm.responses = ["new"]
    d = write_meeting_dir(env / "meetings")
    (d / "summary.md").write_text("old")
    assert cli.main(["summarize", str(d)]) == 1
    assert (d / "summary.md").read_text() == "old"
    assert "--force" in capsys.readouterr().err
    assert cli.main(["summarize", str(d), "--force"]) == 0
    assert (d / "summary.md").read_text() == "new\n"


def test_summarize_reports_missing_dir_and_empty_transcript(env, fake_llm, capsys):
    assert cli.main(["summarize", str(env / "nope")]) == 1
    assert "transcript.jsonl" in capsys.readouterr().err
    d = env / "empty"
    d.mkdir()
    (d / "transcript.jsonl").write_text("")
    assert cli.main(["summarize", str(d)]) == 1
    assert "no turns" in capsys.readouterr().err


def test_summarize_needs_the_provider_key_but_not_assemblyai(env, monkeypatch, capsys):
    monkeypatch.delenv("ASSEMBLYAI_API_KEY")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    d = write_meeting_dir(env / "meetings")
    assert cli.main(["summarize", str(d)]) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_summarize_reports_llm_failure(env, fake_llm, capsys):
    from meeting_assist.llm import LLMError

    fake_llm.responses = [LLMError("overloaded")]
    d = write_meeting_dir(env / "meetings")
    assert cli.main(["summarize", str(d)]) == 1
    assert "overloaded" in capsys.readouterr().err


# -- install-skill -------------------------------------------------------------


def test_parse_args_install_skill():
    ns = cli.parse_args(["install-skill", "--dest", "x", "--force"])
    assert ns.command == "install-skill"
    assert ns.dest == Path("x")
    assert ns.force is True
    assert cli.parse_args(["install-skill"]).dest is None


def test_install_skill_copies_the_packaged_skill(env, capsys):
    from meeting_assist.skill import skill_path

    dest = env / "skills"
    assert cli.main(["install-skill", "--dest", str(dest)]) == 0
    installed = dest / "meeting-assist" / "SKILL.md"
    assert installed.read_text() == skill_path().read_text()
    assert str(installed) in capsys.readouterr().err


def test_install_skill_refuses_to_overwrite_without_force(env, capsys):
    dest = env / "skills"
    target = dest / "meeting-assist" / "SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_text("mine")
    assert cli.main(["install-skill", "--dest", str(dest)]) == 1
    assert target.read_text() == "mine"
    assert "--force" in capsys.readouterr().err
    assert cli.main(["install-skill", "--dest", str(dest), "--force"]) == 0
    assert target.read_text() != "mine"


def test_install_skill_defaults_to_the_user_skills_dir(env, monkeypatch):
    home = env / "home"
    monkeypatch.setenv("HOME", str(home))
    assert cli.main(["install-skill"]) == 0
    assert (home / ".claude" / "skills" / "meeting-assist" / "SKILL.md").is_file()


def test_install_skill_for_codex_goes_to_the_shared_agents_dir(env, monkeypatch):
    home = env / "home"
    monkeypatch.setenv("HOME", str(home))
    assert cli.main(["install-skill", "--codex"]) == 0
    assert (home / ".agents" / "skills" / "meeting-assist" / "SKILL.md").is_file()
    assert not (home / ".claude").exists()


def test_install_skill_rejects_codex_together_with_dest():
    with pytest.raises(SystemExit):
        cli.parse_args(["install-skill", "--codex", "--dest", "x"])


# -- wait-turns ----------------------------------------------------------------


def write_turns(meeting_dir: Path, count: int) -> None:
    meeting_dir.mkdir()
    records = [transcript.meta_record(T0, "zh-TW", ["en"])]
    records += [transcript.turn_record(FinalTurn(i, "A", f"第{i}句", T0, T0)) for i in range(count)]
    (meeting_dir / "transcript.jsonl").write_text(
        "".join(map(transcript.encode, records)), encoding="utf-8"
    )


def test_wait_turns_prints_new_turns_and_the_next_cursor(env, capsys):
    write_turns(env / "m", 3)
    assert cli.main(["wait-turns", str(env / "m"), "--after", "1"]) == 0
    *turns, last = capsys.readouterr().out.splitlines()
    assert [json.loads(line)["text"] for line in turns] == ["第1句", "第2句"]
    assert last == "next: --after 3"


def test_wait_turns_without_a_cursor_shows_recent_turns_and_returns(env, capsys):
    write_turns(env / "m", 0)
    assert cli.main(["wait-turns", str(env / "m")]) == 0
    assert capsys.readouterr().out == "next: --after 0\n"


def test_wait_turns_reports_a_missing_transcript(env, capsys):
    assert cli.main(["wait-turns", str(env)]) == 1
    assert "no transcript.jsonl" in capsys.readouterr().err


def test_wait_turns_reports_a_cursor_past_the_end(env, capsys):
    write_turns(env / "m", 1)
    assert cli.main(["wait-turns", str(env / "m"), "--after", "9"]) == 1
    assert "--after 9" in capsys.readouterr().err
