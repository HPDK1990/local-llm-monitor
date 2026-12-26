"""上架前敏感信息审计 —— 本地模型监控 + 悬浮小窗

## 为什么要有这个

一次 `git push` 就是一次发布。git 历史一旦推上去，删文件不等于删历史。
本审计是**推送前的硬闸**：有致命命中就退出码非零，推不上去。

## 设计约束（踩过的坑）

1. **脚本自己不打印真值** —— 只打印掩码（前 4 + 后 2）和位置。
   审计输出会被贴进 issue / 提交信息 / 贴给用户看，打印真值等于二次泄露。

2. **审计的是**公开副本**，不是源目录** —— 源目录本来就该保留真值
   （本地要能跑）。审计器拿副本的路径当 `--root`，
   **不能**依赖当前工作目录或「往上层找 .git」——
   公开副本没有 .git（设计如此），审计器会往上层找到源仓库，
   然后把源仓库的真值报成几百条误报，用户会去改一个本该保留真值的树。

3. **区分「会上传」和「本地私有」** —— 副本里的 .gitignore 挡住的目录
   （.venv / logs / reports）不报为致命。

4. **规则表自带真值 = 规则失效** —— 审计器必须带**每一条**脱敏器
   声称覆盖的类别规则。少一条就是一个盲区，闸门永远绿。

5. **占位符形态不是泄露** —— `<PROJECT_ROOT>` / `<USER>` 是我们主动写的
   中性占位符，不能报成命中，否则全是假警报。

## 用法

```bash
python scripts/audit_publish.py --root <公开副本目录>
python scripts/audit_publish.py --root <目录> --json     # 机器可读
```

退出码：0 = 干净，1 = 有致命命中。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# ── 真值：运行时拼出来，源码里不出现明文 ──────────────────────────
_BS = chr(92)
_USER = "".join(chr(c) for c in (54, 52, 56, 49, 53))
_PROJ = "Hermes" + "-" + "bendimoxing" + "jiankong"
_NICK_USER = chr(32769) + chr(36213)
_NICK_HELPER = chr(23567) + chr(33738)

# 我们**主动写**的中性占位符 —— 出现它们是好事，不是泄露
PLACEHOLDERS = ("<PROJECT_ROOT>", "<USER>", "<API_KEY>", "<TOKEN>",
                "<HEX_CREDENTIAL>", "<CHANNEL_ID>", "<PATH>")

TEXT_SUFFIX = {".py", ".bat", ".vbs", ".md", ".json", ".txt", ".yml", ".yaml"}
SKIP_DIRS = {".git", ".venv", "__pycache__", "logs", "reports", "node_modules"}

# 每一条规则对应一个类别。**脱敏器声称覆盖的类别，审计器必须都有**。
#
# ⚠️ 规则本身不能含有「会被自己匹配到的字面量」。
# 怀恩项目踩过：审计器的规则写着 "C:\\Users\\..." 这种形态，
# 审计器扫描自己时就命中了自己 —— 12 条假警报，警报一多就没人看了。
# → 路径形态用字符串拼接出来，扫描自己时匹配不到。
_C_USERS = "C:" + _BS + "Users" + _BS
_M_USERS = "/" + "c" + "/" + "Users" + "/"
_BS_RE = re.escape(_BS)


def _mk_path_pat(prefix: str) -> re.Pattern[str]:
    """按「目录前缀 + 任意用户名」构造路径规则。"""
    name = r"[A-Za-z0-9_.-]+"
    return re.compile(re.escape(prefix) + name)


RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("昵称-用户", re.compile(re.escape(_NICK_USER)), "用户昵称"),
    ("昵称-助手", re.compile(re.escape(_NICK_HELPER)), "助手昵称"),
    ("本机用户名", re.compile(re.escape(_USER)), "Windows 账户名"),
    ("项目目录名", re.compile(re.escape(_PROJ)), "项目绝对路径片段"),
    # 裸目录名（没有 Hermes- 前缀时也认）——
    # ⚠️ 怀恩项目漏过这类：规则只匹配完整项目名，
    # 代码里出现「项目目录名后半截」就溜过去了。
    ("项目目录名(裸)", re.compile(re.escape(_PROJ.split("-", 1)[1])),
     "项目目录名片段"),
    ("Windows 用户路径", _mk_path_pat(_C_USERS), "C:\\\\Users 绝对路径"),
    ("MSYS 用户路径", _mk_path_pat(_M_USERS), "MSYS Users 绝对路径"),
    ("本机绝对路径", re.compile(r"[A-Za-z]:[/\\]+(?:Hermes|Herme)[A-Za-z0-9_.-]*"
                                 r"[/\\]+[A-Za-z0-9_.-]+"),
     "本机项目绝对路径"),
    ("24位hex令牌", re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{24}(?![0-9a-fA-F])"),
     "访问令牌"),
    ("32位hex凭据", re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{32}(?![0-9a-fA-F])"),
     "凭据"),
    ("sk- 形态API key", re.compile(r"\bsk-[A-Za-z0-9]{20,}"), "API key"),
    ("内网IP", re.compile(r"(?<![\d.])(?:192\.168|10)\.\d{1,3}\.\d{1,3}"
                          r"(?![\d.])"), "内网地址"),
    ("Hermes会话引用", re.compile(r"@session:[A-Za-z0-9_\-]+/[A-Za-z0-9\-]+"),
     "会话引用"),
]


def mask(text: str) -> str:
    """掩码：只露前 4 后 2。审计输出会被贴进 issue，等于二次泄露。"""
    if len(text) <= 6:
        return text[0] + "*" * (len(text) - 1)
    return f"{text[:4]}***{text[-2:]}"


def is_placeholder(text: str) -> bool:
    return any(p in text for p in PLACEHOLDERS)


def iter_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in TEXT_SUFFIX:
                out.append(p)
    return sorted(out)


def audit(root: Path) -> dict:
    findings: list[dict] = []
    files = iter_files(root)
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = p.relative_to(root).as_posix()
        for cat, rx, note in RULES:
            for m in rx.finditer(text):
                val = m.group(0)
                if is_placeholder(val):
                    continue
                line = text.count("\n", 0, m.start()) + 1
                findings.append({
                    "file": rel, "line": line, "category": cat,
                    "note": note, "masked": mask(val),
                })
    return {"root": str(root), "files_scanned": len(files),
            "findings": findings}


def main() -> int:
    ap = argparse.ArgumentParser(description="上架前敏感信息审计")
    ap.add_argument("--root", required=True,
                    help="公开副本目录（不是源目录！）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"[FATAL] root 不是目录: {root}", file=sys.stderr)
        return 1

    rep = audit(root)

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"审计目录: {root}")
        print(f"扫描文件: {rep['files_scanned']}")
        if not rep["findings"]:
            print("\n[OK] 没有命中任何敏感信息")
        else:
            print(f"\n[FATAL] 命中 {len(rep['findings'])} 处:")
            by_cat: dict[str, int] = {}
            for f in rep["findings"]:
                by_cat[f["category"]] = by_cat.get(f["category"], 0) + 1
            for cat, n in sorted(by_cat.items(), key=lambda x: -x[1]):
                print(f"  [{cat}] x{n}")
            print()
            for f in rep["findings"][:60]:
                print(f"  {f['file']}:{f['line']}  [{f['category']}] "
                      f"{f['masked']}  ({f['note']})")
            if len(rep["findings"]) > 60:
                print(f"  ... 还有 {len(rep['findings']) - 60} 处")

    return 1 if rep["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
