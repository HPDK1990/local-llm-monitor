"""采集层：所有对系统的读取都在这里，GUI 只消费返回的 dict。

设计原则：
- **只读**：绝不 kill / start / restart 任何进程。写操作全部走 actions.py，
  且必须由用户在 GUI 上显式点击才触发。
- 失败即降级：任何单个采集点失败都不影响其他点，返回 None + 错误信息。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


# ---------------------------------------------------------------- 进程扫描

def _run(cmd: list[str], timeout: float = 8.0) -> str:
    """跑一个命令并拿 stdout。失败返回 ''。"""
    try:
        out = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def find_llama_servers() -> list[dict[str, Any]]:
    """找到所有 llama-server 进程，解析出端口 / 模型 / 上下文等关键参数。"""
    found: list[dict[str, Any]] = []
    if psutil is None:
        return found
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            name = (p.info["name"] or "").lower()
            if "llama-server" not in name:
                continue
            cmd = p.info["cmdline"] or []
            joined = " ".join(cmd)
            info: dict[str, Any] = {
                "pid": p.info["pid"],
                "exe": cmd[0] if cmd else "",
                "port": None,
                "model": None,
                "alias": None,
                "n_ctx": None,
                "n_gpu_layers": None,
                "n_parallel": None,
                "spec_type": None,
                "draft_model": None,
                "cache_type": None,
                "reasoning_effort": None,
                "started": p.info["create_time"],
                "uptime_s": None,
                "raw": joined,
            }
            for i, tok in enumerate(cmd):
                nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
                if tok == "--port":
                    try:
                        info["port"] = int(nxt)
                    except ValueError:
                        pass
                elif tok == "-m":
                    info["model"] = nxt
                elif tok in ("-a", "--alias"):
                    info["alias"] = nxt
                elif tok == "-c":
                    try:
                        info["n_ctx"] = int(nxt)
                    except ValueError:
                        pass
                elif tok == "-ngl":
                    try:
                        info["n_gpu_layers"] = int(nxt)
                    except ValueError:
                        pass
                elif tok == "-np":
                    try:
                        info["n_parallel"] = int(nxt)
                    except ValueError:
                        pass
                elif tok == "--spec-type":
                    info["spec_type"] = nxt
                elif tok == "--model-draft":
                    info["draft_model"] = nxt
                elif tok == "--cache-type-k":
                    info["cache_type"] = nxt
                elif tok == "--chat-template-kwargs":
                    m = re.search(r'reasoning_effort"?\s*:\s*"?([a-z]+)', nxt)
                    if m:
                        info["reasoning_effort"] = m.group(1)
            if info["started"]:
                info["uptime_s"] = int(time.time() - info["started"])
            found.append(info)
        except Exception:
            continue
    found.sort(key=lambda d: d.get("port") or 0)
    return found


# ---------------------------------------------------------------- GPU

def gpu_info() -> dict[str, Any]:
    """nvidia-smi 采集。没有就返回 available=False。"""
    q = (
        "name,memory.used,memory.total,utilization.gpu,utilization.memory,"
        "power.draw,power.limit,temperature.gpu,clocks.sm,clocks.max.sm"
    )
    raw = _run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"])
    if not raw.strip():
        return {"available": False}
    rows = []
    for line in raw.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 10:
            continue
        def _f(x, default=0.0):
            try:
                return float(x)
            except ValueError:
                return default
        rows.append({
            "name": parts[0],
            "mem_used_mb": _f(parts[1]),
            "mem_total_mb": _f(parts[2]),
            "util_pct": _f(parts[3]),
            "mem_util_pct": _f(parts[4]),
            "power_w": _f(parts[5]),
            "power_limit_w": _f(parts[6]),
            "temp_c": _f(parts[7]),
            "clock_sm_mhz": _f(parts[8]),
            "clock_max_mhz": _f(parts[9]),
        })
    thr = _run(["nvidia-smi", "-q", "-d", "PERFORMANCE"])
    reasons = {}
    if thr:
        sec = thr.split("Clocks Event Reasons")
        if len(sec) > 1:
            block = sec[1].split("Clocks Event Reasons Counters")[0]
            for line in block.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip()
                    if k and v.strip() == "Active":
                        reasons[k] = "Active"
    g = rows[0] if rows else {}
    g["available"] = True
    g["throttle_reasons"] = reasons
    g["power_capped"] = reasons.get("SW Power Cap") == "Active"
    g["thermal_throttle"] = reasons.get("SW Thermal Slowdown") == "Active" or \
        reasons.get("HW Thermal Slowdown") == "Active"
    return g


# ---------------------------------------------------------------- HTTP

def http_json(url: str, timeout: float = 4.0) -> tuple[Any, str]:
    """GET 一个 JSON 端点。返回 (data, error)。"""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace")), ""
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except Exception as e:
        return None, type(e).__name__


def server_status(url: str) -> dict[str, Any]:
    """探测一个 llama-server 的健康 / slot 状态。"""
    base = url.rstrip("/")
    out: dict[str, Any] = {
        "online": False, "error": "", "model": None, "slots": [],
        "n_ctx": None, "n_predict_total": None,
    }
    health, err = http_json(base + "/health")
    if err:
        out["error"] = err
        return out
    out["online"] = True
    props, perr = http_json(base + "/props")
    if not perr and isinstance(props, dict):
        out["model"] = (props.get("model_path") or "").split("/")[-1] or props.get("model_alias")
        out["default_generation_settings"] = props.get("default_generation_settings")
    slots, serr = http_json(base + "/slots")
    if not serr and isinstance(slots, list):
        out["slots"] = [{
            "id": s.get("id"),
            "processing": s.get("is_processing"),
            "n_prompt": s.get("n_prompt_tokens"),
            # 真实已占用 KV 的 token 数：已处理 + 命中缓存。
            # 只看 n_prompt_tokens 会不准——请求刚进来、prompt 还没灌进
            # KV 时它可能还是上一轮的值或 0（实测 n_prompt_tokens_processed=0
            # 而 n_prompt_tokens=1591），算出来的占用率会是 0%。
            "n_prompt_processed": s.get("n_prompt_tokens_processed"),
            "n_prompt_cache": s.get("n_prompt_tokens_cache"),
            "n_ctx": s.get("n_ctx"),
            "id_task": s.get("id_task"),
        } for s in slots]
        if out["slots"]:
            out["n_ctx"] = out["slots"][0].get("n_ctx")
    return out


# ---------------------------------------------------------------- 日志解析

_TIME_RE = re.compile(r"task\s+(\d+)")
_EVAL_RE = re.compile(r"eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens")
_PREFILL_RE = re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens")
_ACCEPT_RE = re.compile(r"draft acceptance\s*=\s*([\d.]+)\s*\(\s*(\d+)\s*accepted\s*/\s*(\d+)\s*generated")
_NGEN_RE = re.compile(r"n_gen\s*=\s*(\d+)")
_TPS_RE = re.compile(r"tg\s*=\s*([\d.]+)\s*t/s")
# 日志行首时间戳：MIN.SEC.MS.US  (例: 2459.12.680.714)
_TS_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)\.(\d+)")


def parse_log_ts(line: str) -> float | None:
    """把日志行首的 `MIN.SEC.MS.US` 时间戳解析成秒。

    llama.cpp 的时间戳是「进程启动后经过的秒数」，不是墙钟时间。
    同一进程内做差值 = 真实时间差，可用于算滑动窗口。
    """
    m = _TS_RE.match(line.strip())
    if not m:
        return None
    a, b, c, d = (int(x) for x in m.groups())
    return a * 60 + b + c / 1000 + d / 1_000_000


_TAIL_RE = re.compile(r"tail\s*=\s*(\d+)")


@dataclass
class ProgressPoint:
    """日志里的一个生成进度点（`n_gen = X, tg = Y t/s` 行）。

    用来算**滑动窗口速度** —— 比"任务平均速度"实时得多。
    """
    ts: float          # 日志时间戳（进程启动后秒数）
    task: int
    n_gen: int
    tg: float          # llama.cpp 自报的瞬时速度


@dataclass
class PerfSample:
    """一次推理任务的性能采样。"""
    task: int = 0
    gen_tokens: int = 0
    gen_tps: float = 0.0
    gen_ms: float = 0.0
    prompt_tokens: int = 0
    prompt_tps: float = 0.0
    prompt_ms: float = 0.0
    draft_accept: float | None = None
    draft_accepted: int = 0
    draft_generated: int = 0
    timestamp: float = field(default_factory=time.time)

    @property
    def bucket(self) -> str:
        """按 prompt 长度分档。不同档位不可直接比。"""
        n = self.prompt_tokens
        if n < 2000:
            return "short"
        if n < 20000:
            return "mid"
        if n < 100000:
            return "long"
        return "xl"


def resolve_log_path(srv: dict[str, Any]) -> str:
    """解析一个服务实例的 llama-server 日志路径。

    配置里可以直接写死 `log`，也可以给 `log_glob`（相对某个目录的通配）
    让程序自己找 —— **不同机器的模型目录不一样，写死路径没法给别人用**。

    优先级：
      1. `log` 绝对路径且存在 → 用它
      2. `log_glob` → 在 `log_dirs` 里 glob
      3. 环境变量 LLM_SERVER_LOG → 用它
      4. 都没有 → 空字符串（采集层会安静地跳过日志解析）
    """
    direct = str(srv.get("log") or "").strip()
    if direct and os.path.isfile(direct):
        return direct

    glob_pat = str(srv.get("log_glob") or "").strip()
    if glob_pat:
        for base in _log_dirs(srv):
            try:
                hits = sorted(Path(base).glob(glob_pat))
            except Exception:
                continue
            if hits:
                return str(hits[0])

    env = os.environ.get("LLM_SERVER_LOG", "").strip()
    if env and os.path.isfile(env):
        return env
    return ""


def _log_dirs(srv: dict[str, Any]) -> list[str]:
    """日志搜索目录：配置里的 log_dirs + 常见模型目录。"""
    out: list[str] = []
    for d in srv.get("log_dirs") or []:
        out.append(str(d))
    env = os.environ.get("LLM_MODEL_DIR", "").strip()
    if env:
        out.append(env)
    for root in ("E:/models", "D:/models", str(Path.home() / "models")):
        p = Path(root)
        if p.exists():
            try:
                out.extend(str(x) for x in p.iterdir() if x.is_dir())
            except Exception:
                pass
    return out


def parse_log_tail(path: str, tail_bytes: int = 262144) -> list[PerfSample]:
    """从 llama-server 日志尾部解析最近 N 个任务的性能。

    日志行以 \r 结尾（llama.cpp 进度条），所以要先把 \r 换成 \n。
    """
    if not path or not os.path.exists(path):
        return []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
                f.readline()  # 丢掉被截断的半行
            raw = f.read()
    except Exception:
        return []

    text = raw.decode("utf-8", "replace").replace("\r", "\n")
    samples: list[PerfSample] = []
    cur: PerfSample | None = None
    cur_task: int | None = None

    def flush(s: PerfSample | None):
        if s is not None and s.gen_tokens > 0:
            samples.append(s)

    for line in text.splitlines():
        if "print_timing" not in line and "slot " not in line:
            continue
        mt = _TIME_RE.search(line)
        task = int(mt.group(1)) if mt else cur_task
        if task is not None and task != cur_task:
            # 换任务 = 上一个任务收尾。必须在换任务时 flush，
            # 因为 draft acceptance 行出现在 total time 之后。
            flush(cur)
            cur_task = task
            cur = PerfSample(task=task)
        if cur is None:
            if task is None:
                continue
            cur = PerfSample(task=task)
            cur_task = task
        # 注意顺序：prefill 行本身含 "eval time" 子串，必须先匹配 prefill。
        m = _PREFILL_RE.search(line)
        if m:
            cur.prompt_ms = float(m.group(1))
            cur.prompt_tokens = int(m.group(2))
            cur.prompt_tps = cur.prompt_tokens / (cur.prompt_ms / 1000) if cur.prompt_ms else 0.0
            continue
        m = _EVAL_RE.search(line)
        if m:
            cur.gen_ms = float(m.group(1))
            cur.gen_tokens = int(m.group(2))
            cur.gen_tps = cur.gen_tokens / (cur.gen_ms / 1000) if cur.gen_ms else 0.0
            continue
        m = _ACCEPT_RE.search(line)
        if m:
            cur.draft_accept = float(m.group(1))
            cur.draft_accepted = int(m.group(2))
            cur.draft_generated = int(m.group(3))
            continue
        m = _NGEN_RE.search(line)
        if m:
            cur.gen_tokens = cur.gen_tokens or int(m.group(1))
            continue
        m = _TPS_RE.search(line)
        if m:
            cur.gen_tps = cur.gen_tps or float(m.group(1))
            continue
    flush(cur)
    return samples[-200:]


def parse_progress_points(path: str, tail_bytes: int = 262144
                          ) -> list[ProgressPoint]:
    """从日志尾部解析生成进度点（`n_gen = X, tg = Y t/s` 行）。

    这些行每 3 秒一条，是算**滑动窗口速度**的基础。
    """
    if not path or not os.path.exists(path):
        return []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
                f.readline()
            raw = f.read()
    except Exception:
        return []

    text = raw.decode("utf-8", "replace").replace("\r", "\n")
    pts: list[ProgressPoint] = []
    for line in text.splitlines():
        if "n_gen" not in line or "t/s" not in line:
            continue
        ts = parse_log_ts(line)
        if ts is None:
            continue
        mt = _TIME_RE.search(line)
        mn = _NGEN_RE.search(line)
        mg = _TPS_RE.search(line)
        if not (mt and mn):
            continue
        try:
            pts.append(ProgressPoint(
                ts=ts,
                task=int(mt.group(1)),
                n_gen=int(mn.group(1)),
                tg=float(mg.group(1)) if mg else 0.0,
            ))
        except ValueError:
            continue
    return pts


def window_tps(points: list[ProgressPoint], window_s: float = 10.0,
               now_ts: float | None = None) -> tuple[float, float]:
    """算最近 `window_s` 秒的平均生成速度。

    返回 `(tok_s, age_s)`：
    - `tok_s` —— 窗口内平均速度；**窗口里没数据时是 0.0**
    - `age_s` —— 最后一个进度点距今多少秒

    **关键设计**：窗口是相对「**现在**」而不是相对「最后一个进度点」。
    任务跑完之后进度点不再更新 → 窗口里没有任何新样本 → 速度归 0。
    这正是用户要的："空闲了就是 0，不要还显示上次任务的 68.5 tok/s"。

    `now_ts` 是「现在」对应的**进程内时间戳**。llama.cpp 的日志时间戳是
    「进程启动后经过的秒数」，所以要先用日志文件 mtime 把墙钟锚定过来：
    `now_ts = 最后一行日志的ts + (当前墙钟 - 日志mtime)`。

    算法：窗口内最早的那个点作基准，算 Δtoken / Δtime。
    """
    if not points:
        return 0.0, 0.0

    last = points[-1]
    if now_ts is None:
        now_ts = last.ts          # 没有锚点 → 退化成"以最后一点为准"

    age = max(0.0, now_ts - last.ts)
    # 最后一个进度点已经超出窗口 → 窗口里没有任何活跃样本 → 空闲
    if age > window_s:
        return 0.0, round(age, 1)

    # 只考虑同一个任务（换任务 = 上一个结束了）
    same = [p for p in points if p.task == last.task]
    if len(same) < 2:
        return 0.0, round(age, 1)

    t_win = now_ts - window_s
    in_win = [p for p in same if p.ts >= t_win]
    if len(in_win) < 2:
        # 窗口里只剩一个点 → 用它的自报速度（tg）近似
        return round(same[-1].tg, 1), round(age, 1)

    base = in_win[0]
    d_tok = same[-1].n_gen - base.n_gen
    d_t = same[-1].ts - base.ts
    if d_t <= 0:
        return 0.0, round(age, 1)
    return round(d_tok / d_t, 1), round(age, 1)


def summarize(samples: list[PerfSample]) -> dict[str, Any]:
    """按档位汇总，给出可对比的速度区间。"""
    out: dict[str, Any] = {"buckets": {}, "last": None, "live": None, "n": len(samples)}
    if not samples:
        return out
    done = [s for s in samples if s.gen_tps > 0]
    if done:
        last = done[-1]
        out["last"] = {
            "task": last.task, "gen_tps": round(last.gen_tps, 1),
            "prompt_tokens": last.prompt_tokens, "prompt_tps": round(last.prompt_tps, 1),
            "draft_accept": last.draft_accept, "bucket": last.bucket,
            "timestamp": last.timestamp,
        }
    # 正在跑的任务（还没收尾，没有 eval time）——用 n_gen 里的进度做参考
    tail = samples[-1]
    if tail.task != (out["last"] or {}).get("task"):
        out["live"] = {
            "task": tail.task, "gen_tokens": tail.gen_tokens,
            "gen_tps": round(tail.gen_tps, 1),
            "prompt_tokens": tail.prompt_tokens,
            "draft_accept": tail.draft_accept, "bucket": tail.bucket,
        }
    for b in ("short", "mid", "long", "xl"):
        vals = sorted(s.gen_tps for s in samples if s.bucket == b and s.gen_tps > 0)
        if not vals:
            continue
        pf = sorted(s.prompt_tps for s in samples if s.bucket == b and s.prompt_tps > 0)
        out["buckets"][b] = {
            "n": len(vals),
            "min": round(vals[0], 1),
            "median": round(vals[len(vals) // 2], 1),
            "max": round(vals[-1], 1),
            "prefill_median": round(pf[len(pf) // 2], 1) if pf else None,
        }
    acc = [s.draft_accept for s in samples if s.draft_accept is not None]
    if acc:
        out["draft_accept_median"] = round(sorted(acc)[len(acc) // 2], 4)
    return out


# ---------------------------------------------------------------- 系统

def system_info() -> dict[str, Any]:
    out: dict[str, Any] = {}
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            out["ram_used_gb"] = round((vm.total - vm.available) / 1024**3, 1)
            out["ram_total_gb"] = round(vm.total / 1024**3, 1)
            out["ram_pct"] = vm.percent
            out["cpu_pct"] = psutil.cpu_percent(interval=0.2)
        except Exception:
            pass
    try:
        raw = _run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader"])
        out["gpu_procs"] = [l.strip() for l in raw.strip().splitlines() if l.strip()]
    except Exception:
        pass
    return out


def load_config(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def collect(cfg: dict[str, Any]) -> dict[str, Any]:
    """一次完整采集。所有异常都吞掉并降级，绝不抛出。"""
    result: dict[str, Any] = {
        "ts": time.time(),
        "gpu": gpu_info(),
        "system": system_info(),
        "processes": find_llama_servers(),
        "servers": [],
        "perf": {},
    }
    window_s = float(cfg.get("speed_window_seconds", 10.0) or 10.0)
    for s in cfg.get("servers", []):
        if not s.get("enabled", True):
            continue
        url = s.get("url") or f"http://127.0.0.1:{s.get('port')}"
        st = server_status(url)
        st["name"] = s.get("name")
        st["port"] = s.get("port")
        st["url"] = url
        log = resolve_log_path(s)
        samples = parse_log_tail(log, cfg.get("log_tail_bytes", 262144))
        st["perf"] = summarize(samples)

        # ---- 滑动窗口速度（用户要的"10 秒平均"）
        pts = parse_progress_points(log, cfg.get("log_tail_bytes", 262144))

        # 空闲判定以**服务器的 slot 状态**为准 —— 这是权威信号。
        # 日志里的进度点停止更新 ≠ 立刻空闲（可能有 1~2 秒延迟），
        # 但 slot.is_processing = false 就是真的没在跑。
        slots = st.get("slots") or []
        busy = any(sl.get("processing") for sl in slots)

        # 把「现在」换算成 llama-server 的**进程内时间戳**。
        # llama.cpp 的日志时间戳是「进程启动后经过的秒数」，不是墙钟。
        # 锚定方法：最后一行日志的 ts ≈ 日志 mtime 的那一刻，
        #           所以 now_ts = last_ts + (当前墙钟 - mtime)。
        now_ts = None
        age = None
        try:
            if pts and os.path.exists(log):
                mtime = os.path.getmtime(log)
                last_ts = parse_log_ts(_last_log_line(log))
                if last_ts is not None:
                    now_ts = last_ts + max(0.0, time.time() - mtime)
                    age = max(0.0, now_ts - pts[-1].ts)
        except Exception:
            now_ts = None

        w_tps, w_age = window_tps(pts, window_s, now_ts)

        st["live_tps"] = round(w_tps, 1)
        st["live_window_s"] = window_s
        st["busy"] = busy
        st["idle_age_s"] = round(w_age, 1) if w_age else (round(age, 1) if age else None)

        st["samples"] = [{
            "task": x.task, "gen_tps": round(x.gen_tps, 1),
            "prompt_tokens": x.prompt_tokens, "prompt_tps": round(x.prompt_tps, 1),
            "draft_accept": x.draft_accept, "bucket": x.bucket,
        } for x in samples[-30:]]
        result["servers"].append(st)
        if st.get("online"):
            result["perf"][s.get("name") or str(s.get("port"))] = st["perf"]
    return result


def _last_log_line(path: str) -> str:
    """取日志最后一行（用来解析时间戳）。失败返回空串。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > 8192:
                f.seek(size - 8192)
                f.readline()
            raw = f.read()
        lines = raw.decode("utf-8", "replace").replace("\r", "\n").splitlines()
        for ln in reversed(lines):
            if ln.strip():
                return ln
    except Exception:
        pass
    return ""
