import asyncio
import errno
import traceback

import httpx
from ollama import ResponseError

from config import OllamaConfig
from harness.command.abstract import AbstractHarnessCommand
from harness.interrupt import uncancel_current_task
from markdown.display import COMMAND_RULE, display_error, display_plain, display_rule


def caused_by_errno(error: BaseException, number: int) -> bool:
    """Whether `error`, or anything in its chain of causes, is an OSError with errno `number`."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError) and current.errno == number:
            return True
        current = current.__cause__ or current.__context__
    return False


def request_error_message(error: BaseException, ollama: OllamaConfig) -> str | None:
    """The message for a connection or server error, or None for any other error.

    The one place that words these errors (finding 17, E1).
    """
    server: str = f"{ollama.host}:{ollama.port}"

    if isinstance(error, (ConnectionError, httpx.ConnectError, httpx.ConnectTimeout)):
        # list(), ps() and non-streaming chat() raise ConnectionError; a streamed chat raises
        # httpx.ConnectError; a connect timeout (client-timeout workplan, C3) is neither.
        return f"cannot reach ollama at {server}"
    if isinstance(error, httpx.ReadTimeout):
        # The read timeout is the backstop for a server that hangs (C4).
        return (
            f"no response from ollama at {server} for {ollama.read_timeout_s} s; "
            "for longer prompts, raise ollama.read_timeout_s"
        )
    if isinstance(error, httpx.TransportError):
        if caused_by_errno(error, errno.ETIMEDOUT):
            # TCP keepalive or the user timeout gave up: the server's machine stopped answering (C1, C6).
            return f"lost connection to ollama at {server}: no answer for {ollama.dead_server_after_s} s"
        return f"lost connection to ollama at {server}: {type(error).__name__}: {error}"
    if isinstance(error, ResponseError):
        return f"ollama: {error.error} (status {error.status_code})"
    return None


async def execute_harness_command(console, model: str, command: AbstractHarnessCommand, args_text: str) -> bool:
    """Run a command, and show whatever error ends it."""

    succeeded: bool = False
    try:
        succeeded = await command.execute(model, args_text)
    except (KeyboardInterrupt, asyncio.CancelledError):
        uncancel_current_task()
        display_plain(console, "cancelled")
    except Exception as e:
        message: str | None = request_error_message(e, command.config.ollama)
        if message is None:
            display_plain(console, "".join(traceback.format_exception(e)))
            message = f"{command.command} failed: {type(e).__name__}: {e}"
        display_error(console, message)

    display_rule(console, COMMAND_RULE)

    return succeeded
