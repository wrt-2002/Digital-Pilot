# Phase 2 X-Plane 11 接管实测

验证代码 `c48a9a2664fa020dd1322354cfa35eed00c3cf09`。Laminar C172SP 蒸汽表机模，CYKF 26，自动驾驶关闭。
三个工况分别使用 `--execute-approach <CASE> --auto-reset`。运行前独立读取 X-Plane 原生手动天气预设。
实测从末段进近检查点开始，场景复位和预置油门与闭环帧分别计数。本轮仅用于桌面模拟器研究。

总体裁决 **FAIL**，P0/P1/P2 分别为 0/3/0。

| 工况 | RUN_ID | 裁决 | 四轴写入 / 独立回读 | 末态 AGL | 安全释放 |
| --- | --- | --- | ---: | ---: | --- |
| 2A 高能量偏置进近 | `AST-LIVE-20261204-041956` | FAIL | 125 / 125 | 889.9 ft | 通过 |
| 2B_LANDING 侧风阵风着陆 | `AST-LIVE-20261204-042150` | FAIL | 1570 / 1570 | 0.2 ft | 通过 |
| 2B 侧风阵风主动复飞 | `AST-LIVE-20261204-042525` | FAIL | 1418 / 1418 | 99.6 ft | 通过 |

## 2A 高能量偏置进近

原生预设为 3 kt、真方位 245.02°，阵风增量 0 kt。
闭环 123 帧，采样 9.99 Hz，最大采样间隔 126.0 ms。离散油门步数 5。
飞机位置实测风速 2.88–2.88 kt。
横向、下滑道和空速 RMSE 分别为 104.51 m、150.90 ft 和 4.45 kt。最大绝对侧滑 2.29°。
末态 IAS 57.93 kt、垂直速度 -608.0 ft/min、横偏 -70.43 m。
战术模态帧数 ENERGY_RECOVERY_INTERCEPT 123。
中止原因 `RuntimeError: state outside approved envelope: vertical_speed.fpm`。
重截获期间，横偏从 -120.06 m 收敛到 -70.93 m。首次离散油门指令变化 -0.10，最后一帧油门为 0.00，IAS 已降至 57.97 kt。

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-041956/flight.jsonl` · `1d0ea78d7f4b0fd01f04ba86ed7902a26239cbfb236efc781d6ce949e8a0ae30`
- `test-results/runs/AST-LIVE-20261204-041956/release_state.json` · `ac5cf2e9b93e76e0b4626137feeafe8351128f4c469d33adf1881024d87443a4`
- `test-results/runs/AST-LIVE-20261204-041956/report.json` · `2f1dfd686a56bed7663a7f64bc17cb84c95982ecd1d3fcf621626c6a92c3dded`
- `test-results/runs/AST-LIVE-20261204-041956/session.json` · `a44eacd5bb9b1d9408a3d65a1c23939a93a579429e9d90101f47a63f93a9c168`

## 2B_LANDING 侧风阵风着陆

原生预设为 11 kt、真方位 155.17°，阵风增量 2 kt。
闭环 1568 帧，采样 10.00 Hz，最大采样间隔 129.9 ms。离散油门步数 15。
飞机位置实测风速 5.90–12.57 kt。
横向、下滑道和空速 RMSE 分别为 8.33 m、25.85 ft 和 3.02 kt。最大绝对侧滑 3.59°。
末态 IAS 55.72 kt、垂直速度 -419.0 ft/min、横偏 -3.37 m。
战术模态帧数 APPROACH_PATH_TRACK 1524, FLARE_DECRAB_PREVIEW 44。
中止原因 `RuntimeError: Touchdown sink exceeded the criterion: 419.0 ft/min`。
接地点在跑道入口后 382.6 m，横偏 -3.37 m。
拉平总俯仰目标 4.81–7.50°，内部拉平二次叠加最大 0.00°。

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-042150/flight.jsonl` · `8b4231a8a599ea74c277e91f92292a7aa536506d73365e7b1873ee48f84a37f4`
- `test-results/runs/AST-LIVE-20261204-042150/release_state.json` · `745c63a20bd919ca325680c40a88ac18cdf0eaf1c5a2b29168d65d36e5959b0b`
- `test-results/runs/AST-LIVE-20261204-042150/report.json` · `548f87d5d937b5fe44cbe7f03516b1974663c1165e1953fa965e21e09c090a9d`
- `test-results/runs/AST-LIVE-20261204-042150/session.json` · `91de2db92e55b13ae6ac01e6bf8b24db050545200ce1f1eb299d8dc688e53733`

## 2B 侧风阵风主动复飞

原生预设为 11 kt、真方位 155.21°，阵风增量 6 kt。
闭环 1416 帧，采样 10.00 Hz，最大采样间隔 130.4 ms。离散油门步数 14。
飞机位置实测风速 10.77–16.15 kt。
横向、下滑道和空速 RMSE 分别为 9.65 m、24.71 ft 和 2.69 kt。最大绝对侧滑 3.35°。
末态 IAS 61.28 kt、垂直速度 -359.4 ft/min、横偏 3.13 m。
战术模态帧数 APPROACH_PATH_TRACK 1416。
中止原因 `RuntimeError: The gust-boundary approach never triggered a measured go-around`。
350 ft AGL 以下记录 413 个进近帧，最大绝对横偏 4.81 m、空速误差 3.71 kt、坡度 1.85°，最低垂直速度 -388.6 ft/min。

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-042525/flight.jsonl` · `442e2edf0ff75508cceebfd30939fbf2d05de013b16a082860479b31578531dd`
- `test-results/runs/AST-LIVE-20261204-042525/release_state.json` · `673c2e96c8b72ac8d4aa39c6cbcee128c1439bc890834274d57550b5f5daeeba`
- `test-results/runs/AST-LIVE-20261204-042525/report.json` · `5b2a115347e670396309447a6cd1e9bed68a812aaa0660ae1c876d2523d78cf9`
- `test-results/runs/AST-LIVE-20261204-042525/session.json` · `be5a5af1adfe57e74d3dff4ce096c0dc4ee82cb0985865abd4c262038a7e4302`

## 开发门禁

Phase 2 专项 21 项、全量 379 项测试通过，mypy strict 和指定 Ruff 检查均零错误。Hess 三轴各 500 个输入向量分别与 b43f921 逐位一致。

## 撤收

每轮释放记录含两次独立回读。原始高频记录留在本机 `test-results/runs/`；此处提交的是指标、证据哈希和安全末态。
