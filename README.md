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

## 有界生产核对

```sh
python3 -m persistscope.verify all
```

此命令启动临时目录中的真实 HTTP 服务并对代表输入复演，结束自动清理临时数据。可换成 `record`、`read`、`write`、`drain`、`flush`、`fua`、`cut`、`compare`、`inspect`、`handoff` 查看单项。

## 独立语义验证（可重复）

`persistscope.verify` 与交接导入都调用同一个复演器；“重算吻合”只证明可复现。
`persistscope.semverify` 另写了一份只依据 `PROJECT_SPEC.md` 的独立参照模型
（`persistscope/semverify/oracle.py`，仅用标准库、不导入任何生产模块，自检会
静态把守这条边界），由它在每一步判定主机值、介质值、真实写身份与落稳原因，
再与生产复演及真实 HTTP 入口的结果逐字段比对。

```sh
python3 -m persistscope.semverify                 # 默认：有限子空间 L=3 全量 28,956 例次 + 37 条见证链 + 28 项 HTTP 边界（约 16s，含行覆盖）
python3 -m persistscope.semverify --deep         # L=4 全量 550,240 例次（约 60s，--no-coverage 时）
python3 -m persistscope.semverify --quick        # L=2 冒烟（1,520 例次）
python3 -m persistscope.semverify --no-coverage   # 跳过行覆盖追踪，全量 L=3 约 3s
python3 -m persistscope.semverify space          # 公布字母表、长度界与计数
python3 -m persistscope.semverify case <失败包.json>   # 单独复演某个失败输入或空间用例 ID
python3 -m unittest discover -s tests -v          # 标准库 unittest 子集
bash scripts/semverify.sh                         # 等价 shell 入口
```

运行产物在 `semverify-out/`：`report.md` / `report.json` 公布子空间长度界、
实际标签覆盖矩阵、生产模块语句覆盖、主题核对与 HTTP 结果；任何分歧都会在
`semverify-out/failures/` 写失败包，内含**可单独复演的完整录制+设置**、
独立 oracle 迹线、生产迹线和**首个分歧**（路径/预期/实际），可用
`case` 子命令或对 HTTP 入口 `POST /recordings` + `/replay` 复演。

子空间固定 3 个地址（下限 2）、2 种写值、初始种子映像、`back/through ×
1/2 槽` 网格与 19 个命令符号（读/写/FUA×地址×值、budget 1/2、flush、cut）；
L=3 内全部序列穷举、不做归并，更长的关键交互由 37 条具名见证链（最长 14 条
命令）覆盖。完整边界、等价归并说明与故障注入验证记录见
[`docs/SEMANTIC_VERIFICATION.md`](docs/SEMANTIC_VERIFICATION.md)。自动化测试套件延后。
