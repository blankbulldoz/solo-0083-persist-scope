# 稳界 PersistScope · 独立语义验证说明

本文件公布 `persistscope.semverify` 这套**可重复运行的独立语义验证**的子空间
定义、长度界、实际覆盖范围、判定方法、失败复演方式与验证预算结论。

- 运行入口：`python3 -m persistscope.semverify`（或 `bash scripts/semverify.sh`、
  `python3 scripts/semverify.py`）
- 快速测试：`python3 -m unittest discover -s tests -v`
- 每次运行产出：`semverify-out/report.md`、`semverify-out/report.json`，
  失败时产出 `semverify-out/failures/*.json` 失败包
- 最近一次本机全量结果（默认 L=3，含行覆盖追踪）：**E 层 28,956 例次 +
  W 层 104 例次 + HTTP 28 项 + 自检 4 项，全部一致，退出码 0，耗时 15.8s**；
  `--deep`（L=4，550,240 例次）同样零分歧（60.0s，`--no-coverage`）；
  `--no-coverage` 全量 L=3 耗时 2.7s。

## 1. 为什么需要第二套验证

交接导入（`POST /api/steadiness/import`）与 `persistscope.verify` 都调用同一个
复演器 `persistscope.replay.replay`；交接件的 `evidence_digest` 也是对该复演
结果取摘要。因此“导出—导入—重算吻合”只能证明**同一个复演器可复现**，不能
证明复演器符合 `PROJECT_SPEC.md` 的语义。

本套件引入一份**独立预言机** `persistscope/semverify/oracle.py`：

- 只使用 Python 标准库（`collections`、`dataclasses`），按 `PROJECT_SPEC.md`
  的文字语义从头实现介质、LRU 缓存、脏版本写序、五种落稳原因、预算、同步、
  FUA 与掉电恢复；
- **不导入** `persistscope.device / cache / medium / destage / recovery /
  replay` 等任何生产决策模块。自检 `oracle-independence` 静态扫描该文件的
  import 标记，`tests/test_semverify.py` 也重复这条把守；
- 预期值全部由 oracle 计算；生产 `replay`（进程内）与真实 HTTP 服务只提供
  “实际值”，二者不参与预期判定。

比对在每一步检查题目要求的四类事实，并延伸到完整证据：

| 事实 | 投影字段 | 说明 |
| --- | --- | --- |
| 主机值 | `events[i].blocks[a].visible.{data,write}` + `residency` | 缓存驻留版本优先，否则介质版本；`dirty/clean/absent` |
| 介质值 | `events[i].blocks[a].stable.{data,write}` | 稳定介质真实字节与**真实写身份**（初始为 `write=null`） |
| 真实写身份 | 版本的 `write`（命令 ID） | 同字节新写必须有新身份；后继写覆盖未稳旧写 |
| 落稳原因 | `events[i].commits[].cause` | 仅 `evict / through / fua / flush / drain` 五种，且顺序即真实介质写顺序 |
| 读事实 | `effects.read.{data,write,source}` | `source=cache/medium`，命中提升 LRU、缺失走完整准入 |
| 淘汰见证 | `effects.evictions[]` | 脏净都留痕；脏淘汰必须先有 `cause=evict` 的 commit |
| 掉电对照 | `effects.lost[]` | 每个脏地址的 `acknowledged`（最新已确认身份） vs `recovered`（介质身份/字节） |
| 代次/脏数 | `epoch`、`dirty` | cut 事件代次递增；脏行数与按写序排序一致 |

## 2. 有限子空间（明确的覆盖全体的边界）

完整输入空间（blocks 2–128、每条录制 1–256 命令、槽 1–32、任意 32 位十六进制
块值与任意命令 ID）不可穷举。本套件定义一个**规则完备的有限子空间** `S`，使
规格中的每一条转移规则与题目点名的每一类交互都在其中被执行；预算外区域按
第 6 节的可说明边界做等价归并并加锚点核对。

### 2.1 固定维度

| 维度 | 取值 | 选择理由 |
| --- | --- | --- |
| 地址 | `{0,1,2}`（`blocks=3`） | 满足“至少两个地址”；第 3 地址让“两槽 + 第三地址”的 LRU 淘汰可达（仅两地址 + 两槽时缓存永不饱和） |
| 写值 | `VX=` `aa`×16、`VY=` `55`×16 | 恰好两种写值，且与初始种子 `0f`×16 互不相同，便于身份/字节双重判定 |
| 初始映像 | 地址 0 = `0f`×16（`write=null`，无用户身份）；地址 1/2 未初始化读全零 | 同时覆盖“有种子初始介质”和“隐式全零”两种初始观察 |
| 策略 | `back`（回写）、`through`（直写） | 确认边界不同：回写写后入脏缓存即确认；直写确认时目标已落稳 |
| 槽数 | `1`、`2` | 题目要求的两个容量边界：1 槽覆盖每次跨地址准入淘汰；2 槽覆盖多驻留 LRU 重排与第三地址淘汰 |
| 预算 | drain `budget ∈ {1,2}` | `1` 是题目要求的**单块预算**边界并覆盖写序截取；`2` 覆盖“预算≥脏块数”的提前排空 |
| 操作 | `read / write / fua / drain / flush / cut` | 题目要求的六类操作全部进入字母表 |

设置网格共 **4** 个：`back-slots1`、`back-slots2`、`through-slots1`、
`through-slots2`。

### 2.2 命令字母表（|A| = 19 个符号）

| 类别 | 符号数 | 具体符号 |
| --- | --- | --- |
| 读 | 3 | `read(a)`，a∈{0,1,2} |
| 普通写 | 6 | `write(a,V)`，a∈{0,1,2}，V∈{VX,VY} |
| FUA | 6 | `fua(a,V)`，同上 |
| 预算回写 | 2 | `drain(budget=1)`、`drain(budget=2)` |
| 同步 | 1 | `flush` |
| 掉电 | 1 | `cut` |

穷举层把长度 1..L 的**全部**符号序列物化为合法录制（命令 ID 按位置唯一分配
`s01..s0L`），每条序列与 4 个设置做笛卡尔积。层内**不做任何等价归并**：
每个符号在每个位置、每个前缀上下文里都被执行到。

### 2.3 长度界与精确计数（运行时由 `space.manifest` 公布并写入报告）

| 长度界 L | 序列数 Σ\|A\|^k | ×4 设置的例次数 | 实测结果 |
| --- | --- | --- | --- |
| 2（`--quick`） | 19 + 361 = **380** | **1,520** | 零分歧 |
| **3（默认）** | 19 + 361 + 6,859 = **7,239** | **28,956** | 零分歧，E 层约 18.3s（含追踪）/ 全件 2.7s（`--no-coverage`） |
| 4（`--deep`） | 7,239 + 130,321 = **137,560** | **550,240** | 零分歧，60.0s（`--no-coverage`） |

更长的序列不进入穷举，而由 W 层具名见证链覆盖（见 2.4），最长 14 条命令，
每条同样逐步骤与 oracle 比对，并为每个“见证 × 设置”在 `semverify-out/cases/`
写出可单独复演的输入 JSON。

### 2.4 W 层具名见证（37 条，104 个设置例次）

每条见证都带语义标签；未声明设置的见证跑完整 4 设置网格，主题链只跑其
关键设置。完整机器清单见 `persistscope/semverify/space.py` 的 `WITNESSES`
与 `semverify-out/report.json` 的覆盖矩阵。

| ID | 场景 | 关键标签 / 设置 |
| --- | --- | --- |
| W01/W02 | 冷读带种子地址 / 隐式零地址 | `read.miss`、初始身份为空 |
| W03 | 回写确认与落稳分离 | back/2：确认时介质仍是初始值 |
| W04 | 直写缺席目标直接落稳但不预热 | `through.absent-bypass` |
| W05 | 直写更新已驻留副本，随后命中新身份 | `read.hit` |
| W06 | 回写后读命中脏行 | cache 来源 |
| W07 | 同字节两次写不同 ID，掉电只认最新身份 | `identity.same-bytes-new-id` |
| W08/W09/W10 | **同末态异路径**：flush / FUA / 单块 drain | 均 back-slots2，见第 4 节 |
| W11 | **读淘汰把脏写推上介质，改变掉电恢复** | back-slots1，见第 4 节 |
| W12 | W11 无淘汰读对照：同一写在掉电中遗失 | back-slots1 |
| W13 | 两槽 LRU：touch 重排后第三地址淘汰最久未用脏行 | back-slots2，逐块恢复 |
| W14 | 单块预算按写序只落稳最早一块，余者掉电遗失 | back-slots2 |
| W15/W16 | 预算 2 恰好排清 / 预算大于脏块数提前排空 | |
| W17 | 淘汰 + 同步混合路径后全部稳定并逐块恢复 | back-slots2 |
| W18 | 同步后再写：掉电遗失新身份、恢复同步旧字节 | back-slots2 |
| W19 | FUA 只落稳目标，别处脏块继续脏并遗失 | |
| W20/W21 | FUA 更新驻留脏副本（读不得返回旧字节）/ 同字节新身份 | |
| W22 | 空缓存直接掉电 | `cut.empty`、代次 +1 |
| W23 | 连续两次掉电：首次遗失、二次无脏可丢 | |
| W24 | 掉电后读预热再写、二次掉电仍遗失新写 | back-slots2 |
| W25 | 读缺失淘汰干净 LRU 行（留见证、无 commit） | back-slots2 |
| W26 | 两次单块预算逐块排清 | back-slots2 |
| W27/W28 | 空缓存 flush / drain 无介质写 | |
| W29 | 同地址三次覆盖只认最新身份，预算落稳最新版 | |
| W30 | 缺席 FUA 落稳后回写另一地址，掉电只遗失回写 | |
| W31 | 直写缺席不预热，随后读来源仍是 medium、身份是直写 ID | through-slots2 |
| W32/W33 | 预算上限 32 合法 / 预算 3 覆盖两块 | 预算边界锚点 |
| W34 | 槽数 ≥ 地址数的无淘汰平台（slots=3 与 32） | 容量归并锚点 |
| W35 | 14 命令独立叙事长链（预热/回写/淘汰读/FUA/掉电/恢复/预算/同步/再掉电/复核） | 全 4 设置 |
| W36 | 直写+读预热后单槽读第三地址淘汰干净行 | through-slots1 |
| W37 | 缺席 FUA 已在介质，随后 flush 不漏刷 | |

## 3. 比对、首个分歧与失败输出

`diff.first_divergence` 对 oracle 视图与生产投影做位置化深比较（dict 键集合、
list 长度、叶子值），返回第一个不一致的结构化路径，例如
`events[3].commits[0].block`，并渲染成中文定位串
`trace.逐事件迹线[3].介质写记录[0].地址`。

一旦出现分歧，runner 按执行顺序记录**全局首个分歧**，并把至多 10 个失败写成
失败包 `semverify-out/failures/<case_id>.json`，每个包包含：

1. `recording`：完整录制文档（与 `POST /api/steadiness/recordings` 同形）；
2. `settings`：干净的 `{mode, slots}`；
3. `first_divergence`：路径、`expected`（oracle）、`actual`（生产）；
4. `oracle_trace` / `production_trace`：两侧完整逐步骤语义迹线；
5. `replay.cli`：一条可直接执行的复演命令。

单独复演任一输入：

```sh
# 失败包（重跑当前代码，打印并复现/消除首个分歧；仍分歧则退出码 1）
python3 -m persistscope.semverify case semverify-out/failures/W13_back-slots2.json
# 或直接用空间用例 ID 重新物化输入
python3 -m persistscope.semverify case 'E-L3-001877@back-slots2'
# 或 Witness ID
python3 -m persistscope.semverify case W11@back-slots1
# 或经正在运行的 HTTP 服务复演
python3 -m persistscope.semverify case <bundle.json> --http http://127.0.0.1:8764
```

绿色运行没有失败包；自检会向 `semverify-out/selftest/` 写一个**合成篡改**失败
包，验证“比对器能定位篡改 + 失败包可往返加载”这条负路径本身有效
（`first-divergence-detector` 与 `failure-bundle-roundtrip` 两项自检）。

## 4. 题目特别关注的两组场景（本次实测结论）

### 4.1 同样的末态可以来自不同的确认写和落稳路径

W08/W09/W10 三条不同序列在 `back-slots2` 下都使地址 0 的**末态字节**为
`aa…aa`（VX），但真实写身份与落稳路径不同（数值取自本次 oracle 迹线，生产
迹线逐项相等）：

| 序列 | 末态字节 | 介质真实身份 | 末次/全部落稳原因 | 确认路径 |
| --- | --- | --- | --- | --- |
| W08 `write(fork-write,VX)` → `flush` | `aa…aa` | `fork-write` | `flush` | 普通回写先进缓存确认，显式同步把最新脏版按写序落稳 |
| W09 `write(fork-write,VX)` → `fua(fork-fua,VX)` | `aa…aa` | **`fork-fua`** | `fua` | FUA 用新命令身份立即落稳并把驻留行转干净；旧 `fork-write` 身份从未单独上介质 |
| W10 `write(fork-write,VX)` → `drain(1)` | `aa…aa` | `fork-write` | `drain` | 单块预算按脏版本写序截取最早一块落稳 |

主题断言 `same-endstate-different-paths` 要求：末态字节相同、`(身份, 原因)`
谱系至少两种、且三条序列 oracle 与生产全一致。本次运行 `pass=true`。这说明
仅比对末态字节会掩盖身份与路径差异——本套件在每个步骤比对身份和原因。

### 4.2 一次读可能通过淘汰改变后续恢复值

`back-slots1` 下的因果对照（本次实测）：

- **W11（有淘汰读）**：`write(0,VX,id=put-a)` 后执行 `read(1)`；1 槽已满，
  读缺失准入淘汰地址 0 的脏行 → 先产生 `commit block0 write=put-a cause=evict`
  与 `eviction{block:0,dirty:true,write:put-a}`；随后 `cut` 时缓存里只有地址 1
  的干净读入行，**遗失列表为空**；掉电后 `read(0)` 从稳定介质读到
  `data=aa…aa, write=put-a, source=medium`——淘汰读把本会在掉电中丢失的写
  提前推上了介质，恢复值被这次读改变。链尾 `read(1)` 还会淘汰地址 0 的干净行
  （`eviction{dirty:false}`，无 commit），证明干净淘汰同样留痕。
- **W12（无淘汰对照）**：同样的 `write(0,VX,put-a)` 后直接 `cut`：遗失
  `[{block:0, acknowledged:{aa…aa, put-a}, recovered:{0f…0f, null}}]`；
  掉电后 `read(0)` 恢复到初始种子 `0f…0f`、身份 `null`。

主题断言 `read-eviction-changes-recovery` 要求上述对照的遗失集合与恢复字节
完全符合预言机预测，且生产两侧迹线相等。本次运行 `pass=true`。

此外 W13/W18/W24/W35 覆盖更复杂的同源问题：两槽 LRU 受害者选择、同步后
再写的“新身份遗失 / 旧同步字节恢复”、掉电预热后再写再掉电、以及长链中
多次 cut 的代次与遗失顺序。

## 5. 现有 HTTP 入口核对（28 项，全部通过）

`persistscope.semverify.httpcheck` 像 `persistscope.verify` 一样启动真实
`ThreadingHTTPServer`（临时 SQLite、回环端口、线程服务），但判定仍用
oracle；另起第二个服务验证交接闭环。覆盖：

- `GET /api/steadiness/example` 取随包示例；`POST /recordings` 入库；
  `GET /recordings/{digest}` 按摘要重开；`GET /recordings` 目录；
- 随包 `examples/nameplate.json` 在 `back-slots2` 与 `through-slots2` 下经
  `POST /replay` 的逐事件迹线与 oracle 完全一致；
- `POST /compare`：示例 `back/2 vs through/2` 的差异帧（stable/visible/
  effects 对齐）与**两份独立 oracle 迹线按 comparison 同构标准推导的差异**
  完全一致；同策略对照差异为空；
- 8 个代表见证（W11/W07/W20/W14/W18/W31/W13/W35）经 HTTP 入库+复演与
  oracle 一致；
- 交接闭环：W11 经 `POST /export` 生成交接件 → 另一临时服务 `POST /import`
  入册 → `POST /replay` 的接收端结果与独立 oracle 一致（而不是只核对
  `evidence_digest` 自洽）；篡改策略的交接件被 `/import` 以 422
  `evidence_mismatch` 拒绝且不入库；
- 错误边界经 HTTP 核对：越界地址 400 `bad_number`、非法槽数 400
  `bad_number`、未知摘要 404 `missing_recording`、重复命令 ID 400
  `duplicate_command`、非法块数据 400 `bad_data`、未知路由 404
  `missing_route`；`GET /` 送达含“请求时间轨”的工作台首页。

## 6. 验证预算内是全覆盖还是等价归并

**明确结论：在声明的有限子空间 `S(L=3)` 内，E 层是无归并的全量枚举
（28,956 例次全部实跑并逐字段比对）；L=4 深扫 550,240 例次也已全绿。**
对 `S` 之外的整个输入空间，本套件不声称穷举，而是使用**边界可说明的等价
归并 + 边界锚点**，归并理由与锚点如下：

| 未穷举维度 | 归并/边界论证 | 锚点核对 |
| --- | --- | --- |
| 序列长度 > L | 状态转移是局部的：任意长链都是“当前状态 × 下一条命令”的展开；L=3 已覆盖所有三命令内上下文，而题目点名的长交互链由 37 条 W 见证（最长 14 命令）精确覆盖 | W11–W35，尤其 W35 14 步叙事、W23/W24 双 cut |
| 槽数 ≥ 3 | 本字母表只有 3 个地址；`slots ≥ 地址数` 时缓存永不因容量淘汰，行为与 slots=3 同一平台；slots=1/2 已覆盖全部淘汰/LRU 分支 | W34 在 `slots=3` 与规格上限 `slots=32` 同链核对 |
| drain budget > 脏块数 | 预算只决定 `dirty_sorted[:budget]` 的截取长度；超过列表长度即全部落稳，原因与排序不变；budget=1 已覆盖截取语义 | W15(b=2 恰满)、W16(b=2 溢出)、W33(b=3)、W32(b=32 上限) |
| 地址数 > 3 / 地址号更大 | 状态机对地址键无算术；脏回写按**版本 order** 排序而非地址，快照按 `range(blocks)` 顺序输出；3 地址已产生多键、LRU 与快照排序 | W13/W17/W35 三地址混合；HTTP 随包示例为 blocks=8 |
| 任意块值 | 字节值只参与相等比较与 hex 投影；两种互异写值 × 两个地址已覆盖“同值身份不同”与“异值覆盖”，初始种子/零两种介质值也已覆盖 | W07/W09/W29 同值异身份；W03/W18 异值覆盖 |
| 命令 ID 字面值 | ID 仅作为版本身份字符串透传与唯一性校验；oracle 与生产使用同一输入 ID，身份判定不依赖具体字符 | 全部案例使用语义 ID 或位置 ID；HTTP 负例覆盖重复 ID |
| 录制校验错误分支 | 语义套件只跑合法输入；校验拒绝路径由 HTTP 负例与既有 `python3 -m persistscope.verify`（record 等）覆盖 | 本套件 6 个 HTTP 负例 + 原有 10 个 workflow 核对 |

实际覆盖范围的量化证据有两份，均由运行自动写入 `report.json`：

1. **规则标签矩阵**（从实际生产迹线派生，31 个标签）：例如
   `op.write` 19,535 例次、`commit.fua` 19,469、`read.miss` 11,006、
   `commit.through` 9,757、`op.drain` 8,112、`commit.evict` 1,560
   （其中 `evict.dirty` 1,560 / `evict.clean` 1,358）、`read.hit` 1,245、
   `commit.drain` 1,097、`cut.lost` 563、`commit.flush` 550、
   `read.after-cut` 689、`identity.same-bytes-new-id` 5,203 等；
   每个标签在报告中附带至多 6 个样例用例 ID。
2. **生产模块语句行覆盖**（`sys.settrace` 实测，默认运行开启）：语义核心
   模块 `device / cache / medium / destage / recovery / replay / projection /
   effects / metrics / comparison / handoff / catalog / canonical / binary /
   errors` 语句覆盖率为 96.9%–100%；唯一未命中的核心行是 `cache.insert`
   的防御性 `RuntimeError`（准入前必由 `make_room` 腾位，正常路径不可达）。
   `api` 97.1%、`server` 90.7%（未命中为 413/415/坏 JSON/静态 404 等传输
   错误分支）、`recordings` 86.8% 与 `validation` 83.3%（未命中为名称/基数/
   摘要格式等校验拒绝分支）。完整未命中行号见 `semverify-out/report.md` 第 7 节。

## 7. 灵敏度自检：注入故障必须被抓到

为证明套件不是“两边同构所以永远一致”，在 `/tmp/mutlab` 中复制项目并对**生产
代码**注入两类真实故障后运行同一套件（oracle 保持未改）：

| 实验 | 注入突变 | 套件结果 | 首个分歧 |
| --- | --- | --- | --- |
| m1 | `cache.make_room` 中 `popitem(last=False)` 改为 `popitem(last=True)`（LRU 变 MRU） | `--quick` 退出码 1，9 个分歧，写出 8 个失败包 | `W13@back-slots2`：第 4 步准入第三地址时淘汰提交地址，oracle 预期受害者块 **1**（touch 后 LRU 为 w-b），突变实际提交块 **0** |
| m2 | `Cache.dirty` 排序键由版本 `order` 改为地址号（预算写序错误） | 默认 L=3 退出码 1，51 个分歧，E 层 48 个 | `E-L3-001877@back-slots2`：序列 `write(1,VY) → write(0,VX) → drain(1)`，正确写序应先落稳块 1（`commits[0].block=1`），突变按地址先落稳块 0（实际 `0`）；`case 'E-L3-001877@back-slots2'` 可从空间 ID 重建输入并复现同一分歧 |

m1 的失败包经 `semverify case <bundle>` 重放，在修复失败包设置纯净度后
稳定复现记录中的首个分歧（退出码 1）；绿色工作树上同一 `case` 命令退出码 0。
套件内置的合成篡改自检也验证比对器能在 `events[0].blocks[0].stable.write`
处定位身份篡改。

## 8. 复跑与产物

```sh
python3 -m persistscope.semverify            # 默认 L=3 全量 + W + HTTP + 自检 + 行覆盖，约 19s
python3 -m persistscope.semverify --deep     # L=4 550,240 例次深扫（建议加 --no-coverage，约 60s）
python3 -m persistscope.semverify --quick    # L=2 冒烟
python3 -m persistscope.semverify space       # 只打印子空间与计数
python3 -m unittest discover -s tests -v     # 6 个 stdlib unittest（含 runner 快速全绿）
python3 -m persistscope.verify all           # 既有生产工作流核对，保持全绿
```

退出码：0 全部一致；1 存在语义/HTTP/自检分歧（失败包已落盘）；2 用例输入
无法识别或 HTTP 复演传输失败。产物目录 `semverify-out/` 已加入 `.gitignore`；
本文件与 `persistscope/semverify/`、`tests/test_semverify.py`、`scripts/`
是随仓库交付的验证资产，报告中的计数由代码在每次运行时重新计算，不依赖手工
维护。
