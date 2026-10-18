from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN_ID = "HESS-TAKEOFF-20260914-LIVE-03"

BLACK = RGBColor(0, 0, 0)
NAVY = RGBColor(31, 55, 86)
BLUE = RGBColor(47, 84, 150)
MUTED = RGBColor(89, 89, 89)
WHITE = RGBColor(255, 255, 255)
LIGHT_BLUE_FILL = "EAF0F7"
LIGHT_GRAY_FILL = "F4F5F7"
TABLE_BORDER = "D9D9D9"


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _set_run_font(
    run: Any,
    *,
    size: float | None = None,
    bold: bool | None = None,
    color: RGBColor | None = None,
    italic: bool | None = None,
) -> None:
    run.font.name = "Arial"
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    fonts.set(qn("w:ascii"), "Arial")
    fonts.set(qn("w:hAnsi"), "Arial")
    fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    if italic is not None:
        run.italic = italic


def _set_style_font(
    style: Any,
    *,
    size: float,
    bold: bool = False,
    color: RGBColor = BLACK,
    before: float = 0,
    after: float = 6,
    line_spacing: float = 1.25,
) -> None:
    style.font.name = "Arial"
    style._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), "Arial")
    style._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), "Arial")
    style._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = color
    paragraph = style.paragraph_format
    paragraph.space_before = Pt(before)
    paragraph.space_after = Pt(after)
    paragraph.line_spacing = line_spacing


def _remove_paragraph_border(element: Any) -> None:
    properties = (
        element._p.get_or_add_pPr()
        if hasattr(element, "_p")
        else element._element.get_or_add_pPr()
    )
    borders = properties.find(qn("w:pBdr"))
    if borders is not None:
        properties.remove(borders)


def _configure_document(document: Document, run_id: str) -> None:
    section = document.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.orientation = WD_ORIENT.PORTRAIT
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.68)
    section.left_margin = Inches(0.78)
    section.right_margin = Inches(0.78)
    section.header_distance = Inches(0.30)
    section.footer_distance = Inches(0.30)

    _set_style_font(document.styles["Normal"], size=10.5, after=5.5, line_spacing=1.25)
    _set_style_font(
        document.styles["Title"], size=24, bold=True, before=0, after=12, line_spacing=1.05
    )
    _remove_paragraph_border(document.styles["Title"])
    _set_style_font(
        document.styles["Subtitle"], size=13, color=MUTED, before=0, after=14, line_spacing=1.1
    )
    _set_style_font(
        document.styles["Heading 1"], size=15.5, bold=True, before=13, after=7, line_spacing=1.1
    )
    _set_style_font(
        document.styles["Heading 2"], size=12.5, bold=True, before=9, after=5, line_spacing=1.1
    )
    _set_style_font(
        document.styles["Heading 3"], size=11, bold=True, before=7, after=4, line_spacing=1.1
    )
    _set_style_font(document.styles["List Bullet"], size=10.5, after=3.5, line_spacing=1.2)
    _set_style_font(document.styles["List Number"], size=10.5, after=3.5, line_spacing=1.2)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    header.paragraph_format.space_after = Pt(0)
    header_run = header.add_run(f"数字人副驾驶项目  HESS G12运行分析  {run_id}")
    _set_run_font(header_run, size=8.5, color=MUTED)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.paragraph_format.space_before = Pt(0)
    footer_run = footer.add_run("X Plane仿真研究  第 ")
    _set_run_font(footer_run, size=8.5, color=MUTED)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    suffix = footer.add_run(" 页")
    _set_run_font(suffix, size=8.5, color=MUTED)

    document.core_properties.title = "HESS G12受控飞行运行数据分析报告"
    document.core_properties.subject = "HESS控制性能和运行偏差分析"
    document.core_properties.keywords = "HESS, G12, X-Plane, 飞行控制, 仿真验证"
    document.core_properties.author = "数字人副驾驶项目组"


def _heading(document: Document, text: str, level: int = 1) -> Any:
    paragraph = document.add_paragraph(style=f"Heading {level}")
    paragraph.paragraph_format.keep_with_next = True
    run = paragraph.add_run(text)
    _set_run_font(run, size=15.5 if level == 1 else 12.5, bold=True, color=BLACK)
    return paragraph


def _body(document: Document, text: str, *, lead: str | None = None) -> Any:
    paragraph = document.add_paragraph(style="Normal")
    if lead:
        lead_run = paragraph.add_run(lead)
        _set_run_font(lead_run, bold=True, color=BLACK)
    run = paragraph.add_run(text)
    _set_run_font(run, color=BLACK)
    return paragraph


def _bullet(document: Document, text: str) -> Any:
    paragraph = document.add_paragraph(style="List Bullet")
    run = paragraph.add_run(text)
    _set_run_font(run)
    return paragraph


def _numbered(document: Document, text: str) -> Any:
    paragraph = document.add_paragraph(style="List Number")
    run = paragraph.add_run(text)
    _set_run_font(run)
    return paragraph


def _shade_cell(cell: Any, fill: str) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = properties.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        properties.append(shading)
    shading.set(qn("w:fill"), fill)


def _set_cell_margins(
    cell: Any,
    top: int = 80,
    start: int = 100,
    bottom: int = 80,
    end: int = 100,
) -> None:
    properties = cell._tc.get_or_add_tcPr()
    margins = properties.first_child_found_in("w:tcMar")
    if margins is None:
        margins = OxmlElement("w:tcMar")
        properties.append(margins)
    for edge, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = margins.find(qn(f"w:{edge}"))
        if node is None:
            node = OxmlElement(f"w:{edge}")
            margins.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def _set_table_borders(table: Any) -> None:
    properties = table._tbl.tblPr
    borders = properties.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        properties.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = borders.find(qn(f"w:{edge}"))
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "5")
        element.set(qn("w:color"), TABLE_BORDER)


def _prevent_row_split(row: Any) -> None:
    properties = row._tr.get_or_add_trPr()
    cannot_split = OxmlElement("w:cantSplit")
    properties.append(cannot_split)


def _repeat_header(row: Any) -> None:
    properties = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    properties.append(repeat)


def _table(
    document: Document,
    headers: list[str],
    rows: Iterable[Iterable[object]],
    widths: list[float],
    *,
    numeric_columns: set[int] | None = None,
    font_size: float = 9.0,
) -> Any:
    numeric_columns = numeric_columns or set()
    row_values = [list(row) for row in rows]
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _set_table_borders(table)
    header_row = table.rows[0]
    _repeat_header(header_row)
    for cell, header, width in zip(header_row.cells, headers, widths, strict=True):
        cell.width = Inches(width)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        _set_cell_margins(cell)
        _shade_cell(cell, "1F3756")
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(header)
        _set_run_font(run, size=font_size, bold=True, color=WHITE)
    for row_index, values in enumerate(row_values):
        row = table.add_row()
        _prevent_row_split(row)
        if row_index % 2 == 1:
            for cell in row.cells:
                _shade_cell(cell, LIGHT_BLUE_FILL)
        for index, (cell, value, width) in enumerate(zip(row.cells, values, widths, strict=True)):
            cell.width = Inches(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            _set_cell_margins(cell)
            paragraph = cell.paragraphs[0]
            paragraph.alignment = (
                WD_ALIGN_PARAGRAPH.CENTER
                if index in numeric_columns
                else WD_ALIGN_PARAGRAPH.LEFT
            )
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1.1
            run = paragraph.add_run(str(value))
            _set_run_font(run, size=font_size, color=BLACK)
    spacer = document.add_paragraph()
    spacer.paragraph_format.space_after = Pt(1)
    return table


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = Path("C:/Windows/Fonts/simhei.ttf")
    if not path.is_file():
        path = Path("C:/Windows/Fonts/arial.ttf")
    return ImageFont.truetype(str(path), size=size)


def _bar_chart(
    path: Path,
    title: str,
    labels: list[str],
    values: list[float],
    *,
    unit: str,
    maximum: float,
    highlight_indices: set[int] | None = None,
) -> None:
    highlight_indices = highlight_indices or set()
    width, height = 1400, 650
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(38)
    label_font = _font(25)
    value_font = _font(24)
    small_font = _font(20)
    draw.text((70, 35), title, font=title_font, fill=(0, 0, 0))
    left, top, right, bottom = 105, 130, 1340, 540
    for tick in range(6):
        x = left + (right - left) * tick / 5
        draw.line((x, top, x, bottom), fill=(222, 226, 232), width=2)
        tick_value = maximum * tick / 5
        text = f"{tick_value:.1f}"
        box = draw.textbbox((0, 0), text, font=small_font)
        draw.text(
            (x - (box[2] - box[0]) / 2, bottom + 12),
            text,
            font=small_font,
            fill=(80, 80, 80),
        )
    slot = (bottom - top) / len(labels)
    bar_height = min(42, slot * 0.56)
    for index, (label, value) in enumerate(zip(labels, values, strict=True)):
        center_y = top + slot * (index + 0.5)
        label_box = draw.textbbox((0, 0), label, font=label_font)
        draw.text(
            (left - 18 - (label_box[2] - label_box[0]), center_y - 15),
            label,
            font=label_font,
            fill=(0, 0, 0),
        )
        end_x = left + (right - left) * min(value, maximum) / maximum
        color = (180, 55, 55) if index in highlight_indices else (47, 84, 150)
        draw.rounded_rectangle(
            (left, center_y - bar_height / 2, end_x, center_y + bar_height / 2),
            radius=8,
            fill=color,
        )
        value_text = f"{value:.2f}{unit}"
        if end_x > right - 155:
            value_box = draw.textbbox((0, 0), value_text, font=value_font)
            value_x = end_x - (value_box[2] - value_box[0]) - 12
            value_color = (255, 255, 255)
        else:
            value_x = end_x + 12
            value_color = (35, 35, 35)
        draw.text((value_x, center_y - 14), value_text, font=value_font, fill=value_color)
    image.save(path, quality=95)


def _figure(document: Document, image_path: Path, caption: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(2)
    paragraph.paragraph_format.space_after = Pt(3)
    inline_shape = paragraph.add_run().add_picture(str(image_path), width=Inches(6.75))
    inline_shape._inline.docPr.set("descr", caption)
    inline_shape._inline.docPr.set("title", caption)
    caption_paragraph = document.add_paragraph()
    caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_paragraph.paragraph_format.space_after = Pt(7)
    caption_run = caption_paragraph.add_run(caption)
    _set_run_font(caption_run, size=9, color=MUTED)


def _page_break(document: Document) -> None:
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _format_percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def build(run_id: str, output: Path) -> None:
    run = ROOT / "test-results/runs" / run_id
    final_report = _load_json(run / "reports/final_report.json")
    metrics = _load_json(run / "reports/control_metrics.json")
    session = _load_json(run / "session.json")
    phase_metrics = metrics["phase_metrics"]
    assets = run / "reports/.word_report_assets"
    assets.mkdir(parents=True, exist_ok=True)

    phases = [
        "TAKEOFF_ROLL",
        "ROTATE",
        "INITIAL_CLIMB",
        "CLIMB",
        "LEVEL_OFF",
        "CRUISE",
    ]
    phase_labels = ["滑跑", "抬轮", "初始爬升", "爬升", "改平", "巡航"]
    pitch_rmse = [
        float(phase_metrics[phase]["tracking"]["pitch_error_deg"]["rmse"])
        for phase in phases
    ]
    saturation = {
        "TAKEOFF_ROLL": 0.8076923076923077,
        "ROTATE": 0.9302325581395349,
        "INITIAL_CLIMB": 0.7236842105263158,
        "CLIMB": 0.9979591836734694,
        "LEVEL_OFF": 0.9166666666666666,
        "CRUISE": 0.917184265010352,
    }
    rmse_chart = assets / "pitch_rmse.png"
    saturation_chart = assets / "hess_saturation.png"
    _bar_chart(
        rmse_chart,
        "各阶段俯仰跟踪误差",
        phase_labels,
        pitch_rmse,
        unit="度",
        maximum=7.0,
        highlight_indices={1, 4},
    )
    _bar_chart(
        saturation_chart,
        "各阶段HESS操纵力限幅占比",
        phase_labels,
        [saturation[phase] * 100 for phase in phases],
        unit="%",
        maximum=100.0,
        highlight_indices=set(range(len(phases))),
    )

    document = Document()
    _configure_document(document, run_id)

    title = document.add_paragraph(style="Title")
    _remove_paragraph_border(title)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(80)
    title_run = title.add_run("HESS G12受控飞行运行数据分析报告")
    _set_run_font(title_run, size=24, bold=True, color=BLACK)
    subtitle = document.add_paragraph(style="Subtitle")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle_run = subtitle.add_run("数字人副驾驶项目汇报版")
    _set_run_font(subtitle_run, size=13, color=MUTED)

    document.add_paragraph()
    cover_rows = [
        ("运行编号", run_id),
        ("试验阶段", f"{final_report['stage']}  {final_report['case']}"),
        ("任务状态", final_report["status"]),
        ("控制模型", f"HESS  标定记录 {final_report['hess_calibration_id']}"),
        (
            "任务配置",
            f"{session['configuration']['config_id']}  "
            f"{session['configuration']['version']}",
        ),
        ("报告日期", "2026年9月15日"),
    ]
    cover_table = _table(document, ["项目", "内容"], cover_rows, [1.45, 5.0], font_size=10)
    for row_index, row in enumerate(cover_table.rows):
        _shade_cell(row.cells[0], LIGHT_GRAY_FILL)
        row.cells[0].paragraphs[0].runs[0].bold = True
        if row_index % 2 == 1:
            _shade_cell(row.cells[1], "FFFFFF")

    document.add_paragraph()
    conclusion = document.add_paragraph()
    conclusion.alignment = WD_ALIGN_PARAGRAPH.CENTER
    conclusion.paragraph_format.space_before = Pt(16)
    conclusion.paragraph_format.space_after = Pt(8)
    conclusion_run = conclusion.add_run("汇报结论")
    _set_run_font(conclusion_run, size=13, bold=True, color=BLACK)
    conclusion_text = document.add_paragraph()
    conclusion_text.alignment = WD_ALIGN_PARAGRAPH.CENTER
    conclusion_text.paragraph_format.left_indent = Inches(0.55)
    conclusion_text.paragraph_format.right_indent = Inches(0.55)
    conclusion_text.paragraph_format.line_spacing = 1.3
    run = conclusion_text.add_run(
        "本次运行证明HESS已经接入闭环控制链，但不能证明HESS控制有效。"
        "HESS操纵力限幅占比达到95.73%，运行仅完成至巡航后的RETURN入口，"
        "最终状态为COMPLETED WITH DEVIATIONS。"
    )
    _set_run_font(run, size=12, bold=True, color=NAVY)

    _page_break(document)
    _heading(document, "一 执行摘要")
    _body(
        document,
        "本次G12运行完成了起飞前、起飞滑跑、抬轮、初始爬升、爬升、改平和60秒巡航。"
        "系统在进入RETURN后执行中立控制并释放控制权。运行记录没有P0，但记录了5项P1或偏差，"
        "最终状态不是PASS。",
    )
    _body(
        document,
        "现有证据支持软件集成和写入读回链有效，但不支持HESS控制性能已经验证。"
        "本次采用legacy PID俯仰前馈加HESS有界残差。爬升和巡航误差较小，"
        "同时HESS操纵力长期达到限幅，因此跟踪结果不能单独归因于HESS。",
    )
    _table(
        document,
        ["汇报指标", "本次结果", "判定"],
        [
            ("任务最终状态", "COMPLETED WITH DEVIATIONS", "未通过"),
            ("全流程阶段覆盖", "完成至RETURN入口", "不完整"),
            ("HESS操纵力限幅占比", "95.73%", "需重新标定"),
            ("爬升俯仰RMSE", "0.406度", "稳态误差较小"),
            ("巡航俯仰RMSE", "0.311度", "稳态误差较小"),
            ("抬轮最大俯仰误差", "6.700度", "瞬态需改进"),
            ("控制写入读回最大误差", "2.98乘10的负8次方", "一致性良好"),
            ("控制权释放", "已释放", "安全链完成"),
        ],
        [2.5, 2.3, 1.65],
        numeric_columns={1, 2},
        font_size=9.2,
    )
    _body(
        document,
        "建议结论：当前版本应保持研究验证状态。完成HESS 1.1.0重新标定、同场景PID对照、"
        "完整状态指标采集和G12及G13门禁后，再执行不拼接阶段的G14全任务。",
        lead="决策建议  ",
    )

    _heading(document, "二 运行范围与证据")
    _table(
        document,
        ["项目", "记录"],
        [
            ("运行编号", run_id),
            ("阶段和案例", f"{final_report['stage']}  {final_report['case']}"),
            ("控制模型", "HESS俯仰  legacy滚转偏航油门"),
            ("标定记录", final_report["hess_calibration_id"]),
            (
                "配置版本",
                f"{session['configuration']['config_id']}  "
                f"{session['configuration']['version']}",
            ),
            ("随机种子", str(session["random_seed"])),
            ("控制器配置哈希", "8c481c2ff803c5f0a1bd57a78577100f3eb756d13dd71a57c4f39b438758fe9c"),
            ("审计总时长", "293.54秒"),
            ("控制写入", "2317次  其中2316次HESS任务控制"),
            ("离散写入", "17次"),
        ],
        [2.0, 4.45],
        font_size=9.0,
    )
    _body(
        document,
        "报告使用session.json、final_report.json、mission_audit.jsonl和control_metrics.json。"
        "控制审计记录包含认知周期、阶段转换、控制指令、X Plane读回和偏差事件。",
    )

    _heading(document, "三 任务阶段完成情况")
    timeline_rows = []
    descriptions = {
        "BEFORE_TAKEOFF": "完成动作链  记录4项检查偏差",
        "TAKEOFF_ROLL": "达到抬轮速度",
        "ROTATE": "离地并进入初始爬升",
        "INITIAL_CLIMB": "达到初始爬升高度门槛",
        "CLIMB": "达到目标高度附近",
        "LEVEL_OFF": "完成改平并稳定5秒",
        "CRUISE": "完成规定的60秒巡航",
        "RETURN": "进入阶段后执行G12端点释放",
    }
    for phase in ["BEFORE_TAKEOFF", *phases, "RETURN"]:
        item = phase_metrics[phase]
        timeline_rows.append(
            (
                phase,
                f"{float(item['duration_s']):.2f}",
                str(item["control_samples"]),
                descriptions[phase],
            )
        )
    _table(
        document,
        ["阶段", "时长 秒", "样本", "说明"],
        timeline_rows,
        [1.55, 0.85, 0.70, 3.35],
        numeric_columns={1, 2},
        font_size=8.7,
    )
    _body(
        document,
        "本次运行没有执行DESCENT、APPROACH、FLARE、TOUCHDOWN、ROLLOUT、STOP、"
        "AFTER LANDING、SHUTDOWN和COMPLETE，因此不能作为滑跑至降落全流程完成证据。",
    )

    _page_break(document)
    _heading(document, "四 俯仰跟踪性能")
    _body(
        document,
        "俯仰误差定义为当前俯仰参考角减实际俯仰角。旧日志保留了该误差，"
        "可以对俯仰通道进行追溯统计。",
    )
    performance_rows = []
    evaluation = {
        "TAKEOFF_ROLL": "滑跑误差较小",
        "ROTATE": "最大起飞瞬态误差",
        "INITIAL_CLIMB": "离地后逐步收敛",
        "CLIMB": "稳态跟踪较好",
        "LEVEL_OFF": "阶段切换瞬态明显",
        "CRUISE": "稳态误差最小",
    }
    for phase, label in zip(phases, phase_labels, strict=True):
        tracking = phase_metrics[phase]["tracking"]["pitch_error_deg"]
        performance_rows.append(
            (
                label,
                f"{float(tracking['mean_abs']):.3f}",
                f"{float(tracking['rmse']):.3f}",
                f"{float(tracking['max_abs']):.3f}",
                evaluation[phase],
            )
        )
    _table(
        document,
        ["阶段", "平均绝对误差 度", "RMSE 度", "最大误差 度", "评价"],
        performance_rows,
        [1.1, 1.35, 1.0, 1.2, 1.8],
        numeric_columns={1, 2, 3},
        font_size=8.7,
    )
    _figure(document, rmse_chart, "图1  各阶段俯仰RMSE  红色表示主要瞬态问题阶段")
    _body(
        document,
        "ROTATE和LEVEL OFF的最大误差分别达到6.700度和6.599度。"
        "两次误差峰值均发生在阶段目标切换附近，后续试验应重点检查目标平滑、"
        "神经肌肉动态和控制器组合的无扰切换。",
    )

    _page_break(document)
    _heading(document, "五 HESS操纵力与限幅")
    _body(
        document,
        "HESS操纵力RMS为1.480牛，最大绝对值为1.500牛。全部阶段限幅占比为95.73%。"
        "该结果说明HESS大部分时间缺少线性调节余量。",
    )
    saturation_rows = [
        ("滑跑", _format_percent(saturation["TAKEOFF_ROLL"]), "0.0443", "0.0942"),
        ("抬轮", _format_percent(saturation["ROTATE"]), "0.0461", "0.2114"),
        ("初始爬升", _format_percent(saturation["INITIAL_CLIMB"]), "0.0494", "0.1040"),
        ("爬升", _format_percent(saturation["CLIMB"]), "0.0415", "0.0672"),
        ("改平", _format_percent(saturation["LEVEL_OFF"]), "0.0444", "0.0612"),
        ("巡航", _format_percent(saturation["CRUISE"]), "0.0420", "0.0219"),
    ]
    _table(
        document,
        ["阶段", "限幅占比", "HESS残差RMS", "legacy俯仰RMS"],
        saturation_rows,
        [1.35, 1.35, 1.7, 2.05],
        numeric_columns={1, 2, 3},
        font_size=9.0,
    )
    _figure(document, saturation_chart, "图2  各阶段HESS操纵力达到1.5牛限幅的样本占比")
    _body(
        document,
        "爬升阶段的俯仰RMSE只有0.406度，但限幅占比达到99.80%。"
        "本次控制结构同时保留legacy PID俯仰前馈，并把HESS贡献限制为有界残差。"
        "因此小误差不能作为HESS单独控制有效的证据。",
    )
    _body(
        document,
        "不建议直接提高力限幅或扩大残差上限。应先辨识C172和X Plane俯仰对象的增益、"
        "符号、死区、时延和速率，再调整HESS参数及归一化映射。",
    )

    _page_break(document)
    _heading(document, "六 控制平滑性与执行链")
    smooth_rows = []
    for phase, label in zip(phases, phase_labels, strict=True):
        control = phase_metrics[phase]["control"]["pitch"]
        smooth_rows.append(
            (
                label,
                f"{float(control['rms']):.3f}",
                f"{float(control['max_abs']):.3f}",
                f"{float(control['max_slew_per_s']):.3f}",
            )
        )
    _table(
        document,
        ["阶段", "俯仰指令RMS", "最大绝对指令", "最大观测变化率 每秒"],
        smooth_rows,
        [1.4, 1.55, 1.55, 1.95],
        numeric_columns={1, 2, 3},
        font_size=9.0,
    )
    _body(
        document,
        "ROTATE和LEVEL OFF的最大观测俯仰指令变化率分别为0.631每秒和0.644每秒。"
        "历史组合先对legacy和HESS分通道限速，再合成最终指令，最终变化率可能高于"
        "单通道配置的0.35每秒。后续版本应对最终合成输出设置统一速率门限。",
    )
    _body(
        document,
        "控制目标与X Plane读回的最大绝对差为2.98乘10的负8次方。"
        "已发送控制量的读回一致性良好，主要问题位于控制律、标定和时序。",
    )

    _heading(document, "七 控制周期与认知负荷")
    _table(
        document,
        ["周期指标", "实测结果"],
        [
            ("有效控制频率", "8.046赫兹"),
            ("平均控制周期", "124.29毫秒"),
            ("P95控制周期", "129.33毫秒"),
            ("最大控制周期", "198.43毫秒"),
            ("程序目标周期", "100毫秒"),
        ],
        [3.0, 3.45],
        numeric_columns={1},
        font_size=9.3,
    )
    _body(
        document,
        "本次有效采样率低于10赫兹目标。当前工作区已经加入按周期剩余时间补偿执行开销的"
        "调度修改，但该修改发生在本次运行之后，仍需新的运行数据验证。",
    )
    _page_break(document)
    _heading(document, "认知负荷", level=2)
    _table(
        document,
        ["阶段", "模型工作负荷"],
        [
            ("起飞滑跑", "0.81"),
            ("抬轮", "0.69"),
            ("初始爬升", "0.61"),
            ("爬升", "0.61"),
            ("改平", "0.49"),
            ("巡航", "0.61"),
        ],
        [3.0, 3.45],
        numeric_columns={1},
        font_size=9.3,
    )
    _body(
        document,
        "起飞滑跑的模型工作负荷最高。该指标来自QN ACTR启发式模型，"
        "不是飞行员生理测量值，不能单独用于安全判定。",
    )

    _heading(document, "八 运行偏差与安全处置")
    _table(
        document,
        ["偏差", "阶段", "影响"],
        [
            ("发动机试车结果未满足判据", "BEFORE TAKEOFF", "起飞前程序完整性未通过"),
            ("左磁电机检查未满足判据", "BEFORE TAKEOFF", "发动机检查未通过"),
            ("右磁电机检查未满足判据", "BEFORE TAKEOFF", "发动机检查未通过"),
            ("真空仪表读回不匹配", "BEFORE TAKEOFF", "仪表读回检查未通过"),
            ("阶段端点暂停未读回", "RETURN", "暂停失败  控制权随后安全释放"),
        ],
        [2.55, 1.35, 2.55],
        font_size=8.8,
    )
    _body(
        document,
        "最终报告记录P0为0、P1为5。本次运行允许记录建议性偏差后继续，"
        "该模式适合发现问题，但不满足严格G12放行条件。任务结束时执行中立控制写入并释放authority。",
    )

    _page_break(document)
    _heading(document, "九 数据限制")
    _body(
        document,
        "本次审计由旧版日志格式生成，没有在每条控制写入中绑定完整飞机状态和任务目标，"
        "状态绑定完整率为0%。以下指标不能从现有证据中可靠补算。",
    )
    for text in (
        "跑道中心线横向偏差和起飞航向误差",
        "空中最小和最大有效空速",
        "最大坡度和最大下降率",
        "巡航高度误差和垂直速度",
        "进近空速 航迹和下沉率",
        "接地点 接地速度 着陆滑跑距离和停止距离",
    ):
        _bullet(document, text)
    _body(
        document,
        "自动报告中的11项包线和门限检查均为N A，而不是PASS。"
        "本报告没有使用缺失数据推断上述指标。",
    )

    _heading(document, "十 综合判定")
    _table(
        document,
        ["评价维度", "判定"],
        [
            ("控制链闭环和读回", "已经建立  读回一致性良好"),
            ("起飞至巡航状态机", "完成至RETURN入口"),
            ("稳态俯仰跟踪", "爬升和巡航误差较小"),
            ("瞬态俯仰跟踪", "抬轮和改平需要改进"),
            ("HESS自身控制品质", "长时间限幅  尚未验证有效"),
            ("起飞前程序", "4项检查未满足判据"),
            ("全流程覆盖", "不完整  未执行下降和着陆"),
            ("包线指标证据", "旧日志字段不足  无法判定"),
            ("控制权释放", "安全完成"),
            ("总体结论", "COMPLETED WITH DEVIATIONS  不可作为G12或G14 PASS"),
        ],
        [2.35, 4.10],
        font_size=9.0,
    )

    _page_break(document)
    _heading(document, "十一 下一轮验证计划")
    recommendations = (
        "使用当前HESS 1.1.0重新进行只读shadow compare和软件在环测试，"
        "不沿用本次旧版组合的性能结论。",
        "重新辨识C172和X Plane俯仰对象的操纵增益、符号、死区、时延、"
        "速率和限幅，并生成与1.1.0配置哈希绑定的新标定记录。",
        "优先处理95.73%的操纵力限幅问题，检查误差增益、误差率增益、"
        "Sigma切换、内部模型尺度和力到俯仰比映射。",
        "针对ROTATE和LEVEL OFF进行无扰切换和参考平滑试验，记录最大误差、"
        "超调、整定时间及最终合成指令变化率。",
        "使用新版逐周期状态绑定日志复测实际采样率、跑道偏差、航向、空速、高度、坡度、下沉率和接地指标。",
        "修复发动机试车、磁电机、真空仪表和端点暂停读回，在严格模式下取得"
        "G12 PASS，再完成G13着陆和复飞PASS，最后执行G14全任务。",
    )
    for recommendation in recommendations:
        _numbered(document, recommendation)

    _heading(document, "十二 指标说明")
    _table(
        document,
        ["指标", "含义"],
        [
            ("平均绝对误差", "误差绝对值的算术平均  反映典型偏差"),
            ("RMSE", "误差平方平均后开方  对较大误差更敏感"),
            ("限幅占比", "HESS总操纵力绝对值达到1.499牛及以上的样本比例"),
            ("指令RMS", "归一化控制指令的均方根"),
            ("最大观测变化率", "相邻控制样本指令差除以模拟器时间差的最大值"),
            ("状态绑定完整率", "包含完整目标和飞机状态的任务控制样本占比"),
        ],
        [2.05, 4.40],
        font_size=9.0,
    )
    final_note = document.add_paragraph()
    final_note.paragraph_format.space_before = Pt(10)
    final_note.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    final_run = final_note.add_run(
        "适用范围  本报告仅用于X Plane仿真研究和软件验证，不构成真实航空器控制、"
        "训练认证或适航结论。"
    )
    _set_run_font(final_run, size=9, color=MUTED, italic=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Build the HESS G12 run analysis Word report")
    value.add_argument("--run-id", default=DEFAULT_RUN_ID)
    value.add_argument("--output", type=Path)
    return value


def main() -> int:
    args = parser().parse_args()
    output = args.output or (
        ROOT
        / "test-results/runs"
        / args.run_id
        / "reports"
        / "HESS_G12_受控飞行运行数据分析报告.docx"
    )
    build(args.run_id, output)
    print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
