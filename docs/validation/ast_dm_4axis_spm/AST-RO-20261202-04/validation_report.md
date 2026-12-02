# C172SP 停场 −21 kt 根因与闭环验收交接

运行 `AST-RO-20261202-04`，验证代码提交 `3e6d4145d8b27cec135f4fe82ca0ec4fa0f850ab`。根因已确认。AST 四轴闭环仍为 **BLOCKED**。本记录只用于桌面模拟器研究。

## 根因与证据

X-Plane 11.55r2 随 Laminar C172SP 提供的 `Aircraft/Laminar Research/Cessna 172SP/plugins/xlua/scripts/c172_IAS/c172_IAS.lua` 在加载机模时设置 `override_ias=1`。该脚本在 `after_physics` 中对低于 70 kt 的驾驶员 CAS 应用仪表修正，公式为 `IAS = CAS − 0.3 × (70 − CAS) = 1.3 × CAS − 21`。CAS = 0 时表显 DataRef 为 −21 kt。机模空速表 OBJ 的 −999 与 0 两个键帧角度相同，因此负值区仍把指针留在零位。Lua SHA-256 为 `a7e9027619066edd00ccfc1a132573c1f9352728b6dda660956fe541b0b11927`，ACF SHA-256 为 `de1123b33507f3b28dac7fe424457b6586009ce26b5ff4f4f431e07f38aac2b5`。

| 信号 | X-Plane 原生 RREF | XPlaneConnect GETD |
| --- | ---: | ---: |
| 驾驶员校准空速 CAS | 0 kt | 0 kt |
| 驾驶员表显 IAS | −21 kt | −21 kt |
| `flightmodel/position/indicated_airspeed` | −21 kt | −21 kt |
| `flightmodel/position/indicated_airspeed2` | 0 kt | 0 kt |
| `override_ias` | 1 | 1 |
| 停车刹车／地面接触 | 1／1 | 1／1 |
| 皮托管堵塞模式／静压堵塞模式／静压误差模式／皮托结冰比 | 0／0／0／0 | 0／0／0／0 |

原生链路每项收到 14 个样本，XPC 每项收到 12 个。两侧读数与原机模公式一致，适配器将 −21 kt 原样读为 `airspeed.indicated_kt`，比例为 1、偏移为 0。映射目标是机模的驾驶员仪表。运行故障发生在 AST 的输入语义边界。`FourAxisPilotController` 将原始表显作为控制量，`PulsedThrottleTrimController` 对负值抛出 `Energy calculation requires nonnegative airspeeds`。第二套空速在本次静态采集为 0，既有滚转实飞记录曾观察到该通道在动态场景保持初始化值，不能仅凭本次静态读数切换映射。[Laminar DataRef 语义](https://developer.x-plane.com/2008/03/datarefs-the-cirrus-and-opt-in/)

## 开发机修复方案

1. 在 C172SP 到 AST 的输入边界新增控制用 IAS，并保留原始仪表 IAS。用同一新鲜快照记录 CAS、接地、飞行阶段、仪表健康、机模身份和 `override_ias`。记录处理原因、时间戳、原值及有效值。速度感知误差、能量、旋转预视、动压尺度和地面方向舵前馈均使用同一份控制 IAS。
2. 仅在匹配机模指纹、确认接地、进入起飞滑跑低速区并且健康 CAS 与原厂公式相符时，将负表显的控制用 IAS 取为 0 kt。原型用 0.10 kt 作为诊断容差，生产容差需用动态数据确认。公式过零点为 CAS 约 16.15 kt。应在有效风况下核验接地和空速条件，地速可辅助判定工况。
3. 正常正值保持原标度。旋转、空中、着陆弹跳、身份不符、帧过期、非有限值、读数矛盾和故障仍执行已有拒绝及释放。保留原厂 Lua、原厂 IAS override、表显语义、包线和超时门禁。

## 复现与验证

让同款 C172SP 在无风环境停场，接合停车刹车并让模拟器保持运行。从目标分支仓库根目录运行以下命令。RREF 使用本地 49000，XPC 使用本地 49009。PowerShell 从报告提取两个 Python 脚本，脚本只请求及取消遥测，控制写入数为 0。

```powershell
$reportFile = 'docs/validation/ast_dm_4axis_spm/AST-RO-20261202-04/validation_report.md'
$reportText = Get-Content -LiteralPath $reportFile -Raw -Encoding utf8
$reproDir = Join-Path $env:TEMP ('c172-ias-repro-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $reproDir
foreach ($harnessName in @('probe-c172-ias.py', 'replay-ias-input-policy.py')) {
    $pattern = '(?ms)^<!-- reproduce: ' + [regex]::Escape($harnessName) + ' -->\r?\n```python\r?\n(.*?)\r?\n```'
    $match = [regex]::Match($reportText, $pattern)
    if (-not $match.Success) { throw "Harness missing in report: $harnessName" }
    $content = ($match.Groups[1].Value -replace "`r`n", "`n") + "`n"
    [IO.File]::WriteAllText((Join-Path $reproDir $harnessName), $content, [Text.UTF8Encoding]::new($false))
}
. ./scripts/activate_environment.ps1
python (Join-Path $reproDir 'probe-c172-ias.py')
if ($LASTEXITCODE -ne 0) { throw 'IAS cross-check failed' }
python (Join-Path $reproDir 'replay-ias-input-policy.py')
if ($LASTEXITCODE -ne 0) { throw 'Offline replay failed' }
```

停场复测中，原控制器得到 0/41 帧有效输出。台架原型在内存中应用输入规则，然后回放同一批快照，得到 41/41 帧有效四轴输出。16 个边界例全部符合预期，包括 CAS 10 kt 对应 IAS −8 kt、正常值保真、负值空中拒绝、缺失或 stale CAS、皮托及静压故障。脚本使用 Phase 1 候选配置。控制器源文件和现有断言均未修改。

开发机应将这些例子纳入输入边界的正式测试，并补足 CAS 从 0 经 10 kt 穿越 16.15 kt 再升至正表显的连续序列、起飞滑跑到旋转的边界、接地状态抖动和有风停场。合入后重跑全量 `pytest`、地面同场景影子、正负轴响应和独立读回。

## 实际接管的验收门禁

当前 AST 提交只有 `candidate_offline_only` 四轴核心。现有 `run_g12_g14_strict.py --control-model` 接收 `legacy` 与 `hess`，未组合 `FourAxisPilotController`。目标分支未提供 `run_ast_xplane_live.py`。开发机需提交经过审查的 AST 受控入口，复用现有写入网关、RUN_ID 授权、控制租约、独立回读、超时与安全收尾，提交与当前机模和控制配置匹配的四轴标定。实验室在入口前核验隔离场景、机型、自动驾驶、实体操纵冲突和匹配 RUN_ID 的授权。

闭环通过必须有实际写入和飞机响应证据。先过 1A 无风基线，再执行 1B 侧风起飞、2A 偏置进近及 2B 阵风进近着陆和复飞。记录四轴命令、独立读回误差、对应姿态和轨迹响应、跟踪误差、饱和、离散油门步数、中止与释放证据。超时、回读不一致、超包线或操纵冲突按既有流程暂停、中和四轴、清零完整 20 项路径覆盖、撤销租约，末态用独立 GETD 二次核验。测量段保持正常物理。

本次 1A、1B、2A、2B 均未运行。模拟器末态两次回读一致，未暂停、路径覆盖 20 项全零、自动驾驶关闭、三轴及油门均为零、停车刹车接合。全程零控制写入，未取得租约，闭环安全释放未核验。

## 原始证据指纹

- `test-results/runs/AST-RO-20261202-04/probe-c172-ias.py` · `1b3d5408eaa96633e5c42f371a30cda998e0a800350008068e8a24c7afda1952`
- `test-results/runs/AST-RO-20261202-04/ias-crosscheck.json` · `8c90e3b8f1617a8cb7d54c80b08bb140b9fbffc8cc68e7c9b9ca8ff687a4e70b`
- `test-results/runs/AST-RO-20261202-04/replay-ias-input-policy.py` · `12454823e52b0a6a5b0b5a40f6cebec8ebe75be6b0c13796d571f4c643c1a269`
- `test-results/runs/AST-RO-20261202-04/input-policy-replay.jsonl` · `8d030d73c2be06d60ddd188ce8cdcd11eb9f399697a408d8de504a3fb4974454`

<details><summary>原生 RREF 与 XPC 交叉验证脚本</summary>

<!-- reproduce: probe-c172-ias.py -->
```python
"""Read-only native X-Plane RREF and XPlaneConnect IAS cross-check.

Run from the repository root with the project virtual environment activated.
Prints a JSON record. It only sends GETD and requests/cancels RREF telemetry.
"""
import asyncio
from datetime import UTC, datetime
import hashlib
import json
import math
from pathlib import Path
import socket
import struct
import time

from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway

NATIVE_ENDPOINT = ("127.0.0.1", 49000)
REFS = {
    "cas_kt": "sim/cockpit2/gauges/indicators/calibrated_airspeed_kts_pilot",
    "pilot_ias_kt": "sim/cockpit2/gauges/indicators/airspeed_kts_pilot",
    "flightmodel_ias_kt": "sim/flightmodel/position/indicated_airspeed",
    "flightmodel_ias2_kt": "sim/flightmodel/position/indicated_airspeed2",
    "copilot_ias_kt": "sim/cockpit2/gauges/indicators/airspeed_kts_copilot",
    "true_airspeed_mps": "sim/flightmodel/position/true_airspeed",
    "groundspeed_mps": "sim/flightmodel/position/groundspeed",
    "wind_mps": "sim/weather/wind_speed_kt",
    "on_ground": "sim/flightmodel/failures/onground_any",
    "paused": "sim/time/paused",
    "override_ias": "sim/operation/override/override_ias",
    "pitot_blockage_mode": "sim/operation/failures/rel_pitot",
    "static_blockage_mode": "sim/operation/failures/rel_static",
    "static_error_mode": "sim/operation/failures/rel_static1_err",
    "pitot_ice_ratio": "sim/flightmodel/failures/pitot_ice",
    "brake_ratio": "sim/cockpit2/controls/parking_brake_ratio",
}

def rref_request(freq, index, ref):
    return struct.pack("<5sii400s", b"RREF\0", freq, index, ref.encode("ascii"))

def native_frames():
    ref_list = list(REFS.values())
    keys = list(REFS)
    observations = {key: [] for key in keys}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.4)
        try:
            for index, ref in enumerate(ref_list):
                sock.sendto(rref_request(5, index, ref), NATIVE_ENDPOINT)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                try:
                    packet, sender = sock.recvfrom(2048)
                    if sender[0] != NATIVE_ENDPOINT[0]:
                        continue
                except TimeoutError:
                    continue
                if packet[:4] != b"RREF" or (len(packet) - 5) % 8:
                    raise ValueError(f"Malformed native RREF packet length: {len(packet)}")
                for index, reading in struct.iter_unpack("<if", packet[5:]):
                    if not (0 <= index < len(keys) and math.isfinite(reading)):
                        raise ValueError("Invalid RREF entry")
                    observations[keys[index]].append(reading)
        finally:
            for index, ref in enumerate(ref_list):
                sock.sendto(rref_request(0, index, ref), NATIVE_ENDPOINT)
    if missing := [key for key, values in observations.items() if not values]:
        raise RuntimeError(f"No RREF readings: {missing}")
    return observations

async def xpc_frames(gateway):
    frames = []
    for _ in range(12):
        rows = await gateway.read_datarefs(tuple(REFS.values()))
        if any(len(row) != 1 or not math.isfinite(row[0]) for row in rows):
            raise ValueError("Unexpected or non-finite XPC DataRef rows.")
        frames.append({key: row[0] for key, row in zip(REFS, rows, strict=True)})
        await asyncio.sleep(0.2)
    return frames

async def main():
    settings = get_settings()
    gateway = ReadOnlyXpcGateway("127.0.0.1", 49009, connection_attempts=1)
    aircraft_root = Path("configs/aircraft/xplane11.laminar.c172sp.steam")
    package = AircraftPackage.load(aircraft_root).with_state_extension(aircraft_root / "lateral_state.yaml")
    adapter = AircraftAdapter(package, gateway)
    xpc, native = await asyncio.gather(xpc_frames(gateway), asyncio.to_thread(native_frames))
    snapshot = await adapter.read_snapshot()
    lua = settings.c172sp_acf_path.parent / "plugins/xlua/scripts/c172_IAS/c172_IAS.lua"
    result = {
        "utc": datetime.now(UTC).isoformat(),
        "simulator_control_writes": 0,
        "aircraft_identity": snapshot.aircraft_identity_token,
        "acf_sha256": hashlib.sha256(settings.c172sp_acf_path.read_bytes()).hexdigest(),
        "c172_ias_lua_sha256": hashlib.sha256(lua.read_bytes()).hexdigest(),
        "adapter_ias_kt": snapshot.signals["airspeed.indicated_kt"],
        "adapter_stale_signals": sorted(snapshot.stale_signals),
        "native": native,
        "xpc": xpc,
        "checks": {
            "max_xpc_ias_formula_error_kt": max(
                abs(frame["pilot_ias_kt"] - (1.3 * frame["cas_kt"] - 21
                      if frame["cas_kt"] < 70 else frame["cas_kt"]))
                for frame in xpc
            ),
        },
    }
    print(json.dumps(result, indent=2, allow_nan=False))

if __name__ == "__main__":
    asyncio.run(main())
```
</details>

<details><summary>采集并回放输入契约原型的脚本</summary>

<!-- reproduce: replay-ias-input-policy.py -->
```python
"""Lab-only replay of the proposed C172 low-speed IAS input contract."""
import asyncio
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import runpy
import time

from digital_pilot.control.four_axis_spm import FourAxisPilotController
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway

AIRCRAFT = Path("configs/aircraft/xplane11.laminar.c172sp.steam")
IAS = "airspeed.indicated_kt"
CAS = "diagnostic.pilot_cas_kt"
OVERRIDE = "diagnostic.ias_override"
HEALTH = {
    "diagnostic.pitot_blocked": "sim/operation/failures/rel_pitot",
    "diagnostic.static_blocked": "sim/operation/failures/rel_static",
    "diagnostic.static_error": "sim/operation/failures/rel_static1_err",
    "diagnostic.pitot_ice": "sim/flightmodel/failures/pitot_ice",
}
EXTRA = {
    CAS: "sim/cockpit2/gauges/indicators/calibrated_airspeed_kts_pilot",
    OVERRIDE: "sim/operation/override/override_ias",
    **HEALTH,
}
AXES = ("pitch", "roll", "yaw", "throttle")
EPSILON_KT = 0.10

def candidate_control_ias(snapshot, phase):
    data = snapshot.signals
    raw = data.get(IAS)
    if IAS in snapshot.stale_signals or type(raw) not in (int, float) or not math.isfinite(raw):
        raise ValueError("Missing, stale or non-finite IAS")
    if raw >= 0:
        return raw
    cas = data.get(CAS)
    required = {CAS, OVERRIDE, "airframe.on_ground", "simulator.paused", *HEALTH}
    if (
        snapshot.aircraft_identity_token != "xplane11.laminar.c172sp.steam:C172"
        or phase is not MissionPhaseState.TAKEOFF_ROLL
        or data.get("airframe.on_ground") is not True
        or data.get("simulator.paused") is not False
        or snapshot.stale_signals.intersection(required)
        or data.get(OVERRIDE) != 1
        or any(data.get(name) != 0 for name in HEALTH)
        or type(cas) not in (int, float)
        or not math.isfinite(cas)
        or not 0 <= cas < 21 / 1.3
        or abs(raw - (1.3 * cas - 21)) > EPSILON_KT
    ):
        raise ValueError("Negative IAS lacks corroboration for this ground case")
    return 0.0

async def read_frames():
    package = AircraftPackage.load(AIRCRAFT).with_state_extension(AIRCRAFT / "lateral_state.yaml")
    adapter = AircraftAdapter(package, ReadOnlyXpcGateway(), observation_datarefs=EXTRA)
    start = time.monotonic()
    snapshots = []
    for index in range(41):
        await asyncio.sleep(max(0, start + 0.1 * index - time.monotonic()))
        snapshots.append(await adapter.read_snapshot())
    return snapshots

def outcome(controller, guidance, snapshot, dt):
    try:
        result = controller.step(guidance, snapshot, dt)
        axes = {key: getattr(result, key) for key in AXES}
        assert all(value is not None and math.isfinite(value) for value in axes.values())
        return {"axes": axes}
    except ValueError as error:
        return {"error": str(error)}

def with_signals(snapshot, changes):
    return snapshot.model_copy(update={"signals": {**snapshot.signals, **changes}})

def edge_cases(snapshot, phase):
    cases = {
        "ground_negative_at_zero_cas": (snapshot, phase, 0),
        "ground_negative_at_cas_10": (with_signals(snapshot, {IAS: -8., CAS: 10.}), phase, 0),
        "normal_zero": (with_signals(snapshot, {IAS: 0.}), phase, 0),
        "positive_ias_preserved": (with_signals(snapshot, {IAS: 5.}), phase, 5),
        "airborne_negative": (with_signals(snapshot, {"airframe.on_ground": False}), phase, None),
        "rotate_negative": (snapshot, MissionPhaseState.ROTATE, None),
        "unexpected_negative_value": (with_signals(snapshot, {IAS: -25.}), phase, None),
        "disagrees_with_cas": (with_signals(snapshot, {CAS: 12.}), phase, None),
        "pitot_failure": (with_signals(snapshot, {"diagnostic.pitot_blocked": 6.}), phase, None),
        "static_failure": (with_signals(snapshot, {"diagnostic.static_error": 6.}), phase, None),
        "unexpected_override": (with_signals(snapshot, {OVERRIDE: 0.}), phase, None),
        "nonfinite_ias": (with_signals(snapshot, {IAS: math.nan}), phase, None),
        "missing_cas": (with_signals(snapshot, {CAS: None}), phase, None),
        "stale_cas": (snapshot.model_copy(update={"stale_signals": frozenset({CAS})}), phase, None),
        "stale_ias": (snapshot.model_copy(update={"stale_signals": frozenset({IAS})}), phase, None),
        "paused": (with_signals(snapshot, {"simulator.paused": True}), phase, None),
    }
    verified = {}
    for name, (item, stage, expected) in cases.items():
        try:
            actual = candidate_control_ias(item, stage)
        except ValueError:
            actual = None
        assert actual == expected, (name, actual, expected)
        verified[name] = {"expected_control_ias_kt": expected, "observed_control_ias_kt": actual}
    return verified

def main():
    raw = asyncio.run(read_frames())
    config = runpy.run_path("tests/test_phase1_four_axis_spm.py")["config"].__wrapped__()
    original = FourAxisPilotController(config)
    corrected = FourAxisPilotController(config)
    phase = MissionPhaseState.TAKEOFF_ROLL
    guidance = MissionGuidance(
        phase=phase, target_heading_deg=raw[0].signals["navigation.heading_deg"],
        target_airspeed_kt=55, target_altitude_ft=None, target_pitch_deg=0,
        target_roll_deg=0, target_throttle=1, source_rule_id="replay_ground_entry",
    )
    evidence = Path(__file__).with_name("input-policy-replay.jsonl")
    rows = []
    previous_time = None
    for snapshot in raw:
        clock = snapshot.simulator_time_s
        assert clock is not None
        dt = 0.1 if previous_time is None else clock - previous_time
        assert 0 < dt <= 0.3
        before = outcome(original, guidance, snapshot, dt)
        effective = candidate_control_ias(snapshot, phase)
        corrected_snapshot = with_signals(snapshot, {IAS: effective})
        after = outcome(corrected, guidance, corrected_snapshot, dt)
        rows.append({
            "source": "live_getd_snapshot_replayed_offline",
            "snapshot": snapshot.model_dump(mode="json"),
            "sim_dt_s": dt, "effective_ias_kt": effective, "original": before, "prototype": after,
        })
        previous_time = clock
    with evidence.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, allow_nan=False) + "\n")
    print(json.dumps({
        "frames": len(rows),
        "original_finite": sum("axes" in row["original"] for row in rows),
        "prototype_finite": sum("axes" in row["prototype"] for row in rows),
        "original_errors": dict(Counter(row["original"]["error"] for row in rows if "error" in row["original"])),
        "raw_pilot_ias_counts": list(Counter(snapshot.signals[IAS] for snapshot in raw).items()),
        "pilot_cas_counts": list(Counter(snapshot.signals[CAS] for snapshot in raw).items()),
        "max_sim_dt_s": max(row["sim_dt_s"] for row in rows),
        "candidate_config_sha256": config.configuration_hash,
        "prototype_edge_cases": edge_cases(raw[0], phase),
        "last_prototype_output": rows[-1]["prototype"],
        "raw_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "simulator_control_writes": 0,
    }, allow_nan=False))

if __name__ == "__main__":
    main()
```
</details>
