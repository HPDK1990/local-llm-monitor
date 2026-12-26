"""全功能自检：不依赖人工点击，逐项验证每个模块能不能用。

用法:
  python selftest.py            # 跑全部检查
  python selftest.py -v         # 显示细节

覆盖：
  1. collector：配置加载 / GPU 采集 / 进程扫描 / HTTP 探测 / 日志解析 / 汇总
  2. actions：路径检查 / 诊断导出（写文件，但不碰模型进程）
  3. gui：控件构建 / 真实数值填充 / 布局无截断无重叠
  4. tray：图标生成 / 菜单构建 / 托盘线程模型
  5. instance：单实例锁 / 日志落盘 / 崩溃捕获钩子
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import collector  # noqa: E402
import floating  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "config", "monitors.json")

VERBOSE = "-v" in sys.argv

_results: list[tuple[str, bool, str]] = []

# 全局共享的 Tk root。
#
# **一个进程只能有一个 Tk 解释器。** 如果每个 GUI 测试各自
# `tk.Tk()` 然后 `root.destroy()`，Tcl 解释器会在不确定的时机被
# 终结，下一个测试再 `tk.Tk()` 就可能炸：
#   Tcl_AsyncDelete: async handler deleted by the wrong thread
# 所以这里建一次，所有 GUI 测试共用，main() 结束时统一销毁。
_TK_ROOT = None


def tk_root():
    """取共享的 Tk root（懒建）。"""
    global _TK_ROOT
    if _TK_ROOT is None:
        import tkinter as tk
        _TK_ROOT = tk.Tk()
        _TK_ROOT.withdraw()
    return _TK_ROOT


def tk_cleanup():
    """销毁共享 root（main() 结束时调用）。"""
    global _TK_ROOT
    if _TK_ROOT is not None:
        try:
            _TK_ROOT.quit()
            _TK_ROOT.destroy()
        except Exception:
            pass
        _TK_ROOT = None


def check(name: str):
    def deco(fn):
        def wrapper():
            t0 = time.time()
            try:
                msg = fn() or ""
                _results.append((name, True, f"{msg}  [{time.time() - t0:.2f}s]"))
                print(f"  [OK]   {name}  [{time.time() - t0:.2f}s]", flush=True)
            except Exception as e:
                _results.append((name, False, f"{type(e).__name__}: {e}\n"
                                               + traceback.format_exc()))
                print(f"  [FAIL] {name}: {type(e).__name__}: {e}", flush=True)
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


# ------------------------------------------------------------------ collector
@check("collector.load_config")
def t_load_config():
    import collector
    cfg = collector.load_config(CFG)
    assert cfg.get("servers"), "配置里没有 servers"
    names = [s.get("name") for s in cfg["servers"]]
    return f"{len(cfg['servers'])} 个服务: {names}"


@check("collector.gpu_info")
def t_gpu():
    import collector
    g = collector.gpu_info()
    assert g.get("available"), "nvidia-smi 没返回数据"
    return (f"{g['name']} 显存 {g['mem_used_mb']:.0f}/{g['mem_total_mb']:.0f}MB "
            f"利用率 {g['util_pct']:.0f}% 功耗 {g['power_w']:.0f}W "
            f"{g['temp_c']:.0f}C 节流={list(g.get('throttle_reasons', {}))}")


@check("collector.find_llama_servers")
def t_procs():
    import collector
    ps = collector.find_llama_servers()
    for p in ps:
        assert p.get("port"), f"进程 {p['pid']} 没解析出端口"
    return f"找到 {len(ps)} 个 llama-server: " + ", ".join(
        f"{p.get('alias') or p.get('port')}(ctx={p.get('n_ctx')})" for p in ps)


@check("collector.server_status")
def t_server():
    import collector
    cfg = collector.load_config(CFG)
    for s in cfg["servers"]:
        if not s.get("enabled", True):
            continue
        url = s.get("url") or f"http://127.0.0.1:{s.get('port')}"
        st = collector.server_status(url)
        assert st["online"], f"{s['name']} 离线: {st['error']}"
        return f"{s['name']} 在线，slots={len(st['slots'])}"
    return "没有启用的服务"


@check("collector.parse_log_tail")
def t_parse():
    import collector
    cfg = collector.load_config(CFG)
    total = 0
    for s in cfg["servers"]:
        # 用 resolve_log_path 而不是直接读配置 —— 公开版的日志路径
        # 是运行时探测出来的（log_glob），配置里没有写死路径。
        log = collector.resolve_log_path(s)
        if not log or not os.path.exists(log):
            continue
        samples = collector.parse_log_tail(log, cfg.get("log_tail_bytes", 262144))
        total += len(samples)
        if VERBOSE:
            for x in samples[-3:]:
                print(f"    task={x.task} {x.gen_tps:.1f}tok/s "
                      f"prompt={x.prompt_tokens} 预填充={x.prompt_tps:.1f} "
                      f"草稿={x.draft_accept} 档={x.bucket}")
    assert total > 0, "日志里没解析出任何性能样本"
    return f"解析到 {total} 条样本"


@check("collector.summarize + collect")
def t_collect():
    import collector
    cfg = collector.load_config(CFG)
    d = collector.collect(cfg)
    assert d.get("gpu", {}).get("available"), "collect 里 GPU 不可用"
    assert d.get("servers"), "collect 里没有 servers"
    on = [s["name"] for s in d["servers"] if s["online"]]
    perf = d.get("perf") or {}
    for name, p in perf.items():
        b = p.get("buckets") or {}
        if VERBOSE:
            print(f"    {name}: last={p.get('last')} buckets={list(b)}")
    return f"servers={len(d['servers'])} 在线={on} perf={list(perf)}"


@check("collector.system_info")
def t_sys():
    import collector
    s = collector.system_info()
    assert "ram_total_gb" in s, "system_info 没拿到内存"
    return (f"RAM {s['ram_used_gb']}/{s['ram_total_gb']}GB "
            f"CPU {s['cpu_pct']:.0f}% gpu_procs={len(s.get('gpu_procs', []))}")


# ------------------------------------------------------------------ actions
@check("actions.export_diagnostic")
def t_export():
    import actions
    import collector
    cfg = collector.load_config(CFG)
    d = collector.collect(cfg)
    tmp = os.path.join(tempfile.gettempdir(), "monitor_selftest_diag.json")
    ok, msg = actions.export_diagnostic(d, tmp)
    assert ok, msg
    assert os.path.exists(tmp) and os.path.getsize(tmp) > 100, "导出文件太小"
    size = os.path.getsize(tmp)
    os.remove(tmp)
    return f"导出 {size} 字节 OK"


@check("actions.default_report_path")
def t_report_path():
    import actions
    p = actions.default_report_path()
    assert os.path.isdir(os.path.dirname(p)), "报告目录没建"
    return p


@check("actions.switch_model 存在性检查（不实际切换）")
def t_switch_guard():
    import actions
    ok, msg = actions.switch_model("不存在的模型")
    assert not ok, "非法参数竟然通过了"
    assert "未知目标" in msg, msg
    # 切换脚本是**可选**的（不同机器不一定有）——
    # 没有时 switch_model 会给出「未配置」的提示，而不是崩。
    script = actions._switch_script()
    if script:
        assert os.path.exists(script), f"切换脚本不存在: {script}"
        return f"非法参数被拦住；切换脚本 {script} 存在"
    ok2, msg2 = actions.switch_model("status")
    assert not ok2 and "未配置" in msg2, \
        f"没有切换脚本时应该提示未配置，实际: {msg2!r}"
    return "非法参数被拦住；本机无切换脚本（提示未配置，符合预期）"


# ------------------------------------------------------------------ instance
@check("instance 单实例锁")
def t_mutex():
    import instance
    # 用一个**独立的** mutex 名字做测试 —— 生产锁正被真实实例占着，
    # 拿生产锁会失败（那是正确的行为，不是 bug）。
    test_name = "HermesLocalModelMonitor_selftest_tmp"
    orig_name = instance.MUTEX_NAME
    instance.MUTEX_NAME = test_name
    try:
        assert instance.acquire_single_instance(), "第一次拿锁失败"
        # 同一进程再拿一次，Windows 上同名 mutex 会返回同一 handle；
        # 用子进程测才是真的"第二实例"
        import subprocess
        code = ("import sys;sys.path.insert(0,r'%s');import instance;"
                "instance.MUTEX_NAME='%s';"
                "print('SECOND' if not instance.acquire_single_instance() else 'FIRST')"
                % (os.path.join(ROOT, "src"), test_name))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           timeout=30)
        out = p.stdout.decode("utf-8", "replace").strip()
        assert "SECOND" in out, f"第二实例没被拦住: {out} {p.stderr.decode()[:200]}"

        # 生产锁：如果有真实实例在跑，必须拿不到
        instance.MUTEX_NAME = orig_name
        if not instance.acquire_single_instance():
            return "独立锁测试通过；生产锁正被真实实例占用（符合预期）"
        return "独立锁测试通过；生产锁空闲（当前无实例在跑）"
    finally:
        instance.MUTEX_NAME = orig_name


@check("instance 日志落盘")
def t_log():
    import instance
    instance.log_event("SELFTEST-LOG-MARKER")
    log = instance.LOG_FILE
    assert os.path.exists(log), "日志文件没建"
    with open(log, "r", encoding="utf-8", errors="replace") as f:
        txt = f.read()
    assert "SELFTEST-LOG-MARKER" in txt, "日志没写进去"
    return f"{log} ({os.path.getsize(log)} 字节)"


# ------------------------------------------------------------------ tray
@check("tray.build_icon")
def t_icon():
    import tray
    for st in ("ok", "warn", "bad", "idle"):
        img = tray.build_icon(st)
        assert img.size == (64, 64), img.size
    return "4 种状态图标都生成了"


@check("tray 菜单与 Tk 线程模型")
def t_tray_model():
    import tray
    import inspect
    src = inspect.getsource(tray.Tray.run)
    assert "run_detached()" in src, "run() 里没用 run_detached"
    assert "mainloop()" in src, "run() 里没有 Tk mainloop"
    # 菜单回调必须走 _post（跨线程投递）
    for meth in ("on_show", "on_refresh", "on_export", "on_quit"):
        s = inspect.getsource(getattr(tray.Tray, meth))
        assert "_post(" in s, f"{meth} 没走 _post（跨线程碰 Tk 会崩）"
    return "run_detached + mainloop + 回调全走 _post"


@check("instance 跨进程唤醒")
def t_wake():
    import instance
    # 在本进程里模拟"第一个实例"：创建 event + watcher
    got = []
    ok = instance.start_show_watcher(lambda: got.append(1))
    assert ok, "show watcher 启动失败"
    time.sleep(0.3)
    # 模拟"第二个实例"：OpenEvent + SetEvent（用另一个进程更真实，
    # 但同进程也能验证 event 机制本身）
    import subprocess
    code = ("import sys;sys.path.insert(0,r'%s');import instance;"
            "print('NOTIFIED' if instance.notify_other_instance() else 'FAIL')"
            % os.path.join(ROOT, "src"))
    p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       timeout=30)
    out = p.stdout.decode("utf-8", "replace").strip()
    assert "NOTIFIED" in out, f"通知失败: {out} {p.stderr.decode()[:200]}"
    time.sleep(1.2)
    assert got, "watcher 没收到唤醒信号"
    return "event 通知 → watcher 收到 → 面板被叫醒"


# ------------------------------------------------------------------ gui
@check("gui 构建 + 真实数值 + 布局无截断")
def t_gui():
    import tkinter as tk
    from tkinter import font as tkfont
    import collector
    from gui import MonitorApp

    root = tk_root()
    app = MonitorApp(root, CFG)
    root.geometry("1000x780")
    root.deiconify()
    root.update_idletasks()
    root.update()

    # 等 UI 真正渲染出数值（不是等采集线程 —— 采集线程填的是 app.data，
    # 渲染发生在 Tk 的 _tick 里，间隔 1 秒）
    deadline = time.time() + 12
    while time.time() < deadline:
        root.update()
        time.sleep(0.2)
        if all(v.cget("text") not in ("-", "") for v in app.gpu_vars.values()):
            break
    with app._lock:
        d = app.data
    assert d, "12 秒内没采到数据"

    # 验证刷新循环还活着：时钟标签要在 3 秒内变化
    t1 = app.lbl_clock.cget("text")
    deadline2 = time.time() + 4
    while time.time() < deadline2 and app.lbl_clock.cget("text") == t1:
        root.update()
        time.sleep(0.2)
    t2 = app.lbl_clock.cget("text")
    assert t2 != t1 and t2, f"刷新循环没跑（时钟一直是 {t1!r}）"

    issues = []
    n_labels = 0

    def walk(w):
        nonlocal n_labels
        kids = w.winfo_children()
        for i in range(len(kids)):
            for j in range(i + 1, len(kids)):
                a, b = kids[i], kids[j]
                aw, ah = a.winfo_width(), a.winfo_height()
                bw, bh = b.winfo_width(), b.winfo_height()
                if aw < 2 or ah < 2 or bw < 2 or bh < 2:
                    continue
                if (a.winfo_x() < b.winfo_x() + bw - 2 and
                        a.winfo_x() + aw > b.winfo_x() + 2 and
                        a.winfo_y() < b.winfo_y() + bh - 2 and
                        a.winfo_y() + ah > b.winfo_y() + 2):
                    issues.append(f"同级重叠: {a.winfo_class()} vs {b.winfo_class()}")
        for c in kids:
            if c.winfo_class() in ("Label", "Button", "TLabel"):
                n_labels += 1
                try:
                    txt = c.cget("text")
                except Exception:
                    txt = ""
                if isinstance(txt, str) and txt:
                    try:
                        f = c.cget("font")
                        if isinstance(f, str):
                            f = tkfont.nametofont(f)
                        need = f.measure(txt)
                    except Exception:
                        need = len(txt) * 7
                    have = c.winfo_width()
                    if have > 1 and need > have + 4:
                        issues.append(f"截断: '{txt[:40]}' 需 {need}px 只有 {have}px")
            walk(c)

    walk(root)

    # GPU 区必须全是真实数值，不能是 "-"
    dash = [k for k, v in app.gpu_vars.items() if v.cget("text") in ("-", "")]
    assert not dash, f"GPU 区这些字段没值: {dash}"

    # server 卡片必须有内容
    cards = app.cards_frame.winfo_children()
    assert cards, "一张 server 卡片都没有"

    # 卡片里的指标也必须有真实数值
    for key, card in app._card_map.items():
        for col, lbl in card._cells.items():
            txt = lbl.cget("text")
            assert txt not in ("-", ""), f"卡片 {key} 的 {col} 没值"
            # 草稿命中率在没有投机解码的 server 上本来就该是"无草稿"
            if col == "草稿命中":
                assert txt.endswith("%") or txt == "无草稿", \
                    f"卡片 {key} 的草稿命中率格式不对: {txt!r}"

    # 关闭按钮 = 收进托盘，不能 destroy（否则进程退出 = 闪退）
    app._on_close()
    root.update()
    assert root.winfo_exists(), "root 被销毁了"
    assert root.state() == "withdrawn", f"关闭后状态应是 withdrawn，实际 {root.state()}"

    # 重新打开
    app.root.deiconify()
    root.update()
    assert root.state() == "normal", "重新打开失败"

    # 停掉 after 定时器再销毁 —— 否则 Tk 会去执行已注册的 after 脚本，
    # 报 "invalid command name ..._tick" + "Tcl_AsyncDelete"
    try:
        app.stop()
    except Exception:
        pass
    if issues:
        raise AssertionError("; ".join(issues[:8]))
    return f"{n_labels} 个文本控件、{len(cards)} 张卡片，数值全部真实，布局无问题"


@check("floating 悬浮小窗（置顶/无边框/拖动/存位/双击）")
def t_floating():
    import tkinter as tk
    import collector
    from floating import FloatingWidget

    root = tk_root()

    opened = {"n": 0}
    fw = FloatingWidget(parent=root,
                        on_open_panel=lambda: opened.__setitem__("n", opened["n"] + 1),
                        on_quit=lambda: None)
    fw.show()
    root.update_idletasks()
    root.update()

    # 桌宠三要素
    assert fw.win.overrideredirect(), "没有去边框"
    assert fw.win.attributes("-topmost"), "没有置顶"
    try:
        assert fw.win.attributes("-toolwindow"), "会出现在任务栏"
    except Exception:
        pass  # 某些平台不支持，忽略
    assert fw.win.winfo_width() > 100 and fw.win.winfo_height() > 60, "窗口太小"

    # 用真实数据填充，不能崩，字段必须有值
    d = collector.collect(collector.load_config(CFG))
    fw.update(d)
    root.update()
    texts = [fw.canvas.itemcget(i, "text")
             for i in fw.canvas.find_all()
             if fw.canvas.type(i) == "text"]
    # 用户第 4 轮："左上角的本地模型监控那几个字也可以不要"
    #          "显存长条显示可以不要"
    assert not any("本地模型监控" == t for t in texts), "标题不该保留"
    assert not any("显存" == t for t in texts), "显存条不该保留"
    assert not hasattr(fw, "_bar_fg"), "完整版也不该有显存条"
    # 状态词 + 放大的两个关键参数
    assert any(t in ("生成中", "空闲") for t in texts), \
        f"状态词丢了: {texts}"
    assert any("tok/s" in t for t in texts), f"tok/s 丢了: {texts}"
    assert any("GPU" in t for t in texts), f"GPU% 丢了: {texts}"
    # 奶白半透明（用户第 5 轮：alpha 改回 0.82）
    alpha = fw.win.attributes("-alpha")
    assert 0.78 <= alpha <= 0.86, f"透明度不对: alpha={alpha}"

    # 空数据也不能崩
    fw.update({})
    root.update()
    assert fw.canvas.itemcget(fw.t_state, "text") == "离线", \
        f"空数据时状态词不对: {fw.canvas.itemcget(fw.t_state, 'text')!r}"

    # 双击 → 打开面板
    fw._on_double(None)
    root.update()
    assert opened["n"] == 1, f"双击没触发打开面板: {opened['n']}"

    # 拖动 + 存位置
    before = (fw._x, fw._y)
    fw._on_press(type("E", (), {"x_root": 100, "y_root": 100})())
    fw._on_drag(type("E", (), {"x_root": 160, "y_root": 170})())
    fw._on_release(type("E", (), {"x_root": 160, "y_root": 170})())
    assert (fw._x, fw._y) != before, "拖动没生效"
    assert os.path.exists(floating.CFG_PATH), "位置没存盘"

    # 隐藏 / 显示
    fw.hide()
    root.update()
    assert not fw.is_visible(), "隐藏失败"
    fw.show()
    root.update()
    assert fw.is_visible(), "显示失败"

    return "置顶+无边框+任务栏隐藏，真实数据填充 OK，拖动/存位/双击/显隐 全通过"


@check("gui/浮窗 都不占任务栏（-toolwindow）")
def t_no_taskbar():
    """用户的要求：「不要在任务栏长期显示占用程序，让程序和后台可以进行隐藏。」

    验证两件事：
    1. 主面板 root 设了 -toolwindow（打开时不占任务栏）
    2. 悬浮小窗设了 -toolwindow + overrideredirect
    """
    import tkinter as tk
    import collector
    from floating import FloatingWidget

    # --- 主面板
    from gui import MonitorApp
    root = tk_root()
    app = MonitorApp(root, CFG)
    root.update()
    assert root.attributes("-toolwindow"), "主面板没有 -toolwindow，会占任务栏"
    # 必须先 stop()（取消 after 定时器）再销毁 ——
    # 否则 Tcl_AsyncDelete 报 "async handler deleted by the wrong thread"
    try:
        app.stop()
    except Exception:
        pass

    # --- 悬浮小窗（两种模式都查）
    for mode in ("full", "compact"):
        fw = FloatingWidget(parent=root, mode=mode)
        fw.show()
        root.update()
        assert fw.win.overrideredirect(), f"{mode} 浮窗没有 overrideredirect"
        assert fw.win.attributes("-toolwindow"), \
            f"{mode} 浮窗没有 -toolwindow，会占任务栏"
        assert fw.win.attributes("-topmost"), f"{mode} 浮窗没有置顶"
        try:
            fw.win.destroy()
        except Exception:
            pass

    return "主面板 + 两种浮窗都 -toolwindow，不占任务栏"


@check("floating 精简版（68px 窄版 + 奶白半透明 + 放大关键参数）")
def t_floating_compact():
    import tkinter as tk
    from floating import FloatingWidget, LAYOUTS, short_model_name

    lay = LAYOUTS["compact"]
    # 用户第 3、4 轮："宽度减少一半以上" → "再窄一半的宽度"
    # 104 → 68（再减 35%）。52 塞不下 16pt 的 "66.9"（45px），见 floating.py 说明。
    assert lay["w"] == 68, f"精简版宽度应为 68，实际 {lay['w']}"
    assert lay["w"] < 104, "比上一版还宽"
    # "再透明一些" → alpha 更低；但第 5 轮用户说「太透了，改回去一些」
    # alpha 演进：0.82 → 0.72（太透）→ 0.82（改回来）
    assert 0.78 <= lay["alpha"] <= 0.86, f"透明度不对: {lay['alpha']}"

    # 短名函数（完整版兜底用）
    assert short_model_name("Muse Glimmer 1.5") == "Muse 1.5", \
        short_model_name("Muse Glimmer 1.5")
    assert short_model_name("Qwen3.8-27B") == "Qwen3.8-27B"
    assert short_model_name("") == "?"

    root = tk_root()
    fw = FloatingWidget(parent=root, mode="compact")
    fw.show()
    root.update()

    assert fw.compact is True, "compact 标志没设"
    assert fw.W == 68 and fw.H == 118, f"尺寸不对 {fw.W}x{fw.H}"
    # 半透明：alpha 必须真的生效
    alpha = fw.win.attributes("-alpha")
    assert 0 < alpha < 1.0, f"窗口不是半透明的: alpha={alpha}"

    # 用户第 4 轮的内容要求：
    #   保留 生成中/空闲 状态 → t_state 必须有
    #   去掉 模型名          → 精简版不能有 t_model
    #   去掉 显存长条        → 不能有 _bar_fg
    #   去掉 左上角标题      → 不能有 t_title
    assert hasattr(fw, "t_state"), "精简版必须有状态词（生成中/空闲）"
    assert not hasattr(fw, "t_model"), "精简版不该有模型名"
    assert not hasattr(fw, "_bar_fg"), "精简版不该有显存条"
    assert not hasattr(fw, "t_title"), "精简版不该有标题"
    # 放大的两个关键参数
    assert hasattr(fw, "t_speed"), "精简版缺少速度"
    assert hasattr(fw, "t_gpu"), "精简版缺少 GPU%"
    assert hasattr(fw, "t_speed_unit"), "精简版缺少 tok/s 角标"
    assert hasattr(fw, "t_gpu_unit"), "精简版缺少 GPU % 角标"
    # 用户第 5 轮：「功耗、温度、上下文占用率这些还是需要显示，可以小字显示」
    assert hasattr(fw, "t_meta"), "精简版缺少功耗/温度小字行"
    # 用户第 6 轮：「上下文占有率那百分比要放到 tok/s 下面一行，
    #               并写上是什么的百分比」
    assert hasattr(fw, "t_ctx"), "精简版缺少上下文占用率行"
    # 字号要够大
    assert fw._font_speed.cget("size") >= 15, "速度字号没放大"
    assert fw._font_gpu.cget("size") >= 15, "GPU 字号没放大"

    # 填真实数据
    import collector
    cfg = collector.load_config(CFG)
    d = collector.collect(cfg)
    fw.update(d)
    root.update()

    c = fw.canvas
    texts = {}
    for item in c.find_all():
        if c.type(item) != "text":
            continue
        t = c.itemcget(item, "text")
        if t:
            texts[item] = t

    assert any("tok/s" in v for v in texts.values()), \
        f"精简版没有 tok/s: {texts}"
    # 精简版的 GPU 角标是 "GPU %"，数字不带 %（垂直堆叠，各占一行）
    assert any(v in ("G%", "GPU %") for v in texts.values()), \
        f"精简版没有 GPU%: {texts}"
    # 状态词在（生成中 或 空闲）
    assert any(v in ("生成中", "空闲") for v in texts.values()), \
        f"精简版没有状态词: {texts}"

    # 用户第 5 轮：功耗（W）+ 温度（°C）要能看到（小字行）
    meta_txt = fw.canvas.itemcget(fw.t_meta, "text")
    assert "W" in meta_txt, f"精简版小字行没有功耗: {meta_txt!r}"
    assert "°C" in meta_txt, f"精简版小字行没有温度: {meta_txt!r}"

    # 用户第 6 轮：上下文占用率要写明是什么的百分比。
    # 真实数据可能是空闲（无上下文行），所以用合成的 busy 状态验证。
    # KV 真实驻留 = n_prompt_processed + n_prompt_cache
    # （探针实测：processed=4097 cache=145 → 4242，n_prompt_tokens 是「本轮要送多少」）
    fw.update({
        "gpu": {"available": True, "util_pct": 90, "power_w": 220.0,
                "temp_c": 55.0, "mem_used_mb": 21000, "mem_total_mb": 24564},
        "servers": [{
            "name": "Muse Glimmer 1.5", "online": True, "busy": True,
            "live_tps": 66.9,
            "slots": [{"processing": True, "n_prompt": 70000,
                       "n_prompt_processed": 60000, "n_prompt_cache": 11000,
                       "n_ctx": 262144}],
        }],
    })
    root.update()
    ctx_txt = fw.canvas.itemcget(fw.t_ctx, "text")
    assert "上下文" in ctx_txt, f"上下文行没写明是什么: {ctx_txt!r}"
    assert "%" in ctx_txt, f"上下文行缺百分号: {ctx_txt!r}"
    # (60000 + 11000) / 262144 = 27.1% → 27%
    assert "27%" in ctx_txt, f"上下文百分比算错: {ctx_txt!r}"

    # 窄窗的关键：所有文字都不能超出 68px 宽度
    for item, txt in texts.items():
        bbox = c.bbox(item)
        if bbox:
            x0, _, x1, _ = bbox
            assert x1 <= 68, f"文字超出窄窗: {txt!r} 到 {x1}px > 68"

    # 空闲时速度必须是 0
    fw.update({"gpu": {"available": False}, "servers": []})
    root.update()
    speed_txt = ""
    for item in c.find_all():
        if c.type(item) == "text":
            v = c.itemcget(item, "text")
            if v.replace(".", "").replace("-", "").isdigit():
                speed_txt = v
                break
    assert speed_txt == "0", f"空闲时精简版速度应该是 0，实际 {speed_txt!r}"

    try:
        fw.win.destroy()
    except Exception:
        pass
    return (f"精简版 {fw.W}x{fw.H}（104→76），alpha={alpha:.2f}，"
            f"奶白底，状态词保留，模型名/显存条/标题已去，"
            f"tok/s 与 GPU% 放大到 {fw._font_speed.cget('size')}pt，文字不溢出")


@check("floating 悬浮窗全局唯一锁（主程序 vs 独立模式不叠窗）")
def t_float_lock():
    import instance
    orig = instance.FLOAT_MUTEX_NAME
    instance.FLOAT_MUTEX_NAME = "HermesLocalModelMonitor_selftest_float_tmp"
    try:
        assert instance.acquire_float_widget(), "第一次拿悬浮窗锁失败"
        # 同进程再拿 → 应该拿不到
        assert not instance.acquire_float_widget(), "同进程第二次拿锁成功了"
        # 子进程 → 也应该拿不到
        import subprocess
        code = ("import sys;sys.path.insert(0,r'%s');import instance;"
                "instance.FLOAT_MUTEX_NAME='%s';"
                "print('SECOND' if not instance.acquire_float_widget() else 'FIRST')"
                % (os.path.join(ROOT, "src"),
                   "HermesLocalModelMonitor_selftest_float_tmp"))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           timeout=30)
        out = p.stdout.decode("utf-8", "replace").strip()
        assert "SECOND" in out, f"子进程没被拦住: {out} {p.stderr.decode()[:200]}"
    finally:
        instance.FLOAT_MUTEX_NAME = orig
    return "主程序和独立模式共用一把锁，屏幕上永远只有一个悬浮窗"


@check("collector 10 秒滑动窗口速度（空闲归 0）")
def t_window():
    import collector
    from collector import ProgressPoint, window_tps

    # 构造：每 3 秒一个点，60 tok/s，窗口 10 秒
    pts = []
    for i in range(20):
        pts.append(ProgressPoint(ts=i * 3.0, task=1, n_gen=i * 180, tg=60.0))

    # now_ts 落在最后一个点 → 正在跑
    tps, age = window_tps(pts, 10.0, now_ts=pts[-1].ts)
    assert 55 <= tps <= 65, f"窗口速度不对: {tps}"

    # now_ts 超出窗口 5 秒 → 仍在窗口内（最后一点距今 5 秒）
    tps2, age2 = window_tps(pts, 10.0, now_ts=pts[-1].ts + 5)
    assert 55 <= tps2 <= 65, f"5 秒后应还在窗口内: {tps2}"
    assert 4 <= age2 <= 6, f"age 不对: {age2}"

    # now_ts 超出窗口 30 秒 → 空闲 → 0
    tps3, age3 = window_tps(pts, 10.0, now_ts=pts[-1].ts + 30)
    assert tps3 == 0.0, f"空闲后应该归 0，实际 {tps3}"
    assert 29 <= age3 <= 31, f"age 不对: {age3}"

    # 没有点 → 0
    assert window_tps([], 10.0, now_ts=100.0)[0] == 0.0, "空列表应返回 0"

    # 换任务：只看最后一个任务
    mixed = pts + [ProgressPoint(ts=100.0, task=2, n_gen=5, tg=99.0),
                   ProgressPoint(ts=103.0, task=2, n_gen=500, tg=99.0)]
    tps4, _ = window_tps(mixed, 10.0, now_ts=103.0)
    assert 160 <= tps4 <= 170, f"换任务后应只算新任务: {tps4}"

    return (f"窗口内 {tps} tok/s；5 秒后 {tps2}；30 秒后归 0；"
            f"换任务只算新的 {tps4}")


@check("collector live_tps 字段（空闲时必须是 0）")
def t_live_tps():
    import collector
    cfg = collector.load_config(CFG)
    d = collector.collect(cfg)
    for s in d.get("servers", []):
        assert "live_tps" in s, f"{s.get('name')} 没有 live_tps 字段"
        assert "busy" in s, f"{s.get('name')} 没有 busy 字段"
        assert s["live_tps"] >= 0, f"{s.get('name')} live_tps 是负数"
        # 空闲的服务，速度必须是 0
        if not s.get("busy"):
            assert s["live_tps"] == 0.0, \
                f"{s.get('name')} 空闲但 live_tps={s['live_tps']}，应该是 0"
    return "所有服务都有 live_tps/busy，空闲的确实是 0"


# ------------------------------------------------------------------ main
def main():
    print("=" * 68)
    print("本地模型监控 · 全功能自检")
    print("=" * 68)
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("t_") and callable(v) and getattr(v, "__name__", "")
             not in ("main",)]
    # 保持定义顺序
    order = [t_load_config, t_gpu, t_procs, t_server, t_parse, t_collect, t_sys,
             t_export, t_report_path, t_switch_guard, t_mutex, t_log,
             t_icon, t_tray_model, t_wake, t_window, t_live_tps,
             t_gui, t_floating, t_no_taskbar, t_floating_compact, t_float_lock]
    for fn in order:
        fn()
    # 统一销毁共享 Tk root —— 每个测试各自 destroy 会触发
    # "Tcl_AsyncDelete: async handler deleted by the wrong thread"
    tk_cleanup()
    ok = sum(1 for _, o, _ in _results if o)
    total = len(_results)
    print()
    for name, o, msg in _results:
        mark = "PASS" if o else "FAIL"
        print(f"[{mark}] {name}")
        if o:
            if VERBOSE or len(msg) < 200:
                print(f"        {msg}")
        else:
            print("        " + msg.replace("\n", "\n        ")[:900])
    print()
    print(f"结果: {ok}/{total} 通过")
    print("=" * 68)
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())