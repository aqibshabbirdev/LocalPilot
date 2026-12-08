"""
Use Mac apps the way a screen reader does: read an app's buttons and fields as a numbered list, then click,
type, press keys or pick menu items by number. Everything goes through the macOS Accessibility API (ctypes,
no extra packages), so it works on the app in the background and the model needs no vision.

Needs the Accessibility permission for LocalPilot (System Settings → Privacy & Security → Accessibility).
"""
import ctypes
import ctypes.util
import re
import subprocess
import sys
import time

AVAILABLE = sys.platform == "darwin"

# ───────────────────────── safety ─────────────────────────
# Clicking or typing on these always asks the user first, even in "Don't ask" mode.
DANGER = re.compile(
    r"\b(send|delete|remove|erase|trash|pay|payment|buy|purchase|order|checkout|check out|submit|post|publish|"
    r"tweet|reply|transfer|withdraw|sign out|log ?out|uninstall|format|empty|discard|confirm|accept|agree|"
    r"allow|install|share|invite|unsubscribe|cancel subscription)\b", re.I)
CHAT_APPS = re.compile(r"mail|messages|whatsapp|slack|teams|discord|telegram|signal|outlook|skype|zoom", re.I)
SECURE_ROLES = {"AXSecureTextField"}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXSecureTextField"}
ACTION_ROLES = {"AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXLink",
                "AXMenuItem", "AXMenuBarItem", "AXTab", "AXSlider", "AXIncrementor", "AXDisclosureTriangle",
                "AXCell", "AXRow", "AXSwitch", "AXToggle", "AXColorWell", "AXDockItem"} | TEXT_ROLES
SKIP_ROLES = {"AXScrollBar", "AXValueIndicator", "AXGrowArea", "AXMenuBar", "AXRuler", "AXLayoutItem"}

MAX_ELEMENTS = 150
MAX_DEPTH = 25

# ───────────────────────── CoreFoundation / Accessibility via ctypes ─────────────────────────
_cf = _ax = None
UTF8 = 0x08000100
P = ctypes.c_void_p


def _lib():
    global _cf, _ax
    if _cf is None:
        _cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        _ax = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        for name, res, args in [
            ("CFStringCreateWithCString", P, [P, ctypes.c_char_p, ctypes.c_uint32]),
            ("CFStringGetLength", ctypes.c_long, [P]),
            ("CFStringGetMaximumSizeForEncoding", ctypes.c_long, [ctypes.c_long, ctypes.c_uint32]),
            ("CFStringGetCString", ctypes.c_bool, [P, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]),
            ("CFGetTypeID", ctypes.c_ulong, [P]),
            ("CFStringGetTypeID", ctypes.c_ulong, []),
            ("CFArrayGetTypeID", ctypes.c_ulong, []),
            ("CFBooleanGetTypeID", ctypes.c_ulong, []),
            ("CFNumberGetTypeID", ctypes.c_ulong, []),
            ("CFArrayGetCount", ctypes.c_long, [P]),
            ("CFArrayGetValueAtIndex", P, [P, ctypes.c_long]),
            ("CFBooleanGetValue", ctypes.c_bool, [P]),
            ("CFNumberGetValue", ctypes.c_bool, [P, ctypes.c_int, P]),
            ("CFRetain", P, [P]),
            ("CFRelease", None, [P]),
            ("CFDictionaryCreate", P, [P, ctypes.POINTER(P), ctypes.POINTER(P), ctypes.c_long, P, P]),
        ]:
            f = getattr(_cf, name)
            f.restype, f.argtypes = res, args
        for name, res, args in [
            ("AXIsProcessTrusted", ctypes.c_bool, []),
            ("AXIsProcessTrustedWithOptions", ctypes.c_bool, [P]),
            ("AXUIElementCreateApplication", P, [ctypes.c_int]),
            ("AXUIElementCopyAttributeValue", ctypes.c_int, [P, P, ctypes.POINTER(P)]),
            ("AXUIElementSetAttributeValue", ctypes.c_int, [P, P, P]),
            ("AXUIElementPerformAction", ctypes.c_int, [P, P]),
            ("AXUIElementCopyActionNames", ctypes.c_int, [P, ctypes.POINTER(P)]),
            ("AXUIElementIsAttributeSettable", ctypes.c_int, [P, P, ctypes.POINTER(ctypes.c_bool)]),
            ("AXUIElementSetMessagingTimeout", ctypes.c_int, [P, ctypes.c_float]),
            ("CGEventCreateKeyboardEvent", P, [P, ctypes.c_uint16, ctypes.c_bool]),
            ("CGEventSetFlags", None, [P, ctypes.c_uint64]),
            ("CGEventKeyboardSetUnicodeString", None, [P, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16)]),
            ("CGEventPostToPid", None, [ctypes.c_int, P]),
        ]:
            f = getattr(_ax, name)
            f.restype, f.argtypes = res, args
    return _cf, _ax


_strings = {}


def _s(text):
    """A CFString for an attribute or action name (kept for the life of the process)."""
    cf, _ = _lib()
    if text not in _strings:
        _strings[text] = cf.CFStringCreateWithCString(None, text.encode(), UTF8)
    return _strings[text]


def _to_py(ref):
    """CFString / CFBoolean / CFNumber → Python value; anything else → None."""
    cf, _ = _lib()
    if not ref:
        return None
    t = cf.CFGetTypeID(ref)
    if t == cf.CFStringGetTypeID():
        size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(ref), UTF8) + 1
        buf = ctypes.create_string_buffer(size)
        return buf.value.decode("utf-8", "replace") if cf.CFStringGetCString(ref, buf, size, UTF8) else ""
    if t == cf.CFBooleanGetTypeID():
        return bool(cf.CFBooleanGetValue(ref))
    if t == cf.CFNumberGetTypeID():
        d = ctypes.c_double()
        cf.CFNumberGetValue(ref, 13, ctypes.byref(d))      # kCFNumberDoubleType
        return int(d.value) if d.value.is_integer() else round(d.value, 2)
    return None


def _copy(el, attr):
    """Copy an attribute (caller owns the result and must CFRelease it). None if missing."""
    _, ax = _lib()
    out = P()
    if ax.AXUIElementCopyAttributeValue(el, _s(attr), ctypes.byref(out)) != 0:
        return None
    return out.value


def _attr(el, attr):
    """A simple attribute as a Python value."""
    cf, _ = _lib()
    ref = _copy(el, attr)
    if not ref:
        return None
    try:
        return _to_py(ref)
    finally:
        cf.CFRelease(ref)


def _children(el, attr="AXChildren"):
    """Child elements (each retained; caller releases)."""
    cf, _ = _lib()
    arr = _copy(el, attr)
    if not arr:
        return []
    try:
        if cf.CFGetTypeID(arr) != cf.CFArrayGetTypeID():
            return [arr] if attr != "AXChildren" else []
        return [cf.CFRetain(cf.CFArrayGetValueAtIndex(arr, i)) for i in range(cf.CFArrayGetCount(arr))]
    finally:
        if cf.CFGetTypeID(arr) == cf.CFArrayGetTypeID():
            cf.CFRelease(arr)


def _actions(el):
    cf, ax = _lib()
    arr = P()
    if ax.AXUIElementCopyActionNames(el, ctypes.byref(arr)) != 0 or not arr.value:
        return []
    try:
        return [_to_py(cf.CFArrayGetValueAtIndex(arr.value, i)) for i in range(cf.CFArrayGetCount(arr.value))]
    finally:
        cf.CFRelease(arr.value)


def _settable(el, attr):
    _, ax = _lib()
    ok = ctypes.c_bool(False)
    return ax.AXUIElementIsAttributeSettable(el, _s(attr), ctypes.byref(ok)) == 0 and ok.value


def _set_string(el, attr, text):
    cf, ax = _lib()
    ref = cf.CFStringCreateWithCString(None, text.encode(), UTF8)
    try:
        return ax.AXUIElementSetAttributeValue(el, _s(attr), ref)
    finally:
        cf.CFRelease(ref)


def _set_bool(el, attr, value):
    cf, ax = _lib()
    ref = P.in_dll(cf, "kCFBooleanTrue" if value else "kCFBooleanFalse")
    return ax.AXUIElementSetAttributeValue(el, _s(attr), ref)


def trusted(prompt=False):
    """Does LocalPilot have the Accessibility permission? prompt=True shows macOS's own request once."""
    if not AVAILABLE:
        return False
    cf, ax = _lib()
    if not prompt:
        return ax.AXIsProcessTrusted()
    key = P.in_dll(ax, "kAXTrustedCheckOptionPrompt")
    val = P.in_dll(cf, "kCFBooleanTrue")
    kcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
    vcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
    d = cf.CFDictionaryCreate(None, (P * 1)(key), (P * 1)(val), 1, kcb, vcb)
    try:
        return ax.AXIsProcessTrustedWithOptions(d)
    finally:
        cf.CFRelease(d)


_asked = False
NO_PERMISSION = ("LocalPilot can't control apps yet: it needs the Accessibility permission. Tell the user: open "
                 "System Settings → Privacy & Security → Accessibility, turn on LocalPilot, then ask again. "
                 "(After an app update they may need to turn it off and on once.)")


def _need_permission():
    global _asked
    if trusted():
        return None
    if not _asked:
        _asked = True
        trusted(prompt=True)
    return NO_PERMISSION


# ───────────────────────── apps ─────────────────────────
def running_apps():
    """[(name, pid)] of apps with windows (Foreground apps), from lsappinfo (no permission needed)."""
    try:
        out = subprocess.run(["lsappinfo", "list"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    apps = []
    # one block per app, starting with:  12) "Name" ASN:...   (the pid line's layout varies between apps)
    for block in re.split(r"(?m)^\s*\d+\) ", out)[1:]:
        m = re.match(r'"(.*?)" ASN:', block)
        pid = re.search(r"\bpid ?= ?(\d+)", block)
        if m and pid and 'type="Foreground"' in block:
            apps.append((m.group(1).replace("\u200e", "").strip(), int(pid.group(1))))
    return apps


def find_app(app):
    """pid of a running app by name (case-insensitive, exact first, then prefix/substring)."""
    apps = running_apps()
    want = (app or "").strip().lower().removesuffix(".app")
    for test in (lambda n: n.lower() == want, lambda n: n.lower().startswith(want), lambda n: want in n.lower()):
        for n, pid in apps:
            if want and test(n):
                return n, pid
    return None, None


# ───────────────────────── reading the UI ─────────────────────────
class Snapshot:
    """The numbered elements from the last read, so click/type can use the numbers."""
    app = ""
    pid = 0
    elements = {}      # n -> (AXUIElementRef, role, label)


SNAP = Snapshot()


def _release_snapshot():
    cf, _ = _lib()
    for el, _, _ in SNAP.elements.values():
        cf.CFRelease(el)
    SNAP.elements = {}


def _clip(text, n=80):
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def _describe(el, role):
    """'Button "Save"' style label from title/description/value/placeholder."""
    bits = []
    for attr in ("AXTitle", "AXDescription"):
        v = _attr(el, attr)
        if isinstance(v, str) and v.strip() and _clip(v) not in bits:
            bits.append(_clip(v))
    if role not in SECURE_ROLES:
        v = _attr(el, "AXValue")
        if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
            bits.append(("value=" if bits or role in TEXT_ROLES else "") + '"' + _clip(v, 120 if role in
                                                                                     TEXT_ROLES else 80) + '"')
        elif isinstance(v, bool) and role in ("AXCheckBox", "AXRadioButton", "AXSwitch", "AXToggle"):
            bits.append("on" if v else "off")
    ph = _attr(el, "AXPlaceholderValue")
    if isinstance(ph, str) and ph.strip():
        bits.append(f'placeholder "{_clip(ph)}"')
    if _attr(el, "AXEnabled") is False:
        bits.append("disabled")
    if role in TEXT_ROLES and _attr(el, "AXFocused") is True:
        bits.append("focused")
    return " ".join(b if b.startswith(("value=", "placeholder", '"')) or b in ("on", "off", "disabled", "focused")
                    else f'"{b}"' for b in bits)


CONTROL_ROLES = ACTION_ROLES - {"AXRow", "AXCell"}
MAX_SCAN = 900          # elements looked at before choosing which to show


def read_ui(app):
    """Number the useful elements of the app's front window. Returns text for the model."""
    cf, ax = _lib()
    name, pid = find_app(app)
    if not pid:
        names = ", ".join(n for n, _ in running_apps())
        return f"No running app called {app!r}. Open it with desktop_open first. Running apps: {names}"
    _release_snapshot()
    SNAP.app, SNAP.pid = name, pid
    root = ax.AXUIElementCreateApplication(pid)
    ax.AXUIElementSetMessagingTimeout(root, 2.0)
    lines = []
    try:
        wins = _children(root, "AXFocusedWindow") or _children(root, "AXMainWindow") or _children(root, "AXWindows")[:1]
        if not wins:
            lines.append("(no open window)")
        for win in wins[:1]:
            title = _clip(_attr(win, "AXTitle") or "", 100)
            sub = _attr(win, "AXSubrole") or ""
            lines.append(f'Window "{title}"' + (" (dialog)" if "Dialog" in sub or title in ("Open", "Save") else ""))
            found = []
            _walk(win, 0, found, False)
            lines += _choose(found)
        for w in wins:
            cf.CFRelease(w)
        menus = [_attr(m, "AXTitle") for m in _menu_items(root)]
        menus = [m for m in menus if m and m != "Apple"]
        if menus:
            lines.append("Menus (use desktop_menu): " + ", ".join(menus))
    finally:
        cf.CFRelease(root)
    return f"{name}:\n" + "\n".join(lines)


def _choose(found):
    """Keep every control; fill the rest of the budget with rows and text, in window order."""
    cf, _ = _lib()
    controls = sum(1 for f in found if f[1] in CONTROL_ROLES)
    room = max(0, MAX_ELEMENTS - controls)
    keep, lines, dropped = [], [], 0
    for depth, role, label, el in found:
        if role in CONTROL_ROLES or room > 0:
            if role not in CONTROL_ROLES:
                room -= 1
            keep.append((depth, role, label, el))
        else:
            dropped += 1
            cf.CFRelease(el)
    for n, (depth, role, label, el) in enumerate(keep, 1):
        SNAP.elements[n] = (el, role, label)
        lines.append(f"{'  ' * min(depth, 6)}[{n}] {role.removeprefix('AX')}" + (f" {label}" if label else ""))
    if dropped:
        lines.append(f"({dropped} more rows/texts not shown)")
    return lines


def _texts(el, depth=0, out=None):
    """The first few bits of text inside a row or cell, for a one-line label."""
    cf, _ = _lib()
    out = [] if out is None else out
    if depth > 4 or len(out) >= 3:
        return out
    for child in _children(el):
        try:
            role = _attr(child, "AXRole") or ""
            if role in ("AXStaticText", "AXTextField"):
                v = _attr(child, "AXValue") or _attr(child, "AXTitle") or _attr(child, "AXDescription")
                if isinstance(v, str) and v.strip() and len(out) < 3:
                    out.append(_clip(v, 60))
            elif role not in CONTROL_ROLES:
                _texts(child, depth + 1, out)
        finally:
            cf.CFRelease(child)
    return out


def _walk(el, depth, found, in_row):
    """Collect (depth, role, label, element) for everything worth showing; caller releases what it drops."""
    cf, _ = _lib()
    if depth > MAX_DEPTH or len(found) >= MAX_SCAN:
        return
    for child in _children(el):
        keep_ref = False
        try:
            role = _attr(child, "AXRole") or ""
            if role in SKIP_ROLES:
                continue
            if role in ("AXRow", "AXCell") and not in_row:
                label = _describe(child, role) or " · ".join(f'"{t}"' for t in _texts(child))
                if label:
                    found.append((depth, role, label, child))
                    keep_ref = True
                _walk(child, depth + 1, found, True)       # only controls inside a row are listed
                continue
            if in_row and role not in CONTROL_ROLES:
                _walk(child, depth + 1, found, True)
                continue
            label = _describe(child, role)
            pressable = role == "AXImage" and "AXPress" in _actions(child)
            if role in CONTROL_ROLES or pressable or (role in ("AXStaticText", "AXHeading") and label):
                found.append((depth, role, label, child))
                keep_ref = True
            if role != "AXTextArea":          # a text area's children are just its text runs
                _walk(child, depth + 1, found, in_row)
        finally:
            if not keep_ref:
                cf.CFRelease(child)


def _menu_items(root):
    cf, _ = _lib()
    bar = _children(root, "AXMenuBar")
    if not bar:
        return []
    try:
        return _children(bar[0])
    finally:
        cf.CFRelease(bar[0])


# ───────────────────────── acting ─────────────────────────
def _get(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None
    return SNAP.elements.get(n)


def describe_target(name, args):
    """Human description of what a desktop tool call will do, and a danger reason if it needs a yes."""
    if name == "desktop_click":
        e = _get(args.get("element"))
        what = f'{e[1].removeprefix("AX")} {e[2]}'.strip() if e else f"element {args.get('element')}"
        desc = f"Click {what} in {SNAP.app}"
        return desc, ("It looks like this sends, deletes, pays or confirms something." if DANGER.search(what) else "")
    if name == "desktop_type":
        e = _get(args.get("element"))
        what = f'{e[1].removeprefix("AX")} {e[2]}'.strip() if e else "the focused field"
        return f"Type {_clip(args.get('text', ''), 60)!r} into {what} in {SNAP.app}", ""
    if name == "desktop_key":
        app = args.get("app") or SNAP.app
        combo = (args.get("keys") or "").lower()
        risky = (re.search(r"\b(return|enter)\b", combo) and CHAT_APPS.search(app or "")) or \
            re.search(r"cmd\+(delete|backspace)", combo)
        return f"Press {args.get('keys')} in {app}", ("This may send a message or delete something." if risky else "")
    if name == "desktop_menu":
        path = args.get("path") or ""
        return f"Choose menu {path} in {args.get('app')}", (
            "This menu item may send, delete or confirm something." if DANGER.search(path) else "")
    if name == "desktop_open":
        return f"Open the app {args.get('app')}", ""
    if name == "applescript":
        script = args.get("script") or ""
        return "Run AppleScript:\n" + _clip(script, 400), (
            "This script may send, delete or pay for something." if DANGER.search(script) else "")
    return name, ""


def _after(app):
    time.sleep(0.5)
    return "\n\nThe window now:\n" + read_ui(app or SNAP.app)


def click(element):
    _, ax = _lib()
    e = _get(element)
    if not e:
        return f"No element [{element}] in the last read. Call desktop_read again and use its numbers."
    el, role, label = e
    acts = _actions(el)
    for act in ("AXPress", "AXConfirm", "AXPick", "AXOpen", "AXShowMenu"):
        if act in acts:
            err = ax.AXUIElementPerformAction(el, _s(act))
            if err == 0:
                return f"Clicked [{element}] {role.removeprefix('AX')} {label}." + _after(SNAP.app)
            return f"The app refused the click (AX error {err})."
    if _settable(el, "AXSelected"):
        _set_bool(el, "AXSelected", True)
        return f"Selected [{element}] {label}." + _after(SNAP.app)
    if _settable(el, "AXFocused"):
        _set_bool(el, "AXFocused", True)
        return f"Focused [{element}] {label}." + _after(SNAP.app)
    return f"[{element}] {role.removeprefix('AX')} can't be clicked (actions: {', '.join(acts) or 'none'}). Try a nearby button."


def type_text(element, text, replace=False):
    _, ax = _lib()
    if element in (None, "", 0):
        return _type_keys(SNAP.pid, text) or (f"Typed {len(text)} characters into whatever had focus. Check below "
                                              "that it landed in the right place." + _after(SNAP.app))
    e = _get(element)
    if not e:
        return f"No element [{element}] in the last read. Call desktop_read again and use its numbers."
    el, role, label = e
    if role in SECURE_ROLES or (_attr(el, "AXSubrole") or "") in SECURE_ROLES:
        return "That is a password field. LocalPilot never types passwords: ask the user to type it themselves."
    if replace and _settable(el, "AXValue") and _set_string(el, "AXValue", text) == 0:
        return f"Set [{element}] to {_clip(text, 60)!r}." + _after(SNAP.app)
    _set_bool(el, "AXFocused", True)
    if _settable(el, "AXSelectedText") and _set_string(el, "AXSelectedText", text) == 0:
        return f"Typed into [{element}]." + _after(SNAP.app)
    if _settable(el, "AXValue") and not replace:
        old = _attr(el, "AXValue")
        if isinstance(old, str) and _set_string(el, "AXValue", old + text) == 0:
            return f"Typed into [{element}]." + _after(SNAP.app)
    err = _type_keys(SNAP.pid, text)
    return err or (f"Typed into [{element}]." + _after(SNAP.app))


KEYCODES = {"return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53,
            "esc": 53, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116,
            "pagedown": 121, "forwarddelete": 117, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
            "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
            "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
            "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
            "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
            ".": 47, "`": 50}
MODS = {"cmd": 0x100000, "command": 0x100000, "shift": 0x20000, "alt": 0x80000, "option": 0x80000,
        "opt": 0x80000, "ctrl": 0x40000, "control": 0x40000, "fn": 0x800000}


def parse_combo(combo):
    """'cmd+shift+s' → (keycode, flags), or (None, error)."""
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", combo or "") if p.strip()]
    if not parts:
        return None, "No key given."
    flags = 0
    for m in parts[:-1]:
        if m not in MODS:
            return None, f"Unknown modifier {m!r} (use cmd, shift, alt, ctrl)."
        flags |= MODS[m]
    key = parts[-1].replace(" ", "")
    if key not in KEYCODES:
        return None, f"Unknown key {key!r}."
    return (KEYCODES[key], flags), None


def press_keys(app, keys):
    cf, ax = _lib()
    name, pid = find_app(app) if app else (SNAP.app, SNAP.pid)
    if not pid:
        return f"No running app called {app!r}."
    out = []
    for combo in re.sub(r"\s*\+\s*", "+", keys.strip()).split():
        parsed, err = parse_combo(combo)
        if err:
            return err
        code, flags = parsed
        for down in (True, False):
            ev = ax.CGEventCreateKeyboardEvent(None, code, down)
            ax.CGEventSetFlags(ev, flags)
            ax.CGEventPostToPid(pid, ev)
            cf.CFRelease(ev)
        out.append(combo)
        time.sleep(0.05)
    if SNAP.pid != pid:
        SNAP.app, SNAP.pid = name, pid
    return f"Pressed {' '.join(out)} in {name}." + _after(name)


def _type_keys(pid, text):
    cf, ax = _lib()
    if not pid:
        return "Read an app with desktop_read first, so I know where to type."
    for ch in text:
        raw = ch.encode("utf-16-le")
        u16 = [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]   # emoji = 2 code units
        for down in (True, False):
            ev = ax.CGEventCreateKeyboardEvent(None, 36 if ch == "\n" else 0, down)
            if ch != "\n":
                ax.CGEventKeyboardSetUnicodeString(ev, len(u16), (ctypes.c_uint16 * len(u16))(*u16))
            ax.CGEventPostToPid(pid, ev)
            cf.CFRelease(ev)
        time.sleep(0.008)
    return None


def choose_menu(app, path):
    cf, ax = _lib()
    name, pid = find_app(app)
    if not pid:
        return f"No running app called {app!r}."
    want = [p.strip().lower().rstrip(".…") for p in re.split(r"\s*(?:>|→|/)\s*", path) if p.strip()]
    root = ax.AXUIElementCreateApplication(pid)
    level = _menu_items(root)
    held = []
    try:
        for i, part in enumerate(want):
            match = None
            titles = []
            for item in level:
                t = (_attr(item, "AXTitle") or "").strip()
                titles.append(t)
                if t.lower().rstrip(".…") == part and match is None:
                    match = item
            if match is None:
                for item in level:
                    t = (_attr(item, "AXTitle") or "").lower()
                    if part in t:
                        match = item
                        break
            if match is None:
                return f"No menu item {part!r}. Items here: " + ", ".join(t for t in titles if t)
            if i == len(want) - 1:
                if _attr(match, "AXEnabled") is False:
                    return f"Menu item {path!r} is disabled right now."
                err = ax.AXUIElementPerformAction(match, _s("AXPress"))
                return (f"Chose {path} in {name}." + _after(name)) if err == 0 else f"The app refused (AX error {err})."
            sub = _children(match)
            held.extend(level)
            level = _children(sub[0]) if sub else []
            for s in sub:
                held.append(s)
        return "Empty menu path."
    finally:
        for item in level + held:
            cf.CFRelease(item)
        cf.CFRelease(root)


def open_app(app):
    r = subprocess.run(["open", "-a", app], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return f"Could not open {app!r}: {r.stderr.strip() or 'not found'}"
    for _ in range(20):
        name, pid = find_app(app)
        if pid:
            time.sleep(1.0)
            return f"Opened {name}." + ("\n\n" + read_ui(name) if trusted() else "")
        time.sleep(0.5)
    return f"Asked macOS to open {app!r}."


def run_applescript(script):
    r = subprocess.run(["osascript", "-"], input=script, capture_output=True, text=True, timeout=60)
    out = (r.stdout.strip() + ("\n" + r.stderr.strip() if r.stderr.strip() else "")).strip()
    if "-1743" in out:
        out += ("\n(macOS blocked controlling that app. The user can allow LocalPilot in System Settings → "
                "Privacy & Security → Automation.)")
    return out or "(done, no output)"


# ───────────────────────── tools ─────────────────────────
TOOL_NAMES = ("desktop_apps", "desktop_open", "desktop_read", "desktop_click", "desktop_type", "desktop_key",
              "desktop_menu", "applescript")


def register(tool, wrap_untrusted):
    """Add the desktop tools with the harness's @tool decorator."""

    @tool("desktop_apps", "List the Mac apps that are running now.", {})
    def desktop_apps():
        return "Running apps: " + ", ".join(n for n, _ in running_apps())

    @tool("desktop_open", "Open (launch) a Mac app by name, e.g. 'Notes', 'Safari', 'TextEdit'. Shows its window.",
          {"app": {"type": "string"}}, required=["app"], risky=True)
    def desktop_open(app):
        return open_app(app)

    @tool("desktop_read", "Read a running Mac app's front window as a numbered list of buttons, fields and text. "
          "Use the [numbers] with desktop_click / desktop_type. Read again after the window changes.",
          {"app": {"type": "string", "description": "app name, e.g. 'Notes'"}}, required=["app"])
    def desktop_read(app):
        return _need_permission() or wrap_untrusted(read_ui(app))

    @tool("desktop_click", "Click (press) element [n] from the last desktop_read.",
          {"element": {"type": "integer"}}, required=["element"], risky=True)
    def desktop_click(element):
        return _need_permission() or wrap_untrusted(click(element))

    @tool("desktop_type", "Type text into text field [n] from the last desktop_read (replace=true replaces what "
          "is there). Omit element to type into the focused field. Never for passwords.",
          {"element": {"type": "integer"}, "text": {"type": "string"},
           "replace": {"type": "boolean", "description": "replace the field's text (default: insert)"}},
          required=["text"], risky=True)
    def desktop_type(text, element=None, replace=False):
        return _need_permission() or wrap_untrusted(type_text(element, text, replace))

    @tool("desktop_key", "Press keys in a Mac app, e.g. 'cmd+s', 'return', 'cmd+shift+n', or several: 'down down return'.",
          {"app": {"type": "string"}, "keys": {"type": "string"}}, required=["keys"], risky=True)
    def desktop_key(keys, app=""):
        return _need_permission() or wrap_untrusted(press_keys(app, keys))

    @tool("desktop_menu", "Choose a menu bar item in a Mac app, path like 'File > Save' or 'Format > Font > Bold'.",
          {"app": {"type": "string"}, "path": {"type": "string"}}, required=["app", "path"], risky=True)
    def desktop_menu(app, path):
        return _need_permission() or wrap_untrusted(choose_menu(app, path))

    @tool("applescript", "Run an AppleScript (osascript) on this Mac, for things the other desktop tools can't do.",
          {"script": {"type": "string"}}, required=["script"], risky=True)
    def applescript(script):
        return run_applescript(script)
