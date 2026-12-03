# mini-claude

A tiny Claude-Code-style agent harness for **local models**, in one Python file.
By default it runs the model in-process with **Apple MLX**: no server and no llama.cpp.

```
you ──► mini_claude.py (agent loop + tools + permissions) ──► MLX ──► 4-bit model on your Mac's GPU
```

## macOS app

`MiniClaude.app` is a native SwiftUI chat app. It has:
- a sidebar with your saved chats,
- live streaming replies,
- tool cards you can expand,
- Allow / Always allow / Deny buttons before edits and commands,
- a Stop button (⌘.),
- a working-folder picker (⌘O),
- **file attachments** (⌘U): use the paperclip, drag files into the window, drop them on the Dock icon, or use Open With → Mini Claude. Text, code and PDF files work. Images don't work yet, because the default model is text-only.
- a **built-in terminal** (⌃\` or the terminal button, next to the browser): run commands in the working
  folder (`cd` carries over, ↑/↓ history, ▶ Run, Stop, Clear). Commands the assistant runs with `bash` show up
  there live with a "Claude" badge. **Add to chat** attaches the last command's output to your next message.
  It is not a full-screen TTY, so programs like vim or top won't draw,
- a **built-in browser** (⇧⌘B or the 🌐 button): you can browse in it, and the assistant can use `browser_open` (open a page or search) and `browser_read` (read the page you have open),
- Settings (⌘,) for the model and auto-approve.

```bash
./build_app.sh                 # builds MiniClaude.app in this folder
open MiniClaude.app            # or drag it to /Applications
```

`build_app.sh` copies the engine (`*.py`) and its own Python runtime to
`~/Library/Application Support/MiniClaude/runtime`, and the app runs it from there. Run `./build_app.sh` again
after changing any `.py` file.

> Why not from this folder? macOS protects `~/Documents`. A freshly built app has to ask for access, and while that
> (often hidden) prompt waits, Python freezes at startup. That was the "Starting engine…" hang.

**Models:** Settings → Model (or click the model name in the message box, or the profile button at the bottom left):
- *On this Mac*: every downloaded model, with size and warnings ("too big", "no tool support"). Click **Use**.
- **Locate Model…**: pick a model folder anywhere. A parent folder or a Hugging Face cache folder also works.
  `.gguf` files get a clear "not supported, get the mlx-community version" message.
- *Get a model*: recommended models with **Download & Use**, showing progress ("3.2 of 8.3 GB (38%)"), or type any
  Hugging Face name. If a new model fails to load, the previous one comes back.

**GGUF models** (`.gguf` files) run through **llama.cpp** (`brew install llama.cpp`). Pick the file with Locate Model…
or click **Use** (GGUF files in `~/.cache/huggingface/hub/` are listed automatically). The engine starts `llama-server`
with automatic memory fitting: when the model is bigger than the GPU budget, MoE experts are placed on the CPU. It
stops the server when you switch models or quit the app (and cleans up a leftover one after a crash).
Log: `~/Library/Logs/MiniClaude-llama.log`.

Tested on a 16 GB M-series Mac with *Huihui Ornith 1.5 35B A3B* (Q2_K, 12.7 GB): starts in ~15 s, about
140 tok/s reading the prompt and 14 tok/s writing, with a 16K context. Tool calls and file edits work.
- Chats and settings are saved in `~/Library/Application Support/MiniClaude/`.
- The engine log is at `~/Library/Logs/MiniClaude-engine.log`.

```
MiniClaude.app (SwiftUI) ──JSON lines──► engine.py ──► mini_claude.py (agent + tools) ──► MLX model
```

## How it works

1. You type a request.
2. The harness renders the conversation and the **tool schemas** with the model's chat template.
3. If the model writes `<tool_call>{...}</tool_call>`, the harness runs that tool, asks you first for risky ones, adds the result and goes back to step 2.
4. When the model answers with no tool call, the turn ends.

The KV cache is reused between steps, so each step only processes new tokens.

Tools: `read_file`, `write_file`*, `edit_file`*, `list_dir`, `grep`, `glob`, `bash`*, `todo_write`, `web_search`, `web_fetch` (* = asks permission), plus `browser_open` / `browser_read` in the app.
Add your own with the `@tool(...)` decorator in `mini_claude.py`.

If an `AGENT.md` or `CLAUDE.md` file is in the folder you run it from, its contents are added to the system prompt.

## Harness guards (`guards.py`)

Small local models make mistakes. The harness catches the common ones:

| Guard | What it does |
|---|---|
| Argument repair | Fixes broken JSON (trailing commas, code fences, `'single quotes'`), wrong names (`file_path` → `path`, `cmd` → `command`) and string numbers |
| Tool name repair | `run`/`shell` → `bash`, `cat` → `read_file`, `ls` → `list_dir`, typos |
| Tolerant parser | Accepts tool calls with a missing `</tool_call>`, a `parameters` key, or bare JSON |
| Command safety | Blocks catastrophic commands (`rm -rf ~`, `mkfs`, `dd of=/dev/…`, shutdown). `sudo`, `rm -r`, `git push`, `curl \| sh` and others **always ask, even with auto-approve** |
| Workspace guard | Writes outside the working folder always ask |
| Claim check | If you asked for a change and the model says "done" / "kar diya" without a successful edit, it is told to actually do it |
| Loop guard | Blocks repeating the exact same call when nothing has changed |
| Empty reply retry | If the model says nothing, it gets one more try |
| Project overview | Each chat starts with an auto overview of the folder: project type (Unity version, Node, Python, Xcode, Gradle…), git branch/changes/last commits, file types, a 2-level tree without build/cache folders, and the start of the README (`project.py`) |
| Context budget + summaries | When a chat gets too long, old tool results are shortened first, then the oldest turns are **summarized by the model** (decisions, files, open tasks) instead of being lost. If summarizing fails, they are dropped |
| Context meter + size | The app shows how full the context is ("42% · 32K" next to the model name). Click it, or open Settings → Context size, to pick Auto / 8K / 16K / 32K / 64K / 128K. Sizes that don't fit in RAM (KV cache, worked out from the model's config) or that are beyond the model's own maximum are greyed out with the reason. Terminal: `--context 32k` |
| Step budget | At 12 steps the model is told to wrap up. At the limit, tools are turned off and it must answer with what it found, so you always get an answer |
| Generated files | Unity `.unity/.prefab/.asset…` files are read only 60 lines at a time; `.meta` files are hidden from searches |
| Helpful errors | File not found → similar file names; `edit_file` miss → the closest lines; `glob` miss → similar files |
| Safe `bash` | On timeout the whole process group is killed |
| Read before edit | A file must be read (current version) before `edit_file`/`write_file` can change it |
| Plan check | `todo_write` checklist for multi-step work. The model can't stop with unfinished items |
| Search check | Questions about current things (president, prices, "latest", "aaj"…) must use `web_search`, not memory |
| Rejected answers hidden | When a check sends the model back, its wrong first answer is removed from the chat |
| Checkpoints + Undo | Every file is backed up before the assistant changes it. **Undo** button in the app, `/undo` in the terminal (bash changes are not tracked) |
| Syntax check | After each write/edit: Python, JSON, JS and shell are parsed. C#, Swift, Java, Kotlin, C/C++, TS and Go get a bracket check. Problems go back to the model |
| Repetition stop | Generation stops when the model loops ("the the the…"); it is asked for a short answer instead |
| Cut-off continue | A reply that hit the length limit is continued |
| Prompt-injection guard | Web content is wrapped as untrusted, instruction-like text is flagged, and after reading the web every risky tool asks, even with auto-approve |
| Sensitive files | `.env`, `.git/`, `~/.ssh`, keys and shell profiles always ask before being changed |
| Source check | Links in an answer must come from a search or page in the chat. Made-up links get the answer sent back |
| Memory | `remember` saves facts across chats (editable in Settings → Memory, `/memory` in the terminal). If the model says "yaad rakha" without saving, it's sent back, and as a last resort your own words are saved |
| Model size guard | The app refuses models too big for your RAM (e.g. 32B ≈ 18 GB on a 16 GB Mac) instead of freezing |

Run the tests (fake model, about 1 second):

```bash
.venv/bin/python -m unittest discover tests -v
```

## Setup (Apple Silicon)

MLX needs Python 3.10–3.13:

```bash
cd mini-claude
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python mlx-lm
```

## Run

From any project folder:

```bash
~/Documents/GitHubProjects/mini-claude/.venv/bin/python ~/Documents/GitHubProjects/mini-claude/mini_claude.py
```

The default model is `mlx-community/Qwen3-4B-Instruct-2507-4bit` (~2.3 GB, downloaded on first run).
On an M-series Mac with 16 GB it runs at about 60 tok/s.

Options:
- `--model <hf-repo or folder>`: any MLX model, e.g. `mlx-community/Qwen3-8B-4bit`
- `--temperature`, `--max-tokens`
- `--yolo`: don't ask before risky tools
- `-p "prompt"`: one-shot, non-interactive
- `--backend server --url http://127.0.0.1:8080`: use any OpenAI-compatible server instead

Commands inside: `/clear`, `/tools`, `/yolo`, `/exit`. Ctrl-C stops a reply.

## Models

MLX uses its own format (4-bit safetensors), not `.gguf`. Thousands of ready models are on Hugging Face under **mlx-community**. Pick ones with tool-calling support:

| Model | Size | Notes |
|---|---|---|
| Qwen3-4B-Instruct-2507-4bit | ~2.3 GB | default, fast, good tool use |
| Qwen3-8B-4bit | ~4.6 GB | smarter, shows its thinking |
| Qwen2.5-Coder-7B-Instruct-4bit | ~4.3 GB | coding focus |
