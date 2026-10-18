from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/reports/数字飞行员HESS模型发展路径与扩展研究调研报告.docx"

BLACK = RGBColor(0, 0, 0)
NAVY = RGBColor(31, 55, 86)
MUTED = RGBColor(89, 89, 89)
WHITE = RGBColor(255, 255, 255)
BLUE = RGBColor(47, 84, 150)
LIGHT_BLUE = "EAF0F7"
LIGHT_GRAY = "F4F5F7"
TABLE_BORDER = "D9D9D9"


def set_run_font(
    run: Any,
    *,
    size: float = 10.5,
    bold: bool = False,
    color: RGBColor = BLACK,
    italic: bool = False,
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
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    run.font.color.rgb = color


def set_style_font(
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
    fmt = style.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line_spacing


def add_page_number(paragraph: Any) -> None:
    paragraph.add_run("第 ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    paragraph._p.append(field)
    paragraph.add_run(" 页")
    for run in paragraph.runs:
        set_run_font(run, size=8.5, color=MUTED)


def configure(document: Document) -> None:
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

    set_style_font(document.styles["Normal"], size=10.5, after=5.5, line_spacing=1.30)
    set_style_font(document.styles["Title"], size=24, bold=True, after=12, line_spacing=1.05)
    set_style_font(document.styles["Subtitle"], size=13, color=MUTED, after=14, line_spacing=1.10)
    set_style_font(document.styles["Heading 1"], size=15.5, bold=True, before=13, after=7, line_spacing=1.10)
    set_style_font(document.styles["Heading 2"], size=12.5, bold=True, before=9, after=5, line_spacing=1.10)
    set_style_font(document.styles["Heading 3"], size=11, bold=True, before=7, after=4, line_spacing=1.10)
    set_style_font(document.styles["List Bullet"], size=10.5, after=3.5, line_spacing=1.20)
    set_style_font(document.styles["List Number"], size=10.5, after=3.5, line_spacing=1.20)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = header.add_run("数字飞行员典型建模方法调研  HESS模型发展路径")
    set_run_font(run, size=8.5, color=MUTED)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    add_page_number(footer)

    document.core_properties.title = "数字飞行员HESS模型发展路径与扩展研究调研报告"
    document.core_properties.subject = "HESS结构驾驶员模型、追踪模型、多回路模型与自适应模型发展综述"
    document.core_properties.author = "数字飞行员项目组"
    document.core_properties.keywords = "数字飞行员, HESS, Structural Pilot Model, Pilot Model, PIO, Human-in-the-loop"


def hyperlink(paragraph: Any, text: str, url: str) -> None:
    relation = paragraph.part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relation)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "2F5496")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:ascii"), "Arial")
    fonts.set(qn("w:hAnsi"), "Arial")
    fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    props.extend([fonts, color, underline])
    text_node = OxmlElement("w:t")
    text_node.text = text
    run.extend([props, text_node])
    link.append(run)
    paragraph._p.append(link)


def heading(document: Document, text: str, level: int = 1) -> Any:
    paragraph = document.add_paragraph(style=f"Heading {level}")
    paragraph.paragraph_format.keep_with_next = True
    run = paragraph.add_run(text.replace("：", " ").replace(":", " "))
    set_run_font(run, size=15.5 if level == 1 else 12.5 if level == 2 else 11, bold=True)
    return paragraph


def para(document: Document, text: str, *, lead: str | None = None) -> Any:
    paragraph = document.add_paragraph(style="Normal")
    paragraph.paragraph_format.widow_control = True
    if lead:
        r = paragraph.add_run(lead)
        set_run_font(r, bold=True)
    r = paragraph.add_run(text)
    set_run_font(r)
    return paragraph


def bullet(document: Document, text: str) -> Any:
    paragraph = document.add_paragraph(style="List Bullet")
    run = paragraph.add_run(text)
    set_run_font(run)
    return paragraph


def numbered(document: Document, text: str) -> Any:
    paragraph = document.add_paragraph(style="List Number")
    run = paragraph.add_run(text)
    set_run_font(run)
    return paragraph


def shade(cell: Any, fill: str) -> None:
    props = cell._tc.get_or_add_tcPr()
    shd = props.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        props.append(shd)
    shd.set(qn("w:fill"), fill)


def borders(table: Any) -> None:
    props = table._tbl.tblPr
    node = props.find(qn("w:tblBorders"))
    if node is None:
        node = OxmlElement("w:tblBorders")
        props.append(node)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        item = node.find(qn(f"w:{edge}"))
        if item is None:
            item = OxmlElement(f"w:{edge}")
            node.append(item)
        item.set(qn("w:val"), "single")
        item.set(qn("w:sz"), "5")
        item.set(qn("w:color"), TABLE_BORDER)


def cell_margins(cell: Any, value: int = 75) -> None:
    props = cell._tc.get_or_add_tcPr()
    margins = props.first_child_found_in("w:tcMar")
    if margins is None:
        margins = OxmlElement("w:tcMar")
        props.append(margins)
    for edge in ("top", "start", "bottom", "end"):
        item = margins.find(qn(f"w:{edge}"))
        if item is None:
            item = OxmlElement(f"w:{edge}")
            margins.append(item)
        item.set(qn("w:w"), str(value))
        item.set(qn("w:type"), "dxa")


def table(
    document: Document,
    headers: list[str],
    rows: Iterable[Iterable[object]],
    widths: list[float],
    *,
    font_size: float = 8.6,
) -> Any:
    values = [list(row) for row in rows]
    t = document.add_table(rows=1, cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    borders(t)
    hdr = t.rows[0]
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    hdr._tr.get_or_add_trPr().append(repeat)
    for cell, label, width in zip(hdr.cells, headers, widths, strict=True):
        cell.width = Inches(width)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        cell_margins(cell)
        shade(cell, "1F3756")
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(label)
        set_run_font(r, size=font_size, bold=True, color=WHITE)
    for row_index, row_values in enumerate(values):
        row = t.add_row()
        no_split = OxmlElement("w:cantSplit")
        row._tr.get_or_add_trPr().append(no_split)
        if row_index % 2:
            for cell in row.cells:
                shade(cell, LIGHT_BLUE)
        for cell, value, width in zip(row.cells, row_values, widths, strict=True):
            cell.width = Inches(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell_margins(cell)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.10
            r = p.add_run(str(value))
            set_run_font(r, size=font_size)
    spacer = document.add_paragraph()
    spacer.paragraph_format.space_after = Pt(1)
    return t


def page_break(document: Document) -> None:
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def add_reference(document: Document, index: int, text: str, url: str) -> None:
    p = document.add_paragraph(style="Normal")
    p.paragraph_format.left_indent = Inches(0.22)
    p.paragraph_format.first_line_indent = Inches(-0.22)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(f"[{index}] {text} ")
    set_run_font(r, size=9.1)
    hyperlink(p, "在线来源", url)


def build() -> Path:
    document = Document()
    configure(document)

    # Cover
    for _ in range(5):
        document.add_paragraph()
    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = title.add_run("数字飞行员HESS模型发展路径与扩展研究调研报告")
    set_run_font(r, size=24, bold=True)
    sub = document.add_paragraph(style="Subtitle")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("典型建模方法  核心模型谱系  扩展工作  工程路线")
    set_run_font(r, size=13, color=MUTED)
    document.add_paragraph()
    meta = document.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = meta.add_run("检索截止 2026年10月17日\n适用对象 数字飞行员建模与仿真研究")
    set_run_font(r, size=11, color=MUTED)
    document.add_paragraph()
    scope = document.add_paragraph()
    scope.alignment = WD_ALIGN_PARAGRAPH.CENTER
    scope.paragraph_format.left_indent = Inches(0.55)
    scope.paragraph_format.right_indent = Inches(0.55)
    r = scope.add_run(
        "本报告以Ronald A. Hess公开发表的结构驾驶员模型及其后续分支为主线，"
        "并核对直接扩展、工程应用和相邻替代路线。报告中的“完整发展路径”指公开可检索的核心模型演化，"
        "不等同于对所有引用Hess论文的穷尽罗列。"
    )
    set_run_font(r, size=10, color=MUTED)

    page_break(document)
    heading(document, "摘要", 1)
    para(
        document,
        "Hess模型最适合被理解为一组围绕人工操纵闭环逐步演化的方法，而不是单一固定传递函数。"
        "1978—1980年的双回路和结构模型用视觉误差、误差率、神经肌肉动力学、操纵装置本体感觉反馈及内部飞机模型解释驾驶员的适应性；"
        "1981年以后形成追踪与预见控制支线；1997年的修订结构模型把操纵品质、力感系统和不利驾驶员—飞机耦合统一到同一分析框架；"
        "2006—2008年又形成面向多回路和非线性仿真的简化追踪模型；2009—2016年形成面向突变动力学、故障和失控事件的自适应分支。"
        "这四条支线共享“驾驶员根据被控对象调节控制策略”的思想，但结构和参数并不相同。[1–13]"
    )
    para(
        document,
        "检索到的后续研究主要沿五个方向推进：增加视觉阈值、前庭和座椅触觉等感知通道；用飞行或模拟器数据辨识结构参数；"
        "把模型扩展到多轴、多回路和完整任务；面向PIO、故障和失控引入切换、自适应或模糊逻辑；把Hess响应层嵌入认知决策、"
        "任务规划和人机协同架构。[14–28] 这些工作表明，Hess模型在数字飞行员中最有价值的位置是连续操纵响应层，"
        "而不是感知、决策、程序执行和安全监督的全部代理。"
    )
    para(
        document,
        "对本项目的建议是采用分层混合路线：任务与认知层产生目标和模式，Hess结构模型负责内回路连续操纵，"
        "操纵装置模型把力、位移和力感闭合，飞机与飞控模型提供真实被控对象，独立安全层限制权限、包线和异常输出。"
        "先完成单轴、定常、可辨识的基线，再增加预见、多回路和故障自适应。每次扩展都应保留模型谱系标签、参数来源、"
        "适用任务和验证证据，避免把工程启发式参数误写成Hess原始模型的生理常数。"
    )

    heading(document, "核心结论", 2)
    bullet(document, "Hess模型的核心贡献是把驾驶员的主要等效补偿能力归因于操纵装置本体感觉反馈和驾驶员内部飞机模型，而不只是视觉误差通道。")
    bullet(document, "1997年修订模型是结构模型、操纵品质指标和APC/PIO分析的关键节点；2006年以后简化多回路模型与原始结构模型应分开标注。")
    bullet(document, "2009—2016年的故障自适应模型主要通过每个回路的内外增益变化描述再适应，并明确省略了原始结构模型中的本体感觉反馈，因此不能直接称为原模型的同一套方程。")
    bullet(document, "后续研究已经证明Hess框架可与运动线索、主动侧杆、任务规划、认知决策、模糊逻辑和参数辨识结合，但多数证据仍来自特定任务、特定飞机或小样本模拟器实验。")
    bullet(document, "数字飞行员的工程目标应从“复现一个Hess方框图”转为“建立可追溯、可辨识、可验证的分层操纵行为模型”。")

    heading(document, "检索与证据边界", 2)
    table(
        document,
        ["证据层级", "纳入标准", "在报告中的用途"],
        [
            ["一级", "Hess本人论文、NASA/NTRS、期刊正式页面、公开论文全文", "确定模型结构、年份、公式含义和作者结论"],
            ["二级", "他人同行评审论文、学位论文、机构技术报告", "确定直接扩展、复现、辨识和工程应用"],
            ["三级", "综述和项目内部文档", "建立方法分类、校核项目实现；不用于替代原始证据"],
        ],
        [1.0, 2.8, 2.7],
        font_size=9,
    )
    para(
        document,
        "检索覆盖Hess个人公开发表目录、NASA Technical Reports Server、AIAA、SAGE、IEEE、Elsevier、Wiley、"
        "TU Delft等机构库，以及本项目的模型实现与配置。对无法获得全文的早期论文，以作者目录和数据库摘要核对书目信息；"
        "涉及结构差异的判断尽量使用可获取全文。"
    )

    page_break(document)
    heading(document, "1 数字飞行员典型建模方法", 1)
    para(
        document,
        "数字飞行员可以服务于操纵品质评估、飞控设计、训练仿真、任务级自主和人机协同。不同用途需要不同层级的模型。"
        "若目标是闭环稳定性与PIO风险，频域和结构模型最直接；若目标是程序执行、态势理解和决策，必须增加认知与任务层；"
        "若目标是个体化预测，则需要数据辨识或数据驱动模型。"
    )
    table(
        document,
        ["方法族", "典型代表", "主要输出", "优势", "主要限制", "适合数字飞行员的位置"],
        [
            ["准线性与频域", "McRuer交叉频率、Neal–Smith、描述函数", "等效传递函数、交叉频率、相位裕度", "参数少，便于稳定性和操纵品质分析", "高层认知、非线性和切换能力弱", "基线控制器与分析基准"],
            ["结构与生理启发", "Hess SPM、前庭和神经肌肉模型", "视觉到力或位移的连续响应", "结构可解释，可显式表示力感、延迟和本体反馈", "参数依赖任务与装置，常采用准线性假设", "连续操纵响应核心"],
            ["最优控制", "OCM、LQG、模型预测控制", "最优反馈增益和控制序列", "目标函数清楚，适合多变量系统", "代价函数和内部模型假设不一定等同真实驾驶员", "规范上界、规划与对照模型"],
            ["认知与任务", "SOP、ACT-R、QN-ACTR、RPD", "模式切换、程序步骤、注意与决策", "能解释任务时序和有限认知资源", "连续操纵动力学通常过于简化", "任务管理与决策层"],
            ["数据驱动", "系统辨识、贝叶斯模型、神经网络、强化学习", "个体参数、状态估计或策略", "能拟合个体差异和非线性", "外推和安全解释困难，依赖数据覆盖", "参数估计、残差修正和策略学习"],
            ["混合分层", "认知层加Hess加安全监督", "从任务目标到操纵输入的完整链", "兼顾可解释性、任务完整性和工程约束", "接口和验证成本高", "完整数字飞行员推荐架构"],
        ],
        [0.88, 1.05, 1.08, 1.22, 1.25, 1.20],
        font_size=7.8,
    )
    para(
        document,
        "Hess模型属于结构与生理启发方法。它比单一交叉频率模型更适合研究操纵装置、力感、视觉或运动线索及APC/PIO；"
        "但它不负责解析检查单、生成航路、理解语义指令或进行故障诊断。数字飞行员应把这些功能放在Hess模型之外，通过明确接口耦合。"
    )

    heading(document, "2 Hess模型的核心思想", 1)
    heading(document, "2.1 原始结构模型", 2)
    para(
        document,
        "Hess在1978年的双回路模型中把人的手动控制描述为外部视觉误差回路和内部本体感觉回路。1979年的脉冲控制论文进一步解释了"
        "间歇、脉冲式操纵的可能来源。随后发表的《Structural Model of the Adaptive Human Pilot》建立了完整结构框架：驾驶员从显示中获得"
        "误差及误差率信息，通过中枢延迟和神经肌肉系统形成操纵力；操纵装置反馈为驾驶员提供本体感觉；驾驶员内部飞机模型近似"
        "“操纵引起的飞机输出变化率”；输出端附加remnant表示内部模型误差、未建模行为和时变性。[2–3]"
    )
    para(
        document,
        "原始论文的重要信息不是某一组固定增益，而是适应机理：驾驶员根据被控对象改变内部等效环节，使开环在主要控制带宽附近接近"
        "积分特性和目标交叉频率。误差率可连续获得，但控制动作可能表现为间歇或脉冲。该模型同时解释平均响应和remnant频谱，"
        "因此比只拟合平均传递函数多出一个行为统计层。"
    )

    heading(document, "2.2 1997年修订结构模型", 2)
    para(
        document,
        "1997年的统一理论是Hess结构模型成熟化的关键文献。[4] 修订模型保留视觉误差、误差率、中枢延迟、神经肌肉和本体感觉回路，"
        "并把操纵装置力感环节显式纳入内回路。模型用开关区分以误差为主、带本体感觉反馈的正常追踪，与以误差率为主、"
        "弱化本体感觉反馈的APC/PIO状态；还可接入位移或力感知操纵装置以及角速度、角加速度等前庭线索。"
    )
    para(
        document,
        "论文中的典型神经肌肉环节采用二阶形式，示例参数为自然频率10 rad/s、阻尼比0.7，中枢延迟示例为0.2 s。"
        "本体感觉反馈环节可随被控对象选择K(s+a)、K或K/(s+a)等形式，使驾驶员—飞机开环在交叉频率附近满足"
        "YpYc≈(ωc/s)e^(−τe s)。论文分析中常用ωc=2 rad/s，并以最小闭环阻尼约0.15构造操纵品质边界。"
        "这些数值是具体分析设置或名义值，不应当被写成所有飞行员、飞机和任务都适用的生理常数。"
    )
    table(
        document,
        ["模块", "物理或行为含义", "主要参数", "工程注意事项"],
        [
            ["视觉误差与误差率", "读取指令和飞机响应差异，并形成比例或趋势信息", "视觉增益、误差率通道、观察阈值", "显示格式和带宽会改变等效参数"],
            ["中枢延迟", "感知、处理和运动指令传播的等效延迟", "τ0或τe", "应从任务数据估计并给出不确定区间"],
            ["神经肌肉系统", "手臂与肌肉的动态响应", "ωNM、ζNM", "不可用单个低通替代后仍声称与原模型完全等价"],
            ["操纵装置力感", "力、位移、阻尼、刚度和惯性耦合", "YFS及单位映射", "力到仿真器归一化命令必须实测标定"],
            ["本体感觉和内部模型", "由手和操纵装置感知操纵后果并形成主要等效补偿", "YPF结构和增益", "是原始SPM的识别特征，不宜在不说明的情况下删除"],
            ["前庭和运动线索", "感知角速度、加速度及平台运动", "前庭阈值、滤波和平台动态", "需要把人体感觉与运动平台线索分开"],
            ["remnant", "表示未建模、时变和随机成分", "谱形、幅值、注入位置", "应由数据验证，不能作为吸收所有误差的任意噪声"],
        ],
        [1.22, 2.05, 1.20, 2.05],
        font_size=8.2,
    )

    heading(document, "2.3 模型可解释的范围", 2)
    bullet(document, "可解释：定常或分段定常追踪、操纵装置力感影响、视觉和运动线索、驾驶员—飞机闭环带宽、操纵品质和一部分APC/PIO现象。")
    bullet(document, "需要扩展：多轴交叉耦合、完整飞行阶段、突变动力学、故障识别、预见控制、工作负荷与间歇操纵。")
    bullet(document, "不直接解释：语义理解、程序性任务、航路与能源管理、故障诊断、团队协同和规则遵从。")
    bullet(document, "不能直接证明：某组参数等同真实飞行员生理参数，或仿真中表现良好即可外推到所有飞行员和真实飞行。")

    heading(document, "3 Hess模型完整发展路径", 1)
    para(
        document,
        "下表按模型结构变化而不是仅按年份罗列论文。早期结构模型、追踪与预见模型、简化多回路模型和故障自适应模型分别形成支线；"
        "同一时期的操纵品质、力感和模拟器逼真度研究又为这些支线提供评价指标和应用场景。"
    )
    table(
        document,
        ["阶段", "代表工作", "结构或方法变化", "对数字飞行员的意义"],
        [
            ["1978—1980 基础", "双回路、脉冲控制、Adaptive Human Pilot", "建立视觉外环、本体感觉内环、内部飞机模型、神经肌肉和remnant", "形成可解释连续操纵核心"],
            ["1981—1988 追踪与预见", "Pursuit Tracking；直升机近地预见", "从补偿追踪扩展到目标信息前馈和低频被控对象逆；处理未来轨迹", "为航迹预览、着舰和近地机动提供接口"],
            ["1983—1991 工程化", "操纵装置、延迟、运动线索、力感、PIO、模拟器逼真度", "把座舱接口和感知线索纳入闭环，形成操纵品质应用", "可评估侧杆、操纵盘、踏板和运动平台"],
            ["1997—2002 统一理论", "Unified Theory；非线性APC/PIO；多轴逼真度；直升机任务分析", "修订结构模型，提出HQSF和APC/PIO切换假设，扩展多轴和任务分析", "把模型从跟踪预测提升到设计评价工具"],
            ["2006—2008 简化多回路", "简化追踪模型；计算机仿真生成模型", "按顺序闭合输出率和输出误差回路；从频域增益选择转为时域生成", "适合六自由度、非线性飞机和任务级仿真"],
            ["2009—2016 故障自适应", "突变动力学、变化检测、失控、异常与任务需求", "以触发器和每回路Kr、Kp增益变化描述再适应；扩展多轴非线性", "适合故障、损伤、飞控异常和失控研究"],
            ["2017—2026 融合应用", "脉冲与工作负荷、智能多回路、旋翼机、主动侧杆、独立复现", "与PWM、工作负荷指标、模糊逻辑、任务规划、参数辨识和装置故障模型结合", "转向混合数字飞行员和安全评估"],
        ],
        [1.05, 1.55, 2.32, 1.70],
        font_size=7.9,
    )

    heading(document, "3.1 基础结构线", 2)
    para(
        document,
        "1978年的双回路模型给出结构起点；1979年的脉冲控制论文讨论间歇性；1979年提交、1980年卷期刊出的结构模型形成通常所称的"
        "Hess Structural Pilot Model。后续引用中常同时出现1979和1980两个年份，这是提交或会议信息与期刊卷期年份差异造成的，"
        "本报告在书目中按1980年期刊卷期著录。[1–3]"
    )

    heading(document, "3.2 追踪与预见线", 2)
    para(
        document,
        "1981年的追踪模型把目标运动信息引入驾驶员控制。论文指出，pursuit模型包含compensatory模型；目标率经过等效均衡后形成前馈，"
        "可在低频近似被控对象的逆，而低增益输出反馈减小相位下垂。[5] 1988年的直升机近地机动研究进一步使用预见控制。"
        "这条路线适合任务目标可预知的场景，例如进近、着舰、低空航迹和编队，但预见时间必须与视景、速度和任务几何关联。"
    )

    heading(document, "3.3 操纵品质与APC/PIO线", 2)
    para(
        document,
        "1983—1991年的工作连续研究操纵装置特性、人工延迟、运动线索、力感系统、模拟器逼真度和PIO。1997年统一理论用修订结构模型"
        "建立Handling Qualities Sensitivity Function，并在32个构型上对比NT-33A和TIFS数据。[4] 其APC/PIO假设认为，在高要求任务、"
        "不利飞机动力学和触发事件共同出现时，驾驶员可能从带本体感觉内部模型的误差追踪退化到误差率追踪。1998—2000年的研究又把"
        "滚转棘轮、执行机构饱和和线索利用纳入分析。该分支的价值在于解释“为什么某种飞控、力感或延迟会诱发不利耦合”，"
        "而不只是给出是否稳定。"
    )

    heading(document, "3.4 简化多回路仿真线", 2)
    para(
        document,
        "2006年的简化追踪模型使用顺序闭环构造内层输出率反馈和外层输出误差反馈，可应用于任意可稳定化飞机，"
        "并用于估计可控性限制、有效延迟、视觉线索退化和驾驶员激进程度。[7] 2008年的工作把原先频域中的增益选取改为时域计算，"
        "从而更便于与六自由度旋翼机和无尾战斗机的非线性仿真结合。[8] 这一路线提高了任务仿真的可用性，但模型结构已经简化，"
        "实现时应标记为Hess simplified pursuit model，而不是原始SPM的逐项复现。"
    )

    heading(document, "3.5 故障与失控自适应线", 2)
    para(
        document,
        "2009年的突变动力学模型在简化追踪框架中加入性能触发和增益再适应，每个回路主要调整内回路Kr和外回路Kp。[9]"
        "论文明确说明该模型与结构驾驶员模型不同，最明显的差异是没有原SPM的本体感觉反馈。2012年的研究用结构模型讨论飞行员对时变"
        "飞机动力学的检测；2014年把自适应模型用于潜在失控事件；2016年扩展到多轴、耦合旋翼机和非线性Generic Transport Model，"
        "并给出桌面人在环示例。[10–13] 2023年TU Delft团队复现、扩展并验证该自适应逻辑，结论是触发和增益变化可以描述部分趋势，"
        "但仍需要更多实验数据改进适用性和定量预测。[26]"
    )

    heading(document, "3.6 四条主线不能混为一个模型", 2)
    table(
        document,
        ["分支", "本体感觉内环", "预见或目标前馈", "多回路生成", "突变后参数更新", "推荐名称"],
        [
            ["原始和修订SPM", "核心特征", "可选扩展", "早期多为单轴", "通过等效结构适应，不一定显式在线更新", "Hess结构驾驶员模型"],
            ["追踪与预见", "可保留", "核心特征", "任务相关", "通常非重点", "Hess追踪或预见模型"],
            ["简化多回路", "不等同原SPM", "追踪结构", "核心特征", "可在仿真中调整", "Hess简化多回路追踪模型"],
            ["故障自适应", "2009分支明确省略", "追踪输入", "支持多轴扩展", "Kr与Kp等增益按触发逻辑变化", "Hess自适应追踪模型"],
        ],
        [1.15, 1.10, 1.18, 1.10, 1.60, 1.35],
        font_size=8.0,
    )

    heading(document, "4 其他研究者的直接扩展和应用", 1)
    para(
        document,
        "本节只把结构、参数或评价逻辑明确承接Hess的工作列为直接扩展。仅在引言中引用Hess、但采用完全不同方程的研究列为相邻路线。"
    )

    heading(document, "4.1 感知和运动线索", 2)
    para(
        document,
        "Qu、Wei和Guan在2001年用神经网络感受器模型表示观察阈值和噪声，扩展了结构模型中的感觉环节，并报告稳定增益范围有所扩大。[14]"
        "George、Cardullo、Zaychik等人在George–Cardullo–Hess框架中加入运动平台动力学、运动线索算法、半规管、耳石、座椅和触觉通道，"
        "再用自动参数辨识方法校准模型；2009年NASA报告使用垂直运动模拟器数据进行初步评价。[16] 这些研究说明，运动线索不能简单作为"
        "飞机角速度直接反馈给驾驶员，平台洗出算法和感觉阈值会改变有效线索。"
    )

    heading(document, "4.2 参数辨识与个体化", 2)
    para(
        document,
        "Cameron的博士论文系统研究结构模型参数辨识及其用于初步操纵品质评估的可能性。[15] Hess和Moore在2013年进一步采用"
        "直接参数化innovation、Kalman滤波和优化，从时域追踪数据估计视觉前向和本体感觉回路的有限参数，并在四个简单被控对象和"
        "运输机巡航任务上演示HQSF重建。[11] 该研究只展示了每个任务一名熟练受试者的一次试验，因此更适合作为辨识方法证明，"
        "不能据此给出群体通用参数。"
    )
    para(
        document,
        "对数字飞行员而言，参数应分为三类：跨任务相对稳定的个体参数、由飞机和操纵装置决定的环境参数、由任务和显示决定的策略参数。"
        "把三类参数同时自由拟合会造成可辨识性不足。推荐先固定装置和飞机模型，再估计延迟、增益和remnant；最后用跨任务数据验证"
        "哪些参数可以迁移。"
    )

    heading(document, "4.3 多回路、任务和完整仿真", 2)
    para(
        document,
        "Efremov和Ogloblin在2006—2010年的工作中修改视觉前向和内回路环节，通过最小化误差方差调整参数，用于复杂飞行任务和"
        "驾驶员在环研究。[17] Heffley在Task–Pilot–Vehicle框架中采用与Hess形式相近的嵌套率、姿态、速度和位置回路，"
        "把飞行段决策与飞机模型连接，支持固定翼、直升机、STOVL和倾转旋翼机等多段任务。[18] 这类工作把“单一跟踪实验”扩展为"
        "“包含任务阶段的闭环仿真”，但应区分任务控制逻辑与Hess结构本身。"
    )
    para(
        document,
        "Ji、Lu、White和Chen在2022年构建先进旋翼机驾驶员模型：Hess结构模型承担稳定，preview control承担轨迹跟踪，"
        "tau guidance承担轨迹规划，并在湍流中的蛇形任务上研究风、湍流和增稳系统权限对操纵品质的影响。[24] 这一架构直接支持"
        "“Hess作为连续响应层”的分层路线。"
    )

    heading(document, "4.4 PIO、失控和智能自适应", 2)
    para(
        document,
        "Xu和Wu在2021年以Hess故障自适应框架为基础，针对适应逻辑和参数选择依赖经验的问题，引入模糊逻辑描述飞行员在飞控异常时的"
        "判断和策略切换；模型覆盖俯仰和滚转多回路，并用时频PIO指标评价六类异常工况。[23] 这是一项直接扩展，但论文中的模糊规则仍"
        "需要以人在环数据标定，不能因加入“智能”逻辑就自动获得个体真实性。"
    )
    para(
        document,
        "Jones在2020年把Hess结构模型嵌入任务相关开环PIO预测，显式考虑神经肌肉、操纵装置和前庭通道，并用主观评价修改预测边界。[22]"
        "Liu等人在2023年用飞行试验和频域数据建立舰载机纵向俯仰Hess模型，再按飞机构型相似度从25个构型库中匹配模型，"
        "用于复杂海况下的驾驶员响应预测。[25] 前者强调任务幅值和装置动力学，后者强调构型迁移，均说明驾驶员模型不能与任务和飞机脱离。"
    )

    heading(document, "4.5 工作负荷和间歇操纵", 2)
    para(
        document,
        "NASA团队在2017—2018年把Hess结构模型与脉宽调制、脉宽—幅值调制和连续幅值限幅控制方式结合，并提出综合工作负荷、"
        "跟踪性能和本体感觉反馈的Pilot Cost Index。[19–20] 该方向回应了连续准线性模型难以描述脉冲操纵的问题。"
        "目前证据仍属初步，工程使用时应同时保留连续和间歇假设，用控制输入的驻留时间、脉冲宽度和幅值分布决定选型。"
    )

    heading(document, "4.6 认知决策与Hess响应层", 2)
    para(
        document,
        "Hu、Li和Zhang在2018年提出基于贝叶斯框架的数字飞行员，将感知、决策和响应分开：决策层使用Recognition-Primed Decision，"
        "响应层使用Hess结构模型。[21] 这项工作的重要价值在于明确模型分工。Hess模型可以把目标转换为连续操纵动作，但不等同于"
        "驾驶员的全部认知过程。对复杂数字飞行员，应在Hess输入端定义任务目标、模式和注意状态，在输出端定义力或位移及其物理单位。"
    )

    heading(document, "4.7 2023—2026年的复现和新应用", 2)
    para(
        document,
        "Jakimovska、Pool、van Paassen和Mulder在2023年复现并扩展Hess自适应模型，触发函数比较当前跟踪性能和已存储的名义状态，"
        "再按偏离名义状态的误差事件调整增益。作者认为模型能够表达部分适应趋势，但需要更多实验数据提高适用性和预测精度。[26]"
        "这项独立复现为模型边界提供了比单纯再应用更强的证据。"
    )
    para(
        document,
        "Sun和Sun在2026年把Hess结构模型与主动侧杆和简化俯仰飞机模型结合，研究非指令振荡故障。其结果显示，"
        "约0.72 Hz以下的驾驶员附加控制可能抑制故障，高于该频率时可能放大俯仰跟踪误差。[28] 该阈值来自特定模型和装置，"
        "不能直接外推，但展示了Hess模型在设备级故障传播分析中的现实用途。"
    )
    para(
        document,
        "Habboush和Yildiz在2026年提出带反应延迟和操纵器饱和的MRAC型自适应驾驶员模型，并用Lyapunov–Krasovskii方法给出稳定性分析，"
        "在747纵向仿真中相对固定模型降低了70%的俯仰跟踪误差，但增加了操纵努力。[27] 该模型引用Hess结构和故障自适应工作，"
        "但其方程基础是模型参考自适应控制，应归为“受Hess问题启发的相邻自适应路线”，而不是Hess SPM的直接升级版。"
    )

    table(
        document,
        ["研究", "年份", "承接关系", "新增能力", "主要证据和限制"],
        [
            ["Qu等", "2001", "直接扩展感知模块", "观察阈值、噪声、神经网络感受器", "分析性结果；生理含义和跨任务有效性有限"],
            ["Cameron；Hess与Moore", "2002；2013", "结构参数辨识", "从时域数据估计视觉和本体感觉参数", "示范规模小；需多受试者和交叉验证"],
            ["George–Cardullo–Hess", "2006—2009", "直接扩展线索通道", "平台、前庭、座椅和触觉", "有模拟器数据；参数多、辨识困难"],
            ["Heffley TPV", "2010", "Hess形式的任务级工程化", "嵌套多回路和多段任务", "完整任务能力强；不等于原始SPM"],
            ["Bachelder等", "2017—2018", "直接扩展操纵形式", "脉冲、限幅、工作负荷指标", "初步关系；需更广泛人在环数据"],
            ["Hu等", "2018", "Hess作为响应层", "感知—决策—响应分层", "适合数字飞行员；认知参数与控制参数需分别验证"],
            ["Jones", "2020", "直接用于任务PIO", "NMS、装置、前庭及任务输入幅值", "有主观评价对比；边界依场景调整"],
            ["Xu与Wu", "2021", "直接扩展故障自适应", "多回路、模糊判断、时频PIO", "规则和参数仍需真实数据辨识"],
            ["Ji等", "2022", "Hess稳定层加预见和tau guidance", "多线索、多通道、多策略任务", "旋翼机蛇形任务；迁移到固定翼需重验证"],
            ["Jakimovska等", "2023", "独立复现Hess自适应", "触发和增益适应验证", "支持定性趋势；作者明确要求更多实验数据"],
            ["Sun与Sun", "2026", "直接集成装置故障模型", "主动侧杆振荡故障传播", "装置和模型特定；实验为间接验证"],
            ["Habboush与Yildiz", "2026", "相邻自适应路线", "反应延迟、饱和、稳定性证明", "仿真验证；不是SPM同方程"],
        ],
        [1.35, 0.65, 1.35, 1.65, 2.00],
        font_size=7.6,
    )

    heading(document, "5 对数字飞行员建模路线的启示", 1)
    heading(document, "5.1 推荐分层架构", 2)
    table(
        document,
        ["层级", "职责", "推荐模型", "与Hess的接口"],
        [
            ["任务与程序层", "飞行阶段、检查单、模式和任务目标", "SOP状态机、行为树、规划器", "输出目标姿态、航迹、速度和任务优先级"],
            ["感知与认知层", "注意、线索融合、识别和决策", "QN-ACTR、RPD、贝叶斯估计或规则", "输出可见误差、注意状态、延迟和模式切换"],
            ["连续操纵层", "把目标和状态转换为力或位移", "Hess SPM；必要时追踪、多回路或自适应支线", "输入误差与线索，输出物理操纵量"],
            ["操纵装置层", "力感、行程、死区、摩擦、限幅和速率", "实测装置模型", "闭合本体感觉，完成N、deg、ratio单位映射"],
            ["飞机与飞控层", "飞机动力学、执行机构、飞控律和故障", "六自由度模型与飞控模型", "提供真实被控对象和反馈状态"],
            ["安全监督层", "权限、包线、异常检测、降级和审计", "独立规则和监视器", "可限制或中止Hess输出，但不改变其内部参数证据"],
        ],
        [1.15, 1.75, 2.15, 2.05],
        font_size=8.2,
    )
    para(
        document,
        "建议的数据流为“任务目标→可感知误差和线索→Hess连续响应→操纵装置→飞控与飞机→感知反馈”。"
        "模式、权限和包线应走独立通道，不能通过调大驾驶员增益隐式实现。每个接口至少携带变量名、物理单位、坐标或符号、时间戳、"
        "有效性、模型版本和标定记录。"
    )

    heading(document, "5.2 分阶段实施路线", 2)
    table(
        document,
        ["阶段", "主要工作", "完成判据", "禁止提前引入的复杂度"],
        [
            ["0 边界和证据", "定义任务、轴向、输入输出、单位、坐标、采样和延迟预算；建立文献到参数来源表", "变量和参数可追溯；仿真接口可读回", "模糊逻辑、在线学习和全轴耦合"],
            ["1 基线闭环", "建立PID或McRuer基线和线性飞机模型", "稳定裕度、带宽和时域性能可重复", "将基线结果宣称为人类真实性"],
            ["2 单轴SPM", "实现视觉误差、延迟、二阶NMS、装置力感、本体反馈、内部模型和remnant", "频域与时域均通过；物理单位闭合", "预见、多回路和故障自适应"],
            ["3 参数辨识", "设计多正弦、阶跃或斜坡激励；估计增益、延迟和remnant；做留出验证", "参数置信区间和跨试次误差可报告", "同时自由拟合全部参数"],
            ["4 人在环验证", "比较个体和群体数据；验证HQSF、控制努力、PIO和装置效应", "拟合与预测数据分离，结论含适用范围", "只用单次演示通过验收"],
            ["5 预见与多回路", "加入目标预览、顺序闭环、六自由度和任务阶段", "跨轴耦合、任务完成率和稳定性验证", "未经验证的统一全任务参数"],
            ["6 故障自适应", "实现触发器、参数更新、饱和和模式管理", "突变前后性能、操纵努力和误触发均受控", "把适应逻辑置于安全监督之外"],
            ["7 混合智能", "认知层、个体化和数据驱动残差；量化不确定性", "闭环安全、可解释失效和回退策略通过", "黑盒直接控制真实飞机"],
        ],
        [0.92, 2.55, 2.05, 1.58],
        font_size=7.7,
    )

    heading(document, "5.3 参数辨识建议", 2)
    numbered(document, "先标定飞机、飞控和操纵装置。驾驶员参数辨识依赖被控对象，若装置刚度或映射未知，视觉增益和本体感觉增益会互相补偿。")
    numbered(document, "使用相互正交的目标和扰动激励。多正弦便于频域分离，斜坡和阶跃便于观察预见、间歇和限幅，二者应结合。")
    numbered(document, "先估计低维参数集。优先估计视觉增益、等效延迟、内回路增益和remnant强度；NMS自然频率和阻尼可先用文献名义值并做敏感性分析。")
    numbered(document, "使用分层或混合效应统计模型区分个体、任务和飞机效应。报告中同时给出群体均值、个体差异和试次内时变性。")
    numbered(document, "保留独立验证段。参数只在训练数据上估计，在不同激励、不同任务强度或不同飞机构型上评估迁移。")

    heading(document, "5.4 验证矩阵", 2)
    table(
        document,
        ["验证维度", "指标", "最低证据", "典型失败解释"],
        [
            ["数值正确性", "离散化、延迟、单位、限幅、随机种子", "单元测试和解析或高精度对照", "代码正确不等同模型真实"],
            ["频域一致性", "增益、相位、交叉频率、相干性", "多频点和置信区间", "只匹配交叉频率可能掩盖相位错误"],
            ["时域预测", "RMSE、峰值、上升时间、控制努力、脉冲统计", "留出试次和不同任务强度", "同一数据拟合与评价会高估能力"],
            ["行为结构", "力—位移关系、视觉与本体通道贡献、remnant PSD", "消融和装置条件对比", "总误差相近不代表内部机制正确"],
            ["操纵品质", "HQSF、主观等级、PIO指标、相位和阻尼", "人与模型同场景对照", "指标边界随任务和模型而变化"],
            ["适应性", "检测时延、误触发、增益轨迹、恢复时间、额外操纵努力", "突变前后多次人在环试验", "性能恢复可能来自不现实的大增益"],
            ["泛化", "跨人、跨飞机、跨显示、跨操纵装置", "至少一个域外验证集", "域内高拟合不能证明可迁移"],
            ["安全性", "权限、包线、饱和、回退、故障隔离", "独立监视器和故障注入", "模型预测能力不能替代安全约束"],
        ],
        [1.03, 1.92, 1.85, 2.30],
        font_size=7.8,
    )

    heading(document, "6 本项目当前实现的映射与差距", 1)
    para(
        document,
        "本项目已经具备Hess启发式连续操纵核心、配置清单、离线阴影模式和安全权限控制。"
        "代码中的误差、死区、趋势延迟、中枢延迟、内部飞机模型、二阶神经肌肉、colored remnant和力限幅，"
        "与Hess结构思想有明确对应关系。与此同时，当前实现加入了logistic或hard sigma混合、工程化残差权限、"
        "X-Plane归一化命令映射等项目特有设计。准确的名称应是“Hess-inspired engineering realization”，"
        "除非后续逐项证明其与某篇Hess模型的方程和参数一致。"
    )
    table(
        document,
        ["项目要素", "当前状态", "文献对应", "主要差距", "建议"],
        [
            ["俯仰Hess核心", "误差、趋势、延迟、NMS、内部模型、remnant", "原始和修订SPM", "模块组合与原论文非逐项同构", "建立公式对照表并标明保留、近似、替换"],
            ["sigma混合", "logistic或hard策略混合", "属于项目工程启发式", "易被误认为Hess标准结构", "在配置和报告中标注project-specific"],
            ["力输出", "以N为中间量并限幅", "符合力感和操纵装置建模方向", "3 N等默认值不代表真实C172手力", "用实测装置标定、分任务给范围"],
            ["仿真器映射", "pitch_gain_ratio_per_n和pitch_sign尚未标定", "文献要求闭合装置与飞机接口", "物理单位链未闭合", "保持fail-closed，完成符号、增益、死区和饱和标定"],
            ["横滚、偏航、油门", "仍走legacy路径", "多回路和多轴支线", "模型谱系不一致", "先完成单轴验证，再按顺序闭环扩展"],
            ["安全权限", "离线阴影和残差权限默认受限", "属于项目安全架构", "不属于Hess本体", "继续独立实现并保留审计记录"],
            ["参数来源", "清单注明工程初始化，非生理常数", "符合证据边界要求", "缺少个体和任务辨识数据", "建立参数证据卡和人在环试验计划"],
        ],
        [1.15, 1.55, 1.50, 1.55, 1.55],
        font_size=7.8,
    )
    para(
        document,
        "建议把模型版本进一步拆成model_family、equation_source、engineering_extensions、parameter_set和calibration_status五个字段。"
        "例如model_family可取SPM-1997-inspired，equation_source记录对应论文与公式，engineering_extensions记录sigma混合和安全权限，"
        "parameter_set记录飞行员、飞机、操纵装置和任务，calibration_status记录是否经过物理装置和人在环标定。"
    )

    heading(document, "7 研究计划建议", 1)
    table(
        document,
        ["工作包", "研究问题", "试验或数据", "交付物"],
        [
            ["WP1 文献基线", "项目模型与1979、1997、2006、2009分支分别对应到哪里", "方程、框图和参数逐项审计", "模型谱系与公式对照表"],
            ["WP2 装置标定", "输出N如何对应侧杆或操纵盘位移和仿真器命令", "力传感器、位移、刚度、摩擦、速率和符号试验", "装置模型和校准证书"],
            ["WP3 单轴辨识", "哪些参数可由俯仰追踪数据可靠估计", "多正弦加斜坡目标、外扰、不同任务带宽", "个体参数及置信区间"],
            ["WP4 结构验证", "本体感觉、NMS和remnant是否改善域外预测", "通道消融、不同力感和显示条件", "模型选择报告"],
            ["WP5 多回路", "顺序闭环在完整起飞、进近和着陆中是否稳定", "俯仰、速度、高度和航迹组合任务", "多回路模型与耦合边界"],
            ["WP6 故障自适应", "触发和增益更新能否预测真实再适应", "飞控增益突变、延迟、饱和和传感器故障", "适应模型、误触发与恢复时间评估"],
            ["WP7 数字飞行员集成", "认知层何时改变目标、模式和注意，Hess如何连续响应", "SOP任务、故障处置和人机协同场景", "分层架构和端到端验证报告"],
        ],
        [1.12, 2.00, 2.15, 1.75],
        font_size=8.0,
    )

    heading(document, "8 结论", 1)
    para(
        document,
        "Hess模型的发展主线从双回路结构解释出发，经过追踪和预见、操纵品质与APC/PIO、简化多回路仿真，最终形成面向故障和失控的"
        "自适应分支。后续研究已经把它扩展到感觉阈值、运动线索、参数辨识、完整任务、工作负荷、智能切换、舰载机、旋翼机和主动侧杆。"
        "这些成果共同支持一个工程判断：Hess模型应当作为数字飞行员的可解释连续操纵层使用，并与任务认知、装置动力学、飞机飞控和"
        "独立安全监督组成分层系统。"
    )
    para(
        document,
        "近期最值得投入的工作不是继续增加未标定模块，而是完成模型谱系标注、物理单位闭合和单轴参数辨识。"
        "只有在频域、时域、行为结构和人在环预测均有证据后，才应扩展到多回路和故障自适应。这样形成的数字飞行员既能利用Hess模型"
        "的结构解释力，也能避免把特定论文的示例参数、项目启发式逻辑或单场景拟合误当成通用人类行为规律。"
    )

    page_break(document)
    heading(document, "附录A 关键文献注释", 1)
    table(
        document,
        ["文献", "建议阅读重点", "在模型谱系中的位置"],
        [
            ["Hess 1980 Structural Model", "本体感觉内回路、内部飞机模型、误差率和remnant", "原始SPM定义"],
            ["Hess 1981 Pursuit Tracking", "目标率前馈、低频被控对象逆、与补偿追踪关系", "追踪与预见分支"],
            ["Hess 1997 Unified Theory", "修订SPM、操纵装置力感、HQSF、APC/PIO切换", "结构模型成熟节点"],
            ["Hess 2006与2008", "顺序闭环、输出率和误差回路、时域生成", "简化多回路分支"],
            ["Hess 2009与2016", "触发器、Kr/Kp适应、突变动力学和多轴非线性", "故障自适应分支"],
            ["Hess与Moore 2013", "time-domain innovation与参数估计", "辨识方法"],
            ["Jakimovska等 2023", "独立复现、扩展与适用性限制", "外部验证"],
            ["Xu与Wu 2021", "模糊判断和多回路非线性PIO", "直接智能扩展"],
            ["Ji等 2022", "Hess稳定层加预见控制与tau guidance", "分层任务模型"],
            ["Sun与Sun 2026", "主动侧杆故障频率与驾驶员响应", "近期装置级应用"],
        ],
        [1.65, 3.20, 2.15],
        font_size=8.2,
    )

    heading(document, "附录B 参考文献", 1)
    references = [
        ("Hess, R. A. Representative Archival Publications Since PhD. UC Davis, 1970–2018.", "https://faculty.engineering.ucdavis.edu/hess/publications/"),
        ("Hess, R. A. Dual-Loop Model of the Human Controller. Journal of Guidance and Control, 1(4), 254–260, 1978.", "https://faculty.engineering.ucdavis.edu/hess/publications/"),
        ("Hess, R. A. Structural Model of the Adaptive Human Pilot. Journal of Guidance and Control, 3(5), 416–423, 1980. DOI 10.2514/3.56015.", "https://ntrs.nasa.gov/citations/19790061398"),
        ("Hess, R. A. Unified Theory for Aircraft Handling Qualities and Adverse Aircraft-Pilot Coupling. Journal of Guidance, Control, and Dynamics, 20(6), 1141–1148, 1997. DOI 10.2514/2.4169.", "https://doi.org/10.2514/2.4169"),
        ("Hess, R. A. Pursuit Tracking and Higher Levels of Skill Development in the Human Pilot. IEEE Transactions on Systems, Man, and Cybernetics, 11(4), 262–273, 1981.", "https://zenodo.org/records/1282448/files/article.pdf?download=1"),
        ("Hess, R. A., and Chan, K. K. Preview Control Pilot Model for Near-Earth Maneuvering Helicopter Flight. Journal of Guidance, Control, and Dynamics, 11(2), 146–152, 1988.", "https://faculty.engineering.ucdavis.edu/hess/publications/"),
        ("Hess, R. A. Simplified Approach for Modelling Pilot Pursuit Control Behaviour in Multi-Loop Flight Control Tasks. Proc. IMechE Part G, 220(2), 85–102, 2006. DOI 10.1243/09544100JAERO33.", "https://journals.sagepub.com/doi/10.1243/09544100JAERO33"),
        ("Hess, R. A. Obtaining Multi-Loop Pursuit-Control Pilot Models from Computer Simulation. Proc. IMechE Part G, 222(2), 189–200, 2008. DOI 10.1243/09544100JAERO260.", "https://journals.sagepub.com/doi/10.1243/09544100JAERO260"),
        ("Hess, R. A. Modeling Pilot Control Behavior with Sudden Changes in Vehicle Dynamics. Journal of Aircraft, 46(5), 1584–1592, 2009. DOI 10.2514/1.41215.", "https://doi.org/10.2514/1.41215"),
        ("Hess, R. A. Modeling the Pilot Detection of Time-Varying Aircraft Dynamics. Journal of Aircraft, 49(6), 2100–2104, 2012. DOI 10.2514/1.C031805.", "https://doi.org/10.2514/1.C031805"),
        ("Hess, R. A., and Moore, J. K. Estimating Parameters of the Structural Pilot Model Using Simulation Tracking Data. AIAA 2013-4911, 2013.", "https://www.moorepants.info/media/docs/hess-moore-mst-final.pdf"),
        ("Hess, R. A. A Model for Pilot Control Behavior in Analyzing Potential Loss-of-Control Events. Proc. IMechE Part G, 228(10), 1845–1856, 2014. DOI 10.1177/0954410014531218.", "https://journals.sagepub.com/doi/10.1177/0954410014531218"),
        ("Hess, R. A. Modeling Human Pilot Adaptation to Flight Control Anomalies and Changing Task Demands. Journal of Guidance, Control, and Dynamics, 39(3), 655–666, 2016. DOI 10.2514/1.G001303.", "https://doi.org/10.2514/1.G001303"),
        ("Qu, X., Wei, Q., and Guan, S. Modeling of Feeling Institution in Pilot Structural Model. Space Medicine & Medical Engineering, 14(2), 123–126, 2001. PMID 11808566.", "https://pubmed.ncbi.nlm.nih.gov/11808566/"),
        ("Cameron, N. Identifying Pilot Model Parameters for an Initial Handling Qualities Assessment. PhD thesis, University of Glasgow, 2002.", "https://theses.gla.ac.uk/4824/1/2002cameronphd.pdf"),
        ("Zaychik, K. B., Cardullo, F. M., George, G., and Kelly, L. Evaluating Effectiveness of Modeling Motion System Feedback in the Enhanced Hess Structural Model of the Human Operator. NASA NTRS, 2009.", "https://ntrs.nasa.gov/citations/20090029958"),
        ("Efremov, A. V., and Ogloblin, A. V. Progress in Pilot-in-the-Loop Investigations for Flying Qualities Prediction and Flight Control System Design. ICAS 2006.", "https://icas.org/icas_archive/ICAS2006/PAPERS/175.PDF"),
        ("Heffley, R. K. Application of Task-Pilot-Vehicle Models in Flight Simulation. Technical Paper TP-2010-1, 2010.", "https://www.robertheffley.com/docs/Pilot_modeling/TP-2010-1%20Application%20of%20TPV%20Models.pdf"),
        ("Bachelder, E. N., et al. A Pilot Model for Continuous and Pulsed Control. NASA NTRS, 2017.", "https://ntrs.nasa.gov/api/citations/20170010679/downloads/20170010679.pdf"),
        ("Bachelder, E. N., Hess, R. A., Aponso, B. L., and Godfroy-Cooper, M. Linking the Pilot Structural Model and Pilot Workload. AIAA 2018-0533, 2018.", "https://aviationsystems.arc.nasa.gov/publications/2018/SciTech2018_Bachelder.pdf"),
        ("Hu, Y., Li, R., and Zhang, Y. A Modeling Method for Pilot Cognitive Process Based on Bayesian Framework. Information Sciences, 422, 377–395, 2018. DOI 10.1016/j.ins.2017.09.035.", "https://www.sciencedirect.com/science/article/pii/S0020025516314773"),
        ("Jones, M. Task Specific Open-Loop Pilot Model for Rotorcraft Pilot-Induced Oscillation Prediction. CEAS Aeronautical Journal, 11, 2020. DOI 10.1007/s13272-020-00448-9.", "https://link.springer.com/article/10.1007/s13272-020-00448-9"),
        ("Xu, S., and Wu, Y. Modeling Multi-Loop Intelligent Pilot Control Behavior for Aircraft-Pilot Couplings Analysis. Aerospace Science and Technology, 112, 106651, 2021. DOI 10.1016/j.ast.2021.106651.", "https://www.sciencedirect.com/science/article/pii/S1270963821001619"),
        ("Ji, H., Lu, L., White, M. D., and Chen, R. A Multi-Cue Multi-Channel Multi-Strategy Pilot Model for Advanced Rotorcraft. Aerospace Science and Technology, 2022, 107501. DOI 10.1016/j.ast.2022.107501.", "https://www.sciencedirect.com/science/article/pii/S1270963822001754"),
        ("Liu, X., Sun, L., Tan, W., Wei, J., Wang, W., and Jiao, J. Modeling and Evaluation of Carrier Aircraft Pilots Based on Similar Configuration Decisions. Acta Aeronautica et Astronautica Sinica, 44(4), 126329, 2023. DOI 10.7527/S1000-6893.2021.26329.", "https://hkxb.buaa.edu.cn/EN/10.7527/S1000-6893.2021.26329"),
        ("Jakimovska, N., Pool, D. M., van Paassen, M. M., and Mulder, M. Using the Hess Adaptive Pilot Model for Modeling Human Operator's Control Adaptations in Pursuit Tracking. AIAA 2023-0541, 2023.", "https://research.tudelft.nl/en/publications/using-the-hess-adaptive-pilot-model-for-modeling-human-operators-/"),
        ("Habboush, A., and Yildiz, Y. An Adaptive Human Pilot Model With Reaction Time Delay for Enhanced Adaptive Control in Piloted Systems. International Journal of Adaptive Control and Signal Processing, 40(5), 1029–1041, 2026. DOI 10.1002/acs.70052.", "https://onlinelibrary.wiley.com/doi/full/10.1002/acs.70052"),
        ("Sun, X., and Sun, B. Failure Effect Analysis of Oscillation Signal in the Active Sidestick System. Aerospace, 13(8), 701, 2026. DOI 10.3390/aerospace13080701.", "https://www.mdpi.com/2226-4310/13/8/701"),
        ("Xu, S., Tan, W., Efremov, A. V., Sun, L., and Qu, X. Review of Control Models for Human Pilot Behavior. Annual Reviews in Control, 44, 274–291, 2017.", "https://doi.org/10.1016/j.arcontrol.2017.09.009"),
        ("Lone, M., and Cooke, A. Review of Pilot Models Used in Aircraft Flight Dynamics. Aerospace Science and Technology, 34, 55–74, 2014.", "https://doi.org/10.1016/j.ast.2014.02.003"),
    ]
    for index, (text, url) in enumerate(references, 1):
        add_reference(document, index, text, url)

    heading(document, "附录C 项目内部文件索引", 1)
    para(document, "下列文件用于核对当前实现，不作为Hess历史发展事实的外部证据。")
    for item in (
        "src/digital_pilot/control/hess_core.py",
        "src/digital_pilot/control/hess.py",
        "src/digital_pilot/control/hess_config.py",
        "configs/control_models/hess/manifest.yaml",
        "docs/architecture/hess_control_integration.md",
        "docs/reports/数字人项目操纵模型建模技术路线与调研汇总.md",
    ):
        bullet(document, item)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    print(build())
