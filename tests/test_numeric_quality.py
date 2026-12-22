"""Explicit synthetic boundary tests in the isolated MySQL database, never business data."""
import csv,io,json,uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,delete
from app.api import app
from app.config import DATA_DIR,get_settings
from app.db import session_scope
from app.jobs import persist_result
from app.models import Report,Task,Record,FieldValue,Detail,Source,QueryFieldValue
from app.numeric_quality import eligible_sql
from app.numeric_quality import eligible
from app.field_quality import normalize_one
from app.parsing.headings import measurement_pair
from types import SimpleNamespace
from tests.fixture_sources import write_source

client=TestClient(app)

@pytest.fixture(scope='module')
def sample():
    assert get_settings()['mysql']['database'].startswith('rock_report_numeric_qa_'),'Run pytest --mysql against a dedicated QA database'
    rid,tid=str(uuid.uuid4()),str(uuid.uuid4());kind='numeric_boundary_'+uuid.uuid4().hex[:8]
    text='明确标识的合成数值边界夹具；真密度: 2 9 / 0 999 1.1~1.8 975.25~612.75 54 25-54.75'
    path,digest=write_source(rid,text)
    def f(raw,val,typ='number',unit='g/cm³'):
        return dict(key='true_density',label='真密度',raw_name='真密度',raw_value=raw,value=val,value_type=typ,unit=unit,source_id='s')
    rows=[('NORMAL',[f('2',2),f('9',9,unit='MPa'),f('8~3',{'min':8,'max':3},'range')]),
          ('ZERO',[f('0',0)]),('MISSING',[f('/',None,'null')]),
          ('SPACE',[f('54 25-54.75','54 25-54.75','text')]),
          ('UNIT',[f('999',999,unit='unknown-scale')]),
          ('RANGE',[f('1.1~1.8',{'min':1.1,'max':1.8},'range')]),
          ('REVERSED',[f('975.25~612.75',{'min':975.25,'max':612.75},'range')])]
    with session_scope() as s:
        s.add(Report(id=rid,file_name='合成边界夹具_非真实报告.docx',file_hash=digest,format='docx',stored_path=path));s.flush();s.add(Task(id=tid,report_id=rid,status='processing',stage='明确标识的测试'))
    result={'document':{'blocks':[{'id':'s','kind':'paragraph','text':text,'location':{}}]},'report_type':kind,
        'records':[{'id':name,'sample_no':name,'fields':fields,'details':[]} for name,fields in rows],'assets':[],'issues':[],'status':'success'}
    persist_result(rid,tid,result)
    yield rid,kind
    with session_scope() as s:
        ids=select(Record.id).where(Record.report_id==rid)
        s.execute(delete(QueryFieldValue).where(QueryFieldValue.record_id.in_(ids)))
        for model in (FieldValue,Detail):s.execute(delete(model).where(model.record_id.in_(ids)))
        s.execute(delete(Record).where(Record.report_id==rid));s.execute(delete(Source).where(Source.report_id==rid));s.execute(delete(Task).where(Task.report_id==rid));s.execute(delete(Report).where(Report.id==rid))

def query(sample,filters=None,**kwargs):
    response=client.post('/api/query',json={'report_type':sample[1],'filters':filters or [],**kwargs});assert response.status_code==200,response.text
    return response.json()

@pytest.mark.mysql
def test_all_numeric_operators_share_positive_gate(sample):
    for op,value,want in [('eq',2,{'NORMAL'}),('gt',1,{'NORMAL','RANGE'}),('lt',1,{'ZERO'}),('between',[1.5,1.6],{'RANGE'}),('gt',500, set())]:
        data=query(sample,[{'field':'true_density','op':op,'value':value}])
        assert {r['sample_no'] for r in data['items']}==want
        assert data['numeric_quality']['record_count']==4
        assert data['numeric_quality']['value_count']==5

@pytest.mark.mysql
def test_range_bounds_are_inclusive_only_for_overlap(sample):
    for op, value, expected in [
        ('between', [1.1, 1.1], {'RANGE'}),
        ('between', [1.8, 1.8], {'RANGE'}),
        ('between', [1.80000001, 1.9], set()),
        ('gt', 1.1, {'NORMAL'}),
        ('lt', 1.8, {'ZERO'}),
        ('eq', 1.1, set()),
    ]:
        data = query(sample, [{'field': 'true_density', 'op': op, 'value': value}])
        assert {r['sample_no'] for r in data['items']} == expected


@pytest.mark.mysql
def test_missing_not_failed_zero_or_ambiguous(sample):
    data=query(sample,[{'field':'true_density','op':'is_empty'}]);assert [r['sample_no'] for r in data['items']]==['MISSING']
    assert '异常原文' in data['match_notes'][-1]
    zero=query(sample,[{'field':'true_density','op':'eq','value':0}]);assert zero['items'][0]['sample_no']=='ZERO'

@pytest.mark.mysql
def test_sort_keeps_null_records_and_csv_retains_quality(sample):
    first=query(sample,sort_by='true_density',page_size=2)
    assert first['total']==7 and [r['sample_no'] for r in first['items']]==['ZERO','RANGE']
    second=query(sample,sort_by='true_density',page_size=2,page=2)
    assert second['items'][0]['sample_no']=='NORMAL'
    all_rows=query(sample,sort_by='true_density',page_size=100)['items']
    assert all_rows[:3][2]['values']['true_density']==2
    assert all(r['values']['true_density'] is None for r in all_rows[3:])
    unit=next(r for r in all_rows if r['sample_no']=='UNIT');assert unit['field_quality']['true_density'][0]['raw_value']=='999'
    response=client.post('/api/export',json={'report_type':sample[1],'sort_by':'true_density'});assert response.status_code==200
    rows=list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))));assert len(rows)==8
    assert 'unknown-scale' in response.text and '975.25~612.75' in response.text
    assert rows[0][-1]=='非可靠数值的原文与质量（JSON）'

def test_unknown_quality_state_is_never_numerically_eligible():
    assert not eligible(SimpleNamespace(value_status='new_unreviewed_state',field_status='canonical',value_type='number',numeric_value=1))

def test_parameter_assignment_does_not_glue_digits():
    assert measurement_pair(' D5 = 123.45 ') == ('D5','123.45','')
    assert measurement_pair('D5=123 45') is None
    assert measurement_pair('D5=123\n45') is None
    row={'id':1,'record_id':'r','field_key':'old','raw_name':'D5','raw_value':'D5=123 45','value_type':'text','unit':'','source_id':'s'}
    cache={'tables':{},'evidence':{'p|s':{'status':'original_paragraph_match','text':row['raw_value'],'location':{}}}}
    out=normalize_one(row,{'id':'r','report_id':'p','record_type':'粒度'},{'report_type':'粒度'},{'label':'D5'},cache)
    assert not eligible(SimpleNamespace(**out)) and out['evidence']['original_value']=='D5=123 45'

def test_scaling_row_is_not_guessed_and_dimensionless_symbol_is_allowed():
    cells=lambda words,n:[{'text':word,'column':i+1,'row':n,'colspan':1} for i,word in enumerate(words)]
    rows=[cells(['压力','气体体积系数','偏差系数'],1),cells(['MPa','×10-3','Z'],2),cells(['1','4.125','1.025'],3)]
    record={'id':'r','report_id':'p','record_type':'气体实验'};report={'report_type':'类型'}
    def norm(label,raw,col):
        value={'id':col,'record_id':'r','field_key':'old'+str(col),'raw_name':label,'raw_value':raw,'value_type':'number','unit':'','source_id':'s'+str(col)}
        cache={'tables':{'t':rows},'evidence':{'p|s'+str(col):{'status':'original_cell_match','text':raw,'location':{'row':3,'column':col},'table_ref':'t'}}}
        return normalize_one(value,record,report,{'label':label},cache)
    scaled=norm('气体体积系数','4.125',2);assert scaled['value_status']=='unit_unresolved'
    dimensionless=norm('偏差系数','1.025',3);assert dimensionless['value_status']=='valid' and eligible(SimpleNamespace(**dimensionless))
