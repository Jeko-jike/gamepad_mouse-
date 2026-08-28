"""Gamepad Mouse —— 用手柄摇杆控制 Windows 系统鼠标。

依赖: pip install -r requirements.txt
运行: python main.py
"""
import copy as _copy
import json
import logging
import math
import os
import sys
import threading
import time
import traceback

import pygame
from pynput.mouse import Button, Controller as Mouse

import osk

try:
    import pystray
    from PIL import Image
    HAS_TRAY = True
except Exception:
    HAS_TRAY = False

def _base_dir():
    """程序所在目录：源码运行取脚本目录，PyInstaller 打包后取 exe 所在目录。
    保证 config.json / 日志 始终写在可执行文件旁边（而非临时解压目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CFG_PATH = os.path.join(_base_dir(), "config.json")
LOG_PATH = os.path.join(_base_dir(), "gamepad_mouse.log")
TICK_MS = 1000 // 60  # 60Hz

logging.basicConfig(filename=LOG_PATH, level=logging.INFO,
                    format="%(asctime)s %(levelname)s: %(message)s", encoding="utf-8")


def check_singleton():
    """单实例锁：已有实例在跑则返回 False，避免多实例叠加控制鼠标。"""
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW(None, False, "GamepadMouseSingleton")
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


class State:
    """UI 与主循环共享的运行状态（简单赋值在 GIL 下原子安全）。"""

    def __init__(self):
        self.enabled = True
        self.sensitivity = 18.0   # 满偏时每帧像素
        self.deadzone = 0.15
        self.scroll_speed = 8.0
        self.exponent = 1.5       # 曲线系数，>1 更线性控制细腻
        self.osk_nav_delay = 0.45     # 键盘导航：首按停顿后开始重复（秒）
        self.osk_nav_repeat = 0.22    # 键盘导航：持续按住时的重复间隔（秒）
        self.osk_hotkey = ["LB", "RB"]        # 虚拟键盘开关组合键
        self.toggle_hotkey = ["BACK", "START"]  # 启停组合键
        self.osk_auto_detect = True           # 自动检测输入框弹键盘
        self.osk_colors = None                # 虚拟键盘配色覆盖（config.json 的 osk_colors 段）
        self.osk_active = False               # 虚拟键盘是否打开
        self.osk_req = None                   # None/'open'/'close'，主循环请求、UI线程执行
        self.osk_auto = False                 # 键盘是否由自动检测打开
        self.osk_manual_close = False         # 用户手动关过键盘：同处光标仍在时不自动重弹
        self.osk = None                       # osk.OSK 实例（UI线程创建）
        self.caret_pos = None                 # 最近一次检测到的输入光标 (x, y)，用于键盘避让摆放
        self.device_name = "(未检测到手柄)"
        self.num_axes = 0
        self.axis_raw = []
        self.axis_map = None  # {"lx","ly","rx","ry": 轴号}，None=用预设映射


state = State()
running = threading.Event()
running.set()

# 常见手柄的 pygame 按钮索引（不同型号 4 之后顺序不同，按名字自动切换）
XBOX_BTN = {"A": 0, "B": 1, "X": 2, "Y": 3, "LB": 4, "RB": 5, "BACK": 6, "START": 7, "LS": 8, "RS": 9}
DUALSENSE_BTN = {"A": 0, "B": 1, "X": 2, "Y": 3, "LB": 4, "RB": 5, "L2": 6,
                 "R2": 7, "SHARE": 8, "OPTIONS": 9, "LS": 10, "RS": 11, "PS": 12, "TOUCH": 13}

# XInput 按钮位掩码（实际输入走 XInput，见 XInputReader）
XINPUT_BTN = {
    "DPAD_UP": 0x0001, "DPAD_DOWN": 0x0002, "DPAD_LEFT": 0x0004, "DPAD_RIGHT": 0x0008,
    "START": 0x0010, "BACK": 0x0020, "LS": 0x0040, "RS": 0x0080,
    "LB": 0x0100, "RB": 0x0200, "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000,
}
# 可写进 hotkey 的按钮（D-pad 保留给导航，不允许做组合键）
HOTKEY_BTN = {k: v for k, v in XINPUT_BTN.items() if not k.startswith("DPAD")}
BUTTONS_NOTE = ("手柄按钮名（toggle_hotkey=启停、osk_hotkey=虚拟键盘开关，组合写两个按钮名即可）。"
                "按钮名为配置可用的键位代码，对应常见中文名/符号："
                "A=键A/右下键/✕(叉)、B=键B/右下键/○(圈)、X=键X/左上键/□(方)、Y=键Y/左上键/△(三角)、"
                "LB=左肩键、RB=右肩键(常叫右扳机)、BACK=返回键、START=菜单键、LS=左摇杆按下、RS=右摇杆按下。"
                "补充：LT=左扳机、RT=右扳机为肩键下方的扳机键，本项目不单独用作组合键(如需引用请用 LB/RB)。"
                "示例：[\"LB\",\"RB\"] 表示同时按下 LB 和 RB 触发。")

COLORS_NOTE = ("键盘配色参考（osk_colors 值用 #RRGGBB 十六进制，可复制下方任一颜色替换 KEY_BG/HL_BG/BACKLIT 等键）。"
               "常见 RGB 色值：黑=#000000、白=#ffffff、灰=#808080、银=#c0c0c0、红=#ff0000、深红=#800000、"
               "橙=#ff8c00、橙黄=#ffa500、金=#ffd700、黄=#ffff00、黄绿=#7fff00、绿=#00ff00、深绿=#008000、"
               "青=#00ffff、青绿=#008080、天蓝=#87ceeb、蓝=#0000ff、深蓝=#000080、紫=#800080、紫罗兰=#ee82ee、"
               "粉=#ff69b4、棕=#a52a2a、橄榄=#808000、蓝灰=#708090。"
               "例：把键帽背景改红色 → \"KEY_BG\":\"#ff0000\"。")


def _norm_hotkey(v, default):
    if isinstance(v, list) and v and all(isinstance(x, str) and x in HOTKEY_BTN for x in v):
        return list(dict.fromkeys(v))
    return list(default)


_MANAGED = ("enabled", "sensitivity", "deadzone", "scroll_speed", "exponent", "axis_map",
            "osk_hotkey", "toggle_hotkey", "osk_auto_detect", "osk_colors",
            "osk_nav_delay", "osk_nav_repeat")

# 程序最近一次写入配置后的基线。保存时若磁盘上的某字段与基线不同，说明用户在运行中被手动改过，
# 就保留磁盘值不覆盖——避免"改 config 后没生效"(退出时被内存旧值写回)。
_loaded_cfg = _copy.deepcopy({k: getattr(state, k) for k in _MANAGED})


def _snapshot_cfg():
    return {k: _copy.deepcopy(getattr(state, k)) for k in _MANAGED if hasattr(state, k)}


def load_config():
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if hasattr(state, k):
                setattr(state, k, v)
        state.osk_hotkey = _norm_hotkey(state.osk_hotkey, ["LB", "RB"])
        state.toggle_hotkey = _norm_hotkey(state.toggle_hotkey, ["BACK", "START"])
        try:
            state.osk_nav_delay = max(0.1, min(float(state.osk_nav_delay), 2.0))
            state.osk_nav_repeat = max(0.05, min(float(state.osk_nav_repeat), 1.0))
        except (TypeError, ValueError):
            state.osk_nav_delay, state.osk_nav_repeat = 0.45, 0.22
        if set(state.osk_hotkey) & set(state.toggle_hotkey):
            logging.warning(f"osk_hotkey 与 toggle_hotkey 重叠: {state.osk_hotkey} / {state.toggle_hotkey}")
        _loaded_cfg.clear()
        _loaded_cfg.update(_snapshot_cfg())
        logging.info("config loaded")
    except Exception:
        logging.warning("no config file, using defaults")


def save_config():
    _MISSING = object()
    disk = {}
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            disk = json.load(f)
    except Exception:
        disk = {}
    cfg = {}
    for k in _MANAGED:
        dval, lval = disk.get(k, _MISSING), _loaded_cfg.get(k, _MISSING)
        if dval is not _MISSING and dval != lval:
            # 磁盘上的值等于基线(程序上次写入)更早被用户改过 → 尊重手动修改
            setattr(state, k, dval)
            cfg[k] = dval
        elif dval is _MISSING and lval is not _MISSING:
            pass  # 用户在文件里删掉了该键 → 不强制写回
        else:
            cfg[k] = getattr(state, k)  # 磁盘未变 → 存运行时值(滑块/启停/配色改动)
    cfg["_buttons_note"] = BUTTONS_NOTE
    cfg["_colors_note"] = COLORS_NOTE
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        _loaded_cfg.clear()
        _loaded_cfg.update({k: _copy.deepcopy(v) for k, v in cfg.items() if k in _MANAGED})
    except Exception:
        logging.exception("save_config failed")


def curve(v):
    """死区 + 指数曲线：输入 [-1,1] -> 输出 [-1,1]。"""
    a = abs(v)
    if a <= state.deadzone:
        return 0.0
    t = (a - state.deadzone) / (1 - state.deadzone)
    return math.copysign(t ** state.exponent, v)


class Joystick:
    """封装手柄连接管理，返回归一化输入。"""

    def __init__(self):
        self.js = None
        self.btns = {}

    def refresh(self):
        pygame.event.pump()
        if pygame.joystick.get_count() == 0:
            self.js = None
            return
        if self.js is None or not self.js.get_init():
            pygame.joystick.quit()
            pygame.joystick.init()
            self.js = pygame.joystick.Joystick(0)
            self.js.init()
            name = self.js.get_name()
            self.btns = DUALSENSE_BTN if "DualSense" in name else XBOX_BTN
            state.device_name = name
            return True  # 新增连接
        return False

    def axes(self):
        out = []
        for i in range(self.js.get_numaxes()):
            try:
                out.append(self.js.get_axis(i))
            except Exception:
                out.append(0.0)
        return out


import ctypes as _ct
import ctypes.wintypes as _wt


class _XINPUT_GAMEPAD(_ct.Structure):
    _fields_ = [("wButtons", _wt.WORD), ("bLeftTrigger", _wt.BYTE),
                ("bRightTrigger", _wt.BYTE), ("sThumbLX", _wt.SHORT),
                ("sThumbLY", _wt.SHORT), ("sThumbRX", _wt.SHORT),
                ("sThumbRY", _wt.SHORT)]


class _XINPUT_STATE(_ct.Structure):
    _fields_ = [("dwPacketNumber", _ct.c_ulong), ("Gamepad", _XINPUT_GAMEPAD)]


class XInputReader:
    BUTTON_A, BUTTON_B = 0x1000, 0x2000
    BUTTON_Y = 0x8000
    BUTTON_BACK, BUTTON_START = 0x0020, 0x0010

    def __init__(self):
        self._gs = None
        for name in ("xinput1_4", "xinput9_1_0"):
            try:
                dll = _ct.WinDLL(name + ".dll")
                fn = dll.XInputGetState
                fn.argtypes = [_wt.DWORD, _ct.POINTER(_XINPUT_STATE)]
                fn.restype = _ct.c_ulong
                self._gs = fn
                return
            except Exception:
                self._gs = None

    def poll(self):
        if self._gs is None:
            return None
        st = _XINPUT_STATE()
        if self._gs(0, _ct.byref(st)) != 0:
            return None
        g = st.Gamepad
        n = 32768.0
        return {"lx": g.sThumbLX / n, "ly": -g.sThumbLY / n,
                "rx": g.sThumbRX / n, "ry": g.sThumbRY / n,
                "lt": g.bLeftTrigger / 255.0, "rt": g.bRightTrigger / 255.0,
                "buttons": g.wButtons}


class _GUITHREADINFO(_ct.Structure):
    _fields_ = [("cbSize", _ct.c_ulong), ("flags", _ct.c_ulong),
                ("hwndActive", _wt.HWND), ("hwndFocus", _wt.HWND),
                ("hwndCapture", _wt.HWND), ("hwndMenuOwner", _wt.HWND),
                ("hwndMoveSize", _wt.HWND), ("hwndCaret", _wt.HWND),
                ("rcCaret", _wt.RECT)]

GUI_CARETBLINKING = 0x00000001


def _system_keyboard_visible():
    """系统自带 触摸键盘(TabTip.exe)/屏幕键盘(osk.exe) 是否正在显示。
    若是则不自动弹自己的虚拟键盘，避免与系统键盘打架(如资源管理器重命名时两个键盘重叠)。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        targets = ("tabtip.exe", "osk.exe")

        def proc_name(pid):
            h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(len(buf))
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower()
            finally:
                kernel32.CloseHandle(h)
            return None

        PEnum = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        found = {}

        def cb(hwnd, _lp):
            if user32.IsWindowVisible(hwnd):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                nm = proc_name(pid.value)
                if nm in targets:
                    found["ok"] = True
                    return False  # 找到即停止枚举
            return True

        user32.EnumWindows(PEnum(cb), 0)
        return bool(found)
    except Exception:
        logging.exception("system keyboard detect failed")
        return False


def auto_detect_loop():
    """后台线程：检测前台窗口是否在文本输入(有闪烁光标)，自动弹/收虚拟键盘。"""
    user32 = _ct.windll.user32
    misses = 0
    while running.is_set():
        time.sleep(0.4)
        try:
            if not state.osk_auto_detect:
                continue
            # 系统自带键盘(触摸键盘/屏幕键盘)显示中 → 不自动弹自己，避免打架；
            # 若自己是被自动弹起的就收起，让系统键盘独占。
            if _system_keyboard_visible():
                if not state.osk_active and state.osk_req is None:
                    continue
                if state.osk_active and state.osk_auto:
                    state.osk_req = "close"
                    state.osk_auto = False
                    misses = 0
                    logging.info("auto-detect: system keyboard visible, close OSK")
                    continue
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                continue
            pid = user32.GetWindowThreadProcessId(hwnd, None)
            gui = _GUITHREADINFO()
            gui.cbSize = _ct.sizeof(_GUITHREADINFO)
            has_caret = bool(user32.GetGUIThreadInfo(pid, _ct.byref(gui)) and
                             (gui.flags & GUI_CARETBLINKING))
            if has_caret:
                rc = gui.rcCaret
                if rc:
                    state.caret_pos = ((rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2)
                if state.osk_manual_close:
                    continue  # 用户手动关过且同一光标仍在 → 不自动重弹，避免"卡住关不掉"
                misses = 0
                if not state.osk_active and state.osk_req is None:
                    state.osk_req = "open"
                    state.osk_auto = True
                    logging.info("auto-detect: open OSK")
            else:
                state.osk_manual_close = False  # 光标消失(离开输入框) → 允许下次重新自动弹
                if state.osk_active and state.osk_auto:
                    misses += 1
                    if misses >= 3:  # 连续约 1.2s 无光标再收起
                        state.osk_req = "close"
                        state.osk_auto = False
                        misses = 0
                        logging.info("auto-detect: close OSK")
        except Exception:
            logging.exception("auto_detect failed")


def main_loop(on_connect, on_disconnect):
    """工作线程：读手柄 -> 控制鼠标。"""
    pygame.init()
    mouse = Mouse()
    xi = XInputReader()
    connected_prev = False
    state.device_name = "Xbox (XInput)"


    tick_n = 0
    move_calls = 0
    last_peak_log = -30
    logging.info("main_loop started")
    btn_prev = 0               # 上帧按键位掩码
    scroll_accum = 0.0
    scroll_events = 0
    combo_prev = {"osk": False, "toggle": False}  # 组合键边沿检测
    nav_state = {d: [False, 0.0, False] for d in ("u", "d", "l", "r")}  # 键盘导航: [按住, 上次触发, 已过首停]
    osk_was_active = False

    while running.is_set():
        tick_start = time.perf_counter()
        g = xi.poll()
        connected = g is not None
        if connected:
            if not connected_prev and on_connect:
                on_connect()
        elif connected_prev and on_disconnect:
            on_disconnect()
        connected_prev = connected

        if connected:
            state.axis_raw = [g["lx"], g["ly"], g["rx"], g["ry"], g["lt"], g["rt"]]
            state.num_axes = 6
        else:
            state.axis_raw = []
            state.num_axes = 0

        _peak = max((abs(a) for a in state.axis_raw), default=0.0)
        if _peak > 0.15 and tick_n - last_peak_log > 30:
            last_peak_log = tick_n
            try:
                logging.info(
                    f"PEAK axis=[{','.join(f'{a:.2f}' for a in state.axis_raw)}] "
                    f"lx={lx:.2f} ly={ly:.2f} dx={dx:.2f} dy={dy:.2f} "
                    f"do_move={int(bool(dx or dy))} enabled={int(state.enabled)}")
            except Exception:
                logging.info(
                    f"PEAK axis=[{','.join(f'{a:.2f}' for a in state.axis_raw)}] "
                    f"enabled={int(state.enabled)} (movement not reached)")

        if connected:
            raw = state.axis_raw
            m = state.axis_map or {}
            lx = raw[m["lx"]] if m.get("lx") is not None and m["lx"] < len(raw) else raw[0]
            ly = raw[m["ly"]] if m.get("ly") is not None and m["ly"] < len(raw) else raw[1]
            rx = raw[m["rx"]] if m.get("rx") is not None and m["rx"] < len(raw) else raw[2]
            ry = raw[m["ry"]] if m.get("ry") is not None and m["ry"] < len(raw) else raw[3]

            mask = g["buttons"]
            cur = {n for n, b in XINPUT_BTN.items() if mask & b}

            # 组合键：osk_hotkey 开/关键盘，toggle_hotkey 启停
            for key, combo in (("osk", state.osk_hotkey), ("toggle", state.toggle_hotkey)):
                on = bool(combo and set(combo).issubset(cur))
                if on and not combo_prev[key]:
                    if key == "osk":
                        if state.osk_active:
                            state.osk_req = "close"
                            state.osk_auto = False
                            state.osk_manual_close = True   # 手动关：同处光标不再自动重弹
                        else:
                            state.osk_req = "open"
                            state.osk_manual_close = False  # 手动开：允许它保持打开
                    else:
                        state.enabled = not state.enabled
                        save_config()
                combo_prev[key] = on

            if state.osk_active != osk_was_active:
                osk_was_active = state.osk_active
                nav_state = {d: [False, 0.0, False] for d in ("u", "d", "l", "r")}

            if state.osk_active and state.osk is not None:
                # ---- 虚拟键盘模式：导航 + 按键 ----
                dr = dc = 0
                if mask & XINPUT_BTN["DPAD_UP"]:
                    dr = -1
                elif mask & XINPUT_BTN["DPAD_DOWN"]:
                    dr = 1
                elif mask & XINPUT_BTN["DPAD_LEFT"]:
                    dc = -1
                elif mask & XINPUT_BTN["DPAD_RIGHT"]:
                    dc = 1
                else:
                    if lx > 0.35:
                        dc = 1
                    elif lx < -0.35:
                        dc = -1
                    elif ly > 0.35:
                        dr = 1
                    elif ly < -0.35:
                        dr = -1
                now_t = time.perf_counter()
                key_dir = ("u" if dr < 0 else "d" if dr > 0 else
                           "l" if dc < 0 else "r" if dc > 0 else None)
                if key_dir is not None:
                    held, last, repeated = nav_state[key_dir]
                    if not held:  # 刚按下立即响应一次
                        state.osk.nav(dr, dc)
                        nav_state[key_dir] = [True, now_t, False]
                    elif now_t - last >= (state.osk_nav_delay if not repeated
                                          else state.osk_nav_repeat):
                        state.osk.nav(dr, dc)
                        nav_state[key_dir] = [True, now_t, True]
                else:
                    nav_state = {d: [False, 0.0, False] for d in ("u", "d", "l", "r")}

                o = state.osk
                # 右摇杆拖拽移动虚拟键盘（隐藏的窗口按需挪走）
                if abs(rx) > 0.15 or abs(ry) > 0.15:
                    o.move(rx * 8.0, -ry * 8.0)  # Y 取反：XInput 上推为正，屏幕 Y 向下为正
                if mask & XINPUT_BTN["A"] and not btn_prev & XINPUT_BTN["A"]:
                    o.press_cell(o.current_cell())
                if mask & XINPUT_BTN["B"] and not btn_prev & XINPUT_BTN["B"]:
                    o.press_cell({"bs": "退格"})
                if mask & XINPUT_BTN["X"] and not btn_prev & XINPUT_BTN["X"]:
                    o.press_cell({"space": "空格"})
                if mask & XINPUT_BTN["Y"] and not btn_prev & XINPUT_BTN["Y"]:
                    o.press_cell({"ime": "中/EN"})
                if (mask & (XINPUT_BTN["RB"] | XINPUT_BTN["START"])) and \
                   not (btn_prev & (XINPUT_BTN["RB"] | XINPUT_BTN["START"])):
                    state.osk_req = "close"
                    state.osk_auto = False
                    state.osk_manual_close = True   # 手动关：同处光标不再自动重弹
                btn_prev = mask
            elif state.enabled:
                dx = curve(lx) * state.sensitivity
                dy = curve(ly) * state.sensitivity
                if dx or dy:
                    mouse.move(dx, dy)
                    move_calls += 1

                scroll_accum += curve(ry) * state.scroll_speed
                steps = int(scroll_accum)
                if steps:
                    scroll_accum -= steps
                    for _ in range(abs(steps)):
                        mouse.scroll(0, 1 if steps > 0 else -1)
                    scroll_events += abs(steps)

                if mask & XINPUT_BTN["A"] and not btn_prev & XINPUT_BTN["A"]:
                    mouse.press(Button.left)
                if not mask & XINPUT_BTN["A"] and btn_prev & XINPUT_BTN["A"]:
                    mouse.release(Button.left)
                if mask & XINPUT_BTN["B"] and not btn_prev & XINPUT_BTN["B"]:
                    mouse.click(Button.right, 1)
                if mask & XINPUT_BTN["Y"] and not btn_prev & XINPUT_BTN["Y"]:
                    mouse.click(Button.middle, 1)
                btn_prev = mask
            else:
                btn_prev = mask
        else:
            combo_prev = {"osk": False, "toggle": False}
            btn_prev = 0
            scroll_accum = 0.0

        tick_n += 1
        if state.num_axes and tick_n % 120 == 0:
            logging.info(
                f"axis=[{','.join(f'{v:.2f}' for v in state.axis_raw[:4])}] "
                f"moved={move_calls} scroll={scroll_events} enabled={state.enabled}")
            move_calls = 0
            scroll_events = 0

        elapsed = (time.perf_counter() - tick_start) * 1000
        if elapsed < TICK_MS:
            time.sleep((TICK_MS - elapsed) / 1000)


# ----------------------------------------------------------------- show UI
import tkinter as tk
import tkinter.ttk as ttk
import tkinter.messagebox as _mb


def build_ui():
    root = tk.Tk()
    root.report_callback_exception = _ui_err
    root.title("Gamepad Mouse")
    root.resizable(False, False)
    state.osk = osk.OSK(root)

    v_enable = tk.BooleanVar(value=state.enabled)
    v_sens = tk.DoubleVar(value=state.sensitivity)
    v_dead = tk.DoubleVar(value=state.deadzone)
    v_scroll = tk.DoubleVar(value=state.scroll_speed)
    v_exp = tk.DoubleVar(value=state.exponent)
    status = tk.StringVar()
    axis_var = tk.StringVar()

    def sync(name=None):
        try:
            state.enabled = v_enable.get()
            state.sensitivity = v_sens.get()
            state.deadzone = v_dead.get()
            state.scroll_speed = v_scroll.get()
            state.exponent = v_exp.get()
            save_config()
        except Exception:
            logging.exception("sync failed")
    for var in (v_enable, v_sens, v_dead, v_scroll, v_exp):
        var.trace_add("write", lambda *_: sync())

    frm = ttk.Frame(root, padding=12)
    frm.grid()
    ttk.Checkbutton(frm, text="启用映射", variable=v_enable).grid(row=0, column=0, sticky="w")
    ttk.Label(frm, textvariable=status, foreground="#555").grid(row=0, column=1, padx=8)

    def slider(row, label, var, lo, hi, step):
        ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w", pady=3)
        ttk.Scale(frm, from_=lo, to=hi, variable=var, command=lambda _: sync()).grid(
            row=row, column=1, sticky="we", padx=6)

    slider(1, "灵敏度", v_sens, 3, 60, 1)
    slider(2, "死区", v_dead, 0.0, 0.5, 0.01)
    slider(3, "滚动速度", v_scroll, 1, 20, 1)
    slider(4, "曲线系数", v_exp, 1.0, 3.0, 0.01)
    ttk.Label(frm, textvariable=axis_var, foreground="#4488aa").grid(
        row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def poll():
        try:
            # 虚拟键盘开关请求由主循环线程发出，必须在 UI 线程创建/关闭窗口
            if state.osk_req == "open" and not state.osk_active:
                state.osk.open(state.caret_pos)
                state.osk_active = True
            elif state.osk_req == "close" and state.osk_active:
                state.osk.close()
                state.osk_active = False
            state.osk_req = None

            if state.num_axes > 0:
                status.set(f"已连接: {state.device_name} | 轴数 {state.num_axes} | "
                           f"启停: {'开' if state.enabled else '关'} | 键盘: {'开' if state.osk_active else '关'}")
                txt = " ".join(f"{v:+.2f}" for v in state.axis_raw[:6])
                axis_var.set("摇杆/扳机轴原始值: " + (txt or "(获取中)"))
            else:
                status.set("未检测到手柄（请确认已连接并被系统识别）")
                axis_var.set("")
        except Exception:
            logging.exception("poll failed")
        root.after(120, poll)

    ttk.Label(frm,
              text=f"组合键: {'+'.join(state.toggle_hotkey)} 启停 | {'+'.join(state.osk_hotkey)} "
                   f"开关虚拟键盘（可点下方「高级设置」修改）",
              foreground="#888").grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def open_advanced():
        _advanced_settings(root)

    ttk.Button(frm, text="高级设置…", command=lambda: open_advanced()).grid(
        row=7, column=0, columnspan=2, sticky="we", pady=4)

    def quit_now():
        running.clear()
        root.quit()
        root.destroy()

    def hide():
        if _mb.askyesno("Gamepad Mouse",
                        "退出程序还是最小化到托盘继续运行？\n\n"
                        "是 = 最小化到托盘继续\n否 = 完全退出"):
            root.withdraw()
        else:
            quit_now()

    ttk.Button(frm, text="保存并退出", command=quit_now).grid(
        row=8, column=0, columnspan=2, sticky="we", pady=(10, 0))

    root.protocol("WM_DELETE_WINDOW", hide)
    root.after(120, poll)
    return root, None, None, quit_now


def _advanced_settings(root):
    """高级设置子窗口：调 config.json 里主面板未覆盖的参数。改动即时写回并保存。"""
    w = tk.Toplevel(root)
    w.title("Gamepad Mouse - 高级设置")
    w.resizable(False, False)
    w.transient(root)
    w.grab_set()

    frm = ttk.Frame(w, padding=12)
    frm.grid()

    v_auto = tk.BooleanVar(value=state.osk_auto_detect)
    v_delay = tk.DoubleVar(value=state.osk_nav_delay)
    v_repeat = tk.DoubleVar(value=state.osk_nav_repeat)

    opts = ["A", "B", "X", "Y", "LB", "RB", "BACK", "START", "LS", "RS"]
    v_toggle = [tk.StringVar(value=c) for c in state.toggle_hotkey]
    v_osk = [tk.StringVar(value=c) for c in state.osk_hotkey]

    def sync_hotkey():
        togg = [v.get() for v in v_toggle if v.get() in opts]
        oskh = [v.get() for v in v_osk if v.get() in opts]
        # 单键也合法（保持至少 1 个，去重）
        state.toggle_hotkey = _norm_hotkey(togg, ["BACK", "START"])
        state.osk_hotkey = _norm_hotkey(oskh, ["LB", "RB"])

    def sync_all(*_):
        try:
            state.osk_auto_detect = bool(v_auto.get())
            state.osk_nav_delay = max(0.1, min(float(v_delay.get()), 2.0))
            state.osk_nav_repeat = max(0.05, min(float(v_repeat.get()), 1.0))
            sync_hotkey()
            save_config()
        except Exception:
            logging.exception("advanced sync failed")

    r = 0
    ttk.Checkbutton(frm, text="检测到输入框时自动弹出虚拟键盘", variable=v_auto,
                    command=sync_all).grid(row=r, column=0, columnspan=2, sticky="w", pady=4)

    def a_slider(label, var, lo, hi):
        nonlocal r
        r += 1
        ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 6))
        ttk.Scale(frm, from_=lo, to=hi, variable=var, command=lambda _: sync_all()).grid(
            row=r, column=1, sticky="we")

    a_slider("键盘导航延迟(秒)", v_delay, 0.1, 2.0)
    a_slider("键盘导航重复(秒)", v_repeat, 0.05, 1.0)

    def hotkey_row(label, vars_):
        nonlocal r
        r += 1
        ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 6))
        cell = ttk.Frame(frm)
        cell.grid(row=r, column=1, sticky="w")
        for i, v in enumerate(vars_):
            ttk.Combobox(cell, textvariable=v, values=opts, width=6,
                         state="readonly").grid(row=0, column=i, padx=2)
            cell.columnconfigure(i, weight=1)
        ttk.Label(cell, text="组合，同时按下", foreground="#888").grid(
            row=0, column=len(vars_))

    hotkey_row("启停组合键", v_toggle)
    hotkey_row("键盘开关组合键", v_osk)

    r += 1
    ttk.Label(frm,
              text="组合键为空或非法时自动回退默认。\n改动即时保存，重启后保持。",
              foreground="#888").grid(row=r, column=0, columnspan=2, sticky="w", pady=(8, 0))

    # 首次打开后绑定事件，避免初始赋值触发保存
    def bind():
        for v in v_toggle + v_osk:
            v.trace_add("write", lambda *_: sync_all())
    w.after(50, bind)

    w.update_idletasks()
    return w


def _ui_err(exc_type, exc, tb):
    logging.error("UI callback error:\n%s",
                  "".join(traceback.format_exception(exc_type, exc, tb)))


def setup_tray(root, show, quit_now):
    if not HAS_TRAY:
        return None
    from PIL import ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 56, 56), fill=(80, 180, 120, 255))

    def mk(item):
        def f(icon, _):
            if item == "show":
                root.after(0, root.deiconify)
            elif item == "toggle":
                state.enabled = not state.enabled
                save_config()
            elif item == "quit":
                quit_now()
        return f

    menu = pystray.Menu(
        pystray.MenuItem("显示窗口", mk("show")),
        pystray.MenuItem("启用/暂停", mk("toggle")),
        pystray.MenuItem("退出", mk("quit")),
    )
    icon = pystray.Icon("gamepad_mouse", img, "Gamepad Mouse", menu)
    threading.Thread(target=icon.run_detached, daemon=True).start()
    return icon


def main():
    if not check_singleton():
        print("已有 Gamepad Mouse 实例在运行，已退出。")
        sys.exit(0)
    pygame.init()
    pygame.joystick.init()
    load_config()
    state.osk_colors = osk.configure_colors(state.osk_colors)  # 应用键盘配色(合并默认值)

    root, on_connect, on_disconnect, quit_now = build_ui()
    tray_thread = threading.Thread(target=main_loop, args=(None, None), daemon=True)
    tray_thread.start()
    if state.osk_auto_detect:
        threading.Thread(target=auto_detect_loop, daemon=True).start()
    setup_tray(root, root.deiconify, quit_now)

    try:
        root.mainloop()
    finally:
        running.clear()
        try:
            _ctl = Mouse()
            for _b in (Button.left, Button.right, Button.middle):
                _ctl.release(_b)
        except Exception:
            pass
        save_config()
        try:
            pygame.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
