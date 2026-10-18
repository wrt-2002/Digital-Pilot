# Digital Pilot 项目交接文档（面向 ChatGPT）

> 基线日期：2026-09-01
>
> 仓库版本：`0.1.0`
>
> Git 基线：`9179fd6 Establish portable digital pilot handoff baseline`
>
> 适用目录：`digital-pilot-handoff-20260901-core/digital-pilot/`

## 0. 给接手者的最短结论

这是一个 Python 3.11 的研究型“数字飞行员/数字人副驾驶”原型。它以 QN-ACTR
启发式认知架构为主线，把 X-Plane 11 中的飞机状态转换为语义状态，再经过感知、
注意、SOP、产生式规则、任务状态机、控制模型和安全裁决，生成影子动作、受控写入
或审计证据。

项目当前不是适航软件，不是可用于真实飞机的自动驾驶器，也没有完成 G12–G14
正式实机门禁。当前最可信的状态如下：

- G0–G8：正式 PASS，权威运行 `20260829-185729`。
- G9–G11：正式 PASS，权威运行 `20260825-192526`。
- G12–G14 离线准备门禁：PASS，运行 `20260829-185640`；它只表示可以进入分阶段
  G12 仿真实测，不是 G12/G13/G14 实机 PASS。
- 着陆快速调试：`20260829-201835` PASS，但明确标记为
  `PASS_NOT_FORMAL_GATE`。
- 最新完整任务：`20260829-204925` 在返场/下降后 ABORTED，记录了 stale snapshot、
  暂停清理读回失败，且操作者报告曾误触自动驾驶。G14 未通过。

接手后第一原则：默认只读。任何可能向 X-Plane 发送 DREF、CTRL、COMM 或 POSI 的
操作，必须被视为独立的高风险仿真写入任务，重新绑定新的 `RUN_ID`、场景、指纹、
权限和人工确认。

## 1. 项目目标与定位

### 1.1 要解决的问题

项目尝试构建一个可解释、可回放、可验证的数字飞行员研究平台，用于：

- 从 X-Plane/XPlaneConnect 读取 C172SP 飞机和驾驶舱状态；
- 将原始 DataRef 映射成与机型无关的语义信号；
- 用视觉/听觉注意、工作记忆、产生式规则和 SOP 模拟飞行员认知过程；
- 用飞行员画像参数表示扫描、记忆、动作和控制差异；
- 生成影子驾驶舱动作和飞行控制意图；
- 在隔离仿真环境中执行能力令牌保护的地面或飞行写入；
- 记录清单、遥测、工作负荷、态势感知、技能诊断、写入和读回证据；
- 通过 G0–G14 分阶段门禁控制从离线验证到受控仿真实测的升级。

### 1.2 技术思想

项目不是端到端学习系统，而是“规则保证边界、认知解释行为、控制复现动作、证据
支持验证”的组合架构：

1. 感知层将飞机状态构造成语义场景。
2. 认知层根据 SOP 和产生式规则进行匹配、选择、执行。
3. 运动/控制层将语义动作或飞行引导转换为离散动作、连续控制意图。
4. 安全层检查权限、场景、状态连续性、飞机身份、包线、控制争用和读回。
5. 审计层输出 JSON/JSONL 证据，支持回放、工作负荷评估和技能诊断。

### 1.3 明确不是什么

- 不是认证过的飞行软件或适航证据。
- 不是可连接真实飞机的控制系统。
- 不是通用机型平台；当前唯一完整飞机包是 X-Plane 11 Laminar C172SP 蒸汽表版。
- 不是纯粹的自动驾驶器；影子认知、SOP、工作负荷和技能诊断是核心研究内容。
- 不是经人因实验充分验证的 QN-ACTR 复现；论文和 QN-ACTR 仅作为研究依据。
- 不是无限制的 XPC 客户端；上层不得获得任意原始 UDP 写接口。

## 2. 系统边界

### 2.1 系统内部

系统内部包括：

- `src/digital_pilot/` 中的 Python 业务代码；
- `configs/` 中的机型、SOP、任务、规则、画像、控制器、安全包线和测试配置；
- `scripts/` 中的安装、环境检查、G0–G14 门禁、场景准备和移交构建工具；
- `tests/` 中的离线单元、集成、协议、权限和回归测试；
- `selected-test-reports/` 与 `test-results/status-index.json` 中的精选历史结论；
- `wheelhouse/` 与锁定依赖，用于 Windows/Python 3.11 离线安装；
- 本仓库中的两份 `.docx` 技术报告，作为研究背景和接口分析材料。

### 2.2 系统外部

以下内容不由项目提供或控制：

- X-Plane 11 程序和许可；
- Laminar Research C172SP 机模及其 `.acf` 文件；
- XPlaneConnect 插件二进制和运行状态；
- Windows、Python 3.11 x64、网络栈和本机防火墙；
- CYKF 机场场景、天气、载荷、重心、交通和人工布置；
- 操作者、紧急停止手段和场景安全确认；
- `reference://...` 指向的论文、手册和完整研究证据包；
- 真实飞机、真实航空运行和任何适航/训练认证流程。

### 2.3 外部接口

项目与 X-Plane 的接口是 UDP，默认端点为 `127.0.0.1:49009`。

- 只读路径：GETD 请求；接收并严格校验 `RESP\0`、`DREF\0` 或 `GETD\0` 响应。
- 受控地面路径：能力令牌保护的 DREF、CTRL、COMM/BCOM/ECOM。
- 受控飞行路径：能力令牌保护的 CTRL、DREF、Command；POSI 只允许用于经授权的
  隔离场景准备，不允许充当正常飞行控制。
- 每次写入必须有独立读回；UDP 发送成功不等于动作成功。
- `override_planepath` 是 20 元素数组，释放时必须写完整数组，禁止用标量清除。

### 2.4 三个隔离的组合根

系统应理解为三条相互隔离的执行路径：

| 路径 | 入口 | 能否写 X-Plane | 主要目的 |
| --- | --- | --- | --- |
| 离线/影子 | `digital_pilot.cli`、`DigitalPilotRuntime` | 不能 | 认知、SOP、控制意图、工作负荷、诊断和零写入验证 |
| 受控地面 | `run_g9_g11_strict.py` | 条件允许 | 防撞灯离散写、三轴小幅测试、低速滑行与恢复 |
| 受控飞行 | `run_g12_g14_strict.py`、`FullMissionExecutor` | 条件允许 | 分阶段起飞、爬升、巡航、返场、进近、复飞、着陆和完整任务 |

影子运行只组合 `ReadOnlyXpcGateway`；不能通过 YAML 开关取得写权限。地面与飞行
路径各自拥有独立的权限状态机、租约、一次性 permit、安全监督器和审计日志。

## 3. 运行时数据流

```text
fixture 或 X-Plane/XPC
  -> ReadOnlyXpcGateway / 受控 XPC Gateway
  -> AircraftAdapter（DataRef -> 语义信号、单位/形状/索引转换）
  -> AircraftStateSnapshot（强类型、有限值、序列、仿真时间、stale 标记）
  -> 状态连续性与控制争用检查
  -> PerceptualSceneBuilder + Vision/Audio + AttentionController
  -> SOP / Mission + Production Matching/Selection/Execution
  -> 语义动作、FlightGuidanceCommand 或 ControlOutput
  -> SafetySupervisor / GroundWriteSafetySupervisor / FlightEnvelopeSupervisor
  -> 权限租约 + 一次性 permit
  -> 可选 XPC 写入
  -> 独立读回、恢复、撤权或急停
  -> manifest.json / telemetry.jsonl / commands.jsonl / mission_audit.jsonl / report
```

关键边界是：核心认知、任务和控制代码只使用语义标识；只有飞机适配器和受控网关
知道具体 DataRef、XPC 报文和 UDP。

## 4. 功能清单

### 4.1 只读环境检查和数据采集

- 检查 Python 版本、配置目录、X-Plane/ACF/XPC 路径和端点。
- 可选执行一个 GETD 只读探针。
- GETD 自动分批，单批最多 100 个 DataRef；协议上拒绝超过 255 的单请求。
- 支持标量和数组 DataRef、单位缩放、索引和布尔转换。
- 生成带序号、请求序号、UTC 时间、模拟器时间、身份令牌和 stale 集合的快照。

### 4.2 感知、注意和态势感知

- 根据飞机包中的 `perceptual_objects.yaml` 构造语义驾驶舱/外界场景。
- 视觉和听觉模块分别维护位置/内容缓冲。
- 注意控制器支持仪表扫描和外部视觉扫描策略。
- `SituationAwarenessModel` 根据可见对象、已关注对象和工作记忆生成态势感知快照。

### 4.3 SOP 与产生式认知

- Phase-1 SOP 含 14 项启动前/启动检查，支持单动作、复合定时动作、验证谓词、超时、
  失败动作和能力标签。
- 每项 SOP 使用七阶段认知模板：读取、检查、理解、决定、动作或前进、验证、完成。
- 产生式规则按任务、机型、策略、能力变体、优先级、作用域和版本解析。
- 同优先级且不兼容的冲突会抛出 `RuleConflictError`，不会静默选择。
- 运行时解析后的规则集会哈希并写入不可变 `ModelRunManifest`。

### 4.4 运动与控制

- 离散运动状态机：REQUESTED -> PREPARING -> READY -> INITIATING -> EXECUTING ->
  VERIFYING -> 终态。
- 连续控制支持微步进、持续时间、容差、终止条件和验证信号。
- 控制模型包括级联 PID、论文离散律、直接控制、回放、外部适配、Null fallback。
- Phase-1 影子运行计算俯仰/滚转/偏航意图，但不发送模拟器写入。
- 完整任务使用带限幅、积分限幅和变化率限制的 PID 控制器。

### 4.5 工作负荷、性能和技能诊断

- 从资源生命周期事件估计感知、认知、运动和总体工作负荷。
- 记录服务器忙时、利用率、排队、等待、并发、任务切换、未处理感知和运动积压。
- 支持 RMSE 等性能比较和数据集驱动的模型验证。
- 技能诊断将偏差与规则、知识、感知、运动和控制证据关联，输出多候选原因、置信度、
  证据事件和训练场景建议。
- 这些指标是研究测量，不是经认证的人因或安全指标。

### 4.6 受控地面测试 G9–G11

- G9：防撞灯显式设值、幂等验证、原值恢复和权限释放。
- G10：俯仰/滚转/偏航单轴 `step -> ramp -> hold -> neutral`，幅值约束为 ±0.05。
- G11：隔离场景低速滑行，目标约 3 m，限速 3 kt，带自动中止、停车和恢复。
- 每个动作绑定 `RUN_ID`、阶段、目标、值、租约期限和一次性 permit。
- 任何 stale、身份变化、场景不符、停车状态不安全、自动驾驶/人工输入冲突、读回
  不一致或遥测不可用都会 fail closed。

### 4.7 受控飞行与完整任务 G12–G14

- 强类型 CYKF 跑道 08 场景、跑道几何、返场航线、目标速度/高度和控制限制。
- 任务状态机覆盖：COLD_DARK、PREFLIGHT、ENGINE_START、BEFORE_TAKEOFF、
  TAKEOFF_ROLL、ROTATE、INITIAL_CLIMB、CLIMB、LEVEL_OFF、CRUISE、RETURN、
  DESCENT、APPROACH、FLARE、TOUCHDOWN、ROLLOUT、STOP、AFTER_LANDING、
  SHUTDOWN、COMPLETE、GO_AROUND、ABORTED。
- 支持起飞、爬升、巡航、矩形返场、下降、稳定进近判断、复飞、着陆、滑跑、停机和
  关车动作。
- 安全处置模式包括 HOLD_BRAKES、REJECT_TAKEOFF、GO_AROUND、
  NEUTRALIZE_AND_RELEASE。
- G14 在结构上依赖 G12 PASS 以及 G13 landing/go-around 两类 PASS。
- 当前代码和配置已通过离线准备门禁，但尚未建立 G12/G13/G14 正式实机 PASS。

## 5. 输入

### 5.1 命令行输入

安全的通用入口：

```powershell
python -m digital_pilot.cli env-check [--probe-xpc]
python -m digital_pilot.cli run-shadow --source fixture|xpc `
  --pilot-profile ID --pilot-profile-version VERSION `
  --seed N --duration-s N --sample-hz N
python -m pytest
```

门禁入口：

```powershell
python scripts/run_g0_g8_strict.py [--expect-live]
python scripts/run_g9_g11_strict.py                  # 默认零写入预检
python scripts/run_g9_g11_strict.py --execute-g9     # 写入
python scripts/run_g9_g11_strict.py --execute-g10    # 写入
python scripts/run_g9_g11_strict.py --execute-g11    # 写入
python scripts/run_g12_g14_strict.py --dry-run --run-id RUN_ID
python scripts/run_g12_g14_strict.py --execute-stage G12|G13|G14 `
  --run-id RUN_ID [--case nominal|landing|go-around] [其他受控参数]
```

`setup_full_mission_scene.py`、`setup_landing_debug_scene.py`、
`release_planepath_override.py` 和 `diagnose_starter_dref.py` 都属于写入或恢复工具，
不能把它们当作普通只读检查命令。

### 5.2 环境变量输入

优先级是 CLI 参数 > 环境变量 > 可移植默认值。

| 变量 | 含义 | 默认值 |
| --- | --- | --- |
| `DIGITAL_PILOT_ROOT` | 仓库根目录 | 从安装模块推导 |
| `DIGITAL_PILOT_OUTPUT_ROOT` | 普通运行输出目录 | `<root>/output/runs` |
| `XPLANE11_ROOT` | X-Plane 11 根目录 | `<root>/external/X-Plane 11` |
| `XPC_HOST` | XPC 主机 | `127.0.0.1` |
| `XPC_PORT` | XPC UDP 端口 | `49009` |
| `C172SP_ACF_PATH` | C172SP ACF | 从 `XPLANE11_ROOT` 推导 |
| `XPC_PLUGIN_PATH` | XPC `win.xpl` | 从 `XPLANE11_ROOT` 推导 |
| `XPLANE_NAVDATA_PATH` | `apt.dat` | 从 `XPLANE11_ROOT` 推导 |
| `DIGITAL_PILOT_REFERENCE_ROOT` | 论文/手册参考目录 | `<root>/references` |

`.env.local` 仅由 PowerShell 激活脚本读取，Python 运行时不依赖 dotenv。

### 5.3 配置输入

主要 YAML 配置都由 Pydantic/加载器验证，未知字段、重复 ID、非法单位、形状、索引、
权限和引用会被拒绝。

| 配置目录 | 作用 |
| --- | --- |
| `configs/aircraft/...` | 飞机身份、能力、DataRef、Command、驾驶舱对象、单位、限制、安全包线、控制参数 |
| `configs/sops/...` | 版本化 SOP 步骤、动作、验证、超时和失败策略 |
| `configs/missions/...` | 任务阶段和可启用阶段 |
| `configs/production_rules/...` | 核心/任务产生式规则与冲突解析元数据 |
| `configs/pilot_profiles/...` | 扫描、记忆、动作、控制增益、随机种子和工作负荷敏感度 |
| `configs/control_models/...` | 控制模型清单、状态和参数 |
| `configs/safety/...` | 影子、地面、飞行权限和 fail-closed 规则 |
| `configs/ground_tests/...` | G9–G11 幅值、速度、路线、读回和恢复参数 |
| `configs/flight_tests/...` | CYKF RWY08 全任务、航线、PID、包线和离散阶段动作 |
| `configs/datasets/...` | 论文参考数据和验证记录 |
| `configs/diagnostics/...` | 技能诊断故障场景 |

### 5.4 运行态输入

- fixture 或 XPC 飞机状态；
- X-Plane/插件/ACF/代码/配置/依赖指纹；
- 地面或飞行场景基线；
- 新鲜度、序列、仿真时间和飞机身份；
- 操作者授权、现场 `ARM <RUN_ID>` 确认和紧急停止准备；
- G12/G13/G14 前置 PASS 的运行 ID；
- 固定随机种子和测试案例类型。

## 6. 输出

### 6.1 普通离线/影子运行

`python -m digital_pilot.cli run-shadow ...` 会在输出根目录创建
`<run_id>/`：

```text
<run_id>/
  manifest.json      # 不可变运行清单、版本、哈希、模式、种子
  telemetry.jsonl    # 认知、感知、运动、控制、安全和评估事件
  summary.json       # 工作负荷、态势感知、技能诊断、事件数、写入数
```

标准输出是 JSON，包含 `run_id`、`mode`、总体工作负荷、摘要路径和
`simulator_writes: 0`。

### 6.2 严格门禁与受控测试

严格门禁主要输出到 `test-results/runs/<RUN_ID>/`。核心包只保留精选报告；完整历史
证据通常属于单独的 evidence 包。

典型结构：

```text
test-results/runs/<RUN_ID>/
  session.json
  approvals/
  reports/
    final_report.json
    final_report.md 或阶段报告
  evidence/
    commands.jsonl
    xpc/
    telemetry/
    replay/
    coverage/
    pytest/
```

受控地面输出包括每次意图、裁决、发送、独立读回、恢复、权限状态和因果事件。
受控飞行输出包括任务阶段、认知跟踪、控制写、离散写、包线裁决、中止/释放和
`mission_audit.jsonl`。

### 6.3 网络输出

- 影子路径：只能发送 GETD，只读；模拟器写入数必须为 0。
- 地面路径：在授权、租约、permit 和安全检查通过后，可发送有限 DREF/CTRL/Command。
- 飞行路径：在更严格条件下发送受限 CTRL/DREF/Command；POSI 仅用于场景准备。
- 所有写路径都要求独立读回、恢复策略和最终撤权。

## 7. 目录结构

```text
digital-pilot/
├─ .git/                         # 本地 Git 基线；main，无远程仓库
├─ .env.example                  # 目标机环境变量模板
├─ README.md                     # 最短项目介绍与安全声明
├─ pyproject.toml                # 包元数据、依赖、CLI、pytest/ruff/mypy 配置
├─ requirements-dev.txt
├─ requirements-lock-win-py311.txt
├─ wheelhouse/                   # 25 个 Windows/Python 3.11 离线 wheel
├─ configs/                      # 39 个 YAML 配置
│  ├─ aircraft/
│  ├─ control_models/
│  ├─ datasets/
│  ├─ diagnostics/
│  ├─ flight_tests/
│  ├─ ground_tests/
│  ├─ missions/
│  ├─ paper_replication/
│  ├─ pilot_profiles/
│  ├─ production_rules/
│  ├─ safety/
│  └─ sops/
├─ src/digital_pilot/            # 40 个 Python 文件
│  ├─ assessment/                # 工作负荷、性能、技能诊断
│  ├─ cognition/                 # 动作、产生式、动态控制认知环、态势感知
│  ├─ config/                    # YAML 和 ProjectConfig
│  ├─ control/                   # 可替换控制模型
│  ├─ mission/                   # SOP 与任务引擎
│  ├─ motor/                     # 离散/连续运动状态机
│  ├─ perception/                # 场景、视觉、听觉、注意
│  ├─ registry/                  # 版本化仓库与运行清单
│  ├─ simulator/                 # XPC 只读网关与飞机适配器
│  ├─ cli.py                     # env-check / run-shadow
│  ├─ runtime.py                 # Phase-1 离线/影子组合根
│  ├─ safety.py                  # 影子权限和连续性/争用检查
│  ├─ ground_control.py          # 地面权限、安全和受控 XPC 写网关
│  ├─ ground_tests.py            # G9/G10/G11 执行器
│  ├─ flight_control.py          # 飞行权限、permit、包线和受控网关
│  ├─ flight_tests.py            # 分阶段飞行测试配置/执行器
│  ├─ full_mission.py            # CYKF RWY08 全任务状态机和闭环控制器
│  ├─ mission_execution.py       # 全任务写入、读回、审计和中止编排
│  ├─ provenance.py              # 指纹、场景和授权模型
│  ├─ telemetry.py               # 内存/JSONL/复合遥测和回放
│  ├─ settings.py                # 环境变量解析
│  └─ types.py                   # 核心不可变数据契约
├─ scripts/                      # 12 个部署、门禁、场景和移交脚本
├─ tests/                        # 13 个测试文件，81 个 test 函数
├─ docs/
│  ├─ architecture/phase1_design.md
│  ├─ handoff/DEVICE_HANDOFF.md
│  ├─ progress/
│  └─ testing/
├─ selected-test-reports/        # 5 个关键运行的精选报告
├─ test-results/
│  ├─ status-index.json          # 当前状态的权威索引
│  ├─ LATEST_RUN.txt             # 仅表示最新时间，不表示 PASS
│  └─ handoff-coverage.json
├─ 数字人副驾驶_文献技术分析报告.docx
├─ XPlaneConnect与X-Plane信号交互报告_优化版.docx
└─ build_digital_copilot_report.py
```

## 8. 关键模块责任

| 模块 | 责任 | 重要边界 |
| --- | --- | --- |
| `types.py` | 核心不可变输入输出模型 | 数值必须有限，未知字段拒绝 |
| `simulator/xpc.py` | GETD 只读协议 | 不暴露写方法 |
| `simulator/adapter.py` | DataRef 与语义信号映射 | 核心业务不应直接依赖 DataRef |
| `perception/modules.py` | 语义场景、视觉/听觉、注意 | 不访问 UDP |
| `cognition/production.py` | 规则解析、冲突、匹配、选择、执行 | 固定种子；规则集哈希冻结 |
| `mission/sop.py` | SOP 步骤和七阶段模板 | 负责程序，不负责 UDP |
| `motor/module.py` | 动作阶段和影子执行 | 急停后永久拒绝动作 |
| `control/models.py` | 可替换控制模型 | 控制异常应落入 Null/fail-closed |
| `runtime.py` | Phase-1 只读组合根 | 即使算出控制量也不写 X-Plane |
| `safety.py` | 影子权限、连续性、争用、安全裁决 | shadow/offline 不获得闭环写权限 |
| `ground_control.py` | 地面租约、permit、安全、审计、XPC 写 | 与影子/飞行路径隔离 |
| `ground_tests.py` | G9–G11 状态机和恢复 | 数值来自已批准地面配置 |
| `flight_control.py` | 飞行租约、permit、网关和包线 | fail closed，POSI 受限 |
| `full_mission.py` | CYKF 全任务几何、任务状态机、控制 | 第二次不稳定进近必须中止 |
| `mission_execution.py` | 全任务执行、离散动作、控制写、读回、恢复 | 证据不可用即拒绝/中止 |
| `provenance.py` | 文件/Git/场景/会话指纹和授权 | 变化后旧 RUN_ID 失效 |
| `telemetry.py` | 事件、JSONL、复合 sink、回放 | 事件是审计主链 |

## 9. 安全和权限模型

### 9.1 通用不变量

- 默认 deny；影子模式结构上无写能力。
- 每次受控写入必须绑定当前 `RUN_ID`、飞机、场景、目标和值。
- 租约有 TTL、最大写次数和单调时钟看门狗。
- permit 一次性使用，过期、重放、篡改或跨 manager 使用均拒绝。
- 状态必须新鲜、序列递增、仿真时间不倒退、飞机身份一致。
- 自动驾驶接通或实体操纵冲突会撤权或中止。
- NaN/Inf、包线越界、变化率越界、遥测失败、读回不一致均 fail closed。
- 中止/急停会中和连续控制、恢复离散原值、尝试安全停车并释放权限。
- 发送成功不代表成功；必须以独立读回和最终状态为准。

### 9.2 授权输入

地面授权模型要求：

- `GroundWriteAuthorization` 绑定 `RUN_ID`、C172SP、隔离场景和 G9/G10/G11；
- 场景必须确认桌面模拟、静态安全位置、停车刹车、无交通、无控制争用、多机关闭、
  急停就绪；
- 文档策略要求用户对新的 RUN_ID 明确授权。

飞行授权模型要求：

- `FlightWriteAuthorization` 绑定 `RUN_ID`、CYKF、跑道、检查点、场景版本、天气、
  载荷、重心、故障配置和 G12/G13/G14；
- 场景必须确认桌面模拟、无多机、外部系统断开、无控制争用、急停就绪、操作者监控；
- 实际飞行 runner 还要求本机输入精确的 `ARM <RUN_ID>`。

注意：当前 `run_g12_g14_strict.py` 将本机 `ARM <RUN_ID>` 作为非空
`standing_instruction` 创建授权。它没有在代码中校验来自当前聊天的完整中文授权句。
因此“用户显式授权”仍有一部分是流程约束，而不是完整的机器强制约束。后续修改时
不应弱化这一点；更合理的方向是让代码和文档策略一致。

## 10. 当前测试与验证状态

`test-results/status-index.json` 是交接基线的权威状态源；
`LATEST_RUN.txt` 只能表示按时间最新运行。

| 范围 | 权威运行 | 状态 | 可得出的结论 |
| --- | --- | --- | --- |
| G0–G8 | `20260829-185729` | PASS | 环境、静态质量、离线测试、契约、mock、故障、认知验证、XPC 只读、影子端到端通过 |
| G9–G11 | `20260825-192526` | PASS | 隔离 X-Plane 的受控地面离散、三轴小幅和低速滑行通过 |
| G12–G14 offline | `20260829-185640` | PASS | 可进入分阶段 G12 仿真实测；不是任何实机阶段 PASS |
| G13 landing debug | `20260829-201835` | DEBUG PASS | 只证明快速着陆调试链完成，不是正式门禁 |
| full mission | `20260829-204925` | ABORTED | 完整任务未通过，G14 未通过 |

历史精选报告显示：

- G0–G8 影子端到端至少获得 90 个实机只读样本，写入为 0，关键可观察开关前后不变；
- G9 写入后防撞灯恢复原值，权限释放；
- G10 三轴测试完成并归中；
- G11 距离、速度、航向、横向误差和停止恢复满足当次门槛；
- G12–G14 dry-run 通过静态质量和相关离线测试，但报告明确禁止解释为 live PASS；
- 最新完整任务在返场/下降后因 stale 状态与清理读回问题中止。

## 11. 已知限制、风险和不一致

### P0：完整任务尚未通过

`20260829-204925` 是当前最新运行，但状态为 ABORTED。必须保留失败证据，先在假端点、
回放和只读数据上定位 stale snapshot 与暂停清理读回失败的根因。操作者误触自动驾驶
也说明控制争用与现场流程需要继续验证。

### P0：禁止把离线准备结论升级为实机结论

`20260829-185640` 的 PASS 只说明离线准备完成。G12、G13、G14 的正式 live 状态分别
是 `NOT_ESTABLISHED_BY_HANDOFF_BASELINE`、`NOT_ESTABLISHED_BY_HANDOFF_BASELINE`、
`NOT_PASSED`。

### P1：授权策略与 runner 的机器校验不完全一致

文档和 Pydantic 模型支持“当前消息中的精确授权”或 standing instruction；飞行 runner
实际用本机 `ARM <RUN_ID>` 创建 standing instruction。接手者不应仅因为能输入 ARM
就认为已经获得了扩大写入范围的授权。

### P1：移交完整性文件缺失

`DEVICE_HANDOFF.md` 提到根目录应有 `handoff-manifest.json` 和 `SHA256SUMS.txt`，但当前
解压后的项目根目录没有这两个文件。当前文件中有 wheelhouse、锁文件和精选报告，
但无法仅靠本目录完成原始 ZIP 的哈希校验。如需正式跨设备验收，应从外层交付目录或
重新运行 `scripts/build_handoff.py` 获取对应清单和校验和。

### P1：完整参考资料不在核心包

全任务配置包含 `reference://papers/...` 和 `reference://manuals/...` 来源，但核心包未
包含完整 `references/` 目录。两份 `.docx` 可以解释技术路线，不能替代原论文、C172
手册、X-Plane navdata 或完整 evidence 包。

### P2：历史文档可能落后于当前配置

`docs/progress/20260825_G12-G14_remediation.md` 记录当时模板仍为
`pending-review`；当前正式全任务配置已是 `offline_verified_staged_live_required`。
判断当前状态时，优先级应为：

1. `test-results/status-index.json`；
2. 对应 `selected-test-reports/<RUN_ID>/reports/final_report.json`；
3. 当前代码和当前版本配置；
4. `DEVICE_HANDOFF.md`；
5. 历史 progress 文档；
6. DOCX 研究背景报告。

### P2：仓库来源信息有限

当前 Git 仓库位于 `main`，工作区在生成本文件前是干净的，只包含一个基线提交，且
没有配置远程仓库。无法从本包推断上游地址、PR 历史或更早提交。

## 12. 安装与安全验证

Windows 10/11 x64、Python 3.11 x64：

```powershell
Copy-Item .env.example .env.local
# 编辑 .env.local 中的路径
.\scripts\bootstrap_windows.ps1
. .\scripts\activate_environment.ps1
.\scripts\verify_installation.ps1 -FullQuality
```

安装使用 `wheelhouse/`、`requirements-lock-win-py311.txt` 和
`pip --require-hashes`，不应复制旧设备的 `.venv`。

首次接手建议只执行：

```powershell
git status --short --branch
python -m digital_pilot.cli env-check
python -m digital_pilot.cli run-shadow --source fixture --duration-s 0
python -m ruff check src scripts tests
python -m mypy src scripts
python -m pytest
```

只有在明确需要只读 XPC 验证且 X-Plane/XPC 已启动时，再执行：

```powershell
python -m digital_pilot.cli env-check --probe-xpc
python -m digital_pilot.cli run-shadow --source xpc --duration-s 10 --sample-hz 10
```

不要把任何 `--execute-*`、场景 setup 或 override release 命令混入普通安装验证。

## 13. 修改和扩展规则

### 13.1 修改代码

1. 先读取 `status-index.json`、相关失败报告和当前配置。
2. 先添加最小回归测试，再修改实现。
3. 涉及 UDP 时，先用假端点或内存模拟器验证。
4. 运行 Ruff、mypy、pytest；涉及门禁时再运行对应 dry-run。
5. 不删除失败断言、不降低阈值、不把 BLOCKED 改写为 PASS。
6. 代码或配置变化会使原实机 `RUN_ID` 和指纹失效。

### 13.2 新增机型

- 复制完整飞机包结构；
- 定义身份、DataRef、Command、单位、形状、索引、范围和权限；
- 实现适配器契约和错误 fixture；
- 为每个新写项增加白名单、permit、读回、恢复、急停和审计测试；
- 不允许认知/任务层直接写 DataRef。

### 13.3 新增任务

- 提供版本化场景、路线、阶段转换、动作、控制包线、中止和恢复策略；
- 每个数值和动作应有来源键；
- 产生式规则与 SOP/任务绑定必须可追踪；
- 新的飞行写入能力必须经过离线验证和分阶段门禁，不得直接跳到 G14。

## 14. 面向 ChatGPT 的接手协议

新的 ChatGPT 在开始工作时应遵循：

1. 把本文件当作导航，而不是把任何历史 PASS 当作永久真相。
2. 先检查当前 `git status`、`status-index.json`、目标配置和目标运行报告。
3. 区分“解释/诊断”“修改代码”“执行仿真写入”三类请求，不自动扩大权限。
4. 默认只运行离线或 GETD 只读命令。
5. 未经用户针对当前任务和当前 RUN_ID 的明确授权，不执行任何写路径。
6. 即使用户授权，也先完成只读场景/指纹/前置门禁检查，并展示将要写入的范围。
7. 失败时保留 RUN_ID、随机种子、原始报告和审计证据；不要覆盖失败运行。
8. 结论必须注明是离线、影子、地面受控、飞行 debug 还是正式 gate。
9. 引用技术依据时，区分当前代码、当前配置、历史测试、论文/手册和工程推断。
10. 任何“已通过”“已修复”声明都应以本轮实际命令输出为依据。

### 可直接粘贴给新 ChatGPT 的起始提示

```text
请先阅读 docs/handoff/CHATGPT_PROJECT_HANDOFF_20260901.md、
docs/handoff/DEVICE_HANDOFF.md、test-results/status-index.json，以及与本次任务有关的
selected-test-reports。项目是 Python 3.11 的 X-Plane 11 C172SP 数字飞行员研究原型。
默认只读，影子路径不得写 X-Plane。G0-G8 和 G9-G11 有正式 PASS；G12-G14 只有离线
准备 PASS，最新完整任务 20260829-204925 已 ABORTED，G14 未通过。先检查 git status，
再说明你理解的任务范围、涉及的输入输出和安全边界。除非我针对当前 RUN_ID 明确授权
仿真写入，否则不要执行 DREF、CTRL、COMM、POSI、场景 setup 或 override release。
任何修改先补回归测试，并运行 Ruff、mypy、pytest。不要把 dry-run/debug PASS 写成
正式飞行门禁 PASS。
```

## 15. 推荐的后续工作顺序

1. 以 `20260829-204925` 的精选报告和可获得的完整 evidence 为起点，离线复现并诊断
   stale snapshot 与暂停清理读回失败。
2. 增加相应回归测试，确认中止和清理路径在状态陈旧、自动驾驶冲突、读回失败时保持
   确定性且可恢复。
3. 统一飞行授权的文档策略、Pydantic 模型与 runner 机器校验。
4. 恢复或重新生成 `handoff-manifest.json`、`SHA256SUMS.txt`，确认核心包与 evidence 包
   的完整性。
5. 在不改变门禁结论的前提下重新跑完整离线质量链。
6. 只有在新的场景、指纹、RUN_ID、操作者确认和分阶段授权全部建立后，才考虑新的
   G12 实测；不得跳过 G12/G13 前置条件直接尝试 G14。

## 16. 主要事实来源

- 项目总览与安全声明：`README.md`
- Phase-1 架构：`docs/architecture/phase1_design.md`
- 跨设备部署与状态：`docs/handoff/DEVICE_HANDOFF.md`
- 当前权威状态：`test-results/status-index.json`
- 精选门禁报告：`selected-test-reports/`
- 只读组合根：`src/digital_pilot/runtime.py`
- 核心数据契约：`src/digital_pilot/types.py`
- XPC 只读网关与飞机适配：`src/digital_pilot/simulator/`
- 地面写入链：`src/digital_pilot/ground_control.py`、`ground_tests.py`
- 飞行写入链：`src/digital_pilot/flight_control.py`、`flight_tests.py`
- 完整任务：`src/digital_pilot/full_mission.py`、`mission_execution.py`
- 指纹和授权：`src/digital_pilot/provenance.py`
- CYKF 全任务配置：`configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml`
- 技术背景：`数字人副驾驶_文献技术分析报告.docx`
- XPC 接口背景：`XPlaneConnect与X-Plane信号交互报告_优化版.docx`

---

本交接文档描述的是 2026-09-01 核心包的可读基线。若代码、配置、X-Plane、插件、
ACF、场景或依赖发生变化，应重新采集指纹、重新运行门禁，并更新本文档中的状态。
