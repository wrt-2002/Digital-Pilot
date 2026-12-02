from __future__ import annotations

import json
import math
import re
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib import font_manager
from docx import Document
from docx.shared import Inches, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image
import build_hess_comprehensive_report as old

ROOT = old.ROOT
ASSETS = old.REPORTS / '.hess_section23_20261018'
OUTPUT = old.REPORTS / '2.3_基于Hess模型的数字人操纵建模_研究进展调研报告_20261018.docx'
P = old.paragraph
T = old.table
F = old.figure
H = old.heading
M = old.METRICS


def sub(base, index):
    node=OxmlElement('m:sSub')
    for tag,value in [('e',base),('sub',index)]:
        child=OxmlElement('m:'+tag);child.append(old.mr(value));node.append(child)
    return node


def matrix(rows):
    delim=OxmlElement('m:d');pr=OxmlElement('m:dPr')
    for tag,char in [('begChr','['),('endChr',']')]:
        item=OxmlElement('m:'+tag);item.set(qn('m:val'),char);pr.append(item)
    delim.append(pr);body=OxmlElement('m:e');mat=OxmlElement('m:m')
    for row in rows:
        r=OxmlElement('m:mr')
        for value in row:
            cell=OxmlElement('m:e');cell.append(old.mr(value));r.append(cell)
        mat.append(r)
    body.append(mat);delim.append(body);return delim


def E(doc,parts):
    old.eq(doc,parts)
    mapping={
        'Twait':('T','wait'),'Ttarget':('T','target'),'Tprocessing':('T','processing'),
        'nτ':('n','τ'),'τeffective':('τ','effective'),'Yτ':('Y','τ'),'Yf':('Y','f'),'Ym':('Y','m'),
        'τr':('τ','r'),'rf':('r','f'),'Fp':('F','p'),'xref':('x','ref'),'GF':('G','F'),
        'ureq':('u','req'),'sgnmap':('s','map'),'Feffective':('F','effective'),'umap':('u','map'),
        'Fmatch':('F','match'),'Fmax':('F','max'),'ubaseline':('u','baseline'),
        'amax':('a','max'),'Tramp':('T','ramp'),'vreq,ₖ':('v','req,k'),'uamp,ₖ':('u','amp,k'),
        'vr,ₖ':('v','r,k'),'vmax':('v','max'),'umin':('u','min'),'umax':('u','max'),
        'ΔFclip':('ΔF','clip'),'Fraw':('F','raw'),'Flimited':('F','limited'),'psat':('p','sat'),
        'Nhit':('N','hit'),'Nvalid':('N','valid'),'keff':('k','eff'),'kq':('k','q'),
        'xtrim':('x','trim'),'Ffric':('F','fric'),'δe':('δ','e'),'we':('w','e'),
        'wu':('w','u'),'wf':('w','f'),'RMSEe':('RMSE','e'),'RMSEu':('RMSE','u'),
        'Jfrequency':('J','frequency'),'hσ':('h','σ'),'Kė':('K','ė'),'eN':('e','N'),
    }
    pattern=re.compile('|'.join(re.escape(k) for k in sorted(mapping,key=len,reverse=True)))
    for run in list(doc.paragraphs[-1]._p.iter(qn('m:r'))):
        tx=run.find(qn('m:t'))
        if tx is None or not tx.text:continue
        text=tx.text;matches=list(pattern.finditer(text))
        if not matches:continue
        parent=run.getparent();idx=parent.index(run);pos=0;replacement=[]
        for match in matches:
            if match.start()>pos:replacement.append(old.mr(text[pos:match.start()]))
            replacement.append(sub(*mapping[match.group()]));pos=match.end()
        if pos<len(text):replacement.append(old.mr(text[pos:]))
        parent.remove(run)
        for offset,node in enumerate(replacement):parent.insert(idx+offset,node)


def page(doc, title, major=False):
    doc.add_page_break()
    H(doc, title, 1 if major else 2)


def evidence(doc, mechanism, validation, limit):
    P(doc, '机制与数值依据  ' + mechanism)
    P(doc, '已核验内容  ' + validation)
    P(doc, '解释边界  ' + limit)


def save(name):
    plt.savefig(ASSETS / name, dpi=230, bbox_inches='tight', facecolor='white')
    plt.close()


def plots():
    ASSETS.mkdir(parents=True, exist_ok=True)
    font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
    plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'font.size':10,'axes.spines.top':False,'axes.spines.right':False})
    f, axs = plt.subplots(1, 2, figsize=(11, 3.6))
    x = np.linspace(-4,4,401)
    for lim, color in [(1.5, '#8B98A8'),(3,'#2D6899')]:
        u=np.clip(.1*np.clip(x,-lim,lim),-.3,.3)
        axs[0].plot(x,u,label=f'虚拟力限值 ±{lim:g} N',c=color)
        axs[1].plot(x,.15*u,label=f'虚拟力限值 ±{lim:g} N',c=color)
    axs[0].set(ylabel='映射输出 / ratio',xlabel='限幅前虚拟力 / N')
    axs[1].set(ylabel='残差输出 / ratio',xlabel='限幅前虚拟力 / N')
    for y in [-.05,.05]:axs[1].axhline(y,ls='--',c='#B46441',lw=1)
    for ax in axs:ax.grid(alpha=.2);ax.legend(fontsize=8)
    f.suptitle('固定增益和零偏置下的静态计算  不含限速与飞机反馈',fontsize=11)
    plt.tight_layout();save('force_range.png')
    f,axs=plt.subplots(1,2,figsize=(11,3.5))
    x=np.linspace(0,1.1,300)
    axs[0].plot(x,1/(1+np.exp(-8*(x-.4))),c='#2D6899')
    axs[0].axvline(.4,ls='--',c='#999999');axs[0].set(xlabel='感知误差率绝对值 / deg/s',ylabel='趋势权重 σ',title='当前策略函数的解析曲线')
    freq=np.linspace(.01,5,400);dt=.1;a=1-np.exp(-2*np.pi*1.5*dt)
    z=np.exp(-2j*np.pi*freq*dt);response=a/(1-(1-a)*z)
    axs[1].plot(freq,abs(response),c='#2D6899',label='离散平滑器')
    axs[1].plot(freq,1/np.sqrt(1+(freq/1.5)**2),'--',c='#B46441',label='连续一阶原型')
    axs[1].set(xlabel='频率 / Hz',ylabel='相对未平滑微分的幅值',title='0.1 s 采样下的微分平滑')
    axs[1].legend(fontsize=8)
    for ax in axs:ax.grid(alpha=.2)
    plt.tight_layout();save('strategy_filter.png')
    f,axs=plt.subplots(1,2,figsize=(11,3.6));t=np.arange(0,2.01,.1)
    a=np.minimum(.075*t,.15)
    axs[0].plot(t,a*100,c='#2D6899');axs[0].set(xlabel='时间 / s',ylabel='权限 / %',title='从零接入至 15% 的数学示例')
    u=0.;v=0.;us=[u];vs=[v]
    for _ in t[1:]:
        vr=np.clip((.3-u)/.1,-.35,.35);v=np.clip(vr,v-.1,v+.1);u+=v*.1;us.append(u);vs.append(v)
    axs[1].plot(t,us,c='#2D6899',label='有限加速度输出')
    axs[1].plot(t,np.minimum(.35*t,.3),'--',c='#B46441',label='仅速率约束输出')
    axs[1].set(xlabel='时间 / s',ylabel='操纵量 / ratio',title='同一阶跃请求的离散约束示例')
    axs[1].legend(fontsize=8)
    for ax in axs:ax.grid(alpha=.2)
    plt.tight_layout();save('authority_shaping.png')
    labels=['9月14日诊断运行','9月27日全流程运行','10月12日阶段运行']
    f,ax=plt.subplots(figsize=(11,4));x=np.arange(6);w=.23
    for i,m in enumerate(M):
        vals=[m['phase_metrics'][p]['tracking']['pitch_error_deg']['rmse'] for p in old.PHASES]
        bars=ax.bar(x+(i-1)*w,vals,w,color=old.COLORS[i],label=labels[i]);ax.bar_label(bars,fmt='%.2f',fontsize=8,padding=3)
    ax.set_xticks(x,old.PHASE_CN);ax.set(ylabel='俯仰 RMSE / deg',ylim=(0,4.8));ax.legend(ncol=3,fontsize=8);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    save('rmse.png')
    f,axs=plt.subplots(1,2,figsize=(11,3.4))
    for ax,key,mul,label in [(axs[0],'force_limit_hit_fraction',100,'限幅样本比例 / %'),(axs[1],'maximum_continuous_force_limit_s',1,'最长连续限幅 / s')]:
        vals=[m['hess'][key]*mul for m in M];bars=ax.bar(['9月14日','9月27日','10月12日'],vals,color=old.COLORS)
        ax.set_yscale('log');ax.set_ylim(.03,1000);ax.set_ylabel(label);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
        ax.bar_label(bars,labels=[f'{v:.3f}' for v in vals],padding=4,fontsize=9)
    f.suptitle('历史运行描述性比较  纵轴为对数刻度  不构成单因素对照',fontsize=10)
    plt.tight_layout();save('saturation.png')
    d={};f,axs=plt.subplots(2,1,figsize=(11,4.7),sharex=True)
    for i in [1,2]:
        rows=[r for r in old.read_rows(i) if r['phase'] in old.PHASES]
        v=old.derived(rows);d[old.RUN_IDS[i]]={k:value for k,value in v.items() if not isinstance(value,np.ndarray)}
        t=v['time']-v['time'][0]
        axs[0].plot(t[1:],v['v'],lw=.7,label=labels[i],c=old.COLORS[i]);axs[1].plot(t[2:],v['a'],lw=.7,label=labels[i],c=old.COLORS[i])
    axs[0].set_ylabel('变化率 / ratio/s');axs[1].set_ylabel('二次差分 / ratio/s²');axs[1].set_xlabel('共同阶段相对模拟器时间 / s')
    for ax in axs:ax.grid(alpha=.2);ax.legend(fontsize=8)
    plt.tight_layout();save('derivatives.png')
    (ASSETS/'recalculated_metrics.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
    return d


def cropped_screenshot(doc,path,caption,top=.065,bottom=.085,width=6.3):
    # Native Word picture crop; source screenshot pixels are kept unchanged.
    im=Image.open(path);w,h=im.size
    F(doc,path,caption,width)
    shape=doc.inline_shapes[-1]
    rect=OxmlElement('a:srcRect');rect.set('t',str(round(top*100000)));rect.set('b',str(round(bottom*100000)))
    fill=shape._inline.graphic.graphicData.pic.blipFill
    fill.insert(1,rect)
    shape.height=Inches(width*h*(1-top-bottom)/w)


def build():
    derived=plots();doc=Document();old.setup(doc)
    doc.core_properties.title='2.3 基于Hess模型的数字人操纵建模'
    doc.core_properties.subject='研究进展  改善机制  参数依据  仿真证据与待验证事项'
    doc.styles['Normal'].font.size=Pt(11)
    title=doc.add_paragraph(style='Title');title.add_run('2.3 基于Hess模型的数字人操纵建模')
    P(doc,'研究进展调研报告    2026 年 10 月 18 日',11)
    P(doc,'目前，我们已将 Hess 结构驾驶员模型接入数字人俯仰操纵通道，形成从认知目标、误差处理、虚拟力生成到模拟器输出和审计记录的计算链。相对于原有直接接入方式，当前工作主要改善了感知信号处理、参考目标一致性、控制范围匹配、输出连续性以及结果可追溯性。现有证据支持软件实现与部分仿真任务的可运行性，尚不足以确认真实驾驶员行为、驾驶盘力学参数或对基线控制器的独立性能增益。')
    P(doc,'仓库内最近一次受控运行完成起飞至巡航的阶段验证，8 项已评估指标通过，3 项进近指标未评估；任务因端点暂停回读异常带偏差结束。此前的全流程运行完成了任务，但进近横向偏差和空速误差未通过配置门槛。因此，当前研究进度应概括为单轴操纵模型及受约束接口已实现，阶段仿真证据已形成，物理标定和闭环对照验证尚待完成。')
    H(doc,'目录',2)
    for s in ['2.3.1 Hess模型的技术路线','2.3.2 我们的模型对于Hess的改善','2.3.3 已经实现的效果','2.3.4 后续要实现的效果']:P(doc,s,12)
    H(doc,'证据口径',2)
    P(doc,'本文将文献支持的建模机制、可复算的数学性质、代码与测试核验、仿真运行观察以及事后合理性解释分别表述。数值推导若以工程设定为前提，只能证明给定条件下的一致性，不能据此把该设定转述为人体或机型实测参数。全文中的虚拟力是算法中间量，ratio 是归一化控制接口量。仿真结果均来自 X-Plane，不表示真实航空器试验。',10.5)

    page(doc,'2.3.1 Hess模型的技术路线',True)
    P(doc,'Hess 模型把驾驶员作为人机闭环中的动态环节。驾驶员根据目标与状态的偏差及其变化趋势形成操纵需求，经过处理时延和神经肌肉动态产生动作，并利用本体感觉与内部被控对象表示修正响应。未被确定性结构解释的操纵成分，可用输出端余差描述。[1]')
    F(doc,old.ASSETS/'hess_concept.png','Hess 结构模型的概念闭环  根据文献思想绘制  非原论文框图')
    E(doc,['e(t) = r(t) − y(t)'])
    E(doc,['Yₙ(s) = ',old.frac('ωₙ²','s² + 2ζωₙs + ωₙ²'),'     Yτ(s) = exp(−τs)'])
    P(doc,'r 为目标俯仰角，y 为实际俯仰角；Yₙ 表示二阶神经肌肉响应，Yτ 表示处理时延。模型需要与操纵装置及飞机动力学共同分析。Hess 的相关操纵品质研究纳入力感动态，但其适用条件包含单轴任务及线性飞机模型等限制，不能直接替代本项目的跨阶段验证。[2]')
    P(doc,'我们的技术路线是保留该结构的可解释性，将其作为认知与任务层下方的连续俯仰操纵模块，再通过显式映射、阶段权限和末端约束接入模拟器。Logistic 混合、连续死区、权限调度等属于项目采用的实现或扩展，本文不把它们全部归为 Hess 原始理论，也不把软件约束本身称为新的生理规律。')

    page(doc,'2.3.2 我们的模型对于Hess的改善',True)
    P(doc,'本节的“改善”指面向数字人系统集成所增加或修订的处理机制，不预设其已提高人因真实性。比较对象是项目原有接入方式及其软件实现，而不是未经复现的完整 Hess 理论。研究沿用既有结构化模型报告、力位移技术报告和能力分级报告中的分层思路，并以当前代码和运行记录确定完成范围。[5–8]')
    F(doc,old.ASSETS/'project_chain.png','当前已实现的模型接入链  物理力感与几何传动模型尚未进入该链')
    T(doc,['环节','当前相对原有处理的改善','证据性质'],[
        ['时间与感知','计入处理开销  连续死区  滤波微分','实现核验与数学性质'],
        ['目标与控制组合','共享参考  有界残差  权限缓变','实现核验  增益效果待对照'],
        ['力与接口','显式增益和符号  匹配限幅范围','数学相容性  未完成物理标定'],
        ['输出与审计','统一变化率和加速度约束  保存截断前后值','离线测试与阶段仿真观察'],
    ],[1.1,3.65,1.8],9.5)
    P(doc,'参数依据按“机制是否有依据”和“具体数值是否经验证”两个问题审查。一个稳定的滤波器可以具有正确的数学实现，但其时间常数仍可能不适合某一驾驶员或任务；一个低限幅比例也不能单独证明虚拟力的物理尺度正确。')

    page(doc,'时间组织与处理时延')
    P(doc,'真实感知与动作存在处理时间，数字控制又存在采样、通信和计算开销。若在完成读写后固定等待一个完整周期，实际周期会等于设定周期加处理时长，从而改变离散增益、延迟和滤波效果。当前调度按周期总时长补偿已用时间；这属于时间实现修正，而非通过改变生理参数掩盖通信延迟。[5]')
    E(doc,['Twait = max(0, Ttarget − Tprocessing)'])
    P(doc,'名义连续控制周期为 0.10 s，认知更新周期默认 0.50 s，目标有效期默认 1.0 s。前者对应 10 Hz 计算，后两者用于目标保持与过期拒绝。有效期大于更新周期使目标可跨若干控制步保持；这些值是软件时序预算，不是实测视觉扫描频率或认知反应时间。')
    E(doc,['Yτ(s) = exp(−τs)     φ(ω) = −ωτ'])
    E(doc,['nτ = round(τ/Δt)     τeffective = nτΔt'])
    P(doc,'标称中枢延迟为 0.18 s，趋势延迟为 0.10 s。在 0.10 s 步长下分别实现为 0.20 s 和 0.10 s；一般舍入误差不超过半个步长。趋势延迟作用于误差率，混合后的输出再经过中枢延迟，不能把两个延迟当作同一环节重复说明。纯时延的相位关系支持保留延迟结构，但不能据此反推 0.18 s 就是真实驾驶员的反应时。')
    evidence(doc,'0.10 s 控制周期和 0.18 s、0.10 s 延迟均为现有配置；相位与采样量化关系可直接推导。','FIFO、状态保持、固定步长拒绝及周期补偿已有测试。','核心仍使用名义固定步长，末端整形使用调用步长，日志还包含模拟器时间。调度补偿不等于三种时间已完全一致；后续需统一时间基准并检验抖动。')

    page(doc,'连续感知死区与误差率滤波')
    P(doc,'有限的显示分辨率、感知阈值与状态噪声，为忽略小幅误差提供了建模动机。项目使用连续死区，而不是在阈值外直接恢复原始误差，以避免输入刚越过阈值时出现幅值跳变。阈值本身尚未用显示或驾驶员试验辨识。')
    E(doc,['Dₕ(e) = sign(e) max(|e| − h, 0)'])
    P(doc,'误差阈值 h=0.10 deg，趋势阈值为 0.20 deg/s。连续死区在边界两侧均趋于零，因而输出连续；但边界斜率仍不连续。代码先对误差施加死区，再求差分与滤波，随后延迟趋势并施加趋势死区，不能把它描述为直接对原始俯仰误差求导。')
    E(doc,['dₖ = (eₚ,ₖ − eₚ,ₖ₋₁)/Δt'])
    E(doc,['d̂ₖ = (1 − α)d̂ₖ₋₁ + αdₖ     α = 1 − exp(−2πf꜀Δt)'])
    P(doc,'未滤波差分对高频噪声敏感。若独立相邻测量噪声方差为 σ²，则差分噪声方差为 2σ²/Δt²；该关系说明减小步长并不自动改善微分噪声。滤波器极点 exp(−2πf꜀Δt) 位于 0 与 1 之间，提供衰减，同时引入额外滞后。f꜀=1.5 Hz、Δt=0.10 s 时，α≈0.6103，连续原型时间常数约 0.1061 s。离散频响不与连续原型在所有频率上相同。')
    F(doc,old.ASSETS/'mechanism.png','连续死区和一阶参考的数学示例  曲线不是驾驶员实测数据',6.2)
    P(doc,'已核验：代码实现和阈值内抑制测试。事后解释：阈值可减少小幅扰动传递，1.5 Hz 可作为噪声抑制与趋势保留的工程折中。待验证：真实感知阈值、噪声谱及对跟踪延迟的影响。',10.5)

    page(doc,'误差增益与趋势策略的连续混合')
    P(doc,'原有调试记录将降低误差及误差率增益、放宽策略切换区间作为减少持续限幅的措施。当前采用误差增益 Kₑ=1.0、趋势增益 Kė=0.35、策略阈值 hσ=0.40 deg/s、β=8.0，以及决策总增益 1.0。现有依据支持说明这些值的数学作用，尚不足以给出经对照识别的最优降幅。[5]')
    E(doc,['c = (1 − σ)Kₑeₚ + σKėėₚ'])
    E(doc,['σ(v) = ',old.frac('1','1 + exp[−β(v − hσ)]'),'     v = |ėₚ|'])
    E(doc,['dσ/dv = βσ(1 − σ) ≤ β/4'])
    P(doc,'Logistic 权重在 0 与 1 之间连续变化；β=8 时最大斜率为 2，10% 至 90% 的过渡宽度为 2 ln(9)/β≈0.5493 deg/s，中心为 0.40 deg/s。β 的量纲应与 v 的量纲互为倒数。v=0 时权重仍约 0.0392，并不是完全关闭趋势权重；但趋势输入为零时其控制贡献仍为零。')
    F(doc,ASSETS/'strategy_filter.png','策略混合与微分平滑的解析结果  用于解释配置作用',6.3)
    P(doc,'在固定权重和输入下，降低相应增益会线性减小该通道输出，并可能减少限幅；在闭环中，误差、权重和飞机响应会同时变化，不能据此保证振荡减少或跟踪精度提高。增益与映射共同决定输出尺度，宜分层辨识，避免将映射错误吸收到驾驶员增益中。连续混合属于项目采用的工程实现，不是人体策略切换规律的实测结论。')

    page(doc,'神经肌肉动态及因果局部反馈')
    P(doc,'我们保留二阶神经肌肉环节，并使用固定步长零阶保持离散化，而不是把执行环节替换为无动态比例项。该处理保留有限带宽和阻尼含义。它改善的是数值实现与可复现性，不构成神经肌肉模型参数已经标定的证据。')
    E(doc,['Yₙ(s) = ',old.frac('ωₙ²','s² + 2ζωₙs + ωₙ²')])
    E(doc,['A = ',matrix([['0','1'],['−ωₙ²','−2ζωₙ']]),'     B = ',matrix([['0'],['ωₙ²']])])
    E(doc,['Aᵈ = exp(AΔt)     Bᵈ = A⁻¹(Aᵈ − I)B'])
    P(doc,'ωₙ=10 rad/s、ζ=0.707 时，连续极点约为 −7.07±j7.07 s⁻¹；Δt=0.10 s 时离散极点模约为 exp(−0.707)=0.493。该孤立二阶环节稳定、静态增益为 1，理论单位阶跃超调约 4.3%。这些性质由给定参数推导，不证明包含延迟、飞机和限幅的整个闭环稳定。参数属于通用工程初值，尚未与真人施力响应拟合。')
    E(doc,['Yf(s) = K₁s/(s + 1/T₁)'])
    P(doc,'本体反馈取 K₁=0.12、T₁=0.10 s；代码以输入减去一阶低通状态实现高通形式，低频增益趋于零，高频连续原型增益趋于 K₁。反馈使用上一计算步的确定性输出和内部模型输出，避免同一步代数环；该显式因果处理也带来一个计算步的影响，需在频域验证中计入。')
    E(doc,['Ym(s) = K₂/(s + 1/T₂)ᵏ⁻¹'])
    P(doc,'当前 k=2，K₂=αₘ×0.20，T₂=0.35 s+ΔT₂；标称 αₘ=1、ΔT₂=0，因此内部模型的连续原型为 0.20/(s+1/0.35)，静态增益为 0.07，而不是 0.20。它是驾驶员侧预测模型，不能把变量名中的 true 当作已测得的 C172 动力学真值。局部信号相加的物理量归一化还需在装置建模时明确。')
    P(doc,'已核验：二阶环节稳定性与静态增益测试、内部模型独立计算、固定步长检查。待验证：各通道的量纲映射、参数辨识及整体闭环幅相特性。')

    page(doc,'随机余差与能力参数的解释边界')
    P(doc,'余差用于表示确定性模型未解释的操纵成分。当前以一阶有色随机过程代替每步无相关的扰动，固定随机种子用于复现实验，不用于表示某一种生理特征。')
    E(doc,['nₖ = pnₖ₋₁ + σₙ√(1 − p²)ξₖ     p = exp(−2πfₙΔt)'])
    E(doc,['Var(n) = p²Var(n) + σₙ²(1 − p²) = σₙ²'])
    P(doc,'上式的稳态方差结论要求 ξ 为独立零均值单位方差随机变量。当前 σₙ=0.012 N、fₙ=1.5 Hz、种子 42；在 Δt=0.10 s 时 p≈0.3897，创新项标准差约 0.01105 N。初始化为零意味着短时方差尚未达到稳态。幅值和谱形尚未用真人操纵余差估计，不能称为实测手抖强度。')
    P(doc,'既有能力分级报告提出按画像改变延迟、趋势响应、内部模型偏差与余差。当前解析器确已支持专业端点、标称组和新手端点；行为来自解析后的参数，不是仅由 skill_level 标签自动产生。[8] 下表为当前配置的解析结果，不是受试者统计量。')
    T(doc,['参数','专业端点','标称组','新手端点'],[
        ['中枢延迟 / s','0.144','0.180','0.216'],['趋势延迟 / s','0.080','0.100','0.120'],
        ['趋势增益','0.2975','0.3500','0.2450'],['策略阈值 / deg/s','0.30','0.40','0.54'],
        ['内部增益倍率 αₘ','0.98','1.00','0.78'],['时间常数偏差 / s','0.01','0.00','0.12'],
        ['余差 RMS / N','0.006','0.012','0.025'],
    ],[2.3,1.4,1.4,1.45],9.5)
    P(doc,'专业与新手延迟倍率分别为 0.8、1.2；趋势增益倍率为 0.85、0.70；阈值倍率为 0.75、1.35。其方向可作为行为假设，但数值尚未辨识。0.10 s 采样下，专业与新手趋势延迟均可能量化为一个样本。标称内部模型比专业端点更接近无偏基准，说明标签并不自动对应单调能力排序；连续分级及群体效度仍属后续研究。')

    page(doc,'共享参考与阶段目标的平滑处理')
    P(doc,'任务阶段切换可能产生俯仰目标跳变。若两个控制分支分别跟踪不同瞬态参考，即使最终目标一致，组合输出也可能包含额外差异。当前先生成一个共享滤波参考，再交给既有俯仰控制基线与 Hess 分支，使两者计算所依据的目标一致。')
    E(doc,['τr drf/dt + rf = r'])
    E(doc,['rf,ₖ = rf,ₖ₋₁ + [1 − exp(−Δt/τr)](rₖ − rf,ₖ₋₁)'])
    P(doc,'τr=0.35 s、Δt=0.10 s 时，每步更新系数约为 0.2485。对滤波器已初始化后的单位阶跃，连续原型在 0.35 s 到达 63.2%，约 1.05 s 到达 95.0%；等效截止频率约 0.455 Hz。它限制参考变化的带宽，同时增加目标响应滞后，需与任务阶段持续时间和飞机响应联合评价。')
    P(doc,'物理动机是驾驶员执行和操纵机构运动具有有限带宽，但一阶参考滤波是指令整形方法，不等同于已测得的认知处理模型。0.35 s 可解释为当前试验中的时间尺度折中，尚不能说明它是最佳值，也不应与内部模型同为 0.35 s 的时间常数混为同一物理环节。')
    P(doc,'代码接收初始参考时直接把滤波状态初始化为原始目标，因此初始参考不经历上述阶跃平滑。后续阶段变化才按递推式处理，现有实现并未消除所有目标跳变。')
    evidence(doc,'一阶微分方程可给出递推系数与阶跃响应；共享参考从结构上消除了两个分支的参考来源差异。','共享参考和末端连续性测试通过；此前报告记录两分支参考差为零。','参考一致并不消除两个控制器对同一误差的叠加作用。是否减少超调、是否增加跟踪滞后，需要固定场景的消融试验。')

    page(doc,'虚拟力映射的物理含义')
    P(doc,'真实世界中的施力必须经过操纵机构才能转化为位移。既有力位移技术报告据此提出增加操纵装置模型，区分虚拟力、驾驶盘手力、行程、舵偏角和归一化接口量。[6] 对工作点附近的简化机构，可用增量力平衡表示：')
    E(doc,['mₑ ẍ + cₑ ẋ + kₑx = Fp'])
    P(doc,'mₑ、cₑ、kₑ 分别表示等效惯性、阻尼和局部刚度；x 为相对平衡点位移，Fp 为增量外力。NASA 主动操纵器研究采用惯性、阻尼和力位移梯度描述动态，支持此类建模形式，但研究装置和机型不同，不能直接移用其参数。[3]')
    E(doc,['Fp ≈ kₑx     u = x/xref ≈ Fp/(kₑxref) = GF Fp'])
    P(doc,'在变化较慢、惯性和阻尼项可以忽略且局部线性近似成立时，固定力增益可以解释为等效准静态柔度。该解释还要求明确参考行程及 ratio 与行程的对应关系。当前接口未完成此物理标定，因此 0.1 ratio/N 仍是实验映射增益；其倒数 10 N/ratio 是归一化等效刚度，不是 N/m 意义上的真实驾驶盘刚度。')
    P(doc,'代码执行顺序为映射死区、显式符号与增益、偏置、幅值限制及可选速率限制。默认偏置和映射死区为零，表示未额外建模偏置与起动力；不表示真实机构不存在摩擦或中立偏差。符号只能取正或负，必须用输入与读回的方向试验确认。配置默认不提供增益和符号，只有显式提供后才允许计算；代码中“已标定”标志仅检验参数是否齐全，不能当作物理标定完成证明。')
    E(doc,['ureq = sgnmap GF Feffective + b     umap = clip(ureq, −U, U)'])
    P(doc,'已经实现的是有单位标签、有方向约束且可审计的映射接口。准静态力学解释属于对该接口形式的事后合理性说明；真实力—位移曲线、速度与配平依赖、摩擦及传动几何仍待辨识。')

    page(doc,'虚拟力限幅与可用控制范围的匹配')
    P(doc,'9 月 15 日试验把虚拟力限值由 ±1.5 N 调整为 ±3 N。其工程目的为检查长期截断问题；可以补充的事后数学解释是，使上游虚拟力可用范围与既定下游映射范围匹配，而非宣称提高了真实驾驶员力量上限。')
    E(doc,['Fmatch = U/GF = 0.30/0.1 = 3 N'])
    E(doc,['Fmax ≤ min[U/GF, R/(aGF)] = min(3, 3.33) N'])
    P(doc,'其中 U=0.30 ratio、GF=0.1 ratio/N、a=0.15、R=0.05 ratio。第二式描述：若要求上游限值以内的静态请求不触发映射或残差幅值截断，则上游限值不应超过两项预算反算结果。3 N 是覆盖全部既定映射范围的最小对称限值，也是该条件下的相容边界。')
    F(doc,ASSETS/'force_range.png','上游限幅与下游范围的匹配  数学示例  零偏置且不含瞬态限速',6.3)
    T(doc,['力限值','映射幅值','范围利用率','15% 权限残差'],[['±1.5 N','±0.15 ratio','50%','±0.0225 ratio'],['±3 N','±0.30 ratio','100%','±0.045 ratio']],[1.25,1.7,1.6,2],9.5)
    P(doc,'提高限值使 1.5～3 N 的请求保留幅值差异；超过 3 N 后，下游映射仍会截断，继续提高上游限值不会扩大该静态映射的输出范围。上述计算依赖既定增益、零偏置和权限设定，不能反过来证明这些前提已具备物理有效性。原始请求的诊断保留主要依靠截断前后分别记录，不能仅依靠提高限值。')

    page(doc,'残差权限与阶段接入的连续性')
    P(doc,'我们以既有俯仰控制器作为基线，并把 Hess 输出作为受约束的附加量，以便控制其在研究阶段的作用范围。该策略属于工程实验组织方式，不能据此认定基线已经满足所有任务要求，也不能把权限百分比解释为模型贡献率。')
    E(doc,['u* = ubaseline + δu     δu = clip(a umap, −R, R)'])
    E(doc,['|δu| ≤ min(aU, R)'])
    T(doc,['任务阶段','目标权限','映射幅值 0.30 下的残差上界'],[
        ['抬轮 初始爬升 爬升 巡航 返回 下降','15%','0.045 ratio'],
        ['滑跑 改平 进近','10%','0.030 ratio'],['拉平','8%','0.024 ratio'],
        ['接地 滑跑减速','5%','0.015 ratio'],['停止与后续关车阶段','0%','0 ratio  完成权限斜坡后'],
    ],[3.25,1,2.3],9.5)
    P(doc,'这些分配可解释为在接地等阶段限制附加操纵量的工程假设，但没有从操纵载荷或稳定裕度反算出的证据。即使 a≤15%，时变反馈仍可能影响闭环稳定；残差幅值小并不是稳定性证明。')
    E(doc,['|aₖ − aₖ₋₁| ≤ amax Δt/Tramp'])
    P(doc,'amax=0.15、Tramp=2 s 时，权限变化率上限为 0.075 s⁻¹；Δt=0.1 s 时每步变化不超过 0.0075。从 0 接入 15% 约需 2 s，从 10% 到 15% 约需 0.667 s，而不是每次阶段变化都固定用 2 s。若 umap 暂时不变，权限变化单独引起的残差变化率至多为 U×0.075=0.0225 ratio/s；umap 自身变化仍须计入完整变化率。')
    evidence(doc,'连续接入可避免权限阶跃引入额外指令跳变；2 s 与阶段百分比是工程设定。','残差合成、权限斜坡与审计字段有对应测试。','需通过同一任务下基线组与组合组的对照，确定该权限是否兼顾辨识信号强度和控制品质。')

    page(doc,'最终操纵量的速率与加速度约束')
    P(doc,'真实操纵机构具有有限的运动速度和加速度。项目在最终合成指令端设置速率和加速度限制，以减少离散指令突变；由于 ratio 尚未转换为真实行程，当前限制是软件连续性约束，不是硬件速度或人体动作加速度的实测上限。[4]')
    E(doc,['vreq,ₖ = (uamp,ₖ − uₖ₋₁)/Δt'])
    E(doc,['vr,ₖ = clip(vreq,ₖ, −vmax, vmax)'])
    E(doc,['vₖ = clip(vr,ₖ, vₖ₋₁ − amaxΔt, vₖ₋₁ + amaxΔt)'])
    E(doc,['uₖ = clip(uₖ₋₁ + vₖΔt, umin, umax)'])
    P(doc,'vmax=0.35 ratio/s、amax=1.0 ratio/s²。在 0.10 s 周期下，速率边界对应每步最多 0.035 ratio 的增量，速率每步最多改变 0.10 ratio/s。从静止升至 0.35 ratio/s 的连续下界为 0.35 s，离散递推需按步长取样。若以后确认 u=x/xref，则物理上限应由 vmax=vphysical/xref、amax=aphysical/xref 得到；当前尚无此实测反算过程。')
    F(doc,ASSETS/'authority_shaping.png','权限缓变和输出整形的离散数学示例  不表示真实驾驶盘运动',6.3)
    P(doc,'图中加速度受限的响应存在超调，说明限制加速度不自动保证单调到达目标。初始输出尚无历史差分，不按同一递推式整形。离线测试验证了给定步长与样例下的约束，但最终幅值再次截断后，内部速率可能与实际输出差分不一致；模拟器时间口径也可能不同。因此，内部限值尚不能视为所有实际时间口径下的严格上界。')

    page(doc,'截断诊断与参数证据的可追溯性')
    P(doc,'我们把限幅前虚拟力、限幅后虚拟力、截断量、映射幅值与速率限制、实际权限及最终整形量同时纳入记录。该改善使“模型提出了什么请求”和“接口实际允许了什么输出”能够分开分析。')
    E(doc,['ΔFclip = Fraw − Flimited     psat = Nhit/Nvalid'])
    P(doc,'连续限幅时长按连续命中样本的时间步累计。限幅样本比例超过 10% 或连续限幅超过 1 s 时触发重新校核提示；这两个门槛是工程筛查值，并非根据驾驶员耐力、飞机载荷或适航标准推导。时间步不恒定时，样本比例也不严格等于时间占比。')
    cropped_screenshot(doc,ROOT/'test-results/runs'/old.RUN_IDS[1]/'reports/.force3_report_qa3/final-page-4.png','既有全流程报告第 4 页局部截图  虚拟力诊断记录  2026 年 9 月 15 日',top=.20,bottom=.065,width=5.7)
    P(doc,'截图中的 PASS 仅指当时工程限幅门槛；“N”是虚拟力标签。不能把低限幅比例作为真实手力尺度已标定或整体任务品质通过的证据。[9]',10)

    page(doc,'参数依据汇总与验证状态')
    P(doc,'下表归纳本节涉及的全部主要参数组。已核验指公式、代码或测试可核对；尚待辨识指未建立与真实驾驶员、设备或机型数据的定量对应。未记录清楚的历史参数差值，不补写为已完成的定量优化。')
    T(doc,['参数组及现值','可成立的依据','尚未验证的内容'],[
        ['周期 0.10 s\n认知更新 0.50 s\n有效期 1.0 s','离散时间预算  目标保持与拒绝过期输入','真实处理时间及通信抖动分布'],
        ['延迟 0.18 s 与 0.10 s','纯时延相位关系  FIFO 量化','人体反应时及分数延迟效应'],
        ['死区 0.10 deg\n0.20 deg/s','连续边界  有限感知假设','显示噪声和人类阈值辨识'],
        ['微分滤波 1.5 Hz','稳定离散极点  高频衰减','任务频谱与延迟的适配程度'],
        ['增益 1.0 与 0.35\n决策增益 1.0','误差与趋势通道尺度','最优增益  物理单位链'],
        ['策略阈值 0.40\nβ 8.0','有界连续混合  过渡宽度可算','真实策略切换概率'],
        ['本体反馈 0.12 与 0.10 s\n内部模型 0.20 与 0.35 s\nk=2  αₘ=1  ΔT₂=0','已实现动态结构  基准计算可复算','本体信号标定  飞机与个体辨识'],
        ['神经肌肉 10 rad/s\n阻尼比 0.707','二阶稳定性  精确保持离散化','真人施力频响与装置耦合'],
        ['余差 0.012 N\n1.5 Hz  种子 42','稳态方差推导  可复现序列','真人余差幅值与功率谱'],
        ['共享参考 0.35 s','一阶响应时间可计算','响应迟滞与精度的最优折中'],
        ['实验映射 0.1 ratio/N\n±0.30  零偏置零死区','条件性准静态解释  符号显式','驾驶盘行程  摩擦  正反向标定'],
        ['力限值 ±3 N','既定映射范围反算  事后解释','真实手力及机械载荷上限'],
        ['权限 0～15%\n斜坡 2 s  残差 ±0.05','幅值预算与变化率预算','稳定裕度与阶段最优权限'],
        ['速率 0.35 ratio/s\n加速度 1.0 ratio/s²','离散整形约束与离线测试','真实时间一致性  物理运动上限'],
        ['诊断门槛 10% 与 1 s','筛查规则与审计实现','门槛的经验效度'],
        ['能力端点倍率及偏差','解析规则与数值差异','群体排序  个体差异与泛化'],
    ],[2.25,2.1,2.2],8.6)

    page(doc,'2.3.3 已经实现的效果',True)
    P(doc,'当前成果首先体现在可运行、可回归、可追溯的单轴控制链。俯仰轴采用 Hess 研究通道，滚转、偏航与油门仍由既有控制器负责；认知任务和离散座舱动作不由 Hess 核心直接执行。模型内部不直接获得模拟器写入能力，输出需经过现有权限与安全检查。')
    P(doc,'2026 年 10 月 18 日离线复核覆盖 Hess 核心、映射、集成、任务指标和全任务相关的 5 个测试文件，共 98 项测试通过。测试对象包括死区、时延、余差复现、未提供映射时拒绝计算、共享参考、残差权限和末端连续性；测试通过验证的是给定样例下的软件行为，不是模型的人因真实性。[12]')
    T(doc,['运行证据','覆盖及样本','结果边界'],[
        ['9 月 14 日诊断运行','2316 样本\n约 293.54 s','完整状态绑定率 0%\n仅用可恢复的俯仰与力诊断'],
        ['9 月 15 日全流程运行','11619 样本\n1300.22 s\n状态绑定 100%','任务到 COMPLETE\n质量 9 项通过 2 项未通过'],
        ['9 月 27 日阶段运行','2579 样本\n291.83 s\n状态绑定 100%','起飞至巡航已完成\n8 项通过 3 项未评估'],
    ],[1.65,2.05,2.85],10)
    P(doc,'三次运行不是严格单因素实验。场景覆盖、控制组合和记录字段存在差异；全流程结果含进近与着陆，阶段运行不含这些阶段。比较中只将共同阶段的俯仰误差并列，不把全任务最大值的差异直接归因于某个参数。')
    P(doc,'最近阶段运行包含 2580 次连续飞控写入和 17 次离散写入，控制权限已释放；控制样本数与写入数不同，不应相互替代。任务结束原因是端点暂停状态未读回，因而其正式结论仍为带偏差完成，不能写作全部验证通过。[10]')

    page(doc,'阶段运行记录与当前完成范围')
    cropped_screenshot(doc,ROOT/'docs/reports/.qa_hess13_continuity_final/page-6.png','既有阶段验证报告第 6 页内容截图  裁去页眉页脚  原表未改写',width=5.25)
    P(doc,'截图中的“实测”指 X-Plane 运行采集，不代表真实飞机或驾驶员测量。起飞滑跑、空中包线和巡航指标属于组合控制系统结果，不能单独用于归因 Hess 的效果。[10]',10)
    P(doc,'截图之外的第八项已评估指标为巡航最大垂直速度绝对值，观测约 123.28 fpm，低于配置门槛 150 fpm。该运行的质量门槛用于项目试验评价，不构成适航符合性结论。',10.5)

    page(doc,'共同阶段俯仰误差的比较')
    P(doc,'以逐阶段俯仰误差均方根 RMSE 描述跟踪情况。该指标按样本计算，不是基于相同任务时长的时间加权统计；不同运行样本数和时间步也应保留在解释中。')
    E(doc,['RMSE = √[(e₁² + e₂² + … + eN²)/N]'])
    F(doc,ASSETS/'rmse.png','三次运行共同阶段的俯仰跟踪误差  原始指标重绘',6.3)
    rows=[]
    for p,cn in zip(old.PHASES,old.PHASE_CN):
        v=[m['phase_metrics'][p]['tracking']['pitch_error_deg']['rmse'] for m in M]
        rows.append([cn,*[f'{x:.3f}' for x in v],f'{(v[2]/v[1]-1)*100:+.1f}%'])
    T(doc,['阶段','9 月 14 日','9 月 15 日','9 月 27 日','后两次相对变化'],rows,[1.1,1.25,1.25,1.25,1.7],9.5)
    P(doc,'相对变化由未四舍五入的原始指标计算。最近阶段运行相对全流程运行，滑跑与爬升 RMSE 略低，抬轮、初始爬升、改平和巡航略高或较高。数据没有显示各阶段一致改善；仅凭这些运行不能得出加入连续性处理后跟踪精度全面提高的结论。')

    page(doc,'操纵连续性的观察及时间口径')
    P(doc,'为区分内部整形指标与实际输出变化，本报告按 CSV 的模拟器时间和最终俯仰指令重新计算一阶与二阶差分，比较范围限于起飞滑跑、抬轮、初始爬升、爬升、改平和巡航。各阶段按原始时间顺序连接，包含阶段切换点。')
    E(doc,['Δtᵢ = tᵢ − tᵢ₋₁     vᵢ = (uᵢ − uᵢ₋₁)/Δtᵢ'])
    E(doc,['aᵢ = (vᵢ − vᵢ₋₁)/Δtᵢ'])
    F(doc,ASSETS/'derivatives.png','共同阶段按模拟器时间重算的指令变化  非驾驶盘机械加速度',6.3)
    T(doc,['量','9 月 15 日','9 月 27 日'],[
        ['最大绝对变化率 / ratio/s','0.350','0.350'],['最大绝对二次差分 / ratio/s²','6.215','1.310'],
        ['样本间隔最小值 / s','0.078125','0.070313'],['样本间隔中位数 / s','0.109375','0.109375'],['样本间隔最大值 / s','0.156250','0.132813'],
    ],[3.35,1.6,1.6],9.5)
    P(doc,'该二次差分口径下峰值约下降 78.9%，仅是两次运行的描述性差异，尚不能分离加速度限制、任务轨迹或其他因素的作用。最近运行的 1.310 ratio/s² 高于配置中的 1.0 ratio/s²，说明不能把内部约束等同于该时间口径下的严格上界。非均匀采样还可采用速度区间中点间距定义导数；本文固定上述口径，不混用数值。')

    page(doc,'虚拟力截断情况与整体质量')
    F(doc,ASSETS/'saturation.png','三次运行的限幅诊断  阈值及覆盖不同  只作描述性比较',6.3)
    T(doc,['指标','9 月 14 日','9 月 15 日','9 月 27 日'],[
        ['限幅样本比例','95.725%','0.086%','0.155%'],['最长连续限幅 / s','179.437','0.340','0.238'],
        ['限幅前虚拟力峰值 / N','不可作可靠比较','4.176','3.438'],['限幅后虚拟力 RMS / N','1.480','0.776','0.374'],
    ],[2.45,1.35,1.35,1.4],9.5)
    P(doc,'后两次运行未出现早期诊断记录中同量级的持续贴限现象，支持当前试验链具备较多未截断样本。早期日志的原始力与限幅后力不能可靠区分，且不同运行的上限和场景不同，因此不能把比例下降全部归因于 ±3 N 调整，也不能从低截断率推断真实施力合理。')
    P(doc,'全流程运行仍有两项进近指标未通过：最大横向偏差约 206.04 m，高于配置门槛 90 m；最大空速误差约 13.43 kt，高于 10 kt。二者涉及航迹与能量管理以及阶段入口状态，尚不能只归因于俯仰 Hess 核心。最近运行没有覆盖进近，不能作为这两项问题已经解决的证据。[9–10]')
    T(doc,['完成层次','现状'],[
        ['模型与接口实现','已完成单轴结构和受约束输出链'],['离线实现验证','本次选定范围 98 项测试通过'],
        ['受控仿真','已有全流程与最近阶段记录  质量结论有边界'],['物理标定','尚未建立真实手力与接口量的定量对应'],
        ['人因有效性','尚无真人对照及群体参数证据'],['独立增益评估','尚无同条件消融和充分重复试验'],
    ],[2,4.55],9.5)

    page(doc,'2.3.4 后续要实现的效果',True)
    P(doc,'下一阶段应把研究从软件链路可运行推进到参数可辨识和效果可归因。首先补齐物理接口，其次统一时间并检验边界行为，再开展同条件控制对照和人在环验证。这里列出的效果是研究目标，不作为现阶段成果。')
    H(doc,'建立可辨识的操纵力与位移关系',2)
    E(doc,['mₓẍ + cₓẋ + keff(q̄)(x − xtrim) + Ffric(ẋ) = Fp'])
    E(doc,['keff(q̄) = k₀ + kq q̄     q̄ = ρV²/2'])
    P(doc,'该式沿用既有力位移报告提出的低阶候选模型，将等效惯性、阻尼、局部刚度、配平平衡点和摩擦分开。动压公式是基本气动力尺度关系；刚度对动压取线性形式则是待验证近似，不应写成对所有飞行状态成立的定律。V 应为与密度相配的真空速，不能将节直接代入 SI 公式，也不能未经换算将指示空速与真空速混用。[6]')
    E(doc,['δe = g(x, trim, configuration)     u = h(x, δe)'])
    P(doc,'先测量驾驶盘行程、零位和舵偏角，再分别识别静态力梯度、摩擦、惯性和阻尼。局部线性近似可从慢速往返加载获得；动态参数需通过可控的小幅激励辨识。若只有软件模拟器而无力与位移传感器，所得结果应称为虚拟装置参数，不能称为真实 C172 手力标定。任何真实航空器试验均需另行具备人员、场地和审批条件。')
    H(doc,'希望取得的结果',2)
    P(doc,'形成含单位、工况、传感器不确定度和适用范围的映射记录，使力上限、映射增益与运动限制能够从同一组物理数据推导。预期成果应包括参数估计区间和独立验证误差，而不仅是一个可以运行的参数表。')

    page(doc,'统一时间与建立可归因的对照证据')
    H(doc,'先完成时间及约束一致性验证',2)
    P(doc,'统一核心积分、参考滤波、权限缓变和末端整形的时间定义，记录名义周期、实际调用间隔与模拟器时间。若采用固定步长内部积分，应明确如何把不规则外部采样重采样或分步推进。对末端幅值再次截断、零权限退出、目标初始化和时间回退补充边界验证。')
    P(doc,'希望取得的结果是在同一时间口径下，指令差分与内部速率、加速度记录一致；若允许容差，应在试验前给出数值精度、采样误差及测量误差来源。不能以调整指标定义使已有超限样本自动消失。')
    H(doc,'再比较结构改善带来的实际作用',2)
    T(doc,['对照设置','固定因素','主要判定指标'],[
        ['基线控制 与 基线加 Hess 残差','飞机质量 重心 天气 初态 任务和操纵设置','跟踪误差 控制努力 任务完成与失败'],
        ['共享参考开启与关闭','其余增益和限制不变','参考差 过渡超调 响应滞后'],
        ['连续性限制开启与关闭','相同参考和初态  先离线验证','指令变化率 二次差分 目标恢复时间'],
        ['死区与微分滤波消融','相同输入噪声和任务带宽','高频输出 误差谱 相位损失'],
        ['力范围与映射联合检验','固定增益权限  明确闭环或重放','截断量 有效范围 误差及控制代价'],
    ],[2.2,2.2,2.15],9.5)
    P(doc,'开环历史重放可定位尺度和截断问题，但输入误差没有随新控制输出改变，不能代替闭环对照。重复次数和效应检验应依据先导试验方差与预期效应确定；报告均值、离散程度、置信区间及失败案例，不仅报告一次成功运行。')

    page(doc,'驾驶员行为验证及后续完成判据')
    P(doc,'在设备参数固定后，再辨识驾驶员延迟、视觉与趋势增益、局部反馈和余差。可以结合阶跃、斜坡与多频激励，使不同通道得到可区分的输入；参数拟合与评价按完整试次或受试者分开，避免同一连续轨迹同时用于训练与验证。')
    E(doc,['J(θ) = we RMSEe² + wu RMSEu² + wf Jfrequency'])
    P(doc,'上式仅表示可采用的联合目标形式：同时考虑跟踪误差、操纵预测误差与频域差异。各项需按单位和尺度归一化，权重应在评价前确定。不能只用飞行轨迹拟合来宣称内部施力、延迟和本体反馈均已正确；不同参数组合可能产生相近外部轨迹。')
    T(doc,['研究目标','可交付证据','达到后可支持的结论'],[
        ['物理接口标定','力 位移 舵偏角同步记录\n参数区间与留出工况误差','指定设备和工况下映射有效'],
        ['参数与行为辨识','个体参数分布\n留出试次时域及频域预测','指定任务下具备行为预测能力'],
        ['控制增量评估','同条件重复与消融\n效应大小和不确定区间','改善机制对指定指标的独立作用'],
        ['完整任务复核','进近与着陆补测\n失败记录和权限释放检查','所覆盖条件下的任务能力'],
        ['能力分级','群体数据与跨人验证\n分级规则及混淆情况','能力标签具有经验区分依据'],
        ['多轴扩展','滚转 偏航与能量耦合测试\n分轴及联合消融','多轴任务范围内的有效性'],
    ],[1.45,2.5,2.6],9.5)
    P(doc,'现阶段应保留的结论是：我们已完成 Hess 俯仰模型的软件集成，并针对原有接入方式增加了可解释的信号处理、范围匹配和连续性约束，取得离线测试及阶段仿真证据。后续研究需要用设备标定、统一时间验证和同条件对照，把这些实现层面的改善进一步转化为可验证的物理与行为效果。')

    page(doc,'参考文献与研究证据索引')
    refs=[
        '[1] Hess R A. A Structural Model of the Adaptive Human Pilot. AIAA Paper 79-1784, 1979. https://ntrs.nasa.gov/citations/19790061398',
        '[2] Hess R A. Unified Theory for Aircraft Handling Qualities and Adverse Aircraft-Pilot Coupling. NASA/CR-1997-207115, 1997. https://ntrs.nasa.gov/citations/19980017530',
        '[3] Lusardi J A, Blanken C L, Ott C R, Malpica C A, von Grünhagen W. In Flight Evaluation of Active Inceptor Force-Feel Characteristics and Handling Qualities. AHS 68th Annual Forum, 2012. https://ntrs.nasa.gov/citations/20120011852',
        '[4] Hess R A, Snell S A. Flight Control System Design with Rate Saturating Actuators. Journal of Guidance, Control, and Dynamics, 20(1), 1997. https://ntrs.nasa.gov/citations/19980017538',
        '[5] 当前实现。src/digital_pilot/control/ 下的 hess_core.py、hess.py、hess_config.py、mission.py；configs/control_models/hess/manifest.yaml；docs/architecture/hess_control_integration.md。实现来源与 MIT 许可见 docs/licenses/digital-pilot-platform-MIT.txt。',
        '[6] 项目既有报告。docs/reports/HESS_C172_操纵力到驾驶盘位移模型技术报告.docx；数字人项目操纵模型建模技术路线与调研汇总.md。用作物理接口研究方案参考，不将方案中的参数建议当作实测结果。',
        '[7] 项目既有报告。docs/reports/HESS模型结构化介绍.docx；数字飞行员HESS模型发展路径与扩展研究调研报告.docx。用作模型分层与研究范围参考；本文的外部模型事实以 [1–4] 为依据。',
        '[8] 项目既有报告。docs/reports/数字飞行员HESS模型三级能力分级设计报告.docx。用作能力参数与当前解析边界的参考。',
        '[9] 2026 年 9 月 15 日全流程运行。运行编号 HESS-FORCE3-FULL-20260915-LIVE-01；reports/control_metrics.json、control_timeseries.csv、final_report.json。截图来自该目录 .force3_report_qa3/report-final.pdf 第 4 页虚拟力诊断部分，原数据未改写。',
        '[10] 2026 年 9 月 27 日阶段运行。运行编号 HESS13-CONT-20260927-G12-01；reports/control_metrics.json、control_timeseries.csv、final_report.json。截图来自 docs/reports/.qa_hess13_continuity_final 中阶段验证报告第 6 页，展示时仅裁去页眉和页脚。',
        '[11] 2026 年 9 月 14 日诊断运行。运行编号 HESS-TAKEOFF-20260914-LIVE-03；reports/control_metrics.json、control_metrics.md。完整状态未绑定，原始虚拟力字段不足以支持与后续运行直接比较。',
        '[12] 2026 年 10 月 18 日离线回归。tests/ 下 test_hess_core.py、test_hess_control.py、test_hess_integration.py、test_mission_metrics.py、test_full_mission.py，共 98 项通过。测试未进行新的模拟器写入。',
    ]
    for s in refs:P(doc,s,9.3)
    P(doc,'内部路径相对于 digital-pilot 项目根目录；运行文件位于 test-results/runs/ 对应运行编号下。正文以研究机制和验证范围组织，运行编号仅用于证据追溯。计算图均注明为数学示例或原始数据重绘；历史报告截图保留数据内容。',9.3)
    # Avoid split table rows and ensure a clean black heading hierarchy.
    for t in doc.tables:
        for row in t.rows:
            trpr=row._tr.get_or_add_trPr();trpr.append(OxmlElement('w:cantSplit'))
    from revise_hess_section23_prose import revise
    revise(doc)
    from revise_hess_run_dates import update_dates
    update_dates(doc)
    doc.save(OUTPUT)
    print(f'OUTPUT={OUTPUT}\nFIGURES={old.FIG}\nTABLES={len(doc.tables)}\nPARAGRAPHS={len(doc.paragraphs)}')
    print(json.dumps(derived,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    build()
