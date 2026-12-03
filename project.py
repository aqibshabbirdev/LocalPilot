"""
Project overview: a short snapshot of the working folder that goes into the system prompt,
so the model starts every chat knowing what kind of project it is in (like Claude Code's
git status + folder context). Cached for a few minutes so the prompt (and the KV cache) stays stable.
"""
import json
import os
import re
import subprocess
import time
from collections import Counter

SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "Library", "Temp", "Logs", "obj", "build",
        "Build", "Builds", "DerivedData", ".build", ".gradle", ".idea", ".vs", "UserSettings", "dist", ".next",
        "Pods", ".dart_tool", "MemoryCaptures"}
NOISE_EXT = {".meta", ".DS_Store", ".pyc", ".class", ".o"}
MAX_CHARS = 4000
TTL = 300
_cache = {}


def _run(cmd, cwd):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _read(path, limit=1500):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def detect_type(root):
    """Human-readable project kind(s)."""
    kinds = []
    j = lambda *p: os.path.join(root, *p)
    if os.path.isdir(j("Assets")) and os.path.isdir(j("ProjectSettings")):
        m = re.search(r"m_EditorVersion:\s*(\S+)", _read(j("ProjectSettings", "ProjectVersion.txt")))
        kinds.append("Unity project" + (f" (Unity {m.group(1)})" if m else ""))
    if os.path.exists(j("package.json")):
        try:
            pkg = json.loads(_read(j("package.json"), 20000))
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            fw = [n for n in ("next", "react", "vue", "svelte", "express", "electron", "react-native") if n in deps]
            scripts = ", ".join(list(pkg.get("scripts", {}))[:6])
            kinds.append(f"Node project '{pkg.get('name', '')}'" + (f" ({', '.join(fw)})" if fw else "")
                         + (f", scripts: {scripts}" if scripts else ""))
        except ValueError:
            kinds.append("Node project")
    if any(os.path.exists(j(f)) for f in ("pyproject.toml", "requirements.txt", "setup.py")):
        kinds.append("Python project")
    if any(n.endswith((".xcodeproj", ".xcworkspace")) for n in os.listdir(root)) or os.path.exists(j("Package.swift")):
        kinds.append("Swift / Xcode project")
    if any(os.path.exists(j(f)) for f in ("build.gradle", "build.gradle.kts", "settings.gradle")):
        kinds.append("Gradle (Android/Java/Kotlin) project")
    if any(os.path.exists(j(f)) for f in ("go.mod",)):
        kinds.append("Go project")
    if os.path.exists(j("Cargo.toml")):
        kinds.append("Rust project")
    if os.path.exists(j("pubspec.yaml")):
        kinds.append("Flutter/Dart project")
    if any(n.endswith(".sln") for n in os.listdir(root)):
        kinds.append(".NET solution")
    return kinds


def tree(root, max_depth=2, max_entries=70):
    lines, count = [], 0

    def walk(d, depth, prefix):
        nonlocal count
        try:
            entries = sorted(os.listdir(d), key=lambda e: (not os.path.isdir(os.path.join(d, e)), e.lower()))
        except OSError:
            return
        entries = [e for e in entries if e not in SKIP and not e.startswith(".")
                   and os.path.splitext(e)[1] not in NOISE_EXT]
        shown = entries[:25]
        for e in shown:
            if count >= max_entries:
                return
            p = os.path.join(d, e)
            is_dir = os.path.isdir(p)
            lines.append(f"{prefix}{e}{'/' if is_dir else ''}")
            count += 1
            if is_dir and depth < max_depth:
                walk(p, depth + 1, prefix + "  ")
        if len(entries) > len(shown):
            lines.append(f"{prefix}… {len(entries) - len(shown)} more")

    walk(root, 1, "")
    return "\n".join(lines)


def file_types(root, limit_files=30000):
    c, n = Counter(), 0
    for r, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext and ext not in NOISE_EXT:
                c[ext] += 1
            n += 1
        if n > limit_files:
            break
    return ", ".join(f"{k} {v}" for k, v in c.most_common(8))


def git_info(root):
    if not _run(["git", "rev-parse", "--is-inside-work-tree"], root):
        return ""
    branch = _run(["git", "branch", "--show-current"], root) or "(detached)"
    status = _run(["git", "status", "--short"], root).splitlines()
    last = "\n".join(l[:90] + ("…" if len(l) > 90 else "")
                     for l in _run(["git", "log", "-3", "--format=%h %s"], root).splitlines())
    out = f"Git branch: {branch}. "
    out += f"{len(status)} changed file(s)" + (": " + ", ".join(s[3:] for s in status[:6]) if status else ": clean")
    if len(status) > 6:
        out += f", … {len(status) - 6} more"
    if last:
        out += "\nRecent commits:\n" + last
    return out


def readme(root):
    for name in ("README.md", "README.MD", "Readme.md", "readme.md", "README.txt", "README"):
        p = os.path.join(root, name)
        if os.path.exists(p):
            text = _read(p, 1200).strip()
            return f"{name} (start):\n{text}"
    return ""


def snapshot(root):
    """Short overview of the folder. Empty for the home folder (too big and not a project)."""
    root = os.path.realpath(root)
    if root in (os.path.realpath(os.path.expanduser("~")), "/"):
        return ""
    hit = _cache.get(root)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    parts = []
    kinds = detect_type(root)
    if kinds:
        parts.append("Project type: " + "; ".join(kinds))
    g = git_info(root)
    if g:
        parts.append(g)
    ft = file_types(root)
    if ft:
        parts.append("Files by type: " + ft)
    t = tree(root)
    if t:
        parts.append("Folder layout (top 2 levels, build/cache folders hidden):\n" + t)
    r = readme(root)
    if r:
        parts.append(r)
    text = "\n\n".join(parts)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n[… overview cut]"
    _cache[root] = (time.time(), text)
    return text
