# local-llm-monitor — 桌面上的本地大模型监控小窗

```
   你在等本地大模型生成
   │
   ▼
   ┌────────────────┐
   │ ● 生成中       │   68×118 的奶白半透明卡片
   │ 71.6           │   浮在桌面最上层，不占任务栏
   │ tok/s          │
   │ 上下文 27%     │
   │ 93             │
   │ GPU %          │
   │ 222W 70°C      │
   └────────────────┘
```

一句话说完：本地模型跑在 llama.cpp 上时，这个小窗让你**瞄一眼就知道它在不在跑、跑多快、GPU 吃满没有**，不用翻终端日志、不用开任务管理器。

[快速开始](#快速开始) · [两种尺寸](#两种尺寸) · [配置](#配置) · [它怎么算速度](#它怎么算速度) · [开发](#开发)

---

## 它解决什么问题

本地大模型跑起来之后，你真正想知道的是三件事：

| 问题 | 之前怎么看 | 现在 |
|---|---|---|
| 它在跑吗 | 终端里翻 stderr | 小窗第一行：`生成中` / `空闲` |
| 跑多快 | 找 `print_timing` 那几行 | `71.6 tok/s`（10 秒滑动平均）|
| GPU 吃满没 | 任务管理器 | `93 GPU %` · `222W 70°C` |

**不用等它跑完才知道卡住了** —— 上下文占用率那一行直接告诉你还剩多少空间。

## 快速开始

**前置**：Windows 10/11、Python 3.10+、一个在跑的 llama.cpp 服务。

```bash
git clone https://github.com/HPDK1990/local-llm-monitor.git
cd local-llm-monitor
```

### 1. 建环境

双击 `install-first.bat`，或手动：

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe pystray pillow psutil requests
```

### 2. 部署

双击 `deploy.bat`，或手动：

```bash
.venv\Scripts\python.exe src\make_shortcuts.py
```

桌面会出现三个快捷方式：

| 快捷方式 | 行为 |
|---|---|
| `本地模型监控.lnk` | 完整程序：托盘 + 详细面板 + 悬浮小窗 |
| `本地模型悬浮窗.lnk` | 只开悬浮小窗（完整版 140×112） |
| `本地模型精简浮窗.lnk` | 只开悬浮小窗（精简版 68×118） |

同时把 `start-monitor-hidden.vbs` 注册进 Windows 启动项（开机自启，**无控制台窗口**）。

### 3. 配监控目标

编辑 `config/monitors.json`：

```json
{
  "servers": [
    {
      "name": "My Local Model",
      "port": 14321,
      "url": "http://127.0.0.1:14321",
      "log_glob": "*-server.log.err",
      "enabled": true
    }
  ]
}
```

`log_glob` 会在常见模型目录（`E:/models`、`D:/models`、`~/models`）里找匹配的文件。也可以用环境变量：

| 环境变量 | 作用 |
|---|---|
| `LLM_MODEL_DIR` | 模型目录（日志搜索起点）|
| `LLM_SERVER_LOG` | 直接指定 llama-server 的 stderr 日志 |
| `LLM_SWITCH_SCRIPT` | 「切换本地模型」脚本路径（可选）|

### 4. 跑

```bash
.venv\Scripts\python.exe src\monitor.py             # 完整程序
.venv\Scripts\python.exe src\monitor.py --floating  # 只开悬浮小窗
.venv\Scripts\python.exe src\monitor.py --cli       # 命令行输出一次（调试）
```

## 两种尺寸

| 模式 | 尺寸 | 显示内容 |
|---|---|---|
| `compact` 精简版 | **68×118** | 状态 / 速度 / 上下文% / GPU% / 功耗+温度 |
| `full` 完整版 | **140×112** | 精简版全部 + 上下文明细 + 显存条 |

托盘图标右键菜单里能直接切，不用改文件。改 `config/monitors.json` 的 `floating.mode` 也行。

**交互**：拖动即移动（位置会记住）· 双击打开详细面板 · 右键出菜单 · 关闭按钮收进托盘而不是退出。

## 配置

`config/monitors.json`：

| 键 | 默认 | 说明 |
|---|---|---|
| `refresh_seconds` | 2.0 | 采样间隔（秒）|
| `speed_window_seconds` | 10.0 | 速度滑动窗口（秒）|
| `log_tail_bytes` | 262144 | 每次读日志尾部多少字节 |
| `floating.mode` | `full` | `full` = 140×112，`compact` = 68×118 |
| `floating.enabled` | true | 是否显示悬浮小窗 |
| `servers[].enabled` | true | 是否监控该服务 |
| `servers[].log_glob` | — | 日志文件名通配 |

## 它怎么算速度

llama.cpp 的 `print_timing` **只写在 stderr**，不在普通日志里。所以：

1. 读日志尾部的 `n_gen` / `tg` 进度行（每 3 秒一条）
2. 用行首的进程内时间戳（`MIN.SEC.MS.US`）算窗口内的 Δtoken / Δtime
3. 窗口相对**现在**，不是相对最后一个进度点 —— 否则空闲半小时后还显示旧速度
4. 空闲判定以 `/slots` 的 `is_processing` 为准，空闲一律 `0 tok/s`

**上下文占用率**用 `n_prompt_tokens_processed + n_prompt_tokens_cache`（真实 KV 驻留），不是 `n_prompt_tokens`（那是「本轮要送多少」）。

## 开发

```bash
.venv\Scripts\python.exe src\selftest.py   # 22 项功能自检
.venv\Scripts\python.exe src\livetest.py   # 真机存活测试（起真进程看会不会崩）
```

或双击 `run-selftest.bat` 跑两步。

### 目录

```
src/
  monitor.py      入口：--cli / --floating / --floating --compact
  collector.py    只读采集（进程 / GPU / HTTP / 日志解析 / 滑动窗口）
  floating.py     悬浮小窗
  tray.py         托盘图标 + 悬浮窗装配
  gui.py          详细面板
  instance.py     单实例锁 + 跨进程唤醒 + 日志分流
  paths.py        路径解析（全部运行时推导）
  actions.py      受控写操作（必须用户在界面上点按钮才触发）
scripts/
  export_public.py     脱敏导出
  audit_publish.py     上架前敏感信息审计
  clone_acceptance.py  克隆验收（推送前跑）
```

## 设计约束

几条踩过坑之后定下来的规矩，改代码前值得看一眼：

- **采集层严格只读** —— `collector.py` 绝不 kill/start/restart 任何进程。写操作只在 `actions.py`，且必须用户在界面上显式点击才触发。
- **浮窗必须是主窗口的 `Toplevel` 子窗** —— 一个进程只有一个 Tk 解释器，第二个 `tk.Tk()` 会搞坏第一个的 `mainloop`。
- **`-alpha` 与 `-transparentcolor` 在 Windows 上可共存** —— 前者让整窗半透明，后者把卡片以外抠成全透明。`deiconify()` 后要重设一次 alpha。
- **圆角矩形不要用 `create_polygon(smooth=True)`** —— Tk 的 smooth 会把所有顶点连成贝塞尔曲线，直边会鼓起来。手动算圆弧点。
- **速度是滑动窗口不是累计值** —— 见上面「它怎么算速度」。
- **上下文占用率用 `processed + cache`** —— `n_prompt_tokens` 是「本轮要送多少」，不是「已经占了多少」。
- **关闭按钮是 `withdraw()` 不是 `destroy()`** —— 后者会让 mainloop 返回、进程结束，托盘图标消失，看起来像闪退。

## 许可

MIT —— 见 [LICENSE](LICENSE)。
