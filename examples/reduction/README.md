# 交班小录制：cut-field @ 块 0 掉电见证约简

本目录是 `examples/reduce_witness.json`（30 条命令的现场长录制）在策略
**易失回写 / 3 缓存槽**下，针对操作者选定的掉电事件 `cut-field` 与**块 0**
做见证约简后的交班产物。原始长录制保持不动：`../reduce_witness.json`。

## 见证（身份维度，不是字节维度）

| 维度 | 原始长录制 | 约简小录制 |
| --- | --- | --- |
| 掉电事件 | `cut-field`（原 #27） | `cut-field`（约简 #6，请求 ID 不变） |
| 块地址 | 0 | 0 |
| 本次被丢弃的已确认写 | `w-lost` | `w-lost` |
| 掉电后恢复的稳定版本 | `w-stable` | `w-stable` |
| 两个版本字节 | `c0dec0de…c0de`（32 hex，完全相同） | 同左 |

`w-stable` 与 `w-lost` 字节相同但是两条不同请求写身份：约简前后都按请求 ID
区分，没有把同值复写折叠成同一个版本。原始轨迹中 `w-stable` 先被读
`rd-evict-stable`（读新块 3 未命中、缓存满）以**淘汰**原因落稳到块 0 介质；
随后同值新写 `w-lost` 驻留为脏版本，在 `cut-field` 时被丢弃，恢复到介质上的
`w-stable`。掉电后的 `after-recover-0` 读回字节也是 `w-stable`。

## 约简结果：30 → 6（删除 24 条，约简 80.0%）

保留的 6 条命令（顺序与原 ID 均来自原录制）：

1. `w-stable`（写块 0）——恢复版本 `w-stable` 的写身份来源，回写后脏驻留；
2. `chain-fill-2`（写块 2）——占满 3 槽的压力 filler，使后续读淘汰成立；
3. `chain-order-touch`（读块 1）——在约简集中以介质缺失读补入第 3 个槽位，
   决定 `rd-evict-stable` 的 `make_room` 淘汰对象是块 0；
4. `rd-evict-stable`（读块 3）——★读触发淘汰：把块 0 的脏版本 `w-stable`
   先落稳，这是“恢复同一个稳定版本”的直接机制；
5. `w-lost`（写块 0，与 `w-stable` 同字节）——★切点被丢弃的同一个已确认写；
   其准入同时淘汰块 2 的 `chain-fill-2`；
6. `cut-field`（掉电）——操作者锚定的同一掉电事件。

被删除的 24 条（每条删除尝试都经一次完整复演确认见证仍成立，详见报告 `audit`）：

`field-warm`、`noise-a1`、`noise-a2`、`noise-flush-early`、`noise-drain-null`、
`noise-touch-1`、`noise-touch-2`、`noise-same-x1`、`noise-same-x2`、
`noise-fua-2`、`chain-fill-1`、`press-w4`、`tap-clean-b3`、`guard-lost-0`、
`press-w5`、`tap-clean-b3-2`、`guard-lost-0-2`、`cancel-dup-read`、
`cancel-dup-read-2`、`cancel-pair-w`、`cancel-pair-r`、`after-recover-0`、
`tail-write`、`tail-flush`。

这些步骤覆盖了要求的三类干扰：读触发淘汰的额外变体与 LRU 触摸对、
同值覆盖噪声对（`noise-same-x1/2`）与目标同值对（`w-stable/w-lost`）、
彼此抵消的重复读与写-读顺序干扰（`cancel-dup-read*`、`cancel-pair-w/r`、
`noise-touch-1/2`），以及掉电后的复查与尾部同步。

## 逐项核对与预算承诺

- 搜索预算 512 次复演检查，实际用 **50** 次（含基线与最终复算记账口径见报告
  `budget`），未触顶。
- 贪心逐条删除跑到整轮零删除，终轮证书对 5 个非锚点保留项逐一反证：
  删除 `w-stable` / `chain-fill-2` / `chain-order-touch` / `rd-evict-stable`
  都会使恢复身份从 `w-stable` 退化为初始映像 `1111…`；删除 `w-lost` 会使
  块 0 的切点遗失行消失。报告 `certificate[].explanation` 给出每项的字段级
  见证差异和落稳链变化（例如删掉 `rd-evict-stable` 后
  “由 `rd-evict-stable` 以淘汰把 `w-stable` 落稳的链段消失”）。
- 成组核对已试全部 10 个命令对与连续 3/4 步窗口（共 5 个窗口），均不能再缩。
- 承诺边界：只声明**单条不可删**且已查成组（两两、连续 3–4 步）均不可删；
  未枚举任意更大子集，因此不宣称数学全局最小。预算不足时报告的
  `uncertainty` 会列出未核对项（见引擎 `budget=12` 的离线测试）。

## 产物与复算

- `reduce_witness.reduced.json`：约简录制（格式 `1`，原请求 ID 保留，可直接
  用现有 `replay` / 导入流程打开）。
- `reduce_witness.handoff.json`：绑定规范化录制、`back/slots=3` 与证据摘要的
  交接件；收件端 `POST /api/steadiness/import` 会先重算，吻合才入册。
  其 `recording_digest` 为
  `074a60ce48e6be6fe7223830f4311e79b5dcb3675ce46e3d7da34fec32e21aa3`。
- `reduce_witness.report.json`：完整机器可读报告
  （schema `persistscope-reduce-report/1`），含原始/复算见证、删除清单、
  保留步骤角色与实际足迹、逐项证书、全部审计试验、不确定性与内嵌交接件。

交班复算任选其一：

```sh
# 生产工作流（HTTP 边界：约简、证书、交接导入另一目录复算、预算不足路径）
python3 -m persistscope.verify reduce

# 重新生成上述产物
python3 -m persistscope.reduce \
  --recording ../reduce_witness.json --cut cut-field --block 0 \
  --mode back --slots 3 --budget 512 --out .

# 浏览器：启动工作台后，把 reduce_witness.handoff.json 拖入页面即可导入并复演
python3 -m persistscope --port 8764
```

也可以在网页「掉电见证约简」标签页中选择事件与块、设置预算后重新约简，
并一键在时间轨复演约简版或下载交接件/完整报告。
