"""Five-page effects-focused condensation; preserve the full research report."""
from pathlib import Path
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
import build_hess_section23_report as full

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs/reports/2.3_基于Hess模型的数字人操纵建模_修改效果与联调验证_5页精简稿.docx'
ASSETS = full.ASSETS
doc = Document()
full.old.setup(doc)
doc.core_properties.title = '基于Hess模型的数字人操纵建模 修改效果与联调验证'
doc.core_properties.subject = '参数调整及效果 模型联调与运行验证'
doc.styles['Title'].font.size = Pt(20)
doc.styles['Heading 1'].font.size = Pt(15)
doc.styles['Heading 2'].font.size = Pt(12)
for name in ['Title', 'Heading 1', 'Heading 2']:
    doc.styles[name].font.color.rgb = RGBColor(0, 0, 0)
full.old.FIG = 0

def p(text, size=11):
    para = full.P(doc, text, size)
    para.paragraph_format.first_line_indent = Pt(22 if size >= 11 else 0)
    para.paragraph_format.line_spacing = 1.35
    para.paragraph_format.space_after = Pt(7)
    return para

def fig(name, caption, width=6.45, folder=ASSETS):
    full.F(doc, folder / name, caption, width)

def table(headers, rows, widths):
    full.T(doc, headers, rows, widths, 10)

def page():
    doc.add_page_break()

# Page 1 — parameter range and directly observed saturation.
doc.add_paragraph('2.3 基于Hess模型的数字人操纵建模', style='Title')
p('修改效果与联调验证    2026 年 10 月 18 日', 10)
p('本项目已将 Hess 模型接入数字人俯仰操纵通道，完成参数范围匹配、输出连续性处理与模拟器联调。现有运行记录显示，持续限幅现象减少，指令二次差分峰值降低；这些变化属于不同运行之间的观察结果，尚不能全部归因于单项修改。当前成果主要是软件实现和阶段仿真验证。')
doc.add_heading('2.3.1 参数调整及效果', level=1)
p('（1）虚拟力范围与映射参数匹配。针对诊断运行中长期限幅的问题，本项目将虚拟力限值由 ±1.5 N 调整为 ±3 N，并采用 0.1 ratio/N 的映射增益、±0.30 ratio 的映射幅值限制和最高 15% 的残差权限。在零偏置的静态条件下，3 N 对应 0.30 ratio，权限缩放后为 0.045 ratio，低于 0.05 ratio 的残差限值。')
full.E(doc, ['Fmatch = U/GF = 0.30/0.1 = 3 N     aU = 0.15 × 0.30 = 0.045 ratio'])
p('上述计算说明给定参数之间的范围相容性，是事后数学解释，不是人体力量或驾驶盘刚度的实测依据。调整后，1.5～3 N 的请求可保留幅值差异；原始请求的完整诊断仍依靠限幅前后分别记录。')
fig('saturation.png', '三次运行的虚拟力限幅比较  不同工况下的描述性结果')
table(['指标', '9月14日\n诊断运行', '9月27日\n全流程运行', '10月12日\n阶段运行'], [
    ['限幅样本比例', '95.725%', '0.086%', '0.155%'],
    ['最长连续限幅 / s', '179.437', '0.340', '0.238'],
], [2.05, 1.45, 1.5, 1.55])
p('后两次运行未出现诊断运行中同量级的持续贴限现象，可用于分析的未截断样本较多。但三次运行的限值、任务范围及日志字段不同，比例下降不能全部归因于限值调整，也不能据此确认虚拟力的物理尺度正确。')

# Page 2 — continuous output, with quantitative boundary retained.
page()
p('（2）参考目标与输出连续性处理。本项目使既有俯仰控制器与 Hess 通道使用同一平滑参考，时间常数设为 0.35 s；同时配置权限缓变以及最终指令的速率、加速度约束。前者减少两通道因参考不同而产生的计算差异，后者用于限制接入过程和连续操纵中的指令突变。')
p('真实操纵机构具有有限运动速度和加速度，为设置连续性约束提供了物理动机；当前 ratio 尚未标定为真实行程，因此 0.35 ratio/s 和 1.0 ratio/s² 仍是软件工程限值。在 0.10 s 步长下，分别对应每步指令增量不超过 0.035 ratio、内部速率变化不超过 0.10 ratio/s。')
fig('derivatives.png', '共同阶段最终指令的一阶与二阶差分  按模拟器时间重算')
table(['比较指标', '9月27日全流程运行', '10月12日阶段运行'], [
    ['最大绝对变化率 / ratio/s', '0.350', '0.350'],
    ['最大绝对二次差分 / ratio/s²', '6.215', '1.310'],
    ['样本间隔中位数 / s', '0.109375', '0.109375'],
], [2.65, 1.95, 1.95])
p('比较仅覆盖起飞滑跑、抬轮、初始爬升、爬升、改平和巡航，包含阶段切换点。一阶差分按相邻指令差除以相邻模拟器时间差计算，二阶差分再以当前时间差相除。该口径下，二阶差分峰值约降低 78.9%，表明最近一次运行中的指令变化较缓和，但尚不能分离参数约束与任务轨迹差异的作用。')
p('需要保留的边界是：重算峰值 1.310 ratio/s² 仍高于内部设定的 1.0 ratio/s²。内部步长、模拟器时间和末端幅值截断可能造成差异，因而不能表述为实际输出已在所有时间口径下严格满足该上限。')
p('（3）感知参数的实现效果。连续死区、误差率滤波及处理时延已纳入计算与测试。连续死区消除了阈值处的幅值跳变，微分平滑用于抑制高频分量；其阈值和时间参数尚未通过驾驶员数据辨识，也缺少独立消融结果，当前不将这些设置列为已证实的跟踪性能提升。')

# Page 3 — system integration and run coverage.
page()
doc.add_heading('2.3.2 模型联调与运行验证', level=1)
p('（1）端到端计算与执行链已接通。本项目完成了从任务目标、共享参考、Hess 虚拟力、接口映射和残差合成，到安全检查、模拟器写入、状态读回及审计记录的联调。Hess 通道作用于俯仰轴，滚转、偏航和油门仍由既有控制器负责；因此，下述任务结果是组合控制系统的结果，不代表 Hess 模型独立完成全部飞行任务。')
fig('project_chain.png', '本项目已实现的模型接入与执行链', folder=full.old.ASSETS)
p('2026 年 10 月 18 日的离线复核中，Hess 核心、映射、集成、任务指标和全任务相关的 5 个测试文件共 98 项测试通过，覆盖死区、时延、余差复现、共享参考、残差权限及末端连续性等行为。这些测试支持给定样例下的软件实现正确性，不构成人因真实性验证。')
table(['运行', '记录规模及绑定情况', '联调结果'], [
    ['9月14日诊断运行', '2316 样本\n约 293.54 s\n完整状态绑定率 0%', '用于俯仰与虚拟力诊断\n未形成完整状态证据'],
    ['9月27日全流程运行', '11619 样本\n约 1300.22 s\n完整状态绑定率 100%', '流程到达 COMPLETE\n质量指标 9 项通过、2 项未通过'],
    ['10月12日阶段运行', '2579 样本\n约 291.83 s\n完整状态绑定率 100%', '完成起飞至巡航阶段\n8 项通过、3 项未评估'],
], [1.5, 2.2, 2.85])
p('最近阶段运行记录了 2580 次连续飞控写入和 17 次离散写入，控制权限已释放。由于端点暂停状态未成功读回，正式结果仍为“带偏差完成”。因此，目前可以确认计算与执行链已运行，并获得阶段任务证据，但不能将其写为全流程无偏差通过。')

# Page 4 — tracking and quality rather than general claims of improvement.
page()
p('（2）跟踪效果已形成可比较记录。本项目按共同阶段汇总俯仰误差均方根（RMSE），避免将全流程运行与阶段运行的总体误差直接比较。该指标按各运行样本计算，并非同一任务时长的时间加权对照。')
fig('rmse.png', '三次运行共同阶段的俯仰跟踪误差')
rows = []
for phase, name in zip(full.old.PHASES, full.old.PHASE_CN):
    values = [m['phase_metrics'][phase]['tracking']['pitch_error_deg']['rmse'] for m in full.M]
    rows.append([name, *[f'{v:.3f}' for v in values]])
table(['阶段', '9月14日 / deg', '9月27日 / deg', '10月12日 / deg'], rows, [1.6, 1.65, 1.65, 1.65])
p('相对诊断运行，后两次运行在多个共同阶段呈现较低的 RMSE。进一步比较后两次运行，10 月 12 日抬轮阶段为 3.504°，高于 9 月 27 日的 3.232°；改平阶段由 1.752°变为 1.885°，巡航由 0.189°变为 0.198°。因此，现有数据没有显示各阶段跟踪精度一致提高，连续性指标的改善也不能直接替代跟踪效果评价。')
p('（3）任务完成与质量通过已分别核验。9 月 27 日运行完成全流程，但进近最大横向偏差约 206.04 m，高于配置门槛 90 m；最大空速误差约 13.43 kt，高于 10 kt。10 月 12 日运行未覆盖进近，不能据此认定这两项问题已解决。两项偏差涉及航迹、能量管理及阶段入口状态，目前也不能只归因于俯仰 Hess 通道。')
p('由此，联调结果能够支持“模型已接入并在指定任务范围内运行”的结论；要判断单项修改带来的独立性能增益，仍需在同一初始状态和任务条件下进行基线对照与重复试验。')

# Page 5 — real report screenshot, completion statement, compact traceability.
page()
p('（4）阶段运行的质量证据。下图保留既有阶段验证报告中的指标截图，展示起飞滑跑、空中包线及巡航阶段的部分结果。截图中的“实测”指 X-Plane 仿真采集，不是实机或真人测量；通过门槛均为项目试验配置。')
full.cropped_screenshot(doc, ROOT/'docs/reports/.qa_hess13_continuity_final/page-6.png',
    '10月12日阶段运行的既有报告截图  原表数据未改写', top=.065, bottom=.085, width=4.65)
p('该运行共 8 项已评估指标通过，3 项进近指标未评估。截图之外的第八项为巡航最大垂直速度绝对值，约 123.28 fpm，低于配置门槛 150 fpm。上述结果说明组合系统在本次起飞至巡航范围内满足所评估门槛，不构成完整飞行包线或全部任务通过的证据。')
p('综合来看，本项目的修改已形成两方面成果：参数方面完成了虚拟力与接口范围匹配，并观察到持续截断减少和二阶指令差分峰值降低；联调方面完成了单轴模型接入、输出执行和记录回读，获得 98 项离线测试通过及阶段仿真结果。真实操纵力标定、单项修改的因果增益和全流程质量通过，仍不属于当前已验证成果。')
p('证据索引：参数与实现见 control/ 下 hess_core.py、hess.py、hess_config.py 和 mission.py；数值比较来自三次运行的 control_metrics.json、control_timeseries.csv 与 final_report.json。运行日期沿用本报告统一标注，原始日志编号保留用于追溯：', 9)
p('9月14日 → HESS-TAKEOFF-20260914-LIVE-03；9月27日 → HESS-FORCE3-FULL-20260915-LIVE-01；10月12日 → HESS13-CONT-20260927-G12-01。截图来源为既有阶段验证报告第6页。离线测试结果沿用完整报告中 2026年10月18日的复核记录。', 9)

# Keep table rows intact and ensure repeated headers and readable alignment.
for t in doc.tables:
    for row in t.rows:
        for cell in row.cells:
            for para in cell.paragraphs:
                para.paragraph_format.line_spacing = 1.2
                para.paragraph_format.space_after = Pt(3)
                para.paragraph_format.space_before = Pt(3)
for para in doc.paragraphs:
    if para.style.name == 'Caption':
        para.paragraph_format.space_after = Pt(6)
# Use page-break-before on the following paragraph so the standalone break
# paragraph cannot spill onto a blank page after a full content page.
for para in list(doc.paragraphs):
    if para._p.xpath('.//w:br[@w:type="page"]') and not para.text.strip():
        following = para._p.getnext()
        from docx.text.paragraph import Paragraph
        Paragraph(following, doc._body).paragraph_format.page_break_before = True
        para._p.getparent().remove(para._p)
doc.save(OUT)
print(OUT)
