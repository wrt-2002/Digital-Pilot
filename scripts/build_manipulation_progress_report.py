from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs" / "reports"
OUTPUT = REPORTS / "数字人项目操纵模型研究进展调研报告_20261017.docx"
ASSETS = REPORTS / ".manipulation_progress_assets"
RUN13 = ROOT / "test-results" / "runs" / "HESS13-CONT-20260927-G12-01"
RUN12 = ROOT / "test-results" / "runs" / "HESS-FORCE3-FULL-20260915-LIVE-01"

FONT_CN = "Microsoft YaHei"
FONT_BODY = "SimSun"
FONT_LATIN = "Arial"
NAVY = "203A5F"
BLUE = "355C9B"
PALE_BLUE = "EAF0F8"
PALE_GRAY = "F5F6F8"
MID_GRAY = "6B7280"
LIGHT_BORDER = "D9D9D9"
BLACK = "000000"
RED = "A33A3A"
GREEN = "4D7C5C"
AMBER = "A36A2D"


def font_path(bold: bool = False) -> str:
    choices = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\simhei.ttf"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc"]
    )
    for item in choices:
        if Path(item).exists():
            return item
    return r"C:\Windows\Fonts\arial.ttf"


def pil_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(font_path(bold), size)


def rounded_box(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], fill: str, outline: str = "#355C9B") -> None:
    draw.rounded_rectangle(box, radius=22, fill=fill, outline=outline, width=3)


def centered(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font: ImageFont.FreeTypeFont, fill: str = "#172B4D") -> None:
    bbox = draw.multiline_textbbox((0, 0), text, font=font, spacing=10, align="center")
    x = xy[0] - (bbox[2] - bbox[0]) / 2
    y = xy[1] - (bbox[3] - bbox[1]) / 2
    draw.multiline_text((x, y), text, font=font, fill=fill, spacing=10, align="center")


def arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], color: str = "#355C9B", width: int = 6) -> None:
    draw.line([start, end], fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    length = 18
    spread = 0.55
    p1 = (end[0] - length * math.cos(angle - spread), end[1] - length * math.sin(angle - spread))
    p2 = (end[0] - length * math.cos(angle + spread), end[1] - length * math.sin(angle + spread))
    draw.polygon([end, p1, p2], fill=color)


def build_research_map(path: Path) -> None:
    img = Image.new("RGB", (1800, 980), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 45), "既有研究与本项目操纵模型的对应关系", font=pil_font(48, True), fill="#000000")
    sources = [
        ("Hess 1979\n结构驾驶员模型", "本体反馈  内部模型\n误差率通道  余差"),
        ("McRuer 与 Neal Smith\n频域操纵品质", "交越频率  相位裕度\nPIO 风险判读"),
        ("Pool 等 2011\n驾驶员参数辨识", "多正弦  斜坡激励\n可辨识性与留出验证"),
        ("Xu 等 2024\nQN ACTR 认知建模", "SOP  产生式规则\n任务与工作负荷"),
    ]
    xs = [70, 500, 930, 1360]
    for x, (title, detail) in zip(xs, sources):
        rounded_box(d, (x, 155, x + 360, 405), "#EEF3F9")
        centered(d, (x + 180, 235), title, pil_font(30, True))
        centered(d, (x + 180, 340), detail, pil_font(24), "#4B5563")
        arrow(d, (x + 180, 410), (x + 180, 510), "#355C9B", 5)
    rounded_box(d, (150, 525, 1650, 760), "#F5F7FA", "#203A5F")
    centered(
        d,
        (900, 615),
        "项目采用的组合路线\n认知层给出语义目标  HESS 描述俯仰连续操纵  PID 作为工程基线\nX Plane 接口和安全门禁限制写入权限",
        pil_font(31, True),
    )
    centered(
        d,
        (900, 710),
        "尚未直接采用  频域模型与最优控制模型主要用于后续独立验收和对照  不作为当前实时主控制器",
        pil_font(24),
        "#4B5563",
    )
    d.text((75, 845), "区分原则  论文提供结构和试验方法  当前数值参数多数仍是工程初始化或实验标定", font=pil_font(27), fill="#6B7280")
    img.save(path, dpi=(180, 180))


def build_timeline(path: Path) -> None:
    img = Image.new("RGB", (1800, 930), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 45), "操纵模型版本演进及修改依据", font=pil_font(48, True), fill="#000000")
    y = 470
    d.line((130, y, 1670, y), fill="#355C9B", width=8)
    versions = [
        (220, "来源实现", "HESS 单轴结构\n固定步长与结构参数", "文献结构与复用代码"),
        (620, "1.1.0", "连续死区  滤波微分\n目标平滑  轴权调整", "G12 极限环与有限感知逻辑"),
        (1020, "1.2.0", "低权限残差  阶段调度\n限幅诊断  开环重放", "闭环稳定与饱和可观测性"),
        (1420, "1.3.0", "共享俯仰参考\n最终变化率和加速度约束", "离散控制连续性"),
    ]
    for x, version, change, basis in versions:
        d.ellipse((x - 18, y - 18, x + 18, y + 18), fill="#203A5F")
        rounded_box(d, (x - 165, 155, x + 165, 380), "#EEF3F9")
        centered(d, (x, 215), version, pil_font(32, True))
        centered(d, (x, 305), change, pil_font(25))
        arrow(d, (x, 385), (x, y - 25), "#355C9B", 5)
        rounded_box(d, (x - 170, 555, x + 170, 760), "#F7F7F8", "#9CA3AF")
        centered(d, (x, 610), "依据", pil_font(26, True), "#203A5F")
        centered(d, (x, 690), basis, pil_font(23), "#4B5563")
    d.text((75, 845), "说明  3 N 虚拟力限值是为减少长期截断而设置的工程边界  尚不能解释为 C172 驾驶盘真实手力", font=pil_font(27), fill="#8B2F2F")
    img.save(path, dpi=(180, 180))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def build_timeseries(path: Path) -> None:
    rows = _read_csv(RUN13 / "reports" / "control_timeseries.csv")
    step = max(1, len(rows) // 650)
    rows = rows[::step]
    t0 = float(rows[0]["simulator_time_s"])
    t = [float(r["simulator_time_s"]) - t0 for r in rows]
    series = [
        ("俯仰目标与实际值  deg", [("目标", "target_pitch_deg", "#355C9B"), ("实际", "actual_pitch_deg", "#A33A3A")], (-2, 12)),
        ("HESS 限幅前后虚拟力  N", [("限幅前", "hess_raw_pilot_output_n", "#A33A3A"), ("限幅后", "hess_limited_pilot_output_n", "#355C9B")], (-3.8, 3.8)),
        ("最终俯仰变化率与加速度", [("变化率", "final_pitch_rate_per_s", "#355C9B"), ("加速度", "final_pitch_acceleration_per_s2", "#A36A2D")], (-1.2, 1.2)),
    ]
    img = Image.new("RGB", (1800, 1280), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 35), "HESS 1.3.0 G12 联调时序", font=pil_font(48, True), fill="#000000")
    left, right = 145, 1710
    top0, h = 150, 295
    for idx, (title, lines, yrange) in enumerate(series):
        top = top0 + idx * 355
        bottom = top + h
        d.rectangle((left, top, right, bottom), outline="#D1D5DB", width=2)
        d.text((left, top - 48), title, font=pil_font(27, True), fill="#203A5F")
        for k in range(5):
            yy = top + k * h / 4
            d.line((left, yy, right, yy), fill="#E5E7EB", width=2)
            val = yrange[1] - k * (yrange[1] - yrange[0]) / 4
            d.text((50, yy - 14), f"{val:.1f}", font=pil_font(18), fill="#6B7280")
        for j in range(6):
            xx = left + j * (right - left) / 5
            d.line((xx, top, xx, bottom), fill="#F0F1F3", width=1)
            d.text((xx - 25, bottom + 8), f"{t[-1] * j / 5:.0f}", font=pil_font(18), fill="#6B7280")
        for line_idx, (label, field, color) in enumerate(lines):
            vals = []
            for r in rows:
                raw = r.get(field, "")
                vals.append(float(raw) if raw not in ("", None) else 0.0)
            pts = []
            for tx, value in zip(t, vals):
                x = left + (tx / max(t[-1], 1e-9)) * (right - left)
                value = max(yrange[0], min(yrange[1], value))
                y = bottom - (value - yrange[0]) / (yrange[1] - yrange[0]) * h
                pts.append((x, y))
            if len(pts) > 1:
                d.line(pts, fill=color, width=3)
            lx = right - 310 + line_idx * 155
            d.line((lx, top - 29, lx + 40, top - 29), fill=color, width=5)
            d.text((lx + 48, top - 44), label, font=pil_font(20), fill="#374151")
    d.text((735, 1225), "相对运行时间  s", font=pil_font(23), fill="#4B5563")
    img.save(path, dpi=(180, 180))


def build_evidence_chart(path: Path) -> None:
    with (RUN13 / "reports" / "control_metrics.json").open(encoding="utf-8") as f:
        new = json.load(f)
    with (RUN12 / "reports" / "control_metrics.json").open(encoding="utf-8") as f:
        old = json.load(f)
    metrics = [
        ("虚拟力 RMS N", old["hess"]["raw_force_rms_n"], new["hess"]["raw_force_rms_n"], 1.0),
        ("连续限幅 s", old["hess"]["maximum_continuous_force_limit_s"], new["hess"]["maximum_continuous_force_limit_s"], 0.45),
        ("巡航俯仰 RMSE deg", old["phase_metrics"]["CRUISE"]["tracking"]["pitch_error_deg"]["rmse"], new["phase_metrics"]["CRUISE"]["tracking"]["pitch_error_deg"]["rmse"], 0.35),
        ("改平俯仰 RMSE deg", old["phase_metrics"]["LEVEL_OFF"]["tracking"]["pitch_error_deg"]["rmse"], new["phase_metrics"]["LEVEL_OFF"]["tracking"]["pitch_error_deg"]["rmse"], 2.2),
    ]
    img = Image.new("RGB", (1800, 1000), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 40), "1.2.0 与 1.3.0 运行指标趋势", font=pil_font(48, True), fill="#000000")
    base_y = 800
    group_w = 385
    x0 = 170
    for i, (label, v12, v13, ymax) in enumerate(metrics):
        gx = x0 + i * group_w
        d.line((gx - 60, base_y, gx + 240, base_y), fill="#9CA3AF", width=2)
        for j, (val, color, tag) in enumerate([(v12, "#9CA3AF", "1.2"), (v13, "#355C9B", "1.3")]):
            bh = min(520, 520 * val / ymax)
            bx = gx + j * 120
            d.rounded_rectangle((bx, base_y - bh, bx + 82, base_y), radius=10, fill=color)
            d.text((bx + 4, base_y - bh - 42), f"{val:.3f}", font=pil_font(20, True), fill="#30343B")
            d.text((bx + 20, base_y + 12), tag, font=pil_font(21), fill="#4B5563")
        centered(d, (gx + 60, 910), label.replace(" ", "\n", 1), pil_font(22), "#374151")
    d.text((72, 955), "两次运行的覆盖航段不同  图中数据只能用于描述趋势  不能视为严格同场景 A B 试验", font=pil_font(25), fill="#8B2F2F")
    img.save(path, dpi=(180, 180))


def build_progress(path: Path) -> None:
    img = Image.new("RGB", (1800, 920), "white")
    d = ImageDraw.Draw(img)
    d.text((70, 45), "当前研究进度与证据边界", font=pil_font(48, True), fill="#000000")
    items = [
        ("软件结构", "已完成", "HESS 核心  配置  遥测  安全边界", "#4D7C5C"),
        ("离线验证", "已完成", "194 项测试通过  G0 至 G8 通过", "#4D7C5C"),
        ("仿真联调", "阶段完成", "1.3.0 覆盖起飞至巡航  带偏差结束", "#A36A2D"),
        ("物理标定", "未完成", "力到驾驶盘位移及舵面映射待辨识", "#A33A3A"),
        ("人在环验证", "未完成", "驾驶员参数  技能分级  余差谱待试验", "#A33A3A"),
        ("正式门禁", "未完成", "完整 G12  G13  G14 尚未形成当前版本结论", "#A33A3A"),
    ]
    for i, (name, status, detail, color) in enumerate(items):
        y = 150 + i * 112
        d.rounded_rectangle((80, y, 1720, y + 82), radius=18, fill="#F7F8FA", outline="#D1D5DB", width=2)
        d.rounded_rectangle((95, y + 10, 315, y + 72), radius=14, fill=color)
        centered(d, (205, y + 41), status, pil_font(24, True), "white")
        d.text((350, y + 18), name, font=pil_font(28, True), fill="#203A5F")
        d.text((615, y + 20), detail, font=pil_font(25), fill="#4B5563")
    d.text((82, 850), "当前可支持的结论  模型已完成软件接入和阶段性仿真验证  仍不支持真实驾驶盘力学或人类行为有效性结论", font=pil_font(26), fill="#374151")
    img.save(path, dpi=(180, 180))


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top: int = 110, start: int = 120, bottom: int = 110, end: int = 120) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = borders.find(qn(f"w:{edge}"))
        if el is None:
            el = OxmlElement(f"w:{edge}")
            borders.append(el)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:color"), LIGHT_BORDER)


def set_repeat_table_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_run_font(run, name: str = FONT_BODY, size: float = 10.5, bold: bool | None = None, color: str = BLACK) -> None:
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), FONT_LATIN)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), FONT_LATIN)
    run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def configure_styles(doc: Document) -> None:
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT_BODY
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
    normal._element.rPr.rFonts.set(qn("w:ascii"), FONT_LATIN)
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_LATIN)
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string(BLACK)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(5)
    title = styles["Title"]
    title.font.name = FONT_CN
    title._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    title.font.size = Pt(24)
    title.font.bold = True
    title.font.color.rgb = RGBColor.from_string(BLACK)
    title.paragraph_format.space_after = Pt(12)
    title_p_pr = title._element.get_or_add_pPr()
    title_border = title_p_pr.find(qn("w:pBdr"))
    if title_border is not None:
        title_p_pr.remove(title_border)
    for idx, size in ((1, 16), (2, 13), (3, 11.5)):
        style = styles[f"Heading {idx}"]
        style.font.name = FONT_CN
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(BLACK)
        style.paragraph_format.space_before = Pt(10 if idx == 1 else 7)
        style.paragraph_format.space_after = Pt(5)
        style.paragraph_format.keep_with_next = True
    caption = styles["Caption"]
    caption.font.name = FONT_BODY
    caption._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
    caption.font.size = Pt(9)
    caption.font.color.rgb = RGBColor.from_string(MID_GRAY)
    caption.paragraph_format.space_before = Pt(3)
    caption.paragraph_format.space_after = Pt(7)


def add_heading(doc: Document, text: str, level: int = 1) -> None:
    doc.add_heading(text, level=level)


def add_para(doc: Document, text: str = "", *, bold_lead: str | None = None, align=None) -> None:
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.line_spacing = 1.35
    p.paragraph_format.space_after = Pt(5)
    if bold_lead and text.startswith(bold_lead):
        r = p.add_run(bold_lead)
        set_run_font(r, FONT_BODY, 10.5, True)
        r = p.add_run(text[len(bold_lead):])
        set_run_font(r)
    else:
        r = p.add_run(text)
        set_run_font(r)


def add_bullet(doc: Document, text: str, level: int = 0) -> None:
    p = doc.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.3
    for r in p.runs:
        set_run_font(r)
    if not p.runs:
        r = p.add_run(text)
        set_run_font(r)
    else:
        p.runs[0].text = text


def add_number(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(text)
    set_run_font(r)


def add_table(doc: Document, headers: list[str], rows: list[list[str]], widths: list[float] | None = None, font_size: float = 9.0) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    hdr = table.rows[0]
    set_repeat_table_header(hdr)
    for idx, (cell, text) in enumerate(zip(hdr.cells, headers)):
        set_cell_shading(cell, NAVY)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        set_cell_margins(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, FONT_CN, font_size, True, "FFFFFF")
        if widths:
            cell.width = Inches(widths[idx])
    for ridx, row in enumerate(rows):
        cells = table.add_row().cells
        for idx, (cell, text) in enumerate(zip(cells, row)):
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            set_cell_margins(cell)
            if ridx % 2 == 1:
                set_cell_shading(cell, PALE_BLUE)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.2
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if idx == 0 and len(text) < 18 else WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(text)
            set_run_font(r, FONT_BODY, font_size)
            if widths:
                cell.width = Inches(widths[idx])
    doc.add_paragraph().paragraph_format.space_after = Pt(1)


def add_figure(doc: Document, path: Path, caption: str, width: float = 6.6) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    picture = p.add_run().add_picture(str(path), width=Inches(width))
    # Keep the report usable with screen readers.  The visible caption is also
    # an accurate, concise description of the chart's content.
    picture._inline.docPr.set("descr", caption)
    picture._inline.docPr.set("title", caption.split("：", 1)[0])
    cap = doc.add_paragraph(caption, style="Caption")
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.keep_with_next = False


def add_formula(doc: Document, text: str, explanation: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(text)
    set_run_font(r, "Cambria Math", 11.5, False)
    p2 = doc.add_paragraph(explanation)
    p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p2.paragraph_format.space_after = Pt(7)
    for r in p2.runs:
        set_run_font(r, FONT_BODY, 9, False, MID_GRAY)


def add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run()
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.extend([fld_char1, instr, fld_char2])


def build_document() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    research_map = ASSETS / "research_map.png"
    timeline = ASSETS / "timeline.png"
    timeseries = ASSETS / "hess13_timeseries.png"
    evidence_chart = ASSETS / "evidence_trend.png"
    progress = ASSETS / "progress.png"
    build_research_map(research_map)
    build_timeline(timeline)
    build_timeseries(timeseries)
    build_evidence_chart(evidence_chart)
    build_progress(progress)

    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.35)
    section.right_margin = Cm(2.35)
    section.header_distance = Cm(0.8)
    section.footer_distance = Cm(0.8)
    configure_styles(doc)

    header = section.header.paragraphs[0]
    header.text = "数字人项目操纵模型研究进展调研报告"
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for r in header.runs:
        set_run_font(r, FONT_CN, 8.5, False, MID_GRAY)
    footer = section.footer.paragraphs[0]
    add_page_number(footer)
    for r in footer.runs:
        set_run_font(r, FONT_LATIN, 8.5, False, MID_GRAY)

    title = doc.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(85)
    title.add_run("数字人项目操纵模型研究进展调研报告")
    title_p_pr = title._p.get_or_add_pPr()
    title_border = title_p_pr.find(qn("w:pBdr"))
    if title_border is not None:
        title_p_pr.remove(title_border)
    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.paragraph_format.space_after = Pt(34)
    r = subtitle.add_run("既有研究参考  模型修改依据  当前成果与后续验证")
    set_run_font(r, FONT_CN, 14, False, MID_GRAY)
    add_table(
        doc,
        ["项目", "内容"],
        [
            ["报告日期", "2026 年 10 月 17 日"],
            ["当前软件基线", "HESS 1.3.0  俯仰轴  X Plane 11 C172SP 研究原型"],
            ["主要证据", "代码与配置  2026 年 9 月运行记录  2026 年 10 月当前测试复核"],
            ["适用范围", "仿真研究与技术评审  不构成真实航空器控制或适航结论"],
        ],
        widths=[1.35, 4.85],
        font_size=9.5,
    )
    add_para(
        doc,
        "本报告梳理项目对既有驾驶员模型与认知模型研究的参考关系，说明各轮修改所依据的物理逻辑、离散控制计算和运行证据，并给出截至当前的完成范围、未完成事项及建议验证顺序。",
        align=WD_ALIGN_PARAGRAPH.JUSTIFY,
    )
    doc.add_page_break()

    add_heading(doc, "摘要", 1)
    add_para(
        doc,
        "当前项目已经把 HESS 结构驾驶员模型接入数字飞行员的俯仰连续控制链，并形成从 QN ACTR 与 SOP 语义目标、HESS 操纵意图、Legacy PID 基线、阶段权限、安全裁决到 X Plane 写入和读回的可审计链路。当前主路径采用 Legacy 俯仰基线叠加低权限 HESS 残差，HESS 权限按阶段为 5% 至 15%，滚转、偏航和油门仍由 Legacy 控制器负责。",
    )
    add_para(
        doc,
        "模型修改不是以单次调参作为研究成果。1.1.0 主要针对受控运行中出现的俯仰极限环，引入连续感知死区、低通微分和目标平滑；1.2.0 将 HESS 改为可观测的低权限残差，并记录限幅前后虚拟力与连续限幅时间；1.3.0 让 Legacy 与 HESS 共用同一滤波俯仰参考，并在最终命令端增加加速度约束。这些修改分别对应有限感知、闭环饱和诊断和离散输出连续性。",
    )
    add_para(
        doc,
        "截至 2026 年 10 月 17 日，当前工作树的 194 项自动化测试全部通过。2026 年 9 月 15 日的 HESS 1.2.0 全流程运行覆盖到 COMPLETE，但 11 项控制质量指标中有 2 项未通过；2026 年 9 月 27 日的 HESS 1.3.0 联调覆盖起飞至巡航，8 项已评估指标全部通过，但因端点暂停回读失败在 RETURN 阶段带偏差结束，3 项进近指标未评估。因此，目前可以表述为软件接入完成并取得阶段性仿真证据，尚不能表述为完成物理辨识、人在环有效性验证或当前版本的完整 G12 至 G14 门禁。",
    )
    add_figure(doc, progress, "图 1  当前研究进度与证据边界", width=6.65)

    doc.add_page_break()
    add_heading(doc, "一 报告范围和判读原则", 1)
    add_para(doc, "本报告把证据分为四层，避免用软件通过替代物理有效性结论。")
    add_table(
        doc,
        ["证据层", "当前证据", "允许表述", "仍不能表述"],
        [
            ["软件实现", "代码  配置  194 项测试", "接口  状态  限制和审计逻辑满足当前测试契约", "驾驶员行为已被验证"],
            ["离线数学验证", "阶跃  反向目标  固定种子重放", "变化率  加速度  延迟和复现性满足设定约束", "C172 真实操纵力学已复现"],
            ["X Plane 仿真", "1.2.0 全流程与 1.3.0 阶段联调", "指定场景下流程与已覆盖指标的结果", "结果可外推到其他构型或真实飞行"],
            ["物理和人因", "尚无完整标定与人在环数据", "可提出模型和试验方案", "参数具有生理或真实驾驶盘含义"],
        ],
        widths=[0.9, 1.65, 2.0, 2.0],
        font_size=8.6,
    )

    add_heading(doc, "二 对既有研究的参考", 1)
    add_figure(doc, research_map, "图 2  既有研究与项目模型的对应关系", width=6.75)

    add_heading(doc, "HESS 结构驾驶员模型", 2)
    add_para(
        doc,
        "Hess 在 1979 年提出的结构驾驶员模型将误差通道、误差率通道、本体感觉反馈、驾驶员内部被控对象模型、神经肌肉动态和输出端余差放入同一闭环。[1] 本项目直接参考这一结构组织俯仰轴计算，保留两个延迟、误差与趋势混合、本体反馈、内部模型、二阶神经肌肉环节以及带固定随机种子的有色余差。项目没有把论文结构中的参数直接解释为 C172 或某类驾驶员的实测值；配置文件将当前数值来源标记为 engineering initialization。",
    )
    add_para(
        doc,
        "Hess 1997 年的操纵品质与不利驾驶员飞机耦合研究把操纵装置力感动力学纳入结构模型，并指出其方法当时主要适用于单轴和线性飞机模型。[2] 这为本项目提出 InceptorFeelModel 提供了物理接口依据，也说明当前固定 force 乘 gain 的映射不足以支撑真实手力结论。",
    )

    add_heading(doc, "McRuer 交越模型和最优控制模型", 2)
    add_para(
        doc,
        "McRuer 与 Krendel 的人类操作者动态研究形成了手动控制频域分析基础，可用于估计交越频率、等效延迟和相位补偿。[3] Baron、Kleinman 与 Levison 的最优控制模型把感知噪声、延迟和控制代价放入统一优化框架。[4] 当前代码没有直接实现这两类模型；本项目把它们定位为后续频域验收与多变量性能对照，避免把 HESS 单轴时域结构当作唯一评价方法。",
    )

    add_heading(doc, "驾驶员参数辨识和认知建模", 2)
    add_para(
        doc,
        "Pool 等研究比较了斜坡目标与多正弦扰动对多模态驾驶员模型辨识的激励效果，说明试验输入会影响参数估计的偏差和方差。[5] 本项目据此建议使用地面慢扫、阶跃、斜坡和多正弦分层辨识，而不是只用一次任务轨迹拟合全部参数。",
    )
    add_para(
        doc,
        "Xu 等在 X Plane 11 上使用 QN ACTR 模拟飞行前与起飞程序，并与人类任务表现和工作负荷进行比较。[6] 本项目参考其认知与程序建模思路，把 SOP、产生式规则和任务阶段放在认知层；HESS 只负责把语义目标转换为连续俯仰操纵。该分层可以减少认知任务选择与低层稳定控制相互替代的可能。",
    )
    add_table(
        doc,
        ["研究来源", "本项目参考内容", "当前采用方式", "限制"],
        [
            ["Hess 1979", "结构驾驶员闭环", "俯仰轴 HESS 核心", "数值参数未针对 C172 和驾驶员辨识"],
            ["Hess 1997", "力感和操纵品质耦合", "提出力感模型与 PIO 验收路线", "力感模型尚未实现"],
            ["McRuer Krendel", "交越区频域描述", "后续独立频域指标", "当前实时链路未实现"],
            ["Baron 等", "最优控制与多变量权衡", "多轴对照和性能上界", "当前不作为主模型"],
            ["Pool 等", "斜坡与多正弦辨识", "试验设计和可辨识性检查", "尚未完成专门人在环试验"],
            ["Xu 等", "QN ACTR 程序与工作负荷", "认知层目标与规则来源", "不能替代连续操纵模型"],
        ],
        widths=[1.1, 1.55, 1.85, 1.9],
        font_size=8.5,
    )

    add_heading(doc, "三 当前模型架构", 1)
    add_figure(
        doc,
        REPORTS / ".manipulation_modeling_report_assets" / "architecture.png",
        "图 3  当前认知到操纵闭环",
        width=6.75,
    )
    add_para(
        doc,
        "FlightGuidanceCommand 是认知层与连续控制器之间的语义接口。CognitiveTargetHold 检查目标新鲜度、阶段、飞机身份和时间连续性；HESS 核心不导入 XPlaneConnect、socket 或写入授权模块。最终控制输出仍经过包线检查、争用检查、短期 lease、一次性 permit、XPC 写入、独立读回和审计。",
    )
    add_para(
        doc,
        "当前 HESS 仅拥有俯仰研究通道。全任务默认组合为 Legacy 俯仰基线加 HESS 残差；HESS 残差上限为 0.05，阶段权限为 5% 至 15%，2 秒线性斜坡接入。direct 组合需要显式选择，不能用于替代物理标定或阶段授权。",
    )
    add_table(
        doc,
        ["模块", "输入", "输出", "当前状态"],
        [
            ["认知与任务", "飞机状态  SOP  产生式规则", "姿态  航向  空速  高度目标", "已接入"],
            ["HESS 核心", "俯仰误差和固定步长", "虚拟操纵力", "已接入  参数未辨识"],
            ["力到仿真映射", "虚拟力  gain  sign", "归一化俯仰比例", "实验映射  默认 fail closed"],
            ["操纵装置力感", "力  位移  动压  配平", "驾驶盘位移与反馈力", "尚未实现"],
            ["安全执行链", "控制输出和运行权限", "允许  拒绝  读回  释放", "已接入"],
        ],
        widths=[1.25, 1.65, 1.6, 1.9],
        font_size=8.7,
    )

    add_heading(doc, "四 修改过程及科学依据", 1)
    add_figure(doc, timeline, "图 4  操纵模型版本演进及修改依据", width=6.75)

    add_heading(doc, "1.1.0 对极限环的修订", 2)
    add_para(
        doc,
        "受控 G12 审计中出现了可重复的俯仰极限环。项目没有只降低某个增益，而是从采样、感知和目标三方面修改：控制器按完整控制周期补偿 XPC 读写开销；误差和误差率使用连续死区；误差率由低通滤波微分估计；任务俯仰参考经过一阶平滑。连续死区使用下式，使输出在阈值边界连续，可能减少测量噪声和小误差在符号附近反复触发控制。",
    )
    add_formula(doc, "d(x,h) = 0                         |x| ≤ h\nd(x,h) = sign(x)(|x| − h)    |x| > h", "x 为误差或误差率  h 为感知阈值")
    add_para(
        doc,
        "该修改依据有限感知与离散噪声放大的物理和数学逻辑，但 0.10 deg 与 0.20 deg/s 仍是工程初值，尚未由人在环阈值试验确定。",
    )

    add_heading(doc, "1.2.0 对饱和和控制权限的修订", 2)
    add_para(
        doc,
        "1.2.0 同时保留限幅前和限幅后虚拟力，并记录截断量、限幅占比与最长连续限幅时间。这样可以判断稳定是否只是由限幅器截断获得。实时组合改为 Legacy 基线叠加低权限 HESS 残差，阶段权限通过 2 秒斜坡变化，最终输出只经过一次统一幅值与变化率限制。",
    )
    add_para(
        doc,
        "虚拟力限值由 ±1.5 N 调整为 ±3.0 N，依据是旧值导致较长时间贴限，截断可能遮蔽模型本身的动态。提高上限后仍保留残差权限、最终输出幅值和变化率限制，并以限幅占比低于 10%、单次连续限幅不超过 1 s 作为工程健康门槛。3 N 的选择用于改善数值可观测性和重放诊断，尚无 C172 驾驶盘实测数据支撑，因此本报告不把它称为真实手力上限。",
    )

    add_heading(doc, "1.3.0 对参考一致性和二阶连续性的修订", 2)
    add_para(
        doc,
        "上一版中 Legacy 基线直接接收任务目标，HESS 分支接收滤波目标。目标变化时两条分支可能短时追踪不同参考。1.3.0 在组合前只计算一次共享俯仰参考，并把同一数值传给两条分支。离散一阶低通按精确指数形式计算系数。",
    )
    add_formula(doc, "α = 1 − exp(−Δt / τ)\nr[k] = r[k−1] + α (r_raw[k] − r[k−1])", "当前 τ 为 0.35 s  两条控制分支共用 r[k]")
    add_para(
        doc,
        "最终输出端在幅值和变化率限制之后增加加速度限制。设上一周期最终变化率为 v[k−1]，本周期经过变化率限制后的请求值为 v_req[k]，则：",
    )
    add_formula(doc, "v[k] = clip(v_req[k], v[k−1] − a_max Δt, v[k−1] + a_max Δt)\nu[k] = u[k−1] + v[k] Δt", "当前变化率上限为 0.35 ratio/s  加速度上限为 1.0 ratio/s²")
    add_para(
        doc,
        "该计算直接约束相邻周期变化率的差，可减少目标反向或阶段切换时的指令尖峰。当前实现使用配置的固定控制周期推进整形；X Plane 遥测时间存在抖动，因此后续仍需验证是否应使用相邻模拟器时间差。",
    )

    add_heading(doc, "修改项目与依据分类", 2)
    add_table(
        doc,
        ["修改", "依据类型", "计算或物理逻辑", "当前证据"],
        [
            ["连续死区", "感知逻辑与数值连续性", "有限感知阈值  边界连续  减少小误差抖动", "单元测试和受控运行"],
            ["低通微分", "信号处理", "微分放大高频噪声  一阶低通限制带宽", "固定步长测试"],
            ["共享目标滤波", "离散控制", "两分支使用相同参考  α 由 τ 和 Δt 计算", "共享参考差 0 deg"],
            ["低权限残差", "闭环风险控制", "保留稳定基线  限制 HESS 增量作用", "阶段权限 5% 至 15%"],
            ["最终加速度限制", "二阶连续性", "限制相邻变化率差  减少尖峰", "离线约束无违规  联调有命中记录"],
            ["3 N 虚拟力限值", "饱和诊断", "减少长期截断  保留原始输出用于重放", "限幅健康通过  物理含义未建立"],
        ],
        widths=[1.15, 1.35, 2.35, 1.65],
        font_size=8.5,
    )

    add_heading(doc, "五 当前成果和验证证据", 1)
    add_heading(doc, "软件与离线验证", 2)
    add_para(
        doc,
        "2026 年 10 月 17 日在当前工作树重新执行完整测试集，结果为 194 passed。2026 年 9 月 27 日的 G0 至 G8 证据包也全部通过，覆盖率记录为 91.74%，影子与仿真集成检查的 simulator writes 为 0。该结论说明当前软件逻辑具有可回归性，不说明模型参数已经具有真实人因或机型含义。",
    )
    add_table(
        doc,
        ["验证项", "结果", "证据解释"],
        [
            ["当前完整测试集", "194 passed", "核心  配置  集成  安全  任务与指标逻辑通过"],
            ["G0 至 G8", "全部 PASS", "可进入受控地面写入测试的工程准备结论"],
            ["代码覆盖率", "91.74%", "2026 年 9 月 27 日证据包的语句覆盖率"],
            ["离线写入边界", "0 simulator writes", "影子路径未向模拟器发送写入"],
        ],
        widths=[1.65, 1.35, 3.5],
        font_size=9,
    )

    add_heading(doc, "HESS 1.2.0 全流程运行", 2)
    add_para(
        doc,
        "运行 HESS-FORCE3-FULL-20260915-LIVE-01 覆盖到 COMPLETE，控制样本 11619，仿真时长 1300.22 s，状态绑定完整率 100%。HESS 限幅前虚拟力 RMS 为 0.777 N，峰值为 4.176 N，限幅占比为 0.086%，最长连续限幅为 0.340 s。按当前工程健康门槛，限幅状态为 PASS。",
    )
    add_para(
        doc,
        "11 项控制质量检查中 9 项通过、2 项未通过。未通过项为进近最大跑道横向偏差 206.04 m 和进近最大空速误差 13.43 kt。该结果支持全流程能够运行并安全释放控制权限，但不支持进近控制质量全面通过，也不能把组合控制结果全部解释为 HESS 的独立贡献。",
    )

    add_heading(doc, "HESS 1.3.0 阶段联调", 2)
    add_figure(doc, timeseries, "图 5  HESS 1.3.0 G12 联调主要时序", width=6.65)
    add_para(
        doc,
        "运行 HESS13-CONT-20260927-G12-01 覆盖起飞滑跑、抬轮、初始爬升、爬升、改平、巡航并进入 RETURN。连续飞控写入 2580 次，控制样本 2579，8 项已覆盖门限全部通过；进近相关 3 项未评估。任务因端点暂停状态没有读回，以 COMPLETED WITH DEVIATIONS 结束，控制权已释放，P0 为 0，P1 为 1。",
    )
    add_table(
        doc,
        ["指标", "HESS 1.3.0 结果", "判读"],
        [
            ["任务覆盖", "起飞至巡航  RETURN 入口", "未覆盖下降  进近  着陆与关车"],
            ["门限检查", "8 PASS  0 FAIL  3 N A", "只对已覆盖阶段成立"],
            ["虚拟力 RMS", "0.378 N", "低于 1.2.0 运行  但不是严格 A B"],
            ["虚拟力限幅", "0.155%  最长 0.238 s", "当前工程健康门槛通过"],
            ["平均 HESS 权限", "14.55%", "仍属于低权限残差"],
            ["最终限速命中", "4.575%", "输出整形在运行中实际生效"],
            ["最终限加速度命中", "5.545%", "二阶连续性约束在运行中实际生效"],
            ["任务结论", "PARTIAL OR FAILED", "不能表述为正式 G12 PASS"],
        ],
        widths=[1.45, 1.7, 3.35],
        font_size=8.8,
    )
    add_figure(doc, evidence_chart, "图 6  1.2.0 与 1.3.0 运行指标趋势", width=6.65)
    add_para(
        doc,
        "图 6 只用于描述趋势。两次运行的覆盖范围、结束状态和控制器版本不同，因此不适合据此给出 HESS 1.3.0 在跟踪精度上优于 1.2.0 的结论。现有证据较适合支持参考一致性和输出连续性已经实现，而跟踪精度仍需同场景重复试验。",
    )

    add_heading(doc, "六 当前未完成的物理环节", 1)
    add_figure(
        doc,
        REPORTS / ".hess_inceptor_assets" / "hess_architecture.png",
        "图 7  HESS 当前仿真接入和操纵装置力感环节",
        width=6.75,
    )
    add_para(
        doc,
        "当前映射为 pitch ratio = sign × gain × modeled force + bias。仓库默认不提供 gain 和 sign，未显式标定时按 fail closed 原则拒绝运行。该映射没有表示驾驶盘惯性、阻尼、摩擦、气动力刚度、配平中立位、端部止挡和机械传动，因此 HESS 输出中的 N 目前应称为虚拟操纵力。",
    )
    add_para(
        doc,
        "建议的操纵装置力感模型以驾驶盘位移 x 为状态，使用下式表达主要物理项：",
    )
    add_formula(doc, "mₓ ẍ + cₓ ẋ + k(q̄, configuration)(x − x_trim) + F_friction + F_stop = F_HESS", "q̄ = 0.5 ρ V²  刚度可随动压和构型调度")
    add_formula(doc, "δ_e = Kₓδ x + b + backlash(x, direction)", "驾驶盘位移通过几何传动映射到升降舵偏角")
    add_para(
        doc,
        "质量、阻尼和刚度应为非负，摩擦需要方向与起动力信息，止挡应在接近机械行程端点时产生快速增加的反力。动压项来自气动力随 ρV² 变化的基本关系；配平中立位应在不同空速、功率和构型下单独测量。上述结构属于物理建模方案，具体参数仍需台架或目标硬件数据辨识。",
    )
    add_figure(
        doc,
        REPORTS / ".hess_inceptor_assets" / "calibration_flow.png",
        "图 8  物理标定和验证建议顺序",
        width=6.75,
    )

    add_heading(doc, "七 当前成果定位", 1)
    add_table(
        doc,
        ["研究事项", "完成程度", "已有成果", "下一判据"],
        [
            ["HESS 数学核心", "已实现", "延迟  死区  策略混合  本体反馈  内部模型  神经肌肉  余差", "人在环参数辨识和留出验证"],
            ["认知到操纵接口", "已实现", "语义目标  身份  时间  阶段和溯源检查", "更多任务与异常场景回归"],
            ["闭环组合", "已实现", "Legacy 基线加阶段调度 HESS 残差", "同场景 PID residual direct 对照"],
            ["输出连续性", "阶段验证", "共享参考  幅值  变化率和加速度约束", "使用模拟器实际时间差复核"],
            ["X Plane 运行", "阶段验证", "1.2.0 全流程  1.3.0 起飞至巡航", "当前版本完整 G12 及 G13 G14"],
            ["C172 力感和几何", "未完成", "模型方案和数据字段已提出", "地面几何  静态力感和动态力感标定"],
            ["驾驶员有效性", "未完成", "技能端点和参数方向已配置", "多名驾驶员  多状态  重复试验"],
            ["多轴 HESS", "未完成", "滚转偏航油门保持 Legacy", "滚转  偏航  油门模型和资源耦合"],
        ],
        widths=[1.25, 1.05, 2.55, 2.0],
        font_size=8.4,
    )
    add_para(
        doc,
        "综合判断，项目已经完成 V1 软件结构验证，并取得部分 V2 开环与 V3 闭环仿真证据；V4 人在环和 V5 当前版本完整分阶段任务验证尚未完成。",
        bold_lead="综合判断，",
    )

    doc.add_page_break()
    add_heading(doc, "八 后续研究与验证建议", 1)
    add_heading(doc, "优先处理运行链问题", 2)
    add_number(doc, "将最终变化率和加速度整形的时间步长与实际模拟器相邻快照时间差关联，并设置合理的最小值、最大值和时间跳变拒绝条件。验收时同时检查代码内部诊断和遥测差分结果。")
    add_number(doc, "修复端点暂停读回与冷暗状态外部回写冲突。任务结束时应形成明确的控制交接状态，不能把暂停失败与控制律性能混为一项。")
    add_number(doc, "在当前版本重新执行完整 G12，覆盖下降、进近、着陆、滑跑、停止和关车，再按既有门禁依次执行 G13 与 G14。")

    add_heading(doc, "建立可辨识的物理接口", 2)
    add_number(doc, "地面几何标定。测量驾驶盘中立位、全行程、正反向位移、升降舵偏角、回差与止挡。")
    add_number(doc, "地面力感标定。使用双向慢扫、保持和释放辨识起动力、摩擦、刚度和不对称；使用阶跃、扫频或多正弦辨识惯性、阻尼、延迟和共振。")
    add_number(doc, "分状态标定。覆盖不同空速、配平、功率、襟翼、重量和重心，先稳定配平，再辨识动压刚度和中立位调度。")
    add_number(doc, "固定飞机与操纵装置参数后，再辨识 HESS 延迟、增益、内部模型、神经肌肉和余差，减少 HESS 增益与力到位移增益之间的参数互相补偿。")

    add_heading(doc, "执行严格对照试验", 2)
    add_para(
        doc,
        "建议设置 PID 单独控制、PID 加低权限 HESS 残差和 HESS direct 三组。每组应使用相同初始状态、飞机质量与重心、天气、路线、响应曲线、随机种子和软件版本，并至少重复 3 次。报告均值、标准差、最差值、任务完成率、人工干预、限幅占比、跟踪误差、操纵平顺性和失败样本。direct 组应在物理映射和低权限组通过后再进入。",
    )
    add_table(
        doc,
        ["优先级", "工作项", "验收证据"],
        [
            ["P0", "实际时间步长整形  端点暂停读回  场景输入冲突", "无时间约束违规  安全结束状态可读回"],
            ["P1", "当前版本完整 G12  G13  G14", "每个门禁独立报告  不跨版本沿用结论"],
            ["P1", "InceptorFeelModel 与几何映射", "开环阶跃  扫频  慢扫和留出数据通过"],
            ["P2", "PID residual direct 严格 A B", "同场景多次重复  同时报告精度和平顺性"],
            ["P2", "人在环技能分级", "参数置信区间  群体差异  留出驾驶员验证"],
            ["P3", "滚转  偏航和油门扩展", "多轴稳定性  资源耦合与控制权冲突检查"],
        ],
        widths=[0.75, 2.35, 3.4],
        font_size=8.0,
    )

    add_heading(doc, "九 结论", 1)
    add_para(
        doc,
        "本项目对既有研究的主要参考体现在模型结构与验证方法。HESS 研究提供了结构驾驶员闭环，McRuer 与最优控制研究提供频域和多变量对照，Pool 等提供辨识激励设计，Xu 等提供认知任务层的建模边界。当前实现没有把这些研究中的参数直接移植为 C172 或驾驶员实测参数。",
    )
    add_para(
        doc,
        "目前已经完成的工作包括 HESS 俯仰数学核心、认知到操纵接口、低权限残差组合、输出连续性约束、遥测审计和安全执行链。1.3.0 的共享参考和加速度限制具有明确的离散计算依据，阶段联调表明这些约束在 X Plane 运行中实际生效。",
    )
    add_para(
        doc,
        "当前仍缺少真实操纵装置力感与几何映射、专门的人在环参数辨识、同场景重复 A B 试验和当前版本完整 G12 至 G14 证据。后续工作宜先修复时间与端点读回问题，再按几何、力感、分状态、驾驶员参数的顺序辨识，最后评价 HESS 相对 PID 基线可能提供的增量作用。",
    )

    add_heading(doc, "参考资料", 1)
    refs = [
        "[1] Hess R A  A Structural Model of the Adaptive Human Pilot  AIAA Paper 79 1784  1979  https://ntrs.nasa.gov/citations/19790061398",
        "[2] Hess R A  Unified Theory for Aircraft Handling Qualities and Adverse Aircraft Pilot Coupling  NASA CR 1997 207115  https://ntrs.nasa.gov/citations/19980017530",
        "[3] McRuer D T and Krendel E S  Dynamic Response of Human Operators  WADC TR 56 524  1957  https://digital.library.unt.edu/ark:/67531/metadc1534672/",
        "[4] Baron S  Kleinman D L and Levison W H  An Optimal Control Model of Human Response Part I Theory and Validation  Automatica  1970  https://ntrs.nasa.gov/citations/19700055292",
        "[5] Pool D M  Zaal P M T  van Paassen M M and Mulder M  Identification of Multimodal Pilot Models Using Ramp Target and Multisine Disturbance Signals  Journal of Guidance Control and Dynamics  2011  https://doi.org/10.2514/1.50612",
        "[6] Xu R  Cao S  Kearns S K  Niechwiej Szwedo E and Irving E  Computational Cognitive Modeling of Pilot Performance in Pre flight and Take off Procedures  2024  https://doi.org/10.58940/2329-258X.2026",
        "[7] NASA  XPlaneConnect  research interface and protocol implementation  https://github.com/nasa/XPlaneConnect",
        "[8] 项目内部  docs architecture hess_control_integration.md  HESS 1.3.0 集成边界和版本说明",
        "[9] 项目内部  configs control_models hess manifest.yaml  HESS 1.3.0 参数与阶段权限",
        "[10] 项目内部  test-results runs HESS-FORCE3-FULL-20260915-LIVE-01  HESS 1.2.0 全流程运行证据",
        "[11] 项目内部  test-results runs HESS13-CONT-20260927-G12-01  HESS 1.3.0 阶段联调证据",
    ]
    for ref in refs:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.45)
        p.paragraph_format.first_line_indent = Cm(-0.45)
        p.paragraph_format.space_after = Pt(4)
        r = p.add_run(ref)
        set_run_font(r, FONT_BODY, 9.2)

    doc.add_page_break()
    add_heading(doc, "附录 主要参数及当前来源", 1)
    add_table(
        doc,
        ["参数", "当前值", "来源分类", "说明"],
        [
            ["tau0", "0.18 s", "工程初始化", "中枢延迟  待人在环辨识"],
            ["tau1", "0.10 s", "工程初始化", "趋势通道延迟"],
            ["误差死区", "0.10 deg", "工程初始化", "连续死区  非实测阈值"],
            ["误差率死区", "0.20 deg/s", "工程初始化", "连续死区  非实测阈值"],
            ["神经肌肉频率", "10 rad/s", "通用初始化", "二阶单位增益动态"],
            ["神经肌肉阻尼", "0.707", "通用初始化", "待力感和人在环数据复核"],
            ["余差 RMS", "0.012 N", "工程初始化", "固定种子可复现  未按驾驶员谱辨识"],
            ["虚拟力限值", "±3.0 N", "工程诊断边界", "不等同真实驾驶盘手力"],
            ["HESS 权限", "5% 至 15%", "阶段安全配置", "2 s 斜坡接入"],
            ["残差限值", "±0.05 ratio", "阶段安全配置", "限制 HESS 增量作用"],
            ["共享滤波 tau", "0.35 s", "连续性配置", "Legacy 与 HESS 共用"],
            ["最终变化率", "0.35 ratio/s", "输出约束", "统一作用于组合后命令"],
            ["最终加速度", "1.0 ratio/s²", "输出约束", "1.3.0 新增"],
            ["force to ratio gain", "默认 null", "待物理标定", "显式提供前 fail closed"],
            ["pitch sign", "默认 null", "待接口标定", "只能为 −1 或 1"],
        ],
        widths=[1.25, 1.15, 1.55, 2.55],
        font_size=8.35,
    )

    core = doc.core_properties
    core.title = "数字人项目操纵模型研究进展调研报告"
    core.subject = "既有研究参考 模型修改依据 当前成果与验证边界"
    core.author = "数字人项目组"
    core.keywords = "HESS, QN ACTR, X Plane, C172, 驾驶员模型, 操纵模型"
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build_document()
