# 稳界 PersistScope

块设备写回耐久性工作台。顶部载入录制及设置回写/直写策略，在时间轨选中请求即可同时看见主机读值和稳定介质。稳定介质上方记录本次请求实际落稳的地址。掉电标记显示最新的遗失写身份。

## 启动

需要 Python 3.11 或更高版本和现代浏览器。Python 使用标准库，无第三方依赖。

```sh
python3 -m persistscope --port 8764
```

打开 `http://127.0.0.1:8764`。首屏载入「断电前的铭牌写入」。可从 `examples/nameplate.json` 开始修改，也可从顶部「对照场景」载入两条读准入录制（`examples/scan-hotspot.json`、`examples/revisit-loop.json`），或导入证据包；网站保存的是录制，复演产生独立结果。用 `--db` 指定 SQLite 路径，默认 `.persistscope/catalog.sqlite3`。服务仅监听回环地址。模型不操作物理盘。语义背景可参考 Linux 内核文档 *Explicit volatile write back cache control*，项目的预算、缓存容量与模拟掉电按 `PROJECT_SPEC.md` 定义。

## 读准入对照

`settings` 在 `{mode, slots}` 之外支持可选的 `admission` 读准入维度（缺省 `lru`，与既有行为完全一致）：

- `lru`：基线。任何读缺失都完整进入同一个有界 LRU 数据槽，准入前按既有规则腾位，脏受害者先落稳。
- `reuse`：历史感知的重访确认准入。数据槽之外维护按地址的有界读历史（至多 `blocks` 条 `{block,reads,last}` 记录，块数 ≤128，空间上界与槽数无关）：首次缺失读只记历史并旁路介质、不诱发淘汰；同一地址再次被读的缺失才按同一槽上限与脏淘汰规则准入；命中仍走 LRU。`cut` 时该易失历史与数据槽一同清空，并在 cut 事件证据中报告清除条数。写入、FUA、`flush`/`drain` 与掉电确认规则不受影响。

两条内置录制用同一容量（4 槽、回写）对照：`scan-hotspot`（双跨址冷扫穿插热点重读与少量写）比较热点命中、读诱发脏落稳与掉电恢复版本，并给出某个缺失读被旁路的逐事件理由；`revisit-loop`（长扫收缩为短区间循环、原热点淡出）展示多次重访适应、确认延迟代价与历史空间/清除语义。设计、实测数字与复现命令见 [`docs/read-admission.md`](docs/read-admission.md)，结构化证据见 `docs/read-admission-evidence.json`：

```sh
python3 -m persistscope.scenarios                 # 两个场景的文字对照报告
python3 -m persistscope.scenarios scan-hotspot    # 单场景
python3 -m persistscope.verify admission          # HTTP 边界的准入对照断言
```

## API

| 路由 | 输入与结果 |
| --- | --- |
| `GET /api/steadiness/example` | 完整示例录制 |
| `GET /api/steadiness/examples` | 内置读准入对照场景目录（键、名称、说明、建议槽数） |
| `GET /api/steadiness/examples/{key}` | 按键取内置场景录制（`scan-hotspot`、`revisit-loop`） |
| `POST /api/steadiness/recordings` | 录制对象，返回规范摘要与标签 |
| `GET /api/steadiness/recordings` | 最近录制目录 |
| `GET /api/steadiness/recordings/{digest}` | 按内容摘要重开录制 |
| `POST /api/steadiness/replay` | `{digest, settings:{mode,slots,admission?}}`，逐命令证据与末态 |
| `POST /api/steadiness/compare` | `{digest, left:{mode,slots,admission?}, right:{mode,slots,admission?}}`，对齐请求差异及字节下的持久性证据 |
| `POST /api/steadiness/export` | 与复演相同的输入，生成可复算交接件 |
| `POST /api/steadiness/import` | 交接件对象，复算吻合后保存录制 |

`admission` 取 `lru`（默认，读缺失完整准入 LRU）或 `reuse`（重访确认准入，附带有界读历史与逐事件准入证据）。

`read`、`write`、`fua` 带 `block`。`write`、`fua` 都带 `data`。`drain` 带 `budget`。`flush` 和 `cut` 只需要命令的 `id`、`op`。服务错误含 `error` 和 `message`。

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`compare`、`inspect`、`handoff`、`admission` 查看单项。自动化测试套件延后。
