# Hess 认知—操纵集成架构

## 状态与边界

本集成复用了 `digital_pilot_platform/pilot/hess_pilot.py` 中采用 MIT 许可证的俯仰轴 Hess 实现。它定位为离线/影子模式研究模型，不是经过飞行认证的软件。仓库随附配置故意不包含从操纵力到 X-Plane 俯仰操纵量的增益和符号；在这两项参数都被明确提供前，Hess 会按照 fail-closed 原则拒绝运行。

本次改造不改变 G12、G13 或 G14 的任何历史结论。开发与验证过程中没有运行真实 X-Plane 写入器，没有更改飞行场景，没有释放 override，也没有产生支持新飞行门禁结论的证据。

### 1.3.0 连续操纵修订

`1.3.0` 让 legacy 俯仰基线与 Hess 残差共用同一个一阶滤波俯仰参考，避免阶段目标变化时两个控制分支追踪不同的瞬态目标。最终合成俯仰指令在统一幅值和速率限制之后增加可配置的加速度限制，默认上限为 `1.0 ratio/s²`，并记录限幅前指令、请求速率、限速后速率、最终速率、最终加速度和加速度限幅标志。

该行为变化使 `1.2.0` 的标定记录和受控运行证据不能直接代表当前控制器。任何新的模拟器写入都必须使用新的标定 ID、RUN_ID 和正常分阶段授权；历史报告继续保留其原版本结论。

### 1.2.0 重新标定基础修订

`1.2.0` 不直接提高模拟操纵力限幅。Hess 核心同时保留限幅前操纵力、限幅后操纵力、截断量和限幅标志；映射层另外记录幅值及速率限幅。全任务受控路径默认采用 `legacy PID + Hess residual`，Hess 初始权限由 manifest 限制在 5%～15%，并在阶段变化时用两秒线性斜坡平滑接入。最终合成俯仰指令只经过一次统一幅值和速率限制。

连续操纵力限幅时长、分阶段限幅比例、实际 Hess 权限和最终指令限速比例会进入任务指标及 CSV。限幅比例超过 10% 或连续限幅超过 1 秒时，标定健康度标记为 `NEEDS_RECALIBRATION`。这些阈值是工程调试门槛，不是适航标准。

`scripts/replay_hess_calibration.py` 可将历史审计中的俯仰误差输入当前 Hess 核心，并比较多组 `ke/kedot` 比例。该工具是只读开环重放，只用于发现尺度和限幅问题，不能代替 PID-only、Hess-only、组合控制的闭环对照试验。

### 1.1.0 人因稳定性修订

`1.1.0` 根据受控 G12 审计中可重复的俯仰极限环作出离线修订：执行器按控制周期总时长补偿 XPC 读写开销；Hess 增加连续的姿态误差与误差率感知死区；任务俯仰参考经过一阶平滑；实时组合中 Hess 直接拥有俯仰轴，不再与跟踪同一误差的 legacy 俯仰 PID 相加。legacy 仍负责滚转、偏航和油门。

工程初始化参数降低了误差和误差率增益，并放宽 Sigma 策略切换区间，以避免小误差下长期撞击模拟操纵力限幅。这些更改使旧控制器版本、配置哈希和标定记录全部失效。后续 `1.2.0` 又改变了实时组合和审计字段，因此 `1.1.0` 标定记录同样不能沿用。

### 术语约定

- **shadow/影子执行环境**：结构性只读的运行组合根，可以读取 X-Plane 或 fixture，但不持有模拟器写入能力。
- **`shadow_compare` 控制模型**：在影子执行环境中同时计算 legacy 与 Hess 以供比较的控制器选择，不是一套独立的写入环境。
- **XPC**：XPlaneConnect 通信协议及网关。**DataRef** 是 X-Plane 数据引用。
- **lease/permit**：受控写入路径中的短期权限租约和一次性写入凭证。
- **G12/G13/G14**：项目现有的分阶段飞行验证门禁；本文不改变其状态。

## 数据流

改造前的影子模式数据流为：

```text
AircraftStateSnapshot -> 感知/注意 -> 认知/SOP/Mission
-> FlightGuidanceCommand -> PID/控制模型 -> ControlOutput -> SafetySupervisor
```

全任务路径生成 `MissionGuidance`，然后调用硬编码的 `ClosedLoopMissionController`。该控制器的输出原本就会依次经过飞行包线审查、操纵争用检查、lease、一次性 permit、受控 XPC 网关和独立读回。

改造后的控制边界为：

```text
语义化 C172 AircraftStateSnapshot ---------------------------+
       |                                                           |
       v                                                           |
感知/注意 -> 认知/SOP/Mission                               |
       |                                                           |
       v                                                           |
FlightGuidanceCommand <- MissionGuidance 桥接层                 |
       |                                                           |
       v                                                           |
CognitiveTargetHold（新鲜度、阶段、身份、时间）                 |
       |                                                           |
       +--------------------> Hess 俯仰模型 <-------------------+
                                  |
                     Hess 俯仰通道贡献量
                                  |
             与 legacy 滚转/偏航/油门合成标准 ControlOutput
                                  |
                                  v
SafetySupervisor / FlightEnvelopeSupervisor / 争用检测
                                  |
                         lease -> permit -> XPC -> 读回
```

Hess 被限定在 `digital_pilot.control` 内部。它不导入 XPC、socket、受控网关或飞行控制权限模块。启动器、mixture、襟翼、刹车、灯光及其他座舱操作所使用的离散 command 和 DataRef，仍然走现有 SOP/motor/受控操作路径。

## 认知到 Hess 的接口契约

`FlightGuidanceCommand` 仍然是唯一的语义化控制意图类型。全任务引导会被转换为该类型，而不会为 Hess 创建一套并行的目标数据结构。

| 字段 | 单位/来源 | 更新与有效性规则 |
| --- | --- | --- |
| `command_id` | UUID 意图标识 | 在新的认知/任务目标产生时更新 |
| `target.pitch_deg` | 度，来自认知/任务 | 当前 Hess 俯仰通道的必需输入 |
| 航向/空速/高度/滚转 | 度、kt、ft、度 | 供 legacy 轴控制与审计使用 |
| `phase`、`source_rule_id`、`source` | 认知/任务溯源 | 必须与当前任务阶段一致 |
| `created_at`、`simulator_time_s` | UTC/模拟器秒 | 用于拒绝过期目标或来自“未来”的目标 |
| `valid_for_s`、`valid` | 秒/布尔值 | 显式的有限生存期与失效标记 |
| 飞机 ID 与身份 token | 语义适配器 | 必须与当前快照一致 |

排序和身份检查同时使用两个对象的字段：`FlightGuidanceCommand.aircraft_id` 与 `aircraft_identity_token` 绑定意图所属飞机；`AircraftStateSnapshot.sequence`、`request_sequence`、`aircraft_id`、`aircraft_identity_token` 和 `simulator_time_s` 则用于证明后续快照仍属于同一架飞机且按顺序前进。已绑定的可选身份或时间字段如果在后续快照中消失，也会被视为失效，而不是降级继续运行。

`CognitiveTargetHold` 允许认知模型和连续控制器以不同频率运行。一个控制周期可以继续使用上一个有效目标；但如果出现快照过期、信号失效、sequence 不前进、引导过期、阶段不匹配、飞机身份变化或模拟器时间回退，它会按 fail-closed 原则拒绝继续控制。

有效期优先使用模拟器时间判定：当 command 和 snapshot 都含有 `simulator_time_s` 时，`age_s = snapshot.simulator_time_s - command.simulator_time_s`；否则使用 `age_s = snapshot.timestamp - command.created_at`。`age_s < 0` 表示目标来自未来，`age_s > valid_for_s` 表示目标已过期，两者都会被立即拒绝，当前不设隐式容差。

影子模式的 Hess 时间步长为 `1 / sample_hz`。全任务路径会单独检查实测模拟器时间的连续性，Hess 适配器则按已配置的固定控制周期推进。Hess 数学模型不使用墙上时钟计算采样步长。在影子模式中，认知按较慢的频率刷新，Hess 则对每一个在线采集的控制快照进行计算。全任务桥接层也会在两次认知刷新之间保持同一个 intent ID；由飞机状态派生的低层俯仰参考可以更新，但不会因此伪造新的认知意图。

具体而言，任务阶段、waypoint、航向/高度/空速等语义目标变化时必须生成新 `command_id`；在同一认知意图下，由当前空速、高度和垂直速度派生的低层俯仰参考可以随控制周期更新，但保留原 `command_id`。重复或倒序 sequence 会被拒绝；默认连续性监视器还会拒绝超过 5 秒的模拟器时间跳变。Hess 核心本身只接受固定步长，如果步长不一致会报错并重置，而不会带着旧动态状态继续运行。

## Hess 状态与输出

复用的 Hess 核心保留了两个传输延迟 FIFO、误差变化率估计器、Sigma 策略、本体感觉反馈、飞行员内部模型、二阶神经肌肉动力学和带固定随机种子的有色余差。在普通目标更新和任务阶段变化中，这些动态状态会持续保留。只有在显式 reset、身份/时间不连续、全任务中止或紧急清理时才会重置。

适配器首先计算 `target_pitch_deg - actual_pitch_deg`，然后将 Hess 核心推进一个时间步，最后把以牛顿为单位的模拟飞行员输出映射为归一化俯仰操纵比。限幅前力值和限幅后力值都会保留。映射公式为：

```text
pitch_ratio = pitch_sign * pitch_gain_ratio_per_n * modeled_force_n + pitch_bias
```

死区、俯仰绝对限幅和可选速率限制均来自显式映射配置。无法从原 Hess 模型中安全推断 X-Plane 俯仰符号，因此必须明确设置为 `-1` 或 `1`；增益必须为正数。仓库随附 manifest 中的这两项值均为 `null`。由于来源 Hess 实现没有对滚转、偏航和油门进行建模，这三个通道始终使用 legacy 控制器的输出。全任务当前版本默认还保留 legacy 俯仰基线，仅把 Hess 作为低权限残差；`direct` 组合必须显式选择，不能作为重新标定阶段的默认路径。

## 配置与飞行员画像

`configs/control_models/hess/manifest.yaml` 记录了模型/来源版本、输入输出 schema、各轴控制权、时序模型、验证状态、参数、技能端点和可为空的俯仰映射。来源实现中的数值参数被标记为 `engineering_initialization`，不将其宣称为已辨识的生理参数或 C172 参数。原有的熟练/新手参数变化方向以画像端点转换的方式得以保留，其他现有技能等级则解析为来源实现的标称值。未知字段、超出范围的值、不完整标定和非有限值都会被拒绝。

可用控制器选择为：

- `legacy` 或 `cascaded_pid`：保持不变的默认 PID 路径。
- `hess`：Hess 控制俯仰，legacy 控制滚转、偏航和油门。
- `shadow_compare`：根据同一个被保持的目标同时计算 legacy 和 Hess 输出，并记录两者及数值差异。

因此，“执行环境”和“控制模型选择”是两个独立维度。当前 CLI 中上述三种选择都运行在只读 shadow/offline 组合根内。`shadow_compare` 返回的标准 `ControlOutput` 采用 Hess 俯仰与 legacy 其他通道的合成值，但该值仅供对比 telemetry 和离线评估，不会被交给任何模拟器写入能力。

在任何模式下，影子模式组合根都是结构性只读的。全任务路径接受注入的 `MissionControlModel` 以便进行离线接口验证；如果不注入，则保持使用原 `ClosedLoopMissionController` 作为默认控制器。受控飞行预检门会拒绝所有注入的控制器，包括 Hess、对比控制器及伪装为原控制器的子类。如果未来需要启用某个新控制器，必须新增经评审的控制器/版本/配置授权，不能仅依靠 CLI 标定参数获得写入权限。

## Telemetry 与安全

现有运行 manifest 现在会记录实际执行的控制器 ID/版本，以及覆盖已解析 Hess 参数和映射配置的哈希。现有 JSONL telemetry 首先记录快照和语义意图，然后记录：

- `control.hess`：目标俯仰、实际俯仰、误差、限幅前/后模拟操纵力、截断量、连续限幅时长、映射前/后俯仰输出、阶段权限、最终合成限幅状态、完整 Hess 单步状态、飞行员画像、源 command、任务阶段、控制器版本/配置哈希及各轴控制权；
- `control.shadow_compare`：两套标准控制输出及其数值差异；
- `control.output`：最终的标准 `ControlOutput`；
- `safety.decision`：允许/拒绝结果、权限状态、原因，以及影子路径没有尝试模拟器写入的确认。

这些记录可以用于审计“快照 → 意图 → 误差/Hess 状态 → 合成输出 → 安全裁决”的数据链。manifest 中的 `random_seed`、控制器版本和配置哈希可以帮助复现运行，但文档不将单独 JSONL 日志宣称为脱离配置文件后仍可独立精确重放的完整快照。确定性重放还需要与哈希一致的完整配置、相同随机种子、输入快照和 reset 时序。

Hess 输出没有绕过安全层的特殊路径。Hess 映射字段与 `ControlOutput` 都会拒绝非有限值，`ControlOutput` 还会拒绝超出归一化范围的值。现有飞行路径会继续检查状态/输出包线、输出速率、自动驾驶断开状态、物理操纵争用、授权、telemetry 健康状态、飞机身份、时间连续性、lease、permit、受控写入和读回。任务中止时会在现有中立化/暂停/刹车/释放清理流程之前重置已注入控制器。

## 验证与剩余工作

离线测试已覆盖：目标保持与替换、目标溯源、状态持续性、延迟与神经肌肉动力学、确定性余差与 reset 重放、显式俯仰符号、未支持轴的 legacy 委托、XPC import 边界、Hess/对比模式零写入、全任务注入、受控写入拒绝、安全包线/速率拒绝、自动驾驶/人工操纵争用和 legacy 回归。

在任何分阶段真实写入前，项目仍需要完成：经独立评审的 C172 操纵力到俯仰操纵量辨识，覆盖增益、符号、死区、速率和限幅；针对时序与飞行员画像的人在环验证；经评审的包线证据；以及正常的分阶段授权流程。CLI 中的测试标定值不能作为上述任何步骤的证据。
