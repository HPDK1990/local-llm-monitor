"""受控的写操作层。

**设计红线**：collector.py 只读；这里的所有函数都是写操作，
必须由用户在 GUI 上显式点击才会被调用，且每一步都有确认/日志。

所有写操作都走外部已验证的脚本，不自己拼 llama-server 命令行。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any

from paths import (APP_ROOT, REPORTS_DIR, find_llama_model_dirs,
                   find_switch_script, hermes_logs_dir)

# 需要本机路径的地方全部走运行时探测，不写死绝对路径。
# 探测不到就是「未配置」，GUI 会提示，程序不会崩。
LOG_DIRS = [
    *[str(p) for p in find_llama_model_dirs()],
    str(hermes_logs_dir()),
]


def _switch_script() -> str | None:
    """「切换本地模型」脚本路径（可选，探测不到返回 None）。"""
    p = find_switch_script()
    return str(p) if p else None


def _hidden_flag() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def switch_model(which: str) -> tuple[bool, str]:
    """调用已验证的一键切换脚本。which: muse | qwen | stop | status"""
    if which not in ("muse", "qwen", "stop", "status"):
        return False, f"未知目标: {which}"
    script = _switch_script()
    if not script:
        return False, ("未配置切换脚本 —— 设置环境变量 LLM_SWITCH_SCRIPT "
                       "指向 switch-local-model.sh")
    if not os.path.exists(script):
        return False, f"找不到切换脚本: {script}"
    try:
        p = subprocess.run(
            ["bash", script, which],
            capture_output=True, timeout=120,
            creationflags=_hidden_flag(),
        )
        out = (p.stdout + p.stderr).decode("utf-8", "replace").strip()
        return p.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, "切换超时（120 秒）"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def open_folder(path: str) -> tuple[bool, str]:
    if not os.path.isdir(path):
        return False, f"目录不存在: {path}"
    try:
        os.startfile(path)  # type: ignore[attr-defined]
        return True, path
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def open_file(path: str) -> tuple[bool, str]:
    if not os.path.exists(path):
        return False, f"文件不存在: {path}"
    try:
        os.startfile(path)  # type: ignore[attr-defined]
        return True, path
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def export_diagnostic(data: dict[str, Any], path: str) -> tuple[bool, str]:
    """导出一份完整的诊断快照（JSON），用于"优化 / 修复"时对比前后差异。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True, path
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def default_report_path() -> str:
    base = str(REPORTS_DIR)
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, f"diag-{time.strftime('%Y%m%d-%H%M%S')}.json")
