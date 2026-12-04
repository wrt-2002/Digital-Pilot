# Phase 2 进近缺陷修复后 X-Plane 11 接管复测

最终复测代码 `e7677d54a51e68a1a55a279810af48c3ce9c5a71`。Laminar C172SP 蒸汽表机模，CYKF 26，自动驾驶关闭。
三个工况分别使用 `--execute-approach <CASE> --auto-reset`。运行前独立读取 X-Plane 原生手动天气预设。
实测从末段进近检查点开始，场景复位和预置油门与闭环帧分别计数。本轮仅用于桌面模拟器研究。

总体裁决 **PASS**，P0/P1/P2 分别为 0/0/0。

| 工况 | RUN_ID | 裁决 | 四轴写入 / 独立回读 | 末态 AGL | 安全释放 |
| --- | --- | --- | ---: | ---: | --- |
| 2A 高能量偏置进近 | `AST-LIVE-20261204-044454` | PASS | 1047 / 1047 | 249.8 ft | 通过 |
| 2B_LANDING 侧风阵风着陆 | `AST-LIVE-20261204-050032` | PASS | 1606 / 1606 | 0.3 ft | 通过 |
| 2B 顺侧风阵风主动复飞 | `AST-LIVE-20261204-045223` | PASS | 1054 / 1054 | 467.1 ft | 通过 |

最终裁决使用每个工况的最后一次复测，早先中止的独立原始证据一并保留。

## 2A 高能量偏置进近 · AST-LIVE-20261204-044454

验证代码 `b5e4098306a3162a7392ec6904af0e5ce345a319`。最终复测。
原生预设为 3 kt、真方位 245.21°，阵风增量 0 kt。
闭环 1045 帧，采样 10.00 Hz，最大采样间隔 128.4 ms。离散油门步数 31。
飞机位置实测风速 2.89–4.27 kt。
横向、下滑道和空速 RMSE 分别为 38.30 m、81.96 ft 和 5.38 kt。最大绝对侧滑 3.39°。
末态 IAS 66.83 kt、垂直速度 -236.3 ft/min、横偏 3.55 m。
战术模态帧数 ENERGY_RECOVERY_INTERCEPT 293, APPROACH_PATH_TRACK 752。
闭环垂直速度范围 -774.2–623.7 ft/min，沿跑道来风分量范围 2.89–4.27 kt（负值为顺风）。
重截获期间，横偏从 -119.54 m 收敛到 3.57 m。首次离散油门指令变化 -0.10，最后一帧油门为 0.44，末帧 IAS 66.85 kt。能量重截获段最小油门 0.20，IAS 低于 62 kt 时负向脉冲数为 0。

达到的终点条件

- `stable_reacquisition_agl_ft` = 249.82807830149926
- `stable_duration_s` = 18.30029296875
- `ias_kt` = 66.8304672241211
- `cross_track_m` = 3.5493818235497088
- `altitude_error_ft` = -25.92224575273781
- `max_abs_cross_track_m` = 119.87996861482907
- `max_abs_sideslip_deg` = 3.3945424556732178
- `throttle_discrete_steps` = 31

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-044454/flight.jsonl` · `5feee385dcf2eee8c2c9ce97c0103872f1f6d2fe115423bb54c3dad044db4000`
- `test-results/runs/AST-LIVE-20261204-044454/release_state.json` · `f682df811ab2b464028d1fdbe945ec67ecb4fbc56fa7850c0b3b80b7a39297e3`
- `test-results/runs/AST-LIVE-20261204-044454/report.json` · `3a3bc04fe8111a3bdde3aba1602876d87117d1f114a5253eb947ad0760e03ae7`
- `test-results/runs/AST-LIVE-20261204-044454/session.json` · `1e9405fad355ac4bf4abf79b085f7cb7d2e2a82a7a0b0c683848ea8814ad8a07`

## 2B_LANDING 侧风阵风着陆 · AST-LIVE-20261204-050032

验证代码 `e7677d54a51e68a1a55a279810af48c3ce9c5a71`。最终复测。
原生预设为 11 kt、真方位 155.21°，阵风增量 2 kt。
闭环 1604 帧，采样 10.00 Hz，最大采样间隔 128.9 ms。离散油门步数 12。
飞机位置实测风速 6.00–12.49 kt。
横向、下滑道和空速 RMSE 分别为 7.60 m、31.09 ft 和 3.13 kt。最大绝对侧滑 3.84°。
末态 IAS 51.36 kt、垂直速度 -382.2 ft/min、横偏 -0.67 m。
战术模态帧数 APPROACH_PATH_TRACK 1539, FLARE_DECRAB_PREVIEW 65。
闭环垂直速度范围 -391.9–-26.0 ft/min，沿跑道来风分量范围 0.10–0.22 kt（负值为顺风）。
接地点在跑道入口后 478.3 m，横偏 -0.67 m。
拉平在 27.58 ft AGL 开始，总俯仰目标 4.33–9.50°，内部拉平二次叠加最大 0.00°。俯仰速率前馈最小值 0.000。

达到的终点条件

- `touchdown_along_m` = 478.298609186982
- `touchdown_cross_track_m` = -0.6736009023518363
- `touchdown_sink_fpm` = 382.204833984375
- `throttle_discrete_steps` = 12

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-050032/flight.jsonl` · `37e7432545bc30676ad99c11a2ff41c1d4acf4952648ef85cdb3f340316fc186`
- `test-results/runs/AST-LIVE-20261204-050032/release_state.json` · `ef9c907de8cf6e810f7116b284fdc63b605d38b3ae3355d5ac69a4aff4343778`
- `test-results/runs/AST-LIVE-20261204-050032/report.json` · `e2fb87c25fc9402eb97ad02881f1d2a8ce33177acda60e6a447b8c62f500b13e`
- `test-results/runs/AST-LIVE-20261204-050032/session.json` · `0d10980faa8335a54f6e035465d425b1fe12c59107fa422cdb6b35c9e41976a7`

## 2B 顺侧风阵风主动复飞 · AST-LIVE-20261204-045223

验证代码 `b5e4098306a3162a7392ec6904af0e5ce345a319`。最终复测。
原生预设为 14 kt、真方位 35.21°，阵风增量 6 kt。
闭环 1052 帧，采样 10.00 Hz，最大采样间隔 129.9 ms。离散油门步数 24。
飞机位置实测风速 13.75–18.89 kt。
横向、下滑道和空速 RMSE 分别为 7.29 m、76.80 ft 和 6.08 kt。最大绝对侧滑 3.44°。
末态 IAS 62.61 kt、垂直速度 736.6 ft/min、横偏 27.75 m。
战术模态帧数 APPROACH_PATH_TRACK 872, PROACTIVE_GO_AROUND 180。
闭环垂直速度范围 -704.0–799.9 ft/min，沿跑道来风分量范围 -16.52–-12.03 kt（负值为顺风）。
在 316.18 ft AGL 触发复飞，条件 `sink_rate`。触发时下降率 564.9 ft/min，横偏 0.19 m，沿跑道来风分量 -13.60 kt。

达到的终点条件

- `go_around_trigger_agl_ft` = 316.17772860663393
- `climb_endpoint_agl_ft` = 467.1324582218899
- `climb_fpm` = 736.6185913085938
- `max_abs_cross_track_m` = 27.747795553043318
- `max_abs_sideslip_deg` = 3.4364466667175293
- `throttle_discrete_steps` = 24

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-045223/flight.jsonl` · `9dd77a02c6ba5591aae393e2d10ac32369f325445ab6dd93bb87f445d9da58ec`
- `test-results/runs/AST-LIVE-20261204-045223/release_state.json` · `548eb41d4faa10f0abb0e78c5364ef0bc95d84771bd49c6e8696b00872e55a40`
- `test-results/runs/AST-LIVE-20261204-045223/report.json` · `1aef3aafa51d1fc49646ac9a08229979baef281f8e42312c9491e87b4b1519d9`
- `test-results/runs/AST-LIVE-20261204-045223/session.json` · `f6e4df91e51dcc65ca21f5e78d4b452ba9ef2dceceacee33aef9bbd2ff7bad0a`

## 2B_LANDING 侧风阵风着陆 · AST-LIVE-20261204-044806

验证代码 `b5e4098306a3162a7392ec6904af0e5ce345a319`。此前尝试。
原生预设为 11 kt、真方位 155.20°，阵风增量 2 kt。
闭环 1576 帧，采样 10.00 Hz，最大采样间隔 129.4 ms。离散油门步数 10。
飞机位置实测风速 10.52–12.44 kt。
横向、下滑道和空速 RMSE 分别为 8.23 m、30.66 ft 和 3.15 kt。最大绝对侧滑 3.99°。
末态 IAS 55.40 kt、垂直速度 -361.3 ft/min、横偏 -0.38 m。
战术模态帧数 APPROACH_PATH_TRACK 1534, FLARE_DECRAB_PREVIEW 42。
中止原因 `RuntimeError: Approach required a go-around: airspeed`。
闭环垂直速度范围 -390.6–-46.1 ft/min，沿跑道来风分量范围 0.18–0.22 kt（负值为顺风）。
拉平在 27.40 ft AGL 开始，总俯仰目标 4.63–9.50°，内部拉平二次叠加最大 0.00°。俯仰速率前馈最小值 -0.127。
调度器在 11.01 ft AGL 以 `airspeed` 条件请求复飞。着陆用例随即暂停并释放，未执行复飞爬升。触发时下降率 361.3 ft/min，横偏 -0.38 m，沿跑道来风分量 0.18 kt。

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-044806/flight.jsonl` · `d7894dd6c46a1f229c4546ba5207b668258b2424d9084ca8662bbf8b8194ddd4`
- `test-results/runs/AST-LIVE-20261204-044806/release_state.json` · `2300abbf02f65f60007a2ddbc23512ef2a04f7c441b12733ae42b36842896e91`
- `test-results/runs/AST-LIVE-20261204-044806/report.json` · `6a8a18fb354a8a1611e6c92526c8bf0c346ddb5c17a5602ab66c0db52e6aa095`
- `test-results/runs/AST-LIVE-20261204-044806/session.json` · `ef7e08c1c1b31d9f4f52aaee49418d282f3913898995e5a4e68d87d35bf7f0ac`

## 2B_LANDING 侧风阵风着陆 · AST-LIVE-20261204-045605

验证代码 `32e29d96c7555bf385ad3f3fed6c18d3347b6d59`。此前尝试。
原生预设为 11 kt、真方位 155.20°，阵风增量 2 kt。
闭环 1588 帧，采样 10.00 Hz，最大采样间隔 131.3 ms。离散油门步数 10。
飞机位置实测风速 5.84–15.81 kt。
横向、下滑道和空速 RMSE 分别为 7.74 m、31.15 ft 和 3.14 kt。最大绝对侧滑 4.32°。
末态 IAS 53.55 kt、垂直速度 -435.9 ft/min、横偏 -0.67 m。
战术模态帧数 APPROACH_PATH_TRACK 1531, FLARE_DECRAB_PREVIEW 57。
中止原因 `RuntimeError: Touchdown sink exceeded the criterion: 435.9 ft/min`。
闭环垂直速度范围 -430.8–-53.2 ft/min，沿跑道来风分量范围 0.10–0.28 kt（负值为顺风）。
接地点在跑道入口后 430.1 m，横偏 -0.67 m。
拉平在 27.50 ft AGL 开始，总俯仰目标 4.75–9.50°，内部拉平二次叠加最大 0.00°。俯仰速率前馈最小值 -0.124。

原始文件及 SHA-256

- `test-results/runs/AST-LIVE-20261204-045605/flight.jsonl` · `c740be44a6f2ecb42b46c46d5b4258d0577aa1643496fea59ffb46c95102fc49`
- `test-results/runs/AST-LIVE-20261204-045605/release_state.json` · `1f36f09e183a5cb22e6d9b02c8355ab0ebabb98575c6af90cf200e345fcdabec`
- `test-results/runs/AST-LIVE-20261204-045605/report.json` · `fa48172467952ff87d265eb42a86371c2a5ebba7dbb727028e0d3871a94dddfe`
- `test-results/runs/AST-LIVE-20261204-045605/session.json` · `9d911dc983b815ab63c508fef4571200c438bca7614dd23d82af11fabe815426`

## 两次着陆中止后的修正

第一次着陆尝试的 IAS 为 55.4 kt，固定的 65 kt 进近基准把拉平减速判为失稳。补丁让基准随拉平高度从 65 kt 降到 55 kt，继续使用 8 kt 偏差门限。

第二次着陆尝试已接地，下降率为 435.9 ft/min。同一轮中，拉平俯仰参考回落时出现了负向速率前馈。最终补丁只在拉平参考上升时提供速率前馈，俯仰反馈继续双向工作。最终接地下降率为 382.2 ft/min，低于 400 ft/min 验收线。

## 开发门禁

进近与 Phase 2 专项 39 项、全量 390 项测试通过，mypy strict 和指定 Ruff 检查均零错误。Hess 核心文件与原验证提交的内容一致。
最终代码回放 2A 的 1045 个实测闭环帧和 2B 的 1052 个实测闭环帧，四轴控制命令与现场逐位一致。各工况的现场代码提交分别记录在 RUN_ID 下。

## 撤收

每轮释放记录含两次独立回读。原始高频记录留在本机 `test-results/runs/`；此处提交的是指标、证据哈希和安全末态。
