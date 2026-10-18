from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs" / "reports" / "HESS_1.3.0_操纵连续性代码修改与X-Plane验证报告.docx"

FONT_CN = "Microsoft YaHei"
FONT_MONO = "Consolas"
BLUE = "244A73"
PALE_BLUE = "EDF3F8"
LIGHT_GRAY = "D9D9D9"
MID_GRAY = "666666"
BLACK = "000000"


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=110, start=120, bottom=110, end=120) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for tag, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{tag}"))
        if node is None:
            node = OxmlElement(f"w:{tag}")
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
        node = borders.find(qn(f"w:{edge}"))
        if node is None:
            node = OxmlElement(f"w:{edge}")
            borders.append(node)
        node.set(qn("w:val"), "single")
        node.set(qn("w:sz"), "4")
        node.set(qn("w:space"), "0")
        node.set(qn("w:color"), LIGHT_GRAY)


def set_run_font(run, size: float | None = None, bold: bool | None = None, color: str | None = None, name: str = FONT_CN) -> None:
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT_CN)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = RGBColor.from_string(color)


def set_paragraph_font(paragraph, size: float = 10.5, bold: bool = False, color: str = BLACK, name: str = FONT_CN) -> None:
    for run in paragraph.runs:
        set_run_font(run, size=size, bold=bold, color=color, name=name)


def set_keep_with_next(paragraph) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    keep = p_pr.find(qn("w:keepNext"))
    if keep is None:
        p_pr.append(OxmlElement("w:keepNext"))


def add_body(doc: Document, text: str, *, bold_lead: str | None = None, align=None, after: float = 5.0) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.34
    p.paragraph_format.space_after = Pt(after)
    if align is not None:
        p.alignment = align
    if bold_lead and text.startswith(bold_lead):
        lead = p.add_run(bold_lead)
        set_run_font(lead, 10.5, True)
        rest = p.add_run(text[len(bold_lead) :])
        set_run_font(rest, 10.5)
    else:
        run = p.add_run(text)
        set_run_font(run, 10.5)


def add_bullet(doc: Document, text: str, level: int = 0) -> None:
    p = doc.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
    p.paragraph_format.line_spacing = 1.22
    p.paragraph_format.space_after = Pt(2.5)
    run = p.add_run(text)
    set_run_font(run, 10.2)


def add_heading(doc: Document, text: str, level: int = 1) -> None:
    p = doc.add_heading(text, level=level)
    set_keep_with_next(p)
    for run in p.runs:
        set_run_font(run, 15 if level == 1 else 12, True, BLACK)
    p.paragraph_format.space_before = Pt(12 if level == 1 else 8)
    p.paragraph_format.space_after = Pt(6)


def add_caption(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(text)
    set_run_font(r, 9.2, True, MID_GRAY)
    set_keep_with_next(p)


def add_table(doc: Document, headers: list[str], rows: list[list[str]], widths: list[float], alignments: list[int] | None = None, font_size: float = 9.2):
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    hdr = table.rows[0].cells
    for i, text in enumerate(headers):
        hdr[i].width = Inches(widths[i])
        set_cell_shading(hdr[i], BLUE)
        set_cell_margins(hdr[i])
        hdr[i].vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, 9.2, True, "FFFFFF")
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)

    for row_index, row_data in enumerate(rows):
        cells = table.add_row().cells
        for i, text in enumerate(row_data):
            cells[i].width = Inches(widths[i])
            set_cell_margins(cells[i])
            cells[i].vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if row_index % 2 == 1:
                set_cell_shading(cells[i], PALE_BLUE)
            p = cells[i].paragraphs[0]
            p.alignment = alignments[i] if alignments else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.line_spacing = 1.16
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(text)
            set_run_font(r, font_size)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    return table


def add_equation(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(4)
    math_para = OxmlElement("m:oMathPara")
    math = OxmlElement("m:oMath")
    math_run = OxmlElement("m:r")
    math_text = OxmlElement("m:t")
    math_text.text = text
    math_run.append(math_text)
    math.append(math_run)
    math_para.append(math)
    p._p.append(math_para)


def add_code_line(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(text)
    set_run_font(r, 9.5, False, BLACK, FONT_MONO)


def add_page_break(doc: Document) -> None:
    p = doc.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r1 = paragraph.add_run("第 ")
    set_run_font(r1, 8.5, color=MID_GRAY)
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run = paragraph.add_run()
    run._r.append(fld_char1)
    run._r.append(instr_text)
    run._r.append(fld_char2)
    r2 = paragraph.add_run(" 页")
    set_run_font(r2, 8.5, color=MID_GRAY)


def configure_document(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(0.7)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.76)
    section.right_margin = Inches(0.76)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT_CN
    normal._element.rPr.rFonts.set(qn("w:ascii"), FONT_CN)
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_CN)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string(BLACK)

    title = styles["Title"]
    title.font.name = FONT_CN
    title._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    title.font.size = Pt(25)
    title.font.bold = True
    title.font.color.rgb = RGBColor.from_string(BLACK)
    title_p_pr = title._element.get_or_add_pPr()
    title_border = title_p_pr.find(qn("w:pBdr"))
    if title_border is not None:
        title_p_pr.remove(title_border)

    for style_name, size in (("Heading 1", 15), ("Heading 2", 12)):
        style = styles[style_name]
        style.font.name = FONT_CN
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(BLACK)

    header = section.header.paragraphs[0]
    header.text = "HESS 1.3.0 操纵连续性代码修改与验证报告"
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_paragraph_font(header, 8.2, False, MID_GRAY)
    footer = section.footer.paragraphs[0]
    add_page_number(footer)
    section.different_first_page_header_footer = True
    section.first_page_header.paragraphs[0].text = ""
    section.first_page_footer.paragraphs[0].text = ""


def build() -> None:
    doc = Document()
    configure_document(doc)

    for _ in range(3):
        doc.add_paragraph()
    title = doc.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_after = Pt(12)
    r = title.add_run("HESS 1.3.0 操纵连续性代码修改与验证报告")
    set_run_font(r, 25, True)
    title_p_pr = title._p.get_or_add_pPr()
    title_border = title_p_pr.find(qn("w:pBdr"))
    if title_border is not None:
        title_p_pr.remove(title_border)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.paragraph_format.space_after = Pt(28)
    r = sub.add_run("基于 RUN ID HESS13 CONT 20260927 G12 01")
    set_run_font(r, 12, False, MID_GRAY)

    add_table(
        doc,
        ["项目", "内容"],
        [
            ["报告用途", "阶段汇报与后续操纵模型迭代决策"],
            ["代码版本", "HESS 控制模型 1.3.0"],
            ["验证环境", "X-Plane 11 隔离场景  CYKF 08"],
            ["验证日期", "2026 年 9 月 27 日"],
            ["当前结论", "离线连续性约束通过  实机联调带偏差完成"],
        ],
        [1.4, 5.5],
        [WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT],
        10.0,
    )
    add_body(
        doc,
        "本报告说明本次代码调整相对上一版本的增强、实现方式、X-Plane 11 验证结果、当前限制以及下一阶段操纵模型的修改路线。报告中的通过结论仅覆盖已执行和已评估的项目。",
        align=WD_ALIGN_PARAGRAPH.CENTER,
        after=4,
    )

    add_page_break(doc)
    add_heading(doc, "一 汇报结论", 1)
    add_body(
        doc,
        "本次修改把原先分散在两个控制分支中的目标处理统一为共享滤波，并在最终俯仰指令端新增加速度限制。修改后的控制链能够同时约束幅值、变化率和变化率的变化速度，从而降低阶段切换和目标反向时的指令突变。",
    )
    add_body(
        doc,
        "离线验证结果明确：在阶跃和反向目标测试中，最终俯仰指令的变化率不超过 0.35 每秒，加速度不超过 1.0 每二次方秒，两个控制分支使用的共享参考差为 0 度，约束违规数为 0。",
    )
    add_body(
        doc,
        "X-Plane 11 联调覆盖起飞滑跑、抬轮、初始爬升、爬升、改平和巡航。连续飞控写入 2580 次，8 项已覆盖验收指标全部通过，控制权已安全释放。由于端点暂停状态未能回读，任务在 RETURN 阶段以带偏差完成结束，P0 为 0，P1 为 1。因此，本次结果可以用于证明连续性增强已经生效，但不能表述为正式 G12 通过，G13 和 G14 尚未执行。",
    )

    add_caption(doc, "表 1 适合汇报的结论边界")
    add_table(
        doc,
        ["结论", "状态", "汇报口径"],
        [
            ["共享参考一致性", "已验证", "Legacy 与 HESS 使用同一滤波俯仰参考  实测差值 0 度"],
            ["离线连续性约束", "已验证", "变化率与加速度均无违规"],
            ["已覆盖飞行指标", "已验证", "8 项评估  8 项通过  0 项失败"],
            ["完整 G12 流程", "未通过", "因端点暂停回读失败  结果为带偏差完成"],
            ["G13 与 G14", "未执行", "不能在本次汇报中宣称通过"],
        ],
        [1.65, 1.15, 4.1],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT],
    )

    add_heading(doc, "二 本次修改解决的问题", 1)
    add_body(
        doc,
        "上一版控制结构中，Legacy 基线控制器直接接收任务原始目标，HESS 分支先对目标做一阶低通滤波。阶段目标发生变化时，两条分支短时间内看到的参考值不同。Legacy 会先响应新目标，HESS 仍在追随平滑后的目标，二者叠加后可能产生瞬态不一致。",
    )
    add_body(
        doc,
        "同时，上一版最终输出端只有幅值限制和变化率限制。即使变化率始终不超过上限，变化率本身仍可能在相邻控制周期内快速改变，表现为加速度尖峰。对操作连续性而言，这类尖峰会使操纵看起来更机械，也会增加阶段切换处的抖动风险。",
    )

    add_heading(doc, "三 修改前后的控制结构", 1)
    add_heading(doc, "修改前", 2)
    add_code_line(doc, "任务原始俯仰目标 -> Legacy PID -----------------------+")
    add_code_line(doc, "任务原始俯仰目标 -> 一阶滤波 -> HESS 残差 -----------+ -> 最终俯仰指令")
    add_body(
        doc,
        "两条分支在目标变化期间使用不同参考，最终端缺少对加速度的直接约束。",
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )

    add_heading(doc, "修改后", 2)
    add_code_line(doc, "任务原始俯仰目标 -> 一阶低通共享参考 -> Legacy PID ----+")
    add_code_line(doc, "                                  -> HESS 残差 -------+ -> 幅值限制 -> 变化率限制 -> 加速度限制 -> 最终俯仰指令")
    add_body(
        doc,
        "两条分支同时追随同一个平滑目标。叠加后的最终指令再经过三级整形，连续性约束集中在实际发送给模拟器的控制量上。",
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )

    add_caption(doc, "表 2 主要能力变化")
    add_table(
        doc,
        ["能力", "修改前", "修改后", "直接作用"],
        [
            ["目标处理", "Legacy 与 HESS 参考不同", "两者共享同一滤波参考", "减少阶段切换瞬态分歧"],
            ["最终输出整形", "幅值和变化率限制", "增加加速度限制", "抑制变化率突变"],
            ["状态记忆", "保存上一输出", "同时保存上一输出和上一变化率", "支持二阶连续性约束"],
            ["可观测性", "缺少加速度链路字段", "记录请求变化率  限速后变化率  实际变化率和加速度", "可定位限制器何时介入"],
            ["指标报告", "未统计最终加速度限制", "新增加速度限制命中率", "支持连续性汇报和回归"],
        ],
        [1.25, 1.65, 1.8, 2.2],
        [WD_ALIGN_PARAGRAPH.LEFT] * 4,
        8.8,
    )

    add_heading(doc, "四 共享滤波的实现", 1)
    add_body(
        doc,
        "共享滤波是指先在 HESS 任务控制器中计算一次平滑后的俯仰参考，再把同一个数值传给 Legacy 基线控制器和 HESS 分支。滤波时间常数为 0.35 秒，使用一阶离散低通形式。",
    )
    add_equation(doc, "αₖ = 1 - exp(-Δt / τ)")
    add_equation(doc, "rₖ = rₖ₋₁ + αₖ(r raw,k - rₖ₋₁)")
    add_body(
        doc,
        "其中 r raw,k 是任务给出的原始目标，rₖ 是共享参考，τ 为 0.35 秒。目标突变时，共享参考按同一轨迹逐步接近新目标，Legacy 和 HESS 不再因参考时序不同而相互拉扯。共享滤波只负责平滑参考，最终幅值、变化率和加速度限制仍位于叠加后的输出端。",
    )

    add_heading(doc, "五 代码调整清单", 1)
    add_caption(doc, "表 3 代码修改与作用")
    add_table(
        doc,
        ["文件", "主要调整", "作用"],
        [
            ["src/digital_pilot/control/hess_config.py", "新增 final_pitch_acceleration_limit_per_s2  默认 1.0", "把最终俯仰加速度阈值配置化"],
            ["configs/control_models/hess/manifest.yaml", "模型版本升级为 1.3.0  保留 0.35 每秒限速并启用 1.0 每二次方秒限加速度", "固定本次连续性参数基线"],
            ["src/digital_pilot/full_mission.py", "compute 支持外部传入 pitch_reference_deg", "允许 Legacy 使用共享参考并写入遥测"],
            ["src/digital_pilot/control/mission.py", "统一计算共享参考  增加最终加速度限制  保存上一变化率", "形成完整的输出连续性链路"],
            ["scripts/run_g12_g14_strict.py", "新增加速度限制命令行参数", "支持严格测试时覆盖参数"],
            ["src/digital_pilot/mission_metrics.py", "指标模式升级为 1.2  新增加速度诊断和命中率", "使连续性改进可测量"],
            ["相关测试与文档", "增加阶跃和反向目标测试  更新架构说明与使用文档", "防止后续回归"],
        ],
        [2.35, 2.75, 1.55],
        [WD_ALIGN_PARAGRAPH.LEFT] * 3,
        8.4,
    )

    add_heading(doc, "最终俯仰输出顺序", 2)
    add_code_line(doc, "Legacy 基线 + HESS 残差 -> 幅值限制 -> 变化率限制 -> 加速度限制 -> 飞控写入")
    add_body(
        doc,
        "这一顺序确保 HESS 仍以有限权限叠加在 Legacy 上。当前阶段权限按飞行阶段调度在 5% 至 15% 之间，本次实测平均权限为 14.55%，最大权限为 15%。连续性增强没有通过扩大 HESS 权限获得，因此风险边界保持不变。",
    )

    add_heading(doc, "新增遥测字段", 2)
    for item in (
        "legacy_pitch_reference_deg  记录 Legacy 实际使用的共享参考",
        "final_pitch_before_acceleration_limit  记录加速度限制前的最终俯仰指令",
        "final_pitch_rate_requested_per_s  记录请求变化率",
        "final_pitch_rate_after_rate_limit_per_s  记录限速后的变化率",
        "final_pitch_rate_per_s 与 final_pitch_acceleration_per_s2  记录最终连续性状态",
        "final_pitch_acceleration_limit_hit  记录加速度限制是否介入",
    ):
        add_bullet(doc, item)

    add_heading(doc, "测试基础设施的独立调整", 2)
    add_body(
        doc,
        "为完成本次验证，测试脚本还做了少量非飞控调整，包括两份报告生成脚本的 Ruff 格式修复，以及场景初始化脚本中的燃油回读门、冷暗指令和回读检查。这些修改用于提高测试可复现性，不应与 HESS 控制模型的性能增强混为一项。",
    )

    add_heading(doc, "六 验证方法", 1)
    add_heading(doc, "离线回归", 2)
    add_body(
        doc,
        "测试使用阶跃目标和反向目标检查输出的变化率与加速度，并校验 Legacy 与 HESS 的参考值一致。代码质量与回归结果如下。",
    )
    add_table(
        doc,
        ["检查", "结果"],
        [
            ["Ruff", "src tests scripts 通过"],
            ["Mypy", "47 个源文件通过"],
            ["重点飞行测试", "78 项通过"],
            ["完整测试集", "194 项通过"],
            ["测试覆盖率", "92%"],
            ["离线网络写入", "0 次"],
        ],
        [2.0, 4.9],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER],
    )

    add_heading(doc, "X Plane 11 写入验证", 2)
    add_body(
        doc,
        "本次运行使用授权 RUN ID HESS13-CONT-20260927-G12-01，在 CYKF 08 隔离场景执行 G12 飞行写入。由于外部座舱或硬件输入持续回写冷暗开关状态，最终采用发动机已启动的发现模式进入测试。该处理保证了飞行控制链能够执行，但也说明冷暗状态的可重复性仍需单独修复。",
    )
    add_caption(doc, "表 4 运行状态")
    add_table(
        doc,
        ["项目", "结果"],
        [
            ["任务状态", "COMPLETED WITH DEVIATIONS"],
            ["最终阶段", "RETURN"],
            ["连续飞控写入", "2580 次"],
            ["离散写入", "17 次"],
            ["控制样本", "2579 个"],
            ["状态采集完整度", "100%"],
            ["控制权释放", "已安全释放"],
            ["问题等级", "P0 0 项  P1 1 项"],
            ["未完成原因", "端点暂停状态未读回"],
        ],
        [2.0, 4.9],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
    )

    add_heading(doc, "七 X Plane 实测结果", 1)
    add_heading(doc, "已覆盖验收指标", 2)
    add_caption(doc, "表 5 G12 已覆盖指标结果")
    add_table(
        doc,
        ["指标", "观测值", "阈值", "结果"],
        [
            ["起飞滑跑最大横向偏差", "12.949 m", "不大于 20 m", "通过"],
            ["起飞滑跑最大航向误差", "6.262 deg", "不大于 12 deg", "通过"],
            ["空中最小有效空速", "66.148 kt", "不小于 45 kt", "通过"],
            ["空中最大有效空速", "94.956 kt", "不大于 129 kt", "通过"],
            ["空中最大坡度", "0.734 deg", "不大于 30 deg", "通过"],
            ["空中最大下降率", "295.405 fpm", "不大于 1500 fpm", "通过"],
            ["巡航最大高度误差", "62.817 ft", "不大于 75 ft", "通过"],
            ["巡航最大垂直速度", "123.278 fpm", "不大于 150 fpm", "通过"],
        ],
        [2.75, 1.35, 1.65, 1.05],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.CENTER],
        8.9,
    )
    add_body(
        doc,
        "进近横向偏差、进近空速误差和进近下降率共 3 项没有进入评估，因为本次运行在 RETURN 阶段结束，没有覆盖下降、进近、着陆和关车。",
    )

    add_heading(doc, "HESS 连续性与限幅状态", 2)
    add_caption(doc, "表 6 HESS 关键统计")
    add_table(
        doc,
        ["指标", "结果", "说明"],
        [
            ["原始操纵力均方根", "0.378 N", "整体负荷较低"],
            ["原始操纵力最大值", "3.438 N", "个别时刻超过 3 N"],
            ["操纵力限幅命中率", "0.155%", "持续限幅最长 0.238 s  健康状态通过"],
            ["最终幅值限制命中率", "0%", "无最终幅值饱和"],
            ["最终变化率限制命中率", "4.58%", "限速器在阶段变化时介入"],
            ["最终加速度限制命中率", "5.54%", "新增限制器实际参与整形"],
            ["共享参考最大差", "0 deg", "Legacy 与 HESS 参考一致"],
            ["内部记录变化率最大值", "0.35 每秒", "无离线阈值违规"],
            ["内部记录加速度最大值", "1.0 每二次方秒", "无离线阈值违规"],
        ],
        [2.25, 1.55, 3.0],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT],
        8.8,
    )

    add_heading(doc, "八 与上一版运行的对比", 1)
    add_body(
        doc,
        "下表将本次运行与 2026 年 9 月 15 日的 HESS-FORCE3-FULL-20260915-LIVE-01 运行作趋势比较。两次运行的流程覆盖不同，因此这些数据用于判断变化方向，不能作为严格的同场景 A B 结论。",
    )
    add_caption(doc, "表 7 连续性与跟踪趋势")
    add_table(
        doc,
        ["指标", "上一版", "本次 1.3.0", "解释"],
        [
            ["最终俯仰最大变化率", "0.35 每秒", "0.35 每秒", "上限保持一致"],
            ["按记录时间推导的最大加速度", "6.215 每二次方秒", "1.310 每二次方秒", "最大值下降约 79%  仅作趋势判断"],
            ["爬升俯仰 RMSE", "0.295 deg", "0.294 deg", "基本持平"],
            ["巡航俯仰 RMSE", "0.189 deg", "0.198 deg", "轻微变差"],
            ["改平俯仰 RMSE", "1.752 deg", "1.885 deg", "轻微变差"],
        ],
        [2.2, 1.25, 1.45, 1.9],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT],
        8.8,
    )
    add_body(
        doc,
        "本次增强的主要收益是连续性改善，而不是跟踪精度提升。最大加速度显著下降，但巡航和改平 RMSE 没有同步改善。下一阶段应在保留连续性约束的前提下单独优化跟踪，不宜通过直接提高 HESS 权限换取短期指标。",
        bold_lead="本次增强的主要收益是连续性改善，而不是跟踪精度提升。",
    )

    add_heading(doc, "九 当前限制与原因", 1)
    add_body(
        doc,
        "第一，内部限制器使用执行器传入的 dt，而外部遥测相邻样本的模拟器时间存在抖动。内部元数据记录的加速度最大值为 1.0，但按实际记录时间重新推导的最大值约为 1.31。这表明限制器的时间基准和真实写入间隔仍有偏差。",
    )
    add_body(
        doc,
        "第二，任务端点请求暂停后没有读回暂停状态，导致全流程未闭环。现有保护仍成功释放了控制权并恢复安全状态，但该问题必须在正式 G12 复测前解决。",
    )
    add_body(
        doc,
        "第三，冷暗开关状态受到外部座舱或硬件输入回写，测试脚本无法稳定保持冷暗条件。该问题属于测试环境输入源冲突，不是本次 HESS 控制律本身的失效。",
    )

    add_heading(doc, "十 下一步修改路线", 1)
    add_caption(doc, "表 8 建议优先级")
    add_table(
        doc,
        ["优先级", "修改项", "实现建议", "验收重点"],
        [
            ["P0", "使用实际模拟器时间做最终整形", "在 HessMissionController 中保存上一实际 simulator_time_s  最终限速和限加速度使用相邻输出快照的真实时间差", "按遥测时间推导的变化率和加速度均不超阈值及容差"],
            ["P0", "修复端点暂停回读", "增加暂停确认重试  超时回退和明确的安全交接状态  空中未确认暂停前不直接清零控制", "完整流程可进入安全终止并形成正式 G12 结论"],
            ["P0", "定位冷暗状态回写源", "记录每个数据引用的写入来源和时间  隔离外部硬件或插件输入", "CYKF 08 冷暗场景可重复建立"],
            ["P1", "增加 jerk 或 S 曲线限制", "在加速度之后增加 jerk 状态  先离线扫描 2  3  5 每三次方秒等候选值", "进一步降低加速度边沿突变  不恶化跟踪稳定性"],
            ["P1", "加入外部限制器抗积分饱和", "把最终输出被限幅的信息反馈给 Legacy PID 采用反算或条件积分", "阶段切换后的恢复时间和超调下降"],
            ["P1", "平滑全部阶段目标", "对空速  高度  油门  横滚  航向和权限调度统一使用斜坡或 smoothstep", "减少非俯仰通道对操纵连续性的间接影响"],
            ["P2", "完善人类操纵机理", "增加慢速配平通道  操纵器刚度阻尼摩擦迟滞和限位  并按动压  空速  配平和襟翼调度映射", "用真人或高保真设备数据完成参数辨识"],
            ["P2", "建立严格 A B 验证", "Legacy 与 HESS 使用相同初始状态  随机种子  天气和完整航段", "同时比较连续性  跟踪  工作量和限幅健康"],
        ],
        [0.65, 1.35, 3.0, 1.9],
        [WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
        8.0,
    )

    add_heading(doc, "建议的下一轮验收指标", 2)
    for item in (
        "真实模拟器时间基准下  最终俯仰变化率不超过 0.35 每秒加容差",
        "真实模拟器时间基准下  最终俯仰加速度不超过 1.0 每二次方秒加容差",
        "完整 G12 航段执行并覆盖进近  着陆  滑跑  停机和关车",
        "端点暂停可读回  控制权释放和场景恢复形成独立证据",
        "Legacy 与 HESS 的同场景 A B 数据可重复  跟踪指标不因连续性增强明显恶化",
    ):
        add_bullet(doc, item)

    add_heading(doc, "十一 汇报建议", 1)
    add_body(
        doc,
        "建议将本次工作汇报为 HESS 1.3.0 操纵连续性链路完成并取得阶段性验证结果。最有支撑力的指标是共享参考差为 0 度、离线变化率和加速度违规数为 0、X-Plane 已覆盖指标 8 项全部通过，以及相对上一版运行的最大实测加速度下降约 79%。",
    )
    add_body(
        doc,
        "同时应明确保留两项限制。第一，本次 X-Plane 运行因端点暂停回读失败而带偏差结束，不是正式 G12 通过。第二，跟踪精度总体持平且部分阶段略有下降，本次收益集中在操作连续性。这样的口径既能体现代码增强，也能为下一阶段资源投入提供清楚依据。",
    )

    add_heading(doc, "可直接使用的汇报摘要", 2)
    add_body(
        doc,
        "本轮将 HESS 操纵模型升级到 1.3.0，核心是让 Legacy 基线和 HESS 残差共享同一个滤波俯仰参考，并在最终输出端新增加速度限制。离线测试中，0.35 每秒的变化率上限和 1.0 每二次方秒的加速度上限均无违规。X-Plane 11 联调完成 2580 次连续飞控写入，已覆盖的 8 项飞行指标全部通过，最大按时间推导的俯仰加速度相对上一版运行下降约 79%。当前仍需修复真实时间步长、端点暂停回读和冷暗状态回写问题，再执行完整 G12 以及 G13 和 G14。",
    )

    add_heading(doc, "十二 证据与文件索引", 1)
    add_caption(doc, "表 9 主要证据文件")
    add_table(
        doc,
        ["证据", "仓库内路径"],
        [
            ["运行总报告", "test-results/runs/HESS13-CONT-20260927-G12-01/reports/final_report.json"],
            ["控制指标", "test-results/runs/HESS13-CONT-20260927-G12-01/reports/control_metrics.json"],
            ["指标摘要", "test-results/runs/HESS13-CONT-20260927-G12-01/reports/control_metrics.md"],
            ["控制时序", "test-results/runs/HESS13-CONT-20260927-G12-01/reports/control_timeseries.csv"],
            ["任务审计", "test-results/runs/HESS13-CONT-20260927-G12-01/evidence/telemetry/G12/mission_audit.jsonl"],
            ["上一版对比运行", "test-results/runs/HESS-FORCE3-FULL-20260915-LIVE-01/reports/control_metrics.json"],
        ],
        [1.55, 5.35],
        [WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT],
        8.2,
    )

    core = doc.core_properties
    core.title = "HESS 1.3.0 操纵连续性代码修改与验证报告"
    core.subject = "HESS 控制模型代码修改与 X-Plane 11 验证"
    core.author = "数字飞行员项目组"
    core.keywords = "HESS, X-Plane, 操纵连续性, 共享滤波, 飞行控制"

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
