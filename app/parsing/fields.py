"""Shared field vocabulary; unknown meaningful headers remain queryable fields."""
import hashlib
import re
from .headings import heading_issue
from app.field_units import split_heading, unit_info

DEFINITIONS = {
 'sample_no':('样品编号',['样品编号','样号','样品号','样品编码','样品编号SampleNo','样品号SampleNo']),
 'well':('井号',['井号','井名','测试井号','采样地点','井号（剖面）','井号WellNo']),
 'stratum':('层位',['层位','层段','层位Layer','层位Wellposition']),
 'depth':('深度',['井深','深度','样品深度','取样深度','井段']),
 'testing_no':('检测编号',['检测编号','检验编号','测试编号']),
 'lithology':('岩性',['岩性','岩性描述','岩心定名','岩性定名','钻井取心岩性描述']),
 'true_density':('真密度',['真密度']),
 'apparent_density':('视密度',['视密度']),
 'identification':('鉴定名称',['鉴定名称']),
 'main_fracture_density':('主裂隙密度',['主裂隙密度']),
 'secondary_fracture_density':('次裂隙密度',['次裂隙密度']),
 'connectivity':('连通性',['连通性']),
 'fracture_development':('裂隙发育程度',['裂隙发育程度']),
 'gas_permeability':('气测渗透率',['气测渗透率']),
 'initial_permeability':('初始渗透率',['初始渗透率']),
 'critical_flow_rate':('临界流速',['临界流速']),
 'acid_condition':('酸液条件',['酸液条件']),
 'injection_pv':('注入倍数',['注入倍数']),
 'conclusion':('实验结论',['实验结论','原文结论']),
 'description':('特征描述',['特征描述','镜下特征','岩矿和包裹体特征描述','宏观描述']),
}
def compact(s): return re.sub(r'\s+','',str(s or '')).replace('：',':').replace('（','(').replace('）',')').replace('％','%')

def name_unit(raw):
    name,unit=split_heading(raw)
    if unit=='米':unit='m'
    if unit=='g/cm3':unit='g/cm³'
    return name,unit

def key_for(raw):
    name,unit=name_unit(raw)
    for key,(label,aliases) in DEFINITIONS.items():
        if name in [compact(a) for a in aliases]: return key,label,unit
    return 'f_'+hashlib.sha1(name.encode()).hexdigest()[:14],name,unit

def known_label(s):
    name,_=name_unit(s)
    return any(name in [compact(a) for a in aliases] for _,aliases in DEFINITIONS.values())

def make_field(raw_name,raw_value,source_id,method='规则提取',review=False):
    key,label,unit=key_for(raw_name); raw=str(raw_value if raw_value is not None else '').strip(); v=raw;typ='text'
    value=compact(raw)
    if value in ('','/','—','--','未提供','空白'):v=None;typ='null'
    elif key not in ('sample_no','well','testing_no','stratum','acid_condition') and re.search(r'\d[ \t]+\d',raw):
        review=True
    elif key not in ('sample_no','well','testing_no','stratum','acid_condition'):
        number=r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
        m=re.fullmatch(r'('+number+r')\s*[~～至–]\s*('+number+r')\s*([a-zA-Zμµ℃%³/]+)?',value)
        if not m: m=re.fullmatch(r'('+number+r')\s*-\s*('+number+r')\s*([a-zA-Zμµ℃%³/]+)?',value)
        if m:v={'min':float(m[1]),'max':float(m[2])};typ='range';unit=unit or (m[3] or '')
        else:
            m=re.fullmatch(r'('+number+r')\s*([a-zA-Zμµ℃%³/]+)?',value)
            if m:v=float(m[1]);typ='number';unit=unit or (m[2] or '')
            elif re.fullmatch(r'\d{4}(?:年|[.-])\d{1,2}(?:月|[.-])\d{1,2}日?',value):typ='date'
    problem=heading_issue(label)
    return {'key':key,'label':label,'raw_name':str(raw_name),'raw_value':raw,'value':v,'value_type':typ,'unit':unit,'source_id':source_id,'method':method,'review_required':review or bool(problem), 'heading_issue':problem}
