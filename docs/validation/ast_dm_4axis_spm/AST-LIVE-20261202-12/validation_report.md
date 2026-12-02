# 1B 侧风起飞 X-Plane 实测

运行 AST-LIVE-20261202-12，验证代码 3cb6f2165eff19b10c91d372932b6533d069b16b，标定 AST-CAL-20261202-13，裁决 **PASS**。
Laminar C172SP 蒸汽仪表版，X-Plane 11.55r2，CYKF 26 跑道。仅用于桌面模拟器研究，不构成适航依据。

330 次实际四轴写入，330 次独立回读按许可 ID 配对。
安全释放通过。

| 轴 | 最大绝对回读误差 |
| --- | ---: |
| pitch | 1.212e-08 |
| roll | 3.693e-09 |
| yaw | 1.490e-08 |
| throttle | 2.861e-08 |

实测 9.99 Hz，最大采样间隔 129.9 ms。横向 RMSE 2.83 m，最大横向偏差 5.11 m，最高 150.09 ft AGL。

数字飞行员通过独立回读证实完成从滑跑到初始爬升。油门在起飞阶段按程序增至全油门。同等复位点、气象与随机种子下的基线模型尚未执行，无法将观察到的航迹差异归因于单项模型改动。

实际风速 4.42–10.30 kt。

终点观测值

- ias_kt = 79.73515319824219
- agl_ft = 150.09378197877777
- climb_fpm = 918.6151123046875
- along_m = 952.9292329200861
- cross_track_m = 3.3119486841525827
- heading_error_deg = -5.49053955078125
- liftoff_verified = True
- max_abs_cross_track_m = 5.105702398064182
- max_abs_sideslip_deg = 2.93023419380188
- max_ground_relative_air_angle_deg = 89.7620849609375
- rotation_to_initial_climb = True
- measured_wind_kt = [4.423556804656982, 10.300331115722656]

两次独立观测确认暂停、四轴归零、自动驾驶关闭、20 项路径覆盖清零，租约已释放。

原始证据保存在本机 Git 忽略目录。

- test-results/runs/AST-LIVE-20261202-12/flight.jsonl · SHA-256 eda88d4e5e50d406096bf4a25c7a21064d866bb33e32e0b43d3bbe0857bc7d62
- test-results/runs/AST-LIVE-20261202-12/release_state.json · SHA-256 37f4914d2b8e9fe23e7617a1b0a301a83ad14e163d161f619c7fd1a26ee9455b
- test-results/runs/AST-LIVE-20261202-12/report.json · SHA-256 81978a2d70b144e5bacadc15ff5b9b8d7e5f10409bbdc6c32f455c39ff6b01b7
- test-results/runs/AST-LIVE-20261202-12/session.json · SHA-256 ed31aabd15636d9e757076d2bc93b9a3b35efe5148a971da487859a95b872121
