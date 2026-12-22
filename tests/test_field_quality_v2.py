from app.parsing.fields import make_field
from app.parsing.headings import transposed_properties,heading_issue
from app.field_units import unit_info,split_heading
from app.field_quality import normalize_one

def test_zero_missing_and_distinct_metrics():
    assert make_field('真密度(g/cm3)',0,'s1')['value']==0
    assert make_field('真密度(g/cm3)','/','s1')['value'] is None
    keys=[make_field(label,'1','s1')['key'] for label in ('真密度','视密度','主裂隙密度','初始渗透率','气测渗透率')]
    assert len(set(keys))==5

def test_explicit_units_and_conditions_preserved():
    assert unit_info('cm')[1:] == ('mm',10.)
    assert unit_info('mm')[1:] == ('mm',1.)
    assert unit_info('g/cm3')[1:] == unit_info('g/cm³')[1:]
    assert split_heading('孔隙度(围压15MPa)')[0]=='孔隙度(围压15MPa)'
    assert not heading_issue('MgCO3')

def test_normal_names_do_not_imply_original_verification():
    row={'id':1,'record_id':'r','field_key':'old','raw_name':'未知专业量','raw_value':'0','value_type':'number','unit':'mm','source_id':'s','numeric_value':0,'range_min':None,'range_max':None}
    record={'id':'r','report_id':'p','record_type':'实验A'}
    result=normalize_one(row,record,{'report_type':'类型A'},{'label':'未知专业量'},{'evidence':{},'tables':{}})
    assert result['numeric_value']==0 and result['field_status']=='unresolved'
    second=normalize_one(row,record,{'report_type':'类型B'},{'label':'未知专业量'},{'evidence':{},'tables':{}})
    assert second['field_key']!=result['field_key']

def test_transposed_axis_requires_property_not_data_row():
    cells=lambda names:[{'text':n,'column':i+1,'row':1,'colspan':1} for i,n in enumerate(names)]
    assert not transposed_properties([cells(['介质名称','浓度','流量']),cells(['模拟地层水','5000','1'])])
    values=transposed_properties([cells(['矿物名称','石英','长石']),cells(['发光颜色','蓝色','不发光'])])
    assert len(values)==2 and '石英' in values[0][0]

def test_dates_normalize_without_guessing_invalid_dates():
    row={'id':1,'record_id':'r','field_key':'old','raw_name':'检测日期','raw_value':'2025.4.2','value_type':'date','unit':'','source_id':'s'}
    args=({'id':'r','report_id':'p','record_type':'实验A'},{'report_type':'类型A'},{'label':'检测日期'},{'evidence':{},'tables':{}})
    assert normalize_one(row,*args)['text_value']=='2025-04-02'
    assert normalize_one(dict(row,raw_value='2025.2.30'),*args)['value_status']=='parse_issue'
