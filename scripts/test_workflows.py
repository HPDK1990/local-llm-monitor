"""本地验证 workflow 文件 —— 推送前跑。

skill 规则 25：workflow 是代码，推坏了每一轮都花钱 + 邮件通知仓库 owner。
断言那些「缺失就静默禁用闸门」的属性。

⚠️ PyYAML 把裸 `on:` 解析成布尔 True（YAML 1.1）——
   读触发器要用 `doc.get("on") or doc.get(True)`，
   只写 `doc.get("on")` 会返回 None，断言全部空过。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

WF_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"

failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"  OK   {msg}")
    else:
        print(f"  FAIL {msg}")
        failures.append(msg)


def main() -> int:
    try:
        import yaml
    except ImportError:
        print("需要 PyYAML: pip install pyyaml")
        return 1

    print("=== 审计闸 workflow ===")
    p = WF_DIR / "audit.yml"
    check(p.exists(), "audit.yml 存在")
    if p.exists():
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        # ⚠️ YAML 1.1: 裸 `on:` -> True
        trig = doc.get("on") or doc.get(True)
        check(trig is not None, "有触发器")
        check("push" in (trig or {}), "push 触发")
        check("pull_request" in (trig or {}), "pull_request 触发")

        job = (doc.get("jobs") or {}).get("audit") or {}
        check(job.get("runs-on") == "windows-latest",
              "runs-on = windows-latest（规则含 Windows 路径形态）")

        steps = job.get("steps") or []
        checkout = [s for s in steps if "checkout" in str(s.get("uses", ""))]
        check(bool(checkout), "有 checkout 步骤")
        if checkout:
            fd = (checkout[0].get("with") or {}).get("fetch-depth")
            check(fd == 0, f"fetch-depth: 0（浅克隆审计历史会全漏）—— 实际 {fd!r}")

        env = job.get("env") or {}
        check(env.get("PYTHONUTF8") == "1", "PYTHONUTF8=1（Windows GBK 会崩）")
        check(env.get("PYTHONIOENCODING") == "utf-8",
              "PYTHONIOENCODING=utf-8")

        runs = " ".join(str(s.get("run", "")) for s in steps)
        check("audit_publish.py" in runs, "跑敏感信息审计")
        check("$LASTEXITCODE" in runs, "用 $LASTEXITCODE 取退出码（pwsh 管道吞退出码）")
        check("::error::" in runs, "用 ::error:: 生成匿名可读的 annotation")

    print("\n=== Release workflow ===")
    p2 = WF_DIR / "release.yml"
    check(p2.exists(), "release.yml 存在")
    if p2.exists():
        doc2 = yaml.safe_load(p2.read_text(encoding="utf-8"))
        trig2 = doc2.get("on") or doc2.get(True)
        check(trig2 is not None, "有触发器")
        # ⚠️ `on: push: tags: [...]` 是**嵌套**结构 ——
        #    查 "tags" in trig 只能看顶层，会漏。
        push_trig = (trig2 or {}).get("push") or {}
        check("tags" in push_trig,
              f"tag 触发 —— 实际 {json.dumps(push_trig, ensure_ascii=False)}")
        check("workflow_dispatch" in (trig2 or {}), "手动补发入口")

        perms = doc2.get("permissions") or {}
        check(perms.get("contents") == "write",
              "permissions.contents = write（创建 Release 需要）")

        job2 = (doc2.get("jobs") or {}).get("release") or {}
        steps2 = job2.get("steps") or []
        runs2 = " ".join(str(s.get("run", "")) for s in steps2)
        check("RELEASE_NOTES" in runs2, "从仓库里读 Release notes")
        check("gh release" in runs2, "用 gh release")
        check("edit" in runs2 and "create" in runs2,
              "已存在则 edit（tag 移动后描述不会停留在上一版）")
        # GH_TOKEN 是在**步骤的 env** 里传的，不是 run 文本里 ——
        # 只 grep run 文本会漏。
        envs = [s.get("env") or {} for s in steps2]
        gh_env = [e for e in envs if "GH_TOKEN" in e]
        check(bool(gh_env), "把 GITHUB_TOKEN 传进 GH_TOKEN")
        if gh_env:
            check("secrets.GITHUB_TOKEN" in str(gh_env[0]["GH_TOKEN"]),
                  f"GH_TOKEN 用 secrets.GITHUB_TOKEN —— 实际 {gh_env[0]['GH_TOKEN']!r}")

    print()
    if failures:
        print(f"FAIL: {len(failures)} 项")
        return 1
    print("workflow 文件检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
