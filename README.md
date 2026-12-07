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
| `POST /api/steadiness/reduce` | `{digest, settings:{mode,slots}, cut_id, block, budget?, group_sweep?}`，按指定掉电事件与块约简见证，返回删除清单、逐项证书、角色解释、预算不确定性、约简录制与内嵌交接件 |

`read`、`write`、`fua` 带 `block`。`write`、`fua` 都带 `data`。`drain` 带 `budget`。`flush` 和 `cut` 只需要命令的 `id`、`op`。服务错误含 `error` 和 `message`。

## 掉电见证约简（长录制 → 交班小录制）

现场长录制可按「掉电事件 + 块地址」缩成保留同一见证的小录制。见证按写身份核对：所选 `cut` 处该块被丢弃的最新确认写（`lost[].acknowledged.write`）与重新上线恢复的稳定版本身份（`lost[].recovered.write`）都必须与原录制一致；两个版本字节相同也按请求 ID 区分。约简只删除命令、保留原请求 ID 与顺序，产物仍是格式 `1` 的合法录制，可直接走原复演与交接复算。

```sh
# 先列出当前策略下可选的 cut×块 见证
python3 -m persistscope.reduce --recording examples/reduce_witness.json --list-witnesses --mode back --slots 3
# 约简并写出 约简录制 / 完整报告 / 交接件（原始录制不修改）
python3 -m persistscope.reduce --recording examples/reduce_witness.json \
  --cut cut-field --block 0 --mode back --slots 3 --budget 512 --out reductions
```

算法在显式检查预算（8–4096 次复演）内做：基线见证提取 → 贪心逐条删除并全程记账 → 整轮零删除得到单条不可删证书 → 有界两两/连续 3–4 步成组删除以处理彼此抵消的干扰组 → 对最终保留项逐条反证并生成中文影响说明（例如删掉某次读会让后续缺失读的淘汰受害者从目标块换成别的脏块）。预算耗尽时返回当前最优已验证约简、已用检查数与未核对项，明确剩余不确定性；不声称超出核对范围的全局最小。

混合验证样例 `examples/reduce_witness.json` 同时包含读触发淘汰、同值覆盖（`w-stable`/`w-lost` 同字节不同身份）和抵消干扰步骤；在 `back/slots=3` 下确定性地 30 → 6 条，保留 `w-stable、chain-fill-2、chain-order-touch、rd-evict-stable、w-lost、cut-field`，5 个非锚点保留项的单独删除全部破坏见证。实际产物与逐项报告在 `examples/reduction/`（含可直接拖入网页导入的 `reduce_witness.handoff.json` 与交班说明）。网页「掉电见证约简」标签页提供事件/块选择、预算、报告表、一键复演约简版与下载。离线回归见 `python3 -m unittest discover -s tests`。

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`reduce`、`compare`、`inspect`、`handoff` 查看单项。自动化测试套件延后。
