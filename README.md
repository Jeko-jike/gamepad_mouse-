# Gamepad Mouse 🎮🖱️

用手柄摇杆控制 Windows 系统鼠标的轻量桌面工具。

功能参考 [ether-zhang/Pad2Mouse](https://github.com/ether-zhang/Pad2Mouse) 的架构思路，用 Python 精简实现，**UI 简洁、依赖少、功能完整**。

## 功能

- **左摇杆 → 移动鼠标**：死区 + 指数曲线，移动细腻可控。
- **右摇杆 → 滚动鼠标滚轮**（亚像素累加，杜绝抖动）。
- **按键点击**：A/✕ 左键（长按可拖拽）、B/○ 右键、Y/△ 中键。
- **虚拟键盘（手柄打字）**：检测到文本输入框自动弹出，或按 `LB+RB` 手动开关；摇杆/D-pad 高亮导航、A 确认，支持中文（系统拼音 IME）。
- **极简设置面板**：一键启停、灵敏度 / 死区 / 滚动速度 / 曲线系数 滑块实时生效；「高级设置…」还能调自动弹键盘、导航速度与两组组合键。
- **常驻系统托盘**：关窗后隐藏到托盘继续运行，托盘可显示 / 启停 / 退出。
- **可打包为 exe**：PyInstaller 一键打包，无需 Python 环境直接双击运行。
- **组合键随时启停**：`BACK + START`（可自定义）无需打开界面即可切换。
- 设置自动保存到 `config.json`，下次启动自动恢复。
- 兼容 XInput 手柄（Xbox / 第三方）与 DualSense（自动识别抓杆映射）。

## 安装

需要 Python 3.10+。

```bash
cd gamepad-mouse
pip install -r requirements.txt
```

## 运行

三种方式任选其一：

**方式一：直接运行 exe（无需装 Python）**
下载/双击 `dist/GamepadMouse.exe` 即可。`config.json` 与日志会自动生成在该 exe 旁边。

**方式二：一键脚本**
```bash
start_gamepad_mouse.bat
```
脚本会自动找一个带 tkinter 的 Python、缺依赖时自动 `pip install -r requirements.txt`，再运行 `main.py`。

**方式三：源码运行**
```bash
pip install -r requirements.txt
python main.py
```

无论哪种方式，连接手柄后即可用左摇杆控制鼠标。右上角 × 会最小化到托盘，选择「退出」才会真正结束。

## 按键映射

| 手柄按键 | 作用 |
|---|---|
| 左摇杆 | 移动鼠标 |
| 右摇杆 | 滚动滚轮 |
| A / ✕ | 左键按下（长按拖拽） |
| B / ○ | 右键单击 |
| Y / △ | 中键单击 |
| BACK+START（可自定义） | 启用 / 暂停映射 |
| LB+RB（可自定义） | 开关虚拟键盘 |

## 虚拟键盘（手柄打字）

遇到需要输入的地方（浏览器、记事本、游戏聊天框等），虚拟键盘会自动弹出；没自动弹时按 `LB+RB` 手动开关。窗口不抢焦点，按键会输入到当前聚焦的文本框；键盘会**避开光标**——输入处在下半屏时键盘贴屏幕上方，反之贴屏幕下方。键盘**四周无黑边**，键帽间隙透明，可再用**右摇杆拖拽**挪到任意位置。

完整 QWERTY 键盘：数字行 + 三行字母 + 大退格/回车 + 宽空格 + 右侧方向键区（← ↑↓ →，↑↓ 为上下合体键）；深色背光键帽、蓝色高亮，按键中央大字显示底档字符，左上角小字为该键的 shift 上档符号。回车为右缘窄高方形键（类 ISO 回车）。

| 手柄按键 | 作用 |
|---|---|
| 左摇杆 / D-pad | 移动高亮 |
| 右摇杆 | 拖拽移动键盘窗口 |
| A | 确认（输入高亮键） |
| B | 退格 |
| X | 空格 |
| Y | 中/EN（切换系统输入法中英文） |
| RB 或 START | 关闭虚拟键盘 |

键盘上的功能键：

| 键 | 作用 |
|---|---|
| Shift | 切换上档层（再按退出）：字母变大写、数字/符号输出左上角符号（如 `Shift+1` → `!`，中文输入法下为 `！`） |
| Caps | 大写锁存：字母恒为大写 |
| Ctrl | 锁存：下一个键以 `Ctrl+键` 组合发送后自动解除（如 Ctrl+C / Ctrl+V） |
| Tab / 回车 / 退格 / 空格 | 对应键盘键 |
| 中/EN | 实时显示系统输入法状态（**绿底=中文**，深色=英文），按键切换中英文 |
| ↑↓ ← → | 方向键（↑↓ 为上下合体键，上半 ↑、下半 ↓） |

中文输入：切到系统微软拼音后，直接打拼音（字母键），候选由系统弹出，按对应的数字键选择，空格确认。

## 配置项（config.json）

| 键 | 含义 | 默认 |
|---|---|---|
| `enabled` | 映射总开关 | `true` |
| `sensitivity` | 满偏时每帧移动像素 | `18` |
| `deadzone` | 摇杆中心死区 (0–0.5) | `0.15` |
| `scroll_speed` | 滚轮速度 | `8` |
| `exponent` | 曲线系数（非线性精细度） | `1.5` |
| `osk_hotkey` | 虚拟键盘开关组合键 | `["LB","RB"]` |
| `toggle_hotkey` | 启停组合键 | `["BACK","START"]` |
| `osk_auto_detect` | 检测到输入框自动弹键盘 | `true` |
| `osk_colors` | 键盘配色（对象，键名见下） | `{}`（不写用默认深色） |

`osk_colors` 用 `#rrggbb` 颜色值覆盖键盘配色，可改一项或多项，改 `config.json` 后重启生效。可用键名与默认值：

| 键名 | 含义 | 默认 |
|---|---|---|
| `KEY_BG` | 键帽背景 | `#2e2e36` |
| `KEY_FG` | 键帽主字色 | `#f0f0f2` |
| `SMALL_FG` | shift 上档小字 | `#8f8f9a` |
| `SMALL_ON` | 上档层小字高亮 | `#8fd0ff` |
| `HL_BG` | 高亮键底 | `#2d7dd2` |
| `HL_FG` | 高亮键字色 | `#ffffff` |
| `GLOW` | 高亮发光描边 | `#4aa3ff` |
| `ACT_BG` | 锁存态(shift/caps/ctrl)底 | `#b06a1f` |
| `ACT_FG` | 锁存态字色 | `#ffffff` |
| `BACKLIT` | 键底背光条 | `#3f6fa8` |
| `IME_CN` | 中/EN 中文态底 | `#1f7a3d` |

组合键可填的按钮名见 `config.json` 里的 `_buttons_note` 说明（A/B/X/Y/LB/RB/BACK/START/LS/RS）。主面板可直接调灵敏度 / 死区 / 滚动速度 / 曲线系数；「高级设置…」可调自动弹键盘、导航速度与两组组合键，改动即时保存。

## 打包为可执行文件

需要 Python 3.10+ 并装有 PyInstaller：

```bash
pip install pyinstaller requirements.txt
pyinstaller --noconfirm --clean --onefile --windowed --name GamepadMouse main.py
```

产物在 `dist/GamepadMouse.exe`（约 25 MB，自带 Python 与依赖，无需原机装 Python）。打包后 `config.json` 与日志自动生成在 exe 同目录，源码读取也会从 exe 目录而非临时目录定位。

## 项目结构

```
gamepad-mouse/
├── main.py                  # 手柄读取、鼠标/滚轮映射、设置面板(含高级设置)、托盘、虚拟键盘路由
├── osk.py                   # 虚拟键盘：Canvas 绘制、布局导航、shift 上档、发送按键
├── start_gamepad_mouse.bat  # 一键启动：选带 tkinter 的 Python、装依赖并运行
├── requirements.txt         # Python 依赖
├── config.json              # 运行时自动生成的配置文件
├── README.md                # 本说明
└── .gitignore               # 排除日志、缓存等
```

说明：
- 源码运行：首次运行自动生成 `config.json`，关闭时保存。
- `gamepad_mouse.log` 为运行日志（已被 `.gitignore` 忽略，不上传）。
- 若用 PyInstaller 打包，还会多出 `build/` 与 `dist/` 目录（构建产物，可随时删除后重建）。

## 说明与限制

- 通过 `SendInput` 模拟鼠标，无法控制以**更高完整性级别**运行的进程（如管理员权限窗口）。反作弊类竞技游戏请关闭本工具。
- 若未检测到手柄，程序仍可正常打开设置面板，插上手柄即自动识别。
