#!/usr/bin/env python3
"""r010 亚块撕裂最小例 · 可复核核对器（仅标准库 + 仓内 persistscope）。

两层独立核对：

A. 现有稳界工作台轨迹
   - 用 persistscope 自身的解析/复演/交接代码重放 recording.json（back/slots=2）；
   - 断言命令序列、块级提交、cut 遗失证据与掉电后读值；
   - 计算 recording_digest / evidence_digest，导出交接件并在临时目录复算入册，
     再验证篡改证据摘要被拒绝；
   - 另起真实 HTTP 服务（与浏览器同一 API 边界）走 /recordings、/replay、/export；
   - 对照 through/slots=2，证明交接件摘要绑定策略。

B. 独立字节推导（不调用 persistscope 的 medium/recovery）
   - 直接读 recording.json 的原始 JSON 字节，按 tear_case.json 的几何/假设实现
     PAU 拆分、读-改-写载荷、切点模拟与字节掩码枚举；
   - 逐行核对 layout_oracles 与两段演练 D-α/D-β 的手算 oracle；
   - 穷举保守可达集合，对现场样本做可达性/代际混合分类并核对预期；
   - 写出 out/tear-report.json、out/workbench-replay.json、
     out/handoff-package.json、out/reachable-misaligned.json。

用法：
    python3 examples/tear-r010/check_tear_case.py
    python3 -I examples/tear-r010/check_tear_case.py   # 隔离模式亦可
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from copy import deepcopy
from itertools import product
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

OUT = HERE / "out"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(f"核对失败：{name} {detail}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                   encoding="utf-8")


# ---------------------------------------------------------------------------
# A. 现有工作台轨迹复算
# ---------------------------------------------------------------------------

def check_workbench(raw_rec: dict, case: dict) -> dict:
    from persistscope.canonical import fingerprint
    from persistscope.catalog import Catalog
    from persistscope.errors import InputError
    from persistscope.handoff import export_recording, import_recording
    from persistscope.recordings import parse_recording
    from persistscope.replay import replay
    from persistscope.server import open_server
    from persistscope.settings import parse_settings

    settings_doc = case["workbench_settings"]
    recording = parse_recording(raw_rec)
    settings = parse_settings(settings_doc)
    result = replay(recording, settings)

    events = {e["command"]["id"]: e for e in result["events"]}
    expected_ids = ["warm0", "write-a", "write-b", "power-cut", "recover0", "recover1"]
    check("工作台/命令序列与录制一致",
          [e["command"]["id"] for e in result["events"]] == expected_ids,
          str([e["command"]["id"] for e in result["events"]]))

    I0 = raw_rec["initial"][0]["data"]
    I1 = raw_rec["initial"][1]["data"]
    A = next(c["data"] for c in raw_rec["commands"] if c["id"] == "write-a")
    B = next(c["data"] for c in raw_rec["commands"] if c["id"] == "write-b")

    wa = events["write-a"]
    wb = events["write-b"]
    check("工作台/back 策略下 write-a 不产生介质提交",
          wa["effects"]["commits"] == [] and wa["blocks"][0]["stable"]["data"] == I0
          and wa["blocks"][0]["visible"]["data"] == A
          and wa["blocks"][0]["visible"]["write"] == "write-a"
          and wa["blocks"][0]["residency"] == "dirty")
    check("工作台/back 策略下 write-b 不产生介质提交",
          wb["effects"]["commits"] == [] and wb["blocks"][1]["stable"]["data"] == I1
          and wb["blocks"][1]["visible"]["data"] == B
          and wb["blocks"][1]["visible"]["write"] == "write-b"
          and wb["blocks"][1]["residency"] == "dirty")

    cut = events["power-cut"]
    lost = cut["effects"]["lost"]
    check("工作台/cut 代次递增", cut["epoch"] == 1)
    check("工作台/cut 记录两条遗失写且按写序",
          [item["block"] for item in lost] == [0, 1]
          and lost[0]["acknowledged"] == {"data": A, "write": "write-a"}
          and lost[0]["recovered"] == {"data": I0, "write": None}
          and lost[1]["acknowledged"] == {"data": B, "write": "write-b"}
          and lost[1]["recovered"] == {"data": I1, "write": None},
          json.dumps(lost, ensure_ascii=False))

    r0 = events["recover0"]["effects"]["read"]
    r1 = events["recover1"]["effects"]["read"]
    check("工作台/掉电后读回初值",
          r0 == {"block": 0, "data": I0, "write": None, "source": "medium"}
          and r1 == {"block": 1, "data": I1, "write": None, "source": "medium"},
          json.dumps([r0, r1], ensure_ascii=False))
    check("工作台/摘要计数",
          result["summary"] == {"stable_writes": 0, "commit_causes": {},
                                 "read_hits": 0, "read_misses": 3,
                                 "lost_writes": 2, "peak_dirty": 2},
          json.dumps(result["summary"], ensure_ascii=False))

    package = export_recording(recording, settings)
    rec_digest = package["recording_digest"]
    ev_digest = package["evidence_digest"]
    check("工作台/摘要绑定",
          rec_digest == fingerprint(recording.document())
          and ev_digest == fingerprint(result) and len(rec_digest) == 64
          and len(ev_digest) == 64,
          f"recording={rec_digest[:16]}… evidence={ev_digest[:16]}…")

    # 交接件在全新目录复算入册
    with tempfile.TemporaryDirectory(prefix="tear-r010-") as tmp:
        catalog = Catalog(Path(tmp) / "receiver.sqlite3")
        saved = import_recording(package, catalog)
        check("工作台/交接件独立目录复算入册", saved["digest"] == rec_digest)
        reopened = catalog.get(rec_digest)
        check("工作台/接收端重放证据逐字节一致", replay(reopened, settings) == result)

        tampered = deepcopy(package)
        tampered["evidence_digest"] = "0" * 64
        rejected = False
        try:
            import_recording(tampered, catalog)
        except InputError as exc:
            rejected = exc.code == "evidence_mismatch"
        check("工作台/篡改证据摘要的交接件被拒绝", rejected)

    # 真实 HTTP 边界（浏览器同一 API）
    http_view = http_replay(raw_rec, settings_doc, package)
    check("工作台/HTTP /recordings+/replay 与进程内复演一致", http_view["replay"] == result)
    check("工作台/HTTP /export 证据摘要一致", http_view["export"]["evidence_digest"] == ev_digest)

    # 对照策略：through 下两条写确认时即落稳，cut 无遗失
    from persistscope.settings import Settings
    through = replay(recording, Settings("through", 2))
    t_events = {e["command"]["id"]: e for e in through["events"]}
    check("工作台/直写对照：write-a 立即提交且 cut 无遗失",
          t_events["write-a"]["effects"]["commits"][0]["write"] == "write-a"
          and t_events["write-a"]["effects"]["commits"][0]["cause"] == "through"
          and t_events["power-cut"]["effects"]["lost"] == []
          and t_events["recover0"]["effects"]["read"]["data"] == A
          and t_events["recover1"]["effects"]["read"]["data"] == B)
    through_digest = fingerprint(through)

    write_json(OUT / "workbench-replay.json", result)
    write_json(OUT / "handoff-package.json", package)
    return {
        "recording_digest": rec_digest,
        "evidence_digest": ev_digest,
        "settings": settings_doc,
        "event_ids": expected_ids,
        "cut_lost": lost,
        "summary": result["summary"],
        "through_evidence_digest": through_digest,
        "http": "ok",
        "handoff_roundtrip": "ok",
        "tamper_rejected": "evidence_mismatch",
    }


def http_request(root: str, route: str, document=None):
    data = None if document is None else json.dumps(document).encode("utf-8")
    req = Request(root + "/api/steadiness" + route, data=data,
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.load(resp)
    except HTTPError as exc:
        with exc:
            return exc.code, json.load(exc)


def http_replay(raw_rec: dict, settings_doc: dict, package: dict) -> dict:
    from persistscope.server import open_server
    with tempfile.TemporaryDirectory(prefix="tear-http-") as tmp:
        server = open_server(0, Path(tmp) / "http.sqlite3")
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                                 daemon=True)
        worker.start()
        try:
            root = f"http://127.0.0.1:{server.server_port}"
            code, receipt = http_request(root, "/recordings", raw_rec)
            assert code == 200, receipt
            digest = receipt["digest"]
            code, replay_doc = http_request(root, "/replay",
                                            {"digest": digest, "settings": settings_doc})
            assert code == 200, replay_doc
            code, export_doc = http_request(root, "/export",
                                            {"digest": digest, "settings": settings_doc})
            assert code == 200, export_doc
            assert export_doc["recording_digest"] == package["recording_digest"]
            return {"replay": replay_doc, "export": export_doc}
        finally:
            server.shutdown()
            worker.join(timeout=5)


# ---------------------------------------------------------------------------
# B. 独立物理 PAU 字节推导
# ---------------------------------------------------------------------------

def initial_physical_image(raw_rec: dict, geom: dict) -> bytearray:
    """从录制原始 initial 块构造物理窗口初值；未被逻辑区覆盖的坐标填 neighbor_fill。"""
    u = geom["pau_size"]
    origin = geom["logical_origin"]
    lo, hi = geom["physical_window"]
    fill = int(geom["neighbor_fill"] or "00", 16)
    img = bytearray([fill]) * (hi - lo)
    for row in raw_rec["initial"]:
        block = row["block"]
        data = bytes.fromhex(row["data"])
        for j, value in enumerate(data):
            q = 16 * block + j + origin
            if lo <= q < hi:
                img[q - lo] = value
    return img


def lower_programs(raw_rec: dict, geom: dict, write_ids: list[str]) -> list[dict]:
    """把录制中的逻辑写拆成有序 PAU 编程；RMW 载荷在模拟时按当前映像计算。"""
    u = geom["pau_size"]
    origin = geom["logical_origin"]
    commands = {c["id"]: c for c in raw_rec["commands"]}
    programs = []
    seq = 0
    for write_id in write_ids:
        cmd = commands[write_id]
        block = cmd["block"]
        data = bytes.fromhex(cmd["data"])
        q_log0 = 16 * block + origin
        q_log1 = q_log0 + 16
        for k in range(q_log0 // u, (q_log1 - 1) // u + 1):
            p0, p1 = k * u, (k + 1) * u
            programs.append({
                "seq": seq, "write": write_id, "pau_index": k,
                "p0": p0, "p1": p1, "u": u,
                "write_q0": q_log0, "write_q1": q_log1, "data": data,
            })
            seq += 1
    return programs


def payload_for(program: dict, image: bytearray, lo: int) -> bytes:
    """计算一次 PAU 编程的完整载荷：逻辑写覆盖字节取新值，其余字节 RMW 取当前介质。"""
    payload = bytearray(program["u"])
    for j, q in enumerate(range(program["p0"], program["p1"])):
        if program["write_q0"] <= q < program["write_q1"]:
            payload[j] = program["data"][q - program["write_q0"]]
        else:
            payload[j] = image[q - lo]
    return bytes(payload)


def apply_full(program: dict, image: bytearray, lo: int) -> None:
    payload = payload_for(program, image, lo)
    image[program["p0"] - lo:program["p1"] - lo] = payload


def run_cut(initial: bytearray, programs: list[dict], geom: dict, cut: dict) -> bytes:
    lo = geom["physical_window"][0]
    image = bytearray(initial)
    kind = cut["kind"]
    if kind == "gap_after_programs":
        for program in programs[:cut["completed"]]:
            apply_full(program, image, lo)
        return bytes(image)
    if kind == "inside_program":
        index = cut["program_index"]
        mask = cut["mask"]
        program = programs[index]
        if len(mask) != program["u"] or any(bit not in (0, 1) for bit in mask):
            raise ValueError(f"掩码必须是长度 {program['u']} 的 0/1 序列：{mask}")
        for prior in programs[:index]:
            apply_full(prior, image, lo)
        payload = payload_for(program, image, lo)
        start = program["p0"] - lo
        for j, bit in enumerate(mask):
            if bit:
                image[start + j] = payload[j]
        return bytes(image)
    raise ValueError(f"未知切点类型：{kind}")


def to_logical(physical: bytes, geom: dict, block_count: int) -> bytes:
    origin = geom["logical_origin"]
    lo = geom["physical_window"][0]
    out = bytearray(block_count * 16)
    for x in range(block_count * 16):
        q = x + origin
        out[x] = physical[q - lo]
    return bytes(out)


def group_hex(physical: bytes, geom: dict, q0: int, q1: int) -> str:
    lo = geom["physical_window"][0]
    return physical[q0 - lo:q1 - lo].hex()


def enumerate_reachable(raw_rec: dict, case: dict, geom: dict) -> dict:
    initial = initial_physical_image(raw_rec, geom)
    programs = lower_programs(raw_rec, geom, case["write_sequence"])
    block_count = raw_rec["blocks"]

    coarse = []
    for k in range(len(programs) + 1):
        phys = run_cut(initial, programs, geom,
                       {"kind": "gap_after_programs", "completed": k})
        coarse.append({"completed": k,
                       "physical_hex": phys.hex(),
                       "logical_hex": to_logical(phys, geom, block_count).hex()})

    byte_images: set[str] = set()
    group_values: dict[str, set[str]] = {g["id"]: set() for g in case["group_definitions"]
                                         if g["geometry"] == geom["id"]}
    for index, program in enumerate(programs):
        for mask in product((0, 1), repeat=program["u"]):
            phys = run_cut(initial, programs, geom,
                           {"kind": "inside_program", "program_index": index,
                            "mask": list(mask)})
            byte_images.add(to_logical(phys, geom, block_count).hex())
            for group in case["group_definitions"]:
                if group["geometry"] == geom["id"]:
                    q0, q1 = group["physical_range"]
                    group_values[group["id"]].add(group_hex(phys, geom, q0, q1))

    reachable_logical = {row["logical_hex"] for row in coarse} | byte_images
    # 各程序在确定性顺序流中的真实发载荷（RMW 字节取前序程序落稳后的当前映像）
    program_docs = []
    for index, program in enumerate(programs):
        prefix = bytearray(initial)
        for prior in programs[:index]:
            apply_full(prior, prefix, geom["physical_window"][0])
        program_docs.append({"seq": program["seq"], "write": program["write"],
                             "pau": program["pau_index"], "range": [program["p0"], program["p1"]],
                             "payload_hex": payload_for(program, prefix,
                                                         geom["physical_window"][0]).hex()})
    return {"geom": geom, "initial_physical_hex": bytes(initial).hex(),
            "programs": program_docs,
            "coarse": coarse, "byte_reachable_count": len(byte_images),
            "reachable_logical_count": len(reachable_logical),
            "reachable_logical": reachable_logical,
            "group_values": {k: sorted(v) for k, v in group_values.items()}}


def locate_target(raw_rec: dict, target_hex: str, enum: dict, case: dict) -> list[str]:
    """在枚举结果中定位某个逻辑映像由哪些切点/掩码产生（最多返回若干描述）。"""
    geom = enum["geom"]
    initial = initial_physical_image(raw_rec, geom)
    programs = lower_programs(raw_rec, geom, case["write_sequence"])
    descriptors = []
    for row in enum["coarse"]:
        if row["logical_hex"] == target_hex:
            descriptors.append(f"{geom['id']}:gap k={row['completed']}")
    for index, program in enumerate(programs):
        for mask in product((0, 1), repeat=program["u"]):
            phys = run_cut(initial, programs, geom,
                           {"kind": "inside_program", "program_index": index,
                            "mask": list(mask)})
            if to_logical(phys, geom, raw_rec["blocks"]).hex() == target_hex:
                descriptors.append(
                    f"{geom['id']}:inside program#{index} mask={''.join(map(str, mask))}")
                if len(descriptors) >= 12:
                    return descriptors
    return descriptors


def generation_attribution(raw_rec: dict, image_hex: str) -> dict:
    """把采样逻辑映像的每个字节归因到录制中的初值/写载荷代际（本例标记可唯一归因）。"""
    image = bytes.fromhex(image_hex)
    initial = {row["block"]: bytes.fromhex(row["data"]) for row in raw_rec["initial"]}
    writes: dict[int, list[tuple[str, bytes]]] = {}
    for cmd in raw_rec["commands"]:
        if cmd["op"] in ("write", "fua"):
            writes.setdefault(cmd["block"], []).append((cmd["id"], bytes.fromhex(cmd["data"])))
    per_block = {}
    mixed = False
    for block in range(raw_rec["blocks"]):
        gens = [("initial", initial.get(block, bytes(16)))] + writes.get(block, [])
        tags: set[str] = set()
        position_tags = []
        for j in range(16):
            candidates = [name for name, payload in gens if payload[j] == image[16 * block + j]]
            position_tags.append(candidates)
            tags.update(candidates)
        write_tags = {name for name in tags if name != "initial"}
        block_mixed = bool(write_tags) and "initial" in tags
        mixed = mixed or block_mixed
        per_block[str(block)] = {"position_candidates": position_tags,
                                 "generations_present": sorted(tags),
                                 "mixed_initial_and_write": block_mixed}
    return {"per_block": per_block, "mixed_generation_block": mixed}


def check_physical(raw_rec: dict, case: dict, wb: dict) -> dict:
    geoms = {g["id"]: g for g in case["geometries"]}
    enums = {gid: enumerate_reachable(raw_rec, case, geom)
             for gid, geom in geoms.items()}

    # 1) 布局 oracle（粗粒度切点全表）
    for row in case["layout_oracles"]:
        gid = row["geometry"]
        enum = enums[gid]
        derived = next(c for c in enum["coarse"]
                       if c["completed"] == row["cut"]["completed"])
        check(f"字节推导/布局 oracle {gid} k={row['cut']['completed']} 逻辑映像",
              derived["logical_hex"] == row["expected_logical_image_hex"],
              f"derived={derived['logical_hex']}")
        if "expected_G_hex" in row:
            group = next(g for g in case["group_definitions"]
                         if g["geometry"] == gid and g["id"] == "G-shared-Q2")
            ghex = group_hex(bytes.fromhex(derived["physical_hex"]), geoms[gid],
                              *group["physical_range"])
            check(f"字节推导/共享组 G {gid} k={row['cut']['completed']}",
                  ghex == row["expected_G_hex"], f"derived G={ghex}")

    # 2) 两段证据等价演练
    drill_results = []
    group_by_id = {g["id"]: g for g in case["group_definitions"]}
    for drill in case["drills"]:
        gid = drill["geometry"]
        geom = geoms[gid]
        initial = initial_physical_image(raw_rec, geom)
        programs = lower_programs(raw_rec, geom, case["write_sequence"])
        phys = run_cut(initial, programs, geom, drill["cut"])
        logical_hex = to_logical(phys, geom, raw_rec["blocks"]).hex()
        group = group_by_id[drill["group"]]
        ghex = group_hex(phys, geom, *group["physical_range"])
        check(f"演练/{drill['id']} G 字节与手算 oracle 一致",
              ghex == drill["expected_group_hex"], f"G={ghex}")
        check(f"演练/{drill['id']} 逻辑映像与手算 oracle 一致",
              logical_hex == drill["expected_logical_image_hex"])
        drill_results.append({
            "id": drill["id"], "name": drill["name"], "geometry": gid,
            "cut": drill["cut"], "derived_group_hex": ghex,
            "oracle_group_hex": drill["expected_group_hex"],
            "derived_logical_hex": logical_hex,
            "evidence_digest": wb["evidence_digest"],
            "conclusion_on_G": drill["conclusion_on_G"],
        })

    g_alpha = drill_results[0]["derived_group_hex"]
    g_beta = drill_results[1]["derived_group_hex"]
    check("等价性/两演练的现有事件证据摘要相同",
          all(d["evidence_digest"] == wb["evidence_digest"] for d in drill_results))
    check("区分性/两演练对组 G 的恢复字节结论不同", g_alpha != g_beta,
          f"D-α G={g_alpha} vs D-β G={g_beta}")

    # 3) 现场样本分类（保守可达集合 = 两几何 × 粗/细切点的并集）
    union_reachable = set()
    for enum in enums.values():
        union_reachable |= enum["reachable_logical"]
    sample_results = []
    for sample in case["field_samples"]:
        target = sample["hex"]
        reachable = target in union_reachable
        attr = generation_attribution(raw_rec, target)
        matched = [] if not reachable else locate_target(
            raw_rec, target,
            enums[next(gid for gid in enums if target in enums[gid]["reachable_logical"])],
            case)
        # locate 只在第一个命中的几何里找描述；再补全另一几何的粗表描述
        for gid, enum in enums.items():
            if target in enum["reachable_logical"] and not any(m.startswith(gid) for m in matched):
                matched += [f"{gid}:reachable-in-set"]
        ok_reach = reachable == sample["expected_reachable"]
        ok_mix = attr["mixed_generation_block"] == sample["expected_mixed_generation_block"]
        check(f"样本分类/{sample['id']} 可达性", ok_reach,
              f"reachable={reachable} expected={sample['expected_reachable']}")
        check(f"样本分类/{sample['id']} 代际混合签名", ok_mix,
              f"mixed={attr['mixed_generation_block']}")
        sample_results.append({"id": sample["id"], "hex": target,
                               "reachable_under_declared_assumptions": reachable,
                               "matched_loci": matched[:12],
                               "attribution": attr,
                               "expected_class": sample["expected_class"],
                               "classification_matches_oracle": ok_reach and ok_mix})

    # 4) 关键排除命题的独立断言：顺序禁止组合不在任何几何可达集
    forbidden = next(s for s in case["field_samples"] if s["id"] == "S4-order-forbidden-cross")["hex"]
    check("排除/写序约束禁止组合确实不在保守可达集", forbidden not in union_reachable)
    impossible = next(s for s in case["field_samples"] if s["id"] == "S3-impossible-alphabet")["hex"]
    check("排除/越界字节字母表组合确实不在保守可达集", impossible not in union_reachable)

    # 写出枚举明细（错位几何，体量小且是双写共享的舞台）
    mis = enums["misaligned-u8-phase4"]
    write_json(OUT / "reachable-misaligned.json", {
        "geometry": mis["geom"],
        "initial_physical_hex": mis["initial_physical_hex"],
        "programs": mis["programs"],
        "coarse_cut_images": mis["coarse"],
        "byte_tear_reachable_logical_count": mis["byte_reachable_count"],
        "group_projection_values": mis["group_values"],
        "note": "byte_tear 为每个在途 PAU 的逐字节新旧掩码穷举；RMW 保留字节上掩码冗余故存在同像。",
    })

    report_physical = {
        "assumptions": case["physical_assumptions"],
        "geometries_summary": {
            gid: {"program_count": len(e["programs"]),
                  "coarse_images": [c["logical_hex"] for c in e["coarse"]],
                  "byte_tear_reachable_count": e["byte_reachable_count"],
                  "distinct_reachable_logical_images": e["reachable_logical_count"],
                  "group_projection": e["group_values"]}
            for gid, e in enums.items()
        },
        "drills": drill_results,
        "equivalence": {
            "shared_evidence_digest": wb["evidence_digest"],
            "drill_evidence_identical": True,
            "group_G_conclusions_differ": True,
            "G_alpha": g_alpha, "G_beta": g_beta,
        },
        "samples": sample_results,
    }
    return report_physical


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    raw_rec = load_json(HERE / "recording.json")
    case = load_json(HERE / "tear_case.json")
    case["_block_count"] = raw_rec["blocks"]

    print("=" * 78)
    print("A. 现有稳界工作台轨迹（persistscope 复演 + HTTP 边界 + 交接件）")
    print("=" * 78)
    wb = check_workbench(raw_rec, case)

    print("=" * 78)
    print("B. 独立物理 PAU 字节推导（对齐/错位布局 · 切点枚举 · 等价演练 · 样本分类）")
    print("=" * 78)
    physical = check_physical(raw_rec, case, wb)

    report = {"case_id": case["case_id"], "spec_version": case["spec_version"],
              "recording_file": "recording.json", "case_file": "tear_case.json",
              "checks_total": len(CHECKS),
              "checks_passed": sum(1 for _, ok, _ in CHECKS if ok),
              "workbench": wb, "physical": physical}
    write_json(OUT / "tear-report.json", report)

    print("=" * 78)
    print(f"全部 {len(CHECKS)} 项核对通过。报告：{OUT / 'tear-report.json'}")
    print(f"录制摘要 recording_digest = {wb['recording_digest']}")
    print(f"证据摘要 evidence_digest  = {wb['evidence_digest']}")
    print(f"D-α 组 G = {physical['equivalence']['G_alpha']}")
    print(f"D-β 组 G = {physical['equivalence']['G_beta']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
