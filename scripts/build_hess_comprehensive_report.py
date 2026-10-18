from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
import numpy as np
from docx import Document
from docx.shared import Inches, Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

import build_manipulation_progress_report as base

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / 'docs/reports'
ASSETS = REPORTS / '.hess_comprehensive_20261017'
OUTPUT = REPORTS / '操纵模型研究进展完整调研报告_Hess模型与项目工作_20261017.docx'
RUN_IDS = ['HESS-TAKEOFF-20260914-LIVE-03', 'HESS-FORCE3-FULL-20260915-LIVE-01', 'HESS13-CONT-20260927-G12-01']
LABELS = ['9月14日早期运行', '9月15日 HESS 1.2.0', '9月27日 HESS 1.3.0']
PHASES = ['TAKEOFF_ROLL', 'ROTATE', 'INITIAL_CLIMB', 'CLIMB', 'LEVEL_OFF', 'CRUISE']
PHASE_CN = ['起飞滑跑', '抬轮', '初始爬升', '爬升', '改平', '巡航']
COLORS = ['#8B98A8', '#2D6899', '#C57935']
METRICS = [json.loads((ROOT / 'test-results/runs' / rid / 'reports/control_metrics.json').read_text(encoding='utf-8')) for rid in RUN_IDS]


def read_rows(index):
    with (ROOT / 'test-results/runs' / RUN_IDS[index] / 'reports/control_timeseries.csv').open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def arr(rows, key):
    return np.array([float(r[key]) if r.get(key) not in ('', None) else np.nan for r in rows])


def derived(rows):
    t, u = arr(rows, 'simulator_time_s'), arr(rows, 'pitch')
    dt = np.diff(t)
    valid = dt > 0
    v = np.full(len(t)-1, np.nan)
    v[valid] = np.diff(u)[valid]/dt[valid]
    a = np.diff(v)/dt[1:]
    return {'time': t, 'dt': dt, 'v': v, 'a': a, 'vmax': float(np.nanmax(abs(v))), 'amax': float(np.nanmax(abs(a))), 'dt_min':float(dt[valid].min()), 'dt_median':float(np.median(dt[valid])), 'dt_max':float(dt[valid].max())}


def savefig(name):
    plt.savefig(ASSETS / name, dpi=220, bbox_inches='tight', facecolor='white')
    plt.close()


def box(ax, xy, size, text, color='#EDF3F8', fontsize=11):
    x,y=xy; w,h=size
    ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0.02,rounding_size=0.08',facecolor=color,edgecolor='#8093A8',linewidth=1))
    ax.text(x+w/2,y+h/2,text,ha='center',va='center',fontsize=fontsize,linespacing=1.6)


def arrow(ax,p,q,color='#446781'):
    ax.add_patch(FancyArrowPatch(p,q,arrowstyle='-|>',mutation_scale=13,color=color,linewidth=1.3))


def figures():
    ASSETS.mkdir(parents=True,exist_ok=True)
    font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
    plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'axes.titleweight':'normal','figure.dpi':150})
    fig,ax=plt.subplots(figsize=(11.8,5.1)); ax.set(xlim=(0,12),ylim=(0,5)); ax.axis('off')
    specs=[(.1,3.35,1.5,'任务目标\n与飞行状态'),(2.05,3.35,1.7,'感知与趋势\n误差及误差率'),(4.25,3.35,1.7,'中枢处理\n策略与时延'),(6.45,3.35,1.8,'神经肌肉\n二阶动态'),(8.75,3.35,1.5,'操纵装置\n与飞机')]
    for x,y,w,s in specs:box(ax,(x,y),(w,.95),s)
    for p,q in [((1.6,3.82),(2.05,3.82)),((3.75,3.82),(4.25,3.82)),((5.95,3.82),(6.45,3.82)),((8.25,3.82),(8.75,3.82))]:arrow(ax,p,q)
    box(ax,(4.35,1.45),(3.6,.95),'本体感觉反馈与内部被控对象模型\n解释自身操纵可能引起的动态',fontsize=10)
    arrow(ax,(8.1,3.35),(8.1,1.93));arrow(ax,(8.1,1.93),(7.95,1.93))
    arrow(ax,(6.2,2.4),(6.2,3.82))
    ax.text(6.30,3.48,'−',ha='center',va='center',fontsize=12)
    ax.plot([10.25,10.75,10.75,.85,.85],[3.82,3.82,.7,.7,3.35],color='#446781',lw=1.2)
    ax.text(7.5,.32,'飞机状态经显示与感知构成外反馈',ha='center',fontsize=10)
    box(ax,(8.7,1.45),(2.0,.95),'输出端余差\n未解释的随机成分',color='#F6EFE6',fontsize=10);arrow(ax,(9.7,2.4),(8.5,3.7))
    ax.text(.1,4.7,'Hess 结构驾驶员模型的概念闭环',fontsize=15)
    ax.text(.1,.05,'示意图用于说明结构思想；具体拓扑和参数随所采用模型变体而变化。',fontsize=9,color='#555555')
    savefig('hess_concept.png')

    fig,ax=plt.subplots(figsize=(11.8,5.2));ax.set(xlim=(0,12),ylim=(0,5.1));ax.axis('off')
    box(ax,(.2,3.6),(2.2,1),'认知与任务阶段\n生成语义目标')
    box(ax,(2.95,3.6),(2.2,1),'共享俯仰参考\n一阶低通')
    box(ax,(5.7,3.85),(2.0,.75),'Legacy 俯仰基线')
    box(ax,(5.7,2.55),(2.0,.9),'HESS 虚拟操纵力\n映射与阶段权限')
    box(ax,(8.35,3.05),(3.25,1.3),'基线加 HESS 残差\n统一幅值  速率  加速度约束',color='#F6EFE6')
    arrow(ax,(2.4,4.1),(2.95,4.1));arrow(ax,(5.15,4.1),(5.7,4.2));arrow(ax,(4.1,3.6),(5.7,3.0));arrow(ax,(7.7,4.2),(8.35,3.9));arrow(ax,(7.7,3),(8.35,3.5))
    box(ax,(8.35,.85),(3.25,.9),'安全裁决与 XPC 写入\n独立读回和审计')
    box(ax,(.2,.85),(6.8,.9),'X Plane C172 飞机状态\n俯仰  空速  高度  阶段与时间绑定')
    arrow(ax,(10,3.05),(10,1.75));arrow(ax,(8.35,1.3),(7,1.3));arrow(ax,(1.25,1.75),(1.25,3.6))
    ax.text(.2,4.9,'当前项目中的 Hess 接入位置',fontsize=15)
    ax.text(.3,2.45,'滚转  偏航  油门仍由 Legacy 控制',fontsize=10,color='#555555')
    ax.text(.3,.2,'HESS 权限为残差缩放系数；不能解释为对任务结果的贡献百分比。',fontsize=9,color='#555555')
    savefig('project_chain.png')

    fig,axes=plt.subplots(1,2,figsize=(11.4,3.8))
    x=np.linspace(-.4,.4,401);h=.1
    axes[0].plot(x,np.where(abs(x)<=h,0,x),'--',c=COLORS[0],label='阈值内归零 阈值外保留原值')
    axes[0].plot(x,np.sign(x)*np.maximum(abs(x)-h,0),c=COLORS[1],label='连续死区')
    axes[0].set(xlabel='俯仰误差 / deg',ylabel='感知误差 / deg',title='死区边界的连续性');axes[0].legend(fontsize=8)
    t=np.arange(0,2.1,.1);r=1-np.exp(-t/.35)
    axes[1].step(t,np.ones_like(t),where='post',c=COLORS[0],ls='--',label='单位阶跃目标')
    axes[1].plot(t,r,'o-',ms=3,c=COLORS[1],label='共享一阶滤波参考')
    axes[1].set(xlabel='时间 / s',ylabel='归一化目标',title='时间常数 0.35 s 的数学响应');axes[1].legend(fontsize=8)
    for ax in axes:ax.grid(alpha=.2)
    plt.tight_layout();savefig('mechanism.png')

    fig,ax=plt.subplots(figsize=(11.4,4.2));x=np.arange(len(PHASES));w=.23
    for k,(m,label,c) in enumerate(zip(METRICS,LABELS,COLORS)):
        vals=[m['phase_metrics'][p]['tracking']['pitch_error_deg']['rmse'] for p in PHASES]
        bars=ax.bar(x+(k-1)*w,vals,w,label=label,color=c)
        ax.bar_label(bars,fmt='%.2f',fontsize=8,padding=3)
    ax.set_xticks(x,PHASE_CN);ax.set(ylabel='俯仰 RMSE / deg',ylim=(0,4.7));ax.legend(ncol=3,loc='upper right',fontsize=9);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    savefig('rmse_comparison.png')

    fig,axes=plt.subplots(1,2,figsize=(11.3,3.6)); names=['9月14日','9月15日','9月27日']
    for ax,key,mult,label in [(axes[0],'force_limit_hit_fraction',100,'虚拟力限幅样本占比 / %'),(axes[1],'maximum_continuous_force_limit_s',1,'最长连续限幅时长 / s')]:
        vals=[m['hess'][key]*mult for m in METRICS];bars=ax.bar(names,vals,color=COLORS);ax.set_yscale('log');ax.set_ylabel(label);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
        for bar,v in zip(bars,vals):ax.text(bar.get_x()+bar.get_width()/2,v*1.12,f'{v:.3f}',ha='center',fontsize=10)
        ax.set_ylim(.03,1000)
    fig.suptitle('纵轴采用对数刻度  三次运行条件及日志字段不同',fontsize=11);plt.tight_layout();savefig('saturation_comparison.png')

    rows=read_rows(2);t=arr(rows,'simulator_time_s');t-=t[0]
    fig,axes=plt.subplots(4,1,figsize=(11.5,8),sharex=True)
    for key,label,c in [('target_pitch_deg','目标',COLORS[1]),('actual_pitch_deg','实际',COLORS[2])]:axes[0].plot(t,arr(rows,key),label=label,c=c,lw=1)
    axes[0].set_ylabel('俯仰 / deg');axes[0].legend(ncol=2,fontsize=9)
    for key,label,c in [('hess_raw_pilot_output_n','限幅前',COLORS[1]),('hess_limited_pilot_output_n','限幅后',COLORS[2])]:axes[1].plot(t,arr(rows,key),label=label,c=c,lw=.8)
    axes[1].axhline(3,color='#A94D4D',ls='--',lw=.8);axes[1].axhline(-3,color='#A94D4D',ls='--',lw=.8);axes[1].set_ylabel('虚拟力 / N');axes[1].legend(ncol=2,fontsize=9)
    axes[2].plot(t,arr(rows,'final_pitch_rate_per_s'),c=COLORS[1],lw=.9);axes[2].set_ylabel('内部变化率\nratio/s')
    axes[3].plot(t,arr(rows,'final_pitch_acceleration_per_s2'),c=COLORS[2],lw=.9);axes[3].set_ylabel('内部加速度\nratio/s²');axes[3].set_xlabel('相对模拟器时间 / s')
    for ax in axes:ax.grid(alpha=.2)
    plt.tight_layout();savefig('run13_timeseries.png')

    derived_results={}
    fig,axes=plt.subplots(2,1,figsize=(11.3,5.3),sharex=True)
    for i in (1,2):
        rows=read_rows(i); rows=[r for r in rows if r['phase'] in PHASES]
        d=derived(rows);derived_results[RUN_IDS[i]]={k:v for k,v in d.items() if not isinstance(v,np.ndarray)}
        t=d['time']-d['time'][0]
        axes[0].plot(t[1:],d['v'],lw=.8,c=COLORS[i],label=LABELS[i]);axes[1].plot(t[2:],d['a'],lw=.8,c=COLORS[i],label=LABELS[i])
    axes[0].set_ylabel('按时间差计算\n变化率 / ratio/s');axes[1].set_ylabel('按时间差计算\n加速度 / ratio/s²');axes[1].set_xlabel('共同阶段相对时间 / s')
    for ax in axes:ax.grid(alpha=.2);ax.legend(fontsize=9)
    plt.tight_layout();savefig('actual_time_continuity.png')
    (ASSETS/'recalculated_metrics.json').write_text(json.dumps(derived_results,ensure_ascii=False,indent=2),encoding='utf-8')
    return derived_results


def paragraph(doc,text,size=10.5):
    p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.line_spacing=1.4;p.paragraph_format.space_after=Pt(7)
    base.set_run_font(p.add_run(text),base.FONT_BODY,size)
    return p


def heading(doc,text,level=1):
    doc.add_heading(text,level=level)


def newpage(doc,title):
    doc.add_page_break();heading(doc,title)


def table(doc,headers,rows,widths=None,size=9):
    if widths is None: widths=[6.55/len(headers)]*len(headers)
    base.add_table(doc,headers,[[str(v) for v in r] for r in rows],widths,font_size=size)


FIG=0
def figure(doc,path,caption,width=6.5):
    global FIG
    FIG+=1;base.add_figure(doc,path,f'图 {FIG}  {caption}',width=width)


def eq(doc,parts,number=None):
    # Native Word mathematical objects, including fractions and scripts.
    p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before=Pt(4);p.paragraph_format.space_after=Pt(7)
    om=OxmlElement('m:oMath')
    for item in parts:om.append(mr(item) if isinstance(item,str) else item)
    p._p.append(om)
    if number:p.add_run(f'    ({number})')


def mr(s):
    r=OxmlElement('m:r');t=OxmlElement('m:t');t.text=s;r.append(t);return r


def frac(a,b):
    f=OxmlElement('m:f')
    for name,s in [('num',a),('den',b)]:
        n=OxmlElement('m:'+name);n.append(mr(s));f.append(n)
    return f


def setup(doc):
    base.configure_styles(doc);s=doc.sections[0]
    s.page_width=Cm(21);s.page_height=Cm(29.7);s.left_margin=Cm(2.15);s.right_margin=Cm(2.15);s.top_margin=Cm(1.8);s.bottom_margin=Cm(1.7)
    s.header_distance=Cm(.7);s.footer_distance=Cm(.7)
    s.different_first_page_header_footer=True
    h=s.header.paragraphs[0];h.alignment=WD_ALIGN_PARAGRAPH.RIGHT
    base.set_run_font(h.add_run('数字人项目操纵模型研究进展'),base.FONT_CN,8,color='000000')
    base.add_page_number(s.footer.paragraphs[0])
    doc.core_properties.title='操纵模型研究进展完整调研报告'
    doc.core_properties.subject='Hess 模型原理  项目修改依据  仿真结果与后续验证'
    doc.core_properties.author='数字人项目组'


def build():
    d=figures()
    print(json.dumps(d,ensure_ascii=False,indent=2))
    doc=Document();setup(doc)
    title=doc.add_paragraph(style='Title');title.paragraph_format.space_before=Pt(34)
    title.add_run('操纵模型研究进展\n完整调研报告')
    paragraph(doc,'Hess 模型原理与数字人项目工作',14)
    paragraph(doc,'报告日期  2026 年 10 月 17 日',10)
    heading(doc,'研究结论概述',1)
    paragraph(doc,'我们已将 Hess 结构驾驶员模型接入数字飞行员的俯仰操纵通道，并围绕感知误差、控制时序、基线组合、输出连续性和运行审计进行了工程化修改。当前系统能够运行认知目标到模拟器操纵输出的闭环，已形成代码、自动化测试、逐样本日志及阶段验证报告。现阶段成果主要属于模型实现与仿真集成，驾驶员行为有效性和真实操纵装置参数仍需进一步验证。')
    paragraph(doc,'Hess 模型为我们提供了描述驾驶员连续操纵的结构：驾驶员依据目标误差及其趋势形成控制需求，经处理时延和神经肌肉动态产生动作，并利用本体感觉和内部被控对象模型进行反馈修正。我们在此基础上处理了软件接入中的具体问题。连续死区、滤波微分、共享参考和加速度约束具有可说明的数学机制；其数值参数仍需以目标机型、设备或人在环数据辨识。')
    paragraph(doc,'已有 HESS 1.2.0 仿真覆盖完整任务流程，但控制质量为 9 项通过、2 项未通过。HESS 1.3.0 覆盖起飞至巡航，8 项已评估指标通过、3 项进近指标未评估，任务因端点暂停回读失败带偏差结束。共同阶段的跟踪误差没有一致改善，当前证据更适合支持连续性处理已经实现及运行可追溯性得到补充。')
    paragraph(doc,'报告以模型原理为起点，逐项对应研究参考、项目修改、计算依据和验证结果；插入四页历史报告原页截图，并给出基于运行记录重新计算的指标图。',10)

    newpage(doc,'一 研究对象与证据范围')
    paragraph(doc,'操纵模型回答的是驾驶员如何把目标与状态差异转化为连续操纵输入。飞机动力学回答的是操纵输入如何引起姿态、速度和航迹变化；认知与程序模型回答的是当前应执行什么任务。三者相互关联，但验证对象不同。本项目将认知和 SOP 任务选择置于上层，以 Hess 表示俯仰连续操纵过程，以 X-Plane C172 表示被控飞机。')
    paragraph(doc,'本报告沿用代码中的 HESS 大写写法表示项目控制器，用 Hess 指代研究者及模型族。论文中的结构、复用代码的具体实现与我们后来增加的工程约束需要分别核对。例如，当前 Logistic 策略混合、离散实现和虚拟力限值属于所采用实现的具体选择，不能全部归为 1979 年论文的原始定义。')
    table(doc,['证据','来源与用途','结论范围'],[
        ['论文与研究报告','Hess 1979 与 1997 等原始来源 [1–5]','结构思想与研究方法'],
        ['当前代码与配置','hess_core.py  hess.py  mission.py  manifest.yaml [6]','当前计算路径和参数状态'],
        ['9月14日运行 A','2316 个控制样本 [7]','俯仰及限幅诊断；完整状态未绑定'],
        ['9月15日运行 B','11619 个样本 全流程 [8]','该版本任务覆盖及质量指标'],
        ['9月27日运行 C','2579 个样本 起飞至巡航 [9]','当前版本阶段联调'],
        ['既有研究与验证报告','模型介绍  力感报告  1.2.0 与 1.3.0 报告 [10–12]','研究过程及历史结论的可视化证据'],
    ],[1.3,2.9,2.35])
    heading(doc,'阅读顺序',2)
    paragraph(doc,'第二部分介绍 Hess 的建模思想和当前采用的计算结构；第三部分说明既有研究如何进入我们的方案；第四部分沿控制链说明项目修改及其依据；第五部分结合原页截图与指标比较说明完成程度；第六部分提出物理标定和闭环对照的后续工作。末尾列出参数来源与证据索引，便于核对。')
    paragraph(doc,'所有运行指标均应连同运行编号、阶段覆盖和版本一起理解。历史报告中的“实机联调”在本报告统一解释为 X-Plane 模拟器联调，不表示真实航空器试验。截图保留原报告文字，其技术含义以本报告说明和原始运行记录为准。')

    newpage(doc,'二 Hess 模型的基本思想')
    heading(doc,'把驾驶员表示为人机闭环中的动态环节',2)
    paragraph(doc,'Hess 1979 年提出的结构驾驶员模型面向补偿跟踪任务，强调来自操纵装置的本体感觉反馈、对被控对象动态的内部表示，以及误差率信息的利用。输出端余差用于描述确定性结构未解释的操纵成分。其研究价值在于，可以把延迟、预测、反馈和执行动态放在同一闭环中分析，而不是只比较最终轨迹误差。[1]')
    figure(doc,ASSETS/'hess_concept.png','Hess 模型的概念闭环  根据文献思想绘制  非论文原图')
    paragraph(doc,'以俯仰跟踪为例，任务层给出目标俯仰角，显示和感知形成目标与实际俯仰角之差；驾驶员同时可能利用误差变化趋势，判断应继续拉杆还是提前减小输入。神经肌肉与操纵装置的动态使动作不可能瞬时完成，感觉反馈则提供有关自身动作的线索。延迟和高增益叠加时，闭环可能产生振荡，因而较小的稳态误差本身不足以证明操纵行为合理。')
    heading(doc,'适用范围与本项目采用范围',2)
    paragraph(doc,'本项目采用单轴俯仰实现，目标是构建可解释、可记录和可辨识的连续操纵环节。模型本身不负责航路规划、SOP 选择或机组协同。Hess 1997 年的相关方法将操纵装置力感纳入操纵品质与驾驶员飞机耦合分析，但该文的方法范围仍主要是单轴任务和线性飞机模型。[2] 我们目前也不把单轴仿真结果推广为全任务人因有效性。')

    newpage(doc,'Hess 模型中的信号与时间过程')
    paragraph(doc,'当前核心以俯仰跟踪误差 e 为输入。误差通道表示对偏差大小的响应，趋势通道表示对偏差变化方向与速度的响应。下面给出当前代码采用的简化表达；它们用于说明实现，并非声称所有 Hess 文献均采用相同公式。[6]')
    eq(doc,['e(t) = r(t) − y(t)'],1)
    eq(doc,['c(t) = (1 − σ) Kₑ eₚ(t) + σ Kė ėₚ(t)'],2)
    eq(doc,['σ = ',frac('1','1 + exp[−β(|ėₚ| − hσ)]')],3)
    paragraph(doc,'r 为目标俯仰角，y 为实际俯仰角，eₚ 和 ėₚ 为经过感知阈值与趋势处理后的信号。σ 在 0 与 1 之间变化，调节误差通道和趋势通道的相对权重；阈值 hσ 与陡峭程度 β 决定切换区域。当前配置选择 Logistic 连续混合，减少硬切换在临界值附近引起的指令跳变，但这些参数尚未经驾驶员数据辨识。')
    heading(doc,'两个延迟的含义',2)
    paragraph(doc,'代码为趋势通道和中枢输出分别设置 τ₁ 与 τ₀。趋势信号先经历 τ₁，混合后的决策信号再经历 τ₀；二者对应不同处理位置，不能简单把所有环节归为同一个反应时间。纯时延在频域中产生随频率增加的相位滞后，因此应与控制增益、机体动态和采样周期联合分析。')
    eq(doc,['Ydelay(s) = exp(−τs)     φ(ω) = −ωτ'],4)
    paragraph(doc,'实现采用固定步长 FIFO，延迟样本数为 round(τ/Δt)。若 Δt 为 0.1 s，τ₀=0.18 s 被实现为 2 个样本，即约 0.20 s；τ₁=0.10 s 对应 1 个样本。这个量化差异说明，配置中的连续时间参数和实际离散延迟需要同时记录。现有模型没有实现分数延迟补偿，后续辨识时应把该限制计入。')
    heading(doc,'结构参数不等同于驾驶员个体参数',2)
    paragraph(doc,'增益、延迟和策略阈值决定模型如何响应误差，但当前数值大多是工程初始化。我们可以说明其方向性作用，例如增加延迟可能降低相位裕度；不能仅因设置了某组数值，就把模型命名为已经验证的专家或新手驾驶员。技能分级仍需重复跟踪任务和留出驾驶员数据支持。')

    newpage(doc,'Hess 模型中的执行动态与局部反馈')
    heading(doc,'神经肌肉环节',2)
    paragraph(doc,'当前实现用单位静态增益的二阶系统描述执行动态。自然频率决定响应速度尺度，阻尼比影响超调和振荡倾向。模型的作用是使控制需求通过有限带宽的动态环节形成输出；该结构不能单独表示驾驶盘摩擦、配平力或升降舵气动铰链力矩。')
    eq(doc,['Ynm(s) = ',frac('ωₙ²','s² + 2ζωₙs + ωₙ²')],5)
    paragraph(doc,'配置使用 ωₙ=10 rad/s、ζ=0.707。代码以二状态系统进行零阶保持离散化，Aᵈ=exp(AΔt)，Bᵈ=A⁻¹(Aᵈ−I)B。相较于直接以欧拉法推进，该实现保留所选线性连续系统在固定采样间隔下的状态转移关系；它并不提高原始生理参数的真实性。')
    heading(doc,'本体反馈与内部模型',2)
    eq(doc,['Yf(s) = ',frac('K₁s','s + 1/T₁')],6)
    paragraph(doc,'当前本体反馈以高通形式表示，强调操纵变化的局部反馈。内部模型 Ym 表示驾驶员侧对被控对象响应的预期，与 X-Plane 中的真实被控对象分开保存。实现允许用 αm 和 ΔT₂ 改变内部模型的增益与时间常数，以研究预期和实际响应不一致时可能出现的行为差异。现有代码采用上一周期确定性输出与内部模型输出作为局部反馈输入，以避免瞬时代数环。')
    heading(doc,'余差及其可重复性',2)
    eq(doc,['nₖ = a nₖ₋₁ + σn √(1 − a²) ξₖ     a = exp(−2πfₙΔt)'],7)
    paragraph(doc,'ξ 为标准正态随机数，余差经过一阶滤波形成有色随机成分。创新项系数由目标稳态 RMS 计算，固定随机种子可以使同一输入下的试验复现。当前 RMS 为 0.012 N，带宽为 1.5 Hz；这些值是虚拟力空间中的设置，尚不能解释为某类真实驾驶员的手部噪声。')
    paragraph(doc,'因此，当前 Hess 核心具备“感知、趋势、时延、反馈、执行和余差”的计算链。我们的后续工作需要分别验证数值实现是否正确、物理接口是否合理、驾驶员参数是否能由数据辨识，不能用其中一个层次的通过替代其他层次。')

    newpage(doc,'三 既有研究如何进入我们的方案')
    paragraph(doc,'我们的参考主要发生在模型结构、试验设计和评价方法三个层面。Hess 文献提供结构思想，复用代码提供可运行起点，后续控制与人因研究提供辨识和验收方法。当前系统并未直接实现下面所有参考模型，表中明确其用途。[1–6]')
    table(doc,['来源','参考内容','在本项目中的位置','当前边界'],[
        ['Hess 1979 [1]','本体反馈 内部表示 误差率与余差','俯仰结构核心及研究解释','结构采用；个体参数未辨识'],
        ['Hess 1997 [2]','力感动态及驾驶员飞机耦合','提出操纵装置模型与频域检验路线','力感结构尚未完整接入'],
        ['McRuer 与 Krendel [3]','手动控制的频域描述','交越频率 相位与带宽评价','作为后续独立评价方法'],
        ['Pool 等 [4]','目标与扰动激励的辨识作用','斜坡 多正弦与独立验证集','专门辨识试验尚未完成'],
        ['Xu 等 [5]','飞行程序的认知建模','QN ACTR 与 SOP 目标来源','不替代连续操纵验证'],
        ['来源实现 [6]','digital_pilot_platform\nMIT 许可的 Hess 实现','误差趋势混合 延迟 本体反馈 神经肌肉等','代码来源与论文来源分别记录'],
    ],[1.2,1.75,1.9,1.7],8.8)
    heading(doc,'我们保留了什么',2)
    paragraph(doc,'我们保留了复用实现中各动态环节的相对位置，以及误差与趋势、局部反馈、内部模型和输出余差的分工。数值实现将依赖连续到离散库的二阶神经肌肉转换改为等价的二维矩阵指数计算，以适配项目依赖环境。此项修改属于计算实现调整，不应被表述为新的驾驶员生理机制。')
    heading(doc,'我们增加了什么',2)
    paragraph(doc,'我们增加了认知语义目标到 Hess 输入的接口、目标时间有效性和飞机身份检查、映射与写入权限边界、阶段控制组合以及逐样本诊断。在出现振荡和贴限问题后，又针对目标不连续、微分噪声、控制权叠加和实际时间间隔进行了修订或提出后续验证。这些工作把文献模型转换为可以在指定仿真环境中研究的系统。')
    paragraph(doc,'需要保留的研究边界是：当前参数没有形成“论文取值—机型尺度变换—试验辨识—独立验证”的完整链条。对于缺少实测依据的数值，本报告将其称为工程初值或试验约束，而不补写为物理推导结果。')

    newpage(doc,'四 我们在项目中的模型接入工作')
    figure(doc,ASSETS/'project_chain.png','当前认知目标到模拟器执行的数据链  根据代码绘制')
    paragraph(doc,'认知与任务层通过 FlightGuidanceCommand 传递目标姿态、速度、航向和阶段信息。目标保持模块检查时间有效性、飞机身份和阶段连续性，任务控制器生成共享俯仰参考。Hess 计算俯仰虚拟力，Legacy 控制器同时提供俯仰基线以及滚转、偏航、油门输出。当前默认全任务组合为基线加低权限 Hess 残差。[6]')
    paragraph(doc,'这种接入方式使我们能够在保留任务基线的条件下观察 Hess 动态，并限制其每周期对最终俯仰输出的影响。阶段权限的最大值为 15%，这只是残差通道的缩放系数，不是 Hess 对飞行性能贡献的百分比，也不表示所有任务由 Hess 独立完成。')
    heading(doc,'纯模型与模拟器接口的边界',2)
    paragraph(doc,'Hess 核心只接受误差与固定步长，不直接调用网络或模拟器写入。输出进入映射与组合后，还经过包线检查、操纵争用检查、短期权限、一次性写入凭证和读回记录。默认配置不填入力到俯仰比例的增益及符号，未显式提供时拒绝运行。实验运行使用单独标定编号，便于将结果对应到当次配置。')
    paragraph(doc,'这项工作的直接成果是形成可回归的闭环接口与审计证据。它提高了定位问题的能力，例如可以区分 Hess 原始输出贴限、映射速率限幅、最终组合限幅以及模拟器读回异常；它尚不证明虚拟力与真实手力之间具有一致的量纲尺度。')

    newpage(doc,'从振荡现象到感知与时序修订')
    paragraph(doc,'1.1.0 的架构记录指出，受控 G12 运行曾出现可重复的俯仰极限环。我们据此检查采样、目标生成和控制叠加，而不是仅以最终误差调低单个增益。该阶段修改包括控制周期总时长补偿、连续感知死区、目标平滑与俯仰轴控制组合调整。当前核心使用低通微分估计误差率。[6]')
    heading(doc,'有限感知阈值与连续死区',2)
    eq(doc,['d(x,h) = sign(x) max(|x| − h, 0)'],8)
    paragraph(doc,'有限感知阈值意味着很小的偏差可能不触发有效修正。若只在阈值内归零、阈值外保留原值，则跨越边界时出现大小约为 h 的跳变；连续死区在边界输出为零，减小这种人为不连续。当前误差阈值 0.10 deg、误差率阈值 0.20 deg/s 的选择仍是工程初值，尚无对应驾驶员阈值测量。')
    figure(doc,ASSETS/'mechanism.png','连续死区与一阶目标滤波的数学示例  不是飞行实测曲线')
    heading(doc,'微分噪声与采样时间',2)
    paragraph(doc,'离散差分将相邻误差之差除以 Δt，测量噪声可能被放大。低通微分以 αd=1−exp(−2πfcΔt) 更新趋势估计，使高频噪声的作用受带宽限制，但滤波也引入滞后，因此 fc=1.5 Hz 应与跟踪带宽联合辨识。执行周期则需包含读取、计算、写入开销；若只在开销之外固定等待，实际周期会大于模型设定。')
    paragraph(doc,'这组修订具有感知和信号处理依据，但现有证据不足以说明所有振荡均由同一原因造成。还需使用固定场景、相同初值和相同扰动逐项消融，量化死区、滤波与组合方式各自的作用。')

    newpage(doc,'从长期贴限到可诊断的残差控制')
    paragraph(doc,'早期运行 A 的虚拟力限幅占比为 95.725%，最长连续限幅约 179.437 s。长时间输出停留在限值附近，意味着大量模型动态可能被截断，单看限幅后曲线难以判断模型结构或尺度是否合理。旧日志还缺少完整状态绑定，降低了对空速、高度和航迹进行追溯的能力。[7]')
    heading(doc,'1 记录未限幅需求和实际输出',2)
    paragraph(doc,'1.2.0 增加限幅前虚拟力、限幅后虚拟力、截断量和持续时间，并在映射层与最终输出层分别记录限幅。当前健康门槛为限幅比例不超过 10%、最长连续限幅不超过 1 s。这些是工程诊断阈值，作用是提示重新标定；尚未与驾驶员操纵品质等级建立对应关系。')
    heading(doc,'2 约束 Hess 残差的作用范围',2)
    eq(doc,['u* = uLegacy + clip(wphase · uHess, −0.05, 0.05)'],9)
    paragraph(doc,'阶段权重一般为 0.05 至 0.15，停车和结束阶段为 0。代码按最大配置权限除以 2 s 限制权重变化率；从 0 增至 0.15 约需 2 s，较小的阶段权重差可能在更短时间内完成。这个设计减小接入瞬间的操纵跳变，但不等同于严格的闭环稳定性证明。')
    heading(doc,'3 对 3 N 试验限值作尺度说明',2)
    paragraph(doc,'后续 9 月 15 日试验把虚拟力限值由 ±1.5 N 调整为 ±3 N，目标是减少长期截断、保留诊断信息。该次实验采用 0.1 ratio/N 的映射增益与 ±0.30 的映射幅值限制，二者乘积关系使 3 N 对应 0.30 ratio；在 15% 权限下，缩放量为 0.045 ratio，低于 0.05 的残差限值。这给出数值边界间的一致性说明。[8]')
    paragraph(doc,'上述计算说明配置如何共同约束输出，不能反推 C172 的真实手力上限。3 N 没有由气动铰链力矩、传动几何或驾驶盘力位移试验推导得到，因此应称为实验虚拟力限值。其选择可以通过饱和扫描和同条件重放继续检验，不能据一次运行结果宣称物理标定完成。')
    paragraph(doc,'此外，旧运行和后续运行同时存在日志、配置与阶段覆盖差异，因此限幅比例的下降只能作为运行现象，不能全部归因于限值增加这一项修改。')

    newpage(doc,'共享参考与最终输出连续性修订')
    paragraph(doc,'1.3.0 针对两个分支在目标变化期间可能使用不同参考的问题，在组合前只计算一次一阶滤波参考，再同时传入 Legacy 与 Hess。此前一条分支可能已响应原始阶跃目标，另一条仍跟踪平滑目标，造成瞬态指令不同步。[6,12]')
    eq(doc,['α = 1 − exp(−Δt/τ)     rₖ = rₖ₋₁ + α(rraw,ₖ − rₖ₋₁)'],10)
    paragraph(doc,'τ=0.35 s 是当前时间常数。若 Δt=0.1 s，α≈0.2485；对恒定阶跃，约 1.05 s 后完成 95% 的目标变化。这个响应来自一阶模型计算，而 0.35 s 本身仍需依照允许滞后、误差和操纵频谱选择。代码首帧将参考初始化为当前原始目标，后续周期执行滤波。')
    heading(doc,'最终合成指令的速率与加速度',2)
    eq(doc,['vreq,ₖ = ',frac('uamp,ₖ − uₖ₋₁','Δt')],11)
    eq(doc,['vlim,ₖ = clip(vreq,ₖ, −vmax, vmax)'],12)
    eq(doc,['vₖ = clip(vlim,ₖ, vₖ₋₁ − amaxΔt, vₖ₋₁ + amaxΔt)'],13)
    eq(doc,['uₖ = uₖ₋₁ + vₖΔt'],14)
    paragraph(doc,'当前 vmax=0.35 ratio/s、amax=1.0 ratio/s²。在 0.1 s 周期下，相邻周期变化率差最多为 0.1 ratio/s；从静止加速到最大变化率至少需要 0.35 s，从 +0.35 反向至 −0.35 至少需要 0.70 s。这些计算解释了限制器为什么可以削弱快速反向，而不需要把效果归于任意增益变化。')
    paragraph(doc,'该约束作用于归一化仿真指令，尚不等同驾驶盘的 m/s² 或操纵力的 N/s²。当前代码在积分后还执行幅值裁剪，接近边界时需要检查内部速率状态与实际输出差分是否一致。固定步长约束、模拟器时间下的差分约束和真实机械约束应分别验收。')
    paragraph(doc,'已有离线测试报告给出共享参考差 0 deg、变化率与加速度约束违规数为 0。仿真日志则显示实际时间差存在变化，因而需要继续复核时间基准；本报告在后文给出重算结果。[12]')

    newpage(doc,'五 历史报告中的全流程运行证据')
    paragraph(doc,'下面是 9 月 15 日既有报告第 4 页的原页截图，保留表格、曲线和说明。它显示 3 N 虚拟力限值下的全流程记录及分阶段瞬态；可与原始 control_metrics.json 及 CSV 交叉核对。[8,11]',10)
    figure(doc,ROOT/'test-results/runs'/RUN_IDS[1]/'reports/.force3_report_qa3/final-page-4.png','既有全流程运行报告第 4 页截图  运行 B',width=5.15)
    paragraph(doc,'该次运行限幅命中为 10/11619 个样本，即 0.086%；最长连续限幅 0.340 s。截图中的“力”均为模型虚拟力。原页统计能支持该次饱和状态描述，不能单独证明限幅调整的因果效果或真实驾驶员力感。',10)

    newpage(doc,'历史报告中的当前版本联调证据')
    paragraph(doc,'下面是 1.3.0 连续性报告第 6 页的原页截图，列出运行状态和已覆盖验收指标。我们把任务结束状态与指标通过情况同时保留，避免只呈现通过项。[9,12]',10)
    figure(doc,REPORTS/'.qa_hess13_continuity_final/page-6.png','既有 1.3.0 验证报告第 6 页截图  运行 C',width=4.95)
    paragraph(doc,'运行 C 记录 2580 次连续控制写入、2579 个控制样本，状态绑定完整率 100%，控制权已释放。端点暂停状态未能读回，最终状态为带偏差完成；因此该次联调不能写成完整 G12 通过。',10)

    newpage(doc,'运行条件与评价口径')
    paragraph(doc,'运行 B 和 C 均属于 X-Plane 11 中的 C172 受控仿真，但阶段覆盖不同。B 到达 COMPLETE，C 在巡航结束后进入 RETURN 即结束。B 的全流程均值含下降、进近和着陆，C 不含这些阶段。全局 RMS、限幅占比及最大值均可能受任务组成影响。')
    table(doc,['项目','运行 A  9月14日','运行 B  9月15日','运行 C  9月27日'],[
        ['控制样本','2316','11619','2579'],
        ['时长 s','293.54','1300.22','291.83'],
        ['状态绑定','0%','100%','100%'],
        ['流程覆盖','至巡航 RETURN入口','全流程至COMPLETE','至巡航 RETURN入口'],
        ['控制质量','状态数据不足','9通过 2未通过','8通过 3未评估'],
        ['整体指标结论','INSUFFICIENT\nSTATE_DATA','PARTIAL_OR_FAILED','PARTIAL_OR_FAILED'],
        ['虚拟力限值','±1.5 N','±3 N','±3 N'],
        ['用途','早期贴限诊断','全流程与问题定位','连续性阶段联调'],
    ],[1.25,1.75,1.8,1.75],8.5)
    heading(doc,'指标计算方式',2)
    eq(doc,['RMSE = √[ Σ(eᵢ²) / N ]     psat = Nsat / N'],15)
    paragraph(doc,'俯仰 RMSE 按阶段比较，单位为 deg；越小表示该统计窗口的俯仰误差平方均值越小，但不直接表示操纵更像人。限幅占比是命中样本数占比，并非按时间加权的占比。采样间隔变化时，两者可能存在差异，因此同时报告最长连续限幅时长。')
    paragraph(doc,'本报告使用原始 JSON 的未舍入值绘图和计算相对变化，表格通常保留三位小数。共同阶段限定为起飞滑跑、抬轮、初始爬升、爬升、改平和巡航。它提高了比较口径的一致性，但未控制所有初始条件与版本差异，因此不提供统计显著性或单因素因果结论。')
    paragraph(doc,'运行 A 的状态绑定为 0%，只使用可追溯的俯仰与限幅信息，不补算缺失的空速、高度、航迹状态。其旧字段名“raw force”与限幅后值一致，不能据此判断真实未限幅需求。')

    newpage(doc,'共同阶段的俯仰跟踪指标比较')
    figure(doc,ASSETS/'rmse_comparison.png','三次运行共同阶段的俯仰 RMSE  读取原始指标记录')
    rs=[]
    for p,cn in zip(PHASES,PHASE_CN):
        vals=[m['phase_metrics'][p]['tracking']['pitch_error_deg']['rmse'] for m in METRICS]
        rs.append([cn,*[f'{v:.3f}' for v in vals],f'{(vals[2]/vals[1]-1)*100:+.1f}%'])
    table(doc,['阶段','运行 A','运行 B','运行 C','C 相对 B'],rs,[1.35,1.15,1.15,1.15,1.75])
    paragraph(doc,'从 B 到 C，爬升 RMSE 由约 0.295 deg 变为 0.294 deg，变化较小；抬轮由 3.232 deg 增至 3.504 deg，改平由 1.752 deg 增至 1.885 deg，巡航由 0.189 deg 增至 0.198 deg。共同阶段并未显示一致的精度改善，因此不能据 1.3.0 已增加连续性约束，就推断跟踪性能同步提升。')
    paragraph(doc,'平滑处理可能降低高频指令变化，同时增加过渡阶段的跟踪滞后；这是合理的待检验解释，而非已经完成的因果识别。后续应同时记录目标变化率、误差峰值、恢复时间和操纵频谱，在相同场景下分别启用共享参考与加速度限制，确定其收益和代价。')
    paragraph(doc,'A 到 B 的多个阶段 RMSE 降低可作为后续实验线索。由于两次运行还存在配置、日志和覆盖差异，本报告不将下降百分比解释为单独提高虚拟力限值的效果。')

    newpage(doc,'输出连续性的独立时间差复算')
    paragraph(doc,'我们从 B 和 C 的 CSV 提取相同六个阶段，按相邻模拟器时间差重新计算俯仰指令变化率，再对变化率作后向差分。图中没有把内部元数据的固定步长结果直接当作实际时间结果。')
    eq(doc,['Δtᵢ = tᵢ − tᵢ₋₁     vᵢ = ',frac('uᵢ − uᵢ₋₁','Δtᵢ'),'     aᵢ = ',frac('vᵢ − vᵢ₋₁','Δtᵢ')],16)
    figure(doc,ASSETS/'actual_time_continuity.png','共同阶段按记录时间差复算的变化率与加速度')
    vals=[d[RUN_IDS[i]] for i in (1,2)]
    table(doc,['复算指标','运行 B','运行 C'],[
        ['最大绝对变化率 ratio/s',*[f'{x["vmax"]:.4f}' for x in vals]],
        ['最大绝对加速度 ratio/s²',*[f'{x["amax"]:.4f}' for x in vals]],
        ['采样间隔中位数 s',*[f'{x["dt_median"]:.4f}' for x in vals]],
        ['采样间隔范围 s',*[f'{x["dt_min"]:.4f} 至 {x["dt_max"]:.4f}' for x in vals]],
    ],[3.05,1.75,1.75])
    paragraph(doc,'上述加速度是离散估计，采用本周期 Δt 作为分母；改用相邻区间中点时间会得到不同数值。峰值还对采样抖动敏感。因此，我们明确计算定义，并将它用于发现内部时基与遥测时基的差异，而不作为真实驾驶盘加速度。C 的内部加速度上限为 1.0 ratio/s²，遥测复算仍可能超过该值，说明时间一致性尚需闭合验证。',10)

    newpage(doc,'当前版本的运行时序')
    figure(doc,ASSETS/'run13_timeseries.png','运行 C 俯仰跟踪 虚拟力及内部连续性状态  全部样本绘制')
    paragraph(doc,'在抬轮、改平等目标变化阶段，虚拟力和最终指令变化较集中；爬升与巡航的俯仰波动相对较小。两类现象应分别评价：过渡阶段关注超调、恢复时间和限幅，稳态阶段关注误差分布、频谱及余差。该图使用不同纵轴分别表示角度、虚拟力、变化率与加速度，避免将不同量纲放入同一数值刻度。',10)
    paragraph(doc,'C 中最终速率限幅命中约 4.575%，加速度限幅命中约 5.545%，表明整形环节在运行中实际介入。命中比例本身不表示性能提高；若限制长期介入，可能增加滞后，因此还需结合跟踪误差和阶段任务判断。',10)

    newpage(doc,'虚拟力饱和与诊断能力的变化')
    figure(doc,ASSETS/'saturation_comparison.png','虚拟力限幅指标比较  对数纵轴用于显示数量级差异')
    table(doc,['指标','运行 A','运行 B','运行 C'],[
        ['限幅占比 %',*[f'{m["hess"]["force_limit_hit_fraction"]*100:.3f}' for m in METRICS]],
        ['最长连续限幅 s',*[f'{m["hess"]["maximum_continuous_force_limit_s"]:.3f}' for m in METRICS]],
        ['限幅后虚拟力 RMS N',*[f'{m["hess"]["limited_force_rms_n"]:.3f}' for m in METRICS]],
        ['未限幅力峰值 N','旧日志不可独立确认',f'{METRICS[1]["hess"]["raw_force_max_abs_n"]:.3f}',f'{METRICS[2]["hess"]["raw_force_max_abs_n"]:.3f}'],
        ['工程健康状态','需重新标定','通过','通过'],
    ],[2.2,1.45,1.45,1.45],8.8)
    paragraph(doc,'B 和 C 的虚拟力没有出现 A 中的长时间贴限。但 B 的全局限幅占比 0.086% 小于 C 的 0.155%，并不意味着 C 更差：B 有较长的下降和进近过程，其统计分母和误差分布与 C 不同。更有针对性的比较应固定阶段、任务激励和统计窗口。')
    paragraph(doc,'诊断能力的进展可以明确表述为：较新的日志同时提供未限幅需求、已限幅输出、残差权限及最终限制器状态，使我们能够追踪截断发生在哪一层。旧日志中即使字段写作“raw”，其数值也可能已经受到限制，不能与新字段直接视为同一测量量。')
    paragraph(doc,'“限幅健康通过”只表示满足项目定义的 10% 和 1 s 工程门槛。它不是操纵品质等级、驾驶员能力等级或真实手力合理性的评价；这些结论需要另外的物理与人因数据。')

    newpage(doc,'全流程报告中仍未通过的控制指标')
    paragraph(doc,'运行 B 已完成全流程，但进近横向偏差与空速误差未达到项目门槛。下面保留既有报告第 7 页截图，以便同时看到通过和未通过的记录。[8,11]',10)
    figure(doc,ROOT/'test-results/runs'/RUN_IDS[1]/'reports/.force3_report_qa3/final-page-7.png','既有全流程报告第 7 页截图  进近两项指标未通过',width=5.05)
    paragraph(doc,'最大跑道横向偏差 206.038 m 超过 90 m 门槛，最大空速误差 13.428 kt 超过 10 kt 门槛。Hess 当前只进入俯仰通道，横向航迹还涉及航向引导与滚转控制；因此不能把这两项结果全部归于 Hess，也不能用俯仰指标通过替代进近任务质量。',10)

    newpage(doc,'已有连续性报告对结论边界的记录')
    paragraph(doc,'既有 1.3.0 报告第 8 页已记录按时间差估算的加速度、跟踪误差和当前限制。截图用于展示前期工作如何形成下一阶段问题，原页中的跨运行峰值下降仅作为描述性比较。[12]',10)
    figure(doc,REPORTS/'.qa_hess13_continuity_final/page-8.png','既有 1.3.0 验证报告第 8 页截图  连续性与精度分别评价',width=4.95)
    paragraph(doc,'我们在本报告中进一步统一共同阶段并公开差分定义。历史报告中的约 79% 峰值下降不构成单因素因果证据；更合适的研究结论是，加入输出加速度约束后观察到峰值变化，同时仍存在实际时间复算超限和部分阶段 RMSE 增加。',10)

    newpage(doc,'六 当前成果完成到哪一步')
    paragraph(doc,'按“数学实现—系统集成—受控仿真—物理辨识—人在环验证”分层判断，当前已完成前两层的主要实现，取得第三层的部分证据；后两层尚未形成完整数据链。我们可把现阶段称为已实现并具有阶段仿真证据的俯仰操纵研究模型。')
    table(doc,['研究事项','当前成果','尚需完成的证据'],[
        ['Hess 计算核心','误差趋势 延迟 本体反馈 内部模型 神经肌肉 余差可运行','对照连续系统与辨识数据验证'],
        ['认知与连续控制接入','语义目标 身份 时间 阶段检查与安全执行链','更多任务与异常场景回归'],
        ['连续性处理','共享参考 速率与加速度限制 日志字段','按实际时间检查边界和首帧'],
        ['软件回归','本次报告工作前已复核 194 项测试通过','测试不等同人因有效性'],
        ['离线门禁','9月27日 G0–G8 通过 覆盖率91.74% 零模拟器写入','结论为受控地面写入准备完成'],
        ['全流程仿真','1.2.0 完成流程 两项质量未通过','当前版本完整流程和分阶段门禁'],
        ['当前版本联调','1.3.0 八项已覆盖指标通过','暂停读回问题及三项未评估进近指标'],
        ['物理与人因','力感模型方案 技能参数方向','机械标定 驾驶员样本 留出验证'],
    ],[1.25,2.7,2.6],8.7)
    heading(doc,'当前工作的可归属成果',2)
    paragraph(doc,'可以归于本项目的工作包括：把结构驾驶员核心接入认知与任务链；建立以 RUN_ID、配置和逐样本状态绑定的证据记录；从感知与离散连续性出发修订接口和计算；通过分阶段 X-Plane 运行暴露并定位问题。其研究意义在于提供可以检验模型假设的实现与数据，而不是已经得到经过驾驶员验证的通用操纵模型。')
    paragraph(doc,'尚不能确认 Hess 相对 PID 基线的独立增量收益。目前公开结果主要来自组合控制，缺少同条件的 PID 单独、组合和 Hess 直接控制对照。还不能确认技能端点对应真实专家与新手，也不能用较低虚拟力 RMS 直接推断较低工作负荷。')

    newpage(doc,'需要补充的操纵装置物理模型')
    paragraph(doc,'当前虚拟力通过增益、符号与偏置映射为归一化俯仰比例。它没有独立表示驾驶盘位移、速度、机械阻尼、摩擦、配平中立位和气动反力，因此相同虚拟力在不同空速下的真实操纵作用尚未建立。我们的力到位移报告已提出操纵装置模型，下一步应把它实现为可单独标定的模块。[10]')
    eq(doc,['mₓẍ + cₓẋ + k(q̄)(x − xtrim) + Ffriction + Fstop = FHess'],17)
    eq(doc,['q̄ = ',frac('1','2'),'ρV²     δe = Kxδx + b + Δbacklash'],18)
    paragraph(doc,'x 表示驾驶盘位移；mₓ、cₓ 分别表示等效惯性与阻尼；刚度 k 可随动压和构型调度；摩擦与止挡描述非线性阻力；Kxδ 表示机械传动关系。动压 q̄ 随空气密度和速度平方变化，为气动力相关项提供基本尺度。但具体刚度函数、机械行程和配平中立位不能仅由该公式确定，仍需数据辨识。')
    figure(doc,REPORTS/'.hess_inceptor_assets/inceptor_architecture.png','既有力感技术报告的物理接口方案  尚待标定与接入',width=6.4)
    paragraph(doc,'标定顺序宜先固定机械几何，再测量静态力位移、慢扫回差与摩擦，再进行动态激励辨识惯性和阻尼，最后在不同空速、配平及构型下检查调度。若同时自由调整 Hess 增益和力到位移增益，两者可能相互补偿，使不同参数组合产生近似输出，降低参数可辨识性。')
    paragraph(doc,'对于无真实力反馈的桌面模拟器，相关结论应限制为接口等效模型；若使用力反馈设备，则需要设备力、位移和时间同步采样，并将实际测得的反馈接入驾驶员局部回路。')

    newpage(doc,'后续试验如何检验我们的修改')
    heading(doc,'先闭合时间和任务结束状态',2)
    paragraph(doc,'优先记录控制器步长、模拟器时间、写入时间与读回时间，使用同一定义检查变化率和加速度；对首帧初始化、目标反向、阶段切换、幅值边界与暂停恢复单独构造试验。端点暂停回读失败应通过独立读回、超时处置和明确的结束状态验证，随后再形成当前版本的完整阶段证据。')
    heading(doc,'再进行同条件闭环对照',2)
    table(doc,['试验组','保持一致的条件','主要回答的问题'],[
        ['PID 基线','飞机构型 质量重心 初始状态 天气 任务 采样 日志','不使用 Hess 时的任务质量'],
        ['PID 加 Hess 残差','与基线相同种子和外部扰动','Hess 对精度与操纵动态的增量'],
        ['逐项消融','固定其余配置 逐项切换死区 共享参考 加速度约束','每项修改的作用及代价'],
        ['Hess 直接控制','先完成映射与低权限验证 再按既有受控流程执行','核心能否独立维持指定单轴任务'],
    ],[1.35,2.8,2.4],8.8)
    paragraph(doc,'每组建议先安排至少 3 次重复作为试运行，检查方差与失败模式；正式样本量应结合效应量和变异确定，不能以 3 次重复自动满足统计充分性。报告应同时列出均值、标准差、最差值和失败记录，并使用配对种子或相同扰动减少场景差异。')
    heading(doc,'最后验证驾驶员模型有效性',2)
    paragraph(doc,'在机械与飞机响应基本固定后，使用斜坡、多正弦或其他持续激励辨识驾驶员延迟、增益、趋势权重及余差谱。[4] 训练与验证应分离，至少保留不同任务、不同空速或未参与拟合的驾驶员。除轨迹误差，还应比较手力或位移分布、控制频谱、相位与交越特性，检验模型是否以合理方式完成任务。')
    paragraph(doc,'对于技能分级，应先观察参数是否随经验呈稳定差异，再决定是否保留专家与新手端点。当前端点只是参数化假设；模型能够运行并不构成分级正确性的证据。滚转、偏航与油门的 Hess 扩展应放在俯仰单轴辨识之后，并考虑多轴注意分配与操纵耦合。')

    newpage(doc,'七 研究进展结论')
    paragraph(doc,'我们参考 Hess 的结构驾驶员模型建立了俯仰操纵核心，并结合认知任务建模、现有基线控制和 X-Plane 接口形成可运行系统。文献提供结构思想，复用实现提供算法起点；我们完成的工作主要体现在模型接入、时序与连续性修订、限幅诊断以及运行证据组织。')
    paragraph(doc,'对修改依据可以作如下归纳。连续死区依据有限感知与边界连续性；低通微分依据差分对高频噪声的放大；共享参考依据两个并行控制分支的输入一致性；最终速率与加速度约束依据相邻离散指令的变化关系。残差权限用于限制试验通道的作用范围。上述结构有明确的机制说明，但具体阈值仍需辨识或试验选择。')
    paragraph(doc,'3 N 虚拟力限值是诊断和输出尺度一致性方面的实验设置。其与映射增益和残差上限之间的计算关系可以核对，但没有形成真实 C172 操纵力学推导。当前报告因此不将其表述为物理参数修正，也不把跨运行限幅下降全部解释为这一数值变化的结果。')
    paragraph(doc,'现有成果已达到可回归的软件实现、认知到操纵集成和部分受控仿真验证。1.2.0 完成任务流程但存在两项进近质量失败；1.3.0 取得起飞至巡航的八项通过结果，但结束状态带偏差且进近未评估。指标比较显示输出连续性有进一步分析价值，而跟踪精度没有一致改善。')
    paragraph(doc,'后续研究应以可验证的物理接口和同条件对照为主线，先处理实际时间约束与结束读回，再完成操纵装置标定和当前版本全流程试验，之后辨识驾驶员参数并开展人在环留出验证。这样可以逐步回答两个尚未解决的问题：Hess 相对现有基线增加了哪些可重复的作用，以及其操纵过程是否能够解释真实驾驶员数据。')
    heading(doc,'可用于汇报的表述',2)
    paragraph(doc,'本阶段已完成 Hess 俯仰结构核心与数字人认知任务链的集成，并依据感知阈值、离散信号处理和输出连续性要求完成多轮修订。当前系统能够生成可追溯的仿真运行证据，已完成旧版本全流程运行与当前版本起飞至巡航联调。已有结果支持软件实现和部分阶段约束有效，但尚不足以确认真实操纵力标定、驾驶员有效性或对基线控制器的独立性能增益。')

    newpage(doc,'附录一 当前参数与依据状态')
    table(doc,['参数','当前值','机制依据','数值依据与待验证事项'],[
        ['中枢延迟 τ₀','0.18 s','信息处理延迟','工程初值；固定步长量化后可能不同'],
        ['趋势延迟 τ₁','0.10 s','趋势通道时延','工程初值；待辨识'],
        ['误差与趋势增益','1.0 与 0.35','偏差与趋势响应','待闭环与人在环辨识'],
        ['连续误差死区','0.10 deg','有限感知 边界连续','未测定人类感知阈值'],
        ['连续趋势死区','0.20 deg/s','有限趋势分辨能力','工程初值'],
        ['微分截止频率','1.5 Hz','噪声与相位折中','需结合跟踪频谱'],
        ['策略阈值与 β','0.40 与 8.0','连续权重切换','复用实现与工程配置'],
        ['本体反馈 K₁ T₁','0.12 与 0.10 s','局部动态反馈','待设备与驾驶员数据辨识'],
        ['内部模型','K₂ 0.20  T₂ 0.35 s','预期被控对象动态','命名 true 不代表已测真值'],
        ['神经肌肉 ωₙ ζ','10 rad/s  0.707','二阶有限带宽','通用初始化'],
        ['余差 RMS 带宽','0.012 N  1.5 Hz','有色随机成分','虚拟力尺度 未经人因辨识'],
        ['虚拟力限值','±3 N','饱和诊断边界','非真实手力限值'],
        ['共享参考 τ','0.35 s','一阶动态','工程折中 需消融验证'],
        ['阶段权限','0 至 15%','限制残差影响','非贡献率或稳定性证明'],
        ['最终速率 加速度','0.35 ratio/s\n1.0 ratio/s²','离散输出连续性','仿真比例量 非机械参数'],
        ['映射增益 符号','默认未填','量纲与方向匹配','实验需显式设置并记录'],
    ],[1.55,1.35,1.5,2.15],8.4)
    paragraph(doc,'参数来源以当前 manifest 与代码为准。[6] 名称中包含 true 的内部模型基准参数没有附随独立机型辨识结果，因而在研究表述中应称为配置基准值。技能端点中的延迟倍数、内部模型偏差与余差大小同样属于待检验假设。',10)

    newpage(doc,'附录二 参考文献与内部证据索引')
    refs=[
        '[1] Hess R A. A Structural Model of the Adaptive Human Pilot. AIAA Paper 79-1784, 1979. NASA NTRS: https://ntrs.nasa.gov/citations/19790061398',
        '[2] Hess R A. Unified Theory for Aircraft Handling Qualities and Adverse Aircraft-Pilot Coupling. NASA/CR-1997-207115, 1997. https://ntrs.nasa.gov/citations/19980017530',
        '[3] McRuer D T, Krendel E S. Dynamic Response of Human Operators. WADC TR 56-524, 1957. https://digital.library.unt.edu/ark:/67531/metadc1534672/',
        '[4] Pool D M, Zaal P M T, van Paassen M M, Mulder M. Identification of Multimodal Pilot Models Using Ramp Target and Multisine Disturbance Signals. Journal of Guidance, Control, and Dynamics, 2011. https://doi.org/10.2514/1.50612',
        '[5] Xu R, Cao S, Kearns S K, Niechwiej-Szwedo E, Irving E. Computational Cognitive Modeling of Pilot Performance in Pre-flight and Take-off Procedures. 2024. https://doi.org/10.58940/2329-258X.2026',
        '[6] 项目代码与配置。src/digital_pilot/control/ 下的 hess_core.py、hess.py、hess_config.py、mission.py；configs/control_models/hess/manifest.yaml；docs/architecture/hess_control_integration.md。复用实现来源及 MIT 许可见 docs/licenses/digital-pilot-platform-MIT.txt。',
        '[7] 运行 A。HESS-TAKEOFF-20260914-LIVE-03。test-results/runs/ 对应目录 reports/control_metrics.json、control_metrics.md。',
        '[8] 运行 B。HESS-FORCE3-FULL-20260915-LIVE-01。对应 reports/control_metrics.json、control_timeseries.csv、final_report.json。',
        '[9] 运行 C。HESS13-CONT-20260927-G12-01。对应 reports/control_metrics.json、control_timeseries.csv、final_report.json、full_mission_scene_setup.json。',
        '[10] 项目既有报告。docs/reports/HESS模型结构化介绍.docx；HESS_C172_操纵力到驾驶盘位移模型技术报告.docx；数字飞行员HESS模型发展路径与扩展研究调研报告.docx。',
        '[11] 项目既有报告。运行 B 的 reports/HESS_操纵力限幅3N_全流程运行数据报告.docx。截图取自该目录 .force3_report_qa3/report-final.pdf 对应第 4 与第 7 页。',
        '[12] 项目既有报告。docs/reports/HESS_1.3.0_操纵连续性代码修改与X-Plane验证报告.docx。截图取自 .qa_hess13_continuity_final 内同名 PDF 对应第 6 与第 8 页。',
        '[13] 工程门禁。test-results/runs/20260927-042547/reports/final_report.json。G0 至 G8、覆盖率与 zero_write 记录。',
    ]
    for s in refs:paragraph(doc,s,9.1)
    paragraph(doc,'路径以 digital-pilot 项目目录为相对根。图表使用上述原始记录或既有报告原页；概念图与数学示例已在图注中说明。报告中的运行日期与运行编号保持一致。',9)
    doc.save(OUTPUT)
    print(f'OUTPUT={OUTPUT}\nFIGURES={FIG}\nPARAGRAPHS={len(doc.paragraphs)}')


if __name__=='__main__':
    build()
