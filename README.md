# 稳界 PersistScope

块设备写回耐久性工作台。顶部载入录制及设置回写/直写策略，在时间轨选中请求即可同时看见主机读值和稳定介质。稳定介质上方记录本次请求实际落稳的地址。掉电标记显示最新的遗失写身份。

## 启动

需要 Python 3.11 或更高版本和现代浏览器。Python 使用标准库，无第三方依赖。

```sh
python3 -m persistscope --port 8764
```

打开 `http://127.0.0.1:8764`。首屏载入「断电前的铭牌写入」。可从 `examples/nameplate.json` 开始修改，也可导入证据包；网站保存的是录制，复演产生独立结果。用 `--db` 指定 SQLite 路径，默认 `.persistscope/catalog.sqlite3`。服务仅监听回环地址。模型不操作物理盘。语义背景可参考 Linux 内核文档 *Explicit volatile write back cache control*，项目的预算、缓存容量与模拟掉电按 `PROJECT_SPEC.md` 定义。

## API

| 路由 | 输入与结果 |
| --- | --- |
| `GET /api/steadiness/example` | 完整示例录制 |
| `POST /api/steadiness/recordings` | 录制对象，返回规范摘要与标签 |
| `GET /api/steadiness/recordings` | 最近录制目录 |
| `GET /api/steadiness/recordings/{digest}` | 按内容摘要重开录制 |
| `POST /api/steadiness/replay` | `{digest, settings:{mode,slots}}`，逐命令证据与末态 |
| `POST /api/steadiness/compare` | `{digest, left:{mode,slots}, right:{mode,slots}}`，对齐请求差异及字节下的持久性证据 |
| `POST /api/steadiness/export` | 与复演相同的输入，生成可复算交接件 |
| `POST /api/steadiness/import` | 交接件对象，复算吻合后保存录制 |

`read`、`write`、`fua` 带 `block`。`write`、`fua` 都带 `data`。`drain` 带 `budget`。`flush` 和 `cut` 只需要命令的 `id`、`op`。服务错误含 `error` 和 `message`。

## 亚块撕裂最小复核例（r010）

`examples/tear-r010/` 提供「两个相邻逻辑块 + 对齐/错位物理原子单元」的可复核分析例：
同一份录制可由本工作台复算轨迹与交接摘要，独立核对器另行枚举 PAU 切点与字节可达集，
并演示两段现有事件证据完全相同、但共享恢复字节组结论不同的演练。

```sh
python3 examples/tear-r010/check_tear_case.py
```

完整技术分析见 `examples/tear-r010/TEAR_ANALYSIS.md`。该例是仓外侧车证据模型，
不改变工作台的块原子复演语义。

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`compare`、`inspect`、`handoff` 查看单项。自动化测试套件延后。
