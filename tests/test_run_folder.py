import builtins
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from config import FoldersConfig, LogConfig, YokeConfig
from fakes import FakeAsyncClient, Wait, chunk, reply, tool_call
from harness import raw_log
from harness.command.command_logic import execute_harness_command
from harness.command.commands.dialog import DialogCommand
from harness.command.commands.query import QueryCommand
from harness.run_folder import new_run_folder, save_run
from harness.task.task_logic import execute_task
from harness.tether import prompt_and_handle_tool_calls
from model.model import ExtractedTextFile, RawPromptRequest, RawPromptResponse

M = "m"
NOW = datetime(2026, 12, 21, 14, 3, 5)


def test_runs_in_the_same_second_get_their_own_folders_in_order(tmp_path: Path) -> None:
    folders = [new_run_folder(tmp_path, NOW) for _ in range(10)]
    names = [f.name for f in folders]
    assert names == ["140305"] + [f"140305-{n:02d}" for n in range(2, 11)]
    assert sorted(names) == names
    assert all(f.parent == tmp_path / "20261221" and f.is_dir() for f in folders)


def test_more_than_99_runs_in_a_second_raise(tmp_path: Path) -> None:
    for _ in range(99):
        new_run_folder(tmp_path, NOW)
    with pytest.raises(FileExistsError):
        new_run_folder(tmp_path, NOW)


def run_output(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("output.md"))


def check_layout(root: Path, count: int) -> None:
    outputs = run_output(root)
    assert len(outputs) == count
    for output in outputs:
        day, time_name, file = output.split("/")
        datetime.strptime(day, "%Y%m%d")
        datetime.strptime(time_name.split("-")[0], "%H%M%S")
        assert file == "output.md"


async def test_query_run_folder(workdir: Path, console) -> None:
    client = FakeAsyncClient(streams=[reply(M, content="a"), reply(M, content="b")])
    command = QueryCommand(YokeConfig(), client, console)  # type: ignore[arg-type]
    assert await command.execute(M, "one")
    assert await command.execute(M, "two")
    check_layout(workdir / "user" / "query", 2)
    assert "run saved to user/query/" in console.text()


async def test_dialog_run_folder(workdir: Path, console, monkeypatch) -> None:
    lines = iter(["one", "two", "!exit"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    client = FakeAsyncClient(streams=[reply(M, content="a"), reply(M, content="b")])
    assert await DialogCommand(YokeConfig(), client, console).execute(M, "")  # type: ignore[arg-type]
    check_layout(workdir / "user" / "dialog", 2)
    assert not (workdir / "user" / "query").exists()


async def test_task_run_folder(workdir: Path, console) -> None:
    (workdir / "system/task/t").mkdir(parents=True)
    (workdir / "system/task/t/system.md").write_text("sys")
    (workdir / "user/task/spec").mkdir(parents=True)
    (workdir / "user/task/spec/specification.md").write_text("spec")
    client = FakeAsyncClient(streams=[reply(M, content="out")])
    config = YokeConfig(folders=FoldersConfig())
    assert await execute_task(config, client, console, M, "t", "spec") is not None  # type: ignore[arg-type]
    check_layout(workdir / "user/task/spec/generated", 1)


def log_entries(folder: Path) -> list[list[str]]:
    (log_file,) = folder.glob("*.log")
    assert log_file.name == datetime.now().strftime("%Y%m%d") + ".log"
    entries: list[list[str]] = []
    for line in log_file.read_text().splitlines():
        if line.startswith("===== "):
            entries.append([line])
        else:
            entries[-1].append(line)
    return entries


async def test_every_tool_round_is_logged_under_its_own_header(workdir: Path, console) -> None:
    raw_log.configure(workdir / "logs")
    client = FakeAsyncClient(
        streams=[
            reply(M, tool_calls=[tool_call("nope")]),
            reply(M, tool_calls=[tool_call("nope")]),
            reply(M, content="done"),
        ]
    )
    rq = RawPromptRequest(system_prompt="", user_prompts=["q"], tools=[])
    await prompt_and_handle_tool_calls(console, client, M, rq, max_tool_rounds=5)

    entries = log_entries(workdir / "logs")
    assert len(entries) == 3
    assert [e[0].split()[3] for e in entries] == ["tool_round=0", "tool_round=1", "tool_round=2"]
    assert all(f"model={M}" in e[0] for e in entries)
    assert all(len(e) > 1 for e in entries)
    assert not (workdir / "log.log").exists()


async def test_a_failed_stream_is_still_logged(workdir: Path, console) -> None:
    raw_log.configure(workdir / "logs")
    client = FakeAsyncClient(streams=[[chunk(M, content="part"), httpx.ReadTimeout("slow")]])
    rq = RawPromptRequest(system_prompt="", user_prompts=["q"], tools=[])
    with pytest.raises(httpx.ReadTimeout):
        await prompt_and_handle_tool_calls(console, client, M, rq, max_tool_rounds=5)
    (entry,) = log_entries(workdir / "logs")
    assert "part" in entry[1]
    assert entry[-1] == "failed: ReadTimeout: slow"


async def test_a_cancelled_request_is_still_logged(workdir: Path, console) -> None:
    import asyncio

    raw_log.configure(workdir / "logs")
    client = FakeAsyncClient(streams=[[chunk(M, content="part"), Wait(30)]])
    rq = RawPromptRequest(system_prompt="", user_prompts=["q"], tools=[])
    task = asyncio.ensure_future(prompt_and_handle_tool_calls(console, client, M, rq, max_tool_rounds=5))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (entry,) = log_entries(workdir / "logs")
    assert entry[-1].startswith("failed: CancelledError")


async def test_harness_writes_the_log_where_the_config_says(workdir: Path, console, monkeypatch) -> None:
    from harness import yoke as yoke_module
    from harness.yoke import harness_llm

    monkeypatch.setattr(yoke_module, "new_markdown_console", lambda: console)
    lines = iter(["? hi", "exit"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    config = YokeConfig(log=LogConfig(root_folder="mylogs"))
    await harness_llm(FakeAsyncClient(streams=[reply(config.ollama.default_model, content="x")]), config)  # type: ignore[arg-type]
    assert len(log_entries(workdir / "mylogs")) == 1
    assert not (workdir / "log.log").exists()


# -- a log or run folder that can't be written (code review 2026-12-27, findings 2 and 13) --


@pytest.fixture
def unwritable_log(workdir: Path) -> None:
    (workdir / "logs").write_text("a file where the folder should be")
    raw_log.configure(workdir / "logs")


LOG_WARNING = "warning: could not write the raw log:"


async def test_a_reply_is_saved_when_the_log_cannot_be_written(workdir: Path, console, unwritable_log) -> None:
    command = QueryCommand(YokeConfig(), FakeAsyncClient(streams=[reply(M, content="kept")]), console)  # type: ignore[arg-type]
    assert await execute_harness_command(console, M, command, "q")
    (output,) = (workdir / "user/query").rglob("output.md")
    assert output.read_text() == "kept"
    assert LOG_WARNING in console.text() and "error:" not in console.text()


async def test_a_connection_error_is_still_reported_when_the_log_cannot_be_written(console, unwritable_log) -> None:
    command = QueryCommand(YokeConfig(), FakeAsyncClient(unreachable=True), console)  # type: ignore[arg-type]
    assert not await execute_harness_command(console, M, command, "q")
    assert LOG_WARNING in console.text()
    assert "error: cannot reach ollama at localhost:11434" in console.text()


async def test_a_cancel_still_says_cancelled_when_the_log_cannot_be_written(console, unwritable_log) -> None:
    import asyncio

    command = QueryCommand(YokeConfig(), FakeAsyncClient(streams=[[chunk(M, content="part"), Wait(30)]]), console)  # type: ignore[arg-type]
    task = asyncio.ensure_future(execute_harness_command(console, M, command, "q"))
    await asyncio.sleep(0.1)
    task.cancel()
    assert await task is False
    assert LOG_WARNING in console.text()
    assert "cancelled" in console.text() and "error:" not in console.text()


async def test_a_failed_save_keeps_the_dialog_and_its_history(workdir: Path, console, monkeypatch) -> None:
    (workdir / "user").mkdir()
    (workdir / "user/dialog").write_text("a file where the folder should be")
    lines = iter(["one", "two", "!exit"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    client = FakeAsyncClient(streams=[reply(M, content="a"), reply(M, content="b")])
    assert await DialogCommand(YokeConfig(), client, console).execute(M, "")  # type: ignore[arg-type]
    assert console.text().count("error: could not save the run under user/dialog:") == 2
    assert [m["content"] for m in client.chat_requests()[1].messages] == ["one", "a", "two"]


async def test_a_files_folder_that_cannot_be_created_is_reported(workdir: Path, console, monkeypatch) -> None:
    from harness import run_folder

    def no_space(*args, **kwargs) -> None:
        raise OSError(28, "No space left on device")

    rsp = RawPromptResponse(content="", thinking="", tool_calls=[], message_history=[], stats=None)
    monkeypatch.setattr(run_folder, "extract_embedded_text_files_from_markdown", lambda _: [ExtractedTextFile("a.py", "x")])
    monkeypatch.setattr(run_folder.os, "makedirs", no_space)
    assert await run_folder.save_run(console, rsp, workdir / "runs") is not None
    assert "error: could not write the extracted files to" in console.text()


# -- extracted files (code review 2026-12-27, findings 12 and 14) ---------------------------


def file_block(path: str, text: str) -> str:
    return f"**`{path}`**\n```python\n{text}\n```\n\n"


async def test_a_repeated_path_is_reported_and_the_last_one_kept(workdir: Path, console) -> None:
    content = file_block("a.py", "first") + file_block("b.py", "other") + file_block("./a.py", "second")
    rsp = RawPromptResponse(content=content, thinking="", tool_calls=[], message_history=[], stats=None)
    folder = await save_run(console, rsp, workdir / "runs")
    assert folder is not None and (folder / "files/a.py").read_text().strip() == "second"
    assert console.text().count("repeated:") == 1
    assert "repeated: ./a.py (replaces the earlier one)" in console.text()


async def test_init_py_keeps_its_underscores_in_both_lists(workdir: Path, console) -> None:
    from harness.task.task_logic import context_file_block_for_text_files
    from model.model import TextFile

    content = file_block("pkg/__init__.py", "x")
    rsp = RawPromptResponse(content=content, thinking="", tool_calls=[], message_history=[], stats=None)
    await save_run(console, rsp, workdir / "runs")
    assert "- pkg/__init__.py" in console.text()

    context_file_block_for_text_files(console, [TextFile("other/__init__.py", "x")])
    assert "other/__init__.py" in console.text()
