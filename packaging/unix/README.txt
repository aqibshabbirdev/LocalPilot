LocalPilot for Linux
====================

Run ./localpilot. Keep the "engine" folder next to it: it holds the assistant's engine and its own
copy of Python, so nothing else needs installing to start.

Models
------
- A model on another computer (Ollama or llama.cpp): Settings > Models > Connect to a Server.
  It connects over SSH, so set up the host in ~/.ssh/config and make sure "ssh <host>" works
  in a terminal without a password prompt (use a key).
- A GGUF file on this PC: install llama.cpp and put llama-server on your PATH,
  then Settings > Models > Locate GGUF file.
- Ollama on this PC also works: install it from https://ollama.com.

Your data
---------
Chats and settings: ~/.local/share/localpilot
Skills, agents, project memory, MCP servers: ~/.localpilot
Global memory and undo checkpoints: ~/.mini-claude
Engine log: /tmp/localpilot-engine.log
