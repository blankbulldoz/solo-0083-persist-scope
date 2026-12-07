# 读准入策略对照（`lru` 基线 vs `reuse` 重访确认）

本文件记录稳界在读入路径上的扩展：在不改变数据槽上限、写入确认、脏淘汰先落稳、
FUA 与同步规则的前提下，新增一个**可对照的读准入维度** `admission`，并用两条内置
录制给出逐事件证据。机器可读的完整证据见
[`read-admission-evidence.json`](read-admission-evidence.json)，复现命令见文末。

## 1. 问题

基线模型中，媒体读缺失会**无条件**通过 `Cache.insert` 进入共享 LRU 数据槽
（`persistscope/device.py` 的读路径）。当两条跨地址的顺序冷扫互相穿插时：

1. 每个冷读都占一个槽并推进 LRU，一轮扫描即可把容量只有 4 的缓存整个换成扫描尾段；
2. 夹在扫描之间的热点重读因此变成缺失，热点命中数下降；
3. 读缺失准入前调用 `destage.reserve` 腾位，LRU 受害者若是脏行就会**在读事件内被
   强制落稳**（`cause='evict'`）——尚未显式同步的写被读流量提前挤出，改变了掉电恢复
   到的版本。

基线行为完整保留为 `admission: "lru"`，默认值不变，旧交接件与既有核对不受影响。

## 2. 新策略：`reuse`（历史感知的重访确认准入）

设置对象扩展为 `{mode, slots, admission}`：

- `mode` 仍是 `back` / `through`，决定写入确认边界（规则原样）；
- `slots` 仍是 1–32 的**同一个数据槽上限**；
- `admission` 可选 `lru`（默认，基线）或 `reuse`。省略字段等价于 `lru`。

`reuse` 在数据槽之外维护一张按地址的有界重访历史 `ReadHistory`
（`persistscope/admission.py`），每条记录为 `{block, reads, last}`：

| 读命令情形 | `lru`（基线） | `reuse`（新策略） |
| --- | --- | --- |
| 地址已在缓存 | LRU 提升；`source=cache`，决策 `hit` | 同左，并累计历史；决策 `hit` |
| 缺失，本上电代次首次读到该地址 | 腾位 → 插入干净行；决策 `admit/shared-lru-miss` | **只登记历史、旁路介质，不腾位、不插槽**；决策 `bypass/first-encounter-cold-scan` |
| 缺失，历史中已有 ≥1 次读观察 | 腾位 → 插入；决策 `admit` | 走**完全相同**的 `reserve`（脏受害者先落稳）→ 插入；决策 `admit/reread-confirmed` |
| 准入后又被淘汰、再次缺失 | 按基线重新准入 | 凭历史立即重新准入（`reread-confirmed`） |

关键点：**只有真正准入的缺失读才会调用 `reserve`**。被旁路的冷读不产生淘汰、不产生
落稳，主机字节仍由稳定介质提供（`source='medium'`）。写入路径（`write`/`fua`）、
`flush`/`drain` 预算与次序、`cut` 语义一行未改；写新地址触发的腾位与脏淘汰规则照旧。

每个读事件的 `effects.read.admission` 都携带决策、理由、`prior_reads`、历史占用与
容量；复演结果顶层 `admission` 文档给出规则、容量上界与终态历史。

### 附加历史的空间上界

- 历史键空间就是录制地址空间 `0 .. blocks-1`，而录制规格限定 `blocks ∈ [2,128]`，
  因此历史记录数的**硬上界 = `blocks` 条**，与 `slots` 无关（数据槽上限不变，仍 ≤32）。
- 每条记录只有三个定界整数：地址（≤127）、该地址读次数（≤256 条命令）、最近读序号
  （≤256）。规范 JSON 下单条至多约 40 字节，128 条的序列化上界约 5–6 KiB；进程内是
  一个至多 128 项的 `OrderedDict`。每条读证据只投影其中的计数，不回灌全表。
- 两条场景实测峰值：场景一 13/16 条，场景二 17/20 条（见下）。

### 掉电后保留什么、清除什么

`cut` 模拟立即掉电重上线，语义按规格执行并新增历史归因
（`persistscope/recovery.py`）：

| 状态 | `cut` 后 |
| --- | --- |
| 稳定介质块值与写入身份（经 evict/through/fua/flush/drain 落稳的版本） | **保留**，随后可读 |
| SQLite 目录中的录制与交接件 | 保留（不在设备模型内） |
| 全部数据槽（干净/脏行） | **清空** |
| 当时脏缓存中的最新写身份 | 逐块记入 `effects.lost`，恢复到介质旧版本 |
| `reuse` 读准入历史（易失元数据） | **一并清空**，`effects.history_reset` 报告清除条数/容量；`lru` 报告无历史 |

重上线后缓存与历史都从零开始，按正常规则重新预热：场景二末尾可见掉电后第一轮环读
全部 `bypass`、第二轮才重新 `admit` 的再学习代价。

## 3. 场景一：两条跨地址扫描夹着热点重读与少量写

录制：[`examples/scan-hotspot.json`](../examples/scan-hotspot.json)
（16 块、24 条命令；对照统一 `mode=back, slots=4`）。

编排：块 0 先冷读、再写 `hot-write`（`a0…`）并连续重读；随后低区扫描
`l1..l6`（块 1–6 升序）与高区扫描 `r1..r6`（块 9–14 升序）**逐条穿插**；
中段插入 `hot-reread-2/3`，扫描途中对块 1、块 9 各写一份
`write-l`（`b1…`）、`write-r`（`b9…`）；末段再读热点 `hot-reread-4`，然后
`cut-main` 并对块 0/1/9 做恢复读。

同一容量（4 槽）双策略结果（`python3 -m persistscope.scenarios scan-hotspot`）：

| 对照轴 | `lru` 基线 | `reuse` 新策 |
| --- | --- | --- |
| 热点 4 次重读命中 | **2/4**（`hot-reread-1`、`-3` 命中；`-2`、`-4` 已是缺失重准入） | **4/4**（热点脏行全程未被读扫描挤出） |
| 读事件内诱发的脏落稳 | **3 次**：第 7 步 `r2` 读 #0 挤落 `hot-write`；第 18 步 `l6` 读 #1 挤落 `write-l`；第 19 步 `r6` 读 #9 挤落 `write-r` | **0 次**（扫描读全部旁路，读路径不腾位） |
| `cut-main` 遗失写身份 | 0（三份写已被读诱发淘汰提前落稳） | **3**：`#0=hot-write`、`#1=write-l`、`#9=write-r` 仍在脏槽 |
| 掉电后块 0 恢复 | `a0a0…`，身份 `hot-write` | `0101…`，身份为初始映像 |
| 掉电后块 1 / 块 9 恢复 | `b1b1…` / `b9b9…`，身份 `write-l` / `write-r` | 全零，初始映像 |
| cut 时历史清除 | 无附加历史 | 13/16 条 |
| 汇总 | 命中 2 · 介质缺失 18 · 准入 18 · 介质写入 3（全为 evict） | 命中 4 · 介质缺失 16 · 旁路 16 · 介质写入 0 · 遗失 3 · 峰值脏槽 3 |

**如何读懂某个缺失读为何没被纳入缓存**：第 4 步 `l1` 读块 1 的事件证据为

```json
"read": {"block": 1, "source": "medium", "data": "0000…", "write": null,
  "admission": {"policy": "reuse", "decision": "bypass",
                "reason": "first-encounter-cold-scan",
                "prior_reads": 0, "observed_reads": 1,
                "history_entries": 2, "history_capacity": 16}}
```

且同一事件 `commits=[]`、`evictions=[]`。即：历史中块 1 此前被读 0 次，属首次遭遇的
顺序冷扫，策略只把它记入历史（表内第 2 条，第 1 条是 `hot-seed` 的块 0），不调用
`reserve`、不插入 4 个数据槽中的任何一个；本次主机字节直接来自稳定介质。该地址若在
同一代次再次被读（场景二的环），下一次缺失读就会以 `reread-confirmed` 准入。

**持久性对照的含义**：`lru` 下扫描污染不仅降低热点命中，还以“淘汰脏行必须先落稳”
的既有规则，把三份未同步写**顺带**推到了稳定介质，所以掉电后它们存活；`reuse` 消除
了这种读诱发的提前落稳，写回契约变得更“干净”——这些写在 `cut` 时仍属易失脏状态并
被遗失，恢复到写前版本。工作台同时呈现两侧事实：准入策略改变的是缓存替代与落稳时机，
不改变确认规则；需要掉电安全的写仍应由 `flush`/`drain`/`fua` 显式落稳。

## 4. 场景二：顺序扫收缩为短区间循环、原热点淡出

录制：[`examples/revisit-loop.json`](../examples/revisit-loop.json)
（20 块、51 条命令；同样 `mode=back, slots=4`）。

编排：块 0 经历热点时代（`oh-r1` 冷读、`oh-write` 写 `d0…`、`oh-r2/r3` 重读）；
随后对块 1–12 做一轮长顺序扫 `scan-1..12`；原热点再被 `fade-r1/r2` 读两次后
**不再出现**（逐渐消失）；访问收缩到短环 A＝块 4–7（正是长扫的子区间）×3 轮；
再迁移到长扫未覆盖的全新短环 B＝块 16–19 ×3 轮；`cut-end` 后对块 16–19 再做两轮
环读，观察历史清空后的再学习。

逐轮决策（`hit` 为缓存命中，`admit` 为缺失后准入，`bypass` 为旁路）：

| 阶段 | `lru` 决策序列（每轮 4 读） | `reuse` 决策序列 | 每轮缓存命中 lru / reuse |
| --- | --- | --- | --- |
| 原热点块 0 的 5 次读 | `admit → hit → hit → admit → hit` | `bypass → hit → hit → hit → hit` | — |
| 长扫块 1–12（12 次） | 12 次 `admit`，第 8 步 `scan-4` 腾位时把脏的 `oh-write` 落稳 | 12 次全部 `bypass`，零腾位 | — |
| 短环 A R1（块 4–7，扫描已首见） | `admit×4` | `admit×4`（理由 `reread-confirmed`，`prior_reads=1`） | 0 / 0 |
| 短环 A R2 / R3 | `hit×4` / `hit×4` | `hit×4` / `hit×4` | 4,4 / 4,4 |
| 全新短环 B R1 | `admit×4`（首轮即缓存） | **`bypass×4`（确认延迟代价）** | 0 / 0 |
| 短环 B R2 | `hit×4` | `admit×4`（凭历史确认） | 4 / 0 |
| 短环 B R3 | `hit×4` | `hit×4` | 4 / 4 |
| `cut-end` 后 R1 | `admit×4` | `bypass×4`（历史已清空） | 0 / 0 |
| `cut-end` 后 R2 | `hit×4` | `admit×4` | 4 / 0 |

汇总：`lru` 命中 23、介质缺失 26、准入 26、读诱发脏落稳 1（第 8 步 `scan-4` 挤出
`oh-write`）、掉电遗失 0；`reuse` 命中 16、介质缺失 33、决策 `hit=16 / admit=12 /
bypass=21`、读诱发脏落稳 1（第 22 步 `a1-7` 第 4 个确认准入需要槽位，LRU 受害者
恰为淡出的块 0 脏行，按规则先落稳 `oh-write`）、掉电遗失 0。

这说明新策略能适应**多次实际重访**：

- 长扫阶段 `reuse` 不让任何冷扫块进入数据槽，原热点块 0 的脏行在整个扫描与淡出期
  始终驻留，5 次读中后 4 次全部命中（基线在长扫第 4 个地址就把它挤出并落稳，
  `fade-r1` 只能介质重读）；
- 当扫描收缩到已被历史观察过的子区间环 A 时，第一轮 4 个缺失读全部凭
  `prior_reads=1` 立即 `reread-confirmed` 准入，随后两轮全命中——历史把“一次性
  扫描”和“会重复的环”区分开了；
- 对全新窗口环 B，策略严格执行两次接触才准入：R1 旁路、R2 准入、R3 全命中；
  掉电清空历史后该学习过程完整重演一次。

**代价发生在哪里**（如实列出）：

1. **附加元数据空间**：每地址一条 `{block,reads,last}`，上界 `blocks` 条
   （≤128），与槽数无关；本录制峰值 17/20、场景一峰值 13/16。
2. **确认延迟（缓存收益晚一轮）**：全新地址的第一次读即使马上会被重复访问也不占槽；
   环 B R1 的 4 次读、掉电后 R1 的 4 次读就是可见的“未缓存轮”。这些读本身仍由介质
   正常服务（与基线缺失读的介质读取次数相同，不增加读命令），损失的是当轮命中。
3. **确认准入仍受同一槽上限约束**：环 A R1 第 4 个准入与原热点争用最后一个槽，
   触发一次脏淘汰落稳（规则与基线相同，只是触发点从长扫阶段移到了成环迁移点）。
4. 策略只优化读准入，不改变写回耐久性契约；若录制在 `cut` 前没有显式同步，
   `reuse` 下可能保留更多未被读流量顺带落稳的脏写（见场景一），这是预期的语义差异，
   不是缺陷。

## 5. 使用方式

```sh
# 文字对照报告（两个场景）
python3 -m persistscope.scenarios
python3 -m persistscope.scenarios scan-hotspot --slots 4
python3 -m persistscope.scenarios revisit-loop --json > docs/read-admission-evidence.json

# 有界生产核对新增 admission 工作流（HTTP 真实边界，含上述全部断言）
python3 -m persistscope.verify admission
python3 -m persistscope.verify all
```

HTTP：

- `GET /api/steadiness/examples`、`GET /api/steadiness/examples/{key}` 取两条内置录制；
- `POST /api/steadiness/replay` 与 `/compare` 的 `settings` 接受
  `{mode, slots, admission}`，`admission` 缺省 `lru`；
- 复演结果每个读事件含 `effects.read.admission`，顶层含 `admission` 历史文档，
  `cut` 事件含 `effects.history_reset`；汇总新增 `admission_decisions` 与
  `read_induced_evict_commits`。

浏览器工作台：顶部「读准入」下拉在基线/新策略间切换后点「重新复演」；
「对照场景」下拉可直接载入两条录制；「策略对照」页可把候选设为
`易失回写 + 重访确认 + 4 槽` 与当前 `完整 LRU` 同容量对齐，差异表会标出读取/准入、
遗失与历史清除证据；选中任意请求后，证据条给出每个缺失读的准入/旁路理由，
逐块历史也标注每次读的准入结论。
