# local-llm-monitor v1.0

桌面上的本地大模型监控小窗 —— 托盘图标 + 68×118 悬浮卡片。

## 有什么

- **悬浮小窗**：68×118 奶白半透明卡片，浮在桌面最上层，不占任务栏，拖动即移动
- **10 秒滑动平均速度**：不是累计平均，也不是上次任务的历史值；空闲时显示 `0 tok/s`
- **真实 KV 上下文占用率**：`processed + cache`，不是「本轮要送多少」
- **GPU 利用率 / 功耗 / 温度**：实时采样，功耗墙和温度降频会变色
- **托盘图标**：状态变色（正常 / 功耗墙 / 温度降频 / 服务离线）
- **详细面板**：端口、上下文窗口、投机解码配置、草稿命中率、进程信息
- **两种尺寸**：精简版 68×118 / 完整版 140×112，托盘菜单直接切

## 装

```bash
git clone https://github.com/HPDK1990/local-llm-monitor.git
cd local-llm-monitor
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe pystray pillow psutil requests
.venv\Scripts\python.exe src\make_shortcuts.py
```

## 配监控目标

编辑 `config/monitors.json`，`log_glob` 会在常见模型目录里自动找日志：

```json
{
  "name": "My Local Model",
  "port": 14321,
  "url": "http://127.0.0.1:14321",
  "log_glob": "*-server.log.err",
  "enabled": true
}
```

## 设计约束

几条踩过坑之后定下来的规矩（README 里有完整版）：

- 采集层严格只读 —— 绝不 kill/start/restart 任何进程
- 浮窗必须是主窗口的 `Toplevel` 子窗 —— 一个进程只有一个 Tk 解释器
- 速度是滑动窗口不是累计值
- 上下文占用率用 `processed + cache`
- 关闭按钮是 `withdraw()` 不是 `destroy()`

## 许可

MIT
