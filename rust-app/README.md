# LocalPilot (Rust / egui)

Cross-platform desktop client for the mini-claude harness. It runs the same Python engine
(`engine.py`, JSON lines over stdin/stdout) as the macOS SwiftUI app, so every harness feature
(tools, guards, remote servers over SSH, memory, checkpoints) works here too.

## Features
- Chats sidebar, markdown answers, folded tool steps, permission buttons, plan card, error banner
- Message box: Return to send, attach files, working folder, auto-approve, context meter, model menu, Stop
- **Settings** (⚙ or ⌘/Ctrl+,): servers on your network (Connect to a Server over SSH), models on this
  computer, Locate model folder / GGUF file, downloads, context size, memory, permissions, folder
- **Terminal** (`>_ Terminal` or Ctrl+\`): a real terminal (PTY via portable-pty, screen via vt100), so
  vim/top/htop work; Ctrl+C, arrows, paste, mouse-wheel scrollback. A second tab shows the commands the
  assistant ran with `bash`. **Add to chat** attaches the terminal text to your next message.

## Build
```bash
cargo build --release          # binary: target/release/localpilot
./bundle_mac.sh                # macOS: LocalPilot.app (bundle id, Local Network text)
```
The engine is looked up in `~/Library/Application Support/MiniClaude/runtime` on macOS (installed by
`../build_app.sh`) or `<data dir>/localpilot/runtime` elsewhere; override with `LOCALPILOT_ENGINE_DIR`.

## Not yet
Browser panel, undo bar, and Windows/Linux installers that bundle the engine.
