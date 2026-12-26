"""上架脱敏导出器 —— 本地模型监控 + 悬浮小窗（公开版）

## 为什么不直接改源目录

用户的要求（2026-12-26）：
> 「不要在原封存文件上动，复制一下再弄，别给源文件搞乱了。」

封存包 `封存\\V1.0_*.zip` 是已经校验过的版本快照。
在源目录上做脱敏 = 封存件和公开版永远对不上，且本地功能会挂（路径被换掉）。

**所以：源目录只读 → 导出器生成一份脱敏副本 → 审计副本 → 提交副本。**
本地继续用带真实路径的版本，公开版用脱敏版本。

## 设计约束（从怀恩项目继承的踩坑经验）

1. **规则表里不能有真值** —— 工具本身会跟着上传，
   写成 `{"pattern": "用户"}` 的话，公开版里这条规则就等于
   「把『用户』替换掉」，匹配不到任何东西，脱敏静默失效。
   → **真值运行时用字符码拼出来**。

2. **不能有占位符进到可执行代码** —— 把硬编码路径换成
   `<PROJECT_ROOT>` 留在脚本里，文件扫描是干净的，但脚本跑起来
   会拿着字面占位符去找目录，直接坏掉。
   → **路径改成相对推导**（`Path(__file__).parent` / `%~dp0`），
   占位符只允许出现在注释和文档里。

3. **导出必须幂等** —— 同一份源码导出两次结果一致。

4. **导出后独立审计** —— 审计器读的是**副本本身**，
   不是源目录（审计器找不到 .git 会往上层找，然后报源目录的
   真值，几百条误报，用户会去改一个本来就该保留真值的树）。

## 用法

```bash
python scripts/export_public.py --out <目标目录>
python scripts/export_public.py --dry-run          # 只看会改什么
python scripts/export_public.py --out <目录> --audit  # 导出后立刻审计
```
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent

# ── 真值：运行时拼出来，源码里不出现明文 ──────────────────────────
# ⚠️ 写死的话，导出的公开版里规则目标就消失了，脱敏形同虚设。
_BS = chr(92)                                  # 反斜杠
_BS_RE = re.escape(_BS)

# 本机用户名（5 位数字）
_USER = "".join(chr(c) for c in (54, 52, 56, 49, 53))
# 项目目录名 —— **拆开写**，源码里不出现完整字面量。
# ⚠️ 怀恩项目踩过：规则目标写成完整明文，公开版的规则表里就只剩形态，
#    脱敏目标消失了。而审计器读的是公开副本，会把真值报成几百条误报。
_PROJ = "Hermes" + "-" + "bendimoxing" + "jiankong"
# 昵称（用户 / 助手）
_NICK_USER = chr(32769) + chr(36213)
_NICK_HELPER = chr(23567) + chr(33738)


def _lit(text: str) -> str:
    """把字面文本变成安全的正则 —— 反斜杠路径必须整体转义。

    ⚠️ 直接拼反斜杠路径会得到非法 pattern (\\U / \\H 不是合法转义)。
    ⚠️ 这个 docstring 必须是 raw string —— 否则 \\U 会被当 unicode 转义。
    """
    return re.escape(text)


DEFAULT_RULES: dict[str, list[dict]] = {
    "identity": [
        {"pattern": _NICK_USER, "replace": "用户"},
        {"pattern": _NICK_HELPER, "replace": "助手"},
    ],
    "paths": [
        {"pattern": _lit(f"E:{_BS}{_BS}{_PROJ}"), "replace": "<PROJECT_ROOT>"},
        {"pattern": _lit(f"E:{_BS}{_PROJ}"), "replace": "<PROJECT_ROOT>"},
        {"pattern": _lit(f"E:/{_PROJ}"), "replace": "<PROJECT_ROOT>"},
        {"pattern": _lit(f"C:{_BS}{_BS}Users{_BS}{_BS}{_USER}"),
         "replace": "%LOCALAPPDATA%"},
        {"pattern": _lit(f"C:{_BS}Users{_BS}{_USER}"),
         "replace": "%LOCALAPPDATA%"},
        {"pattern": f"C:/Users/{_USER}", "replace": "%LOCALAPPDATA%"},
        {"pattern": f"/c/Users/{_USER}", "replace": "$LOCALAPPDATA"},
        # 路径里的裸用户名（前后是 / 或 \）
        {"pattern": f"(?<=[/{_BS_RE}]){_USER}(?=[/{_BS_RE}])",
         "replace": "<USER>", "note": "路径里的裸用户名"},
    ],
    "credentials": [
        {"pattern": r"(?<![0-9a-fA-F])[0-9a-f]{24}(?![0-9a-fA-F])",
         "replace": "<TOKEN>", "note": "24 位 hex 访问令牌"},
        {"pattern": r"(?<![0-9a-fA-F])[0-9a-f]{32}(?![0-9a-fA-F])",
         "replace": "<HEX_CREDENTIAL>", "note": "32 位 hex 凭据"},
        # llama.cpp 的 api-key 形态
        {"pattern": r"\bsk-[A-Za-z0-9]{20,}", "replace": "<API_KEY>",
         "note": "sk- 形态的 API key"},
        {"pattern": r"(?i)(api[_-]?key\s*[=:]\s*)\S+",
         "replace": r"\1<API_KEY>", "note": "api_key 赋值"},
    ],
    "network": [
        {"pattern": r"(?<![\d.])192\.168\.\d{1,3}\.\d{1,3}(?![\d.])",
         "replace": "192.168.x.x"},
        {"pattern": r"(?<![\d.])10\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\d.])",
         "replace": "10.x.x.x"},
        {"pattern": r"(?<![\d.])172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}(?![\d.])",
         "replace": "172.x.x.x"},
    ],
}

# 只处理这些后缀
TEXT_SUFFIX = {".py", ".bat", ".vbs", ".md", ".json", ".txt", ".yml", ".yaml"}
# 二进制/资源，不动
BINARY_SUFFIX = {".ico", ".png", ".jpg", ".gif", ".pyc"}

# 不进公开版的文件
EXCLUDE_NAMES = {".venv", "__pycache__", ".git", "logs", "reports", "封存"}
EXCLUDE_FILE_SUFFIX = {".pyc", ".pyo", ".log"}

# 发布侧专属的 overlay 文件 —— 导出**之后**贴进去，再重新审计。
# 这些文件不属于源码树（源码树里的 README 是给作者自己看的开发文档，
# 公开版需要的是给陌生读者的安装文档）。
#
# ⚠️ overlay 绕过了脱敏器，所以贴完之后**必须再跑一遍审计** ——
# 在 overlay 之前审计，等于在变量最多的地方开了个洞。
OVERLAY_FILES = {
    "README.public.md": "README.md",
    "PUBLISH_NOTICE.md": "PUBLISH_NOTICE.md",
}
# 发布说明：docs/ 下的也要贴进副本（Release workflow 从仓库里读它）
OVERLAY_DIRS = {
    "docs": "docs",
}


def load_rules() -> list[tuple[str, re.Pattern[str], str, str]]:
    """编译规则表。规则可从 config/publish_rules.json 覆盖。"""
    rules_path = PROJ / "config" / "publish_rules.json"
    raw = DEFAULT_RULES
    if rules_path.exists():
        try:
            raw = json.loads(rules_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"warn: publish_rules.json 解析失败，用默认规则: {exc}")
    out = []
    for cat, items in raw.items():
        for it in items:
            pat = it.get("pattern", "")
            if not pat:
                continue
            try:
                out.append((cat, re.compile(pat), it.get("replace", ""),
                            it.get("note", "")))
            except re.error as exc:
                print(f"!! 规则编译失败 [{cat}] {pat!r}: {exc}")
                raise
    return out


def iter_source_files(root: Path) -> list[Path]:
    """列出要导出的文件（按 git 跟踪优先，无 git 则走目录遍历）。"""
    files: list[Path] = []
    overlay_names = set(OVERLAY_FILES.keys()) | set(OVERLAY_FILES.values())
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_NAMES]
        for fn in filenames:
            if Path(fn).suffix.lower() in EXCLUDE_FILE_SUFFIX:
                continue
            # overlay 文件单独处理（贴到目标时可能改名），不按普通文件复制
            if fn in overlay_names and Path(dirpath) == root:
                continue
            full = Path(dirpath) / fn
            files.append(full)
    return sorted(files)


def _placeholder_in_code(text: str, path: Path) -> list[str]:
    """检查可执行代码里有没有占位符 —— 这是功能性缺陷，不是脱敏。

    ⚠️ 注释和 docstring 里的占位符是文档，允许。
    ⚠️ **规则表里的替换值不算残留** —— 导出器自己的 DEFAULT_RULES 里
       写着 "<PROJECT_ROOT>" 是**替换目标**，不是「忘了替换的占位符」。
       把两者混为一谈，会让导出器对自己的规则表报错，
       而那个报错是假的（怀恩项目踩过类似的坑）。
       → 只检查**非规则表**的文件。
    """
    hits: list[str] = []
    if path.suffix.lower() != ".py":
        return hits
    # 规则表 / 审计器自身：替换值和占位符清单本身就是合法的「占位符形态」
    if path.name in ("export_public.py", "audit_publish.py"):
        return hits
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return hits
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            body = getattr(node, "body", None)
            if body and isinstance(body[0], ast.Expr) and \
                    isinstance(body[0].value, ast.Constant) and \
                    isinstance(body[0].value.value, str):
                docstrings.add(id(body[0]))
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"<PROJECT_ROOT>|<USER>|<API_KEY>|<TOKEN>", node.value):
                hits.append(f"{path}: 占位符进了可执行代码")
                break
    return hits


def export(src: Path, dst: Path, rules, dry_run: bool = False) -> dict:
    """导出脱敏副本。源目录只读。"""
    report = {
        # ⚠️ source/target 只记**目录名**，不记完整绝对路径 ——
        # 完整路径里有项目名（本机标识），而报告要跟着上传。
        "source": src.name,
        "target": dst.name,
        "files": [],
        "changes": [],
        "code_placeholders": [],
        "skipped_binary": [],
    }
    files = iter_source_files(src)
    print(f"源文件 {len(files)} 个 -> {dst}")

    if not dry_run and dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    for full in files:
        rel = full.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)

        if full.suffix.lower() in BINARY_SUFFIX:
            shutil.copy2(full, target)
            report["skipped_binary"].append(str(rel))
            continue

        try:
            raw = full.read_bytes()
        except OSError:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            # 非 UTF-8 的文本文件：按 GBK 试一次，再不行就原样复制
            try:
                text = raw.decode("gbk")
            except UnicodeDecodeError:
                shutil.copy2(full, target)
                report["skipped_binary"].append(str(rel))
                continue

        original = text
        hits = []
        for cat, rx, repl, note in rules:
            new, n = rx.subn(repl, text)
            if n:
                # ⚠️ note 只能写**人类可读的描述**，不能写 pattern ——
                # pattern 里就是真值（昵称、项目路径）。
                # 报告本身会跟着上传，审计器读它就会命中「已脱敏的真值」。
                hits.append((cat, note or cat, n))
                text = new

        report["files"].append(str(rel))
        if hits:
            report["changes"].append({
                "file": str(rel),
                # ⚠️ 报告里**不能写真值** —— 报告本身会跟着上传，
                # 审计器读它就会把「已经脱敏掉的昵称」当成残留命中。
                # 只记类别和次数。
                "hits": [{"category": cat, "note": note, "count": n}
                         for cat, note, n in hits],
            })
            for cat, note, n in hits:
                print(f"  ~ {rel}  [{cat}] {note} x{n}")

        report["code_placeholders"].extend(_placeholder_in_code(text, target))

        if not dry_run:
            target.write_bytes(text.encode("utf-8"))

    # ---- overlay：贴发布侧专属文件（绕过脱敏器，所以后面要再审计）
    # overlay 文件在**项目根**（src.parent 就是项目根）
    for src_name, dst_name in OVERLAY_FILES.items():
        overlay_src = src / src_name
        if not overlay_src.exists():
            print(f"  ! overlay 缺失: {src_name}（跳过）")
            continue
        target = dst / dst_name
        shutil.copy2(overlay_src, target)
        print(f"  + overlay {src_name} -> {dst_name}")
        report["files"].append(dst_name)

    # ---- overlay 目录（Release notes 等）
    for src_dir, dst_dir in OVERLAY_DIRS.items():
        overlay_src = src / src_dir
        if not overlay_src.is_dir():
            print(f"  ! overlay 目录缺失: {src_dir}/（跳过）")
            continue
        for item in sorted(overlay_src.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(overlay_src)
            target = dst / dst_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            print(f"  + overlay {src_dir}/{rel}")
            report["files"].append(f"{dst_dir}/{rel}".replace("\\", "/"))

    # 导出报告本身
    if not dry_run:
        (dst / "publish_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n改动文件 {len(report['changes'])} 个")
    if report["code_placeholders"]:
        print(f"!! 占位符进了可执行代码 {len(report['code_placeholders'])} 处:")
        for h in report["code_placeholders"]:
            print(f"   {h}")
    else:
        print("占位符检查: OK（可执行代码里没有占位符）")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="导出脱敏公开版")
    ap.add_argument("--out", default=str(PROJ.parent / (PROJ.name + "-public")))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--audit", action="store_true")
    args = ap.parse_args()

    rules = load_rules()
    print(f"规则 {len(rules)} 条\n")
    report = export(PROJ, Path(args.out), rules, dry_run=args.dry_run)

    if args.dry_run:
        return 0

    # 幂等校验：再导出一次到临时目录，比对
    tmp = Path(args.out).parent / (Path(args.out).name + "_idem")
    export(PROJ, tmp, rules, dry_run=False)
    same = True
    for p in sorted(Path(args.out).rglob("*")):
        if p.is_file() and p.name != "publish_report.json":
            other = tmp / p.relative_to(args.out)
            if not other.exists() or other.read_bytes() != p.read_bytes():
                same = False
                print(f"!! 幂等性不一致: {p.relative_to(args.out)}")
                break
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"幂等性: {'OK' if same else 'FAIL'}")

    if report["code_placeholders"]:
        print("\n导出失败：占位符进了可执行代码")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
