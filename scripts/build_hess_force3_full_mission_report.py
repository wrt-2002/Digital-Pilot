from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

from build_hess_run_word_report import (
    BLACK,
    MUTED,
    _body,
    _bullet,
    _configure_document,
    _figure,
    _heading,
    _page_break,
    _set_run_font,
    _table,
)
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN_ID = "HESS-FORCE3-FULL-20260915-LIVE-01"
BASELINE_RUN_ID = "HESS-TAKEOFF-20260914-LIVE-03"


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        Path("C:/Windows/Fonts/msyhbd.ttc") if bold else Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf") if bold else Path("C:/Windows/Fonts/arial.ttf"),
    )
    path = next((candidate for candidate in candidates if candidate.is_file()), candidates[-1])
    return ImageFont.truetype(str(path), size=size)


def _load_timeseries(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _force_chart(rows: list[dict[str, str]], output: Path) -> None:
    width, height = 1500, 670
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(34, bold=True)
    axis_font = _font(21)
    small_font = _font(18)
    draw.text((75, 28), "HESS pilot force over the full mission", font=title_font, fill=(0, 0, 0))

    left, top, right, bottom = 105, 105, 1430, 555
    force_rows = [row for row in rows if row["simulator_time_s"] and row["hess_raw_pilot_output_n"]]
    times = [float(row["simulator_time_s"]) for row in force_rows]
    forces = [float(row["hess_raw_pilot_output_n"]) for row in force_rows]
    start, end = min(times), max(times)
    y_min, y_max = -4.5, 4.5

    def x(value: float) -> float:
        return left + (value - start) / (end - start) * (right - left)

    def y(value: float) -> float:
        return bottom - (value - y_min) / (y_max - y_min) * (bottom - top)

    for tick in range(-4, 5):
        yy = y(float(tick))
        draw.line((left, yy, right, yy), fill=(225, 228, 232), width=2)
        label = f"{tick:+d}"
        box = draw.textbbox((0, 0), label, font=small_font)
        draw.text(
            (left - 14 - (box[2] - box[0]), yy - 10), label, font=small_font, fill=(70, 70, 70)
        )
    for force_limit in (-3.0, 3.0):
        yy = y(force_limit)
        for xx in range(left, right, 22):
            draw.line((xx, yy, min(xx + 12, right), yy), fill=(185, 45, 45), width=3)
    draw.line((left, y(0.0), right, y(0.0)), fill=(100, 100, 100), width=2)

    step = max(1, len(times) // 5000)
    points = [(x(times[index]), y(forces[index])) for index in range(0, len(times), step)]
    if len(points) > 1:
        draw.line(points, fill=(47, 84, 150), width=2, joint="curve")

    phase_starts: list[tuple[str, float]] = []
    previous = ""
    for row in rows:
        phase = row["phase"]
        if phase and phase != previous and row["simulator_time_s"]:
            phase_starts.append((phase, float(row["simulator_time_s"])))
            previous = phase
    label_phases = {"CLIMB", "RETURN", "DESCENT", "APPROACH", "TOUCHDOWN"}
    for phase, phase_time in phase_starts:
        if phase not in label_phases:
            continue
        xx = x(phase_time)
        draw.line((xx, top, xx, bottom), fill=(185, 190, 198), width=1)
        draw.text((xx + 4, top + 5), phase.replace("_", "\n"), font=small_font, fill=(70, 70, 70))

    for tick in range(0, 23, 2):
        elapsed_s = tick * 60.0
        if elapsed_s > end - start:
            break
        xx = x(start + elapsed_s)
        draw.line((xx, bottom, xx, bottom + 8), fill=(80, 80, 80), width=2)
        label = str(tick)
        box = draw.textbbox((0, 0), label, font=small_font)
        draw.text(
            (xx - (box[2] - box[0]) / 2, bottom + 14), label, font=small_font, fill=(70, 70, 70)
        )
    draw.text((690, 610), "Elapsed time  min", font=axis_font, fill=(40, 40, 40))
    draw.text((12, 300), "Force  N", font=axis_font, fill=(40, 40, 40))
    draw.line((1015, 60, 1075, 60), fill=(47, 84, 150), width=3)
    draw.text((1085, 48), "unconstrained force", font=small_font, fill=(40, 40, 40))
    for xx in range(1260, 1320, 18):
        draw.line((xx, 60, xx + 10, 60), fill=(185, 45, 45), width=3)
    draw.text((1330, 48), "limit", font=small_font, fill=(40, 40, 40))
    image.save(output, quality=95)


def _comparison_chart(
    phases: list[str], old_values: list[float], new_values: list[float], output: Path
) -> None:
    width, height = 1450, 690
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(34, bold=True)
    label_font = _font(20)
    value_font = _font(18)
    draw.text(
        (70, 28), "Pitch tracking RMSE in overlapping phases", font=title_font, fill=(0, 0, 0)
    )
    left, top, right, bottom = 105, 110, 1380, 545
    maximum = max(old_values + new_values) * 1.15
    for tick in range(5):
        value = maximum * tick / 4
        yy = bottom - (bottom - top) * tick / 4
        draw.line((left, yy, right, yy), fill=(225, 228, 232), width=2)
        draw.text((30, yy - 10), f"{value:.1f}", font=value_font, fill=(70, 70, 70))
    slot = (right - left) / len(phases)
    bar_width = 52
    for index, (phase, old, new) in enumerate(zip(phases, old_values, new_values, strict=True)):
        center = left + slot * (index + 0.5)
        for offset, value, color in ((-30, old, (145, 151, 161)), (30, new, (47, 84, 150))):
            x0 = center + offset - bar_width / 2
            x1 = center + offset + bar_width / 2
            y0 = bottom - value / maximum * (bottom - top)
            draw.rectangle((x0, y0, x1, bottom), fill=color)
            label = f"{value:.2f}"
            box = draw.textbbox((0, 0), label, font=value_font)
            draw.text(
                (center + offset - (box[2] - box[0]) / 2, y0 - 25),
                label,
                font=value_font,
                fill=(35, 35, 35),
            )
        phase_label = phase.replace("_", "\n")
        box = draw.multiline_textbbox((0, 0), phase_label, font=label_font, align="center")
        draw.multiline_text(
            (center - (box[2] - box[0]) / 2, bottom + 14),
            phase_label,
            font=label_font,
            fill=(30, 30, 30),
            align="center",
            spacing=2,
        )
    draw.rectangle((1020, 62, 1050, 82), fill=(145, 151, 161))
    draw.text((1060, 58), "old  ±1.5 N", font=label_font, fill=(40, 40, 40))
    draw.rectangle((1210, 62, 1240, 82), fill=(47, 84, 150))
    draw.text((1250, 58), "new  ±3.0 N", font=label_font, fill=(40, 40, 40))
    draw.text((25, 300), "RMSE  deg", font=label_font, fill=(40, 40, 40))
    image.save(output, quality=95)


def _format_bool(value: bool | None) -> str:
    if value is True:
        return "通过"
    if value is False:
        return "未通过"
    return "未评估"


def build(run_id: str, baseline_run_id: str, output: Path) -> None:
    run = ROOT / "test-results/runs" / run_id
    baseline = ROOT / "test-results/runs" / baseline_run_id
    final_report = _load_json(run / "reports/final_report.json")
    metrics = _load_json(run / "reports/control_metrics.json")
    old_metrics = _load_json(baseline / "reports/control_metrics.json")
    session = _load_json(run / "session.json")
    rows = _load_timeseries(run / "reports/control_timeseries.csv")

    assets = run / "reports/.force3_report_assets"
    assets.mkdir(parents=True, exist_ok=True)
    force_chart = assets / "force_timeseries.png"
    rmse_chart = assets / "pitch_rmse_comparison.png"
    _force_chart(rows, force_chart)

    overlap_phases = ["TAKEOFF_ROLL", "ROTATE", "INITIAL_CLIMB", "CLIMB", "LEVEL_OFF", "CRUISE"]
    old_rmse = [
        float(old_metrics["phase_metrics"][phase]["tracking"]["pitch_error_deg"]["rmse"])
        for phase in overlap_phases
    ]
    new_rmse = [
        float(metrics["phase_metrics"][phase]["tracking"]["pitch_error_deg"]["rmse"])
        for phase in overlap_phases
    ]
    _comparison_chart(overlap_phases, old_rmse, new_rmse, rmse_chart)

    hess = metrics["hess"]
    result = final_report["result"]
    mission_control = final_report["hess_mission_control"]
    document = Document()
    _configure_document(document, run_id)
    header = document.sections[0].header.paragraphs[0]
    header.clear()
    header_run = header.add_run(f"数字人副驾驶项目  HESS全流程运行分析  {run_id}")
    _set_run_font(header_run, size=8.5, color=MUTED)
    document.core_properties.title = "HESS操纵力限幅调整及全流程运行数据报告"
    document.core_properties.subject = (
        "HESS操纵力上限由正负1点5牛调整为正负3点0牛后的全流程仿真验证"
    )
    document.core_properties.keywords = "HESS, 操纵力限幅, X Plane, C172, 全流程仿真"

    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(42)
    title_run = title.add_run("HESS操纵力限幅调整及全流程运行数据报告")
    _set_run_font(title_run, size=24, bold=True, color=BLACK)
    subtitle = document.add_paragraph(style="Subtitle")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle_run = subtitle.add_run("操纵力限幅由正负1点5牛调整为正负3点0牛")
    _set_run_font(subtitle_run, size=13, color=MUTED)
    intro = document.add_paragraph()
    intro.alignment = WD_ALIGN_PARAGRAPH.CENTER
    intro.paragraph_format.space_before = Pt(12)
    intro_run = intro.add_run("CYKF跑道08  C172SP  X Plane 11全流程仿真")
    _set_run_font(intro_run, size=11, color=MUTED)

    _table(
        document,
        ["项目", "记录"],
        [
            ["运行编号", run_id],
            ["执行时间", str(session["captured_at"]).replace("T", " ").replace("Z", " UTC")],
            ["模型与版本", "HESS 1.2.0"],
            ["测试性质", "模拟器实验运行  非适航或实机验证"],
            ["任务状态", f"{final_report['status']}  最终阶段 {result['final_phase']}"],
            [
                "控制质量判定",
                f"{metrics['verdict']}  "
                f"通过 {metrics['acceptance_summary']['passed']} 项  "
                f"未通过 {metrics['acceptance_summary']['failed']} 项",
            ],
        ],
        [1.55, 5.05],
        font_size=9.3,
    )

    _heading(document, "报告结论", 1)
    _body(
        document,
        "本次运行完成了滑跑、起飞、爬升、改平、巡航、返场、下降、进近、拉平、接地、着陆滑跑、停车和关车，任务状态为PASS，最终到达COMPLETE，控制权限已安全释放。",
    )
    _body(
        document,
        f"操纵力限幅占比从旧运行的 "
        f"{old_metrics['hess']['force_limit_hit_fraction'] * 100:.2f}% 降至 "
        f"{hess['force_limit_hit_fraction'] * 100:.3f}%，最长连续限幅从 "
        f"{old_metrics['hess']['maximum_continuous_force_limit_s']:.2f} 秒降至 "
        f"{hess['maximum_continuous_force_limit_s']:.3f} 秒。按现有工程阈值，"
        "HESS操纵力限幅健康度由NEEDS RECALIBRATION改善为PASS。",
    )
    _body(
        document,
        "控制质量验收共评估11项，其中9项通过。进近最大横向偏差为206.04米，超过90米限值；进近最大空速误差为13.43节，超过10节限值。因此本次任务流程通过，但控制质量不能判定为全面通过。",
    )
    _body(
        document,
        "旧运行只覆盖到巡航结束后的RETURN入口，且对应不同的代码与配置状态。本报告中的前后对比可用于发现变化趋势，不能作为只改变操纵力限幅这一单一变量的严格因果证明。",
    )

    _page_break(document)
    _heading(document, "一 参数修改与控制链", 1)
    _heading(document, "修改内容", 2)
    _table(
        document,
        ["配置项", "修改前", "修改后", "作用"],
        [
            [
                "parameters.max_pilot_output_n",
                "正负1.5 N",
                "正负3.0 N",
                "限制HESS模型输出的模拟操纵力",
            ]
        ],
        [2.2, 1.15, 1.15, 2.1],
        numeric_columns={1, 2},
        font_size=9.2,
    )
    _body(
        document,
        "修改位置为configs/control_models/hess/manifest.yaml。HESS核心保留限幅前操纵力，并把限幅后的力按0.1每牛映射为归一化俯仰输入。映射幅值上限为0.30，映射速率上限为每秒0.35。",
    )
    _heading(document, "本次组合策略", 2)
    _body(
        document,
        "本次仍采用legacy俯仰基线加HESS残差的组合方式。HESS没有直接独占最终俯仰指令，其阶段权限最高为15%，残差上限为0.05，最终俯仰指令还经过每秒0.35的统一速率限制。滚转、偏航和油门继续由legacy控制器负责。",
    )
    _table(
        document,
        ["参数", "本次值"],
        [
            ["组合方式", mission_control["composition"]],
            ["全局HESS权限", f"{mission_control['authority_fraction'] * 100:.0f}%"],
            ["权限接入时间", f"{mission_control['authority_ramp_s']:.1f} s"],
            ["残差俯仰上限", f"{mission_control['residual_pitch_limit']:.2f}"],
            ["最终俯仰速率上限", f"{mission_control['final_pitch_rate_limit_per_s']:.2f} /s"],
            ["实验标定编号", final_report["hess_calibration_id"]],
        ],
        [2.45, 4.15],
        font_size=9.2,
    )
    _body(
        document,
        "3 N仍是仿真模型中的工程上限，不能直接解释为C172驾驶盘实测手力。"
        "当前固定比例映射也没有包含驾驶盘摩擦、机械间隙、随空速变化的"
        "气动力刚度和配平影响。",
    )

    _page_break(document)
    _heading(document, "二 运行条件与全过程完成情况", 1)
    _table(
        document,
        ["项目", "结果"],
        [
            ["飞机", "Laminar C172SP Steam Gauge"],
            ["机场与跑道", "CYKF 跑道08"],
            ["天气", "晴空静风  约24摄氏度"],
            ["名义采样频率", "10 Hz"],
            ["随机种子", str(session["random_seed"])],
            ["运行时长", f"{metrics['duration_s']:.2f} s  约 {metrics['duration_s'] / 60:.2f} min"],
            ["控制样本", str(metrics["control_samples"])],
            ["连续控制写入", str(result["control_writes"])],
            ["离散操作写入", str(result["discrete_writes"])],
            ["状态记录完整度", f"{metrics['state_capture_completeness'] * 100:.1f}%"],
            ["权限释放", "是" if result["authority_released"] else "否"],
        ],
        [2.35, 4.25],
        font_size=9.1,
    )
    _heading(document, "阶段完成记录", 2)
    phase_rows = []
    for phase in metrics["phases_observed"]:
        phase_data = metrics["phase_metrics"][phase]
        pitch = phase_data["tracking"]["pitch_error_deg"]
        phase_rows.append(
            [
                phase,
                f"{phase_data['duration_s']:.1f}",
                str(phase_data["control_samples"]),
                "-" if pitch["rmse"] is None else f"{pitch['rmse']:.2f}",
                "-" if pitch["max_abs"] is None else f"{pitch['max_abs']:.2f}",
            ]
        )
    _table(
        document,
        ["阶段", "时长 s", "样本", "俯仰RMSE deg", "俯仰最大误差 deg"],
        phase_rows,
        [1.65, 1.0, 0.9, 1.45, 1.6],
        numeric_columns={1, 2, 3, 4},
        font_size=8.2,
    )

    _heading(document, "三 HESS操纵力运行数据", 1)
    _table(
        document,
        ["指标", "本次结果", "判读"],
        [
            ["限幅前操纵力RMS", f"{hess['raw_force_rms_n']:.3f} N", "全程平均能量水平"],
            ["限幅前最大绝对值", f"{hess['raw_force_max_abs_n']:.3f} N", "瞬态超过3 N"],
            ["限幅后操纵力RMS", f"{hess['limited_force_rms_n']:.3f} N", "与限幅前接近"],
            ["限幅命中样本", f"10 / {hess['samples']}", "仅发生于短时瞬态"],
            ["限幅占比", f"{hess['force_limit_hit_fraction'] * 100:.3f}%", "低于10%工程阈值"],
            [
                "最长连续限幅",
                f"{hess['maximum_continuous_force_limit_s']:.3f} s",
                "低于1 s工程阈值",
            ],
            ["限幅健康度", hess["force_limit_health"], "通过现有工程门槛"],
        ],
        [2.25, 1.7, 2.7],
        numeric_columns={1},
        font_size=9.0,
    )
    _figure(document, force_chart, "图1  全流程HESS限幅前操纵力  红色虚线为正负3牛限幅")
    _body(
        document,
        "全程共有10个样本触及3 N限幅，分布在ROTATE 4个、LEVEL OFF 1个、"
        "FLARE 1个和TOUCHDOWN 4个。限幅前峰值4.176 N出现在接地瞬态。"
        "最长连续限幅0.340秒，没有形成旧运行中长时间贴住上限的状态。",
    )
    _heading(document, "映射与最终指令限制", 2)
    _table(
        document,
        ["限制环节", "命中占比"],
        [
            ["操纵力限幅", f"{hess['force_limit_hit_fraction'] * 100:.3f}%"],
            ["HESS映射幅值限幅", f"{hess['pitch_amplitude_limit_hit_fraction'] * 100:.3f}%"],
            ["HESS映射速率限幅", f"{hess['pitch_rate_limit_hit_fraction'] * 100:.3f}%"],
            ["最终俯仰幅值限幅", f"{hess['final_amplitude_limit_hit_fraction'] * 100:.3f}%"],
            ["最终俯仰速率限幅", f"{hess['final_rate_limit_hit_fraction'] * 100:.3f}%"],
        ],
        [3.6, 3.0],
        numeric_columns={1},
        font_size=9.2,
    )
    _body(
        document,
        f"HESS实际权限均值为 {hess['authority_fraction_mean'] * 100:.2f}%，"
        f"最大值为 {hess['authority_fraction_max'] * 100:.0f}%。最终俯仰速率"
        f"限制命中占比为 {hess['final_rate_limit_hit_fraction'] * 100:.3f}%，"
        "说明瞬态平滑限制仍在发挥作用。",
    )

    _heading(document, "四 与正负1点5牛历史运行的对比", 1)
    _body(
        document,
        "历史基线运行编号为HESS TAKEOFF 20260914 LIVE 03，只完成到RETURN入口。"
        "本次比较优先使用两次运行共同覆盖的滑跑、抬轮、初始爬升、爬升、"
        "改平和巡航阶段。",
    )
    _table(
        document,
        ["指标", "正负1.5 N历史运行", "正负3.0 N本次运行", "变化"],
        [
            ["覆盖范围", "至巡航后RETURN入口", "全流程至COMPLETE", "覆盖完整"],
            [
                "控制样本",
                str(old_metrics["control_samples"]),
                str(metrics["control_samples"]),
                "增加",
            ],
            [
                "状态记录完整度",
                f"{old_metrics['state_capture_completeness'] * 100:.1f}%",
                f"{metrics['state_capture_completeness'] * 100:.1f}%",
                "本次完整",
            ],
            [
                "限幅后操纵力RMS",
                f"{old_metrics['hess']['limited_force_rms_n']:.3f} N",
                f"{hess['limited_force_rms_n']:.3f} N",
                "下降",
            ],
            [
                "操纵力限幅占比",
                f"{old_metrics['hess']['force_limit_hit_fraction'] * 100:.2f}%",
                f"{hess['force_limit_hit_fraction'] * 100:.3f}%",
                "下降95.64个百分点",
            ],
            [
                "最长连续限幅",
                f"{old_metrics['hess']['maximum_continuous_force_limit_s']:.2f} s",
                f"{hess['maximum_continuous_force_limit_s']:.3f} s",
                "显著缩短",
            ],
            [
                "限幅健康度",
                old_metrics["hess"]["force_limit_health"],
                hess["force_limit_health"],
                "改善",
            ],
        ],
        [1.8, 1.75, 1.75, 1.3],
        numeric_columns={1, 2},
        font_size=8.5,
    )
    _figure(document, rmse_chart, "图2  两次运行共同阶段的俯仰跟踪误差均方根对比")
    rmse_rows = []
    for phase, old_value, new_value in zip(overlap_phases, old_rmse, new_rmse, strict=True):
        change = (new_value - old_value) / old_value * 100 if old_value else math.nan
        rmse_rows.append([phase, f"{old_value:.3f}", f"{new_value:.3f}", f"{change:+.1f}%"])
    _table(
        document,
        ["共同阶段", "旧运行RMSE deg", "本次RMSE deg", "相对变化"],
        rmse_rows,
        [2.1, 1.55, 1.55, 1.4],
        numeric_columns={1, 2, 3},
        font_size=8.8,
    )
    _body(
        document,
        "共同阶段的俯仰RMSE均下降，其中ROTATE由3.920度降至3.232度，"
        "INITIAL CLIMB由1.500度降至0.910度，CRUISE由0.311度降至0.189度。"
        "由于旧运行与本次运行并非单变量复现实验，这些结果只能说明本次配置"
        "组合下的实际表现更好，不能把全部改善归因于限幅放宽。",
    )

    _heading(document, "五 控制质量验收结果", 1)
    acceptance_rows = []
    for check in metrics["acceptance_checks"]:
        acceptance_rows.append(
            [
                check["description"],
                f"{check['observed']:.2f} {check['unit']}"
                if check["observed"] is not None
                else "-",
                f"{check['comparator']} {check['limit']:.2f} {check['unit']}",
                _format_bool(check["passed"]),
            ]
        )
    _table(
        document,
        ["验收指标", "观测值", "限值", "结果"],
        acceptance_rows,
        [2.7, 1.35, 1.55, 1.0],
        numeric_columns={1, 2, 3},
        font_size=8.6,
    )
    _heading(document, "未通过指标分析", 2)
    _body(
        document,
        "进近阶段开始时，飞机仍有约206米跑道横向偏差，空速约78.43节，相对65节目标的误差为13.43节。因此进近最大横向偏差和最大空速误差均超过限值。随后误差继续收敛，在约417英尺离地高度时横向偏差约11米、空速约62节；接地时横向偏差约8米、航向误差约0.3度。",
    )
    _body(
        document,
        "该结果说明最终对正跑道和接地完成，但进近阶段的入口条件过宽，横向和能量状态收敛得偏晚。后续应提前进入最后进近航迹，并在APPROACH状态转换前同时检查横向偏差、航向、空速和下滑状态。",
    )
    _heading(document, "俯仰阶段特征", 2)
    _bullet(document, "ROTATE俯仰RMSE为3.23度，最大误差5.41度，仍是起飞阶段的主要瞬态误差。")
    _bullet(document, "CLIMB俯仰RMSE为0.29度，CRUISE为0.19度，稳定飞行阶段跟踪较好。")
    _bullet(
        document,
        "DESCENT俯仰RMSE为1.03度，APPROACH为1.50度，FLARE为4.97度；拉平样本较少，但瞬态误差明显。",
    )
    _bullet(document, "本次最终俯仰速率限制命中0.800%，控制器在阶段切换和接地瞬态仍依赖速率约束。")

    _page_break(document)
    _heading(document, "六 结论与后续工作", 1)
    _heading(document, "可以确认的结果", 2)
    _bullet(document, "操纵力上限已经在HESS运行配置中由正负1.5 N调整为正负3.0 N。")
    _bullet(document, "本次X Plane仿真完成全部任务阶段并安全释放控制权限。")
    _bullet(document, "操纵力限幅占比降至0.086%，最长连续限幅降至0.340秒，限幅健康度达到PASS。")
    _bullet(document, "两次运行共同覆盖阶段的俯仰RMSE均低于旧运行。")
    _heading(document, "仍需解决的问题", 2)
    _bullet(document, "进近横向偏差和空速误差未通过验收，控制质量总判定仍为PARTIAL OR FAILED。")
    _bullet(document, "接地瞬态的限幅前操纵力峰值达到4.176 N，说明3 N上限仍会截断少量瞬态输出。")
    _bullet(document, "3 N是工程调试参数，不是C172驾驶盘实测力，不应直接用于真实飞机或适航结论。")
    _bullet(document, "历史对比不是严格A B试验，不能排除代码状态、场景和初始条件差异的影响。")
    _heading(document, "建议的下一轮验证", 2)
    _bullet(
        document,
        "固定当前代码和场景，分别以正负1.5 N与正负3.0 N各重复至少三次，"
        "比较均值、离散性和限幅事件。",
    )
    _bullet(
        document,
        "收紧APPROACH入口门槛，要求横向偏差不大于90米且空速误差不大于10节后再进入进近计分段。",
    )
    _bullet(
        document,
        "保留3 N限幅和低权限残差组合，重点调校ROTATE、FLARE和TOUCHDOWN瞬态，"
        "避免仅靠继续放宽力限幅处理峰值。",
    )
    _bullet(document, "在获得驾驶盘力位移数据后，用随空速和配平变化的力感模型替代固定0.1每牛映射。")

    _heading(document, "证据文件", 2)
    _table(
        document,
        ["文件", "用途"],
        [
            ["configs/control_models/hess/manifest.yaml", "HESS参数与操纵力限幅配置"],
            [f"test-results/runs/{run_id}/reports/final_report.json", "任务结果与完成阶段"],
            [f"test-results/runs/{run_id}/reports/control_metrics.json", "控制质量与HESS统计"],
            [f"test-results/runs/{run_id}/reports/control_timeseries.csv", "逐样本控制时序"],
            [
                f"test-results/runs/{run_id}/evidence/telemetry/G12/mission_audit.jsonl",
                "不可变审计事件链",
            ],
        ],
        [4.25, 2.35],
        font_size=8.4,
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Build the HESS 3 N full-mission Word report")
    value.add_argument("--run-id", default=DEFAULT_RUN_ID)
    value.add_argument("--baseline-run-id", default=BASELINE_RUN_ID)
    value.add_argument("--output", type=Path)
    return value


def main() -> int:
    args = parser().parse_args()
    output = args.output or (
        ROOT
        / "test-results/runs"
        / args.run_id
        / "reports/HESS_操纵力限幅3N_全流程运行数据报告.docx"
    )
    build(args.run_id, args.baseline_run_id, output)
    print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
