"""
Harness extensions (ideas from the Ante agent harness, rebuilt for local models, standard library only):

- AGENTS.md instructions: global + project, walking up from the working folder (CLAUDE.md fallback)
- Project memory: a MEMORY.md index + typed topic files per project, and an importer for Claude Code memory
- Skills: SKILL.md folders (Agent Skills format), usable by the model or as /slash commands
- Sub-agents: built-in "general" and "explorer", plus custom agents from markdown files
- Permission rules: modes (strict / auto / yolo), allow / ask / deny rules like `bash(npm run *)`,
  and session grants that generalize a command to a safe prefix
- Background jobs: long commands keep running and report back when they finish
- MCP: tools from Model Context Protocol servers (stdio or HTTP)
- Goal sessions: keep working until a condition is met, judged after each turn
"""
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid

HOME = os.environ.get("LOCALPILOT_HOME") or os.path.expanduser("~/.localpilot")
CLAUDE_HOME = os.path.expanduser("~/.claude")       # read for compatibility (CLAUDE.md, skills, agents, memory)


# ───────────────────────── frontmatter ─────────────────────────
def parse_frontmatter(text):
    """Lenient YAML-ish frontmatter: `key: value`, `key: [a, b]` and `key:` followed by `- item` lines.
    Returns (dict, body). Unquoted values containing ': ' are kept whole."""
    if not text.startswith("---"):
        return {}, text
    end = re.search(r"^---\s*$", text[3:], re.M)
    if not end:
        return {}, text
    block, body = text[3:3 + end.start()], text[3 + end.end():].lstrip("\n")
    if len(block) > 16_000:
        raise ValueError("frontmatter is bigger than 16 KB")
    meta, key = {}, None
    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s*(.*)$", line) or re.match(r"^-\s+(.*)$", line)
        if item and key:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(_scalar(item.group(1)))
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1).strip(), m.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [_scalar(v) for v in val[1:-1].split(",") if v.strip()]
        elif val in ("", "|", ">"):
            meta[key] = ""
        else:
            meta[key] = _scalar(re.sub(r"\s+#.*$", "", val) if not val.startswith(("'", '"')) else val)
    return meta, body


def _scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    if v.lower() in ("true", "yes"):
        return True
    if v.lower() in ("false", "no"):
        return False
    return v


def _read(path, limit=200_000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return None


# ───────────────────────── AGENTS.md ─────────────────────────
def instruction_files(cwd):
    """[(label, path)]: the global file first, then the nearest project file walking up from cwd."""
    out = []
    g = os.path.join(HOME, "AGENTS.md")
    if os.path.exists(g):
        out.append(("global AGENTS.md", g))
    elif os.path.exists(os.path.join(CLAUDE_HOME, "CLAUDE.md")):
        out.append(("global CLAUDE.md", os.path.join(CLAUDE_HOME, "CLAUDE.md")))
    d = os.path.realpath(cwd)
    while True:
        hit = next((os.path.join(d, n) for n in ("AGENTS.md", "AGENT.md", "CLAUDE.md")
                    if os.path.isfile(os.path.join(d, n))), None)
        if hit:
            if not any(os.path.realpath(p) == os.path.realpath(hit) for _, p in out):
                out.append((f"project {os.path.basename(hit)} ({d})", hit))
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return out


def instructions_prompt(cwd):
    parts = []
    for label, path in instruction_files(cwd):
        text = (_read(path, 20_000) or "").strip()
        if text:
            parts.append(f"## From {label}\n{text}")
    if not parts:
        return ""
    return "\n# Instructions (AGENTS.md) — follow these\n" + "\n\n".join(parts) + "\n"


# ───────────────────────── project memory ─────────────────────────
MEMORY_TYPES = ("user", "feedback", "project", "reference")
INDEX_MAX_LINES, INDEX_MAX_BYTES = 200, 25_000


def project_id(cwd):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(cwd))


def memory_dir(cwd):
    return os.path.join(HOME, "projects", project_id(cwd), "memory")


def memory_index(cwd):
    text = _read(os.path.join(memory_dir(cwd), "MEMORY.md"), INDEX_MAX_BYTES + 1) or ""
    lines = text.splitlines()
    cut = len(lines) > INDEX_MAX_LINES or len(text) > INDEX_MAX_BYTES
    text = "\n".join(lines[:INDEX_MAX_LINES])[:INDEX_MAX_BYTES].strip()
    return text + ("\n[… index truncated: keep MEMORY.md short]" if cut else "")


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60] or "note"


def save_project_memory(cwd, name, description, body, mtype="project"):
    """Write (or replace) a typed topic file and its one-line pointer in MEMORY.md."""
    mtype = mtype if mtype in MEMORY_TYPES else "project"
    name = slug(name or description)
    description = " ".join((description or body.split("\n")[0]).split())[:150]
    d = memory_dir(cwd)
    os.makedirs(d, exist_ok=True)
    fname = name + ".md"
    with open(os.path.join(d, fname), "w", encoding="utf-8") as f:
        f.write(f"---\nname: {name}\ndescription: {description}\ntype: {mtype}\n---\n\n{body.strip()}\n")
    idx_path = os.path.join(d, "MEMORY.md")
    lines = [l for l in (_read(idx_path) or "# Project memory\n").splitlines() if f"]({fname})" not in l]
    lines.append(f"- [{name}]({fname}) — {description}")
    with open(idx_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).strip() + "\n")
    return f"Saved project memory '{name}' ({mtype})."


def forget_project_memory(cwd, name):
    d, fname = memory_dir(cwd), slug(name) + ".md"
    path = os.path.join(d, fname)
    if not os.path.exists(path):
        return f"ERROR: no memory called {name}."
    os.remove(path)
    idx = os.path.join(d, "MEMORY.md")
    lines = [l for l in (_read(idx) or "").splitlines() if f"]({fname})" not in l]
    with open(idx, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).strip() + "\n")
    return f"Removed memory '{slug(name)}'."


def claude_memory_dir(cwd):
    return os.path.join(CLAUDE_HOME, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(cwd)), "memory")


def import_claude_memory(cwd):
    """Copy Claude Code's project memory (top-level .md files) here. Never overwrites. Returns (imported, skipped)."""
    src, dst = claude_memory_dir(cwd), memory_dir(cwd)
    imported, skipped = [], []
    if not os.path.isdir(src):
        return imported, skipped
    os.makedirs(dst, exist_ok=True)
    for name in sorted(os.listdir(src)):
        if not name.endswith(".md") or not os.path.isfile(os.path.join(src, name)):
            continue
        if os.path.exists(os.path.join(dst, name)):
            skipped.append(name)
        else:
            shutil.copy2(os.path.join(src, name), os.path.join(dst, name))
            imported.append(name)
    return imported, skipped


MEMORY_GUIDE = """
# Project memory
You have a memory folder for this project: {dir}. MEMORY.md (below) is its index, one line per memory.
- Save with remember (type feedback / project / reference for this project; type user for facts about the person).
- Save: corrections and confirmed ways of working (feedback, with **Why:** and **How to apply:**), decisions or
  constraints not visible in the code (project, with absolute dates), pointers to outside resources (reference).
- Don't save: secrets, the current task's progress, or anything you can re-read from the files.
- Memory reflects a past moment: check a file, flag or function it names still exists before relying on it.
  Update or forget memories that turn out wrong.
"""


# ───────────────────────── skills ─────────────────────────
def skill_dirs(cwd):
    user = [("u", os.path.join(CLAUDE_HOME, "skills")), ("u", os.path.expanduser("~/.agents/skills")),
            ("u", os.path.join(HOME, "skills"))]
    proj = [("p", os.path.join(cwd, ".claude", "skills")), ("p", os.path.join(cwd, ".agents", "skills")),
            ("p", os.path.join(cwd, ".localpilot", "skills"))]
    return user + proj


def find_skills(cwd):
    """name -> skill info. Later folders win (project over user)."""
    skills = {}
    for scope, base in skill_dirs(cwd):
        if not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            path = os.path.join(base, entry, "SKILL.md")
            text = _read(path)
            if text is None:
                continue
            try:
                meta, body = parse_frontmatter(text)
            except ValueError:
                continue
            name = str(meta.get("name") or entry).strip()
            desc = str(meta.get("description") or body.strip().split("\n\n")[0])[:300]
            skills[name] = {"name": name, "description": " ".join(desc.split()), "path": path,
                            "dir": os.path.dirname(path), "scope": scope, "body": body,
                            "argument_hint": str(meta.get("argument-hint") or ""),
                            "user_invocable": meta.get("user-invocable", True) is not False,
                            "model_invocable": meta.get("disable-model-invocation", False) is not True}
    return skills


def skill_text(skill, arguments=""):
    body = skill["body"]
    if "$ARGUMENTS" in body:
        body = body.replace("$ARGUMENTS", arguments or "")
    elif arguments:
        body += f"\n\nARGUMENTS: {arguments}"
    return (f"<skill name=\"{skill['name']}\" folder=\"{skill['dir']}\">\n"
            f"(Relative links and scripts below are inside the skill folder.)\n{body.strip()}\n</skill>")


def skills_prompt(skills, budget=2500):
    rows = [f"- {s['name']}: {s['description']}" for s in skills.values() if s["model_invocable"]]
    if not rows:
        return ""
    text, used = [], 0
    for r in rows:
        r = r[:200]
        if used + len(r) > budget:
            text.append(f"- … and {len(rows) - len(text)} more")
            break
        text.append(r)
        used += len(r)
    return ("\n# Skills\nWhen a task matches one of these, call skill with its name first and follow what it says.\n"
            + "\n".join(text) + "\n")


def expand_slash(text, skills):
    """'/review src/app.rs' → (skill, args) if it names a user-invocable skill, else None."""
    m = re.match(r"^/([A-Za-z0-9_.:-]+)(?:\s+(.*))?$", text.strip(), re.S)
    if not m:
        return None
    s = skills.get(m.group(1))
    if s and s["user_invocable"]:
        return s, (m.group(2) or "").strip()
    return None


# ───────────────────────── sub-agents ─────────────────────────
TOOL_ALIASES = {"read": "read_file", "write": "write_file", "edit": "edit_file", "multiedit": "edit_file",
                "grep": "grep", "glob": "glob", "ls": "list_dir", "bash": "bash", "webfetch": "web_fetch",
                "websearch": "web_search", "todowrite": "todo_write", "skill": "skill"}

READ_ONLY_TOOLS = ["read_file", "list_dir", "grep", "glob", "skill"]

BUILTIN_AGENTS = {
    "general": {
        "name": "general",
        "description": "General-purpose agent for research, searching code and multi-step tasks that need several "
                       "tries. Returns a written result.",
        "tools": None, "model": None,
        "prompt": "You are a sub-agent doing one task for the main agent. Work on your own: search, read and run "
                  "what you need. Finish with a clear, complete answer: the result, the files involved "
                  "(path:line) and anything the main agent must know. Your answer is all the main agent sees.",
    },
    "explorer": {
        "name": "explorer",
        "description": "Fast read-only explorer for a codebase: finds files, searches code and answers questions "
                       "about structure. Cannot change anything.",
        "tools": READ_ONLY_TOOLS, "model": None,
        "prompt": "You are a fast, read-only codebase explorer working for the main agent. Use glob, grep, list_dir "
                  "and read_file. Read only what you need. Answer with the facts found and path:line references.",
    },
}


def map_tool_names(names, available):
    out = []
    for n in names or []:
        key = str(n).split("(")[0].strip()
        real = key if key in available else TOOL_ALIASES.get(key.lower().replace("_", ""))
        if real and real in available and real not in out:
            out.append(real)
        elif key.startswith("mcp__") and key in available:
            out.append(key)
    return out


def find_agents(cwd):
    agents = dict(BUILTIN_AGENTS)
    for base in (os.path.join(CLAUDE_HOME, "agents"), os.path.join(HOME, "agents"),
                 os.path.join(cwd, ".claude", "agents"), os.path.join(cwd, ".localpilot", "agents")):
        if not os.path.isdir(base):
            continue
        for f in sorted(os.listdir(base)):
            if not f.endswith(".md"):
                continue
            try:
                meta, body = parse_frontmatter(_read(os.path.join(base, f)) or "")
            except ValueError:
                continue
            name = str(meta.get("name") or f[:-3])
            tools = meta.get("tools")
            if isinstance(tools, str):
                tools = [t.strip() for t in tools.split(",") if t.strip()]
            agents[name] = {"name": name, "description": " ".join(str(meta.get("description") or "").split())[:300],
                            "tools": tools or None, "model": meta.get("model") or None, "prompt": body.strip()}
    return agents


def agents_prompt(agents):
    rows = [f"- {a['name']}: {a['description']}" for a in agents.values()]
    return ("\n# Sub-agents\nFor a big search or a side task, call agent with agent_type and a complete task "
            "description (the sub-agent can't see this chat). It returns its final answer to you.\n"
            + "\n".join(rows) + "\n")


# ───────────────────────── permission rules ─────────────────────────
MODES = ("strict", "auto", "yolo")

SAFE_COMMANDS = {"ls", "pwd", "cat", "head", "tail", "wc", "echo", "printf", "grep", "egrep", "rg", "find",
                 "which", "whereis", "type", "file", "stat", "du", "df", "tree", "date", "whoami", "uname",
                 "hostname", "sort", "uniq", "cut", "tr", "diff", "cmp", "basename", "dirname", "realpath",
                 "readlink", "less", "more", "true", "false", "test", "[", "md5", "md5sum", "shasum", "sha256sum",
                 "jq", "column", "nl", "seq", "ps", "uptime", "sw_vers", "xxd", "od", "strings", "lsof"}
SAFE_GIT = {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe",
            "tag", "shortlog", "config", "reflog", "grep"}
MULTI_WORD = {"git", "npm", "npx", "yarn", "pnpm", "bun", "cargo", "go", "pip", "pip3", "uv", "poetry", "docker",
              "kubectl", "brew", "make", "dotnet", "swift", "flutter", "dart", "gradle", "./gradlew", "mvn",
              "python", "python3", "node", "deno", "xcodebuild", "rustup", "gh", "conda"}


def _segments(command):
    return [s.strip() for s in re.split(r"&&|\|\||;|\||\n", command) if s.strip()]


def is_read_only(command):
    """True for commands that only look at things (ls, cat, git status…), with no redirection or subshells."""
    c = command or ""
    if re.search(r"[<>]|`|\$\(", c):
        return False
    for seg in _segments(c):
        try:
            toks = shlex.split(seg)
        except ValueError:
            return False
        while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            toks = toks[1:]          # VAR=value prefix
        if not toks:
            continue
        cmd = os.path.basename(toks[0])
        if cmd == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub not in SAFE_GIT or (sub in ("branch", "tag", "remote", "config")
                                       and any(t in ("-d", "-D", "--delete", "add", "remove", "rm",
                                                     "set-url", "--unset", "--add") for t in toks[2:])):
                return False
            if sub == "config" and not any(t in ("--get", "--list", "-l") for t in toks):
                return False
        elif cmd == "find":
            if any(t in ("-delete", "-exec", "-execdir", "-ok", "-fprint") for t in toks):
                return False
        elif cmd not in SAFE_COMMANDS:
            return False
    return True


def grant_pattern(command):
    """Generalize an approved command to a safe prefix: 'cargo test -p foo' → 'cargo test *'.
    Compound commands (&&, |, ;) are granted exactly."""
    c = (command or "").strip()
    if len(_segments(c)) != 1 or re.search(r"[<>]|`|\$\(", c):
        return c
    try:
        toks = shlex.split(c)
    except ValueError:
        return c
    if not toks:
        return c
    prefix = toks[0]
    if os.path.basename(toks[0]) in MULTI_WORD and len(toks) > 1 and not toks[1].startswith("-"):
        prefix += " " + toks[1]
    return prefix + " *"


def parse_rule(rule):
    """'bash(npm run *)' → ('bash', 'npm run *'); 'Write' → ('write_file', None)."""
    m = re.match(r"^\s*([A-Za-z0-9_]+)\s*(?:\((.*)\))?\s*$", rule or "", re.S)
    if not m:
        return None, None
    name = m.group(1)
    real = TOOL_ALIASES.get(name.lower().replace("_", ""), name) if not name.startswith("mcp__") else name
    if name in ("read_file", "write_file", "edit_file", "list_dir", "web_fetch", "web_search", "todo_write"):
        real = name
    pat = m.group(2)
    if pat is not None:
        pat = pat.strip()
        if pat.endswith(":*"):          # Claude Code style 'npm run:*'
            pat = pat[:-2] + " *"
    return real, pat


def rule_matches(rule, name, args, cwd="."):
    tool, pat = parse_rule(rule)
    if tool != name:
        return False
    if pat in (None, "", "*"):
        return True
    if name == "bash":
        cmd = " ".join((args.get("command") or "").split())
        if pat.endswith(" *") and (cmd == pat[:-2] or fnmatch.fnmatchcase(cmd, pat)):
            return True
        return fnmatch.fnmatchcase(cmd, pat)
    if name in ("web_fetch", "browser_open") and pat.startswith("domain:"):
        host = re.sub(r"^https?://", "", args.get("url") or "").split("/")[0].lower()
        d = pat[7:].lower()
        return host == d or host.endswith("." + d)
    path = args.get("path") or ""
    if path:
        full = os.path.normpath(os.path.join(cwd, os.path.expanduser(path)))
        rel = os.path.relpath(full, cwd)
        p = os.path.expanduser(pat)
        return any(fnmatch.fnmatch(x, p) or fnmatch.fnmatch(x, p.rstrip("/") + "/*") for x in (rel, full, path))
    return fnmatch.fnmatchcase(json.dumps(args, sort_keys=True), pat)


# ───────────────────────── background jobs ─────────────────────────
def jobs_dir():
    return os.path.join(HOME, "jobs")
INLINE_LIMIT = 20_000


def _tail_head(text, limit=INLINE_LIMIT):
    if len(text) <= limit:
        return text, False
    half = limit // 2
    return text[:half] + f"\n… [{len(text) - limit} bytes cut] …\n" + text[-half:], True


def windows_bash():
    """Git Bash on Windows (not the WSL launcher in System32), or None."""
    for p in (os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "bin", "bash.exe"),
              shutil.which("bash")):
        if p and os.path.isfile(p) and "system32" not in p.lower():
            return p
    return None


def shell_name():
    if os.name != "nt":
        return "bash"
    return "Git Bash" if windows_bash() else "PowerShell"


def shell_command(command):
    """(argv, shell) to run a command line: bash on macOS/Linux; Git Bash, else PowerShell, on Windows."""
    if os.name != "nt":
        return command, True
    bash = windows_bash()
    if bash:
        return [bash, "-c", command], False
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command], False


class Jobs:
    """Runs shell commands; ones that outlive their wait window keep running and report back later."""

    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()

    def cleanup(self, max_age=24 * 3600):
        if not os.path.isdir(jobs_dir()):
            return
        now = time.time()
        for d in os.listdir(jobs_dir()):
            p = os.path.join(jobs_dir(), d)
            st = _read(os.path.join(p, "status.json")) or "{}"
            try:
                state = json.loads(st).get("state")
            except ValueError:
                state = None
            if state != "running" and now - os.path.getmtime(p) > max_age:
                shutil.rmtree(p, ignore_errors=True)

    def run(self, command, cwd, max_wait_ms=10_000, session=""):
        command = re.sub(r"\s*&\s*$", "", command.strip())          # a trailing & is redundant here
        max_wait = max(0.25, min(int(max_wait_ms), 3_600_000) / 1000)
        jid = uuid.uuid4().hex[:8]
        d = os.path.join(jobs_dir(), jid)
        os.makedirs(d, exist_ok=True)
        out_f = open(os.path.join(d, "stdout.txt"), "wb")
        err_f = open(os.path.join(d, "stderr.txt"), "wb")
        env = dict(os.environ, LOCALPILOT_SESSION=session or "")
        argv, use_shell = shell_command(command)
        proc = subprocess.Popen(argv, shell=use_shell, cwd=cwd, stdout=out_f, stderr=err_f,
                                stdin=subprocess.DEVNULL, start_new_session=True, env=env)
        job = {"id": jid, "pid": proc.pid, "command": command, "dir": d, "started": time.time(),
               "exit": None, "done": threading.Event(), "background": False, "notified": False,
               "session": session, "proc": proc}
        self._status(job, "running")

        def wait():
            code = proc.wait()
            out_f.close()
            err_f.close()
            job["exit"] = code if code >= 0 else 128 - code
            job["ended"] = time.time()
            self._status(job, "exited")
            job["done"].set()
        threading.Thread(target=wait, daemon=True).start()
        with self.lock:
            self.jobs[jid] = job
        if job["done"].wait(max_wait):
            return self._finished_text(job, inline=True)
        job["background"] = True
        return (f"status: running\npid: {proc.pid}\njob: {jid}\n"
                f"The command is still running in the background (it was NOT stopped).\n"
                f"Output so far: {d}/stdout.txt and stderr.txt; state in {d}/status.json.\n"
                f"You will get a notification with the exit code and output when it finishes, so don't poll.\n"
                + (f"To stop it: taskkill /F /T /PID {proc.pid}" if os.name == "nt" else f"To stop it: kill -- -{proc.pid}"))

    def _status(self, job, state):
        try:
            with open(os.path.join(job["dir"], "status.json"), "w") as f:
                json.dump({"state": state, "pid": job["pid"], "started_at_ms": int(job["started"] * 1000),
                           "exit_code": job["exit"], "session": job["session"], "command": job["command"]}, f)
        except OSError:
            pass

    def _finished_text(self, job, inline):
        out = (_read(os.path.join(job["dir"], "stdout.txt"), 2_000_000) or "").rstrip()
        err = (_read(os.path.join(job["dir"], "stderr.txt"), 2_000_000) or "").rstrip()
        out_c, cut1 = _tail_head(out)
        err_c, cut2 = _tail_head(err, INLINE_LIMIT // 2)
        text = out_c
        if err_c:
            text += ("\n" if text else "") + "[stderr]\n" + err_c
        if cut1 or cut2:
            text += f"\n(full output: {job['dir']}/stdout.txt and stderr.txt)"
        text += f"\n[exit code {job['exit']}]"
        text = text.strip()
        if inline and not (cut1 or cut2):
            shutil.rmtree(job["dir"], ignore_errors=True)
        return text

    def notifications(self, session=None):
        """Finished background jobs not yet reported (for this session): text to show the model."""
        notes = []
        with self.lock:
            for job in self.jobs.values():
                if job["background"] and job["done"].is_set() and not job["notified"] \
                        and (session is None or job["session"] == session):
                    job["notified"] = True
                    dur = job.get("ended", time.time()) - job["started"]
                    notes.append(f"[Background job finished] `{job['command']}` (pid {job['pid']}, "
                                 f"{dur:.0f}s)\n" + self._finished_text(job, inline=False))
        return notes

    def running(self, session=None):
        with self.lock:
            return [j for j in self.jobs.values() if j["background"] and not j["done"].is_set()
                    and (session is None or j["session"] == session)]

    def wait_any(self, session, timeout):
        """Block until a background job of this session finishes (or timeout)."""
        end = time.time() + timeout
        while time.time() < end:
            if any(j["done"].is_set() and not j["notified"] for j in self.jobs.values()
                   if j["background"] and j["session"] == session):
                return True
            time.sleep(0.25)
        return False


JOBS = Jobs()


# ───────────────────────── MCP ─────────────────────────
MCP_PROTOCOL = "2025-06-18"


def _expand_env(v):
    if isinstance(v, str):
        return re.sub(r"\$\{([A-Za-z0-9_]+)\}", lambda m: os.environ.get(m.group(1), ""), v)
    if isinstance(v, list):
        return [_expand_env(x) for x in v]
    if isinstance(v, dict):
        return {k: _expand_env(x) for k, x in v.items()}
    return v


class MCPServer:
    """A Model Context Protocol server: a subprocess speaking JSON-RPC over stdio, or a Streamable HTTP URL."""

    def __init__(self, name, spec):
        self.name, self.spec = name, _expand_env(spec)
        self.proc, self.pending, self.tools, self.error = None, {}, [], ""
        self.session_id, self.lock, self.next_id = None, threading.Lock(), 0

    # transport
    def start(self, timeout=30):
        if self.spec.get("url"):
            self._init(timeout)
            return
        exe = self.spec["command"]
        cmd = [shutil.which(exe) or exe] + list(self.spec.get("args") or [])     # Windows: npx → npx.cmd
        env = dict(os.environ, **{k: str(v) for k, v in (self.spec.get("env") or {}).items()})
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     env=env, cwd=self.spec.get("cwd") or None, start_new_session=True)
        threading.Thread(target=self._reader, daemon=True).start()
        self._init(timeout)

    def _reader(self):
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            w = self.pending.get(msg.get("id"))
            if w:
                w[1] = msg
                w[0].set()
        for w in list(self.pending.values()):
            w[0].set()

    def _send(self, method, params=None, notify=False, timeout=60):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            with self.lock:
                self.next_id += 1
                msg["id"] = self.next_id
        if self.spec.get("url"):
            return self._http(msg, notify, timeout)
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError(f"MCP server {self.name} is not running")
        w = [threading.Event(), None]
        if not notify:
            self.pending[msg["id"]] = w
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()
        if notify:
            return None
        ok = w[0].wait(timeout)
        self.pending.pop(msg["id"], None)
        if not ok or w[1] is None:
            raise RuntimeError(f"MCP server {self.name} did not answer {method}")
        return self._result(w[1])

    def _http(self, msg, notify, timeout):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": MCP_PROTOCOL}
        headers.update({k: str(v) for k, v in (self.spec.get("headers") or {}).items()})
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.spec["url"], data=json.dumps(msg).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            self.session_id = r.headers.get("Mcp-Session-Id") or self.session_id
            body = r.read().decode("utf-8", "replace")
            if notify:
                return None
            if "text/event-stream" in (r.headers.get("Content-Type") or ""):
                for line in body.splitlines():
                    if line.startswith("data:"):
                        try:
                            m = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if m.get("id") == msg.get("id"):
                            return self._result(m)
                raise RuntimeError(f"MCP server {self.name}: no answer in the event stream")
            return self._result(json.loads(body))

    @staticmethod
    def _result(msg):
        if msg.get("error"):
            raise RuntimeError(msg["error"].get("message") or str(msg["error"]))
        return msg.get("result") or {}

    # protocol
    def _init(self, timeout):
        self._send("initialize", {"protocolVersion": MCP_PROTOCOL, "capabilities": {},
                                  "clientInfo": {"name": "localpilot", "version": "1.0"}}, timeout=timeout)
        self._send("notifications/initialized", notify=True)
        tools, cursor = [], None
        for _ in range(20):
            res = self._send("tools/list", {"cursor": cursor} if cursor else {}, timeout=timeout)
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                break
        allowed = self.spec.get("enabled_tools")
        self.tools = [t for t in tools if not allowed or t.get("name") in allowed]

    def call(self, tool, args):
        res = self._send("tools/call", {"name": tool, "arguments": args or {}},
                         timeout=float(self.spec.get("timeout") or 120))
        parts = []
        for c in res.get("content") or []:
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif c.get("type") == "resource":
                parts.append((c.get("resource") or {}).get("text", ""))
            else:
                parts.append(f"[{c.get('type')} content]")
        if res.get("structuredContent") and not parts:
            parts.append(json.dumps(res["structuredContent"]))
        text = "\n".join(p for p in parts if p) or "(no output)"
        return ("ERROR: " + text) if res.get("isError") else text

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def mcp_file():
    return os.path.join(HOME, "mcp.json")


def mcp_config(settings=None, include_disabled=False):
    servers = {}
    data = _read(mcp_file())
    if data:
        try:
            servers.update(json.loads(data).get("mcpServers") or {})
        except ValueError:
            pass
    s = settings or {}
    servers.update(s.get("mcp_servers") or s.get("mcpServers") or {})
    return {k: v for k, v in servers.items() if isinstance(v, dict) and (include_disabled or not v.get("disabled"))}


def _write_mcp_file(servers):
    os.makedirs(HOME, exist_ok=True)
    path = mcp_file()
    try:
        data = json.loads(_read(path) or "{}")
    except ValueError:
        data = {}
    data["mcpServers"] = servers
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _file_servers():
    try:
        return dict(json.loads(_read(mcp_file()) or "{}").get("mcpServers") or {})
    except ValueError:
        return {}


MCP_SERVERS = {}
MCP_LOCK = threading.Lock()


def _tool_name(server, tool):
    return f"mcp__{re.sub(r'[^A-Za-z0-9_-]', '_', server)}__{tool}"[:64]


def start_server(name, spec, register, log=print, notify=None):
    """Start one server and register its tools. Returns the MCPServer (check .error)."""
    srv = MCPServer(name, spec)
    srv.state = "starting"
    srv.registered = []
    with MCP_LOCK:
        MCP_SERVERS[name] = srv
    if notify:
        notify()
    try:
        srv.start()
    except Exception as e:
        srv.error, srv.state = str(e) or type(e).__name__, "error"
        log(f"[mcp] {name}: {srv.error}")
        srv.stop()
        if notify:
            notify()
        return srv
    for t in srv.tools:
        tname = _tool_name(name, t["name"])
        schema = t.get("inputSchema") or {"type": "object", "properties": {}}
        register(tname, (t.get("description") or t["name"])[:900], schema,
                 lambda _s=srv, _t=t["name"], **kw: _s.call(_t, kw))
        srv.registered.append(tname)
    srv.state = "connected"
    if notify:
        notify()
    return srv


def stop_server(name, unregister=None):
    with MCP_LOCK:
        srv = MCP_SERVERS.pop(name, None)
    if srv:
        srv.stop()
        for t in getattr(srv, "registered", []):
            if unregister:
                unregister(t)


def start_mcp(register, settings=None, log=print, notify=None):
    """Start every configured MCP server; register(name, description, schema, fn) each of its tools."""
    for name, spec in mcp_config(settings).items():
        start_server(name, spec, register, log, notify)


def stop_mcp():
    for name in list(MCP_SERVERS):
        stop_server(name)


def save_mcp_server(name, spec, old_name=None):
    """Add or change a server in mcp.json (keeps its on/off switch unless spec says otherwise)."""
    name = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,40}", name):
        raise ValueError("Use a short name: letters, numbers, spaces, - _ or .")
    if not (spec.get("command") or spec.get("url")):
        raise ValueError("Give a command to run or a URL.")
    servers = _file_servers()
    if old_name and old_name != name:
        servers.pop(old_name, None)
    clean = {k: v for k, v in spec.items() if v not in (None, "", [], {})}
    if servers.get(name, {}).get("disabled") and "disabled" not in spec:
        clean["disabled"] = True
    servers[name] = clean
    _write_mcp_file(servers)


def remove_mcp_server(name):
    servers = _file_servers()
    servers.pop(name, None)
    _write_mcp_file(servers)


def set_mcp_enabled(name, enabled):
    servers = _file_servers()
    if name in servers:
        if enabled:
            servers[name].pop("disabled", None)
        else:
            servers[name]["disabled"] = True
        _write_mcp_file(servers)


def parse_command_line(line):
    """'npx -y @modelcontextprotocol/server-github' → ("npx", ["-y", "@modelcontextprotocol/server-github"])"""
    if os.name == "nt":     # keep backslashes in Windows paths; drop the quotes around "C:\\Program Files\\..."
        parts = [p[1:-1] if len(p) > 1 and p[0] == p[-1] and p[0] in "\"'" else p
                 for p in shlex.split(line or "", posix=False)]
    else:
        parts = shlex.split(line or "")
    return (parts[0], parts[1:]) if parts else ("", [])


def claude_mcp_sources():
    """MCP configs other apps keep (Claude desktop app, Claude Code)."""
    return [os.path.expanduser("~/Library/Application Support/Claude/claude_desktop_config.json"),
            os.path.join(os.environ.get("APPDATA", ""), "Claude", "claude_desktop_config.json"),
            os.path.expanduser("~/.config/Claude/claude_desktop_config.json"),
            os.path.join(os.path.dirname(CLAUDE_HOME), ".claude.json")]


def import_mcp_servers(sources=None):
    """Copy servers from other apps' configs into mcp.json. Never overwrites one with the same name."""
    servers = _file_servers()
    added, skipped = [], []
    for path in sources or claude_mcp_sources():
        try:
            data = json.loads(_read(path, 5_000_000) or "{}")
        except ValueError:
            continue
        for name, spec in (data.get("mcpServers") or {}).items():
            if not isinstance(spec, dict) or not (spec.get("command") or spec.get("url")):
                continue
            if name in servers:
                skipped.append(name)
                continue
            spec = {k: v for k, v in spec.items() if k in ("command", "args", "env", "url", "headers", "cwd", "type")}
            servers[name] = spec
            added.append(name)
    if added:
        _write_mcp_file(servers)
    return added, skipped


def mcp_list(settings=None):
    """Every configured server with its live state, for the app."""
    out = []
    for name, spec in mcp_config(settings, include_disabled=True).items():
        srv = MCP_SERVERS.get(name)
        if spec.get("disabled"):
            state = "off"
        elif srv is None:
            state = "stopped"
        else:
            state = getattr(srv, "state", "connected")
        target = spec.get("url") or shlex.join([spec.get("command", "")] + [str(a) for a in spec.get("args") or []])
        out.append({"name": name, "kind": "url" if spec.get("url") else "command", "target": target,
                    "state": state, "error": (srv.error if srv and state == "error" else ""),
                    "env": sorted((spec.get("env") or {}).keys()), "headers": sorted((spec.get("headers") or {}).keys()),
                    "tools": [{"name": t["name"], "description": (t.get("description") or "")[:200]}
                              for t in (srv.tools if srv and state == "connected" else [])]})
    return out


def mcp_status():
    rows = []
    for s in mcp_list():
        if s["state"] == "connected":
            state = f"{len(s['tools'])} tool(s): " + ", ".join(t["name"] for t in s["tools"])
        elif s["state"] == "error":
            state = "error: " + s["error"]
        else:
            state = s["state"]
        rows.append(f"- {s['name']}: {state}")
    return "\n".join(rows) or f"No MCP servers. Add them in Settings → MCP, or in {mcp_file()}."


# ───────────────────────── goal sessions ─────────────────────────
GOAL_MAX_ROUNDS = 8
GOAL_PROMPT = """You judge whether a goal has been reached in a coding session. Read the transcript and answer with
ONLY a JSON object: {"status": "met" | "continue" | "unreachable", "feedback": "<one or two sentences>"}.
- met: the transcript shows clear evidence the condition is satisfied (e.g. the tests were run and passed).
- unreachable: it cannot be satisfied (missing access, contradictory, impossible).
- continue: otherwise; feedback says what is still missing or what to do next.
Goal condition: """


def judge_goal(stream, condition, transcript):
    """stream(messages) -> text. Returns (status, feedback)."""
    msgs = [{"role": "system", "content": GOAL_PROMPT + condition},
            {"role": "user", "content": transcript[-24_000:] + "\n\nIs the goal met? JSON only."}]
    text = stream(msgs) or ""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    status = str(data.get("status") or "").lower()
    if status not in ("met", "continue", "unreachable"):
        low = text.lower()
        status = "met" if re.search(r"\bmet\b", low) and "not met" not in low else "continue"
    return status, str(data.get("feedback") or text.strip()[:300])


def goal_continuation(condition, feedback, round_no):
    return (f"[Goal check {round_no}/{GOAL_MAX_ROUNDS}] The goal is not met yet: {condition}\n"
            f"Evaluator: {feedback}\nKeep working toward it, and verify (run the check) before you stop.")


# ───────────────────────── thinking effort ─────────────────────────
EFFORTS = ("off", "low", "medium", "high")


def thinking_params(effort):
    """Request fields that turn a local model's thinking down or up (llama.cpp / vLLM / Ollama)."""
    if not effort or effort == "auto":
        return {}
    if effort == "off":
        return {"chat_template_kwargs": {"enable_thinking": False}, "think": False, "reasoning_effort": "none"}
    return {"chat_template_kwargs": {"enable_thinking": True}, "think": True, "reasoning_effort": effort}
