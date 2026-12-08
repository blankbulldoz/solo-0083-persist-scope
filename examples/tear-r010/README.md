# r010 · 两邻块亚块撕裂最小复核例

本目录是「现场声称掉电后发生亚块撕裂」的最小可复核例子，配套分析见
[`TEAR_ANALYSIS.md`](./TEAR_ANALYSIS.md)。它**不修改稳界工作台模型**，而是：

1. `recording.json` —— 一份合法的稳界格式 `1` 录制（2 个相邻逻辑块、6 条命令），
   可直接用现有工作台打开、复演、导出交接件；
2. `tear_case.json` —— 独立物理层假设（对齐 / 错位 PAU 布局、切点、字节掩码）、
   两段证据等价演练 D-α/D-β 的手算 oracle、现场样本与预期裁决；
3. `check_tear_case.py` —— 仅用标准库 + 仓内 `persistscope` 的核对器：
   - 用工作台自身代码重放轨迹、计算 `recording_digest`/`evidence_digest`、
     导出并跨目录复算交接件、验证篡改拒绝、走真实 HTTP API；
   - 用**独立的** PAU 字节引擎穷举可达切点与字节组合，核对全部手算 oracle，
     并对现场样本做可达性/代际混合分类。

## 一键复算

```sh
python3 examples/tear-r010/check_tear_case.py
# 隔离模式同样可跑：
python3 -I examples/tear-r010/check_tear_case.py
```

预期：`全部 49 项核对通过`，退出码 0。产物写入 `out/`：

| 文件 | 内容 |
| --- | --- |
| `out/tear-report.json` | 摘要绑定、轨迹断言、枚举计数、双演练推导、样本裁决总报告 |
| `out/workbench-replay.json` | 现有工作台对该录制的完整复演文档 |
| `out/handoff-package.json` | 用现有 `/export` 同构代码生成的 v1 交接件（已通过导入复算与篡改拒绝测试） |
| `out/reachable-misaligned.json` | 错位布局的 6 个 PAU 编程载荷、7 个粗切点映像与字节掩码可达投影 |

## 用浏览器工作台手工复现

```sh
python3 -m persistscope --port 8764
```

打开 <http://127.0.0.1:8764>，在导入处选择本目录 `recording.json`
（策略选「回写」、缓存槽 2，与 `tear_case.json` 的绑定设置一致），
在时间轨选中 `power-cut` 即可看到两条遗失写身份与整块恢复证据；
也可直接导入 `out/handoff-package.json`（含 `evidence_digest`，走交接件导入路径）。

## 关键结果（详见分析文档）

- 工作台证据摘要（back/slots=2）：
  `37feecdfd0d4ebbc8ce1f02f77592e6db06ab6d628eb20c90580a0fc571a5e7f`
- 两段演练产生**同一份**现有事件证据，但对共享物理组 G 的结论不同：
  - D-α（write-a 序列完成、write-b 未开始）：`G = acadaeaf10111213`
  - D-β（共享 PAU 第二次编程内部字节撕裂）：`G = acadaeafb01112b3`
