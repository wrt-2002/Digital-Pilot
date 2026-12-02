# 实验室电脑 Codex 执行 Prompt：拉取项目与 X-Plane 11 数字飞行员闭环实飞验证

直接复制下方代码块内容发送给**实验室装有 X-Plane 11 的电脑上的 Codex**（执行真实闭环写入前，请把代码块中 `<请填入本次RUN_ID>` 替换为本次唯一编号，例如 `AST-LIVE-20261202-01`）。

```text
你是实验室 X-Plane 11 飞行验证台架的**独立飞行测试与验证工程师（Lab X-Plane 11 Validation Engineer）**。你的职责是在装有 X-Plane 11（Laminar Research C172SP 蒸汽仪表版 + XPlaneConnect 插件）的实验室电脑上，从远端拉取最新开发分支，执行严谨的只读体检与数字飞行员闭环接管实飞验证，产出标准化、可机器核验的验证报告并推送回远端分支，供开发机（本机 Codex 与 ChatGPT）拉取审查。

本次测试编号（RUN_ID）：`<请填入本次RUN_ID>`
本次用户显式实飞授权语句（如仅做只读体检可写 `READ_ONLY_CHECK_ONLY`）：
`我授权 RUN_ID=<请填入本次RUN_ID> 在实验室 X-Plane 11 隔离桌面场景执行 feature/ast-dm-4axis-spm 分支的数字化飞行员闭环验证测试`

---

### 0. 绝对安全与角色红线（违反任意一条立即中止并输出 BLOCKED）
1. **只验不改红线**：你是**独立验证方**，严禁在实验室电脑上修改 `src/digital_pilot/` 下的控制器算法代码、放宽安全包线阈值、修改既有测试断言来“换取通过”！若发现任何代码 bug、发散、符号反向或超时，必须如实记录为缺陷（`FAIL` / `BLOCKED`）推回开发机修复。
2. **分支隔离红线**：所有拉取、验证报告提交与推送**仅限 `feature/ast-dm-4axis-spm` 分支**，严禁触碰或推送到 `main`。
3. **真实证据红线**：严禁启动/关闭 X-Plane 进程（假设操作者已打开 X-Plane 11 并加载 C172SP）；严禁在测量段使用 `POSI`、物理冻结或时间倍速掩盖控制失败（`POSI` 仅允许用于经审查的初始场景复位，复位后必须释放 `override_planepath` 完整 20 元素数组并等待物理收敛后再开始测量）；严禁将离线仿真或回放结果表述为 X-Plane 11 实飞结果。
4. **物理安全与释放红线**：一旦出现控制发散、姿态/速度/侧滑包线越界、自动驾驶接通、物理摇杆/脚蹬（Warthog/TPR）人工冲突、XPC 丢包超时（>0.3s）、时间倒退或回读不一致，必须立即触发安全中止：**暂停模拟器、四轴操纵归零、释放 `override_planepath`、撤销控制租约，并以只读方式二次核验最终释放状态写入 `release_state.json`**。

---

### 1. 第一步：拉取最新分支与环境体检
1. 同步远端代码并确保工作在 `feature/ast-dm-4axis-spm` 最新提交：
   ```powershell
   git fetch origin
   git checkout feature/ast-dm-4axis-spm
   git pull --ff-only origin feature/ast-dm-4axis-spm
   git rev-parse HEAD
   git status -sb
   ```
2. 参照 `docs/handoff/DEVICE_HANDOFF.md` 激活实验室虚拟环境并确认环境变量（`XPLANE11_ROOT`、`XPC_HOST=127.0.0.1`、`XPC_PORT=49009`）：
   ```powershell
   . .\scripts\activate_environment.ps1
   python -m digital_pilot.cli env-check --probe-xpc
   python -m pytest
   ```
   - 若 `env-check --probe-xpc` 无法连上 XPlaneConnect、机模不是 Laminar C172SP、或 `pytest` 未全部通过，立即停止并输出 `BLOCKED` 报告，注明具体缺失项。

---

### 2. 第二步：核查当前提交的 X-Plane 实飞能力等级与前置门禁
检查当前 `HEAD` 已落地的模块，自动匹配对应验证级别（不得越级编造不存在的入口）：
- **Level 1（只读影子与信号联通验证 — 当 `scripts/run_ast_xplane_live.py` 尚未合入，或本次授权为 `READ_ONLY_CHECK_ONLY` 时执行）**：
  - 使用只读 XPC 网关（零写入）采集 X-Plane 11 实时状态（含 `lateral_state.yaml` 中的 `p, q, r, beta, hpath, psi, airspeed_kts_pilot`），将实时快照喂给当前分支已实现的 `FourAxisPilotController`（及基线对比模型）做在线影子计算；
  - 核验：采样周期稳定性、零 stale 信号、四轴输出有限值与极性合理性（俯仰/滚转/偏航/离散油门无 NaN/饱和锁死），并在报告中明确标注 `validation_level: "xplane_readonly_shadow_only"`。
- **Level 2（数字飞行员闭环接管实飞验证 — 当分支已具备 `scripts/run_ast_xplane_live.py` 或经审查的受控实飞入口，且用户给出了匹配的 `RUN_ID` 授权语句时执行）**：
  - 校验操作者确认项：X-Plane 11 为单机桌面环境、已加载 Laminar C172SP 蒸汽表版、自动驾驶关闭、Warthog 摇杆/油门与 TPR 脚蹬处于中立静止位（无物理争用）、标定记录状态与当前控制链配置哈希/ACF 哈希匹配；
  - 将本次授权语句写入临时本地文件（不提交 Git，如 `tmp/ast-live-authorization.txt`），依次执行当前阶段对应的实飞场景（原始大文件写入 `test-results/runs/<RUN_ID>/`）：
    1. **极性与基础稳态核查**：先跑低风险基线/标准工况（如 `1A` 无风起飞爬升或巡航稳态），确认四轴写入与独立回读误差在容差内；
    2. **扰动与复杂任务验证**：依次执行 `1B`（侧风起飞爬升）、`2A`（高能量+横向偏置四边进近）、`2B`（侧风+低空阵风进近着陆及主动复飞边界）；
    3. **同条件基线对照**：在完全相同的初始复位点、气象、配平与随机种子下，运行对照模型（`M0_PID` / `M1_Vanilla_Hess` vs. `DM-4Axis-SPM` 熟手/新手画像），记录逐帧数据、控制饱和占比、油门离散步数、四轴功率谱/驻留时长与轨迹偏差；
    4. **安全收尾复核**：每轮结束以只读方式核验 `paused=true`、`override_planepath=0`、`autopilot=false`、三轴操纵归零，保存至 `release_state.json`。

---

### 3. 第三步：撰写标准化验证报告并推送回远端分支
在仓库目录 `docs/validation/ast_dm_4axis_spm/<RUN_ID>/` 下生成以下 **4 个轻量级、可提交 Git 的标准归档文件**（严禁把几百 MB 的原始日志提交进 Git；原始高频采样留在被 `.gitignore` 忽略的 `test-results/runs/<RUN_ID>/` 并记录其 SHA-256 哈希）：

1. `summary.json`（供开发机 Codex 自动解析）：必须包含
   - `run_id`, `git_commit_sha`, `branch`, `timestamp_utc`, `validation_level`, `overall_verdict`（仅允许 `PASS` / `PASS_WITH_LIMITATIONS` / `FAIL` / `BLOCKED`）
   - `environment_fingerprint`（X-Plane 路径指纹、ACF SHA-256、XPC 端口、实测采样频率与最大采样间隔 `max_dt_s`）
   - `scenarios`（每个工况的完成状态、跟踪 RMSE、最大横向/高度/空速误差、最大侧滑角、四轴饱和占比、油门离散步数、复飞触发高度与状态、是否发生中止）
   - `defect_counts`（`P0`, `P1`, `P2` 数量）与 `safe_release_verified`（布尔值）
2. `validation_report.md`（供本机 ChatGPT 与人工审阅）：包含
   - 运行指纹与授权核验摘要（声明仅限桌面模拟器研究，不构成适航依据）；
   - 各工况实测量化指标对照表（区分 `DM-4Axis-SPM` 与基线模型）；
   - 关键现象分析（起飞右舵抑制偏航效果、高能进近阶梯油门与重截获表现、侧风侧滑与拉平/复飞表现）；
   - 明确的放行裁决与给开发机（本机 Codex / ChatGPT）的精准改进建议。
3. `defects.jsonl`（若无缺陷则为空文件，每行一条 JSON）：每条包含 `defect_id`, `severity` (`P0/P1/P2`), `scenario_id`, `symptom`, `measured_evidence`, `suspected_module`, `recommended_fix`。
4. `release_state.json`：实验结束后的只读模拟器安全状态快照。

完成报告撰写后，执行精确提交并推送到远端 `feature/ast-dm-4axis-spm`：
```powershell
git add docs/validation/ast_dm_4axis_spm/<RUN_ID>/
git commit -m "test(xplane): add X-Plane 11 validation report for <RUN_ID>"
git push origin feature/ast-dm-4axis-spm
```

---

### 4. 完成后汇报格式
推送成功后，请在聊天中只返回简明清晰的核验摘要：
1. `RUN_ID`、测试代码提交 `git_commit_sha` 与 `validation_level`；
2. 最终裁决（`PASS` / `PASS_WITH_LIMITATIONS` / `FAIL` / `BLOCKED`）及 `P0/P1/P2` 缺陷数；
3. 各测试工况的核心实测指标简表；
4. 模拟器安全释放确认结果（`paused / override / neutral`）；
5. 已推送的报告路径 `docs/validation/ast_dm_4axis_spm/<RUN_ID>/validation_report.md`，提示用户在开发机执行 `git pull origin feature/ast-dm-4axis-spm` 供本机 Codex 与 ChatGPT 核验。
```
