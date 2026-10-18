from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "reports" / "HESS模型结构化介绍.docx"

BLACK = "000000"
NAVY = "17365D"
PALE_BLUE = "EAF1F8"
PALE_GRAY = "F5F6F7"
GRID = "D9D9D9"


def set_run_font(run, east_asia="宋体", latin="Times New Roman", size=11, bold=None, color=BLACK):
    run.font.name = latin
    run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.get_or_add_rFonts()
    fonts.set(qn("w:ascii"), latin)
    fonts.set(qn("w:hAnsi"), latin)
    fonts.set(qn("w:eastAsia"), east_asia)
    fonts.set(qn("w:cs"), latin)


def set_paragraph_format(paragraph, before=0, after=6, line=1.35, first_line=0.29, keep_next=False):
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    fmt.line_spacing = line
    if first_line is not None:
        fmt.first_line_indent = Inches(first_line)
    fmt.keep_with_next = keep_next
    fmt.widow_control = True


def add_body(doc, text, bold_lead=None, after=6, first_line=0.29):
    p = doc.add_paragraph()
    set_paragraph_format(p, after=after, first_line=first_line)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    if bold_lead and text.startswith(bold_lead):
        r1 = p.add_run(bold_lead)
        set_run_font(r1, bold=True)
        r2 = p.add_run(text[len(bold_lead):])
        set_run_font(r2)
    else:
        r = p.add_run(text)
        set_run_font(r)
    return p


def add_bullet(doc, text, level=0):
    p = doc.add_paragraph(text, style="List Bullet" if level == 0 else "List Bullet 2")
    set_paragraph_format(p, after=3, first_line=None)
    p.paragraph_format.left_indent = Inches(0.28 + level * 0.25)
    p.paragraph_format.first_line_indent = Inches(-0.18)
    for run in p.runs:
        set_run_font(run)
    return p


def shade_cell(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=100, start=120, bottom=100, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin}"))
        if node is None:
            node = OxmlElement(f"w:{margin}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=GRID, size="6"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        elem = borders.find(qn(f"w:{edge}"))
        if elem is None:
            elem = OxmlElement(f"w:{edge}")
            borders.append(elem)
        elem.set(qn("w:val"), "single")
        elem.set(qn("w:sz"), size)
        elem.set(qn("w:color"), color)


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def add_table(doc, headers, rows, widths):
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    set_repeat_table_header(table.rows[0])
    for idx, (cell, text, width) in enumerate(zip(table.rows[0].cells, headers, widths)):
        cell.width = Inches(width)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        shade_cell(cell, NAVY)
        set_cell_margins(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_paragraph_format(p, after=0, line=1.1, first_line=None)
        r = p.add_run(text)
        set_run_font(r, east_asia="微软雅黑", latin="Arial", size=9.5, bold=True, color="FFFFFF")
    for row_idx, row_data in enumerate(rows):
        cells = table.add_row().cells
        for col_idx, (cell, text, width) in enumerate(zip(cells, row_data, widths)):
            cell.width = Inches(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            shade_cell(cell, "FFFFFF" if row_idx % 2 == 0 else PALE_BLUE)
            set_cell_margins(cell)
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if col_idx == 0 else WD_ALIGN_PARAGRAPH.LEFT
            set_paragraph_format(p, after=0, line=1.15, first_line=None)
            r = p.add_run(str(text))
            set_run_font(r, size=9.5)
    spacer = doc.add_paragraph()
    set_paragraph_format(spacer, after=1, first_line=None)
    return table


def m_run(text, normal=False):
    run = OxmlElement("m:r")
    if normal:
        rpr = OxmlElement("m:rPr")
        nor = OxmlElement("m:nor")
        rpr.append(nor)
        run.append(rpr)
    t = OxmlElement("m:t")
    t.text = text
    run.append(t)
    return run


def m_sub(base_nodes, sub_nodes):
    node = OxmlElement("m:sSub")
    e = OxmlElement("m:e")
    for child in base_nodes:
        e.append(child)
    sub = OxmlElement("m:sub")
    for child in sub_nodes:
        sub.append(child)
    node.extend([e, sub])
    return node


def m_sup(base_nodes, sup_nodes):
    node = OxmlElement("m:sSup")
    e = OxmlElement("m:e")
    for child in base_nodes:
        e.append(child)
    sup = OxmlElement("m:sup")
    for child in sup_nodes:
        sup.append(child)
    node.extend([e, sup])
    return node


def m_subsup(base_nodes, sub_nodes, sup_nodes):
    node = OxmlElement("m:sSubSup")
    e = OxmlElement("m:e")
    for child in base_nodes:
        e.append(child)
    sub = OxmlElement("m:sub")
    for child in sub_nodes:
        sub.append(child)
    sup = OxmlElement("m:sup")
    for child in sup_nodes:
        sup.append(child)
    node.extend([e, sub, sup])
    return node


def m_fraction(num_nodes, den_nodes):
    node = OxmlElement("m:f")
    num = OxmlElement("m:num")
    den = OxmlElement("m:den")
    for child in num_nodes:
        num.append(child)
    for child in den_nodes:
        den.append(child)
    node.extend([num, den])
    return node


def y_subscript(letter):
    return m_sub([m_run("Y")], [m_run(letter)])


def omega_nm(power=None):
    if power is None:
        return m_sub([m_run("ω")], [m_run("NM", normal=True)])
    return m_subsup([m_run("ω")], [m_run("NM", normal=True)], [m_run(str(power))])


def tau_sub(letter):
    return m_sub([m_run("τ")], [m_run(letter)])


def add_equation(doc, nodes, number):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_format(p, before=4, after=1, line=1.0, first_line=None)
    math_para = OxmlElement("m:oMathPara")
    math_para_pr = OxmlElement("m:oMathParaPr")
    jc = OxmlElement("m:jc")
    jc.set(qn("m:val"), "center")
    math_para_pr.append(jc)
    math_para.append(math_para_pr)
    omath = OxmlElement("m:oMath")
    for node in nodes:
        omath.append(node)
    math_para.append(omath)
    p._p.append(math_para)
    label = doc.add_paragraph()
    label.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_paragraph_format(label, after=5, line=1.0, first_line=None)
    r = label.add_run(f"（3-{number}）")
    set_run_font(r, size=9.5)
    return p


def add_heading(doc, text, level):
    p = doc.add_paragraph(style=f"Heading {level}")
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.page_break_before = False
    r = p.add_run(text)
    return p


def add_page_field(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.extend([fld_char1, instr, fld_char2])
    set_run_font(run, size=9)


def configure_styles(doc):
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor(0, 0, 0)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    title = doc.styles["Title"]
    title.font.name = "Arial"
    title.font.size = Pt(22)
    title.font.bold = True
    title.font.color.rgb = RGBColor(0, 0, 0)
    title._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    title_ppr = title._element.get_or_add_pPr()
    title_border = title_ppr.find(qn("w:pBdr"))
    if title_border is not None:
        title_ppr.remove(title_border)

    for name, size, before, after in (("Heading 1", 16, 12, 8), ("Heading 2", 13, 10, 5), ("Heading 3", 11.5, 7, 3)):
        style = doc.styles[name]
        style.font.name = "Arial"
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(0, 0, 0)
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True


def build_document():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    configure_styles(doc)

    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.68)
    section.left_margin = Inches(0.86)
    section.right_margin = Inches(0.78)
    section.header_distance = Inches(0.28)
    section.footer_distance = Inches(0.28)

    footer = section.footer
    add_page_field(footer.paragraphs[0])

    title = doc.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(12)
    title.paragraph_format.space_after = Pt(8)
    title.add_run("HESS模型结构化介绍")

    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_format(subtitle, after=14, line=1.0, first_line=None)
    sr = subtitle.add_run("数字飞行员典型建模方法调研")
    set_run_font(sr, east_asia="微软雅黑", latin="Arial", size=12, bold=False)

    add_body(
        doc,
        "HESS模型是一类面向人机闭环分析的结构化飞行员模型。其核心思想是把视觉误差处理、中枢时延、神经肌肉动力学、本体感觉反馈、操纵器力感和人的非确定性操纵统一到可解释的闭环结构中。该模型既能描述常规跟踪任务，也能用于分析高增益操纵、驾驶员诱发振荡以及飞行动力学突变后的适应过程。",
        first_line=0.29,
    )
    add_body(
        doc,
        "本文按建模目标、总体架构、核心模型、系统实现和验证方法五个方面介绍HESS模型。文中的四个显示公式均采用Word原生数学对象，可在公式编辑器中直接选中和修改。",
        after=10,
    )

    add_heading(doc, "3.1 HESS模型", 1)

    add_heading(doc, "3.1.1 建模目标与任务范围", 2)
    add_body(
        doc,
        "HESS模型的建模目标，是以尽可能少但具有生理和控制意义的环节复现飞行员在连续手动控制任务中的动态行为。研究对象不是孤立的人体响应，而是飞行员、显示系统、操纵器和飞行器共同组成的人机闭环。因此，模型参数通常随被控对象、显示信息、操纵器动力学和任务要求而变化。",
    )
    add_body(doc, "模型主要覆盖以下任务：", first_line=0, after=3)
    for item in (
        "补偿跟踪和追踪任务，包括姿态、航迹、速度等单轴或多轴连续控制；",
        "驾驶员对被控对象动力学的学习、预测和参数适应；",
        "飞行员与飞行器闭环耦合特性，包括带宽、相位裕度和稳定性变化；",
        "操纵品质、驾驶员工作负荷和驾驶员诱发振荡风险评估；",
        "飞控律设计比较、人在回路仿真以及异常或突变动力学研究。",
    ):
        add_bullet(doc, item)
    add_body(
        doc,
        "HESS模型最适合描述连续、受控、目标明确的手动操纵。对于复杂认知决策、程序执行、故障诊断、注意分配和机组协同，它只能提供底层操纵行为模型，需要与认知模型、任务网络或智能体模型结合。",
        after=8,
    )

    add_heading(doc, "3.1.2 总体架构与技术路线", 2)
    add_body(
        doc,
        "HESS模型采用分层多回路结构。外层视觉通道根据目标量与飞行器输出的差异形成控制需求；中间层描述中枢处理、预测和时延；内层由神经肌肉系统、本体感觉反馈和操纵器力感组成；人的非确定性操纵以remnant项叠加到控制输出。",
    )
    add_body(doc, "最基本的视觉误差信号定义为：", first_line=0)
    add_equation(
        doc,
        [m_run("e(t)"), m_run("="), m_run("r(t)"), m_run("−"), m_run("y(t)")],
        1,
    )
    add_body(
        doc,
        "式中，r(t)为任务指令或目标，y(t)为飞行器输出，e(t)为显示给飞行员的控制误差。根据显示形式，模型还可引入误差变化率、输出变化率或预测量。",
    )
    add_body(doc, "总体技术路线可归纳为六个步骤：", first_line=0, after=3)
    for item in (
        "建立任务、显示、操纵器与被控对象的闭环模型；",
        "确定视觉误差、误差率和本体感觉等可用信息通道；",
        "选择补偿型、追踪型或多回路HESS结构；",
        "以目标闭环带宽和相位特性为依据设置初值；",
        "利用频域响应、时域操纵数据或联合代价函数辨识参数；",
        "通过数值仿真和人在回路试验验证并迭代。",
    ):
        add_bullet(doc, item)

    add_table(
        doc,
        ["结构层级", "主要输入", "典型环节", "主要作用"],
        [
            ["任务层", "目标与飞行状态", "任务约束和显示", "规定控制目标与可见信息"],
            ["视觉外回路", "误差及误差率", "视觉增益与前馈预测", "形成主要控制指令"],
            ["中枢处理层", "视觉与感觉信息", "纯时延和内部模型", "描述感知处理及预测"],
            ["本体感觉内回路", "操纵位移与力", "本体感觉增益", "提高快速响应并抑制过度修正"],
            ["执行层", "神经指令", "神经肌肉和操纵器动力学", "生成实际操纵输入"],
            ["随机成分", "未建模扰动", "remnant", "表示非确定性操纵与噪声"],
        ],
        [0.86, 1.35, 1.75, 2.0],
    )

    add_heading(doc, "3.1.3 核心模型与关键技术", 2)
    add_heading(doc, "视觉误差与误差率通道", 3)
    add_body(
        doc,
        "早期补偿型结构主要利用误差本身。HESS后续模型把误差率和输出率显式纳入结构，使模型能够描述驾驶员对趋势信息的利用。在高带宽任务中，误差率通道有助于提前修正；当显示噪声较大时，该通道也可能放大高频操纵。",
    )

    add_heading(doc, "中枢处理时延", 3)
    add_body(doc, "视觉感知、信息处理和动作形成通常合并为纯时延：", first_line=0)
    add_equation(
        doc,
        [y_subscript("d"), m_run("(s)"), m_run("="), m_sup([m_run("e")], [m_run("−"), tau_sub("0"), m_run("s")])],
        2,
    )
    add_body(
        doc,
        "式中，τ₀为等效中枢时延。该参数直接影响高频相位损失，是闭环稳定性和驾驶员诱发振荡分析中的敏感参数。",
    )

    add_heading(doc, "神经肌肉动力学", 3)
    add_body(doc, "神经肌肉环节通常用标准二阶系统表示：", first_line=0)
    add_equation(
        doc,
        [
            y_subscript("NM"),
            m_run("(s)"),
            m_run("="),
            m_fraction(
                [omega_nm(2)],
                [
                    m_sup([m_run("s")], [m_run("2")]),
                    m_run("+2"),
                    m_sub([m_run("ζ")], [m_run("NM", normal=True)]),
                    omega_nm(),
                    m_run("s+"),
                    omega_nm(2),
                ],
            ),
        ],
        3,
    )
    add_body(
        doc,
        "式中，ωNM为神经肌肉固有频率，ζNM为阻尼比。该环节决定操纵输出的高频滚降和共振特性，并与操纵器动力学共同影响飞行员的可实现带宽。",
    )

    add_heading(doc, "本体感觉反馈与内部模型", 3)
    add_body(
        doc,
        "本体感觉内回路利用操纵位移、速度和力反馈改善快速操纵。内部飞机模型表示飞行员对被控对象动力学的学习与预测。经适应后，飞行员等效控制器与被控对象的乘积常被概括为近似积分型开环特性：",
    )
    add_equation(
        doc,
        [
            y_subscript("p"),
            m_run("(s)"),
            y_subscript("c"),
            m_run("(s)"),
            m_run("≈"),
            m_fraction([m_sub([m_run("ω")], [m_run("c")])], [m_run("s")]),
            m_sup([m_run("e")], [m_run("−"), tau_sub("e"), m_run("s")]),
        ],
        4,
    )
    add_body(
        doc,
        "式中，Yp(s)为飞行员等效动力学，Yc(s)为被控对象，ωc为目标交越频率，τe为等效时延。该关系不是对所有任务均严格成立的固定定律，而是用于解释飞行员如何调整增益和超前滞后，使开环在交越频率附近形成相对稳定的幅相特性。",
    )

    add_heading(doc, "操纵器力感与remnant", 3)
    add_body(
        doc,
        "操纵器的刚度、阻尼、摩擦、惯量和力反馈会改变飞行员的触觉线索及神经肌肉闭环。增强型HESS模型进一步考虑运动平台和操纵器反馈。remnant用于描述确定性线性模型无法解释的操纵成分，常按随机过程处理；在参数辨识中，应避免把remnant误差全部吸收到确定性参数中。",
        after=8,
    )

    add_heading(doc, "3.1.4 模型构建与系统实现", 2)
    add_body(
        doc,
        "HESS模型的构建应从任务闭环开始，而不是先固定一组通用驾驶员参数。工程实现可按以下流程进行。",
    )
    implementation_rows = [
        ["1", "定义任务与被控对象", "明确控制变量、扰动、显示形式、操纵器和飞行器传递函数。"],
        ["2", "选择模型分支", "补偿任务采用视觉误差主通道；追踪任务增加目标前馈；多回路任务加入姿态率、本体感觉或运动线索。"],
        ["3", "确定参数集合", "至少包含视觉增益、中枢时延、神经肌肉频率和阻尼；按任务需要加入误差率、本体感觉和操纵器参数。"],
        ["4", "设置参数初值", "根据闭环交越频率、相位裕度和生理合理范围设置，降低非线性优化陷入局部极值的风险。"],
        ["5", "参数辨识", "可用频域最小二乘、时域预测误差或联合代价函数，使输出、操纵量和频谱同时匹配。"],
        ["6", "离散化与集成", "按仿真步长离散连续环节，显式处理时延、饱和、速率限制、采样与噪声。"],
    ]
    add_table(doc, ["步骤", "工作内容", "实现要点"], implementation_rows, [0.55, 1.55, 3.9])
    add_body(
        doc,
        "软件实现时，建议把视觉通道、中枢处理、神经肌肉、本体感觉、操纵器和remnant封装为独立模块，并统一定义信号方向、量纲和采样周期。参数文件应同时保存任务条件、被控对象版本和辨识数据集，防止把只适用于某一工况的参数误当作通用飞行员参数。",
    )
    add_body(
        doc,
        "对于突变动力学研究，可在基线HESS结构外增加参数更新机制。更新量既可由误差性能驱动，也可由被控对象在线辨识结果驱动。若更新速度过快，模型会产生非生理的瞬时适应；若过慢，则不能复现飞行员在异常发生后的短时补偿过程。",
        after=8,
    )

    add_heading(doc, "3.1.5 验证方法与结果", 2)
    add_body(
        doc,
        "HESS模型的验证不能只比较单一时间历程。较完整的验证应同时覆盖模型正确性、闭环特性、操纵行为和人在回路表现。",
    )
    add_table(
        doc,
        ["验证层级", "主要指标", "判定重点"],
        [
            ["数值与结构验证", "维度、极点、时延、离散稳定性", "模型连接正确，参数处于可解释范围"],
            ["频域验证", "交越频率、相位裕度、闭环峰值、相干性", "幅相特性与实验辨识结果一致"],
            ["时域验证", "均方误差、峰值误差、控制量、操纵速率", "跟踪性能和操纵活动度同时匹配"],
            ["行为特征验证", "频谱、脉冲操纵、增益变化、适应时间", "能够再现受试飞行员的主要行为模式"],
            ["人在回路验证", "操纵品质等级、工作负荷、PIO倾向", "模型结论与飞行员主观评价和试验现象相符"],
        ],
        [1.2, 2.35, 2.45],
    )
    add_body(
        doc,
        "已有研究表明，结构化HESS模型能够在多类补偿跟踪任务中给出合理的闭环带宽、操纵活动度和稳定性趋势；多回路与增强型模型又把姿态率、本体感觉、运动平台和操纵器力感纳入分析。后续研究还用该框架分析突变动力学、适应过程、工作负荷以及驾驶员诱发振荡。",
    )
    add_body(
        doc,
        "验证结果的解释应区分结构有效性和参数可迁移性。某一实验中拟合良好，只能说明该结构和参数在相应任务条件下有效。跨飞行员、跨被控对象和跨显示条件使用时，应重新辨识或至少开展灵敏度分析。对于数字飞行员系统，建议保留参数置信区间和多组代表性飞行员参数，而不是只使用单一最优值。",
        after=8,
    )

    add_heading(doc, "参考文献", 1)
    references = [
        "[1] Hess R A. Structural Model of the Adaptive Human Pilot. Journal of Guidance and Control, 1980, 3(5): 416–423. DOI: 10.2514/3.56015.",
        "[2] Hess R A. Unified Theory for Aircraft Handling Qualities and Adverse Aircraft Pilot Coupling. Journal of Guidance, Control, and Dynamics, 1997, 20(6): 1141–1148. DOI: 10.2514/2.4169.",
        "[3] Hess R A. Simplified Approach for Modelling Pilot Pursuit Control Behaviour in Multi-Loop Flight Control Tasks. Proceedings of the Institution of Mechanical Engineers, Part G, 2006, 220(2): 85–102. DOI: 10.1243/09544100JAERO33.",
        "[4] Hess R A. Modeling Human Pilot Adaptation to Flight Control Anomalies and Changing Task Demands. Journal of Guidance, Control, and Dynamics, 2009, 32(3): 756–765. DOI: 10.2514/1.41215.",
        "[5] Hess R A, Moore J K. A Digital Pilot for Adaptive Aircraft Control. AIAA Guidance, Navigation, and Control Conference, 2013. AIAA 2013-4911.",
        "[6] Zaychik K B, Cardullo F M, George G, Kelly L. Evaluating Effectiveness of Modeling Motion System Feedback in the Enhanced Hess Structural Model of the Human Operator. NASA NTRS, 2009.",
        "[7] Bachelder E N, Hess R A, Aponso B L, Godfroy-Cooper M. Linking the Pilot Structural Model and Pilot Workload. AIAA SciTech Forum, 2018. AIAA 2018-0533.",
        "[8] Jakimovska K, et al. Pilot Model Identification and Validation for Sudden Changes in Controlled Dynamics. AIAA SciTech Forum, 2023. DOI: 10.2514/6.2023-0541.",
    ]
    for ref in references:
        p = doc.add_paragraph()
        set_paragraph_format(p, after=3, line=1.15, first_line=None)
        p.paragraph_format.left_indent = Inches(0.2)
        p.paragraph_format.hanging_indent = Inches(0.2)
        r = p.add_run(ref)
        set_run_font(r, size=9.5)

    doc.core_properties.title = "HESS模型结构化介绍"
    doc.core_properties.subject = "数字飞行员典型建模方法调研中的HESS模型章节"
    doc.core_properties.author = ""
    doc.core_properties.keywords = "数字飞行员, HESS模型, 飞行员模型, OMML, 公式编辑器"
    doc.save(OUTPUT)

    with ZipFile(OUTPUT) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    counts = {
        "oMathPara": xml.count("<m:oMathPara>"),
        "fractions": xml.count("<m:f>"),
        "superscripts": xml.count("<m:sSup>") + xml.count("<m:sSubSup>"),
        "subscripts": xml.count("<m:sSub>") + xml.count("<m:sSubSup>"),
    }
    print(f"Created: {OUTPUT}")
    print(f"Size: {OUTPUT.stat().st_size} bytes")
    print(f"OMML counts: {counts}")


if __name__ == "__main__":
    build_document()
