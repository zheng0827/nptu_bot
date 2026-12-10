"""nptu_bot 啟動器：修改常用設定、啟動與停止 bot，並即時顯示 log。

只使用 Python 標準函式庫（tkinter），任何 Python 3.10 以上都能開啟。
啟動 bot 時會自動尋找已安裝 requirements.txt 套件的 Python 環境。
用法：雙擊 launcher.pyw，或在命令列執行 `python launcher.pyw`。說明見 LAUNCHER.md。
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable

ROOT = Path(__file__).resolve().parent
IS_WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUIRED_MODULES = ("discord", "httpx", "PIL", "dotenv", "Crypto")
LOG_MAX_LINES = 3000
LOGGED_IN_MARK = "Bot logged in as"
MIN_PYTHON = (3, 10)
# 自動重新啟動：每次等待的秒數逐次拉長；一小時內意外結束超過上限就停止；穩定執行超過 10 分鐘後重新計算等待時間
AUTO_RESTART_DELAYS = (10, 30, 60, 120, 300)
AUTO_RESTART_MAX_PER_HOUR = 5
AUTO_RESTART_STABLE_SECONDS = 600
COLORS = {"Gray": "#808080", "Blue": "#1f5fbf", "Orange": "#c76a00", "Red": "#c0392b", "Green": "#1e8449"}


# =============================================================================
# 設定項目（預設值與組員程式中的預設值一致）
# =============================================================================
@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    default: str
    kind: str  # "choice" | "int" | "bool"
    choices: tuple[str, ...] = ()
    minimum: int = 0
    unit: str = ""


SETTINGS: tuple[Setting, ...] = (
    # NptuRequester.py：os.getenv("NPTU_DEFAULT_SOURCE", "application")
    Setting("NPTU_DEFAULT_SOURCE", "資料來源", "application", "choice", ("website", "application")),
    # discord_bot.py：max(5, int(os.getenv("NPTU_POLL_INTERVAL_MINUTES", "30")))
    Setting("NPTU_POLL_INTERVAL_MINUTES", "DM 推播檢查間隔", "30", "int", minimum=5, unit="分鐘（最少 5）"),
    # NptuRequester.py：int(os.getenv("NPTU_CACHE_TTL", "300"))
    Setting("NPTU_CACHE_TTL", "查詢快取時間", "300", "int", minimum=0, unit="秒（0 表示不快取）"),
    # core/base_adapter.py：os.getenv("NPTU_DUMP_TEMP_DATA", "false")
    Setting("NPTU_DUMP_TEMP_DATA", "保存原始資料到 temp_data/", "false", "bool"),
)


@dataclass(frozen=True)
class Credential:
    key: str
    label: str
    hide_input: bool
    pattern: str  # 格式檢查用的 regex；空字串表示不檢查
    format_error: str
    strict: bool  # True：格式不符時不允許儲存；False：只提醒


CREDENTIALS: tuple[Credential, ...] = (
    Credential("DISCORD_TOKEN", "Discord Bot Token", True, r"[\w-]{20,}\.[\w-]{4,}\.[\w-]{20,}", "格式不像 Discord token", False),
    Credential("DISCORD_OWNER_ID", "Discord 使用者 ID（Owner）", False, r"\d{15,20}", "必須是 15~20 位數字", True),
    Credential("STUDENT_ID", "學號", False, r"[A-Za-z0-9]{5,20}", "只能是英文字母與數字", True),
    Credential("PASSWORD", "校務系統密碼", True, r"", "", False),
)
APP_KEY = "NPTU_APP_3DES_KEY"
MANAGED_KEYS = {s.key for s in SETTINGS} | {c.key for c in CREDENTIALS} | {APP_KEY}


def _is_bool_true(value: str) -> bool:
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _display(setting: Setting, value: str) -> str:
    if setting.kind == "bool":
        return "開啟" if _is_bool_true(value) else "關閉"
    return value


# =============================================================================
# .env 讀寫：只改指定的 key，保留註解、順序、編碼與換行字元
# =============================================================================
_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_DQ_ESCAPES = {"\\": "\\", "'": "'", '"': '"', "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def decode_env_value(raw: str) -> str:
    """依 python-dotenv 的規則解析值（引號、跳脫字元、行尾註解）。"""
    v = raw.strip()
    m = re.match(r"^'((?:\\'|[^'])*)'(?:\s+#.*|\s*)$", v)
    if m:
        return re.sub(r"\\([\\'])", lambda x: x.group(1), m.group(1))
    m = re.match(r'^"((?:\\"|[^"])*)"(?:\s+#.*|\s*)$', v)
    if m:
        return re.sub(r"""\\([\\'"abfnrtv])""", lambda x: _DQ_ESCAPES[x.group(1)], m.group(1))
    return re.sub(r"\s+#.*", "", v).rstrip()


def encode_env_value(value: str) -> str:
    """一般值直接寫入；含空白、#、引號或反斜線時用單引號包起來。"""
    if value == "" or re.fullmatch(r"[^\s#'\"\\]+", value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class EnvFile:
    def __init__(self, path: Path):
        self.path = path
        self.lines: list[str] = []
        self.newline = "\r\n" if IS_WINDOWS else "\n"
        self.bom = False
        self.ends_with_newline = True

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> "EnvFile":
        raw = self.path.read_bytes() if self.exists() else b""
        self.bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig")  # 不是 UTF-8 時丟出 UnicodeDecodeError，由呼叫端提示
        if "\r\n" in text:
            self.newline = "\r\n"
        elif "\n" in text:
            self.newline = "\n"
        self.ends_with_newline = text == "" or text.endswith(("\n", "\r"))
        self.lines = text.splitlines()
        return self

    def get(self, key: str) -> str | None:
        """回傳值；沒有這個 key 時回傳 None。重複定義時以最後一個為準（與 python-dotenv 相同）。"""
        found: str | None = None
        for line in self.lines:
            m = _LINE_RE.match(line)
            if m and m.group(1) == key:
                found = decode_env_value(m.group(2))
        return found

    def set(self, key: str, value: str) -> None:
        if "\n" in value or "\r" in value:
            raise ValueError("值不能包含換行")
        new_line = f"{key}={encode_env_value(value)}"
        replaced = False
        for i, line in enumerate(self.lines):
            m = _LINE_RE.match(line)
            if m and m.group(1) == key:
                self.lines[i] = new_line
                replaced = True
        if not replaced:
            self.lines.append(new_line)

    def save(self) -> None:
        text = self.newline.join(self.lines)
        if self.ends_with_newline or not self.lines:
            text += self.newline
        data = text.encode("utf-8")
        if self.bom:
            data = b"\xef\xbb\xbf" + data
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, self.path)


def example_placeholders(root: Path) -> dict[str, str]:
    """.env.example 裡的範例值，用來判斷某個欄位是不是還沒填。"""
    example = root / ".env.example"
    if not example.is_file():
        return {}
    try:
        env = EnvFile(example).load()
    except (OSError, UnicodeDecodeError):
        return {}
    out = {}
    for line in env.lines:
        m = _LINE_RE.match(line)
        if m:
            out[m.group(1)] = decode_env_value(m.group(2))
    return out


def mask_student_id(value: str) -> str:
    return value[:3] + "*" * max(0, len(value) - 3)


# =============================================================================
# 尋找可執行 bot 的 Python
# =============================================================================
def _python_in(prefix: Path) -> Path | None:
    for parts in (("Scripts", "python.exe"), ("python.exe",), ("bin", "python3"), ("bin", "python")):
        p = prefix.joinpath(*parts)
        if p.is_file():
            return p
    return None


def _console_python(exe: Path) -> Path:
    """pythonw.exe 沒有輸出，改用同資料夾的 python.exe。"""
    if exe.name.lower() == "pythonw.exe":
        alt = exe.with_name("python.exe")
        if alt.is_file():
            return alt
    return exe


def _conda_bases() -> list[Path]:
    bases: list[Path] = []
    conda_exe = os.environ.get("CONDA_EXE")
    if conda_exe:
        bases.append(Path(conda_exe).resolve().parent.parent)
    roots = [Path.home()]
    for var in ("LOCALAPPDATA", "ProgramData"):
        if os.environ.get(var):
            roots.append(Path(os.environ[var]))
    for r in roots:
        for name in ("anaconda3", "miniconda3", "miniforge3", "mambaforge"):
            bases.append(r / name)
    return [b for b in bases if b.is_dir()]


def candidate_pythons(root: Path) -> list[tuple[str, Path]]:
    """依優先順序列出可能的 Python：專案 venv、目前 Conda 環境、其他 Conda 環境、開啟啟動器的 Python。"""
    found: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(label: str, path: Path | None) -> None:
        if not path or not path.is_file():
            return
        key = os.path.normcase(str(path.resolve()))
        if key not in seen:
            seen.add(key)
            found.append((label, path))

    for name in ("venv", ".venv", "env"):
        add(f"專案的 {name}", _python_in(root / name))
    if os.environ.get("CONDA_PREFIX"):
        add("目前啟用的 Conda 環境", _python_in(Path(os.environ["CONDA_PREFIX"])))

    conda_envs: list[Path] = []
    for base in _conda_bases():
        envs_dir = base / "envs"
        if envs_dir.is_dir():
            conda_envs.extend(sorted(p for p in envs_dir.iterdir() if p.is_dir()))
        conda_envs.append(base)
    conda = shutil.which("conda")
    if conda:
        try:
            out = subprocess.run(
                [conda, "env", "list", "--json"], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW
            )
            conda_envs.extend(Path(p) for p in json.loads(out.stdout or "{}").get("envs", []))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    # 名稱含 nptu 的環境優先
    conda_envs.sort(key=lambda p: 0 if "nptu" in p.name.lower() else 1)
    for env in conda_envs:
        add(f"Conda 環境 {env.name}", _python_in(env))

    add("開啟啟動器的 Python", _console_python(Path(sys.executable)))
    return found


def check_python(python: Path) -> tuple[bool, str]:
    """確認這個 Python 是 3.10 以上，而且裝了 bot 需要的套件；回傳 (是否可用, 版本或不能用的原因)。"""
    code = f"import sys; print('%d.%d.%d' % sys.version_info[:3], flush=True); import {', '.join(REQUIRED_MODULES)}"
    try:
        out = subprocess.run(
            [str(python), "-c", code], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    version = (out.stdout or "").strip().splitlines()[0] if (out.stdout or "").strip() else ""
    parts = tuple(int(x) for x in version.split(".")[:2] if x.isdigit())
    if len(parts) == 2 and parts < MIN_PYTHON:
        return False, f"Python {version} 版本太舊（需要 {MIN_PYTHON[0]}.{MIN_PYTHON[1]} 以上）"
    if out.returncode == 0:
        return True, version
    m = re.search(r"No module named '([^']+)'", out.stderr or "")
    return False, f"缺少套件 {m.group(1)}" if m else (out.stderr.strip().splitlines() or ["無法執行"])[-1]


def python_fingerprint(python: Path, root: Path) -> str | None:
    """用來判斷上次的檢查結果還能不能用：Python 執行檔或 requirements.txt 有變動時就會不同。"""
    try:
        st = python.stat()
        req = root / "requirements.txt"
        req_mtime = req.stat().st_mtime_ns if req.is_file() else 0
        return f"{os.path.normcase(str(python.resolve()))}|{st.st_mtime_ns}|{st.st_size}|{req_mtime}"
    except OSError:
        return None


# =============================================================================
# Windows Job Object：啟動器結束（包含當掉或被強制結束）時，bot 一定跟著結束
# =============================================================================
class KillOnCloseJob:
    def __init__(self) -> None:
        self.handle = None
        if not IS_WINDOWS:
            return
        try:
            import ctypes
            from ctypes import wintypes

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
                )]

            class BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
                ]

            class EXTENDED_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
            k32.SetInformationJobObject.restype = wintypes.BOOL
            k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
            k32.AssignProcessToJobObject.restype = wintypes.BOOL
            k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)

            handle = k32.CreateJobObjectW(None, None)
            if not handle:
                return
            info = EXTENDED_LIMIT()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):  # 9 = 延伸限制資訊
                return
            self.handle = handle
            self._assign = k32.AssignProcessToJobObject
        except (AttributeError, OSError):
            self.handle = None

    def assign(self, proc: subprocess.Popen[bytes]) -> bool:
        """把 bot 加入 Job；啟動器的 Job 控制代碼關閉時（啟動器結束），Windows 會結束 Job 裡的所有程序。"""
        if not self.handle:
            return False
        try:
            return bool(self._assign(self.handle, int(proc._handle)))  # type: ignore[attr-defined]
        except (AttributeError, OSError, ValueError):
            return False


def find_running_bots() -> list[int]:
    """找出不是由這個啟動器啟動、正在執行 main.py 的 Python（只支援 Windows）。"""
    if not IS_WINDOWS:
        return []
    cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
        "Where-Object { $_.CommandLine -match 'main\\.py' } | ForEach-Object { $_.ProcessId }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.stdout.split() if x.isdigit()]


# =============================================================================
# 圖形介面
# =============================================================================
class LauncherApp:
    def __init__(self, master: tk.Tk, root: Path = ROOT):
        self.master = master
        self.root = root
        self.env_path = root / ".env"
        self.config_path = root / "data" / "launcher.json"
        self.placeholders = example_placeholders(root)

        self.proc: subprocess.Popen[bytes] | None = None
        self.python: Path | None = None
        self.python_label = ""
        self.user_stopped = False
        self.restart_pending = False
        self.close_pending = False
        self.settings_changed_while_running = False
        self.job = KillOnCloseJob()
        self.config = self._load_config()
        self.auto_restart_var = tk.BooleanVar(value=bool(self.config.get("auto_restart", False)))
        self.auto_restart_after: str | None = None  # 排定中的自動重新啟動（tk after id）
        self.restart_attempt = 0
        self.crash_times: list[float] = []
        self.started_at = 0.0
        self.mask_values: list[tuple[re.Pattern[str], str]] = []
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()

        self.file_values: dict[str, str | None] = {}
        self.vars: dict[str, tk.StringVar] = {}
        self.status_labels: dict[str, ttk.Label] = {}
        self.cred_labels: dict[str, ttk.Label] = {}

        self._setup_style()
        self._build_ui()
        master.protocol("WM_DELETE_WINDOW", self.on_close)
        master.after(100, self._drain_events)
        master.after(200, self._startup)

    # --- 外觀與版面 ---
    def _setup_style(self) -> None:
        self.master.title("nptu_bot 啟動器")
        self.master.minsize(760, 640)
        style = ttk.Style(self.master)
        if IS_WINDOWS:
            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                try:
                    tkfont.nametofont(name).configure(family="Microsoft JhengHei UI", size=10)
                except tk.TclError:
                    pass
        bold = tkfont.nametofont("TkDefaultFont").copy()
        bold.configure(size=11, weight="bold")
        for name, color in COLORS.items():
            style.configure(f"{name}.TLabel", foreground=color)
            style.configure(f"Status{name}.TLabel", foreground=color, font=bold)
        style.configure("Status.TLabel", font=bold)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.master, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        # 執行環境
        env_box = ttk.LabelFrame(outer, text="執行環境", padding=8)
        env_box.grid(row=0, column=0, sticky="ew")
        env_box.columnconfigure(0, weight=1)
        self.python_text = ttk.Label(env_box, text="尋找 Python 中…", style="Gray.TLabel")
        self.python_text.grid(row=0, column=0, sticky="w")
        ttk.Button(env_box, text="選擇…", command=self.choose_python).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(env_box, text="重新偵測", command=lambda: self.detect_python(force=True)).grid(row=0, column=2, padx=(8, 0))

        # 設定
        set_box = ttk.LabelFrame(outer, text="設定（修改後按「儲存設定」，bot 重新啟動後生效）", padding=8)
        set_box.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        set_box.columnconfigure(2, weight=1)
        for i, s in enumerate(SETTINGS):
            ttk.Label(set_box, text=s.label).grid(row=i, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=s.default)
            self.vars[s.key] = var
            cell = ttk.Frame(set_box)
            cell.grid(row=i, column=1, sticky="w", padx=8)
            if s.kind == "choice":
                for c in s.choices:
                    ttk.Radiobutton(cell, text=c, value=c, variable=var).pack(side="left", padx=(0, 10))
            elif s.kind == "int":
                ttk.Spinbox(cell, from_=s.minimum, to=100000, textvariable=var, width=8).pack(side="left")
                ttk.Label(cell, text=s.unit).pack(side="left", padx=(6, 0))
            else:
                var.set("true" if _is_bool_true(s.default) else "false")
                ttk.Checkbutton(cell, text="開啟", variable=var, onvalue="true", offvalue="false").pack(side="left")
            status = ttk.Label(set_box, text="")
            status.grid(row=i, column=2, sticky="w")
            self.status_labels[s.key] = status
            ttk.Button(set_box, text="還原", width=6, command=lambda s=s: self.vars[s.key].set(s.default)).grid(
                row=i, column=3, padx=(8, 0)
            )
            var.trace_add("write", lambda *_a, s=s: self._refresh_setting_status(s))
        btns = ttk.Frame(set_box)
        btns.grid(row=len(SETTINGS), column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Button(btns, text="儲存設定", command=self.save_settings).pack(side="left")
        ttk.Button(btns, text="捨棄修改", command=self.reload_env).pack(side="left", padx=(8, 0))

        # 帳號
        cred_box = ttk.LabelFrame(outer, text="帳號設定（token、密碼與 Discord ID 不顯示內容）", padding=8)
        cred_box.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        cred_box.columnconfigure(1, weight=1)
        for i, c in enumerate(CREDENTIALS):
            ttk.Label(cred_box, text=c.label).grid(row=i, column=0, sticky="w", pady=2)
            lbl = ttk.Label(cred_box, text="")
            lbl.grid(row=i, column=1, sticky="w", padx=8)
            self.cred_labels[c.key] = lbl
            ttk.Button(cred_box, text="重新輸入", command=lambda c=c: self.edit_credential(c)).grid(row=i, column=2)

        # Bot 控制
        bot_box = ttk.LabelFrame(outer, text="Bot", padding=8)
        bot_box.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        bot_box.columnconfigure(0, weight=1)
        self.status_text = ttk.Label(bot_box, text="狀態：已停止", style="Status.TLabel")
        self.status_text.grid(row=0, column=0, sticky="w")
        self.start_btn = ttk.Button(bot_box, text="啟動", command=self.start_bot)
        self.stop_btn = ttk.Button(bot_box, text="停止", command=self.stop_bot)
        self.restart_btn = ttk.Button(bot_box, text="重新啟動", command=self.restart_bot)
        self.start_btn.grid(row=0, column=1, padx=(8, 0))
        self.stop_btn.grid(row=0, column=2, padx=(8, 0))
        self.restart_btn.grid(row=0, column=3, padx=(8, 0))
        ttk.Button(bot_box, text="清除 log", command=self.clear_log).grid(row=0, column=4, padx=(8, 0))
        ttk.Checkbutton(
            bot_box,
            text="意外結束時自動重新啟動",
            variable=self.auto_restart_var,
            command=self._on_auto_restart_toggle,
        ).grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        self.hint_text = ttk.Label(bot_box, text="", style="Orange.TLabel")
        self.hint_text.grid(row=2, column=0, columnspan=5, sticky="w")

        # Log
        self.log = ScrolledText(outer, height=14, state="disabled", wrap="word", font=("Consolas", 10))
        self.log.grid(row=4, column=0, sticky="nsew", pady=(8, 0))
        self._update_buttons()

    # --- 啟動流程 ---
    def _startup(self) -> None:
        if not self.env_path.is_file():
            example = self.root / ".env.example"
            if example.is_file() and messagebox.askyesno(
                "找不到 .env", "專案資料夾裡沒有 .env。\n要用 .env.example 建立一份嗎？建立後再到「帳號設定」填入資料。"
            ):
                shutil.copyfile(example, self.env_path)
        self.reload_env()
        self.detect_python(force=False)

    def post(self, fn: Callable[[], None]) -> None:
        """背景執行緒要更新畫面時，透過佇列交給主執行緒。"""
        self.events.put(("call", fn))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "call":
                    payload()  # type: ignore[operator]
                elif kind == "line":
                    self._on_bot_line(str(payload))
                elif kind == "exit":
                    self._on_bot_exit(int(payload))  # type: ignore[arg-type]
        except queue.Empty:
            pass
        self.master.after(100, self._drain_events)

    # --- .env ---
    def _load_env(self) -> EnvFile | None:
        try:
            return EnvFile(self.env_path).load()
        except UnicodeDecodeError:
            messagebox.showerror("無法讀取 .env", ".env 不是 UTF-8 編碼，請用編輯器另存為 UTF-8 後再開啟啟動器。")
        except OSError as exc:
            messagebox.showerror("無法讀取 .env", str(exc))
        return None

    def _is_filled(self, value: str | None, key: str) -> bool:
        return bool(value) and value != self.placeholders.get(key)

    def reload_env(self) -> None:
        env = self._load_env() if self.env_path.is_file() else None
        for s in SETTINGS:
            value = env.get(s.key) if env else None
            self.file_values[s.key] = value
            ui_value = value if value is not None and self._valid_setting(s, value) else s.default
            if s.kind == "bool":
                ui_value = "true" if _is_bool_true(ui_value) else "false"
            self.vars[s.key].set(ui_value)
            self._refresh_setting_status(s)
        for c in CREDENTIALS:
            self._refresh_credential(c, env.get(c.key) if env else None)

    @staticmethod
    def _valid_setting(s: Setting, value: str) -> bool:
        if s.kind == "choice":
            return value.strip().lower() in s.choices
        if s.kind == "int":
            return bool(re.fullmatch(r"-?\d+", value.strip())) and int(value) >= s.minimum
        return True

    def _refresh_setting_status(self, s: Setting) -> None:
        ui = self.vars[s.key].get().strip()
        file_value = self.file_values.get(s.key)
        if s.kind == "bool":
            same_as_file = file_value is not None and _is_bool_true(file_value) == _is_bool_true(ui)
            is_default = _is_bool_true(ui) == _is_bool_true(s.default)
        else:
            same_as_file = file_value is not None and file_value.strip() == ui
            is_default = ui == s.default
        if file_value is None:
            same_as_file = is_default  # 沒寫在 .env 時，bot 會使用預設值

        if is_default:
            text, style = "預設", "Gray.TLabel"
        else:
            text, style = f"已修改（預設：{_display(s, s.default)}）", "Blue.TLabel"
        if file_value is not None and not self._valid_setting(s, file_value):
            text, style = f"{text}，.env 裡的值無效，請按儲存修正", "Red.TLabel"
        elif not same_as_file:
            text, style = f"{text}，尚未儲存", "Orange.TLabel"
        self.status_labels[s.key].configure(text=text, style=style)

    def _refresh_credential(self, c: Credential, value: str | None) -> None:
        if not self._is_filled(value, c.key):
            text, style = "未設定", "Red.TLabel"
        elif c.pattern and not re.fullmatch(c.pattern, value or ""):
            text, style = f"格式有誤（{c.format_error}）", "Orange.TLabel"
        elif c.key == "STUDENT_ID":
            text, style = f"已設定（{value}）", "Green.TLabel"
        else:
            text, style = "已設定", "Green.TLabel"
        self.cred_labels[c.key].configure(text=text, style=style)

    def save_settings(self) -> bool:
        values: dict[str, str] = {}
        for s in SETTINGS:
            v = self.vars[s.key].get().strip()
            if s.kind == "int" and not self._valid_setting(s, v):
                messagebox.showerror("設定有誤", f"{s.label} 必須是整數，而且不能小於 {s.minimum}。")
                return False
            values[s.key] = v
        env = self._load_env()
        if env is None:
            return False
        for key, v in values.items():
            env.set(key, v)
        try:
            env.save()
        except OSError as exc:
            messagebox.showerror("儲存失敗", str(exc))
            return False
        self.reload_env()
        self._warn_app_key(env)
        if self.proc:
            self.settings_changed_while_running = True
            self.hint_text.configure(text="設定已儲存，按「重新啟動」後生效。")
        self.log_line("[啟動器] 設定已儲存。")
        return True

    def _has_unsaved(self) -> bool:
        return any("尚未儲存" in str(self.status_labels[s.key].cget("text")) or "無效" in str(self.status_labels[s.key].cget("text")) for s in SETTINGS)

    def _warn_app_key(self, env: EnvFile) -> None:
        if self.vars["NPTU_DEFAULT_SOURCE"].get() == "application" and not self._is_filled(env.get(APP_KEY), APP_KEY):
            messagebox.showwarning(
                "缺少 3DES 金鑰",
                "application 來源需要 .env 裡的 NPTU_APP_3DES_KEY，目前沒有設定，個人功能會無法使用（公開查詢仍可用）。",
            )

    def edit_credential(self, c: Credential) -> None:
        value = simpledialog.askstring(
            "重新輸入", f"請輸入新的 {c.label}：", show="●" if c.hide_input else "", parent=self.master
        )
        if value is None:
            return
        value = value.strip()
        if not value:
            messagebox.showerror("沒有輸入", "內容不能是空白。")
            return
        if c.pattern and not re.fullmatch(c.pattern, value):
            if c.strict:
                messagebox.showerror("格式有誤", f"{c.label}{c.format_error}。")
                return
            if not messagebox.askyesno("格式可能有誤", f"{c.label}{c.format_error}，仍要儲存嗎？"):
                return
        env = self._load_env()
        if env is None:
            return
        env.set(c.key, value)
        try:
            env.save()
        except OSError as exc:
            messagebox.showerror("儲存失敗", str(exc))
            return
        self._refresh_credential(c, value)
        self.log_line(f"[啟動器] 已更新 {c.label}。")
        if self.proc:
            self.hint_text.configure(text="帳號設定已更新，按「重新啟動」後生效。")

    # --- 啟動器自己的設定（data/launcher.json，不會被 commit）---
    def _load_config(self) -> dict:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_config(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(json.dumps(self.config, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            self.log_line(f"[啟動器] 無法儲存啟動器設定：{exc}")

    def _on_auto_restart_toggle(self) -> None:
        self.config["auto_restart"] = bool(self.auto_restart_var.get())
        self._save_config()
        if not self.auto_restart_var.get():
            self._cancel_auto_restart()

    # --- Python ---
    def _saved_python(self) -> Path | None:
        p = Path(self.config.get("python") or "")
        return p if str(p) not in ("", ".") and p.is_file() else None

    def _remember_verified(self, path: Path, version: str) -> None:
        fp = python_fingerprint(path, self.root)
        if fp:
            self.config["verified"] = {fp: version}  # 只記最近一個，避免檔案越來越大
            self._save_config()

    def detect_python(self, force: bool) -> None:
        """force=True（按「重新偵測」）時忽略上次的選擇與檢查結果，全部重新檢查。"""
        self.python = None
        self.python_text.configure(text="尋找 Python 中…", style="Gray.TLabel")
        self._update_buttons()
        verified = {} if force else dict(self.config.get("verified") or {})

        def work() -> None:
            tried: list[str] = []
            saved = None if force else self._saved_python()
            candidates = ([("上次選擇的", saved)] if saved else []) + candidate_pythons(self.root)
            for label, path in candidates:
                fp = python_fingerprint(path, self.root)
                if fp and fp in verified:
                    ok, info, cached = True, str(verified[fp]), True
                else:
                    (ok, info), cached = check_python(path), False
                if ok:
                    def done(label: str = label, path: Path = path, info: str = info, cached: bool = cached) -> None:
                        if not cached:
                            self._remember_verified(path, info)
                        self._set_python(path, f"{label}（Python {info}）")

                    self.post(done)
                    return
                tried.append(f"{label}：{info}")
            self.post(lambda: self._python_not_found(tried))

        threading.Thread(target=work, daemon=True).start()

    def _set_python(self, path: Path, label: str) -> None:
        self.python = path
        self.python_label = label
        self.python_text.configure(text=f"{label}\n{path}", style="TLabel")
        self._update_buttons()

    def _python_not_found(self, tried: list[str]) -> None:
        self.python_text.configure(
            text="找不到已安裝 bot 所需套件的 Python。請在你的 Python 環境執行：pip install -r requirements.txt，再按「重新偵測」。",
            style="Red.TLabel",
        )
        self.log_line("[啟動器] 找不到可用的 Python，檢查過：")
        for t in tried or ["（沒有找到任何 Python）"]:
            self.log_line(f"  - {t}")
        self._update_buttons()

    def choose_python(self) -> None:
        types = [("python.exe", "python.exe"), ("所有檔案", "*.*")] if IS_WINDOWS else [("python", "python*")]
        chosen = filedialog.askopenfilename(title="選擇 Python 執行檔", filetypes=types, parent=self.master)
        if not chosen:
            return
        path = _console_python(Path(chosen))
        ok, info = check_python(path)
        if not ok:
            messagebox.showerror("無法使用這個 Python", f"{info}\n請先在這個環境執行 pip install -r requirements.txt。")
            return
        self.config["python"] = str(path)
        self._remember_verified(path, info)
        self._set_python(path, f"手動選擇（Python {info}）")

    # --- Bot 程序 ---
    def _update_buttons(self) -> None:
        running = self.proc is not None
        self.start_btn.configure(state="disabled" if running or not self.python else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        self.restart_btn.configure(state="normal" if running and self.python else "disabled")

    def _set_status(self, text: str, color: str = "") -> None:
        """color 為 COLORS 的名稱（Red、Green、Orange…），空字串表示預設顏色。"""
        self.status_text.configure(text=f"狀態：{text}", style=f"Status{color}.TLabel")

    def start_bot(self) -> None:
        if self.proc or not self.python:
            return
        self._cancel_auto_restart()  # 手動啟動時取消排定中的自動重啟，並重新計算次數
        self.restart_attempt = 0
        self.crash_times = []
        if self._has_unsaved():
            ans = messagebox.askyesnocancel("尚未儲存", "有尚未儲存的設定，要先儲存再啟動嗎？\n選「否」會用 .env 目前的設定啟動。")
            if ans is None or (ans and not self.save_settings()):
                return
        env = self._load_env()
        if env is None:
            return
        for key, name in (("DISCORD_TOKEN", "Discord Bot Token"), ("DISCORD_OWNER_ID", "Discord 使用者 ID")):
            if not self._is_filled(env.get(key), key):
                messagebox.showerror("無法啟動", f"還沒設定 {name}，請先在「帳號設定」填入。")
                return
        if not re.fullmatch(r"\d{15,20}", env.get("DISCORD_OWNER_ID") or ""):
            messagebox.showerror("無法啟動", "Discord 使用者 ID 格式有誤。沒有正確設定時，所有人都能使用你的個人功能。")
            return
        if not all(self._is_filled(env.get(k), k) for k in ("STUDENT_ID", "PASSWORD")):
            if not messagebox.askyesno("帳號未設定", "學號或密碼還沒設定，個人功能會無法使用。仍要啟動嗎？"):
                return
        self._warn_app_key(env)
        self._prepare_masks(env)
        self.start_btn.configure(state="disabled")
        self._set_status("檢查中…")

        def check_then_start() -> None:
            others = find_running_bots()
            self.post(lambda: self._launch(others))

        threading.Thread(target=check_then_start, daemon=True).start()

    def _prepare_masks(self, env: EnvFile) -> None:
        """log 裡出現帳密、token、學號時遮住。"""
        self.mask_values = []
        for key in ("DISCORD_TOKEN", "PASSWORD", APP_KEY, "DISCORD_OWNER_ID", "STUDENT_ID"):
            v = env.get(key) or ""
            if len(v) >= 4 and self._is_filled(v, key):
                repl = mask_student_id(v) if key == "STUDENT_ID" else "***"
                self.mask_values.append((re.compile(re.escape(v), re.IGNORECASE), repl))

    def _launch(self, others: list[int]) -> None:
        if others and not messagebox.askyesno(
            "已有 bot 在執行",
            f"偵測到其他正在執行的 bot（PID {', '.join(map(str, others))}），可能是在 PowerShell 手動啟動的。\n"
            "同一個 token 同時執行兩個 bot 會互相干擾。仍要啟動嗎？",
        ):
            self._set_status("已停止")
            self._update_buttons()
            return
        child_env = os.environ.copy()
        for key in MANAGED_KEYS:  # 讓 .env 的設定一定生效（系統環境變數會蓋過 .env）
            child_env.pop(key, None)
        child_env.update({"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
        try:
            self.proc = subprocess.Popen(
                [str(self.python), "-u", "main.py"],
                cwd=self.root,
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW,
            )
        except OSError as exc:
            messagebox.showerror("啟動失敗", str(exc))
            self._set_status("已停止")
            self._update_buttons()
            return
        if not self.job.assign(self.proc) and IS_WINDOWS:
            self.log_line("[啟動器] 無法把 bot 綁定到啟動器；啟動器若被強制結束，bot 可能留在背景執行。")
        self.user_stopped = False
        self.settings_changed_while_running = False
        self.started_at = time.monotonic()
        self.hint_text.configure(text="")
        source = self.file_values.get("NPTU_DEFAULT_SOURCE") or "application（預設）"
        self.log_line(f"[啟動器] 啟動 bot，資料來源：{source}")
        self._set_status("啟動中…", "Orange")
        self._update_buttons()
        threading.Thread(target=self._read_output, args=(self.proc,), daemon=True).start()

    def _read_output(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            self.events.put(("line", raw.decode("utf-8", errors="replace").rstrip("\r\n")))
        self.events.put(("exit", proc.wait()))

    def _on_bot_line(self, line: str) -> None:
        self.log_line(line)
        if LOGGED_IN_MARK in line:
            self._set_status("執行中", "Green")

    def _on_bot_exit(self, code: int) -> None:
        self.proc = None
        if self.user_stopped:
            self._set_status("已停止")
            self.log_line("[啟動器] bot 已停止。")
        else:
            self._set_status(f"已停止（異常結束，代碼 {code}），請看下方 log", "Red")
            self.log_line(f"[啟動器] bot 意外結束，代碼 {code}。")
        self._update_buttons()
        if self.close_pending:
            self.master.destroy()
            return
        if self.restart_pending:
            self.restart_pending = False
            self.start_bot()
            return
        if not self.user_stopped and self.auto_restart_var.get():
            self._schedule_auto_restart()

    # --- 自動重新啟動 ---
    def _schedule_auto_restart(self) -> None:
        now = time.monotonic()
        if self.started_at and now - self.started_at >= AUTO_RESTART_STABLE_SECONDS:
            self.restart_attempt = 0  # 上次穩定執行了一段時間，等待時間從頭算
        self.crash_times = [t for t in self.crash_times if now - t < 3600] + [now]
        if len(self.crash_times) > AUTO_RESTART_MAX_PER_HOUR:
            self.log_line(
                f"[啟動器] 一小時內已意外結束 {len(self.crash_times)} 次，停止自動重新啟動。請看上方 log 找出原因後手動啟動。"
            )
            self.hint_text.configure(text="自動重新啟動已暫停：一小時內意外結束太多次。")
            return
        delay = AUTO_RESTART_DELAYS[min(self.restart_attempt, len(AUTO_RESTART_DELAYS) - 1)]
        self.restart_attempt += 1
        self.log_line(f"[啟動器] {delay} 秒後自動重新啟動（第 {self.restart_attempt} 次）。")
        self._set_status(f"意外結束，{delay} 秒後自動重新啟動", "Orange")
        self.auto_restart_after = self.master.after(delay * 1000, self._auto_restart_now)

    def _auto_restart_now(self) -> None:
        self.auto_restart_after = None
        if self.proc or not self.auto_restart_var.get():
            return
        if not self.python:
            self.log_line("[啟動器] 找不到可用的 Python，取消自動重新啟動。")
            return
        # 自動重啟不跳出任何確認視窗：未儲存的設定不寫入，直接用 .env 目前的內容
        env = self._load_env()
        if env is None:
            return
        self._prepare_masks(env)
        self._set_status("自動重新啟動中…", "Orange")
        self._launch([])

    def _cancel_auto_restart(self) -> None:
        if self.auto_restart_after:
            try:
                self.master.after_cancel(self.auto_restart_after)
            except tk.TclError:
                pass
            self.auto_restart_after = None
            self.log_line("[啟動器] 已取消自動重新啟動。")
            if not self.proc:
                self._set_status("已停止")

    def stop_bot(self) -> None:
        self._cancel_auto_restart()
        proc = self.proc
        if not proc:
            return
        self.user_stopped = True
        self._set_status("停止中…", "Orange")
        self.stop_btn.configure(state="disabled")
        self.restart_btn.configure(state="disabled")

        def work() -> None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

        threading.Thread(target=work, daemon=True).start()

    def restart_bot(self) -> None:
        if not self.proc:
            self.start_bot()
            return
        self.restart_pending = True
        self.stop_bot()

    def on_close(self) -> None:
        self._cancel_auto_restart()
        if not self.proc:
            self.master.destroy()
            return
        if messagebox.askyesno("關閉啟動器", "bot 正在執行，關閉啟動器會一起停止 bot。確定要關閉嗎？"):
            self.close_pending = True
            self.stop_bot()

    # --- Log ---
    def log_line(self, line: str) -> None:
        for pattern, repl in self.mask_values:
            line = pattern.sub(repl, line)
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        extra = int(self.log.index("end-1c").split(".")[0]) - LOG_MAX_LINES
        if extra > 0:
            self.log.delete("1.0", f"{extra + 1}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")


def main() -> None:
    if IS_WINDOWS:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 高解析度螢幕不模糊
        except (AttributeError, OSError):
            pass
    master = tk.Tk()
    LauncherApp(master)
    master.mainloop()


if __name__ == "__main__":
    main()
