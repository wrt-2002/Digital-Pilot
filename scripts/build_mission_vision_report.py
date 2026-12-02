from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

_PHASES = {
    "TAKEOFF_ROLL": "起飞滑跑",
    "CLIMB": "爬升",
    "RETURN": "返场",
    "DESCENT": "下降",
    "APPROACH": "进近",
    "TOUCHDOWN": "接地",
    "ROLLOUT": "滑跑",
}
_FONT = "Microsoft YaHei"


def _num(value: Any) -> str:
    return f"{float(value):.2f}" if value not in (None, "") else "—"


def _table(doc: Any, headings: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(headings))
    table.style = "Table Grid"
    borders = OxmlElement("w:tblBorders")
    for position in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{position}")
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "5")
        border.set(qn("w:color"), "D9D9D9")
        borders.append(border)
    table._tbl.tblPr.append(borders)
    for row_index, values in enumerate([headings, *rows]):
        cells = table.rows[0].cells if row_index == 0 else table.add_row().cells
        for cell, text in zip(cells, values, strict=True):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(4)
            paragraph.paragraph_format.space_before = Pt(4)
            run = paragraph.add_run(text)
            run.font.size = Pt(9)
            if row_index == 0:
                run.bold = True
                shade = OxmlElement("w:shd")
                shade.set(qn("w:fill"), "E4EDF3")
                cell._tc.get_or_add_tcPr().append(shade)
    doc.add_paragraph()


def _timeline(folder: Path) -> tuple[str, list[list[str]]]:
    source = folder / "airspeed_episodes.csv"
    with source.open(encoding="utf-8-sig", newline="") as stream:
        episodes = list(csv.DictReader(stream))
    fixed = next(
        (
            row
            for row in episodes
            if row["mode"] == "fixed"
            and row["detected"] == "True"
            and row["duration_class"] == "sustained"
            and row["censored"] == "False"
        ),
        None,
    )
    if fixed is None:
        return "", []
    same = [row for row in episodes if row["episode_id"] == fixed["episode_id"]]
    with (folder / "vision_events.jsonl").open(encoding="utf-8") as stream:
        events = [json.loads(line) for line in stream]
    rows = []
    for episode in same:
        if not episode["detection_request_id"]:
            continue
        request = int(episode["detection_request_id"])
        start = float(episode["start_ms"])
        selected = [
            row
            for row in events
            if row["mode"] == episode["mode"]
            and row["strategy"] == "adaptive"
            and (row.get("request_id") == request or row.get("parent_request_id") == request)
        ]
        wanted = [
            ("request", False),
            ("observation", False),
            ("decision", False),
            ("request", True),
            ("decision", True),
        ]
        times = []
        for event, followup in wanted:
            point = next(
                (
                    row
                    for row in selected
                    if row["event"] == event
                    and (row.get("parent_request_id") == request) == followup
                ),
                None,
            )
            times.append(_num(point["at_ms"] - start if point else None))
        rows.append([episode["mode"].upper(), *times])
    return _PHASES.get(fixed["phase"], fixed["phase"]), rows


def build_report(summary_path: Path, output: Path, tests: int | None = None) -> None:
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    validated = summary["status"] == "validated_capture"
    synthetic = summary["capture"].get("source") == "synthetic"
    all_rows = summary["latency"][0]
    fixed, emma = (all_rows[mode] for mode in ("fixed", "emma"))
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin, section.bottom_margin = Cm(2.2), Cm(2.0)
    section.left_margin = section.right_margin = Cm(2.25)
    for name, size in (("Normal", 10.5), ("Title", 22), ("Heading 1", 15), ("Heading 2", 12)):
        style = doc.styles[name]
        style.font.name = _FONT
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), _FONT)
    doc.styles["Normal"].paragraph_format.space_after = Pt(8)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.3
    title_properties = doc.styles["Title"]._element.get_or_add_pPr()
    for border in title_properties.findall(qn("w:pBdr")):
        title_properties.remove(border)
    doc.add_paragraph("数字飞行员完整五边 EMMA 视觉时间验证报告", "Title")
    doc.add_paragraph("实机连续采集配对验证" if validated else "工程验证阶段报告")
    if synthetic:
        doc.add_paragraph(
            "本报告比较同一条连续工程样本序列下的固定视觉延时与 EMMA。样本用于验证时序、"
            "下游消费和统计方法。连续实机五边主对比需在取得符合要求的原始表显记录后完成。"
        )
    else:
        doc.add_paragraph(
            "本报告比较同一条 X‑Plane 表显记录下的固定视觉延时与 EMMA。"
            + (
                "采集通过连续性、航段和字段完整性核验。"
                if validated
                else "采集仍有待满足的验收项，统计结果作为阶段证据。"
            )
        )
    doc.add_heading("总体视觉时间对比", 1)
    _table(
        doc,
        ["指标", "固定 85 ms", "EMMA"],
        [
            ["发起观察", str(fixed["requested"]), str(emma["requested"])],
            ["成功交付", str(fixed["latency_ms"]["n"]), str(emma["latency_ms"]["n"])],
            [
                "交付时延中位数 ms",
                _num(fixed["latency_ms"]["median"]),
                _num(emma["latency_ms"]["median"]),
            ],
            ["交付时延 P95 ms", _num(fixed["latency_ms"]["p95"]), _num(emma["latency_ms"]["p95"])],
            [
                "交付时样本年龄中位数 ms",
                _num(fixed["sample_age_ms"]["median"]),
                _num(emma["sample_age_ms"]["median"]),
            ],
            [
                "失败或取消",
                str(sum(fixed["failures"].values())),
                str(sum(emma["failures"].values())),
            ],
        ],
    )
    delta = all_rows["delta_emma_minus_fixed_ms"]
    doc.add_paragraph(
        f"{delta['n']} 对成功观察中，EMMA 较快 {all_rows['faster']} 对、较慢 "
        f"{all_rows['slower']} 对。逐对时延差的中位数为 {_num(delta['median'])} ms，"
        "差值按 EMMA 减固定时长计算。样本年龄按交付时刻减表显样本时刻计算。"
    )
    lag = summary["live_processing_lag_ms"]
    if lag["n"]:
        doc.add_paragraph(
            f"在线轮询处理滞后共 {lag['n']} 次成功观察，中位数 {_num(lag['median'])} ms，"
            f"P95 {_num(lag['p95'])} ms。该指标单列。"
        )
    doc.add_heading("验证设置", 1)
    doc.add_paragraph(
        f"两组使用相同的 {summary['frame_count']} 帧、初始注视目标和扫描配置。"
        f"普通扫描间隔 {summary['scan_ms']:.0f} ms。EMMA 基于固定驾驶员眼点和仪表三维参考点，"
        "编码与眼跳并行，落眼时按已完成比例继续编码。85 ms 是用于配对比较的工程时延，"
        "原五边任务的快照直读没有独立的视觉交付时延记录。"
    )

    doc.add_page_break()
    doc.add_heading("分阶段交付时延", 1)
    _table(
        doc,
        ["阶段", "配对数", "固定中位数 ms", "EMMA 中位数 ms", "EMMA P95 ms"],
        [
            [
                _PHASES[row["phase"]],
                str(row["delta_emma_minus_fixed_ms"]["n"]),
                _num(row["fixed"]["latency_ms"]["median"]),
                _num(row["emma"]["latency_ms"]["median"]),
                _num(row["emma"]["latency_ms"]["p95"]),
            ]
            for phase in _PHASES
            for row in summary["latency"]
            if row["phase"] == phase and row["object_id"] == "ALL"
        ],
    )
    doc.add_paragraph(
        "逐条观察表保留阶段、仪表、初始注视目标、请求时刻、交付时刻、处理帧、"
        "快照序号和失败原因，可复算每组统计。较晚交付时可能已有较新的仪表样本。"
    )
    phase, timeline = _timeline(summary_path.parent)
    if timeline:
        doc.add_heading("持续空速偏差事件时间轴", 1)
        doc.add_paragraph(f"{phase}的首个持续偏差。各时刻从原始表显首次越过阈值起算，单位为 ms。")
        _table(doc, ["模式", "观察请求", "读数交付", "识别", "复查请求", "复查决定"], timeline)
    doc.add_heading("空速识别与复查规则", 1)
    doc.add_paragraph(
        f"监控只消费完成交付的表显 IAS。以采样时有效的目标空速为参照，绝对偏差达到 "
        f"{summary['deviation_kt']:.0f} kt 时，经 {summary['rule_ms']:.0f} ms 判断后登记偏差。"
        "复查优先等待更新的快照再发起观察。表盘零刻度以下的原始值保留在快照，编码按零刻度处理。"
        "短暂事件指持续时间少于一个普通扫描间隔的偏差。"
    )

    doc.add_page_break()
    doc.add_heading("偏差事件结果", 1)
    _table(
        doc,
        ["模式与事件", "事件数", "检出", "漏检", "确认", "识别中位数 ms", "复查中位数 ms"],
        [
            [
                row["mode"].upper()
                + (" 持续" if row["duration_class"] == "sustained" else " 短暂"),
                str(row["episodes"]),
                str(row["detected"]),
                str(row["missed"]),
                str(row["confirmed"]),
                _num(row["detection_delay_ms"]["median"]),
                _num(row["recheck_delay_ms"]["median"]),
            ]
            for row in summary["cognition"]
        ],
    )
    doc.add_paragraph(
        "识别延迟从原始表显越线起算，要求识别在该事件结束前提交。复查延迟从识别提交到"
        "复查决定起算。记录中断或有效读数丢失造成的截尾事件在明细表标示。"
        "当事件数较少时，结果以事件计数作描述。"
    )
    doc.add_heading("工程验收与证据", 1)
    if tests is not None:
        doc.add_paragraph(
            f"代码回归 {tests} 项通过。覆盖阶段切换、暂停、采样间断、未来帧边界和复查样本更新。"
            "完整任务测试对比启用视觉观察前后的引导记录和控制写入目标，结果一致。"
        )
    if not validated:
        doc.add_paragraph(
            "实机主对比仍需要一条包含连续五边航段及原始表显 IAS 的新记录，"
            "并核对采集状态、机模和配置指纹。当前统计支持工程流程与因果关系验证。"
        )
    doc.add_paragraph(f"记录标识  {summary['capture'].get('run_id', '未记录')}")
    doc.add_paragraph(f"原始输入 SHA-256  {summary['frames_sha256']}")
    doc.add_paragraph(f"视觉配置 SHA-256  {summary['vision_configuration_sha256']}")
    doc.add_paragraph(
        "复算文件  visual_observations.csv、airspeed_episodes.csv、vision_summary.json"
    )
    doc.add_paragraph(
        "模型来源  Salvucci，2001，Cognitive Systems Research。\nDOI 10.1016/S1389-0417(00)00015-2"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a Word report from mission vision statistics"
    )
    parser.add_argument("summary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tests-passed", type=int)
    args = parser.parse_args()
    build_report(args.summary, args.output, args.tests_passed)


if __name__ == "__main__":
    main()
