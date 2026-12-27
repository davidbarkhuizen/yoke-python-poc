import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from entrypoint import main

REPO = Path(__file__).resolve().parent.parent


def test_invalid_json_exits_2_with_one_line(workdir: Path, capsys) -> None:
    (workdir / "yoke.config.json").write_text("{ not json")
    assert main([]) == 2
    err = capsys.readouterr().err
    assert err.startswith("./yoke.config.json is invalid:")
    assert err.count("\n") == 1 and "Traceback" not in err


def test_wrong_field_type_exits_2(workdir: Path, capsys) -> None:
    (workdir / "c.json").write_text(json.dumps({"ollama": {"port": "eleven"}}))
    assert main(["--config", "c.json"]) == 2
    assert capsys.readouterr().err.startswith("c.json is invalid:")


def test_show_waiting_must_be_a_bool(workdir: Path, capsys) -> None:
    (workdir / "c.json").write_text(json.dumps({"harness": {"show_waiting": "yes"}}))
    assert main(["--config", "c.json"]) == 2
    assert capsys.readouterr().err.startswith("c.json is invalid:")


def test_non_object_exits_2(workdir: Path, capsys) -> None:
    (workdir / "c.json").write_text("[]")
    assert main(["--config", "c.json"]) == 2


def test_missing_named_file_is_an_error_and_is_not_created(workdir: Path, capsys) -> None:
    assert main(["--config", "missing.json"]) == 2
    assert "missing.json does not exist" in capsys.readouterr().err
    assert not (workdir / "missing.json").exists()


def test_named_config_is_loaded(workdir: Path, monkeypatch) -> None:
    import entrypoint

    seen = []

    async def fake_yoke(config) -> None:
        seen.append(config)

    monkeypatch.setattr(entrypoint, "yoke", fake_yoke)
    (workdir / "other.json").write_text(json.dumps({"ollama": {"host": "elsewhere", "port": 1234}}))
    assert main(["--config", "other.json"]) == 0
    assert seen[0].ollama.host == "elsewhere" and seen[0].ollama.port == 1234
    assert not (workdir / "yoke.config.json").exists()


def test_missing_default_file_is_created(workdir: Path, monkeypatch) -> None:
    import entrypoint

    async def fake_yoke(config) -> None:
        pass

    monkeypatch.setattr(entrypoint, "yoke", fake_yoke)
    assert main([]) == 0
    assert (workdir / "yoke.config.json").exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_launcher_passes_every_argument_to_the_harness(tmp_path: Path) -> None:
    shutil.copy(REPO / "yoke", tmp_path / "yoke")
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "activate").write_text("deactivate () { :; }\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "entrypoint.py").write_text("import sys\nprint(sys.argv[1:])\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python").symlink_to(sys.executable)

    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        ["bash", "./yoke", "--config", "x"], cwd=tmp_path, env=env, capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "['--config', 'x']"


def test_unknown_keys_warn_at_every_level_and_the_harness_starts(workdir: Path, monkeypatch, capsys) -> None:
    import entrypoint

    async def fake_yoke(config) -> None:
        pass

    monkeypatch.setattr(entrypoint, "yoke", fake_yoke)
    (workdir / "c.json").write_text(
        json.dumps(
            {
                "ollama": {"read_timeout": 5},
                "models": {"*": {"numctx": 8192, "temperature": 0.1}},
                "harnes": {},
            }
        )
    )
    assert main(["--config", "c.json"]) == 0
    assert capsys.readouterr().err.splitlines() == [
        "warning: c.json: unknown key harnes; it has no effect",
        "warning: c.json: ollama: unknown key read_timeout; it has no effect",
        "warning: c.json: models['*']: unknown key numctx; it has no effect",
        "warning: c.json: models['*']: unknown key temperature; it has no effect",
    ]


def test_the_shipped_config_gives_no_warnings(capsys) -> None:
    from config import load_config_from_json_file

    load_config_from_json_file(str(REPO / "yoke.config.json"))
    assert capsys.readouterr().err == ""


def test_a_folder_as_the_config_exits_2_with_one_line(workdir: Path, capsys) -> None:
    (workdir / "folder").mkdir()
    assert main(["--config", "folder"]) == 2
    assert capsys.readouterr().err == "folder can't be read: Is a directory\n"


def test_a_config_that_is_not_utf8_exits_2_with_one_line(workdir: Path, capsys) -> None:
    (workdir / "c.json").write_bytes(b'{"ollama": {"host": "\xff"}}')
    assert main(["--config", "c.json"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("c.json is not valid UTF-8:") and err.count("\n") == 1


def test_shipped_config_equals_the_defaults() -> None:
    from dataclasses import asdict

    from config import YokeConfig

    shipped = json.loads((REPO / "yoke.config.json").read_text())
    assert shipped == asdict(YokeConfig())
