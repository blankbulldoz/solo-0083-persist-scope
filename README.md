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
| `POST /api/steadiness/replay` | `{digest, settings}`，逐命令证据与末态；可选 `keep:"none"` 只取本次效果、不保留逐帧历史 |
| `POST /api/steadiness/sessions` | `{digest, settings, keep}`，另起一份可暂停的独立复演，返回 `session` 标识与已保留帧 |
| `POST /api/steadiness/sessions/{id}/step` | `{steps}`，前进若干条请求，本次产生的帧在 `steps` 数组里返回，`retained` 列出仍可取回的序号 |
| `GET /api/steadiness/sessions/{id}/events/{index}` | 晚些时候取回仍被保留的旧帧 |
| `POST /api/steadiness/sessions/{id}/close` | 结束会话并明确释放其帧 |
| `POST /api/steadiness/compare` | `{digest, left:{mode,slots}, right:{mode,slots}}`，对齐请求差异及字节下的持久性证据 |
| `POST /api/steadiness/export` | 与复演相同的输入，生成可复算交接件 |
| `POST /api/steadiness/import` | 交接件对象，复算吻合后保存录制 |

`read`、`write`、`fua` 带 `block`。`write`、`fua` 都带 `data`。`drain` 带 `budget`。`flush` 和 `cut` 只需要命令的 `id`、`op`。服务错误含 `error` 和 `message`。

逐条会话的 `keep` 是 `{"mode":"all"}`（全部保留）、`{"mode":"none"}`（只向前消费，不保留旧帧）或 `{"mode":"last","frames":n}`（只留最近 n 帧）。会话不持久化：重启或超出登记上限后，旧标识得到 `missing_session`，已过期的帧得到 `missing_evidence`。

```sh
python3 -m persistscope.sample_steps      # 逐条 / 交替 / 批量 / 延迟查询逐帧等价
python3 -m persistscope.sample_retention  # 近上限录制的保留与隔离空间成本
```

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`compare`、`inspect`、`handoff`、`steps` 查看单项。自动化测试套件延后。
