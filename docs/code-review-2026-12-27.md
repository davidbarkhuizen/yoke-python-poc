# Code review — 2026-12-27

A second review of the whole of yoke-python-poc, at `083c986` (main, 2026-12-23), after the
fixes that followed [`code-review-2026-12-21.md`](code-review-2026-12-21.md). Scope:
everything under `src/`, the `yoke` launcher, `setup/`, the task prompts, the config
and the README.

Method:

- Every source file was read in full. The test suite passes (284 tests, Python 3.14.4,
  the pinned requirements).
- **(reproduced)**: seen by running the repo's code, with the tests' fake Ollama
  client where a server is needed.
- **(live)**: seen on jebel on 2026-12-27, Ollama 0.40.25, with
  `qwen3.6:35b-a3b_think-code`.
- **(source)**: read in the source of Ollama v0.40.25 or a pinned library, not run.
- **Prototyped** fixes were made in a scratch copy, where the existing 284 tests still
  passed. No new tests were written for them.

A separate agent then checked every finding and tried the fixes; its corrections are
included, and findings 13-15 are its own.

The review made no code changes. Line numbers refer to `083c986`.

**Status: every finding is fixed (2026-12-27).** Two parts are left open; see
[`handover.md`](handover.md).

| PR | Findings |
| --- | --- |
| #38 | 1, 8 |
| #39 | 2, 3, 6, 13 |
| #40 | 5, 15 |
| #41 | 7, 11 |
| #42 | 4, 9, 10, 12, 14 |

The rest of this document describes the code before the fixes.

## Summary

| # | Severity | Issue | Evidence | Fix |
| --- | --- | --- | --- | --- |
| 1 | High | The launcher exits 0 whatever Python returns, even when tests fail | reproduced | prototyped, except `install` |
| 2 | High | A raw-log write failure throws away the finished reply | reproduced | prototyped |
| 3 | High | Incomplete replies are reported as success | reproduced, live | prototyped |
| 4 | Low | Arithmetic tools give wrong answers for numbers sent as strings | reproduced; not seen live | prototyped |
| 5 | Medium | Misspelled config keys are ignored silently | reproduced | prototyped |
| 6 | Medium | One server error ends a dialog and loses its history | reproduced | prototyped |
| 7 | Medium | The model's thinking is dropped between tool rounds | reproduced, live | history part prototyped |
| 8 | Medium | The launcher only works from the repo root, and `clean` acts on the current folder | reproduced | prototyped |
| 9 | Low | The Raspberry Pi setup can't write its override file | redirect reproduced | proposed |
| 10 | Low | The reload note misses untagged model names | reproduced | prototyped |
| 11 | Medium | A conversation longer than the context loses its oldest messages silently | live, source | proposed |
| 12 | Low | Smaller items | see below | proposed |
| 13 | Medium | A failed save ends a dialog and loses its history | reproduced | proposed |
| 14 | Low | `__init__.py` is shown as `init.py` | reproduced | proposed |
| 15 | Low | Some unusable config files give a traceback instead of one line | reproduced | proposed |

## High

### 1. The launcher exits 0 whatever Python returns (reproduced)

`yoke_test` (`yoke:22-26`) and `yoke_harness` (`yoke:28-32`) end with `deactivate`, so
the script's exit status is `deactivate`'s, not Python's:

| Command | Exit status now | Should be |
| --- | --- | --- |
| `./yoke test` with a failing test | 0 | 1 |
| `./yoke --config nope.json` | 0 | 2 |
| `./yoke install` when `pip` fails | 0 | non-zero |

`main()` in `src/entrypoint.py` returns 2 for a bad config, 130 for Ctrl-C and 1 for a
crash; all of them are lost. So `./yoke test && git push` pushes with failing tests.
CI is not affected: it runs `python -m pytest` directly (`.github/workflows/test.yml`).

**Fix:** remove `deactivate` from both functions. The launcher runs in its own
process, so there is nothing to restore. Also stop when activation fails:
`source .venv/bin/activate || return`. In `yoke_install`, stop at the first failing
step.

**Tests to add** (`tests/test_launcher.py`): with a stub `python` that exits 3,
`./yoke test`, `./yoke --config x` and `./yoke install` don't exit 0. For `install`,
also stub `python3` so that it writes a fake `.venv/bin/activate`; otherwise it builds
a real environment, which hides the stub, and `pip` goes to the network.

### 2. A raw-log write failure throws away the finished reply (reproduced)

`prompt()` calls `raw_log.write(...)` inside its `finally` (`src/harness/tether.py:204`).
If that raises, the exception replaces the result, and the caller never reaches
`save_run`. With a log folder that can't be created:

- a complete reply was streamed, then `error: ? failed: FileExistsError`, and no
  `output.md` was written
- with an unreachable server, the log error hid `cannot reach ollama at ...`
- after a cancel, the log error replaced `cancelled`

A full disk or a read-only log folder would take the same path, though a full disk
would probably stop `save_run` too. At about 4 tokens/s on jebel, a lost reply can
mean many minutes of work. It is on screen, but not saved.

**Fix:** catch `OSError` around the call and show
`warning: could not write the raw log: ...`. The log is a diagnostic aid and shouldn't
decide whether a run succeeds.

**Tests to add** (`tests/test_run_folder.py`): with an unwritable log folder, a reply
is still saved, a connection error is still reported as such, and a cancel still says
`cancelled`.

### 3. Incomplete replies are reported as success (reproduced, live)

Two cases end with a normal-looking run and a successful command:

- **Cut off by a limit.** Ollama ends the stream with `done_reason: "length"`. The
  value is stored in `stats.json` (`src/harness/tether.py:77`), but nothing reads it.
  Live: `num_predict: 12` gave `done_reason: "length"` after `1 2 3 4 5 6`.
- **The stream ends with no `done` chunk.** `rsp_stats` stays `None`
  (`src/harness/tether.py:209`), so no stats are shown, no `stats.json` is written, and
  the reply still counts as complete. `ollama` 0.6.5 doesn't detect this either: its
  stream loop just ends. The handover already plans to take the upstream fix
  (`ollama-python` #827) when it is released.

It matters most for `write-code`. A cut-off reply loses its last files. A file cut in
the middle is reported as `unterminated:`, but one cut between files gives no sign at
all.

**Fix:** after the stats lines, show one line:

- `warning: the reply was cut off (length)`
- `warning: the stream ended without a final chunk; the reply may be incomplete`

Also mark the run failed and still save it (decided, Q1), as a run at the tool-round
limit already is. Set `failed` on the last response, after the tool loop in
`prompt_and_handle_tool_calls`: the loop stops at a failed response, so setting it
earlier would leave that round's tool calls unanswered in the history. `failed` only
sets the command's return value, which nothing shows, so the warning line is what the
user sees.

**The upstream fix changes the second case.** With #827 the client raises
`ResponseError` when the stream closes without `done`, so this check no longer runs and
the partial reply isn't saved. The upgrade PR must catch that error in `prompt` and
treat it as this case: warn, mark failed, save. It needs its own test.

**Tests to add** (`tests/test_tether.py`): one per case, each saved and marked
failed; neither the line nor the mark for `done_reason: "stop"`; a cut-off round with
tool calls still gets them answered.

## Medium

### 5. Misspelled config keys are ignored silently (reproduced)

`from_dict` is called without `strict` (`src/config.py:81`,
`src/request_settings.py:83`), and dacite then drops keys it doesn't know. This config
loads with no message, and every setting in it does nothing:

```json
{
  "ollama": { "read_timeout": 5 },
  "models": { "*": { "numctx": 8192, "temperature": 0.1 } },
  "harnes": {}
}
```

The likeliest mistake is putting `temperature` beside `num_ctx` instead of inside
`options`. A task's `settings.json` has the same gap. An unknown name *inside*
`options` does get a warning (K2 of the request-settings workplan), so the two places
behave differently.

**Fix:** warn and carry on (decided, Q2), as K2 does for unknown option names. After
loading, compare the JSON's keys with the dataclass fields at each level: the top
level, each section, each model entry, and a task's `settings.json`. The messages go
through the existing warning lines, so the config above would give:

```
warning: my.config.json: unknown key harnes; it has no effect
warning: my.config.json: ollama: unknown key read_timeout; it has no effect
warning: my.config.json: models['*']: unknown key numctx; it has no effect
warning: my.config.json: models['*']: unknown key temperature; it has no effect
```

dacite's own `Config(strict=True)` is not suitable: it raises, and names only one level
at a time. The shipped `yoke.config.json` gives no warnings.

**Tests to add:** an unknown key at the top level, in a section, in a model entry
(`tests/test_config.py`), and in a task's `settings.json`
(`tests/test_request_settings.py`).

### 6. One server error ends a dialog and loses its history (reproduced)

In `src/harness/command/commands/dialog.py:66`, only Ctrl-C is handled per turn. Any
other error leaves `execute` and reaches `execute_harness_command`, which prints it and
returns to the main prompt. The conversation is gone from memory. In the reproduction,
turn 2 of 3 got a 500, and turn 3 was never read.

A timeout, a short network loss or a server restart all do this. The README describes
the behaviour for Ctrl-C ("the history stays as it was before it") but doesn't mention
errors. Earlier turns are still on disk under `user/dialog/`, but can't be loaded back.

**Fix:** move the connection and server error messages out of
`execute_harness_command` into a function both callers use, and have the dialog loop
show the message and carry on, as it does after a cancel. There would still be one
place that words these errors (E1). Other exceptions should still end the command,
except a failed save (finding 13).

**Tests to add** (`tests/test_runloop.py`): a `ResponseError` and a connection error in
turn 2; turn 3's request carries turn 1's history and nothing from turn 2.

### 7. The model's thinking is dropped between tool rounds (reproduced, live)

`new_raw_prompt_response` builds the assistant message from the content and tool calls
only (`src/harness/tether.py:122-128`). This has two effects.

**The next round doesn't see it.** Ollama's
[tool-calling guide](https://docs.ollama.com/capabilities/tool-calling) says to gather
`thinking`, `content` and `tool_calls`, and to return them with the tool results. The
server's Qwen 3.5 renderer, which the default model uses, writes that thinking into the
prompt for messages after the last user message. Without it, it writes an empty
`<think>` block (source: `model/renderers/qwen35.go`). Prompt sizes for the same
history, live:

| History | Without thinking | With thinking |
| --- | --- | --- |
| in a tool loop, `think: true` | 448 tokens | 609 tokens |
| in a tool loop, `think: false` | 446 | 446 |
| a later turn, after a new user message, `think: true` | 457 | 457 |

So it is used within a tool loop. For the default model the server leaves it out of
later turns, so a long dialog doesn't grow. Other renderers differ: Qwen 3.8's writes
earlier thinking into every turn, so there a dialog does grow (source). The effect on
answer quality was not measured. The cost is more prompt tokens in each tool round.

**`thinking.md` holds only the last round's.** Earlier rounds' thinking, and any text
sent alongside a tool call, are missing from `thinking.md` and `output.md`. That text
is in `message_history.json`; the thinking is only in the raw log.

**Fix:** add `thinking` to the assistant message when there is any. `ollama` 0.6.5's
`Message` has the field. That also puts it in `message_history.json`, which may be
enough for the second effect.

**Tests to add** (`tests/test_tether.py`): round 2's request carries round 1's
thinking; a reply without thinking adds no key.

### 8. The launcher only works from the repo root (reproduced)

Every path in `yoke` is relative to the current folder:

- Started from elsewhere, activation fails, and the script goes on with whatever
  `python` is on the `PATH`.
- `yoke clean` deletes `__pycache__` and `.pytest_cache` under **the current folder**,
  whatever it is. Run in an unrelated folder, it removed that folder's `__pycache__`.
  Those are only caches, but it isn't what the command says it does.

**Fix:** start the script with `cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1`.
Three consequences:

- a relative `--config` path is then read from the repo root, not from where the
  command was typed; the README should say so,
  and its line 49 ("in the working directory") needs changing
- paths given to `./yoke test` are read from the repo root too
- a symlink to `yoke` from a `bin` folder still won't work, unless the link is
  resolved first (`readlink -f`, not on older macOS)

**Tests to add** (`tests/test_launcher.py`): start the harness from another folder;
`clean` run from another folder leaves that folder alone.

### 11. A conversation longer than the context loses its oldest messages silently (live, source)

When a chat doesn't fit in `num_ctx`, Ollama removes messages from the front until it
does, keeping system messages and the last message (source: `server/prompt.go`,
`chatPrompt`). The only trace is a debug line in the server's own log. yoke-python-poc doesn't
notice either. Live, with `num_ctx` 2048:

| Request | Result |
| --- | --- |
| a dialog of about 2,300 tokens; its first message gives a number, its last asks for it | 1,178 prompt tokens evaluated; the model answered `unknown`; no error |
| one user message of about 2,300 tokens | HTTP 400, `the prompt is longer than the context length currently available to the model; ...` |

The token totals are estimates from the prompt's word count.

- **`dialog`:** a long conversation starts forgetting its beginning with no sign of it.
- **Tool loops:** the user's question is one of the oldest messages, so a large tool
  result can push it out. `search_internet` returns the whole DuckDuckGo JSON, with no
  size limit. (Follows from the source; not tried live.)
- **Tasks** are safe with the default model: a system prompt and one user message can't
  be shortened this way, so the request fails with the 400 and the harness shows it as
  an `ollama:` error. For models without a vision part, the server can instead cut the
  middle or start out of a prompt that is too long (source: `llm/llama_server.go`,
  `completionPromptForRequest`). This was not tried live.

**Fix (not prototyped):** after each reply, compare `prompt_eval_count + eval_count`
with the loaded context, which `ps` reports as `context_length`, and show a line when
it passes about 80%, e.g. `context: 27,900 of 32,768 tokens used; older messages will
be dropped when it is full`. In a dialog, suggest `!new`.

This warns in time only when the context fills gradually. One large message or tool
result can push messages out with no warning, because the count is taken after the
server has dropped them; in the example above it would be 58% of the context. So also
limit the size of tool results, `search_internet`'s first.

`ollama` 0.6.5's `chat()` has no `truncate` parameter, so yoke-python-poc can't ask the server to
refuse instead.

**Tests to add:** the line appears above the threshold and not below it; nothing is
shown when `ps` can't be read.

### 13. A failed save ends a dialog and loses its history (reproduced)

`save_run` calls `new_run_folder` (`src/harness/run_folder.py:76`) before its `try`, so
an error creating the folder isn't caught. With a `user/dialog` that can't be created,
the first reply was shown, then `error: dialog failed: NotADirectoryError`. The reply
wasn't saved and the next line of input was never read. Errors writing the files
inside the folder are already reported without ending the dialog.

**Fix:** catch `OSError` from `new_run_folder` too, report it with `display_error`, and
carry on. `save_run` then has no folder to return, so its return type becomes
`Path | None`.

**Tests to add** (`tests/test_run_folder.py`): with an uncreatable folder, a dialog
shows the error and its second turn still carries the first.

## Low

### 4. Arithmetic tools and numbers sent as strings (reproduced; not seen live)

`call_tool` checks argument names, not types (`src/harness/tool/tool_logic.py:41-47`),
and Python's operators accept some strings:

| Call | Result now |
| --- | --- |
| `add("3", "4")` | `34` |
| `multiply(2, "3")` | `33` |
| `subtract("3", "1")` | an error, which the model can recover from |

The first two reach the model as valid results.

**The default model doesn't trigger this.** Ollama's parser for it converts each
argument to the type in the tool's schema (source:
`model/parsers/qwen3coder.go`, `parseTypedToolValue`). Live, a prompt that explicitly
asked for `x="3"` and `y="4"` as strings arrived as the numbers 3 and 4. A value that
isn't a number still arrives as text. What remains exposed is `call-tool`, and any
model whose parser doesn't convert; none was tested.

**Fix:** in `call_tool`, for parameters annotated `int` or `float`, turn a numeric
string into a number, and answer anything else with
`bad arguments for add: x must be a number, not 'three'`. Pydantic's `validate_call`
would also work and is already installed, but it turns `add(1, 2)` from `3` into `3.0`
and accepts `true` as 1.

**Tests to add** (`tests/test_tool_logic.py`): the three calls above, a non-number, a
boolean, and whole numbers staying whole.

### 9. The Raspberry Pi setup can't write its override file

`setup/ollama/rpi5/setup-ollama-rpi5` runs
`sudo cat ollama-systemd-service.conf >> /etc/systemd/system/ollama.service.d/override.conf`.
The shell opens the file for `>>` before `sudo` starts, as the ordinary user, so it is
refused. (The same kind of redirect was reproduced on a read-only folder; the script
itself was not run.) The script has no `set -e`, so it carries on, and Ollama runs
without the memory limits. Run as root it works, but each run appends the settings again.

**Fix:** `sudo cp ollama-systemd-service.conf /etc/systemd/system/ollama.service.d/override.conf`,
and `set -e` at the top. The source path is relative too, so the script must be run from
its own folder.

### 10. The reload note misses untagged model names (reproduced)

`loaded_context` (`src/harness/model_check.py:93`) compares names exactly. With
`foo:latest` loaded at 8192 and a request for 16384, `foo:latest` gets the "server
reloads the model first" note and `foo` gets nothing. `waiting.py` already treats the
two names as one (`_names`, line 44). `use-model` always sets the full name, so this
only affects an untagged `ollama.default_model`.

**Fix:** use one shared function in `waiting.py`, `model_check.py`,
`settings_for_model` and `match_model_name`, which each have
their own version of the rule. It must return the names in order, the exact one first:
`settings_for_model` relies on the exact entry winning, and `_names` returns a set.

**Tests to add** (`tests/test_request_settings.py`): the note appears for `foo` when
`foo:latest` is loaded.

### 14. `__init__.py` is shown as `init.py` (reproduced)

File paths are printed as markdown, which reads the double underscores as bold:
`pkg/__init__.py` appears as `pkg/init.py` in the list of extracted files
(`src/harness/run_folder.py:106`) and in the table of input files
(`src/harness/task/task_logic.py:24`). The files themselves, and the prompt, are right.

**Fix:** `display_plain` for the list, and inline code for the path in the table.

**Tests to add:** `__init__.py` appears unchanged in both places.

### 15. Some unusable config files give a traceback (reproduced)

The README promises one line for an invalid config file. Naming a folder with `--config`
gives an `IsADirectoryError` traceback, and a file that isn't UTF-8 a
`UnicodeDecodeError` one (`src/config.py:71-75`). A task's `settings.json` that isn't
UTF-8 does the same (`src/request_settings.py:111-116`).

**Fix:** turn `OSError` and `UnicodeDecodeError` into the existing one-line errors,
keeping `FileNotFoundError` separate, since it means something else in both places.

**Tests to add** (`tests/test_config.py`, `tests/test_request_settings.py`): a folder,
and a file that isn't UTF-8.

### 12. Smaller items

- **Extra words after `!` are ignored** (`src/harness/command/commands/task.py:24`):
  `! task spec extra words` runs and drops the rest. `use-model` refuses extra words;
  do the same. (reproduced)
- **A repeated file path overwrites silently** (`src/harness/run_folder.py:50`): when a
  reply holds `a.py` twice, only the second survives, with no message. Report it, as
  `refused:` and `failed:` are. (reproduced)
- **`num_ctx` below 2048 gives false messages** (`src/harness/model_check.py:122`,
  `src/harness/waiting.py:58`). Ollama raises `num_ctx` to at least 2048 for multimodal
  models (source: `server/sched.go`), and the default model is one: a request for 1024
  loaded 2048 (live). yoke-python-poc compares the two numbers exactly, so every request gets the
  "server reloads the model first" note, and the waiting line says "loading the model"
  the whole time (reproduced with the fake client). A `num_ctx` above the model's
  maximum should do the same, since the server lowers it (source: `effectiveContext`).
  Fix: compare with the value the server will use: at least 2048 for a model with the
  `vision` capability, and at most the model's maximum. `check_request` already reads
  `show`, which has both; `phase_from_ps` needs the adjusted number passed in.
  (not prototyped)
- **`think: "max"` is refused** (`src/request_settings.py:18`). Ollama 0.40.25 accepts
  `"max"` as well as `"low"`, `"medium"` and `"high"` for models that don't declare
  their own levels (source: `api/types.go`, `ValidateLegacyThinking`). It makes no
  difference for the default model, which only knows on and off. Qwen 3.8 also has
  `"xhigh"`, which yoke-python-poc refuses too. Allowing more levels changes K5 of the
  request-settings workplan and README line 96.
- **`query_llm` failures look like results**
  (`src/harness/tool/tools/query/llm/tool.py:53`): it returns the error as text, so
  `call-tool` reports success and the text lacks the `error:` prefix the README
  promises. Raise instead, keeping the service URL in the message; `call_tool` turns it
  into an error result, though it also prints a traceback. (reproduced)
- **README, line 28:** the `arp-scan` requirement is stranded below the paragraphs
  about the default model. It belongs in the list under "Requirements".
- **`src/markdown/display.py:9-12`:** the docstring "Around a tool call" belongs to
  `TOOL_RULE`, but now follows `THINKING_RULE`.

## Owner decisions (2026-12-27)

- **Q1 (finding 3).** Should an incomplete reply only warn, or also mark the run
  failed? **Decided: warn, mark it failed, and still save it.**
- **Q2 (finding 5).** Should an unknown config key stop the harness, or only warn?
  **Decided: only warn.** The harness starts, and the key has no effect.

## Suggested order of work

1. **Launcher:** 1 and 8 together, since they change the same lines.
2. **Don't lose or misreport work:** 2, 3, 6 and 13.
3. **Config:** 5 and 15.
4. **Model behaviour:** 7 and 11. Measure 7 on jebel with a few multi-step questions
   before and after.
5. **The rest:** 4, 9, 10, 12 and 14.

## Not checked

- The setup scripts were read, not run.
- Only the default model was tried live.
- No long run was made on jebel: the live checks used short prompts and small
  `num_predict` limits.
