# 严格测试反馈报告路径规范

项目根目录固定为：

`C:\Users\Administrator\Documents\数字飞行员`

每轮完整测试使用一个不可复用的 `RUN_ID`，格式为 `yyyyMMdd-HHmmss`。三组测试必须共享同一个 `RUN_ID`，不得把不同代码版本或不同 X-Plane 场景的结果混在一起。

## 运行根目录

```text
C:\Users\Administrator\Documents\数字飞行员\test-results\runs\<RUN_ID>\
```

首次执行 G0–G8 时创建：

```text
test-results/
├── LATEST_RUN.txt
└── runs/<RUN_ID>/
    ├── session.json
    ├── reports/
    │   ├── G0_environment.md
    │   ├── G1_static_quality.md
    │   ├── G2_unit_tests.md
    │   ├── G3_contract_tests.md
    │   ├── G4_mock_integration.md
    │   ├── G5_fault_injection.md
    │   ├── G6_cognitive_validation.md
    │   ├── G7_xpc_readonly.md
    │   ├── G8_shadow_e2e.md
    │   ├── G9_ground_discrete_write.md
    │   ├── G10_ground_continuous_control.md
    │   ├── G11_taxi.md
    │   ├── G12_takeoff_climb_cruise.md
    │   ├── G13_approach_goaround_landing.md
    │   ├── G14_full_mission.md
    │   ├── G0-G8_summary.md
    │   ├── G9-G11_summary.md
    │   ├── G12-G14_summary.md
    │   ├── final_report.md
    │   └── final_report.json
    ├── feedback/
    │   ├── defects.jsonl
    │   ├── defect_summary.md
    │   ├── change_recommendations.md
    │   └── requirement_traceability.csv
    ├── evidence/
    │   ├── commands.jsonl
    │   ├── environment/
    │   ├── static/
    │   ├── pytest/
    │   ├── coverage/
    │   ├── contracts/
    │   ├── fault-injection/
    │   ├── cognition/
    │   ├── xpc/
    │   ├── telemetry/
    │   ├── replay/
    │   └── screenshots/
    └── approvals/
        ├── g9-g11-authorization.json
        └── g12-g14-authorization.json
```

## 稳定入口

- 最近一次运行编号：`test-results\LATEST_RUN.txt`
- 人类可读总报告：`test-results\runs\<RUN_ID>\reports\final_report.md`
- 机器可读总报告：`test-results\runs\<RUN_ID>\reports\final_report.json`
- 缺陷明细：`test-results\runs\<RUN_ID>\feedback\defects.jsonl`
- 修改建议：`test-results\runs\<RUN_ID>\feedback\change_recommendations.md`
- 需求—测试—证据追踪：`test-results\runs\<RUN_ID>\feedback\requirement_traceability.csv`

## 会话一致性要求

`session.json` 至少记录：`run_id`、开始时间、项目绝对路径、Git commit（若可用）、工作树状态摘要、Python/依赖版本、XP11 路径与版本、XPC 插件哈希、机模标识和 ACF 路径、SOP/规则/控制模型/安全配置的版本及 SHA-256、测试模式、随机种子、场景/天气/载重，以及授权状态。

每组测试开始时都要验证当前代码和配置指纹与 `session.json` 一致。若已变化，不得继续写入旧目录；应输出 `BLOCKED` 并从 G0 新建一次完整运行。报告和证据只能追加或新建，不得静默覆盖先前结论。

