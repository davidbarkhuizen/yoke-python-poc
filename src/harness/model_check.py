"""What the harness says about a request's settings (request-settings workplan, K5, K7, K10).

- `settings_line`: one line naming the settings in effect and where they come from.
- `check_request`: before a request goes out, warn if `num_ctx` exceeds the model's
  maximum context, or `think` is on for a model without the `thinking` capability, and
  say when a `num_ctx` different from the loaded one will make the server reload the
  model. These are warnings and notes: the request still goes out, and the server decides.
- `check_context`: after a reply, say when the conversation has used most of the context.

The model's details (`show`) are read once per model per session and each warning is
shown once: that cache is module state, like the raw log's, and `reset()` clears it.
"""

import asyncio
import json
from dataclasses import dataclass

import httpx
from ollama import AsyncClient, ResponseError
from rich.console import Console

from markdown.display import display_plain
from model.model import PromptStats
from request_settings import RequestSettings, names_of_model

THINKING_CAPABILITY: str = "thinking"
VISION_CAPABILITY: str = "vision"
MIN_VISION_CONTEXT: int = 2048
"""Ollama raises a smaller `num_ctx` to this for a multimodal model."""

# Connection and server errors while gathering details: the checks are skipped, and the
# request itself reports the problem through the one error handler.
DETAIL_ERRORS: tuple[type[BaseException], ...] = (ConnectionError, httpx.HTTPError, ResponseError)


@dataclass(frozen=True)
class ModelDetails:
    max_context: int | None
    capabilities: frozenset[str]


_details: dict[str, ModelDetails] = {}
_shown: set[str] = set()


def reset() -> None:
    _details.clear()
    _shown.clear()


def describe_settings(settings: RequestSettings) -> str:
    """`num_ctx 8192, think false, temperature 0.6`, or `none set` when nothing is."""
    parts: list[str] = []
    if settings.num_ctx is not None:
        parts.append(f"num_ctx {settings.num_ctx}")
    if settings.think is not None:
        parts.append(f"think {json.dumps(settings.think)}")
    parts.extend(f"{name} {json.dumps(value)}" for name, value in sorted(settings.options.items()))
    return ", ".join(parts) if parts else "none set"


def settings_line(model: str, settings: RequestSettings, source: str = "config") -> str:
    """The settings `model` is sent with, and where they come from; `server defaults` when none are set."""
    where: str = "server defaults" if settings.is_empty() else source
    return f"settings for {model}: {describe_settings(settings)} ({where})"


def max_context_from_model_info(model_info: dict | None) -> int | None:
    """The `<architecture>.context_length` entry of `show()`'s model info, if there is one."""
    for key, value in (model_info or {}).items():
        if key.endswith(".context_length") and isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


async def model_details(client: AsyncClient, model: str) -> ModelDetails | None:
    """The model's maximum context and capabilities, read once per session; None if they can't be read."""
    if model in _details:
        return _details[model]
    try:
        shown = await client.show(model)
    except DETAIL_ERRORS:
        return None
    details = ModelDetails(
        max_context=max_context_from_model_info(dict(shown.modelinfo or {})),
        capabilities=frozenset(shown.capabilities or []),
    )
    _details[model] = details
    return details


async def loaded_context(client: AsyncClient, model: str) -> int | None:
    """The context the model is loaded with now, or None if it isn't loaded (or that can't be read)."""
    try:
        running = await client.ps()
    except DETAIL_ERRORS:
        return None
    names: list[str] = names_of_model(model)
    for m in running.models:
        if m.model in names or m.name in names:
            return m.context_length
    return None


def effective_context(num_ctx: int, details: ModelDetails | None) -> int:
    """The context the server will load for `num_ctx`: raised to its minimum, or lowered to the model's maximum."""
    if details is None:
        return num_ctx
    if VISION_CAPABILITY in details.capabilities:
        num_ctx = max(num_ctx, MIN_VISION_CONTEXT)
    if details.max_context is not None:
        num_ctx = min(num_ctx, details.max_context)
    return num_ctx


def _show_once(console: Console, text: str) -> None:
    if text not in _shown:
        _shown.add(text)
        display_plain(console, text)


async def check_request(console: Console, client: AsyncClient, model: str, settings: RequestSettings) -> None:
    """Warn about settings the model can't honour, and say when the model will reload (K5, K10)."""
    thinking_asked: bool = settings.think is not None and settings.think is not False
    if settings.num_ctx is None and not thinking_asked:
        return  # nothing set that the model could contradict; no calls to the server

    details: ModelDetails | None = await model_details(client, model)
    if details is not None:
        if settings.num_ctx is not None and details.max_context is not None and settings.num_ctx > details.max_context:
            _show_once(
                console,
                f"warning: num_ctx {settings.num_ctx} is above {model}'s maximum context, {details.max_context}",
            )
        if thinking_asked and THINKING_CAPABILITY not in details.capabilities:
            _show_once(console, f"warning: think is set, but {model} does not list the thinking capability")

    if settings.num_ctx is not None:
        loaded: int | None = await loaded_context(client, model)
        if loaded is not None and loaded != effective_context(settings.num_ctx, details):
            display_plain(
                console,
                f"note: {model} is loaded with num_ctx {loaded}; this request asks for {settings.num_ctx}, "
                "so the server reloads the model first",
            )


CONTEXT_NEARLY_FULL: float = 0.8
CONTEXT_CHECK_TIMEOUT_S: float = 5.0
"""A server that stops answering must not hold up a reply that is already here."""


async def check_context(console: Console, client: AsyncClient, model: str, stats: PromptStats | None) -> bool:
    """Say when a conversation has used most of the context, and return whether it has.

    When it is full, Ollama drops the oldest messages and says nothing (code review
    2026-12-27, finding 11). This can't warn of a single message that is large enough to
    push others out: the counts are taken after the server has dropped them.
    """
    if stats is None:
        return False
    try:
        context: int | None = await asyncio.wait_for(loaded_context(client, model), CONTEXT_CHECK_TIMEOUT_S)
    except asyncio.TimeoutError:
        return False

    used: int = stats.prompt_eval_count + stats.eval_count
    if not context or used < CONTEXT_NEARLY_FULL * context:
        return False
    display_plain(
        console, f"context: {used:,} of {context:,} tokens used; older messages will be dropped when it is full"
    )
    return True
