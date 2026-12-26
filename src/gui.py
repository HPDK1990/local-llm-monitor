"""Tkinter 主窗口 —— 实时监控面板。

分区：
  顶部：GPU 大条（显存 / 利用率 / 功耗 / 温度 / 频率）+ 状态灯
  中部：每个 server 一张卡（在线状态 / 槽位 / 速度分档 / 最近任务）
  底部：进程表 + 操作按钮（切模型 / 导出诊断 / 打开日志目录）
"""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

import collector
import actions

BG = "#12161e"
BG2 = "#1a2029"
FG = "#e6edf3"
MUTED = "#8b98a5"
GREEN = "#22c55e"
YELLOW = "#eab308"
RED = "#ef4444"
BLUE = "#3b82f6"
CYAN = "#06b6d4"


def fmt_tps(v: Any) -> str:
    try:
        return f"{float(v):.1f}"
    except (TypeError, ValueError):
        return "-"


def fmt_size(mb: float) -> str:
    return f"{mb / 1024:.1f} GB"


def fmt_dur(sec: Any) -> str:
    try:
        s = int(sec)
    except (TypeError, ValueError):
        return "-"
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


class MonitorApp:
    def __init__(self, root: tk.Tk, cfg_path: str):
        self.root = root
        self.cfg_path = cfg_path
        self.cfg = collector.load_config(cfg_path)
        self.data: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # 记录 after 定时器 id —— 退出时必须 cancel，
        # 否则 root.destroy() 之后 Tk 还会去执行已注册的 after 脚本，
        # 报 "invalid command name ..._tick" + "Tcl_AsyncDelete"
        self._after_id: str | None = None

        root.title("本地模型监控 · Hermes")
        root.configure(bg=BG)
        root.geometry("980x700")
        root.minsize(860, 560)
        # 主面板**不占任务栏**。用户的原话："还有不要在任务栏长期显示占用程序，
        # 让程序和后台可以进行隐藏。" —— 面板是从悬浮小窗双击打开的，
        # 不该在任务栏留一个常驻条目。
        try:
            root.attributes("-toolwindow", True)
        except Exception:
            pass

        self._build()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        self._tick()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------- 构建 UI
    def _build(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=BG2)
        style.configure("TLabel", background=BG, foreground=FG,
                        font=("Microsoft YaHei UI", 9))
        style.configure("Card.TLabel", background=BG2, foreground=FG,
                        font=("Microsoft YaHei UI", 9))
        style.configure("Muted.Card.TLabel", background=BG2, foreground=MUTED,
                        font=("Microsoft YaHei UI", 8))
        style.configure("Head.TLabel", background=BG, foreground=FG,
                        font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("TButton", font=("Microsoft YaHei UI", 9))

        root = self.root

        # ---- 顶栏
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(top, text="本地模型实时监控", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        self.lbl_status = tk.Label(top, text="● 采集中", bg=BG, fg=GREEN,
                                   font=("Microsoft YaHei UI", 9))
        self.lbl_status.pack(side="left", padx=12)
        self.lbl_clock = tk.Label(top, text="", bg=BG, fg=MUTED,
                                  font=("Microsoft YaHei UI", 9))
        self.lbl_clock.pack(side="right")

        # ---- GPU 区
        gpu_frame = tk.LabelFrame(root, text="  GPU  ", bg=BG, fg=BLUE,
                                  font=("Microsoft YaHei UI", 10, "bold"),
                                  bd=1, relief="flat")
        gpu_frame.pack(fill="x", padx=12, pady=6)
        self.gpu_vars = {}
        names = ["显卡", "显存", "利用率", "功耗", "温度", "核心频率", "状态"]
        for i, n in enumerate(names):
            c = tk.Frame(gpu_frame, bg=BG)
            c.grid(row=0, column=i, sticky="ew", padx=6, pady=8)
            tk.Label(c, text=n, bg=BG, fg=MUTED,
                     font=("Microsoft YaHei UI", 8)).pack()
            v = tk.Label(c, text="-", bg=BG, fg=FG,
                         font=("Microsoft YaHei UI", 11, "bold"))
            v.pack()
            self.gpu_vars[n] = v
        for i in range(len(names)):
            gpu_frame.grid_columnconfigure(i, weight=1)

        # ---- server 卡片容器
        self.cards_frame = tk.Frame(root, bg=BG)
        self.cards_frame.pack(fill="both", expand=True, padx=12, pady=4)

        # ---- 进程表
        proc_frame = tk.LabelFrame(root, text="  llama-server 进程  ", bg=BG,
                                   fg=CYAN, font=("Microsoft YaHei UI", 10, "bold"),
                                   bd=1, relief="flat")
        proc_frame.pack(fill="x", padx=12, pady=4)
        cols = ("PID", "端口", "别名", "上下文", "GPU层", "槽", "投机", "KV", "effort", "运行")
        self.proc_tree = ttk.Treeview(proc_frame, columns=cols, show="headings", height=4)
        widths = [55, 50, 130, 70, 55, 45, 95, 50, 55, 60]
        for c, w in zip(cols, widths):
            self.proc_tree.heading(c, text=c)
            self.proc_tree.column(c, width=w, anchor="w")
        self.proc_tree.pack(fill="x", padx=6, pady=6)
        for i, tag in enumerate(("ok", "warn", "bad")):
            self.proc_tree.tag_configure(tag, foreground=(GREEN, YELLOW, RED)[i])

        # ---- 操作栏
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=12, pady=(4, 10))
        btns = [
            ("切换到 Muse", lambda: self._act("muse")),
            ("切换到 Qwen", lambda: self._act("qwen")),
            ("停止本地模型", lambda: self._act("stop")),
            ("导出诊断快照", self._export),
            ("打开日志目录", self._open_logs),
            ("打开配置", self._open_cfg),
        ]
        for text, cb in btns:
            b = tk.Button(bar, text=text, command=cb, bg="#22303f", fg=FG,
                          activebackground="#2d4055", activeforeground=FG,
                          relief="flat", bd=0, padx=12, pady=6,
                          font=("Microsoft YaHei UI", 9),
                          cursor="hand2")
            b.pack(side="left", padx=3)
        self.lbl_toast = tk.Label(bar, text="", bg=BG, fg=MUTED,
                                  font=("Microsoft YaHei UI", 8))
        self.lbl_toast.pack(side="right", padx=8)

    # ---------------------------------------------------------- 后台采集
    def _worker(self):
        while not self._stop.is_set():
            try:
                d = collector.collect(self.cfg)
                with self._lock:
                    self.data = d
            except Exception as e:
                print("collect failed:", e)
            self._stop.wait(self.cfg.get("refresh_seconds", 2.0))

    # ---------------------------------------------------------- 刷新 UI
    def _tick(self):
        if self._stop.is_set():
            return
        try:
            with self._lock:
                d = self.data
            self._render(d)
        except tk.TclError as e:
            # 只有"窗口已被销毁"才停循环。其它 TclError（比如某个控件
            # 参数不对）只记日志，不能把整个刷新循环掐断 —— 掐断了面板
            # 就变成"卡死不动"，看起来像闪退。
            if "application has been destroyed" in str(e) or \
                    "has been destroyed" in str(e):
                return
            print("render tclerror:", e)
        except Exception as e:
            print("render failed:", e)
        try:
            self._after_id = self.root.after(1000, self._tick)
        except tk.TclError:
            return

    def stop(self):
        """停掉刷新循环并取消待执行的 after 定时器。

        必须在 root.destroy() 之前调用，否则 Tk 会去执行已经
        注册但还没跑的 after 脚本，报
        `invalid command name "..._tick"` + `Tcl_AsyncDelete: async
        handler deleted by the wrong thread`。
        """
        self._stop.set()
        if self._after_id:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _render(self, d: dict[str, Any]):
        if not d:
            return
        self.lbl_clock.config(text="更新于 " + time.strftime("%H:%M:%S"))
        self.lbl_status.config(text="● 在线", fg=GREEN)

        g = d.get("gpu", {})
        if g.get("available"):
            used, total = g["mem_used_mb"], g["mem_total_mb"]
            self.gpu_vars["显卡"].config(text=(g.get("name") or "").replace("NVIDIA ", ""))
            self.gpu_vars["显存"].config(
                text=f"{fmt_size(used)} / {fmt_size(total)}",
                fg=RED if used / max(total, 1) > 0.92 else FG)
            self.gpu_vars["利用率"].config(text=f"{g['util_pct']:.0f} %")
            self.gpu_vars["功耗"].config(
                text=f"{g['power_w']:.0f} / {g['power_limit_w']:.0f} W",
                fg=YELLOW if g.get("power_capped") else FG)
            self.gpu_vars["温度"].config(
                text=f"{g['temp_c']:.0f} °C",
                fg=RED if g["temp_c"] >= 88 else FG)
            self.gpu_vars["核心频率"].config(
                text=f"{g['clock_sm_mhz']:.0f} / {g['clock_max_mhz']:.0f} MHz")
            flags = []
            if g.get("power_capped"):
                flags.append("功耗墙")
            if g.get("thermal_throttle"):
                flags.append("温度降频")
            self.gpu_vars["状态"].config(
                text=" + ".join(flags) if flags else "正常",
                fg=YELLOW if flags else GREEN)
        else:
            self.gpu_vars["状态"].config(text="无 GPU", fg=RED)

        self._render_servers(d.get("servers", []))
        self._render_procs(d.get("processes", []))

    def _render_servers(self, servers: list[dict[str, Any]]):
        # 每次刷新都重建卡片会闪烁 + 慢。改成按 key 复用卡片，只更新内容。
        #
        # 注意：**不能**把服务名直接当 Tk 控件名 —— "Muse Glimmer 1.5" 里
        # 的 "." 会被 Tk 当成控件路径分隔符，报 "bad window path name"。
        # 所以用显式的 dict 做 key→card 映射。
        if not hasattr(self, "_card_map"):
            self._card_map: dict[str, tk.Frame] = {}
        cards = self._card_map
        want = [s.get("name") or str(s.get("port")) for s in servers]

        for key in list(cards.keys()):
            if key not in want:
                try:
                    cards.pop(key).destroy()
                except tk.TclError:
                    cards.pop(key, None)

        for s in servers:
            key = s.get("name") or str(s.get("port"))
            card = cards.get(key)
            if card is None:
                card = tk.Frame(self.cards_frame, bg=BG2, bd=0,
                                highlightthickness=1, highlightbackground="#2a3441")
                card.pack(fill="x", pady=4)
                cards[key] = card
                self._build_card_shell(card)
            self._fill_card(card, s)

    def _build_card_shell(self, card: tk.Frame):
        """建一次卡片骨架（标题行 + 指标行 + 分档行），之后只填内容。"""
        head = tk.Frame(card, bg=BG2)
        head.pack(fill="x", padx=10, pady=(8, 2))
        card._head_lbl = tk.Label(head, text="", bg=BG2, fg=FG, anchor="w",
                                  font=("Microsoft YaHei UI", 10, "bold"))
        card._head_lbl.pack(fill="x")

        row = tk.Frame(card, bg=BG2)
        row.pack(fill="x", padx=10, pady=(0, 8))
        card._row = row
        card._cells = {}
        cols = ("当前/最近速度", "prompt", "预填充", "草稿命中", "档位", "样本数")
        for i, c in enumerate(cols):
            cell = tk.Frame(row, bg=BG2)
            cell.grid(row=0, column=i, sticky="ew", padx=4)
            tk.Label(cell, text=c, bg=BG2, fg=MUTED,
                     font=("Microsoft YaHei UI", 8)).pack()
            v = tk.Label(cell, text="-", bg=BG2, fg=FG,
                         font=("Microsoft YaHei UI", 9, "bold"))
            v.pack()
            card._cells[c] = v
            row.grid_columnconfigure(i, weight=1)

        card._bucket_lbl = tk.Label(card, text="", bg=BG2, fg=MUTED,
                                    font=("Microsoft YaHei UI", 8), anchor="w")
        card._bucket_lbl.pack(fill="x", padx=10, pady=(0, 6))

    def _fill_card(self, card: tk.Frame, s: dict[str, Any]):
        online = s.get("online")
        if not online:
            head_text = f"○ {s.get('name') or '?'}   port {s.get('port')}   " \
                        f"[离线] {s.get('error') or ''}"
            head_fg = RED
        else:
            slot = (s.get("slots") or [{}])[0]
            state_txt = "生成中" if slot.get("processing") else "空闲"
            extra = ""
            if slot.get("processing"):
                np_ = slot.get("n_prompt") or 0
                nctx = slot.get("n_ctx") or 1
                extra = (f" · prompt {np_:,} / {nctx:,} "
                         f"({np_ / nctx * 100:.0f}%)")
            head_text = (f"● {s.get('name') or '?'}   port {s.get('port')}"
                         f"   {state_txt}{extra}")
            head_fg = GREEN
        card._head_lbl.config(text=head_text, fg=head_fg)

        perf = s.get("perf") or {}
        last = perf.get("last")
        live = perf.get("live")
        buckets = perf.get("buckets") or {}
        cells = card._cells

        fg = FG
        # 速度显示用**滑动窗口**（10 秒平均），空闲归 0。
        # 用户的原话："要显示10秒平均token，如果空闲，没有token，那就是0，
        # 不要现在这种固定显示，空闲了还有68.5的tok/s"
        busy = bool(s.get("busy"))
        live_tps = s.get("live_tps")
        win = s.get("live_window_s") or 10.0
        if "当前/最近速度" in cells:
            if busy and live_tps:
                v = f"{fmt_tps(live_tps)} tok/s ({int(win)}秒均)"
                fg = GREEN if live_tps >= 80 else (
                    YELLOW if live_tps >= 45 else RED)
            elif busy:
                # 在跑但还没算出速度（刚开始的 3 秒内）
                v = "计算中"
                fg = MUTED
            else:
                # 空闲 → 0
                v = f"0 tok/s ({int(win)}秒均)"
                fg = MUTED
            cells["当前/最近速度"].config(text=v, fg=fg)
        src = live or last or {}
        cells["prompt"].config(text=f"{src.get('prompt_tokens', 0):,}")
        cells["预填充"].config(text=f"{fmt_tps((last or {}).get('prompt_tps'))} tok/s")
        # 草稿命中率只有任务**跑完**才有（draft acceptance 行在 total time 之后）。
        # 正在跑的任务拿不到，就回退显示上一次完成任务的命中率。
        da = src.get("draft_accept")
        if da is None and live:
            da = (last or {}).get("draft_accept")
        cells["草稿命中"].config(text=f"{da * 100:.1f} %" if da is not None else "无草稿")
        cells["档位"].config(text={"short": "短", "mid": "中", "long": "长",
                                   "xl": "超长"}.get(src.get("bucket", ""), "无"))
        n_samples = perf.get("n", 0)
        cells["样本数"].config(text=str(n_samples) if n_samples else "0")

        if buckets:
            btxt = "   ".join(
                f"{ {'short':'短','mid':'中','long':'长','xl':'超长'}[k] } "
                f"{b['median']:.0f}({b['min']:.0f}-{b['max']:.0f}) tok/s"
                for k, b in buckets.items()
            )
            card._bucket_lbl.config(text="分档中位：" + btxt)
        else:
            card._bucket_lbl.config(text="")

    def _render_procs(self, procs: list[dict[str, Any]]):
        # 注意：Treeview.delete() 在没有子项时会被 Tcl 拒绝
        # （Wrong # args），抛 TclError。旧版无条件 delete(*children)
        # → 进程表一空就抛异常 → _tick 的 except TclError 把整个刷新
        # 循环掐断 → 面板看着"卡死不动"。必须先判空。
        kids = self.proc_tree.get_children()
        if kids:
            self.proc_tree.delete(*kids)
        for p in procs:
            port = p.get("port")
            tag = "ok"
            if not port:
                tag = "warn"
            self.proc_tree.insert("", "end", values=(
                p.get("pid"), port or "-", p.get("alias") or "-",
                f"{p.get('n_ctx'):,}" if p.get("n_ctx") else "-",
                p.get("n_gpu_layers") or "-", p.get("n_parallel") or "-",
                p.get("spec_type") or "-", p.get("cache_type") or "-",
                p.get("reasoning_effort") or "-", fmt_dur(p.get("uptime_s")),
            ), tags=(tag,))

    # ---------------------------------------------------------- 操作
    def _act(self, which: str):
        if which == "stop":
            if not messagebox.askyesno("确认", "停止本地模型？GPU 会释放。\n"
                                                 "（Hermes 会话可能短暂失败）"):
                return
        self.lbl_toast.config(text=f"正在执行 {which} ...")
        self.root.update_idletasks()
        threading.Thread(target=self._act_bg, args=(which,), daemon=True).start()

    def _act_bg(self, which: str):
        ok, msg = actions.switch_model(which)
        self.root.after(0, lambda: self.lbl_toast.config(
            text=("✓ " if ok else "✗ ") + msg.replace("\n", " ")[:120]))

    def _export(self):
        path = actions.default_report_path()
        with self._lock:
            d = self.data
        ok, msg = actions.export_diagnostic(d, path)
        self.lbl_toast.config(text=("✓ 已导出 " if ok else "✗ ") + msg)
        if ok:
            messagebox.showinfo("导出成功", msg)

    def _open_logs(self):
        # 日志目录运行时探测（不同机器的模型目录不同）
        dirs = actions.LOG_DIRS
        if not dirs:
            self.lbl_toast.config(text="✗ 未找到模型日志目录")
            return
        ok, msg = actions.open_folder(dirs[0])
        if not ok:
            ok, msg = actions.open_folder(dirs[-1])
        self.lbl_toast.config(text=("✓ " if ok else "✗ ") + msg)

    def _open_cfg(self):
        actions.open_file(self.cfg_path)

    def _on_close(self):
        # 关闭按钮 = 收进托盘，不退出程序。
        # 真正退出走托盘菜单里的“退出”。
        # （旧版这里 destroy() 掉 root → Tk mainloop 返回 → 进程直接结束，
        #   托盘图标随之消失，看起来就像“闪退”。）
        # 注意：不要 set(self._stop)——那会把采集线程停掉，
        # 再打开面板就没数据了。withdraw 之后 after 循环继续跑，数据照常刷新。
        try:
            self.root.withdraw()
        except Exception:
            pass
