# ruff: noqa: E501
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from build_hess_run_word_report import (
    BLACK,
    MUTED,
    NAVY,
    _configure_document,
    _figure,
    _heading,
    _page_break,
    _set_run_font,
    _table,
)
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "docs/reports/数字人项目操纵模型建模技术路线与调研汇总.md"
DEFAULT_OUTPUT = ROOT / "docs/reports/数字人项目操纵模型建模技术路线与调研汇总报告.docx"
LATEST_METRICS = (
    ROOT
    / "test-results/runs/HESS-FORCE3-FULL-20260915-LIVE-01/reports/control_metrics.json"
)


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        Path("C:/Windows/Fonts/msyhbd.ttc") if bold else Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf") if bold else Path("C:/Windows/Fonts/arial.ttf"),
    )
    path = next((candidate for candidate in candidates if candidate.is_file()), candidates[-1])
    return ImageFont.truetype(str(path), size=size)


def _rounded_box(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int, int, int],
    text: str,
    *,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int],
    text_color: tuple[int, int, int],
    font: ImageFont.FreeTypeFont,
) -> None:
    draw.rounded_rectangle(xy, radius=22, fill=fill, outline=outline, width=3)
    box = draw.multiline_textbbox((0, 0), text, font=font, align="center", spacing=5)
    x = (xy[0] + xy[2] - (box[2] - box[0])) / 2
    y = (xy[1] + xy[3] - (box[3] - box[1])) / 2
    draw.multiline_text((x, y), text, font=font, fill=text_color, align="center", spacing=5)


def _arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int]) -> None:
    draw.line((start, end), fill=(70, 83, 98), width=5)
    x, y = end
    draw.polygon([(x, y), (x - 15, y - 9), (x - 15, y + 9)], fill=(70, 83, 98))


def _architecture_chart(path: Path) -> None:
    image = Image.new("RGB", (1680, 720), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(38, bold=True)
    box_font = _font(26, bold=True)
    sub_font = _font(20)
    draw.text((65, 36), "推荐的认知到操纵闭环", font=title_font, fill=(0, 0, 0))
    labels = [
        ("认知与任务", "SOP  规则  目标"),
        ("HESS 驾驶员", "感知  延迟  策略"),
        ("操纵装置力感", "惯性  阻尼  刚度"),
        ("几何与飞机接口", "位移  舵偏  DataRef"),
        ("安全执行链", "权限  包线  读回"),
    ]
    x_positions = [55, 380, 705, 1030, 1355]
    fills = [(234, 240, 247), (224, 235, 247), (237, 241, 244), (224, 235, 247), (234, 240, 247)]
    for index, ((title, subtitle), x, fill) in enumerate(zip(labels, x_positions, fills, strict=True)):
        _rounded_box(
            draw,
            (x, 175, x + 270, 360),
            title,
            fill=fill,
            outline=(47, 84, 150),
            text_color=(20, 35, 55),
            font=box_font,
        )
        sub_box = draw.textbbox((0, 0), subtitle, font=sub_font)
        draw.text((x + 135 - (sub_box[2] - sub_box[0]) / 2, 385), subtitle, font=sub_font, fill=(70, 70, 70))
        if index < len(labels) - 1:
            _arrow(draw, (x + 275, 268), (x_positions[index + 1] - 12, 268))
    draw.line((1185, 475, 1185, 590, 190, 590), fill=(47, 84, 150), width=4)
    draw.polygon([(190, 590), (207, 580), (207, 600)], fill=(47, 84, 150))
    draw.text((480, 535), "AircraftStateSnapshot 和读回状态形成闭环反馈", font=_font(24), fill=(47, 84, 150))
    draw.text((65, 655), "每个接口同时携带单位  时间  身份  版本  标定记录和有效性状态", font=_font(22), fill=(80, 80, 80))
    image.save(path, quality=95)


def _metrics_chart(path: Path) -> None:
    metrics = json.loads(LATEST_METRICS.read_text(encoding="utf-8"))
    phase_metrics = metrics["phase_metrics"]
    phases = ["ROTATE", "CLIMB", "CRUISE", "DESCENT", "APPROACH", "FLARE", "TOUCHDOWN"]
    labels = ["抬轮", "爬升", "巡航", "下降", "进近", "拉平", "接地"]
    values = [
        float(phase_metrics[phase]["tracking"]["pitch_error_deg"]["rmse"])
        for phase in phases
    ]
    image = Image.new("RGB", (1500, 690), "white")
    draw = ImageDraw.Draw(image)
    draw.text((65, 30), "最新全流程运行俯仰跟踪误差", font=_font(38, bold=True), fill=(0, 0, 0))
    left, top, right, bottom = 110, 120, 1430, 555
    maximum = 6.0
    for tick in range(7):
        y = bottom - tick / 6 * (bottom - top)
        draw.line((left, y, right, y), fill=(225, 228, 232), width=2)
        draw.text((45, y - 12), str(tick), font=_font(19), fill=(75, 75, 75))
    slot = (right - left) / len(phases)
    for index, (label, value) in enumerate(zip(labels, values, strict=True)):
        x0 = left + slot * index + slot * 0.22
        x1 = left + slot * (index + 1) - slot * 0.22
        y0 = bottom - value / maximum * (bottom - top)
        color = (176, 57, 57) if value >= 3.0 else (47, 84, 150)
        draw.rounded_rectangle((x0, y0, x1, bottom), radius=7, fill=color)
        value_text = f"{value:.2f}"
        box = draw.textbbox((0, 0), value_text, font=_font(20, bold=True))
        draw.text(((x0 + x1 - (box[2] - box[0])) / 2, y0 - 30), value_text, font=_font(20, bold=True), fill=(45, 45, 45))
        label_box = draw.textbbox((0, 0), label, font=_font(22))
        draw.text(((x0 + x1 - (label_box[2] - label_box[0])) / 2, bottom + 18), label, font=_font(22), fill=(35, 35, 35))
    draw.text((28, 315), "RMSE  deg", font=_font(20), fill=(65, 65, 65))
    draw.text((65, 635), "数据来源  HESS-FORCE3-FULL-20260915-LIVE-01  红色表示 RMSE 不低于 3 deg", font=_font(20), fill=(80, 80, 80))
    image.save(path, quality=95)


def _add_hyperlink(paragraph: Any, text: str, url: str) -> None:
    part = paragraph.part
    relation_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relation_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "2F5496")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:ascii"), "Arial")
    fonts.set(qn("w:hAnsi"), "Arial")
    fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    properties.extend([fonts, color, underline])
    text_element = OxmlElement("w:t")
    text_element.text = text
    run.extend([properties, text_element])
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


INLINE_PATTERN = re.compile(r"(`[^`]+`|\[[^\]]+\]\(https?://[^)]+\)|https?://\S+)")


def _add_rich_text(paragraph: Any, text: str, *, size: float = 10.5) -> None:
    cursor = 0
    for match in INLINE_PATTERN.finditer(text):
        if match.start() > cursor:
            run = paragraph.add_run(text[cursor : match.start()])
            _set_run_font(run, size=size, color=BLACK)
        token = match.group(0)
        if token.startswith("`"):
            run = paragraph.add_run(token[1:-1])
            _set_run_font(run, size=size - 0.4, color=NAVY)
            run.font.name = "Consolas"
            run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), "Consolas")
            run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), "Consolas")
        elif token.startswith("["):
            label, url = re.match(r"\[([^\]]+)\]\((https?://[^)]+)\)", token).groups()
            _add_hyperlink(paragraph, label, url)
        else:
            clean_url = token.rstrip(".,;，。；")
            suffix = token[len(clean_url) :]
            _add_hyperlink(paragraph, clean_url, clean_url)
            if suffix:
                run = paragraph.add_run(suffix)
                _set_run_font(run, size=size, color=BLACK)
        cursor = match.end()
    if cursor < len(text):
        run = paragraph.add_run(text[cursor:])
        _set_run_font(run, size=size, color=BLACK)


def _add_paragraph(document: Document, text: str, style: str = "Normal") -> Any:
    paragraph = document.add_paragraph(style=style)
    _add_rich_text(paragraph, text)
    return paragraph


def _split_table_row(line: str) -> list[str]:
    return [
        re.sub(r"`([^`]+)`", r"\1", cell.strip())
        for cell in line.strip().strip("|").split("|")
    ]


def _table_widths(headers: list[str], rows: list[list[str]]) -> list[float]:
    lengths: list[float] = []
    for index, header in enumerate(headers):
        values = [header] + [row[index] for row in rows if index < len(row)]
        maximum = max(len(value) for value in values)
        lengths.append(max(7.0, min(30.0, maximum * 0.86)))
    total = sum(lengths)
    widths = [6.72 * length / total for length in lengths]
    widths = [max(0.75, min(3.25, width)) for width in widths]
    scale = 6.72 / sum(widths)
    return [round(width * scale, 2) for width in widths]


def _is_separator(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def _clean_heading(text: str) -> str:
    return text.replace("：", " ").replace(":", " ").strip()


def _parse_markdown(document: Document, source: str, assets: Path) -> None:
    lines = source.splitlines()
    in_code = False
    code_lines: list[str] = []
    first_title_seen = False
    metadata_lines_to_skip = 0
    index = 0
    while index < len(lines):
        raw = lines[index]
        line = raw.rstrip()
        if line.startswith("```"):
            if not in_code:
                in_code = True
                code_lines = []
            else:
                paragraph = document.add_paragraph()
                paragraph.paragraph_format.left_indent = Inches(0.32)
                paragraph.paragraph_format.right_indent = Inches(0.18)
                paragraph.paragraph_format.space_before = Pt(3)
                paragraph.paragraph_format.space_after = Pt(7)
                paragraph.paragraph_format.line_spacing = 1.05
                run = paragraph.add_run("\n".join(code_lines))
                run.font.name = "Consolas"
                run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), "Consolas")
                run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), "Consolas")
                run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
                run.font.size = Pt(8.7)
                run.font.color.rgb = RGBColor(40, 40, 40)
                in_code = False
            index += 1
            continue
        if in_code:
            code_lines.append(line)
            index += 1
            continue
        if not line.strip():
            index += 1
            continue
        if metadata_lines_to_skip:
            metadata_lines_to_skip -= 1
            index += 1
            continue
        if line.startswith("# ") and not first_title_seen:
            first_title_seen = True
            metadata_lines_to_skip = 2
            index += 1
            continue
        if line.startswith("## "):
            heading_text = _clean_heading(line[3:])
            _heading(document, heading_text, 1)
            if heading_text == "五 推荐目标架构":
                _figure(document, assets / "architecture.png", "图1  推荐的认知到操纵闭环")
            index += 1
            continue
        if line.startswith("### "):
            heading_text = _clean_heading(line[4:])
            if heading_text == "七点四 建议试验矩阵":
                _page_break(document)
            _heading(document, heading_text, 2)
            if heading_text == "三点四 最新运行证据":
                _figure(document, assets / "latest_pitch_rmse.png", "图2  最新全流程运行的主要阶段俯仰误差")
            index += 1
            continue
        if line.startswith("#### "):
            _heading(document, _clean_heading(line[5:]), 3)
            index += 1
            continue
        if line.startswith("|") and index + 1 < len(lines) and _is_separator(lines[index + 1]):
            headers = _split_table_row(line)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                row = _split_table_row(lines[index])
                if len(row) == len(headers):
                    rows.append(row)
                index += 1
            numeric = {
                column
                for column, header in enumerate(headers)
                if any(term in header for term in ("状态", "单位", "结果", "指标", "阶段"))
                and len(headers) <= 3
            }
            _table(
                document,
                headers,
                rows,
                _table_widths(headers, rows),
                numeric_columns=numeric,
                font_size=8.6 if len(headers) >= 4 else 9.0,
            )
            continue
        number_match = re.match(r"^(\d+)\.\s+(.*)$", line)
        if number_match:
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.left_indent = Inches(0.26)
            paragraph.paragraph_format.first_line_indent = Inches(-0.22)
            _add_rich_text(paragraph, f"{number_match.group(1)}. {number_match.group(2)}")
            index += 1
            continue
        if line.startswith("- "):
            paragraph = document.add_paragraph(style="List Bullet")
            _add_rich_text(paragraph, line[2:])
            index += 1
            continue
        paragraph_parts = [line.strip()]
        index += 1
        while index < len(lines):
            candidate = lines[index].strip()
            if not candidate:
                break
            if candidate.startswith(("#", "|", "```", "- ")) or re.match(r"^\d+\.\s+", candidate):
                break
            paragraph_parts.append(candidate)
            index += 1
        _add_paragraph(document, " ".join(paragraph_parts))


def _add_cover(document: Document, source: str) -> None:
    lines = [line.strip() for line in source.splitlines() if line.strip()]
    title_text = lines[0].removeprefix("# ")
    subtitle_text = lines[1]
    version_text = lines[2]
    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(95)
    title_run = title.add_run(title_text)
    _set_run_font(title_run, size=25, bold=True, color=BLACK)
    subtitle = document.add_paragraph(style="Subtitle")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle_run = subtitle.add_run(subtitle_text)
    _set_run_font(subtitle_run, size=14, color=MUTED)
    version = document.add_paragraph()
    version.alignment = WD_ALIGN_PARAGRAPH.CENTER
    version.paragraph_format.space_before = Pt(18)
    version_run = version.add_run(version_text)
    _set_run_font(version_run, size=10.5, color=MUTED)
    audience = document.add_paragraph()
    audience.alignment = WD_ALIGN_PARAGRAPH.CENTER
    audience.paragraph_format.space_before = Pt(170)
    audience_run = audience.add_run("数字飞行员项目技术报告")
    _set_run_font(audience_run, size=11.5, bold=True, color=NAVY)
    scope = document.add_paragraph()
    scope.alignment = WD_ALIGN_PARAGRAPH.CENTER
    scope_run = scope.add_run("适用范围  C172SP  X Plane 11  俯仰操纵建模与验证")
    _set_run_font(scope_run, size=10.5, color=MUTED)
    _page_break(document)


def _add_contents(document: Document, source: str) -> None:
    _heading(document, "目录", 1)
    headings = [
        line[3:].strip()
        for line in source.splitlines()
        if line.startswith("## ") and not line.startswith("### ")
    ]
    for heading in headings:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.left_indent = Inches(0.22)
        paragraph.paragraph_format.space_after = Pt(3.5)
        _add_rich_text(paragraph, _clean_heading(heading), size=10.5)
    _page_break(document)


def build(source_path: Path, output_path: Path) -> None:
    source = source_path.read_text(encoding="utf-8")
    assets = output_path.parent / ".manipulation_modeling_report_assets"
    assets.mkdir(parents=True, exist_ok=True)
    _architecture_chart(assets / "architecture.png")
    _metrics_chart(assets / "latest_pitch_rmse.png")

    document = Document()
    _configure_document(document, "TECH-ROUTE-20260915")
    document.core_properties.title = "数字人项目操纵模型建模技术路线与调研汇总报告"
    document.core_properties.subject = "操纵模型技术选型 数据标定 参数辨识 验证门禁和实施路线"
    document.core_properties.keywords = "数字飞行员, HESS, 操纵模型, C172, X Plane, 系统辨识"
    document.core_properties.author = "数字飞行员项目组"

    header = document.sections[0].header.paragraphs[0]
    header.clear()
    header_run = header.add_run("数字飞行员项目  操纵模型建模技术路线与调研汇总")
    _set_run_font(header_run, size=8.5, color=MUTED)
    footer = document.sections[0].footer.paragraphs[0]
    for child in list(footer._p):
        if child.tag != qn("w:pPr"):
            footer._p.remove(child)
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer_run = footer.add_run("研究与仿真用途  第 ")
    _set_run_font(footer_run, size=8.5, color=MUTED)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    suffix = footer.add_run(" 页")
    _set_run_font(suffix, size=8.5, color=MUTED)

    _add_cover(document, source)
    _add_contents(document, source)
    _parse_markdown(document, source, assets)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(output_path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    build(args.source.resolve(), args.output.resolve())
    print(args.output.resolve())


if __name__ == "__main__":
    main()
