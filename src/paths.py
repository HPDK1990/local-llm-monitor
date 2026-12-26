"""项目路径与本机路径的集中解析。

**设计要点**：所有路径都**运行时推导**，源码里不写死任何绝对路径。
这样这份代码既能跑在本机工作区，也能跑在任何人的机器上——
公开版和本地版是同一份代码，不需要维护两套。

需要本机特有路径的地方（llama.cpp 引擎目录、模型目录、
另一个项目的切换脚本）走**环境变量 + 候选路径探测**，
探测不到就优雅跳过，而不是写死。
"""
from __future__ import annotations

import os
from pathlib import Path

# 项目根 = 本文件的上上级（src/paths.py -> src/ -> 项目根）
APP_ROOT = Path(__file__).resolve().parent.parent

SRC_DIR = APP_ROOT / "src"
CONFIG_DIR = APP_ROOT / "config"
ICON_DIR = APP_ROOT / "icon"
REPORTS_DIR = APP_ROOT / "reports"


def hermes_home() -> Path:
    """Hermes 主目录。

    优先读环境变量（公开版的读者按自己的环境设置），
    否则用 Windows 的 %LOCALAPPDATA%\\hermes，
    再退回 ~/.hermes。
    """
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        p = Path(local) / "hermes"
        if p.exists():
            return p
    return Path.home() / ".hermes"


def hermes_logs_dir() -> Path:
    return hermes_home() / "logs"


def find_llama_model_dirs() -> list[Path]:
    """找本地模型的模型目录（可选，多个候选）。

    没有就返回空列表 —— 监控程序会退化成「只看 GPU，不看模型」，
    而不是因为路径写死就跑不起来。
    """
    candidates: list[Path] = []
    env = os.environ.get("LLM_MODEL_DIR")
    if env:
        candidates.append(Path(env))
    for root in (Path("E:/models"), Path("D:/models"), Path.home() / "models"):
        if root.exists():
            for sub in root.iterdir():
                if sub.is_dir() and (sub / "config.json").exists():
                    candidates.append(sub)
    # 常见的模型文件名特征
    out: list[Path] = []
    for c in candidates:
        if any(p.suffix == ".gguf" for p in c.glob("*.gguf")):
            out.append(c)
    return out


def find_switch_script() -> Path | None:
    """找「切换本地模型」脚本（可选）。

    找不到就返回 None —— GUI 上那个按钮会显示「未配置」，
    而不是点一下就报错。

    搜索位置：环境变量 → 项目同级的 tools/ → 用户自定义目录。
    （不写死任何绝对路径 —— 那会让公开版在别人机器上指向不存在的目录。）
    """
    env = os.environ.get("LLM_SWITCH_SCRIPT")
    if env and Path(env).exists():
        return Path(env)
    candidates = [
        APP_ROOT.parent / "tools",
        APP_ROOT / "tools",
        Path.home() / "tools",
    ]
    for base in candidates:
        if not base.is_dir():
            continue
        for name in ("switch-local-model.sh", "switch_local_model.sh"):
            cand = base / name
            if cand.exists():
                return cand
    return None


def app_str(path: Path | str) -> str:
    """给 GUI/日志用的可读路径（不泄露本机用户名）。"""
    p = Path(path)
    try:
        return str(p.relative_to(APP_ROOT))
    except ValueError:
        return p.name
