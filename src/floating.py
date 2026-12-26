"""桌面悬浮小窗（桌宠式）：置顶、无边框、不占任务栏、奶白半透明。

用户的原话（2026-12-26，三轮迭代）：
> 1. "我额外需要一个桌面小图标。就是类似桌宠那种，悬浮在最上层，
>     简要显示本地模型情况和GPU情况的东西。"
> 2. "小窗口再做个缩减版，只保留模型状态、10S均token、GPU利用率和功率。"
> 3. "小窗口还是太宽了，宽度减少一半以上。背景换成半透明的。"
> 4. "背景弄成奶白色半透明。再透明一些。再窄一半的宽度，
>     比如正在使用的模型的名字可以精简不要，生成中/空闲那个状态要保留，
>     显存长条显示可以不要，左上角的本地模型监控那几个字也可以不要。
>     tok/S和GPU %这两个关键参数放大些。"

**这是独立于托盘图标的东西**：
- 托盘图标 = 藏在右下角通知区，**看不到**，要展开 `^` 才找得到
- 悬浮小窗 = **直接浮在桌面上**，一眼就能看到状态

## 两种尺寸

| 模式 | 尺寸 | 内容 |
|---|---|---|
| `full` 完整版 | 140×112 | 状态词 / 速度+GPU（放大）/ 上下文 / 功率+温度 |
| `compact` 精简版 | 76×92 | 状态词 / 速度+GPU（放大）|

用户第 4 轮的要求（精简版）：
- **去掉模型名**（"正在使用的模型的名字可以精简不要"）
- **保留 生成中/空闲 状态**
- **去掉显存长条**
- **去掉左上角"本地模型监控"标题**
- **tok/s 和 GPU % 放大**

## 为什么不是 52px

用户说「再窄一半」（104 → 52）。但实测（Microsoft YaHei UI）：
```
15pt bold "66.9" = 42px   ← 光一个数字就 42px
```
52px 减去左右内边距只剩 ~38px 净宽，**放不下放大的 tok/s**。
而用户同时要求「tok/S和GPU %这两个关键参数放大些」—— 两条要求冲突。

取舍：**宽度优先砍到能塞下放大数字的极限（76px）**，
两个关键参数用 16pt bold（比原来的 15pt 还大）。

完整版同理：272 → 140（正好减半），第一行去掉标题后空间腾出来给放大的数字。

技术要点：
1. `overrideredirect(True)` —— 去掉标题栏和边框（桌宠没有窗框）
2. `attributes("-topmost", True)` —— 置顶
3. `attributes("-toolwindow", True)` —— **不在任务栏出现**（Windows 专有）
4. `attributes("-transparentcolor", KEY)` —— 卡片以外透明
5. `attributes("-alpha", A)` —— 整体半透明（奶白底）
6. 用 **Toplevel** 而不是第二个 `tk.Tk()` —— 一个进程只能有一个 Tk 解释器
7. 可拖动，位置存到 `config/floating.json`（两种模式各存一份）
8. 双击 = 打开详细面板；右键 = 菜单

**线程模型**：采集在后台线程，UI 更新全部在 Tk 线程。
本模块的 `update()` 只能在 Tk 线程调用。
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
import tkinter.font as tkfont

from gui import BG2, FG, GREEN, MUTED, RED, YELLOW, fmt_size, fmt_tps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.path.join(ROOT, "config", "floating.json")

# 透明色键：用一个绝不会被画到卡片上的颜色
TRANSPARENT_KEY = "#FF00FE"

F = "Microsoft YaHei UI"

# ---- 奶白色系配色（用户第 4 轮："背景弄成奶白色半透明"）
CREAM_BG = "#fdf6e8"       # 奶白卡片底
CREAM_EDGE = "#e2d5b8"    # 奶白描边
INK = "#3d3427"            # 深棕墨色（主文字，在奶白上对比度够）
INK_SOFT = "#8a7d67"      # 淡棕灰（次要文字）
ON_CREAM = {
    "green": "#16a34a",
    "yellow": "#c2870b",
    "red": "#dc2626",
    "muted": "#a99a80",
}

# ---- 尺寸表：模式 → (宽, 高, 内边距, 圆角, 透明度)
#
# 用户第 4 轮：「背景弄成奶白色半透明。再透明一些。再窄一半的宽度」
# 用户第 5 轮：「透明度有些太透了，改回去一些」
#
# 完整版 272 → 140（正好减半）
# 精简版 104 → 68（再减 35%）
#
# 高度 96 → 118：用户第 6 轮要求「上下文占有率那百分比要放到 tok/s 下面一行，
# 并写上是什么的百分比」——多一行 7pt 字，96px 装不下。
# 宽度保持 68px（用户的核心诉求是「窄」，加高不影响）。
#
# alpha 演进：0.88 → 0.82 → 0.72（太透）→ **0.82**（改回来一些）
#
# 为什么不是 52px：
# 实测 16pt bold 的 "66.9" = 45px，"100" = 39px，
# 再加左右内边距 16px，净宽至少 61px。
# 用户同时要求「tok/S和GPU %这两个关键参数放大些」——
# 52px 和「放大」这两条冲突，取能塞下放大数字的极限。
#
# 关键手法：**垂直堆叠**。数字和角标分两行，
# 窗口宽度只受「最宽的单个元素」限制，而不是「数字 + 角标之和」。
# 这样 "66.9" 和 "tok/s" 各占一行，两行都是 45px / 19px，取 45px。
LAYOUTS = {
    "full":    {"w": 140, "h": 112, "pad": 10, "r": 9, "alpha": 0.82},
    "compact": {"w": 68,  "h": 118, "pad": 8,  "r": 8, "alpha": 0.82},
}


def short_model_name(name: str) -> str:
    """把模型名缩成适合窄窗的短名（完整版仍可能用到）。

    用户第 4 轮说「正在使用的模型的名字可以精简不要」——
    精简版直接不显示模型名，这个函数留给完整版做超长名兜底。
    """
    name = (name or "").strip()
    if not name:
        return "?"
    parts = name.split()
    if len(parts) == 1:
        return parts[0]
    tail = parts[-1]
    if any(ch.isdigit() for ch in tail) and tail not in ("1", "2", "3"):
        return f"{parts[0]} {tail}"
    return parts[0]


class FloatingWidget:
    """桌面悬浮小窗。

    用法：
        fw = FloatingWidget(parent_root, mode="compact", ...)
        fw.update(data)          # Tk 线程调用
        fw.show()
    """

    def __init__(self, parent=None, on_open_panel=None, on_quit=None,
                 mode: str = "full"):
        self.parent = parent
        self.on_open_panel = on_open_panel
        self.on_quit = on_quit
        self.mode = mode if mode in LAYOUTS else "full"
        lay = LAYOUTS[self.mode]
        self.W = lay["w"]
        self.H = lay["h"]
        self.PAD = lay["pad"]
        self.R = lay["r"]
        self.alpha = float(lay.get("alpha", 1.0))
        self.compact = self.mode == "compact"

        self.win: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self._drag: dict[str, int] = {}
        self._pos = self._load_pos()
        self._x, self._y = self._pos if self._pos else (0, 0)

    # ------------------------------------------------------------ 位置持久化
    def _pos_file(self) -> str:
        # 两种模式各存一份位置
        base, ext = os.path.splitext(CFG_PATH)
        if self.mode == "full":
            return CFG_PATH
        return f"{base}-{self.mode}{ext}"

    def _load_pos(self) -> tuple[int, int] | None:
        try:
            with open(self._pos_file(), "r", encoding="utf-8") as f:
                d = json.load(f)
            return int(d["x"]), int(d["y"])
        except Exception:
            return None

    def _save_pos(self):
        try:
            p = self._pos_file()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"x": self._x, "y": self._y}, f)
        except Exception:
            pass

    # ------------------------------------------------------------ 构建
    @staticmethod
    def _rounded_rect_points(x0: int, y0: int, x1: int, y1: int,
                             r: int) -> list[float]:
        """算圆角矩形的路径点（四段圆弧 + 四条直边）。

        不用 `create_polygon(smooth=True)` —— Tk 的 smooth 会把**所有**顶点
        都连成贝塞尔曲线，直边会鼓起来。手动算点最准。
        """
        import math
        pts: list[float] = []
        corners = [
            (x1 - r, y1 - r, 0, 90),      # 右下
            (x0 + r, y1 - r, 90, 180),    # 左下
            (x0 + r, y0 + r, 180, 270),   # 左上
            (x1 - r, y0 + r, 270, 360),   # 右上
        ]
        steps = 8
        for cx, cy, a0, a1 in corners:
            for i in range(steps + 1):
                a = math.radians(a0 + (a1 - a0) * i / steps)
                pts.extend([cx + r * math.cos(a), cy + r * math.sin(a)])
        return pts

    def _rounded_card(self, c: tk.Canvas):
        """用手动路径画圆角矩形（奶白底）。"""
        pts = self._rounded_rect_points(1, 1, self.W - 2, self.H - 2, self.R)
        c.create_polygon(pts, fill=CREAM_BG, outline=CREAM_EDGE, width=1,
                         tags="card")

    def _build(self):
        w = tk.Toplevel(self.parent) if self.parent is not None else tk.Tk()
        self.win = w
        w.title("本地模型 · 悬浮监控")
        w.overrideredirect(True)          # 无边框无标题栏
        w.attributes("-topmost", True)     # 置顶
        try:
            w.attributes("-toolwindow", True)   # 不在任务栏出现
        except Exception:
            pass
        try:
            w.attributes("-transparentcolor", TRANSPARENT_KEY)
        except Exception:
            pass
        w.configure(bg=TRANSPARENT_KEY)
        w.geometry(f"{self.W}x{self.H}")

        # 半透明。用户第 3、4 轮："背景换成半透明的" / "奶白色半透明，再透明一些"
        #
        # Windows 上 `-alpha` 和 `-transparentcolor` **可以共存**：
        #   -transparentcolor 让卡片以外的区域完全透明（抠掉）
        #   -alpha 让整个窗口（含卡片）半透明，能看见底下的桌面
        # 实测两者同时设置 OK，不会互相覆盖。
        try:
            w.attributes("-alpha", self.alpha)
        except Exception:
            pass

        c = tk.Canvas(w, width=self.W, height=self.H, bg=TRANSPARENT_KEY,
                      highlightthickness=0, bd=0)
        c.pack(fill="both", expand=True)
        self.canvas = c

        self._rounded_card(c)

        if self.compact:
            self._build_compact(c)
        else:
            self._build_full(c)

        # ---- 交互
        w.bind("<ButtonPress-1>", self._on_press)
        w.bind("<B1-Motion>", self._on_drag)
        w.bind("<ButtonRelease-1>", self._on_release)
        w.bind("<Double-Button-1>", self._on_double)
        w.bind("<Button-3>", self._on_menu)
        w.bind("<Escape>", lambda e: self.hide())

        self._place()
        return w

    # ------------------------------------------------- 完整版布局
    def _build_full(self, c: tk.Canvas):
        """完整版 140×112。

        用户第 4 轮：「左上角的本地模型监控那几个字也可以不要」
        → 第 1 行不画标题，直接放状态词 + 状态点。
        「显存长条显示可以不要」→ 不画显存条。
        「tok/S和GPU %这两个关键参数放大些」→ 16pt bold。
        """
        W, H, PAD = self.W, self.H, self.PAD

        # 第 1 行：状态点 + 状态词（生成中/空闲 / 功耗墙等）
        self._dot = c.create_oval(PAD, 10, PAD + 8, 18, fill=ON_CREAM["green"],
                                  outline="", tags="t")
        self.t_state = c.create_text(PAD + 14, 14, text="--", anchor="w",
                                      fill=INK, font=(F, 9, "bold"), tags="t")

        # 第 2 行：速度（大号）+ 单位角标
        self._font_speed = tkfont.Font(family=F, size=16, weight="bold")
        self.t_speed = c.create_text(PAD, 40, text="0", anchor="w",
                                     fill=ON_CREAM["green"],
                                     font=self._font_speed, tags="t")
        self.t_speed_unit = c.create_text(PAD, 46, text="tok/s",
                                          anchor="w", fill=INK_SOFT,
                                          font=(F, 7), tags="t")
        # 第 3 行：GPU 利用率（大号）+ 角标
        self._font_gpu = tkfont.Font(family=F, size=16, weight="bold")
        self.t_gpu = c.create_text(PAD, 74, text="--", anchor="w",
                                   fill=INK, font=self._font_gpu, tags="t")
        self.t_gpu_unit = c.create_text(PAD, 80, text="GPU %",
                                         anchor="w", fill=INK_SOFT,
                                         font=(F, 7), tags="t")

        # 第 4 行：功耗 + 温度（次要信息，小字）
        self.t_gpu_r = c.create_text(PAD, H - 14, text="", anchor="w",
                                     fill=INK_SOFT, font=(F, 7), tags="t")

        # 上下文（生成中才有）
        self.t_ctx = c.create_text(W - PAD, H - 14, text="", anchor="e",
                                   fill=INK_SOFT, font=(F, 7), tags="t")

    # ------------------------------------------------- 精简版布局
    def _build_compact(self, c: tk.Canvas):
        """精简版 68×96。

        用户第 4 轮的全部要求：
        - 「正在使用的模型的名字可以精简不要」→ **不画模型名**
        - 「生成中/空闲那个状态要保留」→ 第 1 行状态词
        - 「显存长条显示可以不要」→ 不画显存条（本来精简版就没有）
        - 「左上角的本地模型监控那几个字也可以不要」→ 不画标题
        - 「tok/S和GPU %这两个关键参数放大些」→ 16pt bold

        用户第 5 轮追加：
        - 「功耗、温度、上下文占用率这些还是需要显示，可以小字显示」

        用户第 6 轮追加：
        - 「上下文占有率那百分比要放到 tok/s 下面一行，
          并写上是什么的百分比，要不看不明白」
          → 独立一行：`上下文 27%`（7pt），位置在 tok/s 下面

        **垂直堆叠**是关键：数字和单位各占一行。
        宽度只受最宽的单个元素限制（16pt 的 "66.9" = 45px），
        而不是「数字 + 单位」之和（45 + 19 = 64px）。

          ● 生成中
          66.9
          tok/s
          上下文 27%
          92
          GPU %
          222W 50°C
        """
        W, H, PAD = self.W, self.H, self.PAD

        # 第 1 行：状态点 + 状态词（生成中/空闲）
        self._dot = c.create_oval(PAD, 9, PAD + 8, 17, fill=ON_CREAM["green"],
                                  outline="", tags="t")
        self.t_state = c.create_text(PAD + 14, 13, text="--", anchor="w",
                                      fill=INK, font=(F, 9, "bold"), tags="t")

        # 第 2 行：速度数字（大号，16pt）
        self._font_speed = tkfont.Font(family=F, size=16, weight="bold")
        self.t_speed = c.create_text(PAD, 34, text="0", anchor="w",
                                     fill=ON_CREAM["green"],
                                     font=self._font_speed, tags="t")

        # 第 3 行：tok/s 单位（小号，独占一行）
        self.t_speed_unit = c.create_text(PAD, 48, text="tok/s",
                                          anchor="w", fill=INK_SOFT,
                                          font=(F, 7), tags="t")

        # 第 4 行：上下文占用率（用户第 6 轮：在 tok/s 下面一行，写明是什么）
        # 7pt 的 "上下文 27%" 约 42px，放得下 68-16=52px
        self.t_ctx = c.create_text(PAD, 60, text="", anchor="w",
                                    fill=INK_SOFT, font=(F, 7), tags="t")

        # 第 5 行：GPU 利用率数字（大号，16pt）
        self._font_gpu = tkfont.Font(family=F, size=16, weight="bold")
        self.t_gpu = c.create_text(PAD, 79, text="--", anchor="w",
                                   fill=INK, font=self._font_gpu, tags="t")

        # 第 6 行：GPU % 角标（小号，独占一行）
        self.t_gpu_unit = c.create_text(PAD, 93, text="GPU %",
                                         anchor="w", fill=INK_SOFT,
                                         font=(F, 7), tags="t")

        # 第 7 行：功耗 + 温度（小字 6pt）
        self.t_meta = c.create_text(PAD, H - 8, text="", anchor="w",
                                    fill=INK_SOFT, font=(F, 6), tags="t")

    def _place(self):
        """放到保存的位置；没保存过就放右下角工作区上方。"""
        w = self.win
        if self._pos:
            x, y = self._pos
        else:
            x = w.winfo_screenwidth() - self.W - 30
            y = w.winfo_screenheight() - self.H - 90
        # 显示器换了 / 分辨率变了的话，别跑到屏幕外
        sw = w.winfo_screenwidth()
        sh = w.winfo_screenheight()
        x = max(0, min(x, sw - self.W - 10))
        y = max(0, min(y, sh - self.H - 60))
        self._x, self._y = x, y
        w.geometry(f"+{x}+{y}")

    # ------------------------------------------------------------ 拖动
    def _on_press(self, e):
        self._drag["x"] = e.x_root - self._x
        self._drag["y"] = e.y_root - self._y

    def _on_drag(self, e):
        if "x" not in self._drag:
            return
        self._x = e.x_root - self._drag["x"]
        self._y = e.y_root - self._drag["y"]
        try:
            self.win.geometry(f"+{self._x}+{self._y}")
        except tk.TclError:
            pass

    def _on_release(self, e):
        if "x" in self._drag:
            self._save_pos()
            self._drag.clear()

    def _on_double(self, e):
        if self.on_open_panel:
            try:
                self.on_open_panel()
            except Exception:
                pass

    def _on_menu(self, e):
        m = tk.Menu(self.win, tearoff=0, bg="#fdf6e8", fg=INK,
                    activebackground="#f0e3c8", activeforeground=INK)
        m.add_command(label="打开详细面板",
                      command=lambda: self.on_open_panel() if self.on_open_panel else None)
        m.add_command(label="隐藏悬浮小窗", command=self.hide)
        m.add_separator()
        m.add_command(label="退出监控",
                      command=lambda: self.on_quit() if self.on_quit else None)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                m.grab_release()
            except Exception:
                pass

    # ------------------------------------------------------------ 更新内容
    def update(self, d: dict[str, Any]):
        """用一份采集结果刷新小窗。必须在 Tk 线程调用。"""
        if self.canvas is None:
            return
        c = self.canvas
        try:
            g = d.get("gpu", {})
            servers = d.get("servers", [])

            # ---- GPU 健康度（只影响状态点的颜色）
            accent_key = "green"
            if g.get("available"):
                if g.get("thermal_throttle"):
                    accent_key = "red"
                elif g.get("power_capped"):
                    accent_key = "yellow"
            if any(not s.get("online") for s in servers) and accent_key == "green":
                accent_key = "yellow"
            accent = ON_CREAM[accent_key]
            c.itemconfigure(self._dot, fill=accent)

            # ---- 模型 + 速度
            online = [s for s in servers if s.get("online")]
            if online:
                s = online[0]
                name = s.get("name") or "?"
                slot = (s.get("slots") or [{}])[0]
                busy = bool(s.get("busy", slot.get("processing")))

                # 速度用**滑动窗口**（10 秒平均），不是历史任务平均。
                # 空闲 → 0。用户的原话："空闲了就是 0，不要还显示上次任务的 68.5"
                tps = s.get("live_tps")
                tps = float(tps) if tps is not None else 0.0

                # 第 1 行状态词：生成中 / 空闲（用户要求保留）
                state_txt = "生成中" if busy else "空闲"
                c.itemconfigure(self.t_state, text=state_txt,
                                fill=INK if busy else INK_SOFT)

                # 速度：空闲一律 0
                if busy:
                    if tps >= 80:
                        scol = ON_CREAM["green"]
                    elif tps >= 45:
                        scol = ON_CREAM["yellow"]
                    else:
                        scol = ON_CREAM["red"]
                    speed_txt = f"{fmt_tps(tps)}"
                else:
                    scol = ON_CREAM["muted"]
                    speed_txt = "0"
                c.itemconfigure(self.t_speed, text=speed_txt, fill=scol)

                # 完整版：单位角标紧跟数字（140px 宽放得下 "66.9"+"tok/s"）
                # 精简版：单位在下一行，垂直堆叠（68px 放不下同行）
                if not self.compact:
                    try:
                        w_px = self._font_speed.measure(speed_txt)
                    except Exception:
                        w_px = 40
                    c.itemconfigure(self.t_speed_unit, text="tok/s",
                                    fill=INK_SOFT)
                    c.coords(self.t_speed_unit, self.PAD + w_px + 5, 46)

                # GPU 利用率（大号）。精简版用垂直堆叠，角标在下一行，
                # 所以 % 号不跟着数字（不然 16pt 的 "100" + "%" 会超宽）。
                if g.get("available"):
                    util = int(g.get("util_pct", 0))
                    gpu_txt = f"{util}" if self.compact else f"{util}%"
                    gcol = (ON_CREAM["green"] if util >= 90 else INK)
                else:
                    gpu_txt = "--"
                    gcol = INK_SOFT
                c.itemconfigure(self.t_gpu, text=gpu_txt, fill=gcol)

                c.itemconfigure(self.t_gpu_unit, text="GPU %", fill=INK_SOFT)
                if not self.compact:
                    try:
                        gw = self._font_gpu.measure(gpu_txt)
                    except Exception:
                        gw = 40
                    c.coords(self.t_gpu_unit, self.PAD + gw + 5, 80)

                # ---- 功耗 + 温度 + 上下文占用（用户第 5/6 轮）
                parts: list[str] = []
                if g.get("available"):
                    parts.append(f"{g['power_w']:.0f}W")
                    parts.append(f"{g['temp_c']:.0f}°C")
                # 上下文占用：只有生成中才有意义。
                #
                # /slots 三个字段的实测含义（写探针连续采样 14 次得出）：
                #   n_prompt_tokens        = 本次 prompt + 已生成 token 数（350 → 2095 一直涨）
                #   n_prompt_tokens_processed = 已灌进 KV 的 prompt 部分（实测恒为 33）
                #   n_prompt_tokens_cache  = 命中前缀缓存的部分（实测恒为 145）
                # → **KV 真实驻留 = processed + cache**（33+145=178，系统 prompt 那部分）
                #   n_prompt_tokens 是「本轮要送多少」，不是「已经占了多少」。
                ctx_pct = None
                if busy:
                    used = (slot.get("n_prompt_processed") or 0) + \
                        (slot.get("n_prompt_cache") or 0)
                    nctx = slot.get("n_ctx") or 1
                    ctx_pct = used / max(nctx, 1) * 100
                meta_txt = " ".join(parts)

                if self.compact:
                    # 精简版：功耗+温度一行；上下文单独一行（用户第 6 轮：
                    # 「放在 tok/s 下面一行，并写上是什么的百分比」）
                    c.itemconfigure(self.t_meta, text=meta_txt, fill=INK_SOFT)
                    if ctx_pct is not None:
                        c.itemconfigure(self.t_ctx,
                                        text=f"上下文 {ctx_pct:.0f}%",
                                        fill=INK_SOFT)
                    else:
                        c.itemconfigure(self.t_ctx, text="", fill=INK_SOFT)
                else:
                    # 完整版：功耗+温度在左下，上下文百分比在右下
                    if g.get("available"):
                        c.itemconfigure(self.t_gpu_r, text=(
                            f"{g['power_w']:.0f}W · {g['temp_c']:.0f}°C"),
                            fill=INK_SOFT)
                    else:
                        c.itemconfigure(self.t_gpu_r, text="", fill=INK_SOFT)
                    if ctx_pct is not None:
                        c.itemconfigure(self.t_ctx, text=f"上下文 {ctx_pct:.0f}%",
                                        fill=INK_SOFT)
                    else:
                        c.itemconfigure(self.t_ctx, text="", fill=INK_SOFT)
            else:
                c.itemconfigure(self.t_state, text="离线", fill=ON_CREAM["red"])
                c.itemconfigure(self.t_speed, text="0", fill=ON_CREAM["muted"])
                c.itemconfigure(self.t_speed_unit, text="tok/s", fill=INK_SOFT)
                c.itemconfigure(self.t_gpu, text="--", fill=INK_SOFT)
                c.itemconfigure(self.t_gpu_unit, text="GPU %", fill=INK_SOFT)
                if self.compact:
                    c.itemconfigure(self.t_meta, text="", fill=INK_SOFT)
                    c.itemconfigure(self.t_ctx, text="", fill=INK_SOFT)
                else:
                    c.itemconfigure(self.t_ctx, text="", fill=INK_SOFT)
                    c.itemconfigure(self.t_gpu_r, text="", fill=INK_SOFT)
        except tk.TclError:
            return
        except Exception as e:
            print("floating update failed:", e)

    # ------------------------------------------------------------ 显示 / 隐藏
    def show(self):
        if self.win is None:
            self._build()
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.attributes("-topmost", True)
            # 半透明：deiconify 之后要重新设一次 alpha，
            # 否则某些情况下会退回不透明
            self.win.attributes("-alpha", self.alpha)
        except tk.TclError:
            pass

    def hide(self):
        if self.win is None:
            return
        try:
            self.win.withdraw()
        except tk.TclError:
            pass

    def toggle(self):
        if self.is_visible():
            self.hide()
        else:
            self.show()

    def is_visible(self) -> bool:
        if self.win is None:
            return False
        try:
            return self.win.state() == "normal"
        except tk.TclError:
            return False

    def set_pos(self, x: int, y: int):
        self._x, self._y = x, y
        if self.win is not None:
            try:
                self.win.geometry(f"+{x}+{y}")
            except tk.TclError:
                pass
