# 1A 无风起飞 X-Plane 实测

运行 AST-LIVE-20261202-04，验证代码 7a70454aeb900a846777159dc0a501bfc824456e，标定 AST-CAL-20261202-05，裁决 **PASS**。
Laminar C172SP 蒸汽仪表版，X-Plane 11.55r2，CYKF 26 跑道。仅用于桌面模拟器研究，不构成适航依据。

325 次实际四轴写入，325 次独立回读按许可 ID 配对。
安全释放通过。

| 轴 | 最大绝对回读误差 |
| --- | ---: |
| pitch | 1.312e-08 |
| roll | 3.543e-09 |
| yaw | 1.443e-08 |
| throttle | 1.669e-08 |

实测 9.98 Hz，最大采样间隔 146.5 ms。横向 RMSE 2.69 m，最大横向偏差 5.81 m，最高 150.21 ft AGL。

数字飞行员通过独立回读证实完成从滑跑到初始爬升。油门在起飞阶段按程序增至全油门。同等复位点、气象与随机种子下的基线模型尚未执行，无法将观察到的航迹差异归因于单项模型改动。

实际风速 0.00–0.00 kt。

终点观测值

- ias_kt = 78.90351104736328
- agl_ft = 150.20598263818127
- climb_fpm = 871.18701171875
- along_m = 940.1747617433542
- cross_track_m = 3.6379855871824134
- heading_error_deg = 1.634033203125
- liftoff_verified = True
- max_abs_cross_track_m = 5.8133078384340635
- max_abs_sideslip_deg = 2.9992661476135254
- rotation_to_initial_climb = True

两次独立观测确认暂停、四轴归零、自动驾驶关闭、20 项路径覆盖清零，租约已释放。

原始证据保存在本机 Git 忽略目录。

- test-results/runs/AST-LIVE-20261202-04/flight.jsonl · SHA-256 241f5f636f82b41b4af2662adee71cbcc00af4f549de48826689516910d14dcb
- test-results/runs/AST-LIVE-20261202-04/release_state.json · SHA-256 5176af37da881a5b29b7a4142cd266916d821127a5bd0cfdc025bab779c0871d
- test-results/runs/AST-LIVE-20261202-04/report.json · SHA-256 fed6ba7fac8f70f41d875ca1868140861edeee6d2510e05c96d1db2bc9d506d0
- test-results/runs/AST-LIVE-20261202-04/session.json · SHA-256 ae67b8959e7a59ee03c46decda5f2a14720bc608e6c90a599960331cef0d53d9
