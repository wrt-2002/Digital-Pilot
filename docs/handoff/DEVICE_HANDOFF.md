# 数字飞行员项目跨设备移交说明

## 1. 交付范围与结论边界

本项目是 Python 3.11 的 QN-ACTR 启发式数字飞行员研究原型，面向 X-Plane 11、
XPlaneConnect 和 Laminar Research C172SP 蒸汽表版。核心包用于继续开发、离线
测试和连接合法安装的 X-Plane；证据包用于保存历史报告、QA 输出、参考源码与
内部研究资料。交付包不包含 X-Plane、机模、ACF 或插件二进制。

移交不代表 G12–G14 正式通过，不代表模型已具备真实飞行、人因有效性或适航
安全认证。目标机第一次产生写入前必须创建新 RUN_ID、重新采集 X-Plane、插件、
ACF 与配置指纹，并从相应严格门禁重新开始。

## 2. 架构和数据流

主要目录：

- `src/digital_pilot/`：认知、感知、记忆、运动、控制、安全、XPC、审计与任务执行。
- `configs/`：schema 1.0 飞机包、SOP、产生式、控制器、安全包络和任务配置。
- `scripts/`：G0–G14 严格入口、场景工具、环境部署与验证工具。
- `tests/`：离线单元、集成、协议、权限和回归测试。
- `docs/`：架构、测试提示、进度与本移交说明。
- `test-results/`：运行证据；核心包仅含精选报告，完整内容位于证据包。

运行数据流为：XPC/fixture 状态 → 强类型飞机适配器 → 连续性与新鲜度检查 →
感知/注意 → 工作记忆与产生式 → 运动/闭环控制意图 → 安全裁决 → 权限许可 →
类型化 XPC 网关 → 独立读回 → JSONL 审计。影子运行只组合
`ReadOnlyXpcGateway`，无法取得受控写网关。

## 3. Windows 目标机从零部署

前提：Windows 10/11 x64、Python 3.11 x64、合法的 X-Plane 11、Laminar C172SP
蒸汽表版以及 XPlaneConnect。把核心 ZIP 解压到普通可写目录，不要放入 X-Plane
安装目录。

```powershell
Copy-Item .env.example .env.local
# 编辑 .env.local 中的项目和 X-Plane 路径
.\scripts\bootstrap_windows.ps1
. .\scripts\activate_environment.ps1
.\scripts\verify_installation.ps1 -FullQuality
```

安装完全从 `wheelhouse/` 和带 SHA-256 的
`requirements-lock-win-py311.txt` 完成，不复制旧设备 `.venv`。若仅检查离线开发
环境，不配置 X-Plane 也可运行；`-ProbeXpc` 只发送 GETD 读取握手，不发送写包。

## 4. 环境变量与优先级

配置优先级为 CLI 参数、环境变量、可移植默认值。PowerShell 脚本读取被 Git
忽略的 `.env.local`，运行时不依赖 dotenv。

| 变量 | 含义与默认值 |
| --- | --- |
| `DIGITAL_PILOT_ROOT` | 仓库根目录；默认从安装模块推导 |
| `DIGITAL_PILOT_OUTPUT_ROOT` | 运行输出；默认 `<root>/output/runs` |
| `XPLANE11_ROOT` | X-Plane 11 根目录；默认 `<root>/external/X-Plane 11` |
| `XPC_HOST` / `XPC_PORT` | XPC UDP 端点；默认 `127.0.0.1:49009` |
| `C172SP_ACF_PATH` | C172 ACF；默认从 `XPLANE11_ROOT` 推导 |
| `XPC_PLUGIN_PATH` | `win.xpl`；默认从 `XPLANE11_ROOT` 推导 |
| `XPLANE_NAVDATA_PATH` | `apt.dat`；默认从 `XPLANE11_ROOT` 推导 |
| `DIGITAL_PILOT_REFERENCE_ROOT` | 参考资料根目录；默认 `<root>/references` |

## 5. CLI、协议和配置接口

通用 CLI：

```powershell
python -m digital_pilot.cli env-check [--probe-xpc]
python -m digital_pilot.cli run-shadow --source fixture|xpc --pilot-profile ID `
  --pilot-profile-version VERSION --seed N --duration-s N --sample-hz N
python scripts/run_g0_g8_strict.py
python scripts/run_g9_g11_strict.py --help
python scripts/run_g12_g14_strict.py --help
```

场景工具为 `setup_full_mission_scene.py`、`setup_landing_debug_scene.py` 和
`release_planepath_override.py`。它们属于写入路径，不可用于只读环境核验。
`override_planepath` 必须写完整 20 元素数组；公共辅助函数禁止标量清除。

XPC 使用 UDP，默认 `127.0.0.1:49009`。只读路径实现 GETD，并接受严格验证的
`RESP\0`/`DREF\0`/`GETD\0` 响应。受控地面路径支持 DREF、CTRL、COMM/BCOM/ECOM；
受控飞行路径另有经许可的 POSI 场景设置。不得向上层暴露通用原始 UDP 写函数。

配置均通过 Pydantic/加载器验证。飞机包、SOP、产生式、控制器和安全配置使用
`schema_version: "1.0"`，未知字段、重复 ID、无效单位、索引、权限或引用均拒绝。
运行清单记录规范化配置哈希。JSONL 事件至少带运行、因果、意图/裁决、模拟器时间、
权限、写入、读回、恢复和释放信息；证据不可用时 fail-closed。

## 6. 安全边界

影子状态机为观察/影子/撤销/故障/急停；地面与飞行写入各自拥有独立 composition
root。写入必须同时满足当前 RUN_ID 授权、场景基线、短期租约、一次性 permit、状态
新鲜、身份一致、安全包络和证据存储可用。UDP 发送不等于成功，必须独立读回。

急停或故障会中和控制、尝试恢复离散原值、撤销租约并拒绝后续动作。人工操纵冲突、
自动驾驶冲突、NaN/Inf、stale、时间倒退、飞机身份变化或恢复失败均进入安全处置。
禁止 POSI 用于正常飞行控制；其唯一用途是经授权的隔离场景准备。

## 7. 开发、调试与扩展

修改流程：先添加最小回归测试，再修改实现；运行 Ruff、mypy、pytest 和覆盖率；
涉及 UDP 的修改先用假端点/内存模拟器验证。代码或配置变化后原实机 RUN_ID 失效。
不要删除失败断言、降低门槛或把环境 BLOCKED 记录为 PASS。

新增机型时复制飞机包结构，定义身份、DataRef、单位、形状、索引、范围和明确权限，
再实现适配器契约与错误 fixture。新增任务时提供版本化场景、路线、阶段转换、动作、
控制包络、恢复策略和来源键。任何新写项都必须进入白名单并补充许可、读回、恢复、
急停与审计测试。

失败恢复应保留 RUN_ID 和失败种子，分类产品、测试、外部环境或非确定性问题；回放
失败输入，局部测试通过后再跑全部离线门禁。X-Plane 重载、插件/ACF 变化或场景恢复
不完整时必须重新采集基线。

## 8. 移交时测试基线

- G0–G8：已通过；阶段状态索引记录最新正式通过运行。
- G9–G11：`20260825-192526` 全部 PASS，P0/P1 为 0。
- G12–G14 离线门禁：`20260829-185640` PASS，仅表示可进入分阶段 G12 实测。
- 着陆快速调试：`20260829-201835` PASS，但不是正式 G13 门禁。
- 完整航程：`20260829-204925` 到返场/下降后 ABORTED；证据包含 stale snapshot 和
  暂停清理读回失败，操作者报告曾误触自动驾驶。不得宣称 G14 已通过。

权威索引为 `test-results/status-index.json`；`LATEST_RUN.txt` 仅表示按时间最新运行，
不等于最新通过或最新正式门禁。

## 9. 包与完整性验证

根目录 `handoff-manifest.json` 记录构建环境、接口、外部组件指纹和两个包的文件清单；
`SHA256SUMS.txt` 记录 ZIP 哈希。解压后可用 PowerShell `Get-FileHash -Algorithm SHA256`
比对。证据包内 PDF 只限用户两台设备之间的内部移交，不得对外再分发。
