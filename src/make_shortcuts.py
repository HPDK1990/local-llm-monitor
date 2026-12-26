"""创建桌面快捷方式。

三个：
  1. 本地模型监控.lnk        → 完整程序（托盘 + 大面板 + 悬浮小窗）
  2. 本地模型悬浮窗.lnk      → 只开桌宠小浮窗（完整版，无托盘、无大面板）
  3. 本地模型精简浮窗.lnk    → 只开桌宠小浮窗（**精简版**，只 4 项）

用 `pythonw.exe` 当 TargetPath —— 无控制台窗口，
双击不会闪一个黑框，任务栏上也干净。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# 项目根 = 本文件的上上级（src/ -> 项目根）—— 运行时推导，不写死绝对路径
APP = str(Path(__file__).resolve().parent.parent)
# 解释器：优先用项目自己的 venv，没有就用**当前解释器**
# （公开副本 / CI 里没有 venv，硬找会指向不存在的文件）
_VENV = os.path.join(APP, ".venv", "Scripts")
PY = os.path.join(_VENV, "python.exe")
if not os.path.exists(PY):
    PY = sys.executable
PYW = os.path.join(_VENV, "pythonw.exe")
MON = os.path.join(APP, "src", "monitor.py")
ICON = os.path.join(APP, "icon", "monitor.ico")
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")

# pythonw.exe 不存在时退回 python.exe
LAUNCHER = PYW if os.path.exists(PYW) else PY

TARGETS = [
    ("本地模型监控.lnk", LAUNCHER, f'"{MON}"',
     "本地模型监控（完整面板 + 桌面悬浮窗）"),
    ("本地模型悬浮窗.lnk", LAUNCHER, f'"{MON}" --floating',
     "本地模型监控（桌面悬浮小窗 · 完整版）"),
    ("本地模型精简浮窗.lnk", LAUNCHER, f'"{MON}" --floating --compact',
     "本地模型监控（桌面悬浮小窗 · 精简版：状态/10S均token/GPU）"),
]

TPL = r"""
$ErrorActionPreference = "Stop"
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut('%(lnk)s')
$lnk.TargetPath = '%(py)s'
$lnk.Arguments = '%(args)s'
$lnk.WorkingDirectory = '%(app)s'
$lnk.IconLocation = '%(icon)s'
$lnk.Description = '%(desc)s'
$lnk.Save()
Write-Output "created: %(lnk)s"
"""

for name, target, args, desc in TARGETS:
    lnk = os.path.join(DESKTOP, name)
    ps = TPL % {"lnk": lnk, "py": target, "args": args.replace('"', ''),
                "app": APP, "icon": ICON, "desc": desc}
    p = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                       capture_output=True, timeout=60)
    out = p.stdout.decode("utf-8", "replace").strip()
    err = p.stderr.decode("utf-8", "replace").strip()
    print(out or ("FAILED: " + err))
    if os.path.exists(lnk):
        print(f"   -> {os.path.getsize(lnk)} bytes")
