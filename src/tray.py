"""托盘 + 主窗口。

**架构要点（本程序能不能不闪退的关键）**：

Tkinter 和 pystray 都需要各自的事件循环，但 **Windows 上 Tk 必须在主线程**，
pystray 的 `icon.run()` 也要求主线程。两者抢同一个线程会互相拆台。

正确做法（pystray 官方给 Tk 用户的方案）：
1. 主线程 `icon.run_detached()` —— 让 pystray 在**自己的线程**跑消息循环
2. 主线程 `root.mainloop()` —— Tk 的事件循环占住主线程
3. pystray 的回调（点托盘图标）在 **pystray 线程**里执行 → **不能直接碰 Tk**

所以：pystray 回调只负责 `root.after(0, ...)` 把动作**投递**到 Tk 线程，
Tk 线程里再真正执行 UI 操作。

**上一版闪退 / 界面不刷新的两个根因**：
- pystray 回调里直接 `tk.Tk()` + `MonitorApp()` → 跨线程建 Tk 控件
- `poll()` 里调 `icon.run_detached()` → 每 5 秒起一个新线程，线程数从 1 涨到 259
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
from PIL import Image, ImageDraw
import pystray

import collector
import instance
from floating import FloatingWidget
from gui import MonitorApp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_PNG = os.path.join(ROOT, "icon", "monitor.png")
CFG = os.path.join(ROOT, "config", "monitors.json")


def build_icon(state: str) -> Image.Image:
    """按状态生成托盘图标。state: ok | warn | bad | idle"""
    colors = {"ok": (34, 197, 94), "warn": (234, 179, 8), "bad": (239, 68, 68),
              "idle": (110, 120, 132)}
    c = colors.get(state, colors["idle"])
    S = 64
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, S - 3, S - 3], radius=12, fill=(18, 22, 30, 255))
    bars = [0.20, 0.35, 0.60, 0.90, 0.50, 0.75, 0.30]
    bw = (S - 16) / len(bars)
    for i, v in enumerate(bars):
        h = int((S - 22) * v)
        x = 8 + i * bw
        col = c if v > 0.65 else tuple(int(x * 0.65) for x in c)
        d.rounded_rectangle([x, S - 11 - h, x + bw - 2, S - 11], radius=2, fill=col)
    d.ellipse([S - 16, 5, S - 6, 15], fill=c)
    return img


class Tray:
    def __init__(self):
        self.root: tk.Tk | None = None
        self.app: MonitorApp | None = None
        self.icon: pystray.Icon | None = None
        self.state = "idle"
        self._stop = threading.Event()
        self._last_data: dict = {}
        # (fn, args) —— 由 Tk 线程执行
        self._cmd_q: queue.Queue = queue.Queue()

    # ---------------- 跨线程投递（关键）
    def _post(self, fn, *args):
        """把一个动作排队，交给 Tk 线程执行。

        pystray 的回调跑在 pystray 自己的线程里，**不能直接碰 Tk**。
        这里用 queue 而不是 `root.after()`：从非 Tk 线程调 `after()`
        并不安全（Tk 内部状态可能被并发改），队列 + Tk 线程里的轮询器
        才是稳妥做法。
        """
        self._cmd_q.put((fn, args))

    def _drain(self):
        """Tk 线程里的命令泵。每 80ms 取一次队列里的命令执行。"""
        try:
            while True:
                fn, args = self._cmd_q.get_nowait()
                try:
                    fn(*args)
                except Exception as e:
                    instance.log_event(f"cmd failed: {e!r}")
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._drain)
        except tk.TclError:
            return

    # ---------------- 主窗口（只在 Tk 线程操作）
    def _ensure_window(self):
        if self.root is None:
            self.root = tk.Tk()
            self.root.withdraw()
            self.app = MonitorApp(self.root, CFG)
            self.root.after(80, self._drain)
        return self.root

    def _show_window(self):
        root = self._ensure_window()
        root.deiconify()
        root.lift()
        try:
            root.focus_force()
        except Exception:
            pass

    def _toggle_window(self):
        if self.root is not None and self.root.winfo_exists() and \
                self.root.state() == "normal":
            self.root.withdraw()
        else:
            self._show_window()

    # ---------------- 状态轮询（只读，后台线程）
    def poll(self) -> str:
        try:
            cfg = collector.load_config(CFG)
            d = collector.collect(cfg)
        except Exception as e:
            instance.log_event(f"poll failed: {e!r}")
            return self.state
        state = "ok"
        g = d.get("gpu", {})
        if g.get("available") and g.get("mem_total_mb"):
            if g["mem_used_mb"] / g["mem_total_mb"] > 0.92:
                state = "warn"
        for s in d.get("servers", []):
            if not s.get("online") and state == "ok":
                state = "warn"
        if g.get("available") and g.get("thermal_throttle"):
            state = "bad"
        self._last_data = d
        return state

    def _update_icon(self):
        if self.icon is None:
            return
        try:
            self.icon.icon = build_icon(self.state)
            self.icon.title = {
                "ok": "本地模型监控 · 正常",
                "warn": "本地模型监控 · 告警",
                "bad": "本地模型监控 · 严重",
            }.get(self.state, "本地模型监控")
        except Exception as e:
            instance.log_event(f"icon update failed: {e!r}")

    # ---------------- 菜单动作（全部走 _post）
    def on_show(self, icon=None, item=None):
        self._post(self._show_window)

    def on_toggle(self, icon=None, item=None):
        self._post(self._toggle_window)

    def on_toggle_float(self, icon=None, item=None):
        """托盘菜单：显示 / 隐藏桌面悬浮小窗。"""
        self._post(self._toggle_float)

    def _toggle_float(self):
        if getattr(self, "float", None) is None:
            return
        self.float.toggle()
        instance.log_event(
            f"floating widget {'hidden' if not self.float.is_visible() else 'shown'}")

    def on_float_mode(self, icon=None, item=None):
        """托盘菜单：切换悬浮小窗的完整版 / 精简版。"""
        self._post(self._switch_float_mode)

    def _switch_float_mode(self):
        """在「完整版」和「精简版」之间切换。

        用户的要求：完整版信息全，精简版只留
        模型状态 / 10S均token / GPU利用率 / GPU功率。
        """
        cur = getattr(self, "float_mode", "full")
        new_mode = "compact" if cur == "full" else "full"
        try:
            cfg = collector.load_config(CFG)
            cfg.setdefault("floating", {})["mode"] = new_mode
            with open(CFG, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            instance.log_event(f"failed to save float mode: {e!r}")
            return
        self.float_mode = new_mode
        instance.log_event(f"float mode switched to {new_mode} (restart to apply)")
        # 立刻重建悬浮窗，不用重启程序
        fw = getattr(self, "float", None)
        if fw is not None:
            try:
                fw.hide()
                fw.win.destroy()
            except Exception:
                pass
            self.float = FloatingWidget(
                parent=self.root,
                on_open_panel=self._show_window,
                on_quit=self._do_quit,
                mode=new_mode,
            )
            self.float.show()
            instance.log_event(f"floating widget rebuilt in {new_mode} mode")

    def on_refresh(self, icon=None, item=None):
        self._post(self._do_refresh)

    def _do_refresh(self):
        try:
            cfg = collector.load_config(CFG)
            d = collector.collect(cfg)
            if self.app is not None:
                self.app.cfg = cfg
                with self.app._lock:
                    self.app.data = d
        except Exception as e:
            instance.log_event(f"refresh failed: {e!r}")

    def on_export(self, icon=None, item=None):
        self._post(self._do_export)

    def _do_export(self):
        import actions
        from tkinter import messagebox
        path = actions.default_report_path()
        try:
            cfg = collector.load_config(CFG)
            d = collector.collect(cfg)
        except Exception:
            d = {}
        ok, msg = actions.export_diagnostic(d, path)
        instance.log_event(f"export: ok={ok} {msg}")
        try:
            messagebox.showinfo("导出诊断快照", msg if ok else f"导出失败: {msg}")
        except Exception:
            pass

    def on_quit(self, icon=None, item=None):
        # 退出也走队列 → 由 Tk 线程执行，保证 Tk 销毁在主线程。
        self._post(self._do_quit)

    def _do_quit(self):
        instance.log_event("quit requested from tray menu")
        self._stop.set()
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    # ---------------- 主流程
    def run(self):
        img = build_icon("idle")
        menu = pystray.Menu(
            pystray.MenuItem("显示监控面板", self.on_show),
            pystray.MenuItem("显示/隐藏悬浮小窗", self.on_toggle_float),
            pystray.MenuItem("切换悬浮小窗（完整/精简）", self.on_float_mode),
            pystray.MenuItem("立即刷新", self.on_refresh),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("导出诊断快照", self.on_export),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self.on_quit),
        )
        self.icon = pystray.Icon("hermes-local-monitor", img, "本地模型监控", menu)

        # 1) pystray 在自己的线程里跑（不能占主线程，Tk 要用）
        self.icon.run_detached()
        instance.log_event("tray icon started (detached)")

        # 2) 状态轮询线程
        threading.Thread(target=self._poll_loop, daemon=True).start()

        # 3) 跨进程唤醒：用户再点一次桌面图标 → 这里把窗口叫醒
        instance.start_show_watcher(self._post_show)

        # 4) Tk 主循环占住主线程
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = MonitorApp(self.root, CFG)

        # 5) 桌面悬浮小窗（桌宠式）—— 用 Toplevel，和主面板共用一个 Tk 解释器
        cfg = collector.load_config(CFG)
        float_cfg = (cfg.get("floating") or {}) if isinstance(cfg, dict) else {}
        self.float_enabled = bool(float_cfg.get("enabled", True))
        self.float_interval = float(float_cfg.get("refresh_seconds", 2.0) or 2.0)
        # "full" = 完整版；"compact" = 精简版（只 4 项）
        self.float_mode = float_cfg.get("mode", "full")
        if self.float_mode not in ("full", "compact"):
            self.float_mode = "full"
        if self.float_enabled:
            # 悬浮窗全局唯一 —— 已经有别的进程在开悬浮窗了就不重复开
            if not instance.acquire_float_widget():
                self.float = None
                instance.log_event(
                    "floating widget skipped - another process already shows it")
            else:
                self.float = FloatingWidget(
                    parent=self.root,
                    on_open_panel=self._show_window,
                    on_quit=self._do_quit,
                    mode=self.float_mode,
                )
                self.float.show()
                instance.log_event(
                    f"floating widget shown (mode={self.float_mode})")

                # 6) 悬浮小窗的独立刷新线程
                threading.Thread(target=self._float_loop, daemon=True).start()
        else:
            self.float = None
            instance.log_event("floating widget disabled by config")

        self.root.after(80, self._drain)
        instance.log_event("tk root created, entering mainloop")
        try:
            self.root.mainloop()
        except Exception as e:
            instance.log_event(f"tk mainloop crashed: {e!r}")
            raise
        instance.log_event("tk mainloop exited")

    def _post_show(self):
        """跨进程唤醒的落点：在 watcher 线程里入队，由 Tk 线程执行。"""
        self._post(self._show_window)

    def _poll_loop(self):
        while not self._stop.is_set():
            time.sleep(5)
            try:
                st = self.poll()
                if st != self.state:
                    self.state = st
                    self._post(self._update_icon)
            except Exception as e:
                instance.log_event(f"poll loop error: {e!r}")

    def _float_loop(self):
        """悬浮小窗的独立刷新循环（默认 2 秒一次，比托盘状态快）。

        单独开一个线程而不是复用 5 秒的 _poll_loop —— 悬浮窗是给人
        "盯着看"的，5 秒才更新一次太迟钝。
        """
        interval = getattr(self, "float_interval", 2.0)
        while not self._stop.is_set():
            time.sleep(interval)
            try:
                cfg = collector.load_config(CFG)
                d = collector.collect(cfg)
                self._post(self._push_float, d)
            except Exception as e:
                instance.log_event(f"float loop error: {e!r}")

    def _push_float(self, d=None):
        """把采集结果刷到桌面悬浮小窗。Tk 线程执行。"""
        fw = getattr(self, "float", None)
        if fw is None:
            return
        if d is None:
            d = getattr(self, "_last_data", None) or {}
        if d:
            try:
                fw.update(d)
            except Exception as e:
                instance.log_event(f"floating update failed: {e!r}")


def main():
    # 顺序很重要：**先**拿单实例锁，**再**接管 stdout。
    # 反过来的话，第二个实例也会打开 monitor.log 并持有写句柄，
    # 两个句柄各写各的偏移 → 日志出现半截乱码
    # （实测："er instance (ok=True), exiting"）。
    if not os.path.exists(CFG):
        print("找不到配置:", CFG)
        sys.exit(1)
    if not instance.acquire_single_instance():
        # 已有实例在跑 → 唤醒它的面板，然后本实例退出。
        # （不能默默退出：用户点了桌面图标却啥也没发生，以为程序坏了。）
        woken = instance.notify_other_instance()
        instance.log_event(
            f"instance already running - notified other instance (ok={woken}), exiting")
        print("监控程序已在运行，已把面板叫到前台。" if woken
              else "监控程序已在运行，本实例退出。")
        sys.exit(0)

    # 只有真正的主实例才接管 stdout/stderr
    instance.setup_logging()
    instance.log_event("=== monitor starting ===")
    Tray().run()


def main_floating_only(mode_override: str | None = None):
    """只开悬浮小窗 —— 不开托盘、不开大面板。

    用户要的"桌面小图标"就是这个模式：一个干干净净的桌宠浮窗。
    它有自己独立的单实例锁，跟主程序互不干扰。

    `mode_override` = "compact" 强制精简版（命令行 --compact 用）。
    """
    import threading
    import tkinter as tk

    import collector
    from floating import FloatingWidget

    lock_name = instance.MUTEX_NAME + "_FloatOnly"
    orig = instance.MUTEX_NAME
    instance.MUTEX_NAME = lock_name
    if not instance.acquire_single_instance():
        instance.MUTEX_NAME = orig
        print("悬浮窗已在运行，本实例退出。")
        sys.exit(0)
    instance.MUTEX_NAME = orig

    instance.set_float_only(True)
    instance.setup_logging()
    instance.log_event("=== floating-only mode starting ===")
    # 悬浮窗全局唯一 —— 主程序已经在开的话，这个独立进程就让位
    if not instance.acquire_float_widget():
        instance.log_event("another process already shows the floating widget")
        print("悬浮窗已由主程序显示，本实例退出。")
        sys.exit(0)

    cfg = collector.load_config(CFG)
    fc = cfg.get("floating") or {}
    interval = float(fc.get("refresh_seconds", 2.0) or 2.0)
    mode = mode_override or fc.get("mode", "full")
    if mode not in ("full", "compact"):
        mode = "full"

    root = tk.Tk()
    root.withdraw()

    def open_panel():
        # 没有大面板可开，就提示去点主程序的图标
        instance.log_event("floating-only: no panel available")

    fw = FloatingWidget(parent=root, on_open_panel=open_panel,
                        on_quit=lambda: root.destroy(), mode=mode)
    fw.show()

    state = {"data": None}

    def worker():
        while True:
            try:
                c = collector.load_config(CFG)
                state["data"] = collector.collect(c)
            except Exception as e:
                instance.log_event(f"float worker error: {e!r}")
            time.sleep(interval)

    threading.Thread(target=worker, daemon=True).start()

    def tick():
        d = state.get("data")
        if d:
            try:
                fw.update(d)
            except Exception as e:
                instance.log_event(f"floating update failed: {e!r}")
        root.after(500, tick)

    root.after(500, tick)
    instance.log_event("floating-only mode entered mainloop")
    try:
        root.mainloop()
    except Exception as e:
        instance.log_event(f"floating-only mainloop crashed: {e!r}")
        raise


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--floating":
        compact = "--compact" in sys.argv
        main_floating_only("compact" if compact else None)
    else:
        main()