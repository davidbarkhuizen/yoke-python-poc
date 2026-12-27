import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def bash(command: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "--norc", "--noprofile", "-c", command], cwd=cwd, capture_output=True, text=True)


def test_help_names_the_real_commands() -> None:
    result = bash("./yoke help")
    assert result.returncode == 0
    assert "./yoke [ arp-scan | clean | help | install | test ]" in result.stdout


def test_launcher_functions_do_not_leak_into_the_shell() -> None:
    result = bash("./yoke help > /dev/null; type -t test; type -t yoke_usage || echo none")
    assert result.stdout.split() == ["builtin", "none"]


def test_clean_removes_caches_without_sudo(tmp_path: Path) -> None:
    shutil.copy(REPO / "yoke", tmp_path / "yoke")
    for folder in ["src/a/__pycache__", "tests/__pycache__", ".pytest_cache", ".venv/lib/__pycache__"]:
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "x").write_text("x")
    (tmp_path / "src/a/keep.py").write_text("x")

    assert bash("./yoke clean", cwd=tmp_path).returncode == 0
    left = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert left == [".venv/lib/__pycache__/x", "src/a/keep.py", "yoke"]
    assert "sudo" not in (REPO / "yoke").read_text().split("yoke_clean ()")[1].split("}")[0]


def write_script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the launcher with stubs: `python` shows its folder and arguments and exits 3; `python3` makes a .venv."""
    root = tmp_path / "repo"
    root.mkdir()
    shutil.copy(REPO / "yoke", root / "yoke")
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/activate").write_text("deactivate () { :; }\n")
    write_script(tmp_path / "bin/python", 'echo "$(pwd -P): $*"\nexit 3\n')
    write_script(tmp_path / "bin/python3", "mkdir -p .venv/bin\n: > .venv/bin/activate\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    return root


@pytest.mark.parametrize("arguments", ["test", "--config x", "", "install"])
def test_the_exit_status_is_pythons(repo: Path, arguments: str) -> None:
    assert bash(f"./yoke {arguments}", cwd=repo).returncode == 3


def test_install_stops_at_the_first_failing_step(repo: Path) -> None:
    assert bash("./yoke install", cwd=repo).stdout.count("pip install") == 1


@pytest.mark.parametrize("arguments", ["test", "--config x"])
def test_without_a_venv_nothing_runs(repo: Path, arguments: str) -> None:
    shutil.rmtree(repo / ".venv")
    result = bash(f"./yoke {arguments}", cwd=repo)
    assert result.returncode not in (0, 3)
    assert result.stdout == ""


def test_the_launcher_works_from_another_folder(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    (other / "__pycache__").mkdir(parents=True)
    (repo / "src/__pycache__").mkdir(parents=True)

    result = bash("../repo/yoke --config x", cwd=other)
    assert result.stdout.strip() == f"{repo.resolve()}: src/entrypoint.py --config x"

    assert bash("../repo/yoke clean", cwd=other).returncode == 0
    assert (other / "__pycache__").exists()
    assert not (repo / "src/__pycache__").exists()
