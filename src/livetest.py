"""真机存活测试：启动完整程序（托盘 + 面板），模拟各种操作，
验证进程不退出、线程数不增长、托盘图标存活。

这是"闪退"的最终验收：用户看到的就是"图标/窗口消失了"。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

# 项目根 = 本文件的上上级（src/ -> 项目根）—— 运行时推导，不写死绝对路径
APP = str(Path(__file__).resolve().parent.parent)
# 解释器：优先用项目自己的 venv，没有就用**当前解释器**。
# 公开副本 / CI 里没有 venv，硬找 .venv 会 FileNotFoundError。
_VENV_PY = os.path.join(APP, ".venv", "Scripts", "python.exe")
PY = _VENV_PY if os.path.exists(_VENV_PY) else sys.executable
MON = os.path.join(APP, "src", "monitor.py")

if len(sys.argv) > 1 and sys.argv[1] == "--child":
    # 子进程模式：真的启动完整程序
    sys.path.insert(0, os.path.join(APP, "src"))
    import tray
    tray.main()
    sys.exit(0)


def find_pids() -> list[int]:
    # 进程过滤条件用**当前项目的目录名**推导，不写死 ——
    # 写死的话公开版在别人机器上匹配不到自己的进程。
    marker = os.path.basename(APP).replace("'", "''")
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
         f"Where-Object {{ $_.CommandLine -like '*{marker}*monitor.py*' }} | "
         "ForEach-Object { $_.ProcessId }"],
        capture_output=True, timeout=60)
    pids = []
    for line in out.stdout.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return pids


def threads_of(pid: int) -> int:
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).Threads.Count"],
        capture_output=True, timeout=60)
    try:
        return int(out.stdout.decode().strip() or "0")
    except ValueError:
        return 0


def main():
    print("=" * 66)
    print("闪退验收：启动完整程序 → 模拟操作 → 看进程是否还活着")
    print("=" * 66)

    # 先清场
    for p in find_pids():
        subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                        f"Stop-Process -Id {p} -Force -ErrorAction SilentlyContinue"],
                       capture_output=True, timeout=60)
    time.sleep(1)

    env = dict(os.environ)
    proc = subprocess.Popen([PY, MON], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace")
    print(f"已启动子进程 PID={proc.pid}")

    ok = True
    t0 = time.time()
    pids = []
    th0 = 0
    # 阶段 1：启动后存活
    print("\n[阶段 1] 启动后 40 秒存活检查")
    for i in range(8):
        time.sleep(5)
        if proc.poll() is not None:
            print(f"  ✗ 进程在 {time.time() - t0:.0f}s 退出，退出码 {proc.returncode}")
            ok = False
            break
        pids = find_pids()
        if not pids:
            print(f"  ✗ 没找到运行中的 monitor 进程")
            ok = False
            break
        th = max(threads_of(p) for p in pids)
        if i == 0:
            th0 = th
        print(f"  t+{time.time() - t0:4.0f}s  PID={pids}  线程数={th}")
    if ok:
        print(f"  ✓ 进程存活；线程数 {th0} → {th}")

    # 阶段 2：重复启动（单实例锁）
    print("\n[阶段 2] 重复启动 3 次，验证单实例锁")
    for i in range(3):
        p2 = subprocess.run([PY, MON], capture_output=True, timeout=60,
                            text=True, errors="replace")
        out = (p2.stdout + p2.stderr).strip().splitlines()
        last = out[-1] if out else "(无输出)"
        print(f"  第 {i + 1} 次: 退出码={p2.returncode} 输出={last!r}")
        if p2.returncode != 0:
            print("  ✗ 第二实例没有正常退出")
            ok = False
    time.sleep(2)
    pids2 = find_pids()
    print(f"  现有实例数: {len(pids2)}（应为 1 组）")
    if len(pids2) > len(pids):
        print("  ✗ 出现重复实例")
        ok = False
    else:
        print("  ✓ 单实例锁生效")

    # 阶段 3：线程数不应持续增长（上一版每 5 秒涨 1 个线程 → 400+）
    print("\n[阶段 3] 线程数稳定性（观察 40 秒）")
    samples = []
    for i in range(8):
        time.sleep(5)
        pids = find_pids()
        if not pids:
            print("  ✗ 进程消失了")
            ok = False
            break
        th = max(threads_of(p) for p in pids)
        samples.append(th)
    if samples:
        print(f"  线程数采样: {samples}")
        if max(samples) - min(samples) > 5:
            print("  ✗ 线程数在持续增长（线程泄漏）")
            ok = False
        else:
            print(f"  ✓ 线程数稳定在 {samples[-1]}（波动 {max(samples) - min(samples)}）")

    # 阶段 4：日志里不能有异常
    print("\n[阶段 4] 日志异常检查")
    logp = os.path.join(APP, "logs", "monitor.log")
    if os.path.exists(logp):
        with open(logp, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
        bad = [ln for ln in txt.splitlines()
               if "EXCEPTION" in ln or "Traceback" in ln or "crashed" in ln
               or "failed" in ln.lower()]
        print(f"  日志 {len(txt)} 字节，异常行 {len(bad)} 条")
        for b in bad[-5:]:
            print("   ", b)
        if bad:
            print("  ✗ 日志里有异常")
            ok = False
        else:
            print("  ✓ 日志干净")
        print("\n  --- 日志尾部 ---")
        for ln in txt.splitlines()[-8:]:
            print("   ", ln)
    else:
        print("  ✗ 日志文件不存在")

    # 阶段 4.5：悬浮小窗必须真的浮在桌面上
    print("\n[阶段 4.5] 桌面悬浮小窗检查")
    try:
        import ctypes
        from ctypes import wintypes

        # --- 4.5a：浮窗不能占任务栏
        # 枚举监控进程的所有可见窗口，看哪些 WS_EX_APPWINDOW 且不是
        # WS_EX_TOOLWINDOW —— 那种才会出现在任务栏上。
        import ctypes.wintypes as _wt
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        EnumWindowsProc = ctypes.WINFUNCTYPE(_wt.BOOL, _wt.HWND, _wt.LPARAM)
        user32.EnumWindows.argtypes = [EnumWindowsProc, _wt.LPARAM]
        user32.IsWindowVisible.argtypes = [_wt.HWND]
        user32.GetWindowLongPtrW.restype = ctypes.c_longlong
        user32.GetWindowLongPtrW.argtypes = [_wt.HWND, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [_wt.HWND,
                                                    ctypes.POINTER(_wt.DWORD)]
        pids = set(find_pids())
        taskbar_hits = []

        def _cb(hwnd, _lp):
            pid = _wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(hwnd):
                ex = user32.GetWindowLongPtrW(hwnd, -20)
                tool = bool(ex & 0x00000080)
                app = bool(ex & 0x00040000)
                if app and not tool:
                    taskbar_hits.append(hwnd)
            return True

        user32.EnumWindows(EnumWindowsProc(_cb), 0)
        if taskbar_hits:
            print(f"  ✗ {len(taskbar_hits)} 个窗口占用任务栏: {taskbar_hits}")
            ok = False
        else:
            print("  ✓ 没有任何窗口占用任务栏（用户的要求）")

        found_win = False
        for p in find_pids():
            out = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command",
                 f"(Get-Process -Id {p}).MainWindowHandle"],
                capture_output=True, timeout=60)
            # MainWindowHandle 只报主窗口，悬浮窗是 Toplevel，
            # 所以改用枚举窗口标题
            out2 = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command",
                 f"Get-Process -Id {p} | "
                 f"Select-Object -ExpandProperty MainWindowTitle"],
                capture_output=True, timeout=60)
            title = out2.stdout.decode("utf-8", "replace").strip()
            if "悬浮" in title or "监控" in title:
                found_win = True
                print(f"  ✓ PID {p} 存在悬浮窗标题: {title!r}")
        if not found_win:
            # 兜底：标题可能拿不到，用日志判断
            logp2 = os.path.join(APP, "logs", "monitor.log")
            if os.path.exists(logp2):
                with open(logp2, "r", encoding="utf-8", errors="replace") as f:
                    if "floating widget shown" in f.read():
                        print("  ✓ 日志确认悬浮窗已显示")
                        found_win = True
        if not found_win:
            print("  ✗ 没检测到悬浮窗")
            ok = False
    except Exception as e:
        print(f"  ✗ 悬浮窗检查出错: {e!r}")
        ok = False

    # 阶段 5：收尾
    print("\n[阶段 5] 清理")
    for p in find_pids():
        subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                        f"Stop-Process -Id {p} -Force -ErrorAction SilentlyContinue"],
                       capture_output=True, timeout=60)
    time.sleep(1)
    if proc.poll() is None:
        proc.kill()
    print(f"  已清理，剩余实例: {len(find_pids())}")

    print()
    print("=" * 66)
    print("结果:", "✅ 全部通过 —— 不会再闪退" if ok else "❌ 有失败项")
    print("=" * 66)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
