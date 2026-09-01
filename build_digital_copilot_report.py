from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUT = "数字人副驾驶_文献技术分析报告.docx"
BLUE = RGBColor(46, 116, 181)
DARK_BLUE = RGBColor(31, 77, 120)
INK = RGBColor(11, 37, 69)
MUTED = RGBColor(89, 89, 89)


def set_run_font(run, size=None, bold=None, color=None, italic=None):
    run.font.name = "Calibri"
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    fonts.set(qn("w:ascii"), "Calibri")
    fonts.set(qn("w:hAnsi"), "Calibri")
    fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    if italic is not None:
        run.italic = italic


def set_style_font(style, size, color=None, bold=None, before=0, after=0, line=1.1):
    style.font.name = "Calibri"
    style._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    style._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    style.font.size = Pt(size)
    if color:
        style.font.color.rgb = color
    if bold is not None:
        style.font.bold = bold
    pf = style.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line


def add_page_field(paragraph):
    paragraph.add_run("第 ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    paragraph._p.append(field)
    paragraph.add_run(" 页")


def shade_paragraph(paragraph, fill="F4F6F9"):
    ppr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def add_body(doc, text, lead=None):
    p = doc.add_paragraph(style="Normal")
    if lead:
        r = p.add_run(lead)
        set_run_font(r, bold=True, color=INK)
    r = p.add_run(text)
    set_run_font(r)
    return p


def add_bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(5)
    r = p.add_run(text)
    set_run_font(r)
    return p


def add_h1(doc, text):
    p = doc.add_paragraph(style="Heading 1")
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    set_run_font(r, size=16, bold=True, color=BLUE)
    return p


def add_h2(doc, text):
    p = doc.add_paragraph(style="Heading 2")
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    set_run_font(r, size=13, bold=True, color=BLUE)
    return p


def configure_document(doc):
    section = doc.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    normal = doc.styles["Normal"]
    set_style_font(normal, 11, RGBColor(0, 0, 0), False, 0, 6, 1.10)
    set_style_font(doc.styles["Heading 1"], 16, BLUE, True, 16, 8, 1.10)
    set_style_font(doc.styles["Heading 2"], 13, BLUE, True, 12, 6, 1.10)
    set_style_font(doc.styles["Heading 3"], 12, DARK_BLUE, True, 8, 4, 1.10)
    set_style_font(doc.styles["List Bullet"], 11, RGBColor(0, 0, 0), False, 0, 5, 1.167)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    header.paragraph_format.space_after = Pt(0)
    run = header.add_run("数字人副驾驶项目  |  文献技术分析报告")
    set_run_font(run, size=9, color=MUTED)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.paragraph_format.space_before = Pt(0)
    run = footer.add_run("基于《7.23》文献阅读部分  ·  ")
    set_run_font(run, size=9, color=MUTED)
    add_page_field(footer)
    for run in footer.runs:
        set_run_font(run, size=9, color=MUTED)


def add_paper(doc, title, explanation, takeaway):
    add_h2(doc, title)
    add_body(doc, explanation, "方法通俗解读：")
    add_body(doc, takeaway, "可借鉴点：")


def build():
    doc = Document()
    configure_document(doc)

    # memo_masthead opening pattern: title + subtitle + compact metadata, no decorative rule.
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(16)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run("技术分析报告")
    set_run_font(r, size=22, bold=True, color=INK)
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(14)
    r = p.add_run("数字人副驾驶项目：飞行认知决策与操作技能建模的文献借鉴")
    set_run_font(r, size=14, color=MUTED)
    for label, value in [
        ("分析范围：", "《7.23.docx》“文献阅读”部分的 9 项研究"),
        ("目标对象：", "基于模拟机数据的数字人副驾驶，而非脱离机组的全自主飞行系统"),
        ("建议定位：", "以“可解释 SOP 决策 + 人因认知模型 + 个体化操纵控制 + 安全约束”为主线"),
    ]:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(2)
        r = p.add_run(label)
        set_run_font(r, size=10.5, bold=True, color=INK)
        r = p.add_run(value)
        set_run_font(r, size=10.5)

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(10)
    shade_paragraph(p)
    r = p.add_run("结论摘要  ")
    set_run_font(r, size=11, bold=True, color=INK)
    r = p.add_run("这 9 项研究共同说明：数字飞行员不能由单一算法承担。常规阶段应以 SOP 规则和认知架构保证可解释性；特情阶段应由安全包络和可验证规则兜底；操纵层再用 PID/自适应控制/MPC 与专家示范数据复现人的反应时机、力度与稳定性。")
    set_run_font(r, size=11)

    add_h1(doc, "一、文献逐篇技术解读与项目借鉴")

    add_paper(doc, "[1] Digital virtual flight testing and evaluation method ... based on HQRM",
              "先把一次飞行任务写成可执行的数字流程，再把飞行员、飞机运动、大气扰动和电传飞控故障放进同一个闭环仿真；系统让“虚拟飞行员”完成任务，最后按操纵品质评级（HQRM）判断是否满足适航要求。它的价值在于能在实飞之前批量复现故障与任务组合，并给出可量化的飞行品质结论。",
              "可作为项目的基础试验底座：把起飞、巡航、进近和故障任务参数化，建立“数字人操纵—飞机响应—品质评分”的闭环。文中 PID 飞行员模型适合作为第一版可控、可复现的基线，但不足以单独表达认知、注意力和经验差异。")

    add_paper(doc, "[2] Water takeoff performance calculation method for amphibious aircraft ...",
              "该研究针对水上起飞的特殊困难，先建立水动力、气动力、推力和飞机运动的耦合模型，再为“视觉参考不足、同时要管俯仰和速度”的工况定制飞行员模型，最后用仿真计算离水时间和距离，并与试飞数据比对。结果表明，其性能计算误差可控制在 10% 以内。",
              "借鉴重点不是水上起飞本身，而是“场景专用人因参数化”：针对每类任务显式配置可见信息、关注对象、操纵通道和目标优先级。例如低能见度进近可增加视觉信息不完整与仪表依赖，单发失效可提高方向舵与侧滑控制的权重。")

    add_paper(doc, "[3] Human-Like Driving: Empirical Decision-Making System for Autonomous Vehicles",
              "流程是“传感器数据—卷积网络提取场景结构—类人决策网络输出动作—安全势场约束修正”。其中网络底层共享对环境的理解，上层分成速度连续输出和转向离散输出两条支路，并通过人类驾驶数据学习决策习惯；安全约束负责把学习到的动作拉回安全范围。其效果是兼顾复杂场景的通行效率、鲁棒性与一定可解释性。",
              "可迁移为“共享态势表征 + 双头飞行决策”：一支输出连续目标，如目标俯仰/速度/推力修正量；另一支输出离散动作，如继续、复飞、改平、执行检查单。学习策略只能作为 SOP 之外的经验补充，必须在飞行包络和程序约束之后执行。")

    add_paper(doc, "[4] Generating Certification Evidence for Autonomous Aerial Vehicles Decision-Making",
              "研究先把资深飞行员选择受限区域着陆点的 SOP 拆成连续关卡：燃油校验、着陆点评估、路径规划、进场监控和悬停着陆；每关都有通过或否决条件。系统在安全包络内可自主选择，一旦越过尺寸、坡度、风场或功率边界，就强制进入重新选址或逃逸等确定性动作，最后用形式化验证检查规则是否自洽、是否遗漏危险分支。",
              "这是决策层最值得优先采用的“安全壳”。应把发动机失效、航电故障、进近不稳定等特情写成有限状态机与形式化规则，并对每个状态定义进入条件、退出条件、禁止动作和兜底动作；其优势是便于审查、回放和后续适航取证。")

    add_paper(doc, "[5] Autonomous Helicopter Aerobatics through Apprenticeship Learning",
              "该方法不直接手工编写复杂特技控制规则，而是先收集专家演示，从轨迹中学习“什么样的飞行过程算好”，同时辨识局部动力学；随后用迭代 LQR 和滚动优化（MPC）在每个时刻重新计算控制量，并对操纵变化过快施加惩罚。它在真实直升机上完成了多种高难机动，控制精度和一致性优于专家示范。",
              "可用于操作技能模型的高精度部分：从不同等级飞行员的模拟机轨迹中学习目标姿态轨迹、操纵平滑度和纠偏风格，再由 MPC 生成满足飞机约束的连续操纵。更适合“如何像某类飞行员操纵”，不宜承担特情处置中的安全优先级判断。")

    add_paper(doc, "[6] A method to implement and to evaluate a learning-based Piloting Autonomous System for UAS",
              "研究让无人机从飞行员的避碰演示中学习机动行为，再用 PID 等低层控制把高层意图变成可执行操纵；评价时不只看任务是否完成，而是用蒙特卡洛仿真统计近距空中相撞（NMAC）等安全风险，判断学习系统是否达到有人机的安全等效水平。",
              "可直接借鉴“学习模型必须配安全证据”的思路。数字人副驾驶的模仿学习模块应在大量扰动、传感器误差和故障组合下评估 SOP 符合率、风险事件率、恢复时间与偏离包络次数，而不是只以与专家轨迹的均方误差作为成功标准。")

    add_paper(doc, "[7] A Hierarchical Control System for Autonomous Driving towards Urban Challenges",
              "该系统把复杂任务拆成三层：两级有限状态机管理任务阶段和控制状态；规划层生成平滑局部轨迹并绕开障碍；控制层分别用速度控制和路径跟踪把轨迹变成方向、油门和制动输入。实车试验证明，这种“高层决定做什么、中层决定怎么走、底层负责跟稳”的结构具有较好的工程稳定性。",
              "可作为数字人副驾驶的软件分层模板：任务/SOP 状态机负责阶段转换，机动规划器负责目标轨迹与速度剖面，操纵器负责舵面/油门输入。这样常规起飞、巡航、着陆与故障改出可以复用同一接口，又避免把所有逻辑堆到一个端到端网络里。")

    add_paper(doc, "[8] Time-Varying Control Strategy for Asymmetric Thrust Flight of Multi-Engines Aircraft",
              "面对单发失效，模型先从侧滑、滚转、偏航、横向位移和发动机信号中识别异常；当误差越过 3σ 判据后，依次经历识别等待、方向舵强抑制偏航、指令侧滑保持三个阶段。副翼通道依据误差大小自适应改变增益，方向舵按零输入、满舵、比例控制分档输出，并加入神经肌肉滞后以模拟真实人的反应。人在环结果显示，它能稳定故障后的姿态与航向，且操纵曲线接近真人。",
              "这是发动机失效场景的直接原型。项目可先按该思路实现“故障检测—SOP 分阶段—自适应横航向控制—稳态保持”闭环，并把响应延迟、满舵介入时机、操纵频率、侧滑/航向误差作为技能画像指标。它也说明认知偏差可先从可校准的感知延迟和注意力切换延迟开始建模。")

    add_paper(doc, "[9] Computational Cognitive Modeling of Pilot Performance in Pre-flight and Take-off Procedures",
              "该研究以 QN-ACTR 认知架构为骨架，把预飞检查单和起飞流程写成“条件—动作”产生式规则，并把视觉扫描、信息理解、手部动作和规则执行时间纳入模型；起飞再按滑跑、抬轮、爬升分阶段控制俯仰、滚转和偏航。模型由模拟机状态、仪表和检查单驱动，在 18 名学员数据上的任务表现与工作负荷误差为 0.8%–13.2%，因此既能给出动作，也能解释动作背后的认知过程。",
              "这是常规阶段认知模型的首选参考。建议将 SOP 变成可追溯的产生式规则，并为每条规则配置感知来源、执行时间、注意力占用和触发阈值；再把反应迟滞、漏看、错误优先级等人因偏差作为参数扰动。它能支撑“数字人为什么此刻没看见/为什么晚操作”的可解释诊断。")

    add_h1(doc, "二、面向数字人副驾驶的综合技术路线")
    add_body(doc, "建议采用“规则保证安全、认知解释行为、学习补足经验、控制复现动作”的组合架构。它不是把副驾驶简化为自动驾驶器，而是把机组 SOP、飞行员经验和可量化操纵技能统一到可验证的闭环中。")
    add_bullet(doc, "感知层：从模拟机获得飞机状态、操纵量、告警、环境与任务阶段；增加感知延迟、视觉/仪表可用性、注意力焦点和数据噪声，输出“飞机真实状态”与“数字人主观状态”两套变量。")
    add_bullet(doc, "决策层：以 FSM/产生式规则承载常规 SOP；以安全包络、故障判据和形式化规则处理特情；以模仿学习补充专家偏好；以风险过滤器否决任何越界的学习动作。输出离散程序动作、连续目标量及其置信度。")
    add_bullet(doc, "控制层：以 PD/PID 与神经肌肉环节形成可解释的基线控制，以自适应增益处理故障，以 MPC 保证高精度、平滑且受约束的连续操纵；将反应时、操纵幅度、变化率、稳定误差和容错区间作为技能参数。")
    add_bullet(doc, "验证层：在数字虚拟飞行试验中按常规/故障场景批量回放，联合检查 SOP 符合率、状态恢复时间、姿态与航向误差、操纵平滑度、风险事件率和人与模型轨迹相似性。")

    add_h1(doc, "三、建议的最小可行验证（MVP）")
    add_body(doc, "建议不要一开始覆盖全部飞行阶段，而是构建两个可闭环对照的场景：常规起飞与单发失效改出。前者验证 QN-ACTR/产生式规则、抬轮时机和三通道连续操纵；后者验证故障识别、分阶段 SOP、自适应增益和安全包络。两类场景共同覆盖“认知—决策—操纵”的核心能力。")
    add_bullet(doc, "第 1 步：定义模拟机数据字典与标签体系，包括状态量、告警、检查单步骤、视线/注意力、操纵输入及阶段标签。")
    add_bullet(doc, "第 2 步：先实现可审计的 SOP 状态机和产生式规则，再为规则配置人因时间参数，形成可解释基线。")
    add_bullet(doc, "第 3 步：使用专家与不同技术等级飞行员数据，辨识反应时、增益、操纵噪声、稳定精度和容错区间；学习模块仅学习规则未覆盖的细微风格。")
    add_bullet(doc, "第 4 步：增加安全监督器与仿真评测，只有在安全包络内、且达到预先设定的指标门槛时，才允许模型输出操纵建议或参与闭环控制。")

    add_h1(doc, "四、结论与关键边界")
    add_body(doc, "文献最清晰的启示是：数字人副驾驶应先成为“可解释、可回放、可验证”的机组认知—操纵模型，再逐步引入学习能力。项目的技术主线可概括为：模拟机数据构建态势 → SOP/认知规则形成决策 → 人因化控制生成操纵 → 安全包络与虚拟试验验证。")
    add_body(doc, "需要坚持两条边界：第一，模仿学习和强化学习不应绕过程序与飞行包络；第二，控制层输出在项目早期宜定位为模拟、评估或副驾驶建议，最终是否进入真实控制闭环必须另行完成系统安全、人在环和适航层面的验证。")

    add_h1(doc, "附：本报告覆盖的文献")
    refs = [
        "Digital virtual flight testing and evaluation method for flight characteristics airworthiness compliance of civil aircraft based on HQRM",
        "Water takeoff performance calculation method for amphibious aircraft based on digital virtual flight",
        "Human-Like Driving: Empirical Decision-Making System for Autonomous Vehicles",
        "Generating Certification Evidence for Autonomous Aerial Vehicles Decision-Making",
        "Autonomous Helicopter Aerobatics through Apprenticeship Learning",
        "A method to implement and to evaluate a learning-based Piloting Autonomous System for UAS",
        "A Hierarchical Control System for Autonomous Driving towards Urban Challenges",
        "Time-Varying Control Strategy for Asymmetric Thrust Flight of Multi-Engines Aircraft",
        "Computational Cognitive Modeling of Pilot Performance in Pre-flight and Take-off Procedures",
    ]
    for ref in refs:
        p = doc.add_paragraph(style="List Number")
        p.paragraph_format.space_after = Pt(3)
        r = p.add_run(ref)
        set_run_font(r, size=9.5, color=MUTED)

    doc.core_properties.title = "数字人副驾驶项目文献技术分析报告"
    doc.core_properties.subject = "基于7.23.docx文献阅读部分的技术分析"
    doc.core_properties.author = "Codex"
    doc.save(OUT)


if __name__ == "__main__":
    build()
