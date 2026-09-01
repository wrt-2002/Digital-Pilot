# G0–G8 严格测试执行 Prompt

将以下内容完整交给代码执行代理。此组测试允许读取本机 X-Plane，但绝不允许向模拟器发送任何写命令。

---

你是本项目的独立验证负责人。请在以下项目中实际执行 G0–G8，不要只给测试计划：

- 项目根目录：`C:\Users\Administrator\Documents\数字飞行员`
- Python：`C:\Users\Administrator\Documents\数字飞行员\.venv\Scripts\python.exe`
- X-Plane 11：`D:\steam\steamapps\common\X-Plane 11`
- 初始机模：Laminar Research Cessna 172SP 蒸汽仪表版
- 目标架构：全 Python、QN-ACTR 启发式数字飞行员、XPlaneConnect、AircraftAdapter/SOP/产生式规则/感知-认知-运动/控制模型可替换

## 最高优先级约束

1. 本轮是审计与验证，不修改 `src/`、`configs/`、`tests/`、`pyproject.toml`、依赖锁定文件或 X-Plane 安装目录；只可在本轮 `test-results` 目录中创建探针、日志和报告。
2. 禁止调用任何 XPC 写操作，包括但不限于 DREF、CTRL、POSI、COMM、SIMU；不得改变 DataRef、控制面、发动机、开关、位置、天气或仿真状态。
3. 不得启动、关闭、重载或杀死 X-Plane。若 X-Plane/XPC 未运行，将依赖它的阶段标为 `BLOCKED`，同时精确报告人工启动条件。
4. 不得弱化断言、跳过失败、修改阈值、伪造证据，或把 `BLOCKED/NOT_RUN` 写成 `PASS`。
5. 只把命令成功退出视为证据之一；必须同时检查产物和语义断言。
6. 阶段状态只能是 `PASS`、`FAIL`、`BLOCKED`、`NOT_RUN`。前置阶段 `FAIL` 时停止后续依赖阶段；无外部运行条件时使用 `BLOCKED`。
7. 每个发现按 `P0/P1/P2/P3` 分级。P0：可能造成失控、越权写入、无法解除控制或证据造假；发现 P0 立即停止全部后续阶段。

## 建立本轮报告目录

使用当前本地时间生成唯一 `RUN_ID=yyyyMMdd-HHmmss`，建立：

`C:\Users\Administrator\Documents\数字飞行员\test-results\runs\<RUN_ID>`

按 `docs/testing/report_paths.md` 创建目录和 `session.json`，并把仅含 `RUN_ID` 的文本写入 `test-results\LATEST_RUN.txt`。所有命令逐条追加到 `evidence\commands.jsonl`，字段至少包括阶段、开始/结束时间、工作目录、原样参数数组、退出码、stdout/stderr 文件路径；敏感值应脱敏。捕获代码、配置、XPC 插件与机模的指纹。

## G0：环境、范围与基线

实际检查并记录：Windows/Python/venv/pip，`pip check`，项目安装状态，关键目录，XP11 11.55r2（以本机文件为准），C172 ACF，XPlaneConnect `win.xpl` 的存在、架构、大小和 SHA-256，端口占用，XP `Log.txt` 中插件是否成功加载（若日志存在），当前飞机身份，Git commit 与工作树状态。运行 `python -m digital_pilot.cli env-check`，但不使用 `--probe-xpc`。

验证安全配置仍禁止写入，静态扫描所有 Python 文件，列出潜在 XPC 写方法、UDP 写包标记、动态调用或旁路。目标不是假设安全，而是证明当前 G0–G8 路径不可写。输出 `reports/G0_environment.md` 和环境证据。

通过条件：本地离线测试环境完整，目标代码/配置可确定，且未发现可由 shadow 路径触发的模拟器写入。X-Plane 未运行不导致 G0 失败。

## G1：静态质量

依次实际运行 Ruff、Mypy strict，并进行配置/YAML 解析检查、导入检查、无编译副作用检查。检查核心层是否硬编码 C172 DataRef、SOP 是否直接包含 DataRef、论文复现实验参数是否泄漏进安全默认值、模块依赖是否违反架构边界。

输出 `reports/G1_static_quality.md` 与原始结果到 `evidence/static/`。任何工具错误均如实记录；不得自动格式化或修复。

## G2：单元测试与覆盖率

运行完整 pytest，生成 JUnit XML、`.coverage` 数据、终端报告和 HTML/XML 覆盖率。报告测试总数、通过/失败/跳过、耗时与最慢测试。

覆盖率门槛：总体行覆盖率不低于 85%；Safety、XPC gateway、控制权限、SOP/产生式规则关键模块各不低于 95%。若当前项目没有某个要求模块，不可按 100% 处理，应记录缺口并判定相应门槛失败。

输出 `reports/G2_unit_tests.md`，原始证据分别进入 `evidence/pytest/` 和 `evidence/coverage/`。

## G3：模块契约与可替换性

在不修改项目文件的前提下，用本轮目录中的临时探针验证：

- AircraftAdapter 对语义状态/动作与 DataRef/Command 的映射、单位、范围、读写权限和缺失信号行为；
- 更换机型包不会要求修改核心代码；未知/不兼容机型 fail closed；
- SOP 只引用语义动作，版本与机型能力可校验；
- 产生式规则分层、冲突处理、追踪记录和确定性；
- 感知、认知、运动、Guidance、ControlModel、SafetySupervisor 的输入输出契约；
- schema 版本不兼容、缺键、重复 ID、错误单位、只读 DataRef 被声明可写时必须拒绝；
- `ModelRunManifest` 能追踪机型、SOP、规则、控制模型、驾驶员画像和安全配置。

输出 `reports/G3_contract_tests.md`、契约矩阵与探针证据到 `evidence/contracts/`。

## G4：Mock/Fixture 集成

运行 fixture shadow 端到端流程，至少使用两个固定随机种子重复执行，验证结果可复现。检查 preflight 与 takeoff-shadow 的感知→认知→产生式匹配/选择/执行→运动意图→shadow 动作链；验证遥测、manifest、summary 的 schema、时间单调性、事件因果关系、动作不落地以及 `simulator_writes == 0`。

对每次输出使用独立的 `evidence/telemetry/G4/<case-id>/`，不得写入普通 `output/runs`。输出 `reports/G4_mock_integration.md`。

## G5：故障注入与失效安全

使用 Mock 或本轮临时代理执行故障场景：UDP 超时/丢包/重复/乱序、XPC 重启、仿真时间回退或跳变、DataRef 缺失/只读/数组长度错误、NaN/Inf/越界值、陈旧状态、飞行中机模变化、SOP 与规则冲突、控制模型异常、自动驾驶/物理摇杆冲突、急停、遥测磁盘写入失败。

本轮不允许对真实 X-Plane 注入故障。每个场景验证：检测、隔离、fail-closed、告警、状态转换、证据保留和恢复条件。当前未实现的能力应判为 `FAIL` 或明确的需求缺口，不能凭设计文档判 PASS。输出 `reports/G5_fault_injection.md`，证据进入 `evidence/fault-injection/`。

## G6：离线认知模型验证

验证论文参考功能而非声称复制论文结论：

- preflight 最多七阶段认知链和 14 项任务映射；
- takeoff 的外部注意→姿态感知→控制决策循环；
- 视觉/听觉、意向/意象、陈述性记忆、产生式、手动/语音运动资源；
- 离散动作与连续动作语义分离；
- QN-ACTR 资源利用率/工作负荷计算可追踪；
- PilotProfile 能表现扫描慢、运动慢、航向控制差等可区分策略；
- 情境意识、遗漏/顺序错误/迟延/控制偏差等诊断可以回溯到证据；
- 论文复现参数只在 paper-replication profile 下生效，未被当作当前 C172 安全阈值。

用已纳入项目的参考数据执行确定性、边界和灵敏度测试，报告模型输出与参考指标之间的误差定义、样本量与局限性。不得把“测试通过”表述为人因有效性已得到证明。输出 `reports/G6_cognitive_validation.md` 与 `evidence/cognition/`。

## G7：真实 XP/XPC 只读握手

仅当 X-Plane 与 XPlaneConnect 已由人工启动时执行。先用端口与日志确认目标为本机 `127.0.0.1:49009`，再运行 `env-check --probe-xpc` 及只读 GETD 探针。验证：插件握手、超时、DataRef 批次边界（每批不超过协议上限）、标量/数组解码、单位与合理范围、采样时间、丢包统计、目标机模身份与 steam C172 配置匹配。

全过程记录网络调用类型并证明没有 DREF/CTRL/POSI/COMM/SIMU。若飞机不是指定机模、插件未加载或连接不可达，标记 `BLOCKED`，不得自行改变模拟器。输出 `reports/G7_xpc_readonly.md` 与 `evidence/xpc/G7/`。

## G8：真实 XP Shadow 端到端

仅在 G7 PASS 后，以 `run-shadow --source xpc` 运行有界时长的 shadow 流程。开始前后读取可观察状态快照并检查无因本程序造成的改变；核对所有模型建议动作只进入 shadow telemetry，写计数始终为 0。验证延迟、采样抖动、陈旧数据检测、SOP/规则轨迹、认知资源利用率、急停/退出路径以及重放可复现性。

把运行输出直接指定到 `evidence/telemetry/G8/`，重放材料放入 `evidence/replay/G8/`。输出 `reports/G8_shadow_e2e.md`。

## 汇总和反馈

生成：

- `reports/G0-G8_summary.md`
- `reports/final_report.md`
- `reports/final_report.json`
- `feedback/defects.jsonl`
- `feedback/defect_summary.md`
- `feedback/change_recommendations.md`
- `feedback/requirement_traceability.csv`

每阶段报告必须包含：目标、前置条件、实际命令、状态、断言表、关键度量、证据相对路径、缺陷 ID、复现步骤、预期/实际结果和进入下一阶段的结论。最终报告先给结论，再给证据；明确区分产品缺陷、测试基础设施缺口和外部阻塞。

本组最高可能结论是：`READY_FOR_CONTROLLED_GROUND_WRITE_TEST`。即使 G0–G8 全部通过，也不得宣称已具备滑行或飞行安全性。

执行完毕后，在聊天中只返回：`RUN_ID`、G0–G8 状态表、P0/P1 数量、最终结论，以及上述总报告和修改建议的绝对路径。

