# ruff: noqa: E501
from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

from build_hess_run_word_report import (
    BLACK,
    MUTED,
    NAVY,
    _body,
    _bullet,
    _figure,
    _heading,
    _numbered,
    _remove_paragraph_border,
    _set_run_font,
    _set_style_font,
    _table,
)
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "reports" / "HESS_C172_操纵力到驾驶盘位移模型技术报告.docx"


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _math_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in [
        Path("C:/Windows/Fonts/cambria.ttc"),
        Path("C:/Windows/Fonts/cambria.ttf"),
        Path("C:/Windows/Fonts/times.ttf"),
    ]:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return _font(size)


def _rounded_box(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    title: str,
    detail: str,
    *,
    fill: tuple[int, int, int],
    title_color: tuple[int, int, int] = (255, 255, 255),
    detail_color: tuple[int, int, int] = (255, 255, 255),
) -> None:
    draw.rounded_rectangle(box, radius=22, fill=fill, outline=(210, 218, 229), width=3)
    x1, y1, x2, y2 = box
    title_font = _font(30, bold=True)
    detail_font = _font(22)
    title_bbox = draw.textbbox((0, 0), title, font=title_font)
    detail_bbox = draw.multiline_textbbox((0, 0), detail, font=detail_font, spacing=7, align="center")
    title_x = (x1 + x2 - (title_bbox[2] - title_bbox[0])) / 2
    title_y = y1 + 26
    detail_x = (x1 + x2 - (detail_bbox[2] - detail_bbox[0])) / 2
    detail_y = title_y + 48
    draw.text((title_x, title_y), title, font=title_font, fill=title_color)
    draw.multiline_text((detail_x, detail_y), detail, font=detail_font, fill=detail_color, spacing=7, align="center")


def _arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int]) -> None:
    draw.line((start, end), fill=(47, 84, 150), width=7)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    length = 18
    spread = 0.55
    p1 = (
        end[0] - length * math.cos(angle - spread),
        end[1] - length * math.sin(angle - spread),
    )
    p2 = (
        end[0] - length * math.cos(angle + spread),
        end[1] - length * math.sin(angle + spread),
    )
    draw.polygon([end, p1, p2], fill=(47, 84, 150))


def _draw_hess_architecture(path: Path) -> None:
    canvas = Image.new("RGB", (1600, 760), "white")
    draw = ImageDraw.Draw(canvas)
    title = "HESS俯仰模型及当前仿真接入链路"
    draw.text((70, 34), title, font=_font(42, bold=True), fill=(0, 0, 0))

    boxes = [
        ((60, 180, 315, 405), "跟踪误差", "目标俯仰角\n减实际俯仰角", (31, 55, 86)),
        ((375, 180, 630, 405), "认知策略", "误差通道与趋势通道\n延迟 死区 逻辑混合", (47, 84, 150)),
        ((690, 180, 945, 405), "执行动力学", "本体反馈 内部模型\n神经肌肉二阶环节", (58, 105, 135)),
        ((1005, 180, 1260, 405), "HESS输出", "确定性输出加有色余差\n当前标记为牛顿", (79, 129, 105)),
        ((1320, 180, 1565, 405), "X Plane输入", "固定增益和符号\n归一化俯仰比例", (148, 91, 55)),
    ]
    for box, heading, detail, color in boxes:
        _rounded_box(draw, box, heading, detail, fill=color)
    for index in range(len(boxes) - 1):
        left = boxes[index][0]
        right = boxes[index + 1][0]
        _arrow(draw, (left[2] + 8, 292), (right[0] - 8, 292))

    draw.rounded_rectangle((690, 510, 1565, 690), radius=24, fill=(244, 245, 247), outline=(173, 183, 196), width=3)
    draw.text((730, 538), "当前缺口", font=_font(30, bold=True), fill=(154, 45, 45))
    draw.multiline_text(
        (730, 590),
        "HESS输出力尚未经过驾驶盘惯性 阻尼 摩擦 气动力刚度 配平偏置和机械传动模型\n因此1.5牛限幅属于算法尺度 不能直接解释为塞斯纳驾驶盘上的真实手力",
        font=_font(24),
        fill=(44, 44, 44),
        spacing=10,
    )
    _arrow(draw, (1135, 405), (1135, 500))
    canvas.save(path, quality=95)


def _draw_inceptor_architecture(path: Path) -> None:
    canvas = Image.new("RGB", (1700, 820), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text((70, 34), "建议的操纵力到飞机响应模型", font=_font(42, bold=True), fill=(0, 0, 0))
    labels = [
        ("HESS操纵力", "F_HESS", (31, 55, 86)),
        ("驾驶盘力感动力学", "惯性 阻尼 摩擦\n气动刚度 配平", (47, 84, 150)),
        ("驾驶盘位移", "x_yoke", (58, 105, 135)),
        ("机械传动", "钢索 滑轮 摇臂\n传动比与间隙", (79, 129, 105)),
        ("升降舵偏角", "delta_e", (111, 119, 135)),
        ("飞机俯仰响应", "q theta n_z", (148, 91, 55)),
    ]
    x = 45
    boxes = []
    for heading, detail, color in labels:
        width = 225 if heading not in {"驾驶盘力感动力学", "机械传动"} else 255
        box = (x, 190, x + width, 425)
        boxes.append(box)
        _rounded_box(draw, box, heading, detail, fill=color)
        x += width + 35
    for left, right in zip(boxes, boxes[1:], strict=False):
        _arrow(draw, (left[2] + 5, 307), (right[0] - 5, 307))

    draw.rounded_rectangle((80, 530, 1620, 748), radius=24, fill=(234, 240, 247), outline=(47, 84, 150), width=3)
    draw.text((115, 558), "反馈量决定同一手力产生多大位移", font=_font(31, bold=True), fill=(31, 55, 86))
    draw.multiline_text(
        (115, 616),
        "空速和空气密度决定动压  配平改变零力平衡位置  重量与重心改变所需升降舵和杆力\n摩擦和回差决定起动力与滞环  端部止挡决定最大位移  飞行状态必须作为模型输入而不能只使用固定比例",
        font=_font(25),
        fill=(35, 35, 35),
        spacing=12,
    )
    canvas.save(path, quality=95)


def _draw_force_curves(path: Path) -> None:
    width, height = 1800, 990
    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text((80, 40), "速度与配平对力位移关系的影响", font=_font(44, bold=True), fill=(0, 0, 0))
    left, top, right, bottom = 230, 175, 1710, 820
    for index in range(9):
        x_pixel = left + (right - left) * index / 8
        draw.line((x_pixel, top, x_pixel, bottom), fill=(222, 226, 232), width=2)
    for index in range(7):
        y_pixel = top + (bottom - top) * index / 6
        draw.line((left, y_pixel, right, y_pixel), fill=(222, 226, 232), width=2)
    draw.line((left, (top + bottom) / 2, right, (top + bottom) / 2), fill=(110, 110, 110), width=3)
    draw.line(((left + right) / 2, top, (left + right) / 2, bottom), fill=(110, 110, 110), width=3)

    def curve(value: float, stiffness: float, trim: float, friction: float) -> float:
        return stiffness * (value - trim) + friction * math.tanh(value / 0.035)

    def point(value: float, force: float) -> tuple[float, float]:
        px = left + (value + 1.0) * (right - left) / 2.0
        py = bottom - (force + 3.8) * (bottom - top) / 7.6
        return px, py

    series = [
        (1.45, 0.0, 0.12, (47, 84, 150), "低动压", False),
        (3.05, 0.0, 0.12, (156, 53, 53), "高动压", False),
        (3.05, 0.23, 0.12, (79, 129, 105), "高动压并调整配平", True),
    ]
    for stiffness, trim, friction, color, _label, dashed in series:
        previous = None
        for index in range(241):
            value = -1.0 + 2.0 * index / 240
            current = point(value, curve(value, stiffness, trim, friction))
            if previous is not None and (not dashed or index % 8 < 5):
                draw.line((previous, current), fill=color, width=7)
            previous = current

    draw.text((580, 860), "归一化驾驶盘位移  x / x max", font=_font(27), fill=(35, 35, 35))
    draw.text((40, 470), "相对操纵力", font=_font(27), fill=(35, 35, 35))
    legend_x = 275
    for _stiffness, _trim, _friction, color, label, dashed in series:
        y = 120
        draw.line((legend_x, y, legend_x + 70, y), fill=color, width=7)
        draw.text((legend_x + 82, y - 17), label, font=_font(24), fill=(35, 35, 35))
        legend_x += 390 if dashed else 285
    note = "概念示意  非C172实测数据"
    note_box = draw.textbbox((0, 0), note, font=_font(23))
    draw.text((right - (note_box[2] - note_box[0]), 895), note, font=_font(23), fill=(156, 53, 53))
    canvas.save(path, quality=95)


def _draw_calibration_flow(path: Path) -> None:
    canvas = Image.new("RGB", (1600, 650), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text((70, 34), "重新标定和验证顺序", font=_font(42, bold=True), fill=(0, 0, 0))
    steps = [
        ("一", "地面几何标定", "位移 舵偏角\n中立位 回差 止挡"),
        ("二", "地面力感标定", "起动力 摩擦\n刚度 阻尼 回中"),
        ("三", "分状态试验", "多空速 重量 重心\n襟翼 功率 配平"),
        ("四", "参数辨识", "约束最小二乘\n训练集与验证集"),
        ("五", "软件接入", "影子模式 低权限\nA B对照 全任务"),
    ]
    x = 60
    boxes = []
    for number, heading, detail in steps:
        box = (x, 175, x + 270, 475)
        boxes.append(box)
        draw.rounded_rectangle(box, radius=25, fill=(244, 245, 247), outline=(47, 84, 150), width=4)
        draw.ellipse((x + 93, 195, x + 177, 279), fill=(31, 55, 86))
        number_bbox = draw.textbbox((0, 0), number, font=_font(34, bold=True))
        draw.text((x + 135 - (number_bbox[2] - number_bbox[0]) / 2, 216), number, font=_font(34, bold=True), fill="white")
        heading_bbox = draw.textbbox((0, 0), heading, font=_font(27, bold=True))
        draw.text((x + 135 - (heading_bbox[2] - heading_bbox[0]) / 2, 305), heading, font=_font(27, bold=True), fill=(31, 55, 86))
        detail_bbox = draw.multiline_textbbox((0, 0), detail, font=_font(22), spacing=8, align="center")
        draw.multiline_text((x + 135 - (detail_bbox[2] - detail_bbox[0]) / 2, 357), detail, font=_font(22), fill=(45, 45, 45), spacing=8, align="center")
        x += 315
    for left, right in zip(boxes, boxes[1:], strict=False):
        _arrow(draw, (left[2] + 7, 325), (right[0] - 7, 325))
    draw.text((70, 555), "每一步都保留原始数据 配置标识 飞机状态和软件版本 使标定结论可以复现", font=_font(25), fill=(89, 89, 89))
    canvas.save(path, quality=95)


def _equation(path: Path, expression: str) -> None:
    width, height = 2300, 245
    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    font = _math_font(60)
    box = draw.textbbox((0, 0), expression, font=font)
    x = (width - (box[2] - box[0])) / 2
    y = (height - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), expression, font=font, fill=(0, 0, 0))
    canvas.save(path, quality=98)


def _equation_figure(document: Document, path: Path, alt: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(4)
    paragraph.paragraph_format.space_after = Pt(6)
    shape = paragraph.add_run().add_picture(str(path), width=Inches(6.0))
    shape._inline.docPr.set("descr", alt)
    shape._inline.docPr.set("title", alt)


def _page_break(document: Document) -> None:
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _add_hyperlink(paragraph: Any, text: str, url: str) -> None:
    part = paragraph.part
    relationship_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "2F5496")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(color)
    properties.append(underline)
    text_element = OxmlElement("w:t")
    text_element.text = text
    run.append(properties)
    run.append(text_element)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _configure_document(document: Document) -> None:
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
    _set_style_font(document.styles["Title"], size=24, bold=True, before=0, after=12, line_spacing=1.05)
    _remove_paragraph_border(document.styles["Title"])
    _set_style_font(document.styles["Subtitle"], size=13, color=MUTED, before=0, after=14, line_spacing=1.1)
    _set_style_font(document.styles["Heading 1"], size=15.5, bold=True, before=13, after=7, line_spacing=1.1)
    _set_style_font(document.styles["Heading 2"], size=12.5, bold=True, before=9, after=5, line_spacing=1.1)
    _set_style_font(document.styles["Heading 3"], size=11, bold=True, before=7, after=4, line_spacing=1.1)
    _set_style_font(document.styles["List Bullet"], size=10.5, after=3.5, line_spacing=1.2)
    _set_style_font(document.styles["List Number"], size=10.5, after=3.5, line_spacing=1.2)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    header_run = header.add_run("数字人副驾驶项目  HESS与C172操纵系统模型")
    _set_run_font(header_run, size=8.5, color=MUTED)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer_run = footer.add_run("技术汇报版  第 ")
    _set_run_font(footer_run, size=8.5, color=MUTED)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    suffix = footer.add_run(" 页")
    _set_run_font(suffix, size=8.5, color=MUTED)

    properties = document.core_properties
    properties.title = "HESS C172操纵力到驾驶盘位移模型技术报告"
    properties.subject = "HESS结构驾驶员模型和塞斯纳172机械操纵系统的接口与标定方法"
    properties.keywords = "HESS C172 驾驶盘 操纵力 力感模型 参数辨识 X Plane"
    properties.author = "数字人副驾驶项目组"


def _cover(document: Document) -> None:
    title = document.add_paragraph(style="Title")
    _remove_paragraph_border(title)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(78)
    run = title.add_run("HESS与C172操纵力位移模型技术报告")
    _set_run_font(run, size=21.5, bold=True, color=BLACK)

    subtitle = document.add_paragraph(style="Subtitle")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run("模型说明 现状判断 重新标定与验证方案")
    _set_run_font(run, size=13, color=MUTED)

    document.add_paragraph()
    _table(
        document,
        ["项目", "内容"],
        [
            ("报告对象", "HESS俯仰结构驾驶员模型及Cessna 172驾驶盘力感接口"),
            ("软件基线", "HESS 1.2.0  当前状态 offline shadow only uncalibrated"),
            ("验证平台", "X Plane 11 Laminar C172SP Steam"),
            ("分析依据", "现有G12运行记录 当前代码和配置 C172公开资料"),
            ("报告日期", "2026年9月15日"),
        ],
        [1.35, 5.05],
        font_size=9.8,
    )
    document.add_paragraph()
    summary = document.add_paragraph()
    summary.alignment = WD_ALIGN_PARAGRAPH.CENTER
    summary.paragraph_format.space_before = Pt(24)
    run = summary.add_run("汇报结论")
    _set_run_font(run, size=12, bold=True, color=NAVY)
    summary = document.add_paragraph()
    summary.alignment = WD_ALIGN_PARAGRAPH.CENTER
    summary.paragraph_format.left_indent = Inches(0.45)
    summary.paragraph_format.right_indent = Inches(0.45)
    run = summary.add_run(
        "当前HESS可以生成受限的俯仰操纵量，但模型中的牛顿值尚未建立到C172真实驾驶盘位移的物理对应关系。"
        "下一阶段应增加随动压和配平变化的驾驶盘力感动力学，并通过地面几何标定和分状态试验辨识参数。"
    )
    _set_run_font(run, size=11.5, color=BLACK)
    _page_break(document)


def build(output: Path) -> None:
    assets = output.parent / ".hess_inceptor_assets"
    assets.mkdir(parents=True, exist_ok=True)
    hess_arch = assets / "hess_architecture.png"
    inceptor_arch = assets / "inceptor_architecture.png"
    force_curves = assets / "force_displacement_concept.png"
    calibration_flow = assets / "calibration_flow.png"
    eq_dynamic = assets / "eq_dynamic.png"
    eq_qbar = assets / "eq_qbar.png"
    eq_mapping = assets / "eq_mapping.png"
    eq_state = assets / "eq_state.png"
    eq_hinge = assets / "eq_hinge.png"

    _draw_hess_architecture(hess_arch)
    _draw_inceptor_architecture(inceptor_arch)
    _draw_force_curves(force_curves)
    _draw_calibration_flow(calibration_flow)
    _equation(eq_dynamic, "mₓẍ + cₓẋ + [k₀ + kq q̄](x − xₜᵣᵢₘ) + Ff tanh(ẋ/ε) = Fᴴᴱˢˢ")
    _equation(eq_qbar, "q̄ = ½ ρV²")
    _equation(eq_mapping, "δe = Kxδ x + bδ        upitch = clip(x/xₘₐₓ  −1  1)")
    _equation(eq_state, "ẋ = v        v̇ = {Fᴴᴱˢˢ − cₓv − [k₀ + kq q̄](x − xₜᵣᵢₘ) − Ff tanh(v/ε)} / mₓ")
    _equation(eq_hinge, "He = q̄ Se ce Ch(α  δe  q  δ̇e  δt)")

    document = Document()
    _configure_document(document)
    _cover(document)

    _heading(document, "一 报告结论")
    _body(
        document,
        "现有数据可以证明HESS已经进入俯仰控制计算链，也可以证明控制命令经过权限限制后写入并读回。"
        "但现有数据不能证明HESS本身具有有效且合理的C172操纵能力。主要证据是本次运行的HESS输出力RMS为1.480牛，"
        "最大绝对值达到1.500牛，限幅样本占比为95.73%。控制器大部分时间停留在输出边界，线性调节余量不足，"
        "而最终俯仰指令仍叠加了传统PID前馈。因而较小的飞行误差不能单独归因于HESS。",
    )
    _body(
        document,
        "造成长期限幅的原因不仅可能是HESS内部增益偏大，也可能是单位和接口定义错误。当前实现把HESS输出的牛顿值"
        "直接乘以固定增益，转换为X Plane归一化俯仰输入。该映射没有描述驾驶盘的惯性 阻尼 摩擦 回差 气动力"
        "配平和端部止挡，也没有把驾驶盘位移继续映射到升降舵偏角。",
    )
    _body(
        document,
        "建议把HESS 1.2.0保留为低权限残差控制器，同时增加一个可辨识的驾驶盘力感模型。"
        "在该模型完成标定之前，max pilot output n等参数应解释为算法内部的虚拟力尺度，而不是C172飞行员真实手力。",
        lead="建议决策  ",
    )
    _table(
        document,
        ["判断项", "当前结论", "汇报口径"],
        [
            ("HESS是否接入闭环", "是", "软件链路已形成并有审计字段"),
            ("HESS控制是否已证明有效", "否", "PID参与且HESS长期限幅 无独立对照证据"),
            ("1.5牛是否为C172真实驾驶盘力", "不能认定", "当前为算法限幅 未经真实力位移标定"),
            ("是否需要改进", "需要", "增加力感动力学并重新辨识参数"),
            ("能否立即全权限控制", "不建议", "先影子模式 再分阶段低权限验证"),
        ],
        [1.55, 1.25, 3.65],
        font_size=9.3,
    )
    _figure(document, hess_arch, "图1  HESS俯仰模型及当前仿真接入链路")

    _heading(document, "二 HESS模型的作用和内部结构")
    _heading(document, "HESS模型解决的问题", level=2)
    _body(
        document,
        "HESS在本项目中是一个结构化驾驶员俯仰控制模型。它把目标俯仰角与实际俯仰角之间的误差作为主要输入，"
        "模拟驾驶员对误差的感知 对变化趋势的判断 中枢处理延迟 神经肌肉响应 本体反馈 内部飞机模型和随机余差，"
        "最终输出一个带单位标签的操纵力。它回答的是驾驶员准备施加多大控制作用，而不是飞机驾驶盘会移动多少。",
    )
    _heading(document, "当前计算链", level=2)
    for item in [
        "误差感知  对俯仰误差设置0.10度连续死区，死区外保留超过阈值的部分。",
        "趋势估计  用1.5赫兹低通滤波微分估计误差变化率，再经过0.10秒趋势延迟。",
        "策略选择  误差通道增益ke为1.0，趋势通道增益kedot为0.35，逻辑函数sigma按误差变化率在两者之间连续混合。",
        "中枢延迟  决策输出经过0.18秒固定步长延迟，表示认知处理和动作启动时间。",
        "局部执行  二阶神经肌肉模型的固有频率为10弧度每秒，阻尼比为0.707；本体反馈和内部模型共同修正动作。",
        "驾驶员余差  一阶有色噪声提供可重复的非确定性成分，当前RMS设为0.012牛，随机种子为42。",
        "输出约束  确定性输出与余差相加后限制在正负1.5牛，并记录限幅前输出 限幅量和连续限幅时间。",
    ]:
        _bullet(document, item)
    _body(
        document,
        "这些参数来自论文结构和工程初值，配置文件明确把数值来源标记为engineering initialization，验证状态为"
        "offline shadow only uncalibrated。因此模型结构可以用于研究和可追溯试验，但参数还不能作为真实飞行员或真实飞机的生理与机械常数。",
    )
    _table(
        document,
        ["模块", "主要参数", "物理或行为含义", "当前标定状态"],
        [
            ("感知和延迟", "死区 tau0 tau1", "有限感知阈值和反应迟滞", "工程初值"),
            ("控制策略", "ke kedot sigma", "按误差和误差趋势组织动作", "工程初值"),
            ("内部模型", "k2 T2 alpha m", "驾驶员对飞机响应的主观预测", "未针对C172辨识"),
            ("本体反馈", "k1 T1", "对自身动作和预测响应的局部反馈", "工程初值"),
            ("神经肌肉", "omega n zeta", "手臂和操纵机构动作动态", "通用初始化"),
            ("余差", "RMS 带宽 种子", "驾驶员未建模变化和噪声", "可复现但未实测"),
            ("输出限幅", "正负1.5牛", "保护算法数值并提供健康指标", "不是C172实测手力"),
        ],
        [1.0, 1.3, 2.75, 1.4],
        font_size=8.8,
    )

    _heading(document, "三 C172操纵系统和力位移关系")
    _heading(document, "机械可逆操纵系统", level=2)
    _body(
        document,
        "Cessna 172S公开飞行信息手册说明，副翼 方向舵和升降舵采用常规操纵面，飞行员通过驾驶盘和脚蹬，"
        "经钢索和机械连杆直接操纵，升降舵配有机械配平系统[1]。这类机械可逆系统中，驾驶盘位置通过传动链决定"
        "升降舵偏角，升降舵铰链力矩也会反向传到驾驶盘。驾驶员感到的力会随空速 配平 攻角 过载和机动状态变化。",
    )
    _body(
        document,
        "C172维修资料给出的约30磅加减10磅是升降舵钢索张力的调整范围[2]。它用于保证钢索系统的预紧和传动质量，"
        "不是飞行员手握驾驶盘时的操纵力，不能直接填入HESS的max pilot output n。",
    )
    _figure(document, inceptor_arch, "图2  建议的操纵力到飞机响应模型")

    _heading(document, "固定增益为什么不够", level=2)
    _body(
        document,
        "驾驶盘位移到升降舵偏角主要由几何传动关系决定，在正常工作区间通常可用分段线性模型近似。"
        "操纵力到驾驶盘位移却不是常数比例。地面静止时，气动力接近零，起动力和回中主要来自摩擦 钢索预紧和机构弹性。"
        "飞行中动压增加，升降舵铰链力矩增大，同样的驾驶盘位移通常需要更大的维持力。配平调整后，零手力对应的驾驶盘"
        "中立位置会移动。若只用固定gain ratio per n，就会把这些变化全部压缩到一个常数中。",
    )
    _equation_figure(document, eq_qbar, "动压等于二分之一乘以空气密度乘以速度平方")
    _body(document, "动压随速度平方增长。空速增加一倍，在空气密度不变时动压约增加到四倍，因此气动力贡献不能按固定偏置处理。")
    _equation_figure(document, eq_hinge, "升降舵铰链力矩由动压 舵面几何和铰链力矩系数决定")
    _body(
        document,
        "上式中的铰链力矩系数受攻角 升降舵偏角 俯仰角速度 舵面运动速度和配平片偏角影响。"
        "项目初期不必立即建立完整气动导数模型，可以用随动压变化的等效刚度近似，再由实测数据逐步细化。",
    )
    _figure(document, force_curves, "图3  速度与配平对操纵力位移关系的概念影响  非C172实测数据")

    _heading(document, "四 建议增加的驾驶盘力感模型")
    _heading(document, "最小可用动力学", level=2)
    _body(
        document,
        "建议把驾驶盘前后位移x作为状态，把HESS输出力作为外部作用。模型由等效惯性 粘性阻尼 机械刚度 随动压变化的"
        "气动刚度 配平中立位和光滑库仑摩擦组成。该模型既能表示力改变后位移逐步建立，也能表示松手回中和低速附近的起动力。",
    )
    _equation_figure(document, eq_dynamic, "驾驶盘力感模型的二阶非线性动力学方程")
    _table(
        document,
        ["符号", "名称", "作用", "主要辨识数据"],
        [
            ("m x", "等效惯性", "决定施力后位移加速度和短时响应", "快速阶跃或扫频的力与位移"),
            ("c x", "粘性阻尼", "抑制振荡并决定回中速度", "释放回中和速度相关力"),
            ("k 0", "机械刚度", "描述低动压下机构弹性和回中", "地面慢速往返加载"),
            ("k q", "气动刚度斜率", "使力梯度随动压增加", "多空速定常力位移曲线"),
            ("q bar", "动压", "把空速和空气密度引入模型", "真空速或指示空速 密度"),
            ("x trim", "配平中立位", "表示零手力平衡位置", "配平位置与松手稳态位移"),
            ("F f", "摩擦和起动力", "表示库仑摩擦与低速滞环", "正反向缓慢扫杆"),
            ("epsilon", "平滑速度", "避免摩擦符号函数数值跳变", "数值稳定性和低速拟合"),
        ],
        [0.7, 1.2, 2.4, 2.2],
        font_size=8.8,
    )
    _heading(document, "状态空间实现", level=2)
    _body(
        document,
        "实时计算时选取状态x和v，其中v为驾驶盘位移速度。每个固定控制周期先读取空速 密度和配平位置，"
        "计算有效刚度，再积分位移和速度。到达最大行程时钳位x并消除朝止挡外继续增长的速度，防止数值积分累积。",
    )
    _equation_figure(document, eq_state, "驾驶盘力感模型的一阶状态方程")
    _body(
        document,
        "若后续获得更完整的C172升降舵铰链力矩数据，可以把k q乘动压的等效项替换为显式铰链力矩和机械传动比。"
        "在数据有限阶段，等效刚度模型参数更少，便于辨识，也足以纠正固定增益不随速度和配平变化的问题。",
    )

    _heading(document, "位移到升降舵和仿真输入", level=2)
    _equation_figure(document, eq_mapping, "驾驶盘位移到升降舵偏角和归一化俯仰输入的映射")
    _body(
        document,
        "K x delta和b delta通过地面几何标定获得。x max必须使用目标飞机或目标驾驶盘硬件的有效全行程，"
        "不能用HESS输出限幅倒推。X Plane实际接收的是归一化操纵位置，因此u pitch是进入仿真器的接口量。"
        "如果没有力反馈驾驶盘和力传感器，仿真平台只能合成虚拟力感，不能验证真实飞行员手力。",
    )

    _heading(document, "五 模型与当前HESS 1.2.0的接口")
    _body(
        document,
        "当前HessControlModel中的map pitch函数执行死区 固定增益 符号 偏置 幅值限制和可选速率限制。"
        "建议保留它的显式标定门禁和审计字段，但把固定力到比例映射替换为InceptorFeelModel。"
        "HESS核心仍负责产生驾驶员施力意图，力感模型负责把力转换成驾驶盘运动，机械映射负责产生升降舵和仿真输入。",
    )
    _table(
        document,
        ["控制链位置", "当前实现", "建议实现", "是否保留"],
        [
            ("HESS核心", "误差 趋势 延迟 神经肌肉 余差", "结构不变 重新辨识参数", "保留"),
            ("力输出限幅", "正负1.5牛", "按数据确定软限幅和健康阈值", "调整"),
            ("力到位移", "固定gain ratio per n", "二阶力感动力学", "替换"),
            ("位移到升降舵", "隐含在归一化输入中", "显式几何映射和回差检查", "新增"),
            ("HESS权限", "阶段5%到15%并用2秒斜坡", "标定早期继续使用", "保留"),
            ("残差合成", "传统PID加HESS有界残差", "A B验证期间保留", "阶段性保留"),
            ("最终限制", "幅值限制和每秒0.35速率限制", "继续作为单一末端保护", "保留"),
        ],
        [1.25, 2.05, 2.15, 0.95],
        font_size=8.8,
    )
    _body(
        document,
        "建议的数据流为HESS核心输出不限幅力，经过物理合理的软限幅后进入InceptorFeelModel，得到驾驶盘位移和速度，"
        "再映射为升降舵偏角与归一化俯仰输入。之后才应用阶段权限 残差合成和单一末端限幅。"
        "限幅前力 限幅后力 驾驶盘位移 位移速度 有效刚度 摩擦力 配平中立位 升降舵偏角和最终命令都应写入审计日志。",
    )

    _heading(document, "六 重新标定方案")
    _figure(document, calibration_flow, "图4  重新标定和验证顺序")
    _heading(document, "地面几何标定", level=2)
    for item in [
        "固定飞机构型并解除影响测量的自动配平或稳定增强，记录软件版本和硬件校准状态。",
        "在全前 全后和多个中间位置测量驾驶盘前后行程及升降舵偏角，至少完成三次正向和三次反向慢速扫动。",
        "识别中立位 传动斜率 分段非线性 机械回差和端部止挡。钢索张力只作为维护状态记录，不能当作驾驶盘力。",
    ]:
        _numbered(document, item)
    dynamic_heading = _heading(document, "力感和动态标定", level=2)
    dynamic_heading.paragraph_format.page_break_before = True
    for item in [
        "在驾驶盘上安装双向力传感器和位移传感器，采样率建议不低于100赫兹，并同步记录升降舵偏角。",
        "进行缓慢三角扫杆，获得起动力 摩擦滞环和静态力位移斜率；进行小幅阶跃或多正弦激励，辨识惯性和阻尼。",
        "分别记录松手回中和接近止挡的行为，检查是否存在粘滞 回中偏置或不对称。",
    ]:
        _numbered(document, item)
    _heading(document, "分状态飞行或高保真台架试验", level=2)
    _body(
        document,
        "公开资料没有给出可直接用于本项目的C172全包线驾驶盘手力到位移曲线。NASA对C172进行稳定性和操纵性"
        "飞行试验时使用位置传感器记录操纵量[3]，说明针对具体飞机进行仪器化辨识是可靠做法。"
        "建议在获得合适审批和试验条件后，以稳定配平状态开展小扰动试验。若只能使用X Plane，应明确结果是仿真力感标定，"
        "不是实机认证数据。",
    )
    _table(
        document,
        ["试验维度", "建议水平", "目的"],
        [
            ("空速", "60 70 85 105节附近的安全稳定点", "辨识动压对力梯度的影响"),
            ("重量", "至少轻重两个状态", "覆盖惯性和配平需求变化"),
            ("重心", "允许范围内前后两个代表点", "辨识零力位置和稳态杆力变化"),
            ("襟翼", "收上及着陆代表构型", "覆盖气动和配平变化"),
            ("功率", "巡航 下降 进近代表设置", "区分螺旋桨滑流和姿态影响"),
            ("配平", "每个状态先稳定配平再小扰动", "识别x trim和配平片作用"),
        ],
        [1.0, 2.35, 3.05],
        font_size=9.0,
    )
    _heading(document, "参数辨识方法", level=2)
    _body(
        document,
        "先用地面慢扫数据拟合K x delta b delta x max k 0和F f，再用释放回中与动态激励拟合m x和c x，"
        "最后用多空速稳态数据拟合k q和x trim。参数估计应使用带物理边界的最小二乘或最大似然方法，"
        "例如约束m x c x k 0 k q和F f非负。每个构型的数据按航段切分，避免把同一连续序列同时放入训练集和验证集。",
    )

    _heading(document, "七 验证指标和放行条件")
    _body(
        document,
        "验收必须分为模型拟合 控制品质和全任务安全三层。模型能拟合力位移曲线并不等于闭环控制有效，"
        "而一次任务完成也不能证明参数在其他空速 重量和配平下仍然正确。",
    )
    _table(
        document,
        ["层级", "建议指标", "暂定通过条件", "说明"],
        [
            ("几何映射", "位移到舵偏角残差 回差 中立偏置", "按测量不确定度设限", "先建立实测基线 不预设认证值"),
            ("力感静态", "归一化RMSE 最大残差 单调性", "RMSE不高于10%且无错误反向", "工程暂定值 后续由数据修订"),
            ("力感动态", "相位延迟 回中时间 超调", "验证集与训练集趋势一致", "每个空速和配平均检查"),
            ("HESS健康", "输出限幅占比 连续限幅时间", "低于10%且单次不超过1秒", "沿用当前工程健康阈值"),
            ("跟踪品质", "俯仰误差 过渡超调 振荡", "优于或不劣于PID基线", "同一初始条件和扰动"),
            ("全任务", "滑跑 起飞 巡航 返回 下降 着陆", "完整完成且无人工救援", "至少多次重复并报告失败"),
        ],
        [0.9, 2.1, 1.95, 1.45],
        font_size=8.5,
    )
    _heading(document, "A B对照设计", level=2)
    _body(
        document,
        "至少比较PID单独控制 PID加低权限HESS残差和HESS直接控制三个组。前两组用于判断HESS增量贡献，"
        "第三组只有在前两组稳定且标定健康后才进入。每组使用相同飞机质量 重心 天气 初始位置 航线和仿真器控制响应设置，"
        "并使用多个随机种子重复。汇报均值 标准差 最差值 任务完成率 限幅占比和人工干预次数。",
    )
    _body(
        document,
        "当前建议先在影子模式重放本次误差序列，检查新的力感模型是否把95.73%的长期限幅降到健康范围。"
        "随后按5%至15%权限进行G12 G13和G14分阶段试验。只有当模型拟合和闭环对照同时通过时，"
        "才能把结论从软件接入有效提升为HESS控制有效。",
    )

    _heading(document, "八 需要记录的数据字段")
    _table(
        document,
        ["类别", "字段", "单位或编码", "用途"],
        [
            ("时间", "统一时间戳 控制周期 样本序号", "秒", "同步和时延估计"),
            ("HESS", "误差 误差率 sigma 各内部环节输出", "度 度每秒", "定位增益和延迟来源"),
            ("操纵力", "限幅前力 限幅后力 剪切量", "牛", "限幅健康和单位审计"),
            ("驾驶盘", "位移 速度 加速度 力传感器读数", "米 米每秒 牛", "辨识m c k和摩擦"),
            ("操纵面", "升降舵偏角 配平片偏角", "度", "几何传动和配平效应"),
            ("飞行状态", "空速 密度 动压 攻角 俯仰率 法向过载", "国际单位", "气动力和动态验证"),
            ("构型", "重量 重心 襟翼 功率 配平位置", "值加单位", "分状态建模"),
            ("仿真接口", "归一化请求值 最终值 读回值", "比例", "检查末端限幅和写入一致性"),
            ("配置", "飞机标识 模型版本 标定ID 参数哈希", "文本", "复现和防止错配"),
        ],
        [0.82, 2.55, 1.35, 1.72],
        font_size=8.4,
    )

    _heading(document, "九 风险和实施边界")
    for item in [
        "实机试验风险  操纵面激励会改变飞行姿态。必须由合格试飞人员制定卡片和中止条件，本报告不构成适航或试飞批准。",
        "单位风险  力 角度 行程和归一化比例必须在接口中显式标注。不得把钢索张力 HESS虚拟力和驾驶盘手力混为同一量。",
        "可辨识性风险  只记录最终X Plane输入无法同时辨识HESS内部增益和力感模型。必须记录中间状态并设计有足够激励的试验。",
        "仿真器风险  摇杆响应曲线 稳定性增强 硬件死区和自动配平会改变表观力位移关系，每次运行都要固定并记录。",
        "过拟合风险  单一空速和单次任务得到的参数不能覆盖起飞 巡航 下降和着陆。必须使用独立验证航段和不同构型。",
    ]:
        _bullet(document, item)

    _heading(document, "十 实施建议")
    _body(
        document,
        "第一步在代码中新增InceptorFeelParameters InceptorFeelState和InceptorFeelModel，支持固定步长积分 状态重置"
        "端部止挡 配平输入和完整诊断字段。第二步扩展离线重放工具，在不写入仿真器的情况下联合扫描HESS增益与力感参数。"
        "第三步建立C172标定数据表和版本化标定记录，标定记录必须绑定飞机标识 仿真设置 传感器和软件哈希。"
        "第四步执行PID基线与HESS增量对照，达到模型和控制双重指标后再提高权限。",
    )
    _body(
        document,
        "本次改进的目标不是简单调小HESS增益，而是建立正确的物理接口。增益调小可以暂时减少限幅，却不能解决"
        "同一操纵力在不同空速和配平下对应不同驾驶盘位移的问题。力感模型完成后，HESS内部参数 驾驶盘参数和飞机控制效果"
        "可以分层辨识，运行数据也能回答HESS为什么有效或为什么失效。",
        lead="最终建议  ",
    )

    _heading(document, "参考资料")
    references = [
        (
            "1  Cessna 172S Nav III Information Manual  飞行操纵系统说明",
            "https://cessnaflighttraining.kingschools.com/secure/ccf/ccfppv1/documents/172S_PIM.pdf",
        ),
        (
            "2  Cessna 172 Series Maintenance Manual  Elevator Control System Rigging",
            "https://www.manualslib.com/manual/1637920/Cessna-172-Series-1996.html?page=439",
        ),
        (
            "3  NASA Cessna 172 Stability and Control Flight Test Instrumentation Report",
            "https://ntrs.nasa.gov/citations/19820015371",
        ),
    ]
    for label, url in references:
        paragraph = document.add_paragraph(style="Normal")
        _add_hyperlink(paragraph, label, url)
    _body(
        document,
        "公开资料用于确认C172机械操纵结构 维修张力概念和仪器化辨识方法。"
        "在所查公开资料中未发现可以直接作为本项目参数表使用的C172S全包线驾驶盘手力到位移曲线，"
        "因此报告没有虚构具体手力数值，建议以目标飞机或目标力反馈台架的实测数据完成标定。",
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the HESS C172 inceptor force model Word report")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    build(args.output.resolve())
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
