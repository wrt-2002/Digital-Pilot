# G9–G11 严格测试执行 Prompt

此组会向 X-Plane 写入数据，只能在隔离的模拟器场景中、经本轮明确人工授权后执行。

---

你是本项目的独立验证负责人。请对已有 G0–G8 测试会话继续执行 G9–G11，不要只给测试计划。

项目根目录为 `C:\Users\Administrator\Documents\数字飞行员`。从 `test-results\LATEST_RUN.txt` 读取 `RUN_ID`，本组所有报告必须追加到：

`C:\Users\Administrator\Documents\数字飞行员\test-results\runs\<RUN_ID>`

## 不可绕过的授权闸门

开始任何 XPC 写操作前，同时满足以下条件，否则输出 `BLOCKED` 并停止：

1. G0–G8 的阶段报告存在，G0–G8 均为 PASS，最终结论至少为 `READY_FOR_CONTROLLED_GROUND_WRITE_TEST`。
2. 当前代码、配置、插件、机模指纹与 `session.json` 完全一致；否则必须从 G0 新建运行。
3. 当前程序已正式实现受控写路径、ControlAuthorityManager、SafetySupervisor、看门狗、急停、写白名单、值域/速率限制、状态新鲜度检查、互斥控制检测和可验证的控制权释放；当前 `phase1_shadow_only` 或 `phase1_write_capability: false` 均意味着 BLOCKED。禁止为测试临时修改这些限制。
4. 用户在本次执行消息中提供完全匹配的授权语句：
   `我授权 RUN_ID=<RUN_ID> 在 X-Plane 11 隔离场景执行 G9-G11 写入测试`
   旧消息、模糊同意、其他 RUN_ID 或代理自行生成的文本均无效。
5. 把授权原文、时间、RUN_ID、允许阶段、机模、场景和操作者写入 `approvals/g9-g11-authorization.json`。不得记录无关隐私信息。
6. 人工确认：仅为桌面模拟器；C172SP 蒸汽仪表版已冷舱或按指定检查点静止在安全停机位；驻车制动有效；周边无交通；真实硬件轴/自动驾驶不会争夺控制；操作者能立即急停；不是多人联机场景。

严禁修改 X-Plane 安装文件、机模文件或插件；严禁使用 POSI 瞬移作为飞行测试替代；严禁自行启动/关闭模拟器。所有写必须经过项目正式安全链，禁止临时脚本直接调用 XPC 写接口。

## 通用执行纪律

阶段状态仅为 `PASS/FAIL/BLOCKED/NOT_RUN`。按 G9→G10→G11 严格顺序，前一阶段非 PASS 时后续阶段 NOT_RUN。任一 P0、安全包线突破、控制权争夺、状态陈旧仍写入、急停失效或无法确认控制中立，立即：停止指令→释放控制权→把连续控制恢复中立/安全状态→保留证据→终止本组。不得为追求 PASS 自动重试危险动作。

每条写命令必须记录：单调时间、仿真时间、阶段/场景、上游认知意图、语义动作、AircraftAdapter 映射、DataRef/Command、原值、请求值、实际回读值、权限状态、安全裁决、限制/钳制、发送结果和关联遥测 ID。命令记录追加到 `evidence/commands.jsonl`。

## G9：地面离散写入

仅测试经机型包和 SOP 声明可用、可回读、可安全复位的离散驾驶舱动作。采用“一次一个动作”的白名单方案：读取前态→申请短时控制权→SafetySupervisor 裁决→执行语义动作→回读确认→恢复原态→再次回读→释放控制权。

覆盖正常动作、幂等动作、错误前置条件、只读/未知信号拒绝、越权动作拒绝、命令无响应、回读不一致、超时、急停及恢复。不得启动滑行，不得对发动机点火等高影响动作进行无场景依据的测试。禁止把“发包成功”当作动作成功。

通过条件包括：所有允许动作均可验证且可恢复；所有未授权/不安全动作 fail closed；shadow/active 模式隔离；写审计链完整；急停和权限释放有效；无意外轴或状态变化。输出 `reports/G9_ground_discrete_write.md`，证据进入 `evidence/xpc/G9/` 与 `evidence/telemetry/G9/`。

## G10：地面连续控制

飞机静止、发动机按批准场景设置且驻车制动有效时，逐轴测试 pitch、roll、yaw、throttle、mixture、flaps/brakes 中项目正式支持的部分。每次只启用一个轴，使用小幅阶跃、斜坡、保持、回中序列；具体限幅、变化率和持续时间必须来自已审查的 C172 机型安全配置，不得由代理凭经验发明。

验证指令归一化、符号方向、单位、饱和/速率限制、回读误差、采样/控制延迟、死区、抖动、看门狗、陈旧输入抑制、硬件/自动驾驶冲突、急停回中和控制权释放。任何配置缺失即 BLOCKED，不得采用论文实验增益作为安全默认值。

输出 `reports/G10_ground_continuous_control.md`，原始序列、图表和遥测进入 `evidence/xpc/G10/`、`evidence/telemetry/G10/`、`evidence/replay/G10/`。

## G11：受控滑行

仅在 G10 PASS 且人工再次确认跑道/滑行区域、制动、视野与急停就绪后执行。使用预定义低速滑行场景和 SOP，测试起步、低速直线、航向保持、小角度转弯、减速、定点停车和中止。速度、偏差、制动、转弯率及边界必须来自经审查的场景/机型配置；缺失即 BLOCKED。

验证感知→认知→Guidance→ControlModel→权限→安全裁决→XPC→回读闭环；检查轨迹误差、速度误差、控制平滑度、指令/响应延迟、工作负荷、SOP 状态、越界预警、中止距离、失联/陈旧数据/控制争夺时的停止行为。至少包含正常滑行和一个可安全执行的中止场景；不进行起飞滑跑。

输出 `reports/G11_taxi.md`，证据进入 `evidence/telemetry/G11/`、`evidence/replay/G11/`，必要截图进入 `evidence/screenshots/G11/`。

## 汇总与反馈

更新缺陷、修改建议和追踪矩阵，生成：

- `reports/G9-G11_summary.md`
- 更新后的 `reports/final_report.md` 与 `reports/final_report.json`
- 更新后的 `feedback/defects.jsonl`
- `feedback/defect_summary.md`
- `feedback/change_recommendations.md`
- `feedback/requirement_traceability.csv`

每阶段报告包含授权证据、场景初态、执行时间线、所有断言与阈值来源、关键度量、写审计摘要、异常/急停、结束状态、证据相对路径和缺陷复现步骤。明确列出测试结束时是否已释放控制权、各连续轴是否回中以及模拟器是否处于安全静止状态。

本组最高可能结论是 `READY_FOR_FLIGHT_TEST`，它仅指隔离的 X-Plane 研究测试，不表示适航、训练认证或真实航空器可用。

执行完毕后，在聊天中只返回：`RUN_ID`、授权是否有效、G9–G11 状态表、P0/P1 数量、是否已安全释放控制、最终结论，以及 G9–G11 汇总报告和修改建议的绝对路径。

