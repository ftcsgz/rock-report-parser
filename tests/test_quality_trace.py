import pytest
from fastapi.testclient import TestClient
from app.api import app
from tests.test_numeric_quality import sample
from tests.test_catalog_stats import reports as stats_reports,field
from app.jobs import persist_result
from app.db import session_scope
from app.models import Report
client=TestClient(app)
def post(path,body):
    r=client.post(path,json=body);assert r.status_code==200,r.text;return r.json()
@pytest.mark.mysql
def test_scopes_and_pagination(sample):
    scope={'report_type':sample[1],'fields':['true_density']}
    s=post('/api/query/quality',scope)['summary'];assert s['restricted_values']==5 and s['record_count']==4
    request={'report_type':sample[1],'filters':[{'field':'true_density','op':'gt','value':1},{'field':'sample_no','op':'eq','value':'NORMAL'}]}
    data=post('/api/query',request);q=data['quality_scopes'];assert data['total']==1 and q['type_fields']['restricted_values']==5 and q['matched_records']['restricted_values']==2
    empty=post('/api/query',request|{'filters':[{'field':'true_density','op':'gt','value':500}]});assert empty['total']==0 and empty['quality_scopes']['type_fields']['restricted_values']==5 and empty['quality_scopes']['matched_records']['restricted_values']==0
    a=post('/api/query',{'report_type':sample[1],'sort_by':'true_density','page_size':2});b=post('/api/query',{'report_type':sample[1],'sort_by':'true_density','page_size':2,'page':2});assert a['quality_scopes']==b['quality_scopes']
    pages=[post('/api/query/problems',scope|{'page_size':2,'page':p}) for p in (1,2,3)];assert all(p['total']==5 for p in pages) and len({i['id'] for p in pages for i in p['items']})==5
    matched=post('/api/query/problems',scope|{'scope':'matched_records','query':request});assert matched['total']==2 and all(i['sample_no']=='NORMAL' for i in matched['items'])
    item=matched['items'][0];assert item['normalized_value'] is None
    record=client.get('/api/records/'+item['record_id']).json();assert record['sample_no']=='NORMAL'
    assert client.get(f"/api/reports/{sample[0]}/sources/nonexistent").status_code==404
    assert client.post('/api/query/problems',json=scope|{'scope':'matched_records','query':{'report_type':'wrong'}}).status_code==422


@pytest.mark.mysql
def test_overlap_is_one_problem_and_detail_source_unavailability(stats_reports):
    rid,tid,result=stats_reports('detail',[field('2')])
    result['records'][0]['details']=[{'id':'point-a','label':'测点A','fields':[field('8~3','MPa',typ='range')]}]
    persist_result(rid,tid,result)
    data=post('/api/query/problems',{'report_type':result['report_type'],'fields':['true_density']})
    assert data['total']==1
    item=data['items'][0];assert len(item['reason_labels'])>=2 and item['detail_association']=='confirmed' and item['detail_local_id']=='point-a' and item['detail_label']=='测点A'
    record=client.get('/api/records/'+item['record_id']).json();assert record['details'][0]['id']=='point-a'
    with session_scope() as s:s.get(Report,rid).stored_path+='missing'
    source=client.get(f'/api/reports/{rid}/sources/s').json();assert source['original_available'] is False and source['text']
