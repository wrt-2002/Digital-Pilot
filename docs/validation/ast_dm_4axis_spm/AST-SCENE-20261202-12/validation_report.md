# reset_2A 高能量偏置进近场景检查 X-Plane 实测

运行 AST-SCENE-20261202-12，验证代码 5eb3c1ad0e7d741fa02b0de8c71e3085154f8cc7，标定 AST-CAL-20261202-14，裁决 **BLOCKED**。
Laminar C172SP 蒸汽仪表版，X-Plane 11.55r2，CYKF 26 跑道。仅用于桌面模拟器研究，不构成适航依据。

0 次实际四轴写入，0 次独立回读按许可 ID 配对。
安全释放通过。

| 轴 | 最大绝对回读误差 |
| --- | ---: |
| pitch | 0.000e+00 |
| roll | 0.000e+00 |
| yaw | 0.000e+00 |
| throttle | 0.000e+00 |

实际回读仍为上一轮侧风 9 kt、335.02° 真方位及 2 kt 阵风增量。2A 要求约 3 kt 顺跑道方向来风和零阵风。试验在进近位置装载和四轴写入前结束。当前唯一的实测证据是场景门禁和安全释放。

## 续跑条件

Windows 随后进入锁屏，现场监控在此次验证中未恢复。X-Plane 的本地 XPC 只读探测仍正常。

进近入口现读取原生天气预设，气象不符时在场景写入前中止。2A 使用 3 kt 来风，真方位与 26 号跑道真航向一致，阵风为 0 kt。恢复现场监控后，使用与当前代码指纹匹配的停场标定，按 `--setup-approach 2A`、`--execute-approach 2A` 顺序分别运行，两步各使用独立编号和已经通过的 1B 记录。2B 则分别使用 `2B_LANDING` 和 `2B` 检查可恢复阵风下的着陆和失稳后的主动复飞。设置和执行均须使用已通过的 2A 记录。

2A 的当前入口从末段进近检查点开始，完整四边与同条件基线对照没有实测结果。

中止触发为 RuntimeError: Approach native weather profile did not read back: (9.0,), (335.02294921875,), (2.0,)。

两次独立观测确认暂停、四轴归零、自动驾驶关闭、20 项路径覆盖清零，租约已释放。

原始证据保存在本机 Git 忽略目录。

- test-results/runs/AST-SCENE-20261202-12/flight.jsonl · SHA-256 b500d907e3ca6fea9bfa62d00eba0fb51b2509961e707993fea725c02499b0f0
- test-results/runs/AST-SCENE-20261202-12/release_state.json · SHA-256 6e2cbcf62416f20f6a19d860567e9a2953dc1dbd28232dc32ad8296d40c8ab4a
- test-results/runs/AST-SCENE-20261202-12/report.json · SHA-256 f4aa3f74673d67b08a65dd04944a973b012f747c7b415590a343a8f4063ea4d8
- test-results/runs/AST-SCENE-20261202-12/session.json · SHA-256 3dd156af6c86aeb001f6e1e2aba9b5fbdf5e5b757b97b359c5d04ac83cd7f441
