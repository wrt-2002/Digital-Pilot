# 数字飞行员阶段进展报告

**视觉感知优化与飞行行为记录**

2026 年 12 月 2 日 · C172SP 模拟座舱

## 一、本阶段完成的工作

本阶段完成了两项工作。**数字飞行员现在会根据视线方向估计读表时间，并在取得读数后再判断。** 项目人员可以核对它看了什么、依据什么作出判断，也可以追溯飞行目标所关联的操纵。视觉改进使仪表观察更接近人类读表和转移视线的时序，行为记录则为复核飞行过程提供了资料。[视觉验证结果](../../output/emma-full-mission-validation/vision_summary.json) · [行为记录样例](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/summary.json)

视觉部分已完成五边场景回放和 X‑Plane 地面读表试验。行为记录已接入影子运行、地面分阶段测试、五边任务以及滚转和航迹专项测试，并在完整五边回放中验证了记录的连续性和可追溯性。这里的**回放**是用预先构造的仪表或飞机状态数据重复运行测试。**影子运行**是观察和计算操纵意图的只读试验方式。[视觉回放说明](../../output/emma-full-mission-validation/vision_summary.json) · [行为记录使用说明](../../README.md#behavior-recordings)

## 二、视觉感知优化

### 2.1 数字飞行员怎样读表

过去使用统一的读表时间，难以表达转看仪表所增加的等待。本阶段引入 **EMMA 视觉模型**，在空速表、姿态仪、航向仪和机油压力表四个目标上，根据当前视线与目标的夹角估计读表过程。视线已对准目标时可以直接读取。视线偏离目标时，模型在准备转眼的同时从余光开始辨认，并在视线到达目标后利用此前获得的信息继续读表。读数可用之后，空速监测才据此判断。需要复查时，模型会等到更新的读数。[EMMA 原始研究](https://doi.org/10.1016/S1389-0417(00)00015-2) · [项目方法](../architecture/emma_visual_optimization_plan_20261124.md)

### 2.2 五边回放看到了什么

在从起飞前检查到落地滑跑的完整场景中，两组使用同一套构造的仪表数据。读表速度的对照采用同一观察时点和同一仪表，固定时间组每次等待 85 毫秒。另设空速偏差场景，用于比较两种读表方式对发现和复查的影响。[五边对照统计](../../output/emma-full-mission-validation/vision_summary.json) · [空速偏差记录](../../output/emma-full-mission-validation/airspeed_episodes.csv)

| 指标 | 固定时间对照 | 引入 EMMA 后 |
| --- | ---: | ---: |
| 取得有效读数的配对观察 | 156/156 | 156/156 |
| 全程读表时间中位数 | 85 毫秒 | 220 毫秒 |
| 持续 2.8 秒的空速偏差，经复查确认 | 2/2 | 2/2 |
| 持续 0.2 秒的空速偏差，在偏差消失前发现 | 1/2 | 0/2 |

这组回放多数观察需要转看另一块表，读表等待在整体上有所增加。爬升段可以看到这种变化怎样影响一次具体任务。目标空速为 **70 节**，仪表显示 **84 节**。从航向仪转看空速表，首次读数约需 **233 毫秒**。随后视线仍停在空速表上，再次读表约需 **14 毫秒**。固定时间组两次均用 **85 毫秒**。从首次发现偏差到完成复查，EMMA 组约 **81 毫秒**，固定时间组约 **135 毫秒**。把首次发现前的过程也计入，从偏差出现到最终确认分别约为 **664 毫秒**和 **570 毫秒**。每类偏差在这组回放中各出现两次，结果用于说明读表时机怎样影响发现与复查。[爬升段事件记录](../../output/emma-full-mission-validation/vision_events.jsonl) · [偏差统计](../../output/emma-full-mission-validation/airspeed_episodes.csv)

### 2.3 公开研究怎样支持这项改进

| 已发表的实测结果 | 与本项目的对应 |
| --- | --- |
| 9 名受试者的个人平均转眼幅度约为 9°，平均眼球移动时间为 **31–68 毫秒**。[Gibaldi 与 Sabatini，表 5](https://link.springer.com/article/10.3758/s13428-020-01388-2#Tab5) | 上述爬升例子中，模型估计转眼 **9.54°** 时，眼球实际移动约 **39 毫秒**，与实验处在同一量级。这里比较的是眼睛开始移动到到达目标的时间。 |
| 20 名航空公司飞行员完成模拟手动进近。按表现分组后，在仪表和风挡区域的平均注视停留时间分别为 **167、186、274 毫秒**。[Lefrançois 等，图 7](https://www.mdpi.com/2313-576X/7/4/70) | 实测表明，不同进近表现的飞行员呈现不同的注视停留时间。本项目让读表时间随观察情境变化。研究测的是视线在目标区域内停留多久，本项目对照测的是从开始观察到取得读数多久。 |
| 36 名持照飞行员在 C172 模拟器中完成仪表进近。在最终进近开始前，成功组最常见的三步扫描顺序是看姿态仪、看高度与垂直速度区、再回看姿态仪，占该组扫描模式出现次数的 **4.29%**。[Fu 等，图 5](https://www.mdpi.com/1995-8692/19/5/109) | 公开数据表明，飞行员会在仪表之间切换和回看。保留上一次注视位置，使数字飞行员能在连续读表过程中体现这种行为。 |

## 三、行为记录现在覆盖什么

每次测试生成一份运行档案。四张时间表面向任务、认知、离散操纵和连续操纵，原始记录保留了各项行为的先后关系。每张表中有实际起止边界的行为保留开始、结束和可计算的持续时间。像发布一条判断这样的瞬时事件记录发生时刻。以下为当前已接入的记录内容，各入口按该次试验实际运行的环节生成相应记录。[行为记录使用说明](../../README.md#behavior-recordings) · [五边原始事件](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/events.jsonl)

| 记录内容 | 可以核查的问题 | 具体记录项 |
| --- | --- | --- |
| **任务与阶段** | 飞行进行到哪一步？该步骤何时开始、结束？ | 整次运行、各次进入飞行阶段和已有明确边界的子任务，均可查到完成、中断或失败等结果。起飞前检查、发动机启动、滑跑、爬升、进近、接地和关车可分别查看。同一阶段再进入时单独记录。 |
| **观察与读数** | 当时看了哪块表？用了哪个时点的数值？ | 已接入的仪表观察目标、开始观察与取得读数的时间、数值和采样时点。可追查读数何时被判断使用，以及样本过期、观察取消等未取得有效读数的情况。 |
| **认知状态与所用依据** | 当时关注哪些数据？采用了什么规则？ | 已记录的规则候选和实际选中规则、规则执行时段、检查单或任务目标变化、内部保存的观察结果。五边任务同时保留判断用到的状态量，如空速、高度、姿态或航向，以及对应阶段规则。 |
| **判断与飞行目标** | 是否发现异常？决定接下来做什么？ | 可查看空速偏差是否被发现、复查后是否持续。也可查看阶段判断形成的目标空速、航向、高度、俯仰或横滚，以及已有的安全中止决定和原因。 |
| **离散操纵与程序检查** | 是否发出了某个指令？系统后来读回什么状态？ | 如襟翼、驻车刹车、灯光、点火、启动机开关。记录目标值、尝试次数、开始和结束、发送时点，以及有按住操作时的接通与释放。也记录只核查状态的检查，以及可获得的回读和失败结果。 |
| **连续操纵与飞机状态** | 每个控制周期怎么操纵？飞机当时处于什么状态？ | 记录俯仰、横滚、方向舵、油门，以及可用的左右刹车指令。保留相关飞行目标、系统已有的操纵回读和飞机状态，例如实际空速、高度与姿态。可据此重放操纵随时间的变化。 |
| **行为来源与执行结果** | 这是准备做的动作，还是已经发出的指令？ | 区分只计算的影子操纵、测试或实际发送路径、试验设置和安全收尾。发出指令与读回相应状态分别记录。缺少相应观测的字段留空，便于识别资料覆盖范围。 |

[任务时间表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/tasks.csv) · [认知记录表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/cognition.csv) · [离散操纵表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/discrete_actions.csv) · [连续操纵表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/continuous_controls.csv)

复核时有两类数据用途。要知道飞机当时的空速、高度和姿态，可以查连续操纵表中的飞机状态。要知道某次判断实际依据哪一个数值，则查认知表中与该判断关联的观测及采样时点。[认知记录表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/cognition.csv) · [连续操纵表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/continuous_controls.csv)

## 四、怎样沿着记录复核一次飞行

以下两例来自同一份完整五边行为记录回放，可以分别追溯**从读表到复查**和**从飞行目标到操纵回读**。[五边行为记录摘要](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/summary.json)

### 4.1 巡航段 · 哪个读数支持了哪次判断

测试中，巡航目标空速为 **105 节**，监测读到 **125 节**。第一次发现偏差使用样本 **213**。复查使用随后取得的样本 **214**，再次读到 125 节，确认偏差持续。两次读表数值相同，采样编号不同，由此可核实第二次判断基于一次新的观察。完整五边测试中的这条视觉监测链用于记录观察和判断。下述进近操纵通过飞行任务的引导决定追溯。[巡航空速观察与判读](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/cognition.csv)

### 4.2 进近段 · 飞行目标怎样落实到操纵

进近决策记录显示，数字飞行员采用的目标空速为 **65 节**，目标航向约 **74°**，目标高度为 **1,800 英尺**。同一条决定关联了离散操纵和连续操纵。离散表记录了进近襟翼指令，目标和回读均为 **0.333**，这是模拟器中的襟翼行程比例。连续表记录了随后一个控制周期的俯仰、横滚、方向舵和油门指令，其中油门指令比例为 **0.45**，回读同为 **0.45**。因此可以从制定飞行目标一路核查到指令和回读，并区分目标值、模拟器状态和操纵输出。[进近决策](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/cognition.csv) · [襟翼动作](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/discrete_actions.csv) · [连续操纵](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/continuous_controls.csv)

## 五、验证结果与当前适用范围

| 验证工作 | 结果与当前范围 |
| --- | --- |
| **视觉时序的地面模拟器试验** | 在 X‑Plane 的 C172SP 座舱检查机油压力时，模型正视压力表约 **14 毫秒**取得读数，从空速表转看约需 **246 毫秒**。两种条件均取得约 **55.14 psi**，后续检查使用了对应读数。这两个时间是模型计算的读表时间。连续 X‑Plane 五边飞行中的观察时序仍待复核。 |
| **行为记录的五边覆盖** | 完整五边回放保留 **1,653 条原始事件**，生成 **21 条任务记录、510 条认知记录、68 条离散动作及核查记录、85 条连续操纵记录**。本次采集无丢失事件，取得读数、样本过期和取消等观察结果均可查看。这里的计数是该次回放的档案规模。 |
| **记录程序对飞行运行的影响** | 关闭记录、正常记录和模拟写盘故障三种回放的任务结果、控制输出与模拟器接口调用序列一致。在一项设定为 **20 Hz** 的配对回放测量中，每个控制周期用于记录操作的时间有 95% 不超过约 **0.38 毫秒**。完整周期处理时间的第 95 百分位由 **3.80 毫秒**增至 **4.77 毫秒**，两组均未超过 **50 毫秒**周期预算。 |
| **异常情况与后续验证** | 记录由后台保存，复用原有数据采集和回读。当写盘出错或待写记录过多时，档案标为不完整，已保存事件仍可用来复核。有相应的故障测试覆盖。12 月 2 日复跑全量软件测试，**303 项通过**。行为记录在连续在线飞行中的联调仍待完成。 |

[正视压力表记录](../../output/emma-shadow-validation/live-emma-foveal/8631cfe2-15f0-43df-ba95-e5cbc3b1fc38/telemetry.jsonl) · [转看压力表记录](../../output/emma-shadow-validation/live-emma-eccentric/1726cc1f-ac74-4776-833b-a84824b7e4aa/telemetry.jsonl) · [正常采集摘要](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/summary.json) · [写盘故障样例](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/failed_disk/behavior/fd1cf5779f274b8c9ff3dc71981e51f4/summary.json) · [五边配对测试](../../tests/test_full_mission.py#L1499) · [记录故障测试](../../tests/test_behavior.py)

## 附录 · 如何理解时间和复核原始资料

- **视觉时间。** 是从开始观察到取得可用读数的模型时间。上文爬升案例约 **233 毫秒**，其中转眼准备共约 185 毫秒、眼球移动约 39 毫秒，视线到达后完成剩余辨认约 9 毫秒。固定时间对照与 EMMA 回放采用同一组按每秒 10 次更新的仪表数据，用于比较从开始读表到取得数值的时长。[参数与计算方法](../architecture/emma_visual_optimization_plan_20261124.md) · [视觉回放统计](../../output/emma-full-mission-validation/vision_summary.json)
- **行为时间。** 档案分别保留程序处理事件的时间、模拟器已采到的时间和视觉模型使用的逻辑时间。复核时可结合这些时间和事件顺序。暂停、回退或采样时间缺失会留下标记，跨不连续时段的持续时间留空。指令发送时点和随后取到回读的时点也可以分别查询。[时间记录说明](../../README.md#behavior-recordings) · [原始事件](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/events.jsonl)
- **如何用四张表交叉复核。** 认知表中的飞行决定编号 **1436**，可关联到离散表中的进近襟翼动作 **1460**，以及连续表中的控制记录 **1468**。巡航空速案例可按第 **21、22** 次观察找到首次判断和复查。每次采集保留运行信息、记录格式版本与完整性摘要，原始事件可以离线重新导出四张表。后续接入新模块时，可沿用同一记录格式增加可观测的动作和判断。[认知表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/cognition.csv) · [离散表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/discrete_actions.csv) · [连续表](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/continuous_controls.csv) · [运行信息](../../output/behavior-validation/replay/test_full_mission_behavior_cap0/on/behavior/a67503f64c8840448b657562955655da/manifest.json) · [导出说明](../../README.md#behavior-recordings)
