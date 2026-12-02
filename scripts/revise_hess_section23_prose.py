"""Revise report exposition while preserving equations, evidence and source images."""
from copy import deepcopy
from pathlib import Path
import shutil
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'docs/reports/2.3_基于Hess模型的数字人操纵建模_研究进展调研报告_20261018.docx'


def revise(doc):
    def replace(p, text):
        assert not p._p.xpath('.//m:oMath | .//w:drawing'), 'Preserve nontext content'
        props = deepcopy(p.runs[0]._r.rPr) if p.runs and p.runs[0]._r.rPr is not None else None
        p.clear()
        r = p.add_run(text)
        if props is not None:
            r._r.insert(0, props)

    def find(prefix):
        matches = [p for p in doc.paragraphs if p.text.startswith(prefix)]
        assert len(matches) == 1, (prefix, len(matches))
        return matches[0]

    def settext(prefix, text):
        replace(find(prefix), text)

    def delete(p):
        p._p.getparent().remove(p._p)

    def before(anchor, text):
        p = anchor.insert_paragraph_before(text)
        p.style = 'Normal'
        return p

    titles = {
        '2.3.1 Hess模型的技术路线': '2.3.1 Hess操纵模型的理论基础与技术路线',
        '2.3.2 我们的模型对于Hess的改善': '2.3.2 面向数字人操纵任务的模型扩展与实现改进',
        '2.3.3 已经实现的效果': '2.3.3 模型实现与仿真验证结果',
        '2.3.4 后续要实现的效果': '2.3.4 后续研究内容与验证目标',
    }
    for p in doc.paragraphs:
        if p.text in titles:
            replace(p, titles[p.text])
        elif '我们' in p.text:
            replace(p, p.text.replace('我们的', '本项目的').replace('我们', '本项目'))

    # Replace outline-like evidence labels with integrated explanatory prose.
    settext('机制与数值依据  0.10', '上述相位关系与采样量化结果可由公式直接推导；0.10 s 控制周期以及 0.18 s、0.10 s 延迟则来自现有配置。FIFO、状态保持、固定步长拒绝和周期补偿已有对应测试，因而目前可以确认这些机制在给定样例下的实现行为。核心积分仍采用名义固定步长，末端整形使用调用步长，日志同时记录模拟器时间，三者尚不能视为完全一致。后续需统一时间基准并检验抖动，才能进一步判断这些设定对动态响应的影响。')
    for prefix in ['已核验内容  FIFO', '解释边界  核心仍']:
        delete(find(prefix))
    settext('已核验：代码实现', '现有代码核对和阈值内抑制测试支持上述处理已得到实现。阈值可能减少小幅扰动传递，1.5 Hz 可解释为噪声抑制与趋势保留之间的工程折中，但这属于事后合理性解释。真实感知阈值、输入噪声谱以及滤波对跟踪延迟的影响仍需试验辨识，因此暂不能把当前配置表述为经过人体测量确定的参数。')
    settext('已核验：二阶环节', '二阶环节的稳定性与静态增益、内部模型的独立计算以及固定步长检查已有相应测试支持。这些结果验证了给定配置下的数值行为；各通道的量纲映射、参数辨识及包含飞机响应的整体闭环幅相特性，仍需结合后续装置建模与对照试验确定。')
    settext('机制与数值依据  一阶', '一阶微分方程给出了可复算的递推系数与阶跃响应，共享参考则在结构上消除了两个分支的参考来源差异。现有共享参考和末端连续性测试通过，此前报告也记录了两分支参考差为零。不过，参考一致并不消除两个控制器对同一误差的叠加作用，其是否减少超调、是否增加跟踪滞后，仍需在固定场景下通过消融试验评价。')
    for prefix in ['已核验内容  共享参考', '解释边界  参考一致']:
        delete(find(prefix))
    settext('机制与数值依据  连续', '连续接入能够避免权限阶跃引入额外的指令跳变，残差合成、权限斜坡和审计字段已有对应测试。但是，2 s 斜坡时间及各阶段权限比例仍是工程设定，尚需通过同一任务下基线组与组合组的对照，判断其是否兼顾辨识信号强度和控制品质。')
    for prefix in ['已核验内容  残差合成', '解释边界  需通过']:
        delete(find(prefix))

    # Remove the narrative overview matrix, replacing it with the section argument.
    intro = find('本节的“改善”')
    replace(intro, '本项目在保留 Hess 模型基本结构的基础上，围绕数字人操纵任务的接口条件与运行约束，对原有接入方式进行了扩展和实现改进。相关工作沿用既有结构化模型报告、力位移技术报告和能力分级报告中的分层思路，并以当前代码、离线测试及仿真记录确定完成范围。[5–8] 这里所述改进主要涉及六个方面，即时间组织与感知输入处理、操纵响应动力学与能力参数表达、任务参考的一致性处理、虚拟力映射与范围匹配、残差权限与输出连续性约束，以及诊断记录与参数依据管理。各方面的数学性质、实现状态和物理验证程度并不相同，以下分别说明其依据及适用边界。')
    t = next(t for t in doc.tables if t.cell(0, 0).text == '环节')
    t._element.getparent().remove(t._element)

    # Six numbered paragraph groups replace the former page-per-topic outline.
    leads = {
        '时间组织与处理时延': ('真实感知与动作', '（1）时间组织与感知输入处理。'),
        '神经肌肉动态及因果局部反馈': ('本项目保留二阶', '（2）操纵响应动力学与能力参数表达。'),
        '共享参考与阶段目标的平滑处理': ('任务阶段切换可能', '（3）任务参考的一致性与过渡处理。'),
        '虚拟力映射的物理含义': ('真实世界中的施力', '（4）虚拟力映射与可用控制范围匹配。'),
        '残差权限与阶段接入的连续性': ('本项目以既有俯仰', '（5）残差权限分配与输出连续性约束。'),
        '截断诊断与参数证据的可追溯性': ('本项目把限幅前', '（6）截断诊断与参数依据管理。'),
    }
    for heading, (prefix, lead) in leads.items():
        delete(find(heading))
        p = find(prefix)
        replace(p, lead + p.text)

    # Recast remaining minor headings as transitions, not isolated subdivisions.
    transitions = {
        '连续感知死区与误差率滤波': ('有限的显示分辨率', '在控制时序之外，感知输入的处理还需考虑小幅噪声与数值微分的影响。'),
        '误差增益与趋势策略的连续混合': ('原有调试记录', '经过死区与微分滤波后，误差和趋势信号进一步参与操纵策略的连续混合。'),
        '随机余差与能力参数的解释边界': ('余差用于表示', '在确定性响应结构之外，本项目还设置随机余差，并通过参数组合表达能力差异假设。'),
        '虚拟力限幅与可用控制范围的匹配': ('9 月 15 日试验把', '基于上述映射关系，虚拟力限值需要与下游可用控制范围共同分析。'),
        '最终操纵量的速率与加速度约束': ('真实操纵机构具有', '权限缓变只约束附加通道的接入过程，最终合成指令仍需接受连续性处理。'),
        '参数依据汇总与验证状态': ('下表归纳本节', '综上，参数的数学可解释性与物理有效性应分别判断。'),
    }
    for heading, (prefix, lead) in transitions.items():
        delete(find(heading))
        p = find(prefix)
        replace(p, lead + p.text)
    settext('（6）截断诊断', '（6）截断诊断与参数依据管理。本项目将限幅前虚拟力、限幅后虚拟力、截断量、映射幅值与速率限制、实际权限及最终整形量同时纳入记录，以区分模型请求与接口实际输出。该记录方式可为范围匹配分析和参数复核提供依据，其基本诊断量定义如下。')

    # Results are a connected account of implementation, observations and limits.
    settext('当前成果首先体现在', '当前研究进度主要体现在模型与接口实现、阶段仿真运行以及输出指标分析三个方面。根据已有证据，本项目已形成可运行、可回归、可追溯的单轴控制链，但尚未完成真实操纵装置的物理标定或驾驶员行为验证。俯仰轴采用 Hess 研究通道，滚转、偏航与油门仍由既有控制器负责；认知任务和离散座舱动作不由 Hess 核心直接执行。模型内部不直接获得模拟器写入能力，输出需经过现有权限与安全检查。')
    p = find('2026 年 10 月 18 日离线复核')
    replace(p, '（1）模型实现与运行范围。' + p.text)
    delete(find('阶段运行记录与当前完成范围'))
    delete(find('共同阶段俯仰误差的比较'))
    p = find('以逐阶段俯仰误差')
    replace(p, '（2）跟踪误差与操纵连续性的比较。在明确运行范围后，可进一步比较共同阶段的输出指标。' + p.text)
    delete(find('操纵连续性的观察及时间口径'))
    p = find('为区分内部整形指标')
    replace(p, '跟踪误差反映目标跟随情况，指令差分则用于描述输出连续性，二者需要结合评价。' + p.text)
    delete(find('虚拟力截断情况与整体质量'))
    # Insert the lead before the saturation figure, rather than after its table.
    caption = find('图 11')
    fig_p = caption._p.getprevious()
    from docx.text.paragraph import Paragraph
    before(Paragraph(fig_p, doc._body), '（3）虚拟力截断与任务质量。在跟踪误差和指令连续性之外，本项目进一步检查虚拟力请求的截断情况，以判断现有接口范围是否保留了足够的诊断信息。三次运行的限幅门槛和任务覆盖不同，因此下图及表中结果仅用于描述各次运行状态，不构成单因素对照。')
    t = next(t for t in doc.tables if t.cell(0, 0).text == '完成层次')
    anchor = next(p for p in doc.paragraphs if p.text.startswith('2.3.4') and p.style.name.startswith('Heading'))
    before(anchor, '综合上述结果，本项目已经完成单轴模型及受约束输出链的实现，并获得选定范围内 98 项离线测试通过及阶段仿真运行的证据。全流程运行和最近阶段运行分别说明了不同任务范围内的可运行性，但其质量结论均有适用边界。当前尚未建立真实手力与接口量的定量对应，也缺少真人对照、群体参数以及同条件消融和充分重复试验，因此现阶段成果应定位于软件实现和阶段仿真验证。')
    t._element.getparent().remove(t._element)

    # Future work: continuous research rationale and measurable outcomes.
    settext('下一阶段应把研究', '下一阶段研究拟在现有软件实现与仿真证据的基础上，进一步建立参数的物理对应关系，并检验各项改进对控制行为的独立作用。研究内容主要包括操纵装置参数辨识、时间与约束一致性验证、同条件对照试验以及驾驶员行为验证。以下预期结果均属于后续研究目标，不作为现阶段已取得的成果。')
    delete(find('建立可辨识的操纵力与位移关系'))
    p = find('该式沿用既有力位移报告')
    # Introduce the physical model before, not after, its displayed equations.
    anchor = next(p for p in doc.paragraphs if p.text.startswith('下一阶段研究拟'))
    added = before(p, '（1）操纵装置参数辨识与物理接口标定。本项目拟以低阶力学模型描述等效惯性、阻尼、局部刚度、配平平衡点和摩擦，并建立手力、驾驶盘行程、舵偏角与归一化接口量之间的关系。候选表达式如下。')
    first_eq = anchor._p.getnext()
    first_eq.addprevious(added._p)
    delete(next(p for p in doc.paragraphs if p.text == '希望取得的结果'))
    settext('形成含单位', '完成上述辨识后，预期形成包含单位、工况、传感器不确定度和适用范围的映射记录，使力上限、映射增益与运动限制能够依据同一组物理数据推导。相应成果还应包括参数估计区间、力与位移及舵偏角的同步记录，以及留出工况下的独立验证误差，从而判断该映射在指定设备和工况下是否成立。')
    delete(find('统一时间与建立可归因的对照证据'))
    delete(find('先完成时间及约束一致性验证'))
    p = find('统一核心积分')
    replace(p, '（2）时间基准统一与约束一致性验证。' + p.text)
    settext('希望取得的结果是在', '该项工作的评价目标是在同一时间口径下，使指令差分与内部速率、加速度记录保持一致。若允许容差，应在试验前明确数值精度、采样误差及测量误差来源；已有超限样本仍应按预先确定的指标解释，不应通过事后改变定义将其排除。')
    h = find('再比较结构改善带来的实际作用')
    replace(h, '（3）同条件对照与控制增量评估。在时间基准及边界行为明确后，本项目拟通过基线对照和结构消融，分别评价共享参考、连续性约束、感知处理以及范围匹配对跟踪误差和控制代价的影响。试验需固定飞机状态、环境及任务设置，具体比较关系如下。')
    h.style = 'Normal'
    delete(find('驾驶员行为验证及后续完成判据'))
    p = find('在设备参数固定后')
    replace(p, '（4）驾驶员行为辨识与任务适用范围验证。' + p.text)
    t = next(t for t in doc.tables if t.cell(0, 0).text == '研究目标')
    anchor = find('现阶段应保留的结论是')
    before(anchor, '行为辨识的预期证据包括个体参数分布，以及留出试次上的时域和频域预测结果，用于检验模型在指定任务下的行为预测能力。能力分级还需群体数据和跨受试者验证，并报告分级规则与混淆情况，才能判断能力标签是否具有经验区分依据。控制增量评估则应报告同条件重复与消融试验的效应大小及不确定区间，以检验各项机制对指定指标的独立作用。')
    before(anchor, '在任务适用范围方面，后续需补充进近与着陆阶段的验证，保留失败记录并检查控制权限释放情况，以评价完整任务能力。在此基础上，多轴扩展还需开展滚转、偏航及能量耦合试验，通过分轴和联合消融判断模型在多轴任务中的有效性。上述结果均应与具体设备、任务和工况对应，避免将局部验证结论推广到未覆盖场景。')
    t._element.getparent().remove(t._element)
    settext('现阶段应保留的结论是', '综上，本项目已完成 Hess 俯仰模型的软件集成，并针对原有接入方式增加了信号处理、范围匹配和连续性约束，形成了离线测试及阶段仿真证据。后续研究将围绕设备标定、时间一致性和同条件对照展开，以进一步检验这些实现改进是否具有相应的物理依据和行为效果。')

    # Continuous report layout. Retain section starts; remove per-topic forced pages.
    for p in list(doc.paragraphs):
        brs = p._p.xpath('.//w:br[@w:type="page"]')
        for br in brs:
            br.getparent().remove(br)
        if brs and not p.text and not p._p.xpath('.//w:drawing | .//m:oMath'):
            delete(p)
    for p in doc.paragraphs:
        if p.style.name.startswith('Heading'):
            p.paragraph_format.page_break_before = p.style.name == 'Heading 1' or p.text == '参考文献与研究证据索引'
        elif p.text and p.style.name == 'Normal':
            is_toc = p.text.startswith(('2.3.1 ', '2.3.2 ', '2.3.3 ', '2.3.4 '))
            is_ref = p.text.startswith('[') or p.text.startswith('内部路径相对于')
            if not is_toc and not is_ref and not p.text.startswith('研究进展调研报告'):
                p.paragraph_format.first_line_indent = Pt(22)
                p.paragraph_format.space_after = Pt(7)
                p.paragraph_format.line_spacing = 1.35
                for r in p.runs:
                    r.font.size = Pt(11)
                    r.bold = False
            p.paragraph_format.widow_control = True
    for t in doc.tables:
        full_keep = t.cell(0, 0).text == '参数组及现值'
        if full_keep:
            find('综上，参数的数学').paragraph_format.keep_with_next = True
        for ri, row in enumerate(t.rows):
            for cell in row.cells:
                for p in cell.paragraphs:
                    if full_keep or ri >= len(t.rows) - 3:
                        p.paragraph_format.keep_with_next = ri < len(t.rows) - 1
                    for r in p.runs:
                        if '我们' in r.text:
                            r.text = r.text.replace('我们的', '本项目的').replace('我们', '本项目')
    return doc


if __name__ == '__main__':
    backup = OUTPUT.parent / '.hess_section23_20261018' / 'before_prose_revision.docx'
    if not backup.exists():
        shutil.copy2(OUTPUT, backup)
    doc = Document(backup)
    old_math = len(doc._element.xpath('.//m:oMath'))
    old_images = len(doc.inline_shapes)
    revise(doc)
    assert len(doc._element.xpath('.//m:oMath')) == old_math
    assert len(doc.inline_shapes) == old_images
    assert not any('我们' in p.text for p in doc.paragraphs)
    doc.save(OUTPUT)
    print(f'OUTPUT={OUTPUT}\nMATH={old_math}\nIMAGES={old_images}\nTABLES={len(doc.tables)}')
