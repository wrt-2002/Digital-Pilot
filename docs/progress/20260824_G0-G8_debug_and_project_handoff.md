# 数字飞行员项目 G0–G8 Debug 与进度交接报告

## 1. 文档用途

本文档记录 2026-08-24 完成的第一轮严格测试修复、实现改动、复测闭环及最终状态，供后续聊天、开发代理或测试人员快速恢复项目上下文。

项目根目录：

`C:\Users\Administrator\Documents\数字飞行员`

本轮工作的目标是修复首次严格测试 `RUN_ID=20260824-131707` 中的 G2–G7 缺陷，并持续执行“修改—测试—分析—再修改”，直到 G0–G8 连续两轮全部通过。

本轮始终遵守以下边界：

- 仅允许从 X-Plane/XPlaneConnect 读取状态。
- 未发送 DREF、CTRL、POSI、COMM、SIMU 或其他模拟器写命令。
- 未宣称系统已经具备滑行、飞行安全性、人因有效性、适航性或认证结论。
- 当前最高结论仅为 `READY_FOR_CONTROLLED_GROUND_WRITE_TEST`。

## 2. 初始测试结果

首次测试运行：`20260824-131707`

| 阶段 | 初始状态 |
| --- | --- |
| G0 | PASS |
| G1 | PASS |
| G2 | FAIL |
| G3 | FAIL |
| G4 | FAIL |
| G5 | FAIL |
| G6 | FAIL |
| G7 | FAIL |
| G8 | BLOCKED |

初始缺陷统计：

- P0：0
- P1：6
- 最终结论：`NOT_READY_FOR_CONTROLLED_GROUND_WRITE_TEST`

主要根因如下：

1. 总覆盖率及 Safety、XPC、SOP、Production 等关键模块覆盖率不足。
2. 飞机包仍使用弱类型 YAML，缺少 schema 版本、单位一致性、重复 ID 和读写权限校验。
3. 驾驶员画像和随机种子被硬编码，CLI 无法显式覆盖。
4. 缺少状态连续性监测、权限撤销状态机、急停、控制异常隔离和遥测降级。
5. SOP 仅包含 4 项，未实现论文附录中的 14 项启动前/启动任务。
6. 画像参数未完整作用于认知时延、运动时延、控制增益和工作负荷。
7. XPlaneConnect 1.2.1 实际返回 `RESP\0`，原解析器仅接受 `DREF/GETD`。
8. G7 未通过，因此 G8 按门禁规则被阻塞。

## 3. 核心代码改动

### 3.1 XPlaneConnect 只读网关

主要文件：`src/digital_pilot/simulator/xpc.py`

完成的改动：

- 增加独立的 `build_request()` 和 `parse_response()`，便于协议单元测试。
- 接受 XPlaneConnect 1.2.1 的标准五字节响应头 `RESP\0`。
- 保留明确登记的旧响应头 `DREF\0`、`GETD\0` 兼容处理。
- 严格验证：
  - 响应头；
  - DataRef 行数；
  - 每行数组长度；
  - 截断数据；
  - 多余尾部字节；
  - DataRef 名称长度；
  - 1–255 个 DataRef 的协议边界。
- 保留公共 API 的 255 个 DataRef 上限，256 个及以上在发送前拒绝。
- 实机发现单个 UDP GETD 请求包含 150–255 个重复 DataRef 时 XPlaneConnect 会超时；因此新增稳定传输分批：默认按 100 个一批，将 255 个请求拆分为 `100 + 100 + 55`，对外仍返回完整 255 行结果。
- 类中继续不提供任何写、控制、位置、暂停或命令 API。

### 3.2 飞机包强契约与 AircraftAdapter

主要文件：`src/digital_pilot/simulator/adapter.py`

完成的改动：

- `DataRefBinding` 新增：
  - `unit`；
  - `writable`；
  - `shape`；
  - `expected_length`；
  - 受约束的 `index`；
  - 受约束的 `value_type`。
- 当前 Phase-1 飞机包所有 DataRef 均为 `writable: false`。
- 所有飞机包 YAML 必须声明 `schema_version: "1.0"`；缺失或不支持的版本 fail-closed。
- 飞机包加载时增加跨文件验证：
  - 语义信号唯一；
  - DataRef/index 组合唯一；
  - 感知对象 ID 唯一；
  - 单位声明与 binding 一致；
  - 索引不能超出预期长度；
  - 范围结构合法；
  - 感知对象引用的信号和控制器存在；
  - Motor affordance 的验证信号存在；
  - Phase-1 中出现可写 DataRef 时立即拒绝。
- 经过验证的飞机包生成 SHA-256 内容哈希，并纳入运行配置哈希。
- Adapter 严格检查返回行数、数组长度和 NaN/Inf。
- 越界数据标记为 `stale_signals`，交由连续性监测器 fail-closed，而不是默默使用。
- 快照增加请求序号、模拟器时间和飞机身份令牌。

### 3.3 状态连续性与安全权限

主要文件：`src/digital_pilot/safety.py`、`src/digital_pilot/types.py`

新增 `AircraftStateContinuityMonitor`，用于检测：

- 过期快照；
- stale 信号；
- 重复或倒退的快照序号；
- 重复或倒退的请求序号；
- 模拟器时间倒退；
- 默认超过 5 秒的异常模拟时间跳变；
- 运行期间飞机 ID 或飞机身份令牌改变。

`AircraftStateSnapshot` 新增：

- `request_sequence`；
- `simulator_time_s`；
- `aircraft_identity_token`；
- 数字信号和模拟器时间的有限值验证。

新增权限状态机：

- `OBSERVE_ONLY`；
- `SHADOW_ACTIVE`；
- `REVOKED`；
- `FAULTED`；
- `EMERGENCY_STOPPED`。

`ControlAuthorityManager` 现在支持：

- 兼容性通过后进入影子活动状态；
- 显式权限撤销；
- 故障状态；
- 急停状态；
- 被撤销、故障或急停后拒绝再次授权。

新增 `ControlConflictDetector`：

- 读取自动驾驶接通状态和俯仰、滚转、偏航人工输入；
- 默认人工输入绝对值超过 0.05 且持续 200 ms 时判定冲突；
- 冲突只会撤销影子建议权限，不会向模拟器写入。

### 3.4 运动模块急停

主要文件：`src/digital_pilot/motor/module.py`

完成的改动：

- 新增 `emergency_stop(reason)`。
- 急停时：
  - 设置永久急停状态；
  - 在途动作被标记为 `INTERRUPTED`；
  - 无在途动作时记录 `motor.emergency_stop` 事件；
  - 后续离散和连续动作全部拒绝。
- 每个动作阶段转换前重新检查急停状态。
- Motor telemetry 现在记录实际阶段时延：
  - preparation；
  - initiation；
  - verification。

### 3.5 控制模型异常隔离

主要文件：`src/digital_pilot/control/models.py`

完成的改动：

- `ControlModelLayer` 捕获外部或可替换控制模型抛出的异常。
- 异常后自动调用 `NullControlModel`，返回 pitch/roll/yaw 全零的安全输出。
- fallback metadata 记录：
  - 原控制模型 ID；
  - 异常类型；
  - NullControl 来源命令。
- Cascaded PID 输出 metadata 记录实际使用的控制增益，便于画像敏感度和回放检查。

### 3.6 遥测降级与证据保留

主要文件：`src/digital_pilot/telemetry.py`

完成的改动：

- `CompositeTelemetry` 不再因单个后端失败而停止后续 sink。
- 所有 sink 独立尝试写入，失败被记录到 `failures`。
- 新增 `degraded` 状态。
- 只要内存或其他二级 sink 成功，当前事件仍会保留。
- 所有 sink 均失败时抛出 `OSError`，保持 fail-closed。
- Runtime 使用内存遥测与 JSONL 遥测组合，因此磁盘故障不会立即丢失当前审计证据。

### 3.7 CLI、运行清单与可复现性

主要文件：`src/digital_pilot/cli.py`、`src/digital_pilot/runtime.py`、`src/digital_pilot/config/loader.py`、`src/digital_pilot/registry/manifest.py`

CLI 新增参数：

- `--pilot-profile`；
- `--pilot-profile-version`；
- `--seed`；
- `--duration-s`；
- `--sample-hz`。

运行时改动：

- fixture 默认保持单场景运行。
- XPC 默认执行 10 秒、10 Hz 的有界影子采样。
- 运行清单记录有效画像、画像版本、随机种子、时长、采样率和组合配置哈希。
- 配置哈希现在同时包含项目选择参数和飞机包内容哈希。
- 相同画像和种子产生相同语义签名；UUID 和墙钟时间不参与语义复现比较。
- CLI 任务取消时调用 Runtime 急停路径。
- 连续 XPC 快照在每次接收后立即进行 freshness 和连续性验证。

这里修复了 G8 复测中发现的一个运行期问题：原实现先收集完整 10 秒快照，再统一验证，导致第一帧被误判为过期约 11 秒。现在每帧在收到时立即验证。

### 3.8 驾驶员画像参数真正接入模型

完成的行为接入：

- `visual_encoding_speed` 调整视觉编码事件时延。
- `memory_retrieval_speed` 和 `production_execution_time` 调整 Production 时延。
- `motor_preparation_time`、`motor_initiation_time` 进入运动阶段 telemetry。
- `motor_execution_accuracy` 作用于连续影子动作目标。
- `control_gain_profile` 分别作用于 pitch、roll、yaw/heading 增益。
- `workload_sensitivity` 作用于总体工作负荷评分。
- `random_seed` 和 `stochastic_variation` 产生可复现的认知时延变化。
- 工作负荷计算使用事件中的实际 `duration_ms`，不再把所有 Motor transition 固定为 10 ms。

## 4. 配置和认知任务改动

### 4.1 飞机包配置

目录：

`configs/aircraft/xplane11.laminar.c172sp.steam`

全部 14 个飞机包 YAML 文件加入 `schema_version: "1.0"`。

DataRef 配置补充了以下语义信号：

- `simulator.time_s`；
- `engine.fuel_pump`；
- `engine.oil_pressure_psi`；
- `lighting.beacon`；
- `automation.autopilot_engaged`；
- `pilot_input.pitch`；
- `pilot_input.roll`；
- `pilot_input.yaw`。

同步补充了单位、合理范围、感知对象、驾驶舱区域和 Motor affordance。

### 4.2 14 项启动前/启动 SOP

配置文件：

`configs/sops/c172sp.steam.phase1_preflight/1.0.0.yaml`

当前 SOP 包含论文附录要求的 14 项：

1. 点火开关关闭；
2. 航电关闭；
3. 主电门打开；
4. 检查燃油量；
5. 襟翼收上；
6. 油门打开约 1/4 英寸；
7. 混合比置截止；
8. 防撞灯打开；
9. 辅助燃油泵打开；
10. 混合比全富油保持 5 秒后回到截止；
11. 辅助燃油泵关闭；
12. 点火启动、推进混合比并检查点火；
13. 检查滑油压力；
14. 航电打开。

每项继续复用以下七阶段认知链：

1. `ATTEND_CHECKLIST`；
2. `ENCODE_CHECKLIST_ITEM`；
3. `FORM_ITEM_REPRESENTATION`；
4. `ATTEND_AIRCRAFT_COMPONENT`；
5. `ENCODE_COMPONENT_STATE`；
6. `FORM_STATUS_REPRESENTATION`；
7. `DECIDE_AND_ACT_OR_ADVANCE`。

SOP 类型新增：

- `SopAction`；
- 动作序列；
- `hold_seconds`；
- `VerificationPredicate`；
- `equals`、`within_limit`、`finite_observation` 验证方式。

5 秒混合比 priming 和发动机启动使用动作序列表达，但只在认知时间轴和 telemetry 中执行，不进行真实等待或模拟器写入。

### 4.3 论文参考数据

文件：

`configs/datasets/xu_2024_reference/1.0.0.yaml`

每条数据现在包含：

- `sample_size`；
- `cohort`；
- `source_location`；
- human mean/SD；
- 可选 model mean。

当前记录的样本量：

- 启动前总体实验：`n=18`；
- 排除离群者后的起飞/爬升队列：`n=13`；
- NASA-TLX 比较队列：`n=13`，对应 `t(12)`。

这些数据只用于论文参考复现和趋势验证，不代表已经完成人因效度验证。

### 4.4 诊断 fixture 矩阵

新增：

`configs/diagnostics/failure_scenarios/1.0.0.yaml`

覆盖以下七类场景：

- omission；
- sequence error；
- delayed response；
- perception miss；
- rule selection error；
- motor failure；
- control deviation。

测试验证每类诊断都能回溯到实际 telemetry event ID。

## 5. 测试改动

新增或扩展的测试包括：

- `tests/test_xpc_gateway.py`
  - `RESP\0`；
  - 旧头兼容；
  - 截断、数量不匹配、尾部字节；
  - 255/256 边界；
  - UDP 超时；
  - GETD-only；
  - 255 个 DataRef 的 100/100/55 分批。
- `tests/test_contract_safety.py`
  - schema 版本；
  - 重复对象；
  - 错误单位；
  - 连续性和飞机身份；
  - 权限状态机；
  - 自动驾驶/人工输入冲突；
  - Motor 急停；
  - 控制模型 fallback；
  - 遥测二级证据。
- `tests/test_sop_profiles_and_edges.py`
  - 14×7 SOP 遍历；
  - 复合动作和 5 秒保持；
  - PilotProfile 差异；
  - Dataset 样本量；
  - Production 边界；
  - 七类诊断 fixture。
- `tests/test_runtime.py`
  - 显式画像和种子；
  - 配置哈希变化；
  - 慢视觉画像产生更长视觉事件时延；
  - 零写入和可回放 telemetry。
- `tests/test_safety_workload.py`
  - 实际 Motor 时延；
  - 工作负荷敏感度边界。

最终离线测试数量：31，全部通过。

## 6. 严格测试闭环

本轮保留了所有失败或中断 RUN_ID：

| RUN_ID | 结果 | 原因 | 后续修复 |
| --- | --- | --- | --- |
| 20260824-131707 | G2–G7 FAIL，G8 BLOCKED | 初始产品和验证缺口 | 执行本文档所述完整修复 |
| 20260824-152904 | G2 报告阶段中断 | Windows coverage 路径分隔符未归一化 | 修复严格测试器路径归一化；归类为测试基础设施问题 |
| 20260824-152953 | G0–G6 PASS，G7 FAIL | 单包 255 DataRef 导致 XPC 超时 | 新增稳定传输分批 |
| 20260824-153133 | G0–G7 PASS，G8 FAIL | 10 秒采样结束后才验证 freshness | 改为每帧接收时立即验证 |
| 20260824-153255 | G0–G8 PASS | 无 | 第一轮完整稳定性通过 |
| 20260824-153324 | G0–G8 PASS | 无 | 第二轮连续完整稳定性通过 |

严格测试器：

`scripts/run_g0_g8_strict.py`

它会创建新的 RUN_ID，运行 Ruff、mypy、pytest/coverage、契约、fixture、故障注入、认知验证、G7 实机只读探测和 G8 有界影子流程，并生成完整报告目录。

## 7. 最终测试结果

最新 RUN_ID：`20260824-153324`

上一连续通过 RUN_ID：`20260824-153255`

两轮结果均为：

| 阶段 | 状态 |
| --- | --- |
| G0 | PASS |
| G1 | PASS |
| G2 | PASS |
| G3 | PASS |
| G4 | PASS |
| G5 | PASS |
| G6 | PASS |
| G7 | PASS |
| G8 | PASS |

最终指标：

- P0：0；
- P1：0；
- 总覆盖率：89.42%；
- Safety/ControlAuthority：95.96%；
- XPC：97.18%；
- SOP：100%；
- Production：98.23%；
- Ruff：PASS；
- mypy strict：PASS；
- pytest：31 PASS；
- 模拟器写计数：0。

两轮 G8 均完成：

- 10 秒；
- 10 Hz；
- 至少 90 个真实 XPC 状态样本；
- 685 个 telemetry 事件；
- telemetry replay 验证通过；
- 运行前后电气、航电、点火、燃油泵和防撞灯状态完全一致；
- 未发现模拟器写事件。

最终结论：

`READY_FOR_CONTROLLED_GROUND_WRITE_TEST`

## 8. 主要结果文件

最新严格测试目录：

`test-results/runs/20260824-153324`

关键报告：

- `reports/G0-G8_summary.md`；
- `reports/final_report.md`；
- `reports/final_report.json`；
- `reports/stability_validation.md`；
- `feedback/change_recommendations.md`；
- `feedback/repair_iteration_trace.md`；
- `feedback/requirement_traceability.csv`。

上一轮连续 PASS 报告位于：

`test-results/runs/20260824-153255`

## 9. 当前项目能力状态

目前已经具备：

- 全 Python 的 QN-ACTR 启发式感知—认知—运动—控制影子链；
- 版本化、强校验的 C172 Steam Gauge 飞机包；
- 可替换 PilotProfile、SOP、Production Rules、Guidance、ControlModel 和 SafetySupervisor；
- 14 项启动前/启动认知 SOP；
- XPlaneConnect 1.2.1 实机只读连接；
- 有界、连续、可重放的 XPC shadow 运行；
- 状态连续性、冲突监测、权限撤销和急停；
- 控制异常 NullControl fallback；
- 遥测后端降级与二级证据；
- 可复现种子和画像敏感度测试；
- G0–G8 连续两轮严格通过。

目前尚未授权或实施：

- 任何模拟器 DataRef/Command/CTRL/POSI 写入；
- 受控地面写测试 G9–G11；
- 滑行测试；
- 飞行写入或飞行控制测试；
- 适航、人因有效性或飞行安全认证。

## 10. 后续聊天的推荐起始上下文

可将以下摘要直接提供给新的聊天：

> 项目位于 `C:\Users\Administrator\Documents\数字飞行员`。G0–G8 的初始缺陷已完成修复，最新连续通过 RUN_ID 为 `20260824-153255` 和 `20260824-153324`。31 个离线测试、Ruff、mypy 均通过；总覆盖率 89.42%，关键模块均超过 95%。XPlaneConnect 1.2.1 的 `RESP\0` 已兼容，最多 255 个 DataRef 会按 100/100/55 只读分批。14 项 SOP、状态连续性、权限撤销、急停、控制 fallback、遥测降级、画像/种子和诊断矩阵已经实现。两轮 G8 均完成 10 秒 10 Hz 实机影子运行，写计数为 0。当前最高结论为 `READY_FOR_CONTROLLED_GROUND_WRITE_TEST`；任何 G9–G11 写测试必须取得单独、明确且与新 RUN_ID 绑定的授权。

在继续下一阶段之前，应先阅读：

1. 本文档；
2. `test-results/runs/20260824-153324/reports/final_report.md`；
3. `test-results/runs/20260824-153324/feedback/repair_iteration_trace.md`；
4. `docs/testing/prompts/02_G9-G11_strict_test_prompt.md`。

未经用户针对新 RUN_ID 的明确写入授权，不得执行 G9–G11，也不得向 X-Plane 发送任何写命令。
