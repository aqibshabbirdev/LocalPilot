"""
Checkpoints: a backup of every file before the assistant changes it, so a whole turn can be undone.

Layout:  <root>/<turn_id>/manifest.json  +  <n>.bak files
A file that did not exist before is recorded as "created" and is deleted again on undo.
Changes made by bash commands are not tracked.
"""
import json
import os
import shutil
import time
import uuid

DEFAULT_ROOT = os.path.expanduser("~/.mini-claude/checkpoints")
KEEP_TURNS = 50


class Checkpoints:
    def __init__(self, root=None, label=""):
        self.root = root or DEFAULT_ROOT
        self.label = label                    # e.g. the chat id, so undo only touches this chat
        self.turn_id = None
        self.saved = {}                       # path -> entry, for the current turn

    def begin_turn(self):
        # sortable to the nanosecond, so "latest" is always right even for turns in the same second
        self.turn_id = f"{time.time_ns():020d}-{uuid.uuid4().hex[:6]}"
        self.saved = {}

    @property
    def _dir(self):
        return os.path.join(self.root, self.turn_id)

    def save(self, path):
        """Back up `path` (once per turn) before it is changed."""
        if self.turn_id is None:
            self.begin_turn()
        path = os.path.realpath(path)
        if path in self.saved:
            return
        os.makedirs(self._dir, exist_ok=True)
        entry = {"path": path, "created": not os.path.exists(path), "backup": None}
        if not entry["created"]:
            entry["backup"] = f"{len(self.saved)}.bak"
            shutil.copy2(path, os.path.join(self._dir, entry["backup"]))
        self.saved[path] = entry
        with open(os.path.join(self._dir, "manifest.json"), "w") as f:
            json.dump({"label": self.label, "time": time.time(), "files": list(self.saved.values())}, f)
        self._prune()

    def changed_files(self):
        return list(self.saved)

    def _turns(self):
        if not os.path.isdir(self.root):
            return []
        out = []
        for d in sorted(os.listdir(self.root), reverse=True):
            mf = os.path.join(self.root, d, "manifest.json")
            try:
                with open(mf) as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            if not self.label or m.get("label") == self.label:
                out.append((d, m))
        return out

    def undo_last(self):
        """Restore the files from the most recent turn (of this label). Returns the restored paths."""
        turns = self._turns()
        if not turns:
            return []
        d, m = turns[0]
        restored = []
        for e in m["files"]:
            try:
                if e["created"]:
                    if os.path.exists(e["path"]):
                        os.remove(e["path"])
                else:
                    os.makedirs(os.path.dirname(e["path"]), exist_ok=True)
                    shutil.copy2(os.path.join(self.root, d, e["backup"]), e["path"])
                restored.append(e["path"])
            except OSError:
                pass
        shutil.rmtree(os.path.join(self.root, d), ignore_errors=True)
        if d == self.turn_id:
            self.saved = {}
        return restored

    def _prune(self):
        dirs = sorted(os.listdir(self.root))
        for d in dirs[:-KEEP_TURNS]:
            shutil.rmtree(os.path.join(self.root, d), ignore_errors=True)
