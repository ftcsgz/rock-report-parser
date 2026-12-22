import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete,select
from app.api import app
from app.config import get_settings
from app.db import session_scope
from app.jobs import persist_result
from app.models import Report,Task,Record,FieldValue,QueryFieldValue,Source,Detail
from tests.fixture_sources import write_source

pytestmark = pytest.mark.mysql

client=TestClient(app)

@pytest.fixture
def reports():
    assert get_settings()['mysql']['database'].startswith('rock_report_numeric_qa_')
    ids=[]
    def save(suffix,fields):
        rid,tid=str(uuid.uuid4()),str(uuid.uuid4());ids.append(rid)
        text='明确标注的统计测试来源 '+rid+'。真密度: 2 0 / 8~3 999；初始渗透率: 1'
        path,digest=write_source(rid,text)
        with session_scope() as s:
            s.add(Report(id=rid,file_name='合成统计夹具.docx',file_hash=digest,format='docx',stored_path=path));s.flush();s.add(Task(id=tid,report_id=rid,status='processing',stage='统计夹具'))
        result={'document':{'blocks':[{'id':'s','kind':'paragraph','text':text}]},'report_type':'stats_'+rid+suffix,'records':[{'id':'a','sample_no':'A','fields':fields,'details':[]}],'assets':[],'issues':[],'status':'success'}
        persist_result(rid,tid,result);return rid,tid,result
    yield save
    with session_scope() as s:
        records=select(Record.id).where(Record.report_id.in_(ids))
        for model in (QueryFieldValue,FieldValue,Detail):s.execute(delete(model).where(model.record_id.in_(records)))
        for model in (Record,Source,Task):s.execute(delete(model).where(model.report_id.in_(ids)))
        s.execute(delete(Report).where(Report.id.in_(ids)))

def field(raw,unit='g/cm³',key='true_density',label='真密度',typ='number'):
    return {'key':key,'label':label,'raw_name':label,'raw_value':raw,'value':None if raw=='/' else {'min':8,'max':3} if typ=='range' else float(raw),'value_type':typ,'unit':unit,'source_id':'s'}

def fields(kind):
    response=client.get('/api/fields',params={'report_type':kind});assert response.status_code==200,response.text
    return response.json()

def test_scoped_statistics_overlap_and_per_value_eligibility(reports):
    rid,tid,result=reports('A',[field('2'),field('0'),field('8~3','MPa',typ='range'),field('/','g/cm³',typ='null')])
    other=reports('B',[field('1','mD','initial_permeability','初始渗透率')])
    data=fields(result['report_type']);stats=data['statistics'];v=stats['values']
    assert v['numeric_candidates']==3 and v['reliable_numeric_values']==2 and v['restricted_numeric_candidates']==1
    assert v['restricted_values']==1 and v['missing_values']==1
    assert stats['reason_counts']['unit']['count']==stats['reason_counts']['parse']['count']==1
    assert stats['multi_reason_values']==1 and stats['affected']['records']==1
    assert stats['restricted_numeric_ratio']==pytest.approx(1/3)
    assert stats['catalog']['default_options']==data['catalog_summary']['regular_fields']
    keys={f['key'] for f in data['items']+data['review_items']};assert 'initial_permeability' not in keys
    normal=next(f for f in data['items'] if f['key']=='true_density')
    assert normal['quality_label']=='可用，部分值受限' and normal['reliable_numeric_count']==2

def test_reparse_refreshes_cached_statistics_without_accumulation(reports):
    rid,tid,result=reports('A',[field('2')]);before=fields(result['report_type'])['statistics']
    result['records'][0]['fields'].append(field('999','MPa'));persist_result(rid,tid,result)
    after=fields(result['report_type'])['statistics'];assert after['values']['projection_values']==before['values']['projection_values']+1
    assert after['values']['restricted_values']==1
    persist_result(rid,tid,result)
    again=fields(result['report_type'])['statistics'];assert again['values']==after['values']
