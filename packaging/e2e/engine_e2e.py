"""End-to-end check of a packaged engine: run it with the package's own Python and drive it like the app.

Usage: <package-python> engine_e2e.py <engine-dir>
Checks: the engine starts; it offers GGUF models; it downloads a small GGUF and runs it with the bundled
llama-server; the model answers; shell commands (and background jobs) run; search works without grep.
"""
import json, os, shutil, subprocess, sys, tempfile, threading, time

ENGINE = os.path.abspath(sys.argv[1])
MODEL = "unsloth/Qwen3-0.6B-GGUF/Qwen3-0.6B-Q4_K_M.gguf"
failures = []


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


# ── 1. tools, called directly in the package's Python ──
sys.path.insert(0, ENGINE)
work = tempfile.mkdtemp()
os.chdir(work)
import mini_claude as mc          # noqa: E402
import extensions as ext          # noqa: E402
mc.CWD = work
print("shell:", ext.shell_name(), flush=True)
r = mc.bash("echo hello-from-shell")
check("hello-from-shell" in r, "bash tool runs a command")
r = mc.bash("sleep 20", max_wait_ms=500)
check("status: running" in r, "long command moves to the background")
pid = int(r.split("pid: ")[1].split()[0])
if os.name == "nt":
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
else:
    os.kill(pid, 9)
mc.write_file("src/app.py", "def main():\n    return 42\n")
check("Wrote" in mc.write_file("notes.txt", "a\r\nb\r\n") and open("notes.txt", newline="").read() == "a\r\nb\r\n",
      "write_file keeps CRLF as-is")
check("src/app.py" in mc.glob_files("**/*.py"), "glob finds files with / paths")
check("return 42" in mc.grep("return 4\\d"), "grep tool finds text")
found, err = mc._py_grep("return 4\\d", work, "content", None, False)
check(not err and any("return 42" in l for l in found), "grep works without rg/grep (pure Python)")

# ── 2. the engine over its JSON protocol, like the app drives it ──
p = subprocess.Popen([sys.executable, "-u", "engine.py"], cwd=ENGINE, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=open(os.path.join(work, "engine.err"), "w"),
                     text=True, encoding="utf-8", bufsize=1)
send = lambda c: (p.stdin.write(json.dumps(c) + "\n"), p.stdin.flush())
st = {"models": None, "state": "", "text": "", "end": False, "errors": []}


def reader():
    for line in p.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "models":
            st["models"] = ev
        elif t == "status":
            st["state"] = ev.get("state")
        elif t == "text":
            st["text"] += ev["text"]
        elif t == "turn_end":
            st["end"] = True
        elif t == "error":
            st["errors"].append(ev.get("message"))
            print("engine error:", ev.get("message"), flush=True)


threading.Thread(target=reader, daemon=True).start()
send({"cmd": "hello", "features": ["ask"]})
t0 = time.time()
while st["models"] is None and time.time() - t0 < 90:
    time.sleep(0.5)
m = st["models"] or {}
check(m.get("kind") == "gguf", f"engine offers GGUF models here (kind={m.get('kind')})")
send({"cmd": "set_model", "model": MODEL})
t0 = time.time()
time.sleep(3)
while time.time() - t0 < 900:
    cur = [r for r in (st["models"] or {}).get("models", []) if r.get("current")]
    if st["state"] == "ready" and cur and "Qwen3-0.6B" in cur[0].get("name", ""):
        break
    time.sleep(1)
check(st["state"] == "ready", "small GGUF downloads and starts in the bundled llama-server")
send({"cmd": "send", "chat_id": "e2e1", "attachments": [], "text": "Reply with just the word: pong /no_think"})
t0 = time.time()
while not st["end"] and time.time() - t0 < 300:
    time.sleep(1)
print("model said:", repr(st["text"].strip()[-120:]), flush=True)
check(st["end"] and "pong" in st["text"].lower(), "the model answers through llama-server")
send({"cmd": "delete_chat", "id": "e2e1"})
p.stdin.close()             # the app closing: the engine must exit and stop llama-server
try:
    p.wait(30)
    check(True, "engine exits when the app closes its input")
except subprocess.TimeoutExpired:
    p.kill()
    check(False, "engine exits when the app closes its input")
time.sleep(2)
if os.name == "nt":
    left = subprocess.run(["tasklist", "/FI", "IMAGENAME eq llama-server.exe"], capture_output=True, text=True).stdout
    check("llama-server.exe" not in left, "llama-server is stopped with the engine")
with open(os.path.join(work, "engine.err"), encoding="utf-8", errors="replace") as f:
    tb = [l for l in f if "Traceback" in l]
check(not tb, f"no Python tracebacks in the engine log ({len(tb)})")
if tb:
    print(open(os.path.join(work, "engine.err"), encoding="utf-8", errors="replace").read()[-3000:])
shutil.rmtree(work, ignore_errors=True)
print(f"\n{len(failures)} failure(s)" + (": " + "; ".join(failures) if failures else ""))
sys.exit(1 if failures else 0)
