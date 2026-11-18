# Hess 滚转控制实施与验证

基线：`hess-v1.3.0-baseline`；开发分支：`feature/hess-roll-yaw`。
滚转使用独立实验清单 `hess_roll@0.1.0-dev`，俯仰清单保持 1.3.0。

工作包按 W1 接口配置、W2 状态量、W3 显式目标制导、W4 Hess 滚转、
W5 任务与 XPC 接入、W6 审计指标、W7 辨识验证、W8 航段接入依次提交。

## 契约

- 模式必须显式指定：wings_level、bank_hold、heading_hold、path_follow。
- 航向目标为磁航向；航段几何、地面航迹及风修正采用真北基准。
- 外部角度为度、角速度为度/秒，运动公式内部转换为弧度与米/秒。
- Hess 滚转核心输出为等效牛顿，不宣称已复现 C172 驾驶盘力矩。
- 俯仰和滚转分别保存状态、随机余差、参数及标定；关闭滚转时保持原路径。
- 原始目标、整形参考、实际坡度分别审计；高频制导不续期过期任务意图。
- 地面、拉平和接地首版不启用 Hess 滚转。异常不静默伪造零值。

## 验证定义

对照 A 为原始路径；B 为显式坡度制导加 legacy；C 为相同制导加 Hess。
简化模型是离线工程测试对象，不能替代 X-Plane ACF 的实测辨识。
10 度阶跃的初始工程目标：末 5 秒平均绝对误差不超过 0.5 度，
RMSE 不超过 1 度，超调不超过 2 度，进入并保持在正负 1 度范围的
调节时间不超过 5 秒。整形前与整形后目标的响应指标分别报告。
饱和占比 5%、持续 0.5 秒是初始筛查门槛，不是适航要求。
侧滑、空速损失和掉高必须随工况另行验收。

## 仿真边界

保留现有受控执行器的 RUN_ID、场景、租约、读回及 ARM 流程。
滚转写入要求独立的配置绑定标定记录；只有俯仰标定不能启用滚转写入。
`validate_hess_roll.py --mode read-only` 只读采集，不发送控制写入。
任务执行器中的滚转 `shadow` 模式仍由原控制器写滚转，俯仰等轴照常执行，
不能将整个任务的 shadow 选项理解成零写入。实时数据和校准缺失时报告缺口，
不能将离线通过表述为实际飞行验证通过。

## 已实现的控制链

`MissionGuidance → LateralGuidance → 独立 HessPilotCore → 等效力映射
→ RollOutputComposer → 原 FullMissionExecutor → XPlaneConnect CTRL`。

| 环节 | 实现与边界 |
|---|---|
| 航向转坡度 | 磁航向误差 wrap 到 ±180°；转弯率限幅；φ目标 = atan(V真空速 × 转弯率 / g) |
| 航段转坡度 | 经纬度建立本地真北航段；地速与前视点生成法向加速度；稳态风修正后 φ目标 = atan(a横向 / g) |
| 参考整形 | 默认 20° 坡度限制、0.5 s 滤波、5°/s 参考变化率；从当前坡度初始化 |
| Hess 核心 | 误差为 φ参考 − φ实际，保留误差/误差变化率两条时延、内部模型、神经肌肉和随机余差；与俯仰不共享状态 |
| 采样 | 按实际控制间隔累积，内部固定 0.02 s 积分；默认最大间隔 0.3 s，检测模拟时间倒退、停滞和跳变 |
| 组合 | legacy 显式坡度、shadow、direct、blend；blend 为权重和；默认接管渐变 2 s |
| 最终输出 | 默认 ±0.4、0.4/s、1/s²；幅值硬边界优先，可能突破加速度约束时单独记录 |
| 退出 | 离开启用阶段/高度范围后 Hess 权限归零，输出经限制器回到 legacy；异常通过原执行器中止及释放 |
| 航段切换 | 由原任务状态机选择航点；仅非 shadow 的 path_follow 增加有界越点捕获，跑道门槛仍按原捕获范围 |

bank_hold 使用任务的 `target_roll_deg`；当前全任务默认该量为 0。
heading_hold 可直接用于现有任务；path_follow 在没有活动航段的阶段采用任务磁航向，
进入 RETURN/DESCENT 后采用实际航段。首版默认不启用 APPROACH/FLARE/TOUCHDOWN。

身体轴角速度 p 不等于一般姿态下的欧拉坡度变化率：
φ̇ = p + tan(θ)(q sinφ + r cosφ)。本实现用实际坡度误差的滤波差分驱动 Hess
误差变化率通道，没有把 −p 直接当作误差导数；p 与 β 用于运行范围检查。
q、r、真航向和真航迹在只读记录中保留。偏航仍使用原控制器，尚未实现协调转弯
方向舵控制或荷兰滚/螺旋模态辨识；真实横侧向耦合必须在后续试飞中验证。

新增状态通过 `lateral_state.yaml` 显式启用，不改变默认飞机包内容哈希。
该扩展同时读 `acf_ICAO` 并要求 `C172`。ICAO 校验不能区分所有 C172 插件机型；
仍须加载指定 Laminar C172SP，使用对应 ACF 文件哈希、包哈希与配置哈希绑定标定。

## 运行方式

在项目根目录使用 PowerShell。环境设置模块不自动加载 `.env.local`，需要设置：

```powershell
$env:XPLANE11_ROOT = 'C:\Program Files (x86)\Steam\steamapps\common\X-Plane 11'
```

1. 重现离线比较（legacy / blend / direct × 四组空速/步长，共 12 工况）：

```powershell
.\.venv\Scripts\python.exe scripts/validate_hess_roll.py --mode offline --output test-results/runs/roll-local/offline.json
```

默认实验清单故意不填写映射。离线工具在其缺失时明确采用 `0.1 ratio/N, sign=+1`
的假设，仅用于合成对象，并在结果中写 `assumed_mapping=true`。它不会更新清单或生成
获准写入的标定。输出路径必须是新路径，以免覆盖证据。

2. 读取实际 X-Plane 状态：

```powershell
.\.venv\Scripts\python.exe scripts/validate_hess_roll.py --mode read-only --duration-s 10 --output test-results/runs/roll-local/read-only.json
```

X-Plane 必须进入实际飞行场景。工具只使用 GETD；默认 127.0.0.1:49009，支持
`--host` / `--port` / `--xplane-root`。记录包含时间、姿态、p/q/r、β、航迹、
驾驶盘输入，以及飞机包和 ACF 哈希。

3. 空中辨识：在独立且已稳定的人工操纵场景中采集小幅左右输入，保持速度近似恒定。
至少 80 点，训练段与末尾留出验证段均须有激励；要求离地、AGL ≥300 ft、TAS
55–130 kt、坡度 ≤20°、|β|≤5°、自动驾驶关闭、未暂停、连续采样。

```powershell
.\.venv\Scripts\python.exe scripts/validate_hess_roll.py --mode identify --input test-results/runs/roll-local/airborne.json --output test-results/runs/roll-local/identified.json
```

辨识局部模型 `ṗ = a p + b u + c`，输出方向、时间常数、静态增益和留出段误差。
这里 u 是驾驶盘比率，不是副翼偏角。结果状态固定为 `CANDIDATE_REQUIRES_REVIEW`，
不能自动认定 Hess 等效力映射或多轴稳定性已经标定。

4. 创建本地滚转清单副本，填写已验证的独立 `mapping.gain_ratio_per_n`、`mapping.sign`，
选择 guidance.mode 和 execution.composition。原俯仰增益、符号、组合设置沿用当前
已验证的俯仰配置；不要从离线例子推导其实际值。用以下新模式预览完整配置哈希：

```powershell
.\.venv\Scripts\python.exe scripts/run_g12_g14_strict.py --describe-controller --run-id roll-config --control-model hess --hess-pitch-gain-ratio-per-n $pitchGain --hess-pitch-sign $pitchSign --hess-roll-manifest $rollManifest
```

`$pitchGain`、`$pitchSign`、`$rollManifest` 需要先设置为实际俯仰参数和本地滚转清单路径。
若俯仰组合或采样率使用非默认值，预览命令也必须传入相同参数。
该模式不接触网络、不要求或授予写入权限。

5. 审核辨识结果、调整控制参数并验证后，建立 JSON 滚转标定记录，必填字段：

| 字段 | 值来源 |
|---|---|
| calibration_id | 此次独立滚转标定编号 |
| aircraft_id | xplane11.laminar.c172sp.steam |
| aircraft_package_hash / aircraft_file_sha256 | 对应扩展包与实际 ACF 的 SHA256 |
| controller_hash | 上述预览返回的完整控制链哈希，包含俯仰/任务/滚转配置 |
| evidence_path / evidence_sha256 | 经审核的标定证据文件及其 SHA256；相对路径按标定 JSON 目录解析 |
| minimum_tas_kt / maximum_tas_kt | 实测覆盖并认可的空速范围，禁止无依据扩大 |
| simulator_only | true |

6. 进入既有 G12/G13/G14 受控流程时，在原来的 Hess 俯仰运行命令上增加：

```text
--hess-roll-manifest <滚转清单.yaml>
--roll-calibration <滚转标定.json>
--approve-hess-roll-live-test
```

原 `--approve-hess-live-test`、俯仰标定参数、阶段前置证据、场景检查、现场 `ARM RUN_ID`
输入及控制权释放均保留。默认无滚转清单的命令保持原俯仰运行方式。
shadow 不要求滚转写入标定，但需要显式的实验映射来计算候选输出；任务中原轴仍会写入。
切换 direct/blend、参数、飞机文件、任务配置或采样周期后须重新匹配标定，不能复用旧哈希。

## 2026-10-18 初期离线与只读验证（实测前）

- 基线原有 194 项测试通过；增加滚转测试后完整测试为 243 项。
- `ruff check src tests scripts/run_g12_g14_strict.py scripts/validate_hess_roll.py`
  与 `mypy src/digital_pilot` 通过。全量 `ruff check scripts` 包含既有报告生成脚本
  的格式问题；原 strict dry gate 因此不能宣称通过，未修改这些无关报告脚本或放宽原门槛。
- 合成对象使用 `ṗ=-2p+30u`（90 kt），增益按 V²、阻尼按 V 缩放；它不是实测 C172。
  12 个组合工况通过粗筛：稳态 RMSE ≤1°、最大坡度 ≤20°、限幅时间占比 ≤10%。
  这与前述更严格的试飞筛查目标分开记录。
- Hess direct：70/90/110 kt 的末 5 秒坡度 RMSE 为 0.030–0.048° 左右（70 kt 为 0.042°），
  最大坡度 10.62–10.95°，力限幅占比 2.72–5.47%。70 kt 尚未满足 5% 的较严格目标。
- 合成航段工况从 150 m 横向偏差开始，100 s 后横向偏差 <10 m；这不是实际横风试飞。
- 对运行中的 X-Plane 11 完成两轮只读采集：77 点横侧向接口检查，随后 48 点带真实
  ICAO 校验的复查；ICAO=C172，无 stale 状态，实际场景为 CYKF 08 地面发动机运行。
- CTRL 报文端到端测试使用截获传输，验证四轴字段顺序与值。本轮真实模拟器控制写入为 0。

本地证据目录：`test-results/runs/hess-roll-w7-20261018/`，包含
`offline-final.json`、`xplane-readonly.json`、`xplane-readonly-identity.json`。
该目录按现有规则不提交 Git；实验清单仍标记 `experimental_uncalibrated`。

## 2026-10-18 后续真实空中辨识与闭环验证

后续已在打开的 X-Plane 11 / Laminar C172SP 中完成三组有效响应辨识、
独立滚转标定、三组正负坡度闭环阶跃及一组原滚转路径对照。
完整报告、压缩原始数据及响应图见
[空中试验报告](../validation/hess_roll_20261018/README.md)。

三组闭环共 24 段目标，实测 TAS 87.59–93.38 kt，均满足末 5 秒 MAE ≤0.5°、
RMSE ≤1°、超调 ≤2°、调节时间 ≤5 s 及纵向耦合筛查指标。
最差末段 RMSE 0.388°，最大超调 0.447°，最长调节时间 3.28 s。
低速组持续等效力限幅达到 0.50 s 门槛；高速组高度偏差达到 86.29 ft。
三组未达成标称 IAS，应以证据中的实测 IAS/TAS 为准。

俯仰核心及清单与 1.3.0 基线无差异，独立配置哈希保持
`a3f15a4ed296983d17cd5540d3e74139075eec714b3ee268d368af94eea44819`。
横侧向扩展包显式将空速反馈改读主驾驶实时 IAS，修复本机场景中副驾驶
`indicated_airspeed2` 不更新的问题；默认未启用扩展的飞机包保持原绑定。

候选清单为 `configs/control_models/hess_roll/c172-bank-identified.yaml`，
映射为 +0.04 ratio/N、偏置 −0.00218727。最终局部试验标定为
`configs/calibrations/hess_roll/c172-20261018/bank-validated-r1.json`，
同一完整控制配置哈希，进一步收窄至 TAS 88–93 kt。
仅验证了平静天气、约 4000 ft、CRUISE、direct bank_hold、±10° 以内目标；
清单仍保留开发/局部辨识状态，不能据此宣称整个任务包已验证。

**该阶段尚未覆盖**：真实航向捕获、横风航段跟踪、协调方向舵、宽速度包线、
强扰动恢复、进近着陆和 G12/G13/G14 全任务验收。
首轮闭环因 0.401855 s 采样间隔中止，暂停及释放成功；后续保留 0.3 s 守卫。
这验证了实际中断退出，但不能替代所有故障注入试验。

## 后续航向与航段试飞

在保持已验证的 `parameters`、`mapping`、`execution` 及俯仰配置完全相同的条件下，
仅切换制导模式，完成两轮航向捕获（含跨磁航向 0°）和两轮固定三航段跟踪
（左右 75 m 接入、镜像 ±10° 转角）。8 段航向和 6 个航段全部满足局部试验门槛。
航向末段最差 RMSE 0.374°、最长捕获 16.10 s；航段末段最差横向 RMSE
4.61 m、最长捕获 23.97 s。两次航段运行因采样间隔/读取超时中止，单独保留，
不计入成功样本，也未放宽 0.3 s 连续性门槛。

完整数据、模式绑定记录、响应图和限制见
[导航闭环验证报告](../validation/hess_navigation_20261018/README.md)。
新接口允许试验将固定的 `lateral_intent` 交给滚转通道，原偏航保持零误差路径；
不是协调方向舵或原完整任务的多轴验收。原任务不传此参数时沿用原制导路径。
当前仍未验证横风、强扰动、宽速度包线、进近着陆与 G12/G13/G14 全任务。
完整回归为 272 项测试通过，58 个源文件通过类型检查。

## 转弯升力前馈试验

巡航时，以同一帧整形后的滚转参考坡度 `φ_ref` 计算额外载荷
`Δn = 1/cos(φ_ref) − 1`，再将 `K_n × Δn` 加到基础俯仰参考。
补偿沿用原巡航俯仰参考限幅和 0.35 s 滤波。原俯仰控制与 Hess 俯仰使用同一个修正参考。
滚转参考退出后，由原俯仰滤波平滑回到基础参考。

试验入口为 `scripts/run_roll_flight_test.py`，坡度场景为
`configs/flight_tests/hess_roll/turn-lift.yaml`。30 s 预热后执行
`0°, +5°, 0°, −5°, 0°, +10°, 0°, −10°, 0°`，每段 16 s。
A 组设置增益为 0。本次 B 组使用 C172SP 两轮校准数据
[拟合得到的 5.345 deg/g](../validation/hess_turn_lift_20261118/calibration.json)。
在 10° 参考坡度时，对应约 0.0825° 的附加俯仰参考。
未设置该参数的原场景维持原采集方式。

启动 X-Plane 11 并加载 C172SP 后，在项目根目录运行以下 PowerShell 命令。
授权文件沿用现有试验入口，记录本次真实试飞授权。

```powershell
$env:XPLANE11_ROOT = 'C:\Program Files (x86)\Steam\steamapps\common\X-Plane 11'
$turnLiftArgs = @(
    'scripts/run_roll_flight_test.py'
    '--config', 'configs/flight_tests/hess_roll/turn-lift.yaml'
    '--roll-manifest', 'configs/control_models/hess_roll/c172-bank-identified.yaml'
    '--roll-calibration', 'configs/calibrations/hess_roll/c172-20261018/bank-validated-r1.json'
    '--authorization', 'tmp/turn-lift-live-authorization.txt'
)
.\.venv\Scripts\python.exe @turnLiftArgs --run-id TURN-LIFT-A01 --turn-lift-gain-deg-per-g 0
.\.venv\Scripts\python.exe @turnLiftArgs --run-id TURN-LIFT-B01 --turn-lift-gain-deg-per-g 5.345
```

后续可将同一选项用于已有的航向或航段场景，使用对应模式的滚转清单与验证记录。
每轮使用新编号。保持相同初始配平、天气、构型、重量及目标序列，交替 A/B 运行顺序。

`configuration.json` 记录试验增益、控制链原有指纹及附加 DataRef 映射。
`samples.jsonl` 的 `output.metadata.turn_lift_feedforward` 保存整形坡度、理论载荷增量、
基础俯仰参考、请求偏置和限幅后偏置。`snapshot.signals` 同时保存迎角、密度、质量、
几何高度、机体系气动力和原始法向过载读数。气动力与过载保留模拟器的符号约定。
额外信号随原状态请求读取。缺失的诊断值留空，可用的值与原状态一起写入样本。

拿到数据后，可按指令切换时刻对齐，比较入弯前 5 s 的高度趋势与入弯后 8 s 的
高度扰动、出弯反弹、垂直速度和 IAS，同时查看坡度、航向或航段误差。
本次接入只记录数据，试验执行沿用原控制权限和采样规则。
`scripts/analyze_turn_lift.py fit` 可复算标定，`compare` 接受一对 A/B 证据路径并输出描述指标。
本次已完成六对坡度和四对导航试飞。详见
[转弯升力前馈实测报告](../validation/hess_turn_lift_20261118/README.md)。
