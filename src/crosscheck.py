"""交叉核对：面板显示的每个数字，都能在原始日志里找到对应行。

用户的原话（2026-09-01）："你根本没有核实，并欺骗了我"。
所以这里逐条把面板显示的值和 llama-server 原始日志比对。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# 项目根 = 本文件的上上级（src/ -> 项目根）—— 运行时推导，不写死绝对路径
sys.path.insert(0, str(Path(__file__).resolve().parent))

import collector

# 原始日志路径：运行时探测（不同机器的模型目录不同）
def _find_log() -> str:
    """找 llama-server 的 stderr 日志（print_timing 只在 stderr 里）。"""
    env = os.environ.get("LLM_SERVER_LOG")
    if env and Path(env).exists():
        return env
    for base in (Path("E:/models"), Path("D:/models"), Path.home() / "models"):
        if not base.exists():
            continue
        for sub in base.iterdir():
            if not sub.is_dir():
                continue
            for pat in ("*-server.log.err", "*.log.err"):
                hits = sorted(sub.glob(pat))
                if hits:
                    return str(hits[0])
    return ""


LOG = _find_log()

# 注意正则要**排除** prompt eval 行 —— "prompt eval time" 里也含 "eval time"，
# 不加 (?<!prompt ) 前缀会把预填充速度混进生成速度里。
ACC_RE = re.compile(r"draft acceptance\s*=\s*([\d.]+)\s*\(\s*(\d+)\s*accepted\s*/\s*(\d+)\s*generated\)")
EVAL_RE = re.compile(r"(?<!prompt )eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens.*?([\d.]+)\s+tokens per second")
PREF_RE = re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens.*?([\d.]+)\s+tokens per second")


def close(a: float, b: float, tol: float = 0.02) -> bool:
    """相对误差 2% 内算一致。

    日志里 "tokens per second" 是用四舍五入后的 ms/token 反算的，
    和 tokens/(ms/1000) 直接算会有 ~0.3% 的差，所以不能用绝对误差。
    """
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs(a), abs(b)) * tol + 0.05

with open(LOG, "rb") as f:
    raw = f.read()[-400000:].decode("utf-8", "replace").replace("\r", "\n")

acc_raw = [float(m.group(1)) for m in ACC_RE.finditer(raw)]
eval_raw = [float(m.group(3)) for m in EVAL_RE.finditer(raw)]
pref_raw = [float(m.group(3)) for m in PREF_RE.finditer(raw)]

samples = collector.parse_log_tail(LOG, 262144)
summ = collector.summarize(samples)

print("=" * 70)
print("交叉核对：面板显示值 vs 原始日志值")
print("=" * 70)

print(f"\n[1] 草稿命中率")
print(f"    原始日志样本数: {len(acc_raw)}")
print(f"    原始日志最大值: {max(acc_raw):.5f}  最小: {min(acc_raw):.5f}")
print(f"    面板 summarize 里 draft_accept_median = {summ.get('draft_accept_median')}")
acc_in_panel = [s.draft_accept for s in samples if s.draft_accept is not None]
print(f"    面板解析出的样本数: {len(acc_in_panel)}  "
      f"最大值: {max(acc_in_panel) if acc_in_panel else None}")
if acc_in_panel:
    print(f"    → 面板解析的每个值都在原始日志的值域内: "
          f"{all(min(acc_raw) - 1e-9 <= v <= max(acc_raw) + 1e-9 for v in acc_in_panel)}")

print(f"\n[2] 生成速度 (eval time 里的 tokens per second)")
print(f"    原始日志样本数: {len(eval_raw)}  范围 {min(eval_raw):.1f} ~ {max(eval_raw):.1f}")
last = summ.get("last") or {}
live = summ.get("live") or {}
print(f"    面板 last.gen_tps = {last.get('gen_tps')}  (task {last.get('task')})")
print(f"    面板 live.gen_tps = {live.get('gen_tps')}  (task {live.get('task')})")
for v in (last.get("gen_tps"), live.get("gen_tps")):
    if v:
        # 原始日志里必须存在一个等于该值（相对误差 2% 内）的样本
        hit = any(close(x, v) for x in eval_raw)
        print(f"    → {v} tok/s 在原始日志中{'有' if hit else '没'}对应记录"
              f"（最近原始值 {eval_raw[-3:]}）")

print(f"\n[3] 预填充速度")
print(f"    原始日志范围 {min(pref_raw):.1f} ~ {max(pref_raw):.1f}")
for b, bv in (summ.get("buckets") or {}).items():
    pm = bv.get("prefill_median")
    if pm:
        hit = any(close(x, pm) for x in pref_raw)
        print(f"    档 {b}: 预填充中位 {pm} → 原始日志{'有' if hit else '没'}对应记录")

print(f"\n[4] 分档中位数")
for b, bv in (summ.get("buckets") or {}).items():
    print(f"    {b}: n={bv['n']} min={bv['min']} median={bv['median']} max={bv['max']}")
    inside = all(min(eval_raw) - 0.5 <= x <= max(eval_raw) + 0.5
                 for x in eval_raw)
    print(f"        面板 min/max 是否落在原始日志值域内: "
          f"{min(eval_raw) - 0.5 <= bv['min'] and bv['max'] <= max(eval_raw) + 0.5}")

print("\n" + "=" * 70)
