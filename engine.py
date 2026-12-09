#!/usr/bin/env python3
"""
Background engine for the macOS app.

Protocol: one JSON object per line.
  app → engine (stdin):  {"cmd": "send", "chat_id": "...", "text": "..."}, {"cmd": "stop"},
                         {"cmd": "permission", "id": "...", "decision": "yes|no|always"},
                         {"cmd": "list_chats"}, {"cmd": "open_chat", "id"}, {"cmd": "delete_chat", "id"},
                         {"cmd": "set_cwd", "path"}, {"cmd": "set_yolo", "value"}, {"cmd": "set_model", "model"}
  engine → app (stdout): {"type": "status" | "chats" | "chat" | "chat_created" | "reasoning" | "text" |
                          "usage" | "tool_start" | "permission" | "tool_end" | "turn_end" | "error", ...}
"""
import gc
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid

PROTOCOL_OUT = sys.stdout
sys.stdout = sys.stderr          # library prints / progress bars must not corrupt the protocol

import extensions as ext  # noqa: E402
import guards  # noqa: E402
import models  # noqa: E402
import mini_claude as mc  # noqa: E402
from checkpoints import Checkpoints  # noqa: E402

if sys.platform == "win32":
    APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LocalPilot")
elif sys.platform == "darwin":
    APP_DIR = os.path.expanduser("~/Library/Application Support/MiniClaude")
else:
    APP_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "localpilot")
CHATS_DIR = os.path.join(APP_DIR, "chats")
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
CHECKPOINT_DIR = os.path.join(APP_DIR, "checkpoints")
os.makedirs(CHATS_DIR, exist_ok=True)
guards.MEMORY_PATH = os.path.join(APP_DIR, "memory.md")

_out_lock = threading.Lock()


def emit(obj):
    with _out_lock:
        PROTOCOL_OUT.write(json.dumps(obj) + "\n")
        PROTOCOL_OUT.flush()


# ───────────── settings & chat storage ─────────────
def load_settings():
    s = {"cwd": os.path.expanduser("~"), "yolo": False, "model": mc.DEFAULT_MLX_MODEL, "context_tokens": 0,
         "permission_mode": "", "permissions": {"allow": [], "ask": [], "deny": []}, "effort": "auto"}
    try:
        with open(SETTINGS_PATH) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not os.path.isdir(s["cwd"]):
        s["cwd"] = os.path.expanduser("~")
    return s


def save_settings():
    with open(SETTINGS_PATH, "w") as f:
        json.dump(settings, f, indent=2)


def chat_path(cid):
    return os.path.join(CHATS_DIR, os.path.basename(cid) + ".json")


def load_chat(cid):
    try:
        with open(chat_path(cid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_chat(chat):
    chat["updated"] = time.time()
    tmp = chat_path(chat["id"]) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(chat, f)
    os.replace(tmp, chat_path(chat["id"]))


def list_chats():
    chats = []
    for name in os.listdir(CHATS_DIR):
        if name.endswith(".json"):
            c = load_chat(name[:-5])
            if c:
                chats.append({"id": c["id"], "title": c.get("title", "Untitled"), "updated": c.get("updated", 0)})
    return sorted(chats, key=lambda c: -c["updated"])


def emit_status(state, detail=""):
    emit({"type": "status", "state": state, "detail": detail, "model": settings["model"],
          "cwd": settings["cwd"], "yolo": perms.yolo, "mode": perms.mode, "effort": mc.EFFORT,
          "goal": goal_state.get("condition", ""), "context": context_info})


# ───────────── permissions answered by the app ─────────────
class AppPermissions(mc.Permissions):
    def __init__(self):
        super().__init__()
        self.pending = {}

    def decide(self, request_id, name, args, reason=""):
        print(f"[perm] asking {request_id} for {name}", file=sys.stderr, flush=True)
        ev = threading.Event()
        self.pending[request_id] = [ev, "no"]
        ev.wait()
        decision = self.pending.pop(request_id)[1]
        if isinstance(decision, dict):          # {"decision": "no", "reason": "..."}
            decision = "no:" + (decision.get("reason") or "") if decision.get("decision") == "no" \
                else decision.get("decision", "no")
        if decision == "always":                # for this session (a command generalizes to its prefix)
            self.grant(name, args)
        elif decision == "always_save":         # and remember it in settings
            self.grant(name, args, save=True)
        if decision.startswith("no:"):
            return decision
        return decision in ("yes", "always", "always_save")

    def ask(self, request_id, questions):
        ev = threading.Event()
        self.pending[request_id] = [ev, None]
        ev.wait()
        return self.pending.pop(request_id)[1]

    def answer(self, request_id, decision):
        p = self.pending.get(request_id)
        if p:
            p[1] = decision
            p[0].set()

    def cancel_all(self):
        for p in list(self.pending.values()):
            p[1] = None if p[1] is None else "no"
            p[0].set()


# ───────────── built-in browser (lives in the app) ─────────────
_browser_waits = {}
MAX_ATTACHMENT_CHARS = 60_000


def browser_call(action, **kw):
    """Ask the app's browser to do something and wait for the page text."""
    rid = uuid.uuid4().hex[:10]
    ev = threading.Event()
    _browser_waits[rid] = [ev, None]
    emit({"type": "browser", "id": rid, "action": action, **kw})
    if not ev.wait(45):
        _browser_waits.pop(rid, None)
        return "ERROR: the browser did not respond in time."
    return _browser_waits.pop(rid)[1] or "(empty page)"


def cancel_browser_waits():
    for w in list(_browser_waits.values()):
        w[1] = "ERROR: stopped by the user."
        w[0].set()


@mc.tool("browser_open",
         "Open a web page in the app's built-in browser (the user sees it) and return the page text and links. "
         "To search the web, open https://html.duckduckgo.com/html/?q=YOUR+QUERY",
         {"url": {"type": "string"}}, required=["url"])
def browser_open(url):
    if not re.match(r"^https?://", url):
        url = "https://" + url
    return browser_call("open", url=url)


@mc.tool("browser_read",
         "Read the text and links of the page currently open in the built-in browser "
         "(use this when the user asks about 'this page').", {})
def browser_read():
    return browser_call("read")


# ───────────── model + turns ─────────────
settings = load_settings()
mc.CWD = settings["cwd"]
perms = AppPermissions()
perms.mode = settings.get("permission_mode") or ("yolo" if settings["yolo"] else "strict")
perms.rules = {"allow": [], "ask": [], "deny": [], **(settings.get("permissions") or {})}
mc.EFFORT = settings.get("effort") or "auto"
steer_queue = []          # messages typed while a turn runs (shared with the running Agent)
goal_state = {}           # {"condition": str, "round": int} while a /goal is active


def _save_rule(rule):
    allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    if rule not in allow:
        allow.append(rule)
        perms.rules["allow"] = list(allow)
        save_settings()


perms.on_save = _save_rule
client = None
busy = threading.Lock()
stop_flag = threading.Event()


def ram_gb():
    if sys.platform == "win32":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(MemoryStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.ullTotalPhys / 1e9
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9


def model_size_gb(name):
    """Size of the model's weights, from the local folder or Hugging Face. None if unknown."""
    try:
        if os.path.isdir(os.path.expanduser(name)):
            root = os.path.expanduser(name)
            return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(root)
                       for f in fs if f.endswith((".safetensors", ".gguf", ".npz"))) / 1e9
        from huggingface_hub import HfApi, snapshot_download
        try:      # already downloaded: measure on disk, no network
            local = snapshot_download(name, local_files_only=True)
            return model_size_gb(local)
        except Exception:
            pass
        info = HfApi().model_info(name, files_metadata=True, timeout=10)
        return sum((x.size or 0) for x in info.siblings if x.rfilename.endswith(".safetensors")) / 1e9
    except Exception:
        return None


CONTEXT_OPTIONS = [8_192, 16_384, 32_768, 65_536, 131_072]
context_info = {}


def model_config(name):
    """The model's config.json (local folder or Hugging Face cache)."""
    try:
        path = os.path.expanduser(name)
        if not os.path.isdir(path):
            from huggingface_hub import snapshot_download
            path = snapshot_download(name, local_files_only=True)
        with open(os.path.join(path, "config.json")) as f:
            c = json.load(f)
        return c.get("text_config", c)
    except Exception:
        return {}


def update_context(name, size_gb):
    """Work out which context sizes fit in RAM for this model, and apply the user's choice."""
    global context_info
    c = model_config(name)
    heads = c.get("num_key_value_heads") or c.get("num_attention_heads") or 8
    head_dim = c.get("head_dim") or (c.get("hidden_size", 4096) // max(1, c.get("num_attention_heads", 32)))
    kv_per_token = 2 * c.get("num_hidden_layers", 36) * heads * head_dim * 2          # K and V, 16-bit
    model_max = c.get("max_position_embeddings") or 32_768
    free = ram_gb() * 0.65 - (size_gb or 0)
    safe = max(2048, int(free * 0.9 * 1e9 / kv_per_token)) if free > 0 else 2048
    auto = min(mc.auto_context_tokens(name), safe, model_max)
    auto = max(2048, auto // 1024 * 1024)
    want = int(settings.get("context_tokens") or 0)
    effective, note = (want or auto), ""
    if want:
        limit = min(model_max, safe // 1024 * 1024)       # both the model's own max and what fits in RAM
        if want > limit:
            effective = limit
            note = (f"Limited to {limit // 1024}K: " +
                    ("this model supports at most that." if limit == model_max
                     else "more would not fit in this Mac's memory."))
    mc.set_context_tokens(effective)
    context_info = {
        "tokens": mc.CONTEXT_TOKENS, "setting": want, "auto": auto, "safe": safe, "model_max": model_max,
        "note": note,
        "options": [{"tokens": t, "gb": round(t * kv_per_token / 1e9, 1),
                     "fits": t <= safe and t <= model_max,
                     "why": ("" if t <= model_max else f"model max {model_max // 1024}K") or
                            ("" if t <= safe else f"needs ~{t * kv_per_token / 1e9:.1f} GB")}
                    for t in CONTEXT_OPTIONS],
    }


# ───────────── GGUF models through llama.cpp ─────────────
LLAMA_LOG = (os.path.expanduser("~/Library/Logs/MiniClaude-llama.log") if sys.platform == "darwin"
             else os.path.join(__import__("tempfile").gettempdir(), "localpilot-llama.log"))
MACHINE = "this Mac" if sys.platform == "darwin" else "this computer"
LLAMA_PID = os.path.join(APP_DIR, "llama-server.pid")
llama_proc = None
load_lock = threading.RLock()      # one model load at a time (startup load vs. a click in Settings)
shutting_down = threading.Event()


NO_WINDOW = 0x08000000 if os.name == "nt" else 0     # Windows: no console window for helper programs


def is_gguf(name):
    return (name or "").lower().endswith(".gguf")


def stop_llama():
    """Stop the llama-server we started (it holds the whole model in memory)."""
    global llama_proc
    if llama_proc and llama_proc.poll() is None:
        llama_proc.terminate()
        try:
            llama_proc.wait(10)
        except subprocess.TimeoutExpired:
            llama_proc.kill()
    llama_proc = None
    try:
        os.remove(LLAMA_PID)
    except OSError:
        pass


def kill_orphan_llama():
    """If the app crashed earlier, its llama-server may still be running: stop it."""
    try:
        with open(LLAMA_PID) as f:
            pid = int(f.read().strip())
        ask = (["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"] if os.name == "nt"
               else ["ps", "-o", "command=", "-p", str(pid)])
        cmd = subprocess.run(ask, capture_output=True, text=True, creationflags=NO_WINDOW).stdout
        if "llama-server" in cmd:
            os.kill(pid, signal.SIGTERM)
        os.remove(LLAMA_PID)
    except (OSError, ValueError):
        pass


def start_llama(path, ctx):
    """Start llama-server for a GGUF file and wait until it answers. Returns its URL."""
    global llama_proc
    exe = models.llama_server_path()
    if not exe:
        raise RuntimeError("llama.cpp is not installed" + (" (brew install llama.cpp)." if sys.platform == "darwin"
                                                            else ": put llama-server on your PATH."))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    os.makedirs(os.path.dirname(LLAMA_LOG), exist_ok=True)
    log = open(LLAMA_LOG, "w")
    # No -ngl / --n-cpu-moe: llama.cpp fits the model to free memory itself (experts go to CPU when needed).
    proc = llama_proc = subprocess.Popen([exe, "-m", path, "--jinja", "-c", str(ctx), "--host", "127.0.0.1",
                                   "--port", str(port)], stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, start_new_session=os.name != "nt",
                                  creationflags=NO_WINDOW)
    with open(LLAMA_PID, "w") as f:
        f.write(str(proc.pid))
    url = f"http://127.0.0.1:{port}"
    import urllib.request
    for _ in range(600):                       # up to ~5 minutes for a big file
        if proc.poll() is not None or shutting_down.is_set():
            break
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as r:
                if b"ok" in r.read():
                    return url
        except Exception:
            pass
        time.sleep(0.5)
    tail = ""
    try:
        with open(LLAMA_LOG) as f:
            tail = " ".join(l.strip() for l in f.readlines()[-4:])
    except OSError:
        pass
    stop_llama()
    raise RuntimeError("llama.cpp could not start this model. " + tail[-300:])


def free_model_memory():
    global client
    client = None
    gc.collect()
    try:
        import mlx.core as mx
        mx.clear_cache()
    except Exception:
        pass


def fetch_gguf(name):
    """'owner/repo/file.gguf' → local path, downloading the file first if needed (with progress)."""
    local = models.hf_gguf_local(name)
    if local:
        return local
    repo, fname = models.split_hf_gguf(name)
    from huggingface_hub import HfApi, hf_hub_download
    total = 0
    try:
        info = HfApi().model_info(repo, files_metadata=True, timeout=15)
        total = next((f.size or 0 for f in info.siblings if f.rfilename == fname), 0) / 1e9
    except Exception:
        pass
    if total and total > ram_gb() * 0.9:
        raise RuntimeError(f"{fname} is {total:.1f} GB, too big for {MACHINE}'s {ram_gb():.0f} GB.")
    done = threading.Event()
    threading.Thread(target=_watch_download, args=(repo, total, done), daemon=True).start()
    try:
        return hf_hub_download(repo, fname)
    finally:
        done.set()


def load_gguf(name, fallback=None):
    global client, context_info
    if models.split_hf_gguf(name):
        emit_status("loading", f"Getting {os.path.basename(name)}…")
        try:
            path = fetch_gguf(name)
        except Exception as e:
            traceback.print_exc()
            emit({"type": "error", "message": f"Could not download {os.path.basename(name)}: {e}"})
            emit_status("ready" if client else "error", f"Download failed: {e}")
            emit_models()
            return
    else:
        path = os.path.expanduser(name)
    size = os.path.getsize(path) / 1e9
    label = models.gguf_info(path).get("name") or os.path.basename(path)
    if size > ram_gb() * 0.9:
        emit({"type": "error", "message": f"{label} is {size:.0f} GB, too big for {MACHINE}'s {ram_gb():.0f} GB."})
        emit_models()
        return
    want = int(settings.get("context_tokens") or 0)
    ctx = want or 16_384
    shown = f"{size * 1000:.0f} MB" if size < 1 else f"{size:.1f} GB"
    emit_status("loading", f"Starting {label} with llama.cpp ({shown})… this can take a minute.")
    try:
        free_model_memory()
        stop_llama()
        stop_tunnel()
        url = start_llama(path, ctx)
        client = mc.LlamaClient(url, label, 0.6)
        mc.set_context_tokens(ctx)
        context_info = {
            "tokens": ctx, "setting": want, "auto": 16_384, "safe": 65_536, "model_max": 262_144,
            "note": "GGUF model: llama.cpp splits it between GPU and CPU to fit memory. Bigger context = slower.",
            "options": [{"tokens": t, "gb": 0, "fits": t <= 65_536, "why": "" if t <= 65_536 else "too slow here"}
                        for t in CONTEXT_OPTIONS]}
        settings["model"] = name
        paths = settings.setdefault("model_paths", [])
        if not models.split_hf_gguf(name) and name not in paths:
            paths.append(name)
        save_settings()
        emit_status("ready")
    except Exception as e:
        if shutting_down.is_set():
            return
        traceback.print_exc()
        emit({"type": "error", "message": f"Could not start {label}: {e}"})
        if fallback and fallback != name:
            load_model(fallback)
        else:
            emit_status("error", f"Could not load model: {e}")
    emit_models()


def is_downloaded(name):
    if os.path.isdir(os.path.expanduser(name)):
        return True
    try:
        from huggingface_hub import snapshot_download
        return models.inspect_dir(snapshot_download(name, local_files_only=True)) is not None
    except Exception:
        return False


def _watch_download(name, total_gb, done):
    """While a model downloads, report progress every second."""
    while not done.wait(1.0):
        got = models.downloaded_bytes(name) / 1e9
        pct = f" ({min(99, int(100 * got / total_gb))}%)" if total_gb else ""
        emit_status("loading", f"Downloading {models.short_label(name)} — {got:.1f}"
                    + (f" of {total_gb:.1f}" if total_gb else "") + f" GB{pct}")


# ───────────── remote models over an SSH tunnel ─────────────
tunnel_proc = None


def list_ssh_hosts():
    """Host aliases from ~/.ssh/config (for the 'Connect to a Server' dropdown)."""
    hosts = []
    try:
        with open(os.path.expanduser("~/.ssh/config")) as f:
            for line in f:
                line = line.strip()
                if line.lower().startswith("host ") and "*" not in line and "?" not in line:
                    hosts += line.split()[1:]
    except OSError:
        pass
    seen, out = set(), []
    for h in hosts:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def stop_tunnel():
    global tunnel_proc
    if tunnel_proc and tunnel_proc.poll() is None:
        tunnel_proc.terminate()
        try:
            tunnel_proc.wait(5)
        except subprocess.TimeoutExpired:
            tunnel_proc.kill()
    tunnel_proc = None


def ssh_hint(err, ssh_host):
    """ssh's error, plus what to do about the common ones."""
    host = ssh_host.split("@")[-1]
    last = " ".join(l.strip() for l in err.strip().splitlines() if l.strip() and not l.startswith("@"))[-240:]
    if "IDENTIFICATION HAS CHANGED" in err or "Host key verification failed" in err:
        return (f"{last} The server's key doesn't match the one saved on this computer (it was reinstalled, or "
                f"the address now belongs to another machine). If you trust it, run in a terminal: "
                f"ssh-keygen -R {host}  then: ssh {ssh_host}  and answer yes.")
    if "Permission denied" in err:
        copy = (f'type $env:USERPROFILE\\.ssh\\id_ed25519.pub | ssh {ssh_host} "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"'
                if os.name == "nt" else f"ssh-copy-id {ssh_host}")
        return (f"{last} The server wants a password, and this app can only log in with a key. In a terminal run: "
                f"ssh-keygen -t ed25519  (press Enter at each question), then: {copy}")
    if "timed out" in err or "No route to host" in err or "Could not resolve" in err:
        return f"{last} Is the server on and on the same network? Check its address."
    return last


def open_tunnel(ssh_host, remote_host, remote_port, keep=False, timeout=25):
    """Open an SSH local-forward to a server on the Ubuntu box. Returns (proc, url)."""
    global tunnel_proc
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        lport = sk.getsockname()[1]
    proc = subprocess.Popen(
        # accept-new: trust a server the first time (there's no one to answer ssh's yes/no here),
        # but still refuse one whose key has changed since.
        ["ssh", "-N", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ExitOnForwardFailure=yes",
         "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
         "-L", f"127.0.0.1:{lport}:{remote_host}:{remote_port}", ssh_host],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        start_new_session=os.name != "nt", creationflags=NO_WINDOW)
    url = f"http://127.0.0.1:{lport}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            err = (proc.stderr.read() or b"").decode("utf-8", "replace") if proc.stderr else ""
            raise RuntimeError(f"SSH to {ssh_host} failed. " + ssh_hint(err, ssh_host))
        try:
            with socket.create_connection(("127.0.0.1", lport), timeout=1):
                pass
            if mc.list_server_models(url, timeout=3) is not None:
                if keep:
                    tunnel_proc = proc
                return proc, url
        except OSError:
            pass
        time.sleep(0.4)
    proc.terminate()
    raise RuntimeError(f"No server answered through {ssh_host} (port {remote_port}). "
                       "Is Ollama/llama.cpp running there?")


def _remote_by_id(rid):
    for r in settings.get("remotes", []):
        if r.get("id") == rid:
            return r
    return None


def probe_remote(ssh_host, remote_port):
    """Open a short-lived tunnel and list the models a server offers (for the connect form)."""
    try:
        proc, url = open_tunnel(ssh_host, "127.0.0.1", int(remote_port), keep=False, timeout=20)
        ids = mc.list_server_models(url) or []
        proc.terminate()
        emit({"type": "remote_probe", "ok": True, "ssh_host": ssh_host, "models": ids})
    except Exception as e:
        emit({"type": "remote_probe", "ok": False, "ssh_host": ssh_host, "error": str(e)})


def load_remote(spec, fallback=None):
    global client, context_info
    name = spec.get("name") or spec.get("ssh_host")
    model = spec.get("model") or ""
    emit_status("loading", f"Connecting to {name} over SSH…")
    try:
        free_model_memory()
        stop_llama()
        stop_tunnel()
        _, url = open_tunnel(spec["ssh_host"], spec.get("remote_host", "127.0.0.1"),
                             int(spec.get("remote_port", 11434)), keep=True)
        ids = mc.list_server_models(url) or []
        if model not in ids:
            if ids:
                hit = next((i for i in ids if model and model.split(":")[0] in i), ids[0])
                model = hit
            # else: trust the given name; the server may not list it
        client = mc.LlamaClient(url, model, 0.6)
        ctx = int(spec.get("context_tokens") or 32768)
        mc.set_context_tokens(ctx)
        context_info = {
            "tokens": ctx, "setting": ctx, "auto": ctx, "safe": ctx, "model_max": ctx,
            "note": f"Running on {spec.get('ssh_host')} over SSH. Context is set on the server ({ctx // 1024}K).",
            "options": [{"tokens": t, "gb": 0, "fits": t <= ctx,
                         "why": "" if t <= ctx else f"server is set to {ctx // 1024}K"}
                        for t in CONTEXT_OPTIONS]}
        settings["model"] = "remote:" + spec["id"]
        save_settings()
        emit_status("ready")
    except Exception as e:
        traceback.print_exc()
        stop_tunnel()
        emit({"type": "error", "message": f"Could not connect to {name}: {e}"})
        if fallback and not str(fallback).startswith("remote:"):
            load_model(fallback)
        else:
            emit_status("error", f"Could not connect: {e}")
    emit_models()


def load_model(name, fallback=None):
    """Load a model (downloading it first if needed). If it fails, go back to `fallback`."""
    if shutting_down.is_set():
        return
    with load_lock:
        return _load_model(name, fallback)


def _load_model(name, fallback=None):
    global client
    if str(name).startswith("remote:"):
        spec = _remote_by_id(name.split(":", 1)[1])
        if not spec:
            emit({"type": "error", "message": "That server is no longer set up — using the local model instead."})
            return load_model(fallback if fallback and not str(fallback).startswith("remote:")
                              else mc.DEFAULT_MLX_MODEL)
        return load_remote(spec, fallback)
    if is_gguf(name):
        return load_gguf(name, fallback)
    if not models.mlx_ok() and not os.path.isdir(os.path.expanduser(name)):
        why = ("this is an Intel Mac" if sys.platform == "darwin" and __import__("platform").machine() != "arm64"
               else "MLX isn't part of this app" if sys.platform == "darwin" else "MLX runs only on Apple Silicon Macs")
        emit_status("ready" if client else "error",
                    f"{models.short_label(name)} is an MLX model, and {why}. Open Settings › Models and pick a "
                    "model under 'Get a model', or connect to a server.")
        emit_models()
        return
    size, ram = model_size_gb(name), ram_gb()
    limit = ram * 0.65          # macOS lets the GPU use roughly 2/3 of memory
    if size and size > limit:
        emit_status("ready" if client else "error",
                    f"{models.short_label(name)} needs about {size:.0f} GB, but this Mac can give models only about "
                    f"{limit:.0f} GB. Pick a smaller one." + (f" Still using {models.short_label(settings['model'])}."
                                                             if client else ""))
        emit({"type": "error", "message": f"Model too big for this Mac: {name} (~{size:.0f} GB)."})
        return
    downloading = not is_downloaded(name)
    done = threading.Event()
    if downloading:
        threading.Thread(target=_watch_download, args=(name, size, done), daemon=True).start()
    else:
        emit_status("loading", f"Loading {models.short_label(name)}" + (f" ({size:.1f} GB)…" if size else "…"))
    try:
        free_model_memory()     # free the old model's memory first
        stop_llama()
        stop_tunnel()
        client = mc.MLXClient(name, temperature=0.6, max_tokens=4096)
        done.set()
        update_context(name, size)
        settings["model"] = name
        save_settings()
        emit_status("ready")
    except Exception as e:
        done.set()
        traceback.print_exc()
        emit({"type": "error", "message": f"Could not load {models.short_label(name)}: {e}"})
        if fallback and fallback != name:
            load_model(fallback)
        else:
            emit_status("error", f"Could not load model: {e}")
    emit_models()


def emit_models():
    """Models on this Mac + recommended ones, with whether each fits and supports tools."""
    limit = ram_gb() * 0.65
    current = settings.get("model", "")
    seen, rows = set(), []
    mlx = models.mlx_ok()

    def add(name, info, source):
        key = os.path.realpath(info["path"])
        if key in seen:
            return
        seen.add(key)
        fits = info["size_gb"] < limit - 0.5
        why = "" if fits else f"needs ~{info['size_gb']:.0f} GB, {MACHINE} can give ~{limit:.0f} GB"
        if not mlx:
            fits, why = False, "MLX model: runs only on Apple Silicon Macs"
        rows.append({"name": name, "label": models.short_label(name), "path": info["path"],
                     "size_gb": info["size_gb"], "tools": info["tools"], "fits": fits, "source": source,
                     "current": name == current or os.path.realpath(os.path.expanduser(current)) == key,
                     "why": why})

    for m in models.find_downloaded():
        add(m["name"], m, "downloaded")
    for path in list(settings.get("model_paths", [])):
        info = models.inspect_dir(path) if os.path.isdir(path) else None
        if info and info["complete"]:
            add(path, info, "folder")
    if models.llama_server_path():
        for g in models.find_hf_ggufs():
            fits = g["size_gb"] < ram_gb() * 0.9
            rows.append({"name": g["name"], "label": g["label"], "path": g["path"], "size_gb": g["size_gb"],
                         "tools": True, "fits": fits, "source": "downloaded", "current": g["name"] == current,
                         "why": "" if fits else f"too big for {ram_gb():.0f} GB"})
            seen.add(os.path.realpath(g["path"]))
        for g in models.find_gguf_files(settings.get("model_paths", [])):
            key = os.path.realpath(g["path"])
            if key in seen:
                continue
            seen.add(key)
            fits = g["size_gb"] < ram_gb() * 0.9
            rows.append({"name": g["path"], "label": g["label"], "path": g["path"], "size_gb": g["size_gb"],
                         "tools": True, "fits": fits, "source": "gguf",
                         "current": os.path.realpath(os.path.expanduser(current)) == key,
                         "why": "" if fits else f"too big for {ram_gb():.0f} GB"})
    for r in settings.get("remotes", []):
        rid = "remote:" + r["id"]
        rows.append({"name": rid, "label": r.get("name") or r.get("ssh_host"), "path": "",
                     "size_gb": 0, "tools": True, "fits": True, "source": "remote",
                     "current": current == rid,
                     "detail": f"{r.get('model','?')} on {r.get('ssh_host')}", "why": ""})
    have = {r["name"] for r in rows}
    kind, recs = models.recommended()
    gguf_limit = ram_gb() * 0.75
    rec = [{**r, "fits": r["size_gb"] < (gguf_limit if kind == "gguf" else limit - 0.5),
            "downloaded": r["name"] in have} for r in recs]
    emit({"type": "models", "models": rows, "recommended": rec, "kind": kind, "limit_gb": round(limit, 1),
          "ssh_hosts": list_ssh_hosts()})


def is_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def run_turn(chat_id, text, attachments=(), page=None, hidden=False):
    with busy:
        stop_flag.clear()
        chat = load_chat(chat_id) if chat_id else None
        if chat is None:
            title = " ".join(text.split())[:48] or (attachments[0]["name"] if attachments else "New chat")
            chat = {"id": chat_id or uuid.uuid4().hex[:12], "title": title, "messages": []}
            save_chat(chat)
            emit({"type": "chat_created", "id": chat["id"], "title": title})
            emit({"type": "chats", "chats": list_chats()})
        cid = chat["id"]
        mc.SESSION_ID = cid
        if goal_state.get("condition") and not goal_state.get("chat"):
            goal_state["chat"] = cid
        cps = Checkpoints(CHECKPOINT_DIR, label=cid)
        agent = mc.Agent(client, perms, messages=chat["messages"], checkpoints=cps, steer=steer_queue)
        content, extra = text, None
        if page and page.get("url"):
            content += (f'\n\n[Context: the built-in browser is showing "{page.get("title") or page["url"]}" '
                        f'({page["url"]}). If the user refers to "this page", "the website", "idr", "yahan" or '
                        f'what they opened, call browser_read first to read it.]')
            extra = {"display": text, "attachments": []}
        if attachments:
            for a in attachments:
                body = a.get("text", "")
                if not body and a.get("path") and is_pdf(a["path"]):
                    try:
                        body, pages = mc.pdf_text(a["path"])
                        if not body.replace("-", "").strip():
                            body = "[This PDF has no text layer (scanned images), so its text can't be read.]"
                    except Exception as e:
                        body = f"[Could not read this PDF: {e}]"
                if len(body) > MAX_ATTACHMENT_CHARS:
                    body = body[:MAX_ATTACHMENT_CHARS] + "\n[… file truncated …]"
                content += f'\n\n<attached_file name="{a.get("name", "")}" path="{a.get("path", "")}">\n{body}\n</attached_file>'
            extra = {"display": text, "attachments": [a.get("name", "") for a in attachments]}
        if hidden:
            extra = {"hidden": True}
        partial = ""
        gen = agent.events(content, extra)
        try:
            for ev in gen:
                if ev["type"] == "text":
                    partial += ev["text"]
                elif ev["type"] in ("tool_start", "usage"):
                    partial = ""
                emit({**ev, "chat_id": cid})
                if stop_flag.is_set():
                    break
        except Exception as e:
            traceback.print_exc()
            emit({"type": "error", "chat_id": cid, "message": f"{type(e).__name__}: {e}"})
        finally:
            if stop_flag.is_set():
                gen.close()
                agent.repair()
                if partial.strip():
                    agent.messages.append({"role": "assistant", "content": partial + " …"})
            chat["messages"] = agent.messages
            save_chat(chat)
            stopped = stop_flag.is_set()
            follow = None
            if not stopped and steer_queue:          # typed too late for this turn: send as the next one
                follow = "\n\n".join(steer_queue)
                steer_queue.clear()
            elif not stopped and goal_state.get("condition") and goal_state.get("chat") == cid:
                follow = goal_round(agent)
            elif stopped and goal_state.get("chat") == cid:
                goal_state.clear()
                emit({"type": "notice", "chat_id": cid, "text": "Goal stopped.", "keep": True})
            if follow:
                chat["messages"] = agent.messages
                save_chat(chat)
                pending_followups.append((cid, follow, bool(goal_state.get("condition"))))
            emit({"type": "turn_end", "chat_id": cid, "stopped": stop_flag.is_set(),
                  "changed_files": [os.path.relpath(f, mc.CWD) if f.startswith(mc.CWD) else f
                                    for f in cps.changed_files()]})
            emit({"type": "chats", "chats": list_chats()})


pending_followups = []


def goal_round(agent):
    """After a turn in goal mode: judge the condition, and return the next prompt (or None when done)."""
    goal_state["round"] = goal_state.get("round", 0) + 1
    cond = goal_state["condition"]

    def stream(msgs):
        text = ""
        for kind, val in client.stream(msgs, []):
            if kind == "done":
                text = val[0]
        return text
    status, feedback = ext.judge_goal(stream, cond, guards.render_transcript(agent.messages[-30:]))
    cid = goal_state.get("chat")
    if status == "met":
        emit({"type": "notice", "chat_id": cid, "text": f"Goal met: {cond}", "keep": True})
        goal_state.clear()
        return None
    if status == "unreachable":
        emit({"type": "notice", "chat_id": cid, "text": f"Goal can't be reached: {feedback}", "keep": True})
        goal_state.clear()
        return None
    if goal_state["round"] >= ext.GOAL_MAX_ROUNDS:
        emit({"type": "notice", "chat_id": cid, "text": f"Goal stopped after {ext.GOAL_MAX_ROUNDS} rounds.",
              "keep": True})
        goal_state.clear()
        return None
    emit({"type": "notice", "chat_id": cid, "text": f"Goal not met yet ({goal_state['round']}): {feedback}",
          "keep": True})
    return ext.goal_continuation(cond, feedback, goal_state["round"])


def run_followups():
    while pending_followups:
        cid, text, hidden = pending_followups.pop(0)
        emit({"type": "followup", "chat_id": cid, "text": "" if hidden else text})
        run_turn(cid, text, hidden=hidden)


def local_reply(chat_id, user_text, reply):
    """A slash command answered by the harness itself (not the model): store and show it like a message."""
    chat = load_chat(chat_id) if chat_id else None
    if chat is None:
        chat = {"id": chat_id or uuid.uuid4().hex[:12], "title": user_text[:48], "messages": []}
        emit({"type": "chat_created", "id": chat["id"], "title": chat["title"]})
    chat["messages"] += [{"role": "user", "content": user_text, "local": True, "hidden": True, "display": user_text},
                         {"role": "assistant", "content": reply, "local": True}]
    save_chat(chat)
    cid = chat["id"]
    emit({"type": "text", "chat_id": cid, "text": reply})
    emit({"type": "turn_end", "chat_id": cid, "stopped": False, "changed_files": []})
    emit({"type": "chats", "chats": list_chats()})


SLASH_HELP = """Commands:
- /goal <condition> — keep working until the condition is met (/goal shows it, /goal clear stops it)
- /init — look at the project and write an AGENTS.md with its rules and commands
- /compact [what to keep] — summarize older messages to free context
- /context — what is using the context
- /memory — this project's memory index · /import-claude — copy Claude Code's memory for this folder
- /skills — list skills (run one with /<name> [arguments]) · /agents — list sub-agents
- /mcp — MCP servers and their tools · /diff — uncommitted changes (git)
- /mode strict|auto|yolo — permission mode · /effort auto|off|low|medium|high — thinking effort
- /rules — permission rules"""

INIT_PROMPT = """Look at this project (README, build files, folder layout, test setup) and write an AGENTS.md in the working
folder with: what the project is (1-2 lines), how to build, run and test it (exact commands), the code layout, and
conventions or rules a coding agent must follow. Keep it short and factual; only include what you verified. If an
AGENTS.md exists, improve it instead of replacing what is still true."""


def slash(chat_id, text):
    """Handle /commands. Returns the text to send to the model instead, or None if handled here."""
    name, _, arg = text.strip()[1:].partition(" ")
    name, arg = name.lower(), arg.strip()
    cwd = mc.CWD
    if name == "help":
        return local_reply(chat_id, text, SLASH_HELP)
    if name == "init":
        return INIT_PROMPT
    if name == "goal":
        if arg.lower() == "clear":
            goal_state.clear()
            emit_status("ready")
            return local_reply(chat_id, text, "Goal cleared.")
        if not arg:
            g = goal_state.get("condition")
            return local_reply(chat_id, text, f"Goal: {g} (round {goal_state.get('round', 0)})" if g else "No goal set.")
        goal_state.clear()
        goal_state.update({"condition": arg, "round": 0, "chat": chat_id})
        emit_status("ready")
        return f"Goal: {arg}\nWork until this is true, and check it (run the test or command) before you stop."
    if name == "compact":
        chat = load_chat(chat_id) if chat_id else None
        if not chat or len(chat["messages"]) < 4:
            return local_reply(chat_id, text, "Nothing to compact yet.")
        agent = mc.Agent(client, perms, messages=chat["messages"])
        old, keep = agent.messages[1:-2], agent.messages[-2:]
        summary = agent._summarize(old if not arg else old + [{"role": "user", "content": f"(Keep: {arg})"}])
        if not summary:
            return local_reply(chat_id, text, "Could not summarize.")
        chat["messages"] = [agent.messages[0], {"role": "user", "hidden": True,
                                                "content": "[Summary of the earlier conversation]\n" + summary}] + keep
        save_chat(chat)
        return local_reply(chat_id, text, "Compacted older messages into a summary.")
    if name == "context":
        chat = load_chat(chat_id) if chat_id else {"messages": []}
        agent = mc.Agent(client, perms, messages=(chat or {}).get("messages") or [])
        cpt = mc.CHARS_PER_TOKEN
        groups = {"system prompt + instructions": len(agent.messages[0]["content"]),
                  "tool definitions": len(json.dumps(agent.schemas))}
        for m in agent.messages[1:]:
            key = {"user": "your messages", "assistant": "answers + tool calls", "tool": "tool results"}[m["role"]]
            groups[key] = groups.get(key, 0) + guards.message_chars(m)
        total = mc.CONTEXT_TOKENS
        rows = [f"- {k}: ~{int(v / cpt):,} tokens ({100 * v / cpt / total:.0f}%)" for k, v in groups.items()]
        used = sum(groups.values()) / cpt
        return local_reply(chat_id, text, f"Context: ~{int(used):,} of {total:,} tokens ({100 * used / total:.0f}%)\n"
                           + "\n".join(rows))
    if name == "memory":
        idx = ext.memory_index(cwd)
        return local_reply(chat_id, text, f"Project memory ({ext.memory_dir(cwd)}):\n{idx or '(empty)'}\n\n"
                           f"About you:\n{guards.read_memory() or '(empty)'}")
    if name == "import-claude":
        imported, skipped = ext.import_claude_memory(cwd)
        if not imported and not skipped:
            return local_reply(chat_id, text, f"No Claude Code memory for this folder ({ext.claude_memory_dir(cwd)}).")
        return local_reply(chat_id, text, f"Imported: {', '.join(imported) or 'nothing new'}"
                           + (f"\nAlready here: {', '.join(skipped)}" if skipped else ""))
    if name == "skills":
        sk = ext.find_skills(cwd)
        return local_reply(chat_id, text, "\n".join(f"- /{k} [{v['scope']}] {v['argument_hint']} — {v['description']}"
                                                    for k, v in sk.items()) or
                           f"No skills. Put SKILL.md folders in {os.path.join(ext.HOME, 'skills')} or .claude/skills.")
    if name == "agents":
        return local_reply(chat_id, text, "\n".join(f"- {k}: {v['description']}" for k, v in ext.find_agents(cwd).items()))
    if name == "mcp":
        return local_reply(chat_id, text, ext.mcp_status())
    if name == "diff":
        r = subprocess.run("git status --short && git diff --stat && git diff", shell=True, cwd=cwd,
                           capture_output=True, text=True, errors="replace")
        out = (r.stdout or r.stderr).strip() or "No changes."
        return local_reply(chat_id, text, "```diff\n" + out[:20000] + "\n```")
    if name == "mode":
        if arg in ext.MODES:
            perms.mode = arg
            settings["permission_mode"] = arg if arg != "yolo" else settings.get("permission_mode", "")
            settings["yolo"] = arg == "yolo"
            save_settings()
            emit_status("ready")
        return local_reply(chat_id, text, f"Permission mode: {perms.mode}")
    if name == "effort":
        if arg in ("auto",) + ext.EFFORTS:
            mc.EFFORT = settings["effort"] = arg
            save_settings()
            emit_status("ready")
        return local_reply(chat_id, text, f"Thinking effort: {mc.EFFORT}")
    if name == "rules":
        r = perms.rules
        return local_reply(chat_id, text, f"Mode: {perms.mode}\n" + "\n".join(
            f"{k}: {', '.join(r.get(k) or []) or '-'}" for k in ("deny", "ask", "allow"))
            + f"\nThis session: {', '.join(perms.grants + sorted(perms.always)) or '-'}")
    return text          # not ours: maybe a skill; the agent expands /skill-name


# ───────────── MCP servers (Settings → MCP) ─────────────
def mcp_register(name, desc, schema, fn):
    mc.TOOLS[name] = {"fn": fn, "risky": True, "schema": {"type": "function", "function": {
        "name": name, "description": desc, "parameters": schema}}}


def mcp_log(m):
    print(m, file=sys.stderr, flush=True)


def emit_mcp():
    emit({"type": "mcp", "servers": ext.mcp_list(settings), "path": ext.mcp_file()})


def mcp_restart(name):
    """Stop the server (if running) and start it again from the config, in the background."""
    def run():
        ext.stop_server(name, lambda t: mc.TOOLS.pop(t, None))
        spec = ext.mcp_config(settings).get(name)
        if spec:
            ext.start_server(name, spec, mcp_register, mcp_log, emit_mcp)
        emit_mcp()
    threading.Thread(target=run, daemon=True).start()


def handle_mcp(cmd):
    c = cmd["cmd"]
    name = (cmd.get("name") or "").strip()
    try:
        if c == "mcp_list":
            return emit_mcp()
        if c == "mcp_save":
            old = (cmd.get("old_name") or "").strip()
            before = ext.mcp_config(settings, include_disabled=True).get(old or name) or {}

            def keep(field):
                # a key sent without a value keeps the saved one (the app never sees secret values)
                saved = before.get(field) or {}
                return {k: (saved.get(k, "") if v is None else v) for k, v in (cmd.get(field) or {}).items()}
            spec = {}
            if cmd.get("url"):
                spec["url"] = cmd["url"].strip()
                spec["headers"] = keep("headers")
            else:
                spec["command"], spec["args"] = ext.parse_command_line(cmd.get("command_line", ""))
                spec["env"] = keep("env")
            for k in ("cwd", "timeout", "enabled_tools"):
                if k in before:
                    spec[k] = before[k]
            ext.save_mcp_server(name, spec, old or None)
            if old and old != name:
                ext.stop_server(old, lambda t: mc.TOOLS.pop(t, None))
            return mcp_restart(name)
        if c == "mcp_remove":
            ext.remove_mcp_server(name)
            ext.stop_server(name, lambda t: mc.TOOLS.pop(t, None))
            return emit_mcp()
        if c == "mcp_enable":
            ext.set_mcp_enabled(name, bool(cmd.get("enabled")))
            if cmd.get("enabled"):
                return mcp_restart(name)
            ext.stop_server(name, lambda t: mc.TOOLS.pop(t, None))
            return emit_mcp()
        if c == "mcp_reload":
            names = [name] if name else list(ext.mcp_config(settings, include_disabled=True))
            for n in names:
                mcp_restart(n)
            return
        if c == "mcp_import":
            added, skipped = ext.import_mcp_servers()
            for n in added:
                mcp_restart(n)
            note = (f"Imported {', '.join(added)}." if added else "Found no new servers to import.")
            if skipped:
                note += f" Already here: {', '.join(skipped)}."
            emit({"type": "mcp_note", "text": note})
            return emit_mcp()
    except (ValueError, OSError) as e:
        emit({"type": "mcp_note", "text": str(e), "error": True})
        return emit_mcp()


def handle(cmd):
    c = cmd.get("cmd")
    if (c or "").startswith("mcp_"):
        return handle_mcp(cmd)
    if c == "hello":
        perms.can_ask = "ask" in (cmd.get("features") or [])
        return
    if c == "steer":
        if busy.locked() and (cmd.get("text") or "").strip():
            steer_queue.append(cmd["text"].strip())
        return
    if c == "answer":
        return perms.answer(cmd.get("id"), cmd.get("answers"))
    if c == "set_mode":
        return handle({"cmd": "send_local", "text": "/mode " + cmd.get("mode", "")})
    if c == "send" and (cmd.get("text") or "").startswith("/") and not cmd.get("attachments"):
        if client is None:
            return emit({"type": "error", "message": "The model is still loading."})
        if busy.locked():
            return emit({"type": "error", "message": "Already answering — stop it first."})
        out = slash(cmd.get("chat_id"), cmd["text"])
        if out is None:
            return
        cmd = dict(cmd, text=out)
    if c == "send_local":
        name = (cmd.get("text") or "").split(" ")[0][1:]
        if name in ("mode", "effort"):
            arg = cmd["text"].partition(" ")[2].strip()
            if name == "mode" and arg in ext.MODES:
                perms.mode = arg
                settings["yolo"] = arg == "yolo"
                if arg != "yolo":
                    settings["permission_mode"] = arg
                save_settings()
            if name == "effort" and arg in ("auto",) + ext.EFFORTS:
                mc.EFFORT = settings["effort"] = arg
                save_settings()
            emit_status("ready" if client else "loading")
        return
    if c == "send":
        if client is None:
            return emit({"type": "error", "message": "The model is still loading."})
        if busy.locked():
            return emit({"type": "error", "message": "Already answering — stop it first."})
        def go():
            run_turn(cmd.get("chat_id"), cmd.get("text", ""), cmd.get("attachments") or [], cmd.get("browser_page"))
            run_followups()
        threading.Thread(target=go, daemon=True).start()
    elif c == "stop":
        stop_flag.set()
        steer_queue.clear()
        pending_followups.clear()
        perms.cancel_all()
        cancel_browser_waits()
    elif c == "browser_result":
        w = _browser_waits.get(cmd.get("id"))
        if w:
            w[1] = cmd.get("text", "")
            w[0].set()
    elif c == "permission":
        print(f"[perm] answer {cmd.get('id')} = {cmd.get('decision')}", file=sys.stderr, flush=True)
        perms.answer(cmd["id"], cmd.get("decision", "no"))
    elif c == "undo":
        if busy.locked():
            return emit({"type": "error", "message": "Wait for the answer to finish before undoing."})
        cid = cmd.get("chat_id") or ""
        files = Checkpoints(CHECKPOINT_DIR, label=cid).undo_last()
        names = [os.path.relpath(f, mc.CWD) if f.startswith(mc.CWD) else f for f in files]
        chat = load_chat(cid)
        if chat and names:      # tell the model next time, so it doesn't assume its edits are still there
            chat["messages"].append({"role": "user", "hidden": True,
                                     "undo_note": f"Undid changes to {len(names)} file(s): {', '.join(names)}",
                                     "content": "[Note: the user undid the file changes from your previous reply. "
                                                "These files are back to how they were before: " + ", ".join(names) + "]"})
            save_chat(chat)
        emit({"type": "undo_done", "chat_id": cid, "files": names})
    elif c == "get_memory":
        emit({"type": "memory", "text": guards.read_memory()})
    elif c == "set_memory":
        os.makedirs(os.path.dirname(guards.MEMORY_PATH), exist_ok=True)
        with open(guards.MEMORY_PATH, "w", encoding="utf-8") as f:
            f.write((cmd.get("text") or "").strip() + "\n")
        emit({"type": "memory", "text": guards.read_memory()})
    elif c == "list_chats":
        emit({"type": "chats", "chats": list_chats()})
    elif c == "open_chat":
        chat = load_chat(cmd["id"]) or {"id": cmd["id"], "title": "", "messages": []}
        size = sum(guards.message_chars(m) for m in chat["messages"])
        emit({"type": "chat", "id": chat["id"], "title": chat.get("title", ""), "goal": goal_state.get("condition", "")
              if goal_state.get("chat") == chat["id"] else "",
              "context_pct": min(100, round(100 * size / mc.CHARS_PER_TOKEN / mc.CONTEXT_TOKENS)),
              "messages": [m for m in chat["messages"] if m["role"] != "system"]})
    elif c == "delete_chat":
        try:
            os.remove(chat_path(cmd["id"]))
        except OSError:
            pass
        emit({"type": "chats", "chats": list_chats()})
    elif c == "set_cwd":
        if os.path.isdir(cmd["path"]):
            settings["cwd"] = mc.CWD = cmd["path"]
            save_settings()
        emit_status("ready" if client else "loading")
    elif c == "set_yolo":
        settings["yolo"] = perms.yolo = bool(cmd.get("value"))
        if not perms.yolo:
            settings["permission_mode"] = perms.mode
        save_settings()
        emit_status("ready" if client else "loading")
    elif c == "set_context":
        settings["context_tokens"] = int(cmd.get("tokens") or 0)      # 0 = auto
        save_settings()
        if client and is_gguf(settings.get("model")):
            if busy.locked():
                return emit({"type": "error", "message": "Wait for the answer to finish."})
            threading.Thread(target=load_model, args=(settings["model"],), daemon=True).start()
            return
        if client:
            update_context(settings["model"], model_size_gb(settings["model"]))
        emit_status("ready" if client else "loading", context_info.get("note", ""))
    elif c == "set_model":
        if busy.locked():
            return emit({"type": "error", "message": "Wait for the current answer to finish."})
        name = (cmd.get("model") or "").strip()
        if models.split_hf_gguf(name):
            pass        # a GGUF on Hugging Face: load_gguf downloads it
        elif name.startswith(("/", "~", ".")) or name.lower().endswith(".gguf"):      # a folder the user located
            try:
                name = models.resolve_location(name)
            except models.ModelError as e:
                msg = str(e)
                path = os.path.expanduser(name)
                if path.lower().endswith(".gguf") and os.path.isfile(path):
                    gb, limit = os.path.getsize(path) / 1e9, ram_gb() * 0.65
                    if gb > limit - 0.5:
                        msg += (f" Also, at {gb:.1f} GB it is bigger than this Mac can give a model (about "
                                f"{limit:.0f} GB), so even an MLX version of this size won't fit. Models that fit: "
                                "Qwen3-14B-4bit (8.3 GB) or Qwen2.5-Coder-14B-Instruct-4bit (8.3 GB).")
                return emit({"type": "error", "message": msg})
            paths = settings.setdefault("model_paths", [])
            if name not in paths:
                paths.append(name)
                save_settings()
        threading.Thread(target=load_model, args=(name, settings.get("model")), daemon=True).start()
    elif c == "probe_remote":
        threading.Thread(target=probe_remote,
                         args=(cmd.get("ssh_host", ""), cmd.get("remote_port", 11434)), daemon=True).start()
    elif c == "add_remote":
        r = {"id": uuid.uuid4().hex[:10], "name": cmd.get("name") or cmd.get("ssh_host"),
             "ssh_host": cmd.get("ssh_host", ""), "remote_host": cmd.get("remote_host", "127.0.0.1"),
             "remote_port": int(cmd.get("remote_port", 11434)), "model": cmd.get("model", ""),
             "context_tokens": int(cmd.get("context_tokens") or 32768)}
        settings.setdefault("remotes", []).append(r)
        save_settings()
        emit_models()
        if cmd.get("use") and not busy.locked():
            threading.Thread(target=load_model, args=("remote:" + r["id"], settings.get("model")),
                             daemon=True).start()
    elif c == "remove_remote":
        settings["remotes"] = [r for r in settings.get("remotes", []) if r.get("id") != cmd.get("id")]
        save_settings()
        emit_models()
    elif c == "list_models":
        threading.Thread(target=emit_models, daemon=True).start()
    elif c == "forget_model":
        settings["model_paths"] = [p for p in settings.get("model_paths", []) if p != cmd.get("path")]
        save_settings()
        emit_models()


def _on_term(signum, frame):
    stop_llama()
    stop_tunnel()
    os._exit(0)


def main():
    kill_orphan_llama()
    signal.signal(signal.SIGTERM, _on_term)
    print(f"engine started (pid {os.getpid()}, python {sys.version.split()[0]})", file=sys.stderr, flush=True)
    emit({"type": "chats", "chats": list_chats()})
    fallback = settings["model"] if not str(settings["model"]).startswith(("remote:", "/")) \
        and not str(settings["model"]).lower().endswith(".gguf") else mc.DEFAULT_MLX_MODEL
    threading.Thread(target=load_model, args=(settings["model"], fallback), daemon=True).start()
    threading.Thread(target=emit_models, daemon=True).start()
    ext.JOBS.cleanup()

    threading.Thread(target=ext.start_mcp, args=(mcp_register, settings, mcp_log, emit_mcp), daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            handle(json.loads(line))
        except Exception as e:
            traceback.print_exc()
            emit({"type": "error", "message": f"Bad command: {e}"})
    shutting_down.set()
    stop_flag.set()
    perms.cancel_all()
    ext.stop_mcp()
    stop_llama()
    stop_tunnel()


if __name__ == "__main__":
    main()
