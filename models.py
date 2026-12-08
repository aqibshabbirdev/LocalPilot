"""
Model management: find models on this Mac, check a folder the user picked, list recommended models.

A usable model folder has config.json + .safetensors weights (MLX format, e.g. from mlx-community).
"""
import importlib.util
import json
import os
import platform
import shutil
import sys

HF_HUB = os.path.join(os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface")), "hub")

GGUF_MSG = ("This is a .gguf file. This app runs models with Apple MLX, which can't load GGUF. "
            "Search Hugging Face for the same model from 'mlx-community' (for example "
            "mlx-community/Qwen3-14B-4bit) and use that instead.")

RECOMMENDED = [
    {"name": "mlx-community/Qwen3-4B-Instruct-2507-4bit", "about": "Fast, good at tools", "size_gb": 2.3},
    {"name": "mlx-community/Qwen3-8B-4bit", "about": "Smarter, thinks before answering", "size_gb": 4.6},
    {"name": "mlx-community/Qwen3-14B-4bit", "about": "Smartest that fits a 16 GB Mac", "size_gb": 8.3},
    {"name": "mlx-community/Qwen2.5-Coder-7B-Instruct-4bit", "about": "Coding, fast", "size_gb": 4.3},
    {"name": "mlx-community/Qwen2.5-Coder-14B-Instruct-4bit", "about": "Coding, best quality", "size_gb": 8.3},
]

# Where MLX can't run (Intel Macs, Windows, Linux, or an app without MLX): GGUF files for llama.cpp.
# The name is "<repo>/<file>.gguf"; the engine downloads that one file.
RECOMMENDED_GGUF = [
    {"name": "bartowski/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-Q4_K_M.gguf", "label": "SmolLM2-135M",
     "about": "Tiny (about 100 MB): chat only, cannot edit files or run commands", "size_gb": 0.105},
    {"name": "unsloth/Qwen3-0.6B-GGUF/Qwen3-0.6B-Q4_K_M.gguf", "label": "Qwen3-0.6B",
     "about": "Smallest that can use tools: simple file edits, for old or 4 GB computers", "size_gb": 0.4},
    {"name": "unsloth/Qwen3-1.7B-GGUF/Qwen3-1.7B-Q4_K_M.gguf", "label": "Qwen3-1.7B",
     "about": "Small and quick, for 8 GB computers", "size_gb": 1.1},
    {"name": "unsloth/Qwen3-4B-Instruct-2507-GGUF/Qwen3-4B-Instruct-2507-Q4_K_M.gguf", "label": "Qwen3-4B-Instruct-2507",
     "about": "Fast, good at tools", "size_gb": 2.5},
    {"name": "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
     "label": "Qwen2.5-Coder-7B", "about": "Coding, fast", "size_gb": 4.7},
    {"name": "unsloth/Qwen3-8B-GGUF/Qwen3-8B-Q4_K_M.gguf", "label": "Qwen3-8B",
     "about": "Smarter, thinks before answering", "size_gb": 5.0},
    {"name": "unsloth/Qwen3-14B-GGUF/Qwen3-14B-Q4_K_M.gguf", "label": "Qwen3-14B",
     "about": "Smartest here, needs 16 GB", "size_gb": 9.0},
]


def mlx_ok():
    """MLX runs only on Apple Silicon Macs, and only if this app's Python has it."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return False
    try:
        return importlib.util.find_spec("mlx_lm") is not None
    except (ImportError, ValueError):
        return False


def recommended():
    return ("mlx", RECOMMENDED) if mlx_ok() else ("gguf", RECOMMENDED_GGUF)


def split_hf_gguf(name):
    """'owner/repo/file.gguf' → ('owner/repo', 'file.gguf'); None for a path on disk."""
    n = (name or "").strip()
    if not n.lower().endswith(".gguf") or os.path.isabs(os.path.expanduser(n)) or re_drive(n):
        return None
    parts = n.split("/")
    if len(parts) < 3 or os.path.exists(os.path.expanduser(n)):
        return None
    return "/".join(parts[:2]), "/".join(parts[2:])


def re_drive(n):
    return len(n) > 2 and n[1] == ":" and n[0].isalpha()


def hf_gguf_local(name):
    """Path of an already-downloaded 'owner/repo/file.gguf', or None (no network)."""
    hf = split_hf_gguf(name)
    if not hf:
        return None
    try:
        from huggingface_hub import hf_hub_download
        return hf_hub_download(hf[0], hf[1], local_files_only=True)
    except Exception:
        return None


def find_hf_ggufs():
    """GGUF files downloaded into the Hugging Face cache: [{name: 'owner/repo/file.gguf', path, label, size_gb}]."""
    out = []
    if not os.path.isdir(HF_HUB):
        return out
    for d in sorted(os.listdir(HF_HUB)):
        if not d.startswith("models--"):
            continue
        repo = repo_name_from_cache(d)
        for snap in _snapshot_dirs(os.path.join(HF_HUB, d))[:1]:
            for root, _, files in os.walk(snap):
                for f in files:
                    p = os.path.join(root, f)
                    if not f.lower().endswith(".gguf") or not os.path.isfile(p) or "mmproj" in f.lower():
                        continue
                    rel = os.path.relpath(p, snap).replace(os.sep, "/")
                    out.append({"name": f"{repo}/{rel}", "path": p, "label": os.path.splitext(f)[0],
                                "size_gb": round(os.path.getsize(p) / 1e9, 3)})
    return out


class ModelError(ValueError):
    pass


LLAMA_EXE = "llama-server.exe" if os.name == "nt" else "llama-server"
BUNDLED_LLAMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llama", LLAMA_EXE)


def llama_server_path():
    """llama.cpp's server: the copy shipped with the app, else one installed (the app's PATH may not
    include Homebrew)."""
    for p in (BUNDLED_LLAMA, shutil.which("llama-server"), "/opt/homebrew/bin/llama-server",
              "/usr/local/bin/llama-server"):
        if p and os.path.exists(p):
            return p
    return None


def gguf_info(path):
    """Name, base model and size from a .gguf file's header (no need to load it)."""
    import struct
    info = {"size_gb": round(os.path.getsize(path) / 1e9, 3)}
    want = {"general.name", "general.architecture", "general.size_label", "general.base_model.0.repo_url",
            "general.base_model.0.name"}
    sizes = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
    try:
        with open(path, "rb") as f:
            rd = lambda fmt: struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))[0]
            rs = lambda: f.read(rd("Q")).decode("utf-8", "replace")

            def skip(t):
                if t == 8:
                    f.seek(rd("Q"), 1)
                elif t == 9:
                    it, n = rd("I"), rd("Q")
                    if it == 8:
                        for _ in range(n):
                            f.seek(rd("Q"), 1)
                    else:
                        f.seek(n * struct.calcsize("<" + sizes[it]), 1)
                else:
                    f.seek(struct.calcsize("<" + sizes[t]), 1)

            if f.read(4) != b"GGUF":
                return info
            rd("I"); rd("Q"); n = rd("Q")
            for _ in range(n):
                k, t = rs(), rd("I")
                if k in want and t == 8:
                    info[k.split(".", 1)[1]] = rs()
                else:
                    skip(t)
    except (OSError, struct.error, KeyError):
        pass
    return info


def gguf_message(path):
    i = gguf_info(path)
    name = i.get("name") or os.path.basename(path)
    base = i.get("base_model.0.repo_url", "").replace("https://huggingface.co/", "")
    msg = (f"'{name}' ({i['size_gb']} GB) is a GGUF file. This app runs models with Apple MLX, which can't load "
           "GGUF files. Look for an MLX version on Hugging Face (from mlx-community)")
    msg += f", e.g. search for '{base.split('/')[-1]}'." if base else "."
    return msg


def supports_tools(path):
    """Does the model's chat template know about tools (needed for files, commands, search)?"""
    for name in ("chat_template.jinja", "tokenizer_config.json", "chat_template.json"):
        p = os.path.join(path, name)
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        if name == "tokenizer_config.json":
            try:
                text = json.dumps(json.loads(text).get("chat_template", ""))
            except ValueError:
                pass
        if "tool" in text:
            return True
    return False


def inspect_dir(path):
    """Describe a model folder, or None if it isn't one. Marks folders with missing weight files."""
    try:
        files = os.listdir(path)
    except OSError:
        return None
    weights = [f for f in files if f.endswith(".safetensors")]
    if "config.json" not in files or not weights:
        return None
    needed = set(weights)
    idx = os.path.join(path, "model.safetensors.index.json")
    if os.path.exists(idx):
        try:
            with open(idx) as f:
                needed |= set(json.load(f).get("weight_map", {}).values())
        except ValueError:
            pass
    size, missing = 0, 0
    for w in needed:
        p = os.path.join(path, w)
        if os.path.exists(p):              # follows Hugging Face cache symlinks
            size += os.path.getsize(p)
        else:
            missing += 1
    return {"path": path, "size_gb": round(size / 1e9, 2), "tools": supports_tools(path), "complete": missing == 0}


def _snapshot_dirs(repo_dir):
    snaps = os.path.join(repo_dir, "snapshots")
    if not os.path.isdir(snaps):
        return []
    dirs = [os.path.join(snaps, s) for s in os.listdir(snaps)]
    return sorted((d for d in dirs if os.path.isdir(d)), key=os.path.getmtime, reverse=True)


def resolve_location(path):
    """Turn whatever the user picked (a model folder, a file inside it, a Hugging Face cache folder,
    or a folder that contains one model) into the real model folder. Raises ModelError with a clear reason."""
    p = os.path.realpath(os.path.expanduser(path))
    if p.lower().endswith(".gguf"):
        if not os.path.isfile(p):
            raise ModelError(f"{path} doesn't exist.")
        if llama_server_path():
            return p                      # runs through llama.cpp
        raise ModelError(gguf_message(p) + " Or install llama.cpp to run GGUF files.")
    if os.path.isfile(p):
        p = os.path.dirname(p)
    if not os.path.isdir(p):
        raise ModelError(f"{path} doesn't exist.")
    candidates = [p] + _snapshot_dirs(p)
    try:
        subs = sorted(os.path.join(p, s) for s in os.listdir(p) if os.path.isdir(os.path.join(p, s)))
    except OSError:
        subs = []
    candidates += subs
    for s in subs:
        candidates += _snapshot_dirs(s)
    incomplete = None
    for c in candidates:
        info = inspect_dir(c)
        if info and info["complete"]:
            return c
        if info and not info["complete"]:
            incomplete = c
    if incomplete:
        raise ModelError("This model's download isn't finished (some weight files are missing). "
                         "Download it again, then pick it.")
    try:
        ggufs = sorted(f for f in os.listdir(p) if f.lower().endswith(".gguf"))
    except OSError:
        ggufs = []
    if ggufs:
        if llama_server_path():
            return os.path.join(p, ggufs[0])
        raise ModelError(GGUF_MSG)
    raise ModelError("No model found in this folder. A model folder contains config.json and .safetensors files "
                     "(MLX models from 'mlx-community' on Hugging Face).")


def repo_name_from_cache(dir_name):
    """'models--mlx-community--Qwen3-4B-4bit' -> 'mlx-community/Qwen3-4B-4bit'."""
    return dir_name[len("models--"):].replace("--", "/", 1)


def find_downloaded():
    """Complete models in the Hugging Face cache: [{name, path, size_gb, tools}]."""
    out = []
    if not os.path.isdir(HF_HUB):
        return out
    for d in sorted(os.listdir(HF_HUB)):
        if not d.startswith("models--"):
            continue
        for snap in _snapshot_dirs(os.path.join(HF_HUB, d)):
            info = inspect_dir(snap)
            if info and info["complete"]:
                out.append({"name": repo_name_from_cache(d), **info})
                break
    return out


def downloaded_bytes(repo):
    """How much of a repo is in the cache so far (finished + partial files)."""
    blobs = os.path.join(HF_HUB, "models--" + repo.replace("/", "--"), "blobs")
    total = 0
    for root, _, files in os.walk(blobs):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def short_label(name):
    base = os.path.basename(name.rstrip("/"))
    return base.replace("-4bit", "").replace("-Instruct", "")


def find_gguf_files(extra_paths=()):
    """GGUF files in the Hugging Face cache folder (top level) and any the user located."""
    out, seen = [], set()
    candidates = []
    if os.path.isdir(HF_HUB):
        candidates += [os.path.join(HF_HUB, f) for f in os.listdir(HF_HUB) if f.lower().endswith(".gguf")]
    candidates += [p for p in extra_paths if p.lower().endswith(".gguf")]
    for p in candidates:
        rp = os.path.realpath(p)
        if rp in seen or not os.path.isfile(rp):
            continue
        seen.add(rp)
        i = gguf_info(rp)
        out.append({"name": rp, "path": rp, "label": i.get("name") or os.path.basename(rp),
                    "size_gb": i["size_gb"], "tools": True, "ctx": None})
    return out
