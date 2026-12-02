# Codex 专用执行 Prompt：全四轴预瞄-间歇 Hess 操纵模型与战术调度预仿真开发

使用说明：
- **方式 A（推荐，全流程自动按阶段门禁推进）**：直接复制下方 **【主执行 Prompt（Phase 1–4 完整分阶段门禁版）】** 发送给 Codex。Codex 会严格按 Phase 1 $\to$ Phase 2 $\to$ Phase 3 $\to$ Phase 4 顺序先写测试、再写实现、过静态检查与全量回归，并在 `feature/ast-dm-4axis-spm` 分支上逐阶段原子提交。
- **方式 B（人工逐阶段审查推进）**：若希望每完成一个阶段先人工审阅代码再继续，可依次复制文末的 **【单阶段分段 Prompt】**。

---

## 【主执行 Prompt（直接复制以下代码块发给 Codex）】

```text
你是本仓库（Digital Pilot，Python 3.11）的高级飞行控制与人因建模研发工程师。请严格依据 `docs/ast_dm_4axis_spm/` 目录下的全套分阶段技术规格文档，在独立功能分支 `feature/ast-dm-4axis-spm` 上按 TDD（测试驱动开发）逐阶段完成代码实现、静态检查、回归测试、预仿真运行与分阶段 Git 原子提交。

### 0. 强制分支与环境门禁（开工第一步必须核验，违反即刻停止！）
1. 检查当前 Git 分支：必须处于 `feature/ast-dm-4axis-spm`。
   - 严禁切换回 `main` 写入代码，严禁执行 `git merge main` / 向 `main` 合并、变基或重置 `main`！`main` 分支必须 100% 保持在原始提交不动。
   - 工作区若存在与本任务无关的未跟踪文件（如 `docs/reports/AST_操纵模型选题与人在环实验方案_20261202.md`、`scripts/probe_turn_preview.py`），必须原样保留，严禁删除、覆盖或 `git add` 混入你的提交！只精确 `git add` 本次规格书指定的路径。
2. 先完整阅读以下 5 份权威规格文档，不得跳读或凭空猜测接口：
   - `docs/ast_dm_4axis_spm/00_master_architecture_spec.md`
   - `docs/ast_dm_4axis_spm/01_phase1_perceptual_gate_and_4axis_core.md`
   - `docs/ast_dm_4axis_spm/02_phase2_tactical_mode_and_attention_scheduler.md`
   - `docs/ast_dm_4axis_spm/03_phase3_stability_analysis_and_presim_ablation.md`
   - `docs/ast_dm_4axis_spm/04_phase4_hitl_longitudinal_protocol_spec.md`
3. 不可妥协的架构与安全红线：
   - 向后兼容红线：仓库原有的全部 303 项单元测试、原有 `CascadedPidControlModel`、`ClosedLoopMissionController`、`HessPilotCore.step()`、`HessControlModel` (1.3.0)、`HessMissionController`（默认 `residual_over_legacy`）以及 `HessRollControlModel` 的数值行为与配置哈希不得发生任何破坏性改变！
   - 零写入隔离红线：`src/digital_pilot/control/`、`src/digital_pilot/cognition/`、`src/digital_pilot/ast_presim.py` 及 `src/digital_pilot/hitl_protocol.py` 内严禁导入 `digital_pilot.simulator.xpc`、`socket` 或任何受控写入网关；新控制器默认 `calibration_status="candidate_offline_only"`，未提供显式实飞授权与已审批标定前保持 fail-closed。
   - 依赖与类型红线：保持 `pyproject.toml` 核心运行时依赖不变（仅用标准库、`numpy`、`pydantic`、`PyYAML`、`simpy`；绘图脚本中 `matplotlib` 作为可选按需导入，缺失时优雅降级不报错）。所有模型继承 `FrozenModel`（`extra="forbid"`），拒绝 `NaN`/`inf`/`bool` 混充数值，所有随机源必须使用显式种子的 `np.random.default_rng(seed)`。
   - 代码质量门禁：每个阶段结束时必须同时通过：
     - `python -m pytest`（全量测试 100% 通过）
     - `python -m mypy src/digital_pilot`（strict 模式 0 error）
     - `python -m ruff check src/digital_pilot tests`（0 error，行宽 <= 100）

---

### 1. 分阶段执行流水线（严格按顺序执行，前序未全绿严禁进入下一阶段）

#### Stage 0：核验规格文档基线
- 检查 `docs/ast_dm_4axis_spm/` 下的 5 份技术规格文档是否已在当前分支 `feature/ast-dm-4axis-spm` 提交；若存在未提交修改，仅 `git add docs/ast_dm_4axis_spm/` 并提交，若已提交干净则直接进入 Phase 1。

#### Phase 1：异步感知采样保持器与全四轴预瞄-间歇 Hess 核心
严格对照 `01_phase1_perceptual_gate_and_4axis_core.md`：
1. 先编写单元测试 `tests/test_phase1_four_axis_spm.py`（覆盖异步刷新与内部模型盲窗外推、起飞右舵前馈与空中侧滑/ARI协调偏航、带认知不应期的阶梯式脉冲油门与稳态力配平卸载、四轴控制器确定性重放及零 `xpc/socket` 导入 AST 静态断言）。
2. 实现：
   - `src/digital_pilot/control/perceptual_gate.py`
   - `src/digital_pilot/control/hess_yaw.py`
   - `src/digital_pilot/control/energy_inceptor.py`
   - `src/digital_pilot/control/four_axis_spm.py`（并在 `src/digital_pilot/control/__init__.py` 按需导出公共类，不改动既有导出行为）
3. 运行 `pytest`、`mypy src/digital_pilot`、`ruff check` 全部通过后，精确 `git add` 本阶段文件并提交：
   `feat(control): implement 4-axis preview-intermittent Hess core and perceptual gate`

#### Phase 2：战术控制模态与通道注意力调度器
严格对照 `02_phase2_tactical_mode_and_attention_scheduler.md`：
1. 先编写单元测试 `tests/test_phase2_tactical_scheduler.py`（覆盖高能偏置切入 `ENERGY_RECOVERY_INTERCEPT` 与防抖迟滞、不稳定进近 `PROACTIVE_GO_AROUND` 不可逆锁存、新手高紧迫度注意窄化 vs 熟手均衡分配、以及 `HessPilotCore.step()` 比特级向后兼容与 `step_modulated()` 等价性）。
2. 在不改变 `HessPilotCore.step()` 签名与行为的前提下新增 `step_modulated()`，实现 `src/digital_pilot/control/tactical_scheduler.py` 并与 `FourAxisPilotController` 闭环集成，补齐 `digital_pilot.behavior.point(...)` 因果事件埋点。
3. 运行全量 `pytest`、`mypy src/digital_pilot`、`ruff check` 全部通过后，精确 `git add` 本阶段文件并提交：
   `feat(control): add tactical energy-mode and channel-attention scheduler`

#### Phase 3：时频稳定性/PIO 边界分析与四大工况预仿真消融套件
严格对照 `03_phase3_stability_analysis_and_presim_ablation.md`：
1. 先编写测试 `tests/test_phase3_stability_and_presim.py`（验证死区描述函数 SIDF 单调性、扫描周期/延迟对相位裕度的单调影响、新手 vs 熟手 PIO 谐振峰差异、以及 `1A/1B/2A/2B` 四场景中 5 组消融模型的物理合理性与指标可区分性）。
2. 实现：
   - `src/digital_pilot/control/stability_analysis.py`
   - `configs/flight_tests/ast_benchmark/1a_calm_takeoff.yaml`
   - `configs/flight_tests/ast_benchmark/1b_crosswind_takeoff.yaml`
   - `configs/flight_tests/ast_benchmark/2a_high_energy_offset_approach.yaml`
   - `configs/flight_tests/ast_benchmark/2b_crosswind_gust_approach.yaml`
   - `src/digital_pilot/ast_presim.py`（含耦合六自由度 C172SP 离线预仿真被控对象，显式标记 `simulation_fidelity="offline_coupled_6dof_presim"`，以及 PSD、脉冲驻留时长、1D Wasserstein 距离、零穿越率指标计算器）
   - `scripts/analyze_ast_stability.py` 与 `scripts/run_ast_presim_ablation.py`（对新增脚本同样执行 `ruff check`！）
3. 实际运行一次 `scripts/analyze_ast_stability.py` 与 `scripts/run_ast_presim_ablation.py`（将产物输出到 `test-results/runs/ast-presim-baseline/`，因 `test-results/runs/` 被 `.gitignore` 忽略不会污染仓库，同时核验生成的 JSON/Markdown 指标数值合理、无 NaN、且体现出 M0–M4 的预期消融规律）。
4. 全量 `pytest`、`mypy`、`ruff` 通过后，精确 `git add` 源码、配置、脚本与测试并提交：
   `feat(presim): add frequency-domain PIO analysis and 4-scenario AST ablation suite`

#### Phase 4：多模态纵向 HITL 数据契约与无泄露参数辨识管线
严格对照 `04_phase4_hitl_longitudinal_protocol_spec.md`：
1. 先编写测试 `tests/test_phase4_hitl_protocol.py`（重点验证 `out_of_sample_test` 防数据泄露硬拦截、合成初学/受训试次参数恢复方向正确性、眼动 AOI 重访周期提取与心率/呼吸唤醒度秩相关计算鲁棒性）。
2. 实现 `src/digital_pilot/hitl_protocol.py` 与 `scripts/evaluate_hitl_similarity.py`。
3. 运行全量 `pytest`、`mypy src/digital_pilot`、`ruff check src/digital_pilot tests scripts/analyze_ast_stability.py scripts/run_ast_presim_ablation.py scripts/evaluate_hitl_similarity.py` 全部通过后，精确 `git add` 并提交：
   `feat(hitl): add longitudinal Warthog/TPR/gaze/physio protocol and leak-free identification`

---

### 2. 交付汇报格式要求
全部 4 个阶段执行完毕后，请运行 `git branch -vv`、`git log main..feature/ast-dm-4axis-spm --oneline` 与 `git status -sb` 做最终自检，并在回复中按以下结构汇报：
1. **分支隔离确认**：确认 `main` 零改动，列出 `feature/ast-dm-4axis-spm` 上的提交序列；
2. **质量门禁结果**：全量 `pytest` 通过总数（原 303 + 新增测试数）、`mypy` 与 `ruff` 状态；
3. **预仿真核心量化结果摘要**：列出 `analyze_ast_stability.py` 算出的熟手 vs 新手交越频率/相位裕度/谐振峰数值，以及 `run_ast_presim_ablation.py` 在 `1A, 1B, 2A, 2B` 上 M0–M4 五组消融实验的关键对比指标表；
4. **后续进入 X-Plane 11 在线联调与真人实验的精确 CLI 命令清单**。
```

---

## 【单阶段分段 Prompt（可选：如果你想让 Codex 每次只做一个阶段）】

如果你倾向于每完成一个阶段自己先 `git diff` 审查再继续，可每次只发对应一段：

- **第 1 次发送**：复制上方主 Prompt 的 `0. 强制分支与环境门禁` + `Stage 0` + `Phase 1`，并在末尾加一句：`本次只执行到 Phase 1 提交完成即停止汇报，不要提前写 Phase 2–4。`
- **第 2 次发送**：`继续在 feature/ast-dm-4axis-spm 分支上严格按 docs/ast_dm_4axis_spm/02_phase2_tactical_mode_and_attention_scheduler.md 执行 Phase 2（含测试、mypy、ruff 与原子提交），保持 main 零改动，完成后汇报。`
- **第 3 次发送**：`继续在 feature/ast-dm-4axis-spm 分支上严格按 docs/ast_dm_4axis_spm/03_phase3_stability_analysis_and_presim_ablation.md 执行 Phase 3，并运行 analyze_ast_stability.py 与 run_ast_presim_ablation.py 输出预仿真消融表，过全量测试后提交汇报。`
- **第 4 次发送**：`继续在 feature/ast-dm-4axis-spm 分支上严格按 docs/ast_dm_4axis_spm/04_phase4_hitl_longitudinal_protocol_spec.md 执行 Phase 4，完成最终全量回归与分支隔离核验并汇总汇报。`
