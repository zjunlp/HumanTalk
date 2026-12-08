"""Terminal helpers for the setup wizard: colours, arrow-key menus, yes/no prompts, a spinner, a progress bar.

Standard library only. Arrow-key prompts work in macOS / Linux terminals and in Windows Terminal, PowerShell
and cmd on Windows 10 and later. Where they cannot (input or output redirected, TERM=dumb, an old Windows
console) every prompt falls back to typing a number or y/n. ``NO_COLOR`` turns colours off;
``HUMANTALK_PLAIN=1`` forces the plain prompts.
"""
import math
import os
import re
import shutil
import sys
import threading
import time
import unicodedata

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")  # never crash on a symbol the console's encoding lacks
    except (AttributeError, ValueError):
        pass


def _enable_vt() -> bool:
    """Windows 10+ consoles understand ANSI escape sequences once virtual terminal processing is on."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


VT = sys.stdout.isatty() and os.environ.get("TERM") != "dumb" and _enable_vt()  # cursor movement works
COLOR = VT and not os.environ.get("NO_COLOR")

# Fonts of the classic Windows console (Consolas, raster) lack some symbols; Windows Terminal and VS Code have them.
_FANCY = os.name != "nt" or bool(os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM"))
SYM = (dict(pointer="❯", ok="✔", fail="✖", warn="▲", dot="•", ask="?") if _FANCY
       else dict(pointer=">", ok="√", fail="×", warn="!", dot="-", ask="?"))
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if _FANCY else "|/-\\"
BAR = ("█", "░") if _FANCY else ("#", "-")


# ───────────────────────────────────────────────────────────── language

LANG = "zh"


def set_lang(lang: str | None):
    global LANG
    LANG = "en" if lang == "en" else "zh"


def t(zh: str, en: str) -> str:
    """The text in the language chosen in `humantalk install` (saved in the settings)."""
    return en if LANG == "en" else zh


def detect_lang() -> str:
    """zh when the system locale is Chinese, else en."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = os.environ.get(var)
        if v:
            return "zh" if v.lower().startswith("zh") else "en"
    try:
        import locale
        name = (locale.getlocale()[0] or "").lower()
        return "zh" if name.startswith("zh") or "chinese" in name else "en"
    except Exception:
        return "en"


def interactive() -> bool:
    """Arrow-key prompts need a keyboard on stdin and a terminal on stdout that understands cursor movement."""
    if not (VT and sys.stdin.isatty()) or os.environ.get("HUMANTALK_PLAIN"):
        return False
    if os.name == "nt":
        return True
    try:
        import termios  # noqa: F401
        import tty  # noqa: F401
    except ImportError:
        return False
    return True


# ───────────────────────────────────────────────────────────── colours and widths

def _c(code: str, s) -> str:
    return f"\033[{code}m{s}\033[0m" if COLOR else str(s)


def bold(s): return _c("1", s)
def dim(s): return _c("2", s)
def green(s): return _c("32", s)
def yellow(s): return _c("33", s)
def red(s): return _c("31", s)
def cyan(s): return _c("36", s)


_ANSI = re.compile(r"\033\[[0-9;?]*[A-Za-z]")


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def width(s: str) -> int:
    """Columns ``s`` takes on screen: Chinese characters count two, colour codes none."""
    return sum(_char_width(ch) for ch in _ANSI.sub("", s))


def pad(s: str, cols: int) -> str:
    return s + " " * max(0, cols - width(s))


def fit(s: str, cols: int) -> str:
    """Cut ``s`` (which may hold colour codes) to at most ``cols`` columns, ending with an ellipsis."""
    if width(s) <= cols:
        return s
    out, used, i = [], 0, 0
    while i < len(s):
        m = _ANSI.match(s, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        w = _char_width(s[i])
        if used + w > cols - 1:
            break
        out.append(s[i])
        used += w
        i += 1
    return "".join(out) + "…" + ("\033[0m" if COLOR else "")


def columns() -> int:
    # One column of slack: some terminals draw ambiguous-width symbols (▲, █, …) two columns wide.
    return max(20, shutil.get_terminal_size((80, 24)).columns - 2)


# ───────────────────────────────────────────────────────────── screen tracking (for going back with ←)
# Everything printed through sys.stdout / sys.stderr is counted in terminal rows, so that returning to an earlier
# question can erase what was printed since. Redrawn blocks (menus, spinners, bars) are written to the raw stream
# and leave nothing behind. Output from child processes cannot be counted: it marks the screen as "dirty", and
# an erase across it is not attempted.
_SCREEN = {"rows": 0, "col": 0, "dirty": 0}
_RAW = sys.stdout


def _track(s: str):
    cols = shutil.get_terminal_size((80, 24)).columns
    for ch in _ANSI.sub("", s):
        if ch == "\n":
            _SCREEN["rows"] += 1
            _SCREEN["col"] = 0
        elif ch == "\r":
            _SCREEN["col"] = 0
        else:
            w = _char_width(ch)
            if _SCREEN["col"] + w > cols:
                _SCREEN["rows"] += 1
                _SCREEN["col"] = 0
            _SCREEN["col"] += w


class _Tracked:
    def __init__(self, stream):
        self._stream = stream

    def write(self, s):
        _track(s)
        return self._stream.write(s)

    def __getattr__(self, name):
        return getattr(self._stream, name)


if VT:
    sys.stdout, sys.stderr = _Tracked(sys.stdout), _Tracked(sys.stderr)


def mark():
    """Where the output is now; erase_to() returns here."""
    return (_SCREEN["rows"], _SCREEN["dirty"])


def dirty():
    """Something we cannot count (a child process) wrote to the terminal."""
    _SCREEN["dirty"] += 1


def erase_to(m) -> bool:
    """Erase everything printed since ``m``. False when that cannot be done reliably."""
    rows, d = m
    n = _SCREEN["rows"] - rows
    if not VT or d != _SCREEN["dirty"] or n < 0:
        return False
    _RAW.write("\r" + (f"\033[{n}A" if n else "") + "\033[J")
    _RAW.flush()
    _SCREEN["rows"], _SCREEN["col"] = rows, 0
    return True


def _write(s: str):
    _RAW.write(s)
    _RAW.flush()


def clear_line():
    """Erase a progress line drawn in place, before printing a normal line."""
    if VT:
        _write("\r\033[K")


def human_size(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def duration(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# ───────────────────────────────────────────────────────────── plain output

def say(kind: str, msg: str, indent: str = "  "):
    """One status line: ok / warn / fail / info."""
    sym = {"ok": green(SYM["ok"]), "warn": yellow(SYM["warn"]), "fail": red(SYM["fail"]),
           "info": dim(SYM["dot"])}[kind]
    print(f"{indent}{sym} {msg}", flush=True)  # keep order with stderr when output goes to a pipe


# Block letters for the banner: five rows each; "Human" in the text colour, "Talk" in the project's yellow.
_GLYPHS = {
    "H": ["██  ██", "██  ██", "██████", "██  ██", "██  ██"],
    "U": ["██  ██", "██  ██", "██  ██", "██  ██", " ████ "],
    "M": ["██   ██", "███ ███", "██ █ ██", "██   ██", "██   ██"],
    "A": [" ████ ", "██  ██", "██████", "██  ██", "██  ██"],
    "N": ["██   ██", "███  ██", "██ █ ██", "██  ███", "██   ██"],
    "T": ["██████", "  ██  ", "  ██  ", "  ██  ", "  ██  "],
    "L": ["██    ", "██    ", "██    ", "██    ", "██████"],
    "K": ["██  ██", "██ ██ ", "████  ", "██ ██ ", "██  ██"],
}


def _letters(word: str) -> list[str]:
    rows = [" ".join(_GLYPHS[c][r] for c in word) for r in range(5)]
    return rows if _FANCY else [r.replace("█", "#") for r in rows]


def banner(version: str = ""):
    """HumanTalk in block letters (a plain title where the terminal is too narrow or not a terminal)."""
    human, talk = _letters("HUMAN"), _letters("TALK")
    if not VT or columns() < width(human[0]) + width(talk[0]) + 6:
        print(bold("Human") + yellow(bold("Talk")) + (dim(f"  v{version}") if version else ""))
        return
    print()
    for h, k in zip(human, talk):
        print("  " + bold(h) + "   " + yellow(bold(k)))
    print()
    print("  " + dim("中文润色模型 · Chinese polishing model" + (f" · v{version}" if version else "")))


RULE = "─" if _FANCY else "-"
PANEL = dict(top="╭─ ", side="│ ", bottom="╰") if _FANCY else dict(top="+- ", side="| ", bottom="+")


def _rule_width(indent: str = "") -> int:
    return max(30, min(columns(), 88) - width(indent))


# ───────────────────────────────────────────────────────────── full-screen mode (the interactive installer)
_FULL = {"on": False}


def fullscreen(on: bool):
    """Switch to the terminal's alternate screen (like vim or htop) and back. The normal screen is restored
    untouched afterwards, so the installer prints its final summary there."""
    if on and VT and not _FULL["on"]:
        _RAW.write("\033[?1049h\033[H\033[2J")
        _FULL["on"] = True
    elif not on and _FULL["on"]:
        _RAW.write("\033[?1049l")
        _FULL["on"] = False
    _RAW.flush()


def is_fullscreen() -> bool:
    return _FULL["on"]


def screen(n: int, total: int, title: str, crumbs: list[str] | None = None, version: str = "", note: str = ""):
    """Start a step. Full screen: clear it and redraw the logo, the progress through the steps and the step
    title at the top. Otherwise: a step header in the running output."""
    if not _FULL["on"]:
        step(n, total, title)
        return
    _RAW.write("\033[H\033[2J")
    _RAW.flush()
    _SCREEN["rows"], _SCREEN["col"] = 0, 0
    banner(version)
    if note:
        print("  " + note)
    if crumbs:
        sep = dim(" › ")
        parts = [green(c) if k < n else cyan(bold(c)) if k == n else dim(c) for k, c in enumerate(crumbs)]
        print("  " + sep.join(parts))
    step(n, total, title)


def page(title: str, version: str = ""):
    """A full-screen page that is not a numbered step (e.g. the service console): logo, then a titled rule."""
    if _FULL["on"]:
        _RAW.write("\033[H\033[2J")
        _RAW.flush()
        _SCREEN["rows"], _SCREEN["col"] = 0, 0
        banner(version)
    print()
    if not COLOR:
        print(f"== {title} " + "=" * max(3, 60 - width(title)))
        return
    print(dim(RULE * 2) + " " + bold(title) + " " + dim(RULE * max(3, _rule_width() - width(title) - 4)))


def step(n: int, total: int, title: str):
    """A step header drawn as a rule:  ── 2/6  选择运行方式 ──────────"""
    print()
    if not COLOR:
        print(f"== [{n}/{total}] {title} " + "=" * max(3, 60 - width(title)))
        return
    head = f"{RULE * 2} {n}/{total}  {title} "
    print(dim(RULE * 2) + " " + cyan(bold(f"{n}/{total}")) + "  " + bold(title) + " "
          + dim(RULE * max(3, _rule_width() - width(head))))


def panel(title: str, rows: list[str], indent: str = "  "):
    """A titled block with a left border, as wide as its content (at most the terminal); rows longer than the
    terminal are cut, never wrapped."""
    content = max((width(r) for r in rows), default=0) + width(PANEL["side"]) + 2
    w = max(min(columns() - width(indent), max(content, _rule_width(indent) if content > 60 else content)),
            width(title) + 8)
    top = PANEL["top"]
    print(indent + dim(top) + bold(title) + " " + dim(RULE * max(3, w - width(top) - width(title) - 1)))
    for row in rows:
        print(indent + dim(PANEL["side"]) + fit(row, w - width(PANEL["side"])))
    print(indent + dim(PANEL["bottom"] + RULE * (w - 1)), flush=True)


def short_label(question: str) -> str:
    """The noun phrase of a prompt, for the line it leaves behind: 请选择部署方式 → 部署方式,
    Select the deployment mode → Deployment mode."""
    for marker in ("，请选择", "请选择"):
        if marker in question:
            return question.split(marker, 1)[1].strip() or question
    if "Select " in question:
        rest = question.split("Select ", 1)[1]
        rest = rest[4:] if rest.startswith("the ") else rest
        return rest[:1].upper() + rest[1:]
    return question


def answered(question: str, answer: str, note: str = "", indent: str = "  "):
    """The line a prompt leaves behind once it is answered (also printed for --yes). Without a question (the
    step title already says what is asked) only the answer is shown."""
    head = f"{question} {dim('·')} " if question else ""
    print(f"{indent}{green(SYM['ok'])} {head}{green(bold(answer))}" + (f"  {dim(note)}" if note else ""), flush=True)


# ───────────────────────────────────────────────────────────── keyboard

_ESCAPES = {b"[A": "up", b"[B": "down", b"[C": "right", b"[D": "left", b"OA": "up", b"OB": "down",
            b"OC": "right", b"OD": "left", b"[H": "home", b"[F": "end", b"OH": "home", b"OF": "end",
            b"[1~": "home", b"[4~": "end", b"[Z": "shift-tab"}
_WIN_KEYS = {"H": "up", "P": "down", "K": "left", "M": "right", "G": "home", "O": "end"}


class _Keys:
    """Read single key presses (no Enter needed) while the block is active."""

    def __enter__(self):
        if os.name != "nt":
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)  # no echo, no line buffering; Ctrl+C still raises KeyboardInterrupt
        return self

    def __exit__(self, *exc):
        if os.name != "nt":
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)

    def read(self) -> str:
        return self._read_windows() if os.name == "nt" else self._read_posix()

    @staticmethod
    def _read_windows() -> str:
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):  # arrows and other special keys come as two characters
            return _WIN_KEYS.get(msvcrt.getwch(), "")
        if ch == "\x03":
            raise KeyboardInterrupt
        return {"\r": "enter", "\n": "enter", "\x1b": "esc", "\t": "tab"}.get(ch, ch)

    def _read_posix(self) -> str:
        import select
        b = os.read(self.fd, 1)
        if b == b"\x1b":
            seq = b""
            while len(seq) < 6 and select.select([self.fd], [], [], 0.05)[0]:
                c = os.read(self.fd, 1)
                seq += c
                if len(seq) > 1 and (c.isalpha() or c == b"~"):
                    break
            return _ESCAPES.get(seq, "") if seq else "esc"
        if b in (b"\r", b"\n"):
            return "enter"
        if b == b"\t":
            return "tab"
        if b == b"\x03":
            raise KeyboardInterrupt
        if b == b"\x04":
            raise EOFError
        if b and b[0] >= 0xC0:  # the rest of a multi-byte UTF-8 character (e.g. 是 / 否 typed with an IME)
            more = 1 if b[0] < 0xE0 else 2 if b[0] < 0xF0 else 3
            b += os.read(self.fd, more)
        return b.decode("utf-8", "ignore")


class _Live:
    """A block of lines at the bottom of the screen that can be redrawn in place."""

    def __init__(self):
        self.rows = 0

    def draw(self, lines: list[str]):
        cols = columns()
        lines = [fit(line, cols) for line in lines]
        self.clear()
        _write("\n".join(lines))
        self.rows = sum(max(1, math.ceil(width(line) / (cols + 2))) for line in lines)

    def clear(self):
        if self.rows:
            _write("\r" + (f"\033[{self.rows - 1}A" if self.rows > 1 else "") + "\033[J")
        self.rows = 0


class _HiddenCursor:
    def __enter__(self):
        _write("\033[?25l")

    def __exit__(self, *exc):
        _write("\033[?25h")


# ───────────────────────────────────────────────────────────── prompts

def _option(o) -> tuple[str, str, str, str]:
    """(key, label[, hint[, warning]]) → always four fields."""
    o = tuple(o) + ("", "")
    return o[0], o[1], o[2] or "", o[3] or ""


class Back(Exception):
    """The user pressed ← to return to the previous question."""


def select(question: str, options, default=None, indent: str = "  ", back: bool = True, recommend: bool = True,
           shortcuts: dict | None = None, focus=None):
    """Pick one option with ↑/↓ (or j/k, or its number) and Enter. Returns the option's key.

    ``options``: tuples (key, label, hint, warning); hint and warning are optional. The default is focused
    first (or ``focus``, e.g. the answer given before going back) and, with ``recommend``, marked as
    recommended. ``back``: ← raises Back (return to the previous
    question). ``shortcuts``: keys that choose an option at once (e.g. y / n). Esc or Ctrl+C raise KeyboardInterrupt.
    """
    opts = [_option(o) for o in options]
    keys = [o[0] for o in opts]
    i = keys.index(focus) if focus in keys else keys.index(default) if default in keys else 0
    if not interactive():
        return _select_plain(question, opts, i, indent, back, recommend)

    tag = t("推荐", "recommended")
    marked = default if recommend else None
    lefts = [label + (f" {tag}" if key == marked else "") for key, label, _, _ in opts]
    col = max(width(x) for x in lefts) + 2
    hint_keys = (t("↑↓ 选择 · 回车确认 · ← 上一题 · Esc 退出", "↑↓ move · Enter choose · ← back · Esc quit") if back
                 else t("↑↓ 选择 · 回车确认 · Esc 退出", "↑↓ move · Enter choose · Esc quit"))
    live = _Live()
    try:
        with _HiddenCursor(), _Keys() as kb:
            while True:
                lines = [f"{indent}{cyan(bold(SYM['ask']))} {bold(question)}"] if question else []
                for j, (key, label, hint, warning) in enumerate(opts):
                    focused = j == i
                    text_ = green(bold(label)) if focused else label
                    if key == marked:
                        text_ += " " + cyan(tag)
                    pointer = green(bold(SYM["pointer"])) if focused else " "
                    tail = dim(hint) + (f"  {yellow(SYM['warn'] + ' ' + warning)}" if warning else "")
                    lines.append(f"{indent}{pointer} {text_}{' ' * (col - width(lefts[j]))}{tail}")
                lines.append(f"{indent}{dim(hint_keys)}")
                live.draw(lines)
                k = kb.read()
                if k == "enter":
                    break
                if shortcuts and k in shortcuts:
                    i = keys.index(shortcuts[k])
                    break
                if k in ("up", "k", "shift-tab"):
                    i = (i - 1) % len(opts)
                elif k in ("down", "j", "tab"):
                    i = (i + 1) % len(opts)
                elif k == "home":
                    i = 0
                elif k == "end":
                    i = len(opts) - 1
                elif k.isdigit() and 1 <= int(k) <= len(opts):
                    i = int(k) - 1
                elif k == "left" and back:
                    raise Back
                elif k in ("esc", "q"):
                    raise KeyboardInterrupt
    finally:
        live.clear()
    answered(short_label(question), opts[i][1], indent=indent)
    return keys[i]


def _select_plain(question, opts, i, indent, back=True, recommend=True):
    if question:
        print(f"{indent}{question}")
    for j, (_, label, hint, warning) in enumerate(opts, 1):
        rec = t("（推荐）", " (recommended)") if recommend and j - 1 == i else ""
        extra = t("，", ", ").join(x for x in (hint, warning) if x)
        print(f"{indent}  {j}) {label}{rec}" + (f"  {extra}" if extra else ""))
    prompt = (t(f"选择 [1-{len(opts)}，回车默认 {i + 1}" + ("，< 返回上一题" if back else "") + "]：",
                f"Choose [1-{len(opts)}, Enter = {i + 1}" + (", < = back" if back else "") + "]: "))
    while True:
        ans = input(f"{indent}{prompt}").strip()
        if not ans:
            return opts[i][0]
        if back and ans == "<":
            raise Back
        if ans.isdigit() and 1 <= int(ans) <= len(opts):
            return opts[int(ans) - 1][0]
        print(f"{indent}" + t("请输入选项编号。", "Please type the number of an option."))


def confirm(question: str, default: bool = True, indent: str = "  ", back: bool = True) -> bool:
    """是 / 否 as a two-line list, like every other question: ↑↓ and Enter, or y / n at once, ← back."""
    if not interactive():
        hint = ("Y/n" if default else "y/N") + (t("，< 返回上一题", ", < = back") if back else "")
        ans = input(f"{indent}{question} [{hint}]" + t("：", ": ")).strip().lower()
        if back and ans == "<":
            raise Back
        return default if not ans else ans in ("y", "yes", "是", "好", "确定")
    yes, no = t("是", "Yes"), t("否", "No")
    choice = select(question, [("yes", yes), ("no", no)], "yes" if default else "no", indent, back=back,
                    recommend=False, shortcuts={"y": "yes", "Y": "yes", "是": "yes", "n": "no", "N": "no", "否": "no"})
    return choice == "yes"


def text(question: str, default: str = "", indent: str = "  ") -> str:
    """A line of text; Enter alone keeps the default. ←/→ move the cursor, ↑ recalls earlier answers."""
    has_readline = False
    if os.name != "nt":
        try:
            import readline  # noqa: F401  (line editing for input(); Windows consoles have it built in)
            has_readline = True
        except ImportError:
            pass
    if COLOR:
        hint = f" {dim('(' + default + ')')}" if default else ""
        prompt = f"{indent}{cyan(bold(SYM['ask']))} {bold(question)}{hint} {dim('›')} "
        if has_readline:  # tell readline the colour codes take no room, or it puts the cursor in the wrong place
            prompt = _ANSI.sub(lambda m: f"\001{m.group()}\002", prompt)
    else:
        prompt = f"{indent}{question}" + (t(f" [回车默认 {default}]", f" [Enter = {default}]") if default else "") + t("：", ": ")
    raw_ans = input(prompt)
    _track(_ANSI.sub("", prompt).replace("\001", "").replace("\002", "") + raw_ans + "\n")  # echoed by the terminal
    ans = _ANSI.sub("", raw_ans)
    ans = "".join(ch for ch in ans if ch.isprintable()).strip()  # stray escape codes never end up in settings
    return ans or default


# ───────────────────────────────────────────────────────────── progress

class Spinner:
    """``with Spinner("正在加载模型"):`` shows an animated line with the elapsed time.

    ``detail``, when given, is called a few times a second; what it returns is shown dimmed after the text
    (e.g. the last line of a log). Without a terminal the text is printed once instead.
    """

    def __init__(self, text: str, detail=None, indent: str = "  "):
        self.text, self.detail, self.indent = text, detail, indent
        self.t0 = time.time()
        self._stop = threading.Event()
        self._thread = None

    @property
    def elapsed(self) -> float:
        return time.time() - self.t0

    def update(self, text: str):
        self.text = text
        if not VT:
            print(f"{self.indent}{text}")

    def __enter__(self):
        self.t0 = time.time()
        if VT:
            _write("\033[?25l")
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        else:
            print(f"{self.indent}{self.text}", flush=True)
        return self

    def _loop(self):
        k, extra, last = 0, "", 0.0
        while True:
            if self.detail and time.time() - last > 0.5:
                try:
                    extra = self.detail() or ""
                except Exception:
                    extra = ""
                last = time.time()
            line = (f"{self.indent}{cyan(SPIN[k % len(SPIN)])} {self.text} {dim(duration(self.elapsed))}"
                    + (f"  {dim(extra)}" if extra else ""))
            _write("\r" + fit(line, columns()) + "\033[K")
            k += 1
            if self._stop.wait(0.1):
                return

    def __exit__(self, *exc):
        if self._thread:
            self._stop.set()
            self._thread.join()
            _write("\r\033[K\033[?25h")
        return False


class Progress:
    """A download bar redrawn in place: ``p.update(done, total)``; ``p.finish()`` leaves a summary line."""

    def __init__(self, label: str, indent: str = "  "):
        self.label, self.indent = label, indent
        self.t0 = time.time()
        self.last = 0.0
        self.done = 0
        self.first = None  # bytes already there when the bar started (a resumed download): not part of the speed

    def update(self, done: int, total: int):
        self.done = done
        now = time.time()
        if not VT or (now - self.last < 0.1 and done < total):
            return
        self.last = now
        if self.first is None:
            self.first = done
        speed = (done - self.first) / max(now - self.t0, 1e-6)
        if total:
            frac = min(done / total, 1.0)
            n = 24
            full = int(frac * n)
            bar = green(BAR[0] * full) + dim(BAR[1] * (n - full))
            eta = (total - done) / speed if speed > 0 else 0
            line = (f"{self.indent}{bar} {frac * 100:3.0f}%  {human_size(done)} / {human_size(total)}"
                    f"  {human_size(speed)}/s  {t('剩余', 'left')} {duration(eta)}  {dim(self.label)}")
        else:
            line = f"{self.indent}{cyan(SPIN[int(now * 10) % len(SPIN)])} {human_size(done)}  {human_size(speed)}/s  {dim(self.label)}"
        _write("\r" + fit(line, columns()) + "\033[K")

    def finish(self):
        if VT:
            _write("\r\033[K")
        took = duration(time.time() - self.t0)
        say("ok", t(f"已下载 {self.label}（{human_size(self.done)}，用时 {took}）",
                    f"downloaded {self.label} ({human_size(self.done)} in {took})"), self.indent)
