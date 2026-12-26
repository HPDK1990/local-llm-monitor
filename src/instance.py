"""单实例锁 + 跨进程唤醒 + 日志 + 崩溃捕获。

四个职责：

1. **单实例锁**（Windows named mutex）
   第二次启动时检测到已有实例就不再开一个托盘。
   （用户每点一次桌面图标就多一个进程 + 一堆线程，这是旧版的老毛病。）

2. **跨进程唤醒**（Windows named event）
   已有实例在跑时，第二次启动不是默默退出，而是**把老实例的窗口叫醒**。
   否则用户双击桌面图标后啥也没发生，以为程序坏了。

3. **日志**
   stdout/stderr 重定向到文件 —— 隐藏启动时 stdout 是 NUL，不落盘等于没日志。

4. **崩溃捕获**
   faulthandler 抓 C 层崩溃，excepthook 抓未捕获异常。
   闪退必须留下痕迹，否则永远查不出原因。
"""
from __future__ import annotations

import ctypes
import faulthandler
import os
import sys
import threading
import traceback
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(ROOT, "logs")
LOG_FILE = os.path.join(LOG_DIR, "monitor.log")

MUTEX_NAME = "HermesLocalModelMonitor_v1"
SHOW_EVENT_NAME = "HermesLocalModelMonitorShowEvent_v1"
# 悬浮小窗自己的锁 —— 保证屏幕上永远只有一个悬浮窗
# （主程序和"只开悬浮窗"模式不能各开一个叠在一起）
FLOAT_MUTEX_NAME = "HermesLocalModelMonitor_FloatingWidget_v1"

_kernel32: Any = None

# 悬浮窗独立模式标记 —— 决定日志写哪个文件（见 setup_logging）
_FLOAT_ONLY = False


def set_float_only(flag: bool = True):
    """标记本进程是"只开悬浮窗"的独立进程。"""
    global _FLOAT_ONLY
    _FLOAT_ONLY = flag


def _k32():
    """返回配置好 64 位句柄类型的 kernel32。

    **必须显式设 restype/argtypes**：Windows 64 位下 HANDLE 是 64 位指针，
    ctypes 默认按 int 返回会截断成 32 位 → 后续 CloseHandle/SetEvent
    拿到错句柄 → 句柄泄漏或功能静默失效。
    """
    global _kernel32
    if _kernel32 is None:
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.CreateMutexW.restype = ctypes.c_void_p
        _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool,
                                           ctypes.c_wchar_p]
        _kernel32.CreateEventW.restype = ctypes.c_void_p
        _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool,
                                           ctypes.c_bool, ctypes.c_wchar_p]
        _kernel32.OpenEventW.restype = ctypes.c_void_p
        _kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_bool,
                                         ctypes.c_wchar_p]
        _kernel32.SetEvent.restype = ctypes.c_bool
        _kernel32.SetEvent.argtypes = [ctypes.c_void_p]
        _kernel32.ResetEvent.restype = ctypes.c_bool
        _kernel32.ResetEvent.argtypes = [ctypes.c_void_p]
        _kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        _kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        _kernel32.CloseHandle.restype = ctypes.c_bool
        _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    return _kernel32


def _log(msg: str) -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        import time
        path = LOG_FILE
        if _FLOAT_ONLY:
            path = os.path.join(LOG_DIR, "monitor-float.log")
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def setup_logging() -> None:
    """把 stdout/stderr 重定向到日志文件，并装上崩溃捕获。

    **每个进程写自己的日志文件** —— 主实例写 `monitor.log`，
    悬浮窗独立模式写 `monitor-float.log`。
    两个进程各开一个句柄写同一个文件，偏移各自独立 → 内容交错成乱码
    （之前实测到过 "er instance (ok=True), exiting" 这种半截行）。
    """
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = LOG_FILE
    if _FLOAT_ONLY:
        log_path = os.path.join(LOG_DIR, "monitor-float.log")
    try:
        # stdout/stderr 都指向日志文件，print() 就有落盘
        sys.stdout = open(log_path, "a", encoding="utf-8", errors="replace",
                          buffering=1, line_buffering=True)
        sys.stderr = sys.stdout
    except Exception:
        pass
    try:
        # faulthandler 抓 C 层崩溃（段错误 / 访问违例）
        fh = open(log_path, "a", encoding="utf-8", errors="replace")
        faulthandler.enable(fh, all_threads=True)
    except Exception:
        pass

    def _hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        _log("UNCAUGHT EXCEPTION:\n" + "".join(
            traceback.format_exception(exc_type, exc, tb)))
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:
            pass
        # 闪退时把状态写进日志，便于事后判断是哪个环节炸的
        _log("process is about to exit unexpectedly")

    sys.excepthook = _hook

    # threading.excepthook（Python 3.8+）：子线程异常默认只打印到 stderr
    def _thread_hook(args):
        _log("THREAD EXCEPTION in %s:\n%s" % (
            args.thread.name if args.thread else "?",
            "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback))))
    threading.excepthook = _thread_hook


def acquire_single_instance() -> bool:
    """拿到单实例锁。返回 False 表示已有实例在跑。"""
    global _mutex_handle
    try:
        k32 = _k32()
        handle = k32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            _log("CreateMutexW failed, assuming single instance")
            return True
        err = ctypes.get_last_error()
        if err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            _log("another instance already holds the mutex")
            return False
        _mutex_handle = handle
        return True
    except Exception as e:
        _log(f"single-instance check failed: {e!r}")
        return True


def acquire_float_widget() -> bool:
    """拿悬浮小窗的锁。返回 False 表示屏幕上已经有悬浮窗了。

    主程序和"只开悬浮窗"独立模式共用这把锁 —— 否则两个模式各开一个，
    屏幕上会叠着两个一模一样的小卡片。
    """
    global _float_handle
    try:
        k32 = _k32()
        handle = k32.CreateMutexW(None, False, FLOAT_MUTEX_NAME)
        if not handle:
            return True
        err = ctypes.get_last_error()
        if err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            _log("floating widget already shown by another process")
            return False
        _float_handle = handle
        return True
    except Exception as e:
        _log(f"float widget lock failed: {e!r}")
        return True


# ------------------------------------------------------------------ 跨进程唤醒

_show_event: Any = None


def start_show_watcher(on_show) -> bool:
    """创建 named event 并开一个守护线程等它。

    第二个实例调用 `notify_other_instance()` 就能让本实例弹出面板。
    返回 False 表示 event 创建失败（不影响主功能）。
    """
    global _show_event
    try:
        k32 = _k32()
        h = k32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
        if not h:
            _log("CreateEventW failed")
            return False
        _show_event = h

        def watcher():
            while True:
                r = k32.WaitForSingleObject(h, 500)
                if r == 0:  # WAIT_OBJECT_0
                    k32.ResetEvent(h)
                    _log("show event received -> showing window")
                    try:
                        on_show()
                    except Exception as e:
                        _log(f"show handler failed: {e!r}")

        threading.Thread(target=watcher, daemon=True, name="show-watcher").start()
        _log("show watcher started")
        return True
    except Exception as e:
        _log(f"start_show_watcher failed: {e!r}")
        return False


def notify_other_instance() -> bool:
    """通知已在运行的实例弹出面板。返回 True 表示通知成功。"""
    try:
        k32 = _k32()
        EVENT_MODIFY_STATE = 0x0002
        h = k32.OpenEventW(EVENT_MODIFY_STATE, False, SHOW_EVENT_NAME)
        if not h:
            _log("no other instance to notify")
            return False
        ok = k32.SetEvent(h)
        k32.CloseHandle(h)
        _log(f"notified other instance (ok={bool(ok)})")
        return bool(ok)
    except Exception as e:
        _log(f"notify_other_instance failed: {e!r}")
        return False


_mutex_handle: Any = None
_float_handle: Any = None


def log_event(msg: str) -> None:
    _log(msg)
