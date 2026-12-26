"""克隆验收 —— 推送**之前**做。

skill 规则 44：公开副本每次发布都重建历史，推送后没法回滚
（`git fetch origin <old-sha>` 返回 "couldn't find remote ref"）。
所以必须在推之前做完整验收：
  1. 全新克隆（模拟读者的环境）
  2. 全新 venv + 装依赖
  3. 剥离 PYTHONPATH（宿主机导出的会把 site-packages 插到前面）
  4. 跑测试 + lint + 内容扫描

用法：
    python scripts/clone_acceptance.py --source <待发布目录>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REQS = ["pystray", "pillow", "psutil", "requests"]


def run(cmd: list[str], cwd: Path, env: dict | None = None,
        timeout: int = 900) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       env=env, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="待发布的 git 仓库目录")
    args = ap.parse_args()

    src = Path(args.source).resolve()
    tmp = Path(tempfile.mkdtemp(prefix="clone_accept_"))
    clone = tmp / "clone"
    results = {}

    try:
        # 1) 全新克隆
        rc, out = run(["git", "clone", str(src), str(clone)], cwd=tmp)
        results["clone"] = rc == 0
        if rc != 0:
            print(f"[FATAL] clone 失败:\n{out[:800]}")
            return 1
        print("[1/6] 全新克隆 OK")

        # 2) 确认克隆里没有 .gitignore 漏掉的东西
        rc, out = run(["git", "ls-files", "-z"], cwd=clone)
        tracked = [x for x in out.split("\0") if x]
        print(f"      追踪文件 {len(tracked)} 个")
        results["tracked_count"] = len(tracked)

        # 3) 全新 venv + 装依赖
        py = sys.executable
        venv = clone / ".venv"
        rc, out = run([py, "-m", "venv", str(venv)], cwd=clone, timeout=300)
        if rc != 0:
            print(f"[FATAL] 建 venv 失败:\n{out[:500]}")
            return 1
        vpy = venv / "Scripts" / "python.exe"
        if not vpy.exists():
            vpy = venv / "bin" / "python"
        print("[2/6] 全新 venv OK")

        rc, out = run([str(vpy), "-m", "pip", "install", "--quiet"] + REQS,
                      cwd=clone, timeout=600)
        if rc != 0:
            print(f"[FATAL] 装依赖失败:\n{out[-800:]}")
            return 1
        print("[3/6] 依赖安装 OK")

        # 4) 剥离 PYTHONPATH
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        # 5) 跑测试（从克隆里跑，不是从源目录）
        rc, out = run([str(vpy), "-u", "src/selftest.py"], cwd=clone,
                      env=env, timeout=900)
        results["selftest"] = rc == 0
        tail = [ln for ln in out.splitlines() if "结果" in ln]
        print(f"[4/6] selftest: {tail[-1] if tail else '无结果行'} (rc={rc})")
        if rc != 0:
            print(out[-1500:])

        # 6) 内容扫描（对克隆本身）
        rc, out = run([str(vpy), "-u", "scripts/audit_publish.py",
                       "--root", str(clone)], cwd=clone, env=env, timeout=300)
        results["audit"] = rc == 0
        print(f"[5/6] 敏感信息审计: {'OK' if rc == 0 else 'FATAL'} (rc={rc})")
        if rc != 0:
            print(out[-1200:])

        # 7) lint（只看致命规则）
        rc, out = run([str(vpy), "-m", "pip", "install", "--quiet", "ruff"],
                      cwd=clone, env=env, timeout=300)
        rc2, out2 = run([str(vpy), "-m", "ruff", "check", ".",
                         "--select=E9,F63,F7,F82"], cwd=clone, env=env,
                        timeout=300)
        results["lint"] = rc2 == 0
        print(f"[6/6] lint (E9,F63,F7,F82): "
              f"{'OK' if rc2 == 0 else 'FAIL'} (rc={rc2})")
        if rc2 != 0:
            print(out2[-800:])

        ok = all(results.get(k) is True
                 for k in ("clone", "selftest", "audit", "lint"))
        print()
        print("=== 验收结果 ===")
        for k, v in results.items():
            print(f"  {k}: {v}")
        print()
        print("克隆验收通过 —— 可以推送" if ok
              else "克隆验收失败 —— 不要推送")
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"（临时目录已清理: {tmp}）")


if __name__ == "__main__":
    sys.exit(main())
