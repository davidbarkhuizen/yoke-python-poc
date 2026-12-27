import inspect
import math
import traceback
from collections.abc import Callable, Mapping
from typing import Any, get_type_hints

from ollama import Message

from markdown.display import TOOL_RULE, display_error, display_plain, display_rule, display_text_as_markdown
from markdown.render import dict_list_to_markdown_table
from model.model import Tool, ToolResult


def _error(console, message: str) -> ToolResult:
    display_error(console, message)
    return ToolResult(text=f"error: {message}", is_error=True)


def as_number(value: Any, whole: bool) -> int | float | None:
    """`value` as a finite number, whole if asked for, or None if it isn't one. `"3"` is 3; True is not 1."""
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            try:
                value = float(value)
            except ValueError:
                return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if whole:
            return int(value) if value.is_integer() else None
    return value


def with_numbers(function: Callable, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments, with those for `int` and `float` parameters made numbers. Raises TypeError if one isn't.

    Python's operators accept some strings, so `add("3", "4")` would give the model "34".
    """
    hints: dict[str, Any] = get_type_hints(function)
    checked: dict[str, Any] = dict(arguments)
    for name, value in arguments.items():
        if hints.get(name) not in (int, float):
            continue
        whole: bool = hints[name] is int
        number: int | float | None = as_number(value, whole)
        if number is None:
            raise TypeError(f"{name} must be a {'whole ' if whole else ''}number, not {value!r}")
        checked[name] = number
    return checked


async def call_tool(console, tools: list[Tool], tool_call: Message.ToolCall) -> ToolResult:
    """Run one tool call. Never raises for anything the model can send: failures come back as an error result."""

    target_tool_name: str = tool_call.function.name
    tool_call_arguments = tool_call.function.arguments
    if tool_call_arguments is None:
        tool_call_arguments = {}

    display_rule(console, TOOL_RULE)
    display_text_as_markdown(console, f"**{target_tool_name}**")

    if not isinstance(tool_call_arguments, Mapping):
        return _error(console, f"arguments for {target_tool_name} must be an object, got {tool_call_arguments!r}")

    if len(tool_call_arguments.keys()) > 0:
        display_text_as_markdown(console, dict_list_to_markdown_table([dict(tool_call_arguments)]))

    matching_tools = [tool for tool in tools if tool.name == target_tool_name]
    if len(matching_tools) == 0:
        available: str = ", ".join(sorted(tool.name for tool in tools)) or "none"
        return _error(console, f"no tool named {target_tool_name}; available: {available}")

    tool_fn = matching_tools[0].function

    try:
        inspect.signature(tool_fn).bind(**tool_call_arguments)
        checked_arguments: dict[str, Any] = with_numbers(tool_fn, tool_call_arguments)
    except TypeError as e:
        return _error(console, f"bad arguments for {target_tool_name}: {e}")

    try:
        tool_call_result = await tool_fn(**checked_arguments)
    except Exception as e:
        display_plain(console, traceback.format_exc())
        return _error(console, f"{target_tool_name} failed: {type(e).__name__}: {e}")

    text: str = tool_call_result if isinstance(tool_call_result, str) else str(tool_call_result)

    display_plain(console, f"-> {text}")
    display_rule(console, TOOL_RULE)

    return ToolResult(text=text)
