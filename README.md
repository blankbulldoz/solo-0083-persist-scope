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

## 跨采集流掉电演练

`GET /api/steadiness/multistream/example` 返回示例。`POST /api/steadiness/multistream` 接收跨流演练对象并返回判定；可选 `budget`（1–4096，默认 256）与 `order`（要复核的显式顺序，须恰好列出全部命令 ID）。

对象含 `format`、`name`、`blocks`、`initial`、`settings`，以及：

- `streams`：1–8 条采集流，每条有 `id`、`interval`（流整体的 `[最低完成, 最高完成]`）和 `commands`。命令沿用普通录制的字段，另加必填的 `interval`；跨流演练的命令只能是 `write`、`fua`、`flush`、`drain`、`cut`。
- `orders`：明确的跨流先后，`[{before, after}]`，引用不存在的命令或与流内/区间矛盾即拒绝。
- `target`：`{stream, id}`，选中的写身份，必须是 `write` 或 `fua`。
- `cut`：`{stream, id}`，指定的掉电命令。

结果含 `verdict`（`always` / `some` / `never` / `undecided`）、`search`（预算、已枚举条数、是否穷尽、按设备状态合并的计数）、`proven`（哪些方向已有见证）、`undecided`（预算内仍待定的部分）与 `witnesses`。每条见证带可复演的 `recording`（单流录制，可直接入册复演）、`verified`、`target`、`persisted`、`sync_covered` 等。传了 `order` 时，合法顺序会带 `order.legal` 与逐条 `violations`，不合法的顺序不会被当作见证。

```sh
python3 -m persistscope.verify multistream
```

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`compare`、`inspect`、`handoff`、`multistream` 查看单项。自动化测试套件延后。
