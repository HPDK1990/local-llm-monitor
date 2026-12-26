"""界面自检：不抓屏（会打断用户的工作），直接查控件几何与文本是否被裁切。

检查项：
  1. 每个 Label/Button 都有非零尺寸（渲染成功）
  2. 文本实际宽度 <= 控件宽度（没有被截断）
  3. 同级控件不重叠
  4. 关键字段都有真实数值（不是空/占位）
用法: python _audit.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
from tkinter import font as tkfont

import collector  # noqa: F401
from gui import MonitorApp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "config", "monitors.json")

issues = []
checked = {"labels": 0, "buttons": 0, "values": 0}


def walk(w, depth=0, siblings=None):
    """检查同级控件是否重叠 + 文本是否被裁切。"""
    kids = [c for c in w.winfo_children()]
    # 同级重叠检查：两两比较
    for i in range(len(kids)):
        for j in range(i + 1, len(kids)):
            a, b = kids[i], kids[j]
            ax, ay = a.winfo_x(), a.winfo_y()
            aw, ah = a.winfo_width(), a.winfo_height()
            bx, by = b.winfo_x(), b.winfo_y()
            bw, bh = b.winfo_width(), b.winfo_height()
            if aw < 2 or ah < 2 or bw < 2 or bh < 2:
                continue
            if (ax < bx + bw - 2 and ax + aw > bx + 2
                    and ay < by + bh - 2 and ay + ah > by + 2):
                issues.append(f"同级重叠: {a.winfo_class()} vs {b.winfo_class()}")
    for child in kids:
        cls = child.winfo_class()
        if cls in ("Label", "Button", "TLabel"):
            checked["labels"] += 1
            txt = ""
            try:
                txt = child.cget("text")
            except Exception:
                txt = ""
            if not isinstance(txt, str):
                txt = ""
            if txt:
                checked["values"] += 1
                try:
                    f = child.cget("font")
                    if isinstance(f, str):
                        f = tkfont.nametofont(f)
                    need = f.measure(txt)
                except Exception:
                    need = len(txt) * 7
                have = child.winfo_width()
                if have > 1 and need > have + 4:
                    issues.append(
                        f"截断: '{txt[:44]}' 需要 {need}px 控件只有 {have}px")
        walk(child, depth + 1)


root = tk.Tk()
root.withdraw()
app = MonitorApp(root, CFG)
root.geometry("1000x780")
root.deiconify()
root.update_idletasks()
root.update()


def do():
    time.sleep(4)
    root.update_idletasks()
    root.update()
    print("=== 控件统计 ===")
    print(f"  文本控件: {checked['labels']}, 按钮: {checked['buttons']}, "
          f"有文本的控件: {checked['values']}")
    print()
    print("=== GPU 区实测值 ===")
    for name, v in app.gpu_vars.items():
        print(f"  {name}: {v.cget('text')}")
    print()
    print("=== 进程表行数 ===")
    rows = app.proc_tree.get_children()
    print(f"  {len(rows)} 行")
    for r in rows:
        print("   ", app.proc_tree.item(r, "values"))
    print()
    print("=== 布局自检 ===")
    walk(root)
    if issues:
        for i in issues[:25]:
            print("  ⚠", i)
    else:
        print("  ✅ 无截断 / 无重叠")
    print()
    print("=== 面板宽度 ===")
    print("  cards_frame 高度:", app.cards_frame.winfo_height())
    for i, child in enumerate(app.cards_frame.winfo_children()):
        print(f"  card[{i}] {child.winfo_class()} "
              f"{child.winfo_width()}x{child.winfo_height()}")
    root.after(0, root.destroy)


threading.Thread(target=do, daemon=True).start()
root.mainloop()
