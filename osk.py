"""On-Screen Keyboard —— 适配手柄导航的虚拟键盘。

窗口不抢焦点（WS_EX_NOACTIVATE），键帽间隙与四周为透明色（无黑边）。
由 main_loop 后台线程把手柄输入转成高亮导航；选中后通过 pynput 发送按键。
shift 上档走 shift+底档键，由系统决定输出（英文 ! / 中文全角 ！）；
中/EN 键按系统 IME 实时状态显示"中"/"EN"；键盘打开后右摇杆可拖拽移动。
"""
import logging
import re
import tkinter as tk

from pynput.keyboard import Controller as Keyboard
from pynput.keyboard import Key

# ---- 配色（参考背光键盘：深色键帽 + 白字 + 蓝高亮 + 键底背光条） ----
_TRANS    = "#000001"   # 透明色（间隙/四周）
_KEY_BG   = "#2e2e36"
_KEY_FG   = "#f0f0f2"
_SMALL_FG = "#8f8f9a"
_SMALL_ON = "#8fd0ff"
_HL_BG    = "#2d7dd2"
_HL_FG    = "#ffffff"
_GLOW     = "#4aa3ff"
_ACT_BG   = "#b06a1f"
_ACT_FG   = "#ffffff"
_BACKLIT  = "#3f6fa8"
_IME_CN   = "#1f7a3d"   # 中文模式下的 中/EN 键

# 可用配置项：config.json 的 osk_colors 段可覆盖下面这些（键名 = 选项）。_TRANS 不开放。
_COLORS = {
    "KEY_BG": _KEY_BG, "KEY_FG": _KEY_FG, "SMALL_FG": _SMALL_FG, "SMALL_ON": _SMALL_ON,
    "HL_BG": _HL_BG, "HL_FG": _HL_FG, "GLOW": _GLOW,
    "ACT_BG": _ACT_BG, "ACT_FG": _ACT_FG, "BACKLIT": _BACKLIT, "IME_CN": _IME_CN,
}
_HEX_RE = None  # 惰性初始化，避免重复编译


def configure_colors(cfg):
    """用 config.json 的 osk_colors 覆盖配色（#rrggbb，非法跳过）。返回生效后的完整字典。"""
    global _HEX_RE
    import re
    if _HEX_RE is None:
        _HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
    cur = dict(_COLORS)
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            key = str(k).upper()
            if key in cur and isinstance(v, str) and _HEX_RE.match(v.strip()):
                cur[key] = v.strip()
    for k, v in cur.items():
        globals()["_" + k] = v
    return cur

# ---- 尺寸 ----
U   = 58
KH  = 52
GAP = 4
PAD = 4
TXT = 15
SMT = 9

# 中/EN 键文本（.isascii() 用于判断字符键发送方式时避开中文）
_IME_GLYPH = {"cn": "中", "en": "EN", "unknown": "中/EN"}

IME_CMODE_ALPHANUMERIC = 0x0080


def K(base, shift=None, phys=None):
    """字符键：base 底档字符，shift 上档字符（键面左上角小字），phys 上档实际物理键。"""
    return {"base": base, "shift": shift, "phys": phys or base}


def F(kind, label):
    """功能键。"""
    return {kind: label}


# ---- 布局：15 列等宽矩形；↑/↓ 独立键；回车为"窄高竖条"(右缘 1 格宽跨两行，下延伸格 enter_bot 并入)；· 在 1 前 ----
_BASE_ROWS = [
    [K("·", "~", "`"), K("1", "!"), K("2", "@"), K("3", "#"), K("4", "$"),
     K("5", "%"), K("6", "^"), K("7", "&"), K("8", "*"), K("9", "("),
     K("0", ")"), K("-", "_"), K("=", "+"), (F("bs", "退格"), 2)],
    [(F("tab", "Tab"), 2), K("q", "Q"), K("w", "W"), K("e", "E"), K("r", "R"),
     K("t", "T"), K("y", "Y"), K("u", "U"), K("i", "I"), K("o", "O"),
     K("p", "P"), K("【", "{", "["), K("】", "}", "]"), K("、", "|", "\\")],
    [(F("caps", "Caps"), 2), K("a", "A"), K("s", "S"), K("d", "D"), K("f", "F"),
     K("g", "G"), K("h", "H"), K("j", "J"), K("k", "K"), K("l", "L"),
     K(";", ":"), K("'", '"'), K("\\", "|", "\\"), (F("enter", "回车"), 1)],
    [(F("shift", "Shift"), 3), K("z", "Z"), K("x", "X"), K("c", "C"), K("v", "V"),
     K("b", "B"), K("n", "N"), K("m", "M"), K(",", "<"), K(".", ">"),
     K("/", "?"), F("up", "↑"), F("enter_bot", "")],
    [F("ctrl", "Ctrl"), (F("space", "空格"), 10), (F("ime", "中/EN"), 1),
     F("left", "←"), F("down", "↓"), F("right", "→")],
]

LAYOUT = _BASE_ROWS


def _label(cell):
    if isinstance(cell, str):
        return cell
    return next(iter(cell.values()))


def _rrect(cv, x1, y1, x2, y2, r, **kw):
    pts = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
    return cv.create_polygon(pts, smooth=True, **kw)


class OSK:
    """虚拟键盘：窗口/布局/高亮属于 tk 线程；nav/发送按键可被后台线程调用。"""

    def __init__(self, root):
        self.root = root
        self.kbd = Keyboard()
        self.win = None
        self.cv = None
        self.active = False
        self.shift_on = False
        self.caps_on = False
        self.ctrl_on = False
        self.ime_cn = None          # None=未知 / True=中文 / False=英文
        self.hr = 0
        self.hc = 0
        self._ver = None
        self._grid = None
        self._anchors = None
        self._build()

    def _build(self):
        grid, anchors = [], []
        for r, row in enumerate(LAYOUT):
            g, c = [], 0
            for item in row:
                cell, w = item if isinstance(item, tuple) else (item, 1)
                anchors.append((r, c, w, cell))
                g.extend([cell] * w)
                c += w
            grid.append(g)
        self._grid = grid
        self._anchors = anchors

    # ---------- 后台线程可调用（只改简单属性 / 发按键） ----------

    def nav(self, dr, dc):
        grid = self._grid
        hr, hc = self.hr, self.hc
        if dc:
            row = grid[hr]
            cur = row[hc] if 0 <= hc < len(row) else None
            c = hc
            while True:
                c += dc
                if c < 0 or c >= len(row):
                    break
                cell = row[c]
                if cell is not None and cell is not cur:
                    hr, hc = hr, c
                    break
        if dr:
            r = hr
            while True:
                r += dr
                if r < 0 or r >= len(grid):
                    break
                row = grid[r]
                best = None
                for cc, cell in enumerate(row):
                    if cell is not None and (best is None or abs(cc - hc) < abs(best - hc)):
                        best = cc
                if best is not None:
                    hr, hc = r, best
                    break
        self.hr, self.hc = hr, hc

    def current_cell(self):
        return self._grid[self.hr][self.hc]

    def press_cell(self, cell):
        try:
            if isinstance(cell, str):
                self.kbd.type(cell)
                return
            if not isinstance(cell, dict):
                return
            if "base" in cell:
                self._send_char(cell)
                return
            kind = next(iter(cell))
            if kind == "bs":
                self._tap(Key.backspace)
            elif kind in ("enter", "enter_bot"):
                self._tap(Key.enter)
            elif kind == "space":
                self._tap(Key.space)
            elif kind == "tab":
                self._tap(Key.tab)
            elif kind == "ime":
                self._tap(Key.shift)  # 微软拼音 中/EN 切换
            elif kind == "shift":
                self.shift_on = not self.shift_on
            elif kind == "caps":
                self.caps_on = not self.caps_on
            elif kind == "ctrl":
                self.ctrl_on = not self.ctrl_on
            elif kind in ("up", "down", "left", "right"):
                self._send_arrow(kind)
        except Exception:
            logging.exception("osk press failed")

    def _send_char(self, cell):
        base = cell["base"]
        shifted = bool(cell.get("shift") and
                       (self.shift_on or (self.caps_on and base.isalpha())))
        ctrl = self.ctrl_on
        if shifted:
            self.kbd.press(Key.shift)
        if ctrl:
            self.kbd.press(Key.ctrl)
        key = (cell.get("phys") or base) if shifted else base
        if key.isascii():
            self.kbd.press(key)
            self.kbd.release(key)
        else:
            self.kbd.type(key)
        if ctrl:
            self.kbd.release(Key.ctrl)
            self.ctrl_on = False
        if shifted:
            self.kbd.release(Key.shift)

    def _send_arrow(self, kind):
        key = {"up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right}[kind]
        if self.ctrl_on:
            self.kbd.press(Key.ctrl)
            self._tap(key)
            self.kbd.release(Key.ctrl)
            self.ctrl_on = False
        else:
            self._tap(key)

    def _tap(self, key):
        self.kbd.press(key)
        self.kbd.release(key)

    def move(self, dx, dy):
        """右摇杆拖拽移动键盘（后台线程调用，实际改窗口在 tk 线程）。"""
        if not self.active or self.win is None:
            return
        self.root.after(0, lambda: self._move_win(dx, dy))

    # ---------- tk 线程：窗口/绘制 ----------

    def open(self, caret=None):
        if self.win is None:
            self._create()
        self.active = True
        self._ver = None
        self.win.deiconify()
        self._reposition(caret)
        self._tick()

    def close(self):
        self.active = False
        if self.win is not None:
            self.win.withdraw()

    def _create(self):
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.96)
        try:
            self.win.attributes("-transparentcolor", _TRANS)
        except Exception:
            logging.exception("transparentcolor unsupported")
        self._noactivate()
        cols = max(len(r) for r in self._grid)
        W = PAD * 2 + cols * (U + GAP) - GAP
        H = PAD * 2 + len(self._grid) * (KH + GAP) - GAP
        self.cv = tk.Canvas(self.win, width=W, height=H, bg=_TRANS,
                            highlightthickness=0, bd=0)
        self.cv.pack()
        self._draw()

    def _reposition(self, caret):
        """光标在下半屏 -> 键盘贴屏幕上方；上半屏 -> 贴屏幕下方；无光标 -> 底部居中。"""
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        w = int(self.cv["width"])
        h = int(self.cv["height"])
        if caret:
            cx, cy = caret
            x = max(4, min(cx - w // 2, sw - w - 4))
            y = 14 if cy > sh // 2 else sh - h - 14
        else:
            x = (sw - w) // 2
            y = sh - h - 40
        self.win.geometry(f"+{x}+{y}")

    def _move_win(self, dx, dy):
        try:
            m = re.match(r"\d+x\d+([+-]\d+)([+-]\d+)", self.win.geometry())
            if not m:
                return
            x, y = int(m.group(1)), int(m.group(2))
            sw = self.win.winfo_screenwidth()
            sh = self.win.winfo_screenheight()
            w = int(self.cv["width"])
            h = int(self.cv["height"])
            x = max(4, min(x + int(dx), sw - w - 4))
            y = max(4, min(y + int(dy), sh - h - 4))
            self.win.geometry(f"+{x}+{y}")
        except Exception:
            logging.exception("osk move failed")

    def _noactivate(self):
        """设置 WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW，避免抢输入框焦点。"""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            style = user32.GetWindowLongPtrW(hwnd, -20)
            user32.SetWindowLongPtrW(hwnd, -20, style | 0x08000000 | 0x00000080)
        except Exception:
            logging.exception("noactivate failed")

    def _query_ime(self):
        """查询前台窗口输入法是否为中文模式；失败返回 None。"""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            imm32 = ctypes.windll.imm32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            himc = user32.ImmGetContext(hwnd)
            if not himc:
                return None
            try:
                conv = ctypes.c_ulong()
                sent = ctypes.c_ulong()
                if imm32.ImmGetConversionStatus(himc, ctypes.byref(conv),
                                                ctypes.byref(sent)):
                    return not bool(conv.value & IME_CMODE_ALPHANUMERIC)
            finally:
                user32.ImmReleaseContext(hwnd, himc)
        except Exception:
            return None
        return None

    def _tick(self):
        if not self.active:
            return
        self.ime_cn = self._query_ime()
        ver = (self.hr, self.hc, self.shift_on, self.caps_on, self.ctrl_on, self.ime_cn)
        if ver != self._ver:
            self._ver = ver
            self._draw()
        self.root.after(60, self._tick)

    def _draw(self):
        self.cv.delete("all")
        for (r, c, w, cell) in self._anchors:
            hl = r == self.hr and c <= self.hc < c + w
            self._draw_key(r, c, w, cell, hl)

    def _is_active(self, cell):
        if not isinstance(cell, dict):
            return False
        kind = next(iter(cell))
        return ((kind == "shift" and self.shift_on) or
                (kind == "caps" and self.caps_on) or
                (kind == "ctrl" and self.ctrl_on))

    def _has_enter_bot(self, r, c, w):
        """回车键右端下方是否有延伸格（弯三的"下弯一格"）。"""
        return (r + 1 < len(self._grid) and c + w - 1 < len(self._grid[r + 1]) and
                isinstance(self._grid[r + 1][c + w - 1], dict) and
                "enter_bot" in self._grid[r + 1][c + w - 1])

    def _enter_bot_skip(self, r, c, cell):
        """回车延伸格 -> 不单独绘制，由上方回车键画 L 形。"""
        return (isinstance(cell, dict) and "enter_bot" in cell and
                r - 1 >= 0 and c < len(self._grid[r - 1]) and
                isinstance(self._grid[r - 1][c], dict) and
                "enter" in self._grid[r - 1][c])

    def _key_label(self, cell):
        if not isinstance(cell, dict):
            return str(cell)
        kind = next(iter(cell))
        if kind == "ime":
            return _IME_GLYPH["cn"] if self.ime_cn else (
                _IME_GLYPH["en"] if self.ime_cn is False else _IME_GLYPH["unknown"])
        return next(iter(cell.values()))

    def _draw_key(self, r, c, w, cell, hl):
        cv = self.cv
        x1 = PAD + c * (U + GAP)
        y1 = PAD + r * (KH + GAP)
        x2 = x1 + w * U + (w - 1) * GAP
        y2 = y1 + KH
        if self._enter_bot_skip(r, c, cell):
            return
        if isinstance(cell, dict) and "enter" in cell and self._has_enter_bot(r, c, w):
            self._draw_enter(r, c, w, cell, x1, y1, x2, hl)
            return
        act = self._is_active(cell)
        if hl:
            _rrect(cv, x1 - 3, y1 - 3, x2 + 3, y2 + 3, 10, fill=_GLOW, outline="")
        if isinstance(cell, dict) and "ime" in cell and self.ime_cn:
            bg, fg = _IME_CN, _HL_FG
        else:
            bg = _HL_BG if hl else (_ACT_BG if act else _KEY_BG)
            fg = _HL_FG if (hl or act) else _KEY_FG
        _rrect(cv, x1, y1, x2, y2, 9, fill=bg, outline="#3d3d46")
        cv.create_rectangle(x1 + 5, y2 - 4, x2 - 5, y2 - 1, fill=_BACKLIT, outline="")
        label = self._key_label(cell)
        cv.create_text((x1 + x2) / 2, (y1 + y2) / 2 - 1, text=label, fill=fg,
                       font=("Microsoft YaHei UI", TXT if len(label) < 4 else 12))
        if isinstance(cell, dict) and "base" in cell and cell.get("shift"):
            small = _SMALL_ON if self.shift_on else _SMALL_FG
            cv.create_text(x1 + 7, y1 + 9, text=cell["shift"], fill=small,
                           font=("Microsoft YaHei UI", SMT), anchor="w")

    def _draw_enter(self, r, c, w, cell, x1, y1, x2, hl):
        """窄高方形回车：右缘 1 格宽、跨两行的竖条矩形（类 ISO 回车）。"""
        cv = self.cv
        y2 = y1 + 2 * KH + GAP
        if self.hr == r + 1 and self.hc == c + w - 1:  # 焦点落在下延伸格时整键高亮
            hl = True
        if hl:
            _rrect(cv, x1 - 3, y1 - 3, x2 + 3, y2 + 3, 10, fill=_GLOW, outline="")
        bg = _HL_BG if hl else _KEY_BG
        fg = _HL_FG if hl else _KEY_FG
        _rrect(cv, x1, y1, x2, y2, 9, fill=bg, outline="#3d3d46")
        cv.create_rectangle(x1 + 5, y2 - 4, x2 - 5, y2 - 1, fill=_BACKLIT, outline="")
        cv.create_text((x1 + x2) / 2, (y1 + y2) / 2 - 1, text=self._key_label(cell),
                       fill=fg, font=("Microsoft YaHei UI", TXT if len(self._key_label(cell)) < 4 else 12))
