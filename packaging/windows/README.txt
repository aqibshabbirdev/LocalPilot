LocalPilot for Windows
======================

Run LocalPilot.exe. Keep the "engine" folder next to it: it holds the assistant's engine and its own
copy of Python, so nothing else needs installing to start.

Models
------
- A model on another computer (Ollama or llama.cpp): Settings > Models > Connect to a Server.
  It connects over SSH, so set up the host in %USERPROFILE%\.ssh\config and make sure
  "ssh <host>" works in a terminal without a password prompt (use a key).
- A GGUF file on this PC: install llama.cpp and put llama-server.exe on your PATH,
  then Settings > Models > Locate GGUF file.

Commands
--------
The assistant's commands run in Git Bash if Git for Windows is installed (recommended:
https://git-scm.com/download/win), otherwise in PowerShell.

Your data
---------
Chats and settings: %APPDATA%\LocalPilot
Skills, agents, project memory, MCP servers: %USERPROFILE%\.localpilot
Global memory and undo checkpoints: %USERPROFILE%\.mini-claude
Engine log: %TEMP%\localpilot-engine.log
