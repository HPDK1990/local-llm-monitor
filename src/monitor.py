"""命令行入口（不启动托盘）。

用法:
  python monitor.py              # 启动托盘 + 主窗口 + 桌面悬浮小窗
  python monitor.py --floating   # 只启动桌面悬浮小窗（无托盘、无大面板）
  python monitor.py --floating --compact  # 同上，但用精简版小窗
  python monitor.py --cli        # 只打印一次采集结果（给脚本/定时任务用）
  python monitor.py --once       # 同上
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "config", "monitors.json")


def cli_once():
    import collector
    cfg = collector.load_config(CFG)
    d = collector.collect(cfg)
    g = d.get("gpu", {})
    print("=== GPU ===")
    if g.get("available"):
        print(f"  {g['name']}  显存 {g['mem_used_mb']:.0f}/{g['mem_total_mb']:.0f} MB"
              f"  利用率 {g['util_pct']:.0f}%  功耗 {g['power_w']:.0f}/{g['power_limit_w']:.0f}W"
              f"  温度 {g['temp_c']:.0f}C  频率 {g['clock_sm_mhz']:.0f}/{g['clock_max_mhz']:.0f}MHz")
        if g.get("throttle_reasons"):
            print("  节流:", ", ".join(g["throttle_reasons"].keys()))
    else:
        print("  不可用")
    print("=== 系统 ===")
    print(" ", json.dumps(d.get("system", {}), ensure_ascii=False))
    print("=== 进程 ===")
    for p in d.get("processes", []):
        print(f"  pid={p['pid']} port={p.get('port')} alias={p.get('alias')} "
              f"ctx={p.get('n_ctx')} ngl={p.get('n_gpu_layers')} "
              f"spec={p.get('spec_type')} kv={p.get('cache_type')} "
              f"effort={p.get('reasoning_effort')} up={p.get('uptime_s')}s")
    print("=== 服务 ===")
    for s in d.get("servers", []):
        print(f"  [{s['name']}] port={s['port']} online={s['online']} err={s['error']}")
        for sl in s.get("slots", []):
            print(f"     slot {sl['id']} processing={sl['processing']} "
                  f"prompt={sl['n_prompt']} ctx={sl['n_ctx']}")
        perf = s.get("perf") or {}
        if perf.get("last"):
            l = perf["last"]
            print(f"     最近: {l['gen_tps']} tok/s  prompt={l['prompt_tokens']} "
                  f"prefill={l['prompt_tps']} tok/s  草稿={l['draft_accept']} 档={l['bucket']}")
        for k, b in (perf.get("buckets") or {}).items():
            print(f"     档 {k}: n={b['n']} {b['min']}-{b['max']} 中位 {b['median']} tok/s "
                  f"预填充中位 {b['prefill_median']}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("--cli", "--once"):
        cli_once()
    elif len(sys.argv) > 1 and sys.argv[1] == "--floating":
        import tray
        tray.main_floating_only()
    else:
        import tray
        tray.main()
