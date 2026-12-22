"""Reader fidelity checks: original Word tokens and indexed chart caches."""
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from app.field_evidence import read_original, verify_source
from app.field_units import split_heading, unit_info
from app.parsing.readers import DocxReader, LegacyDocReader, NS, _chart_series, file_hash, text_of, store_doc_conversion


def conversion_fixture(tmp_path, text='明确标识的合成DOC转换夹具'):
    source=tmp_path/'synthetic-input.doc'
    source.write_bytes(bytes.fromhex('D0CF11E0A1B11AE1')+b'synthetic-doc-source-not-a-business-report')
    converted=tmp_path/'synthetic-converted.docx'
    with zipfile.ZipFile(converted,'w') as archive:
        archive.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr('word/document.xml',f'<w:document xmlns:w="{NS["w"]}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    return source,converted


def no_com(*args,**kwargs):
    raise AssertionError('A verified conversion must not request Word/WPS COM')


def test_verified_conversion_cache_reuses_exact_source_without_com_and_keeps_copy(tmp_path,monkeypatch):
    from app.parsing import readers
    source,converted=conversion_fixture(tmp_path)
    cache=tmp_path/'cache';before=file_hash(source)
    registered=store_doc_conversion(source,converted,cache_dir=cache,provenance={'verified_fixture':True})
    monkeypatch.setattr(readers.subprocess,'run',no_com)
    out=tmp_path/'read';document,_=LegacyDocReader(cache_dir=cache).read(source,out)
    assert file_hash(source)==file_hash(out/'input.doc')==before
    assert document['blocks'][0]['text']=='明确标识的合成DOC转换夹具'
    assert document['conversion']['cache_hit'] is True
    assert document['conversion']['converted_sha256']==file_hash(converted)
    assert registered['source_sha256']==before and registered['provenance']=={'verified_fixture':True}
    assert file_hash(out/'converted.docx')==file_hash(converted)


@pytest.mark.parametrize('corruption',['source_hash','output_hash','missing_tool','empty_tool','not_json','invalid_docx'])
def test_invalid_conversion_cache_is_rejected_and_native_error_is_not_exposed(tmp_path,monkeypatch,corruption):
    from app.parsing import readers
    import subprocess
    source,converted=conversion_fixture(tmp_path);cache=tmp_path/'cache'
    registered=store_doc_conversion(source,converted,cache_dir=cache)
    manifest=Path(registered['manifest_path']);payload=json.loads(manifest.read_text(encoding='utf-8'))
    if corruption=='source_hash':payload['source_sha256']='0'*64
    elif corruption=='output_hash':payload['converted_sha256']='0'*64
    elif corruption=='missing_tool':payload.pop('tool')
    elif corruption=='empty_tool':payload['tool']=''
    elif corruption=='invalid_docx':
        Path(registered['path']).write_bytes(b'broken Word output')
        payload['converted_sha256']=file_hash(registered['path'])
    manifest.write_text('not json' if corruption=='not_json' else json.dumps(payload),encoding='utf-8')
    calls=[]
    def failed(command,**kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command,1,stdout=b'private document text',stderr='mock-directory/mock-name.doc COMException 私密'.encode('gbk'))
    monkeypatch.setattr(readers.subprocess,'run',failed)
    with pytest.raises(ValueError) as error:
        LegacyDocReader(cache_dir=cache).read(source,tmp_path/'read')
    assert len(calls)==1
    assert '旧版 DOC 转换失败' in str(error.value)
    for private in ('private','mock-name','COMException','�','mock-directory'):
        assert private not in str(error.value)
    assert manifest.exists(),'Invalid evidence is retained rather than deleted'


def test_cache_never_crosses_original_hash_even_for_identically_named_docs(tmp_path,monkeypatch):
    from app.parsing import readers
    import subprocess
    source,converted=conversion_fixture(tmp_path);cache=tmp_path/'cache'
    store_doc_conversion(source,converted,cache_dir=cache)
    source.write_bytes(source.read_bytes()+b'a different synthetic original')
    monkeypatch.setattr(readers.subprocess,'run',lambda command,**kwargs:subprocess.CompletedProcess(command,1,stderr=b'failure'))
    with pytest.raises(ValueError,match='旧版 DOC 转换失败'):
        LegacyDocReader(cache_dir=cache).read(source,tmp_path/'read')


def test_unverified_task_output_is_preserved_and_replaced_only_by_verified_cache(tmp_path,monkeypatch):
    from app.parsing import readers
    source,converted=conversion_fixture(tmp_path);cache=tmp_path/'cache'
    store_doc_conversion(source,converted,cache_dir=cache)
    out=tmp_path/'read';out.mkdir()
    (out/'converted.docx').write_bytes(b'unverified previous result')
    (out/'input.doc').write_bytes(b'different original copy')
    monkeypatch.setattr(readers.subprocess,'run',no_com)
    document,_=LegacyDocReader(cache_dir=cache).read(source,out)
    assert document['conversion']['cache_hit']
    assert [path.read_bytes() for path in out.glob('converted.unverified-*.docx')]==[b'unverified previous result']
    assert [path.read_bytes() for path in out.glob('input.unverified-*.doc')]==[b'different original copy']
    assert file_hash(out/'converted.docx')==file_hash(converted)
    # A valid task-local manifest can be reused independently of the shared cache.
    LegacyDocReader(cache_dir=tmp_path/'empty-cache').read(source,out)


def test_successful_conversion_is_hash_bound_and_registered_for_later_tasks(tmp_path,monkeypatch):
    from app.parsing import readers
    import subprocess,shutil
    source,converted=conversion_fixture(tmp_path);before=file_hash(source);cache=tmp_path/'cache'
    def success(command,**kwargs):
        assert command[command.index('-Source')+1]!=str(source)
        shutil.copy2(converted,command[command.index('-Destination')+1])
        return subprocess.CompletedProcess(command,0,stdout=b'CONVERTED',stderr=b'')
    monkeypatch.setattr(readers.subprocess,'run',success)
    first,_=LegacyDocReader(cache_dir=cache).read(source,tmp_path/'task-1')
    assert first['conversion']['cache_hit'] is False
    assert file_hash(source)==before
    monkeypatch.setattr(readers.subprocess,'run',no_com)
    second,_=LegacyDocReader(cache_dir=cache).read(source,tmp_path/'task-2')
    assert second['conversion']['cache_hit'] is True
    assert first['blocks']==second['blocks']


@pytest.mark.parametrize('failure',['timeout','start_error','invalid_output','source_changed'])
def test_conversion_failure_never_registers_unverified_output(tmp_path,monkeypatch,failure):
    from app.parsing import readers
    import subprocess,shutil
    source,converted=conversion_fixture(tmp_path);cache=tmp_path/'cache'
    def convert(command,**kwargs):
        if failure=='timeout':raise subprocess.TimeoutExpired(command,180,stderr=b'mock-directory/mock-name')
        if failure=='start_error':raise OSError('private local path')
        destination=Path(command[command.index('-Destination')+1])
        if failure=='invalid_output':destination.write_bytes(b'not a zip')
        else:
            shutil.copy2(converted,destination)
            source.write_bytes(source.read_bytes()+b'changed-during-conversion')
        return subprocess.CompletedProcess(command,0,stdout=b'',stderr=b'')
    monkeypatch.setattr(readers.subprocess,'run',convert)
    with pytest.raises(ValueError) as error:
        LegacyDocReader(cache_dir=cache).read(source,tmp_path/'read')
    assert not list(cache.rglob('manifest.json'))
    assert 'private' not in str(error.value) and 'mock-name' not in str(error.value)


def test_register_rejects_invalid_zip_and_preserves_corrupt_cache_entries(tmp_path):
    source,converted=conversion_fixture(tmp_path);cache=tmp_path/'cache'
    registered=store_doc_conversion(source,converted,cache_dir=cache)
    corrupt=Path(registered['path']);corrupt.write_bytes(b'preserved corrupt artifact')
    repaired=store_doc_conversion(source,converted,cache_dir=cache)
    assert repaired['path']!=registered['path'] and corrupt.read_bytes()==b'preserved corrupt artifact'
    assert file_hash(repaired['path'])==file_hash(converted)
    converted.write_bytes(b'not-docx')
    with pytest.raises(ValueError,match='不是有效的 DOCX'):
        store_doc_conversion(source,converted,cache_dir=cache)


def test_word_tokens_stay_in_order_and_unknown_symbols_leave_evidence():
    node = ET.fromstring(f'''<w:p xmlns:w="{NS['w']}">
      <w:r><w:t>84.0</w:t><w:tab/><w:sym w:font="Symbol" w:char="F06D"/>
      <w:t>m</w:t><w:br/><w:t>15.0 mPa</w:t>
      <w:sym w:font="Symbol" w:char="F0D7"/><w:t>s</w:t><w:cr/>
      <w:sym w:font="Wingdings" w:char="F06D"/><w:t> / </w:t>
      <w:sym w:font="Symbol" w:char="F099"/></w:r></w:p>''')
    assert text_of(node) == '84.0\tμm\n15.0 mPa×s\n[w:sym font=Wingdings char=F06D] / [w:sym font=Symbol char=F099]'


def test_textbox_and_nested_table_text_occurs_once_without_new_sources(tmp_path):
    xml = f'''<w:document xmlns:w="{NS['w']}"><w:body><w:tbl><w:tr><w:tc>
      <w:p><w:r><w:t>外层84.0</w:t><w:pict><w:txbxContent>
        <w:p><w:r><w:t>文本框15.0</w:t></w:r></w:p>
      </w:txbxContent></w:pict><w:t>末尾</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>内表0.00</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    </w:tc></w:tr></w:tbl></w:body></w:document>'''
    path = tmp_path / 'synthetic-token-fidelity.docx'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('word/document.xml', xml)
    document, _ = DocxReader().read(path, tmp_path / 'out')
    assert [(b['id'], b['kind']) for b in document['blocks']] == [
        ('s000001', 'table'), ('s000002', 'cell'),
        ('s000003', 'table'), ('s000004', 'cell')]
    outer, inner = [b for b in document['blocks'] if b['kind'] == 'cell']
    assert outer['text'] == '外层84.0\n文本框15.0\n末尾'
    assert inner['text'] == '内表0.00'
    assert '内表' not in outer['text']
    evidence = read_original(path)
    for cell in (outer, inner):
        assert verify_source(evidence, cell['location'], cell['text']) == 'original_cell_match'


def chart_series(xpoints, ypoints, kind='xVal', xcount=None, ycount=None):
    c = '{' + NS['c'] + '}'
    chart = ET.Element(c + 'chart')
    ser = ET.SubElement(chart, c + 'ser')
    for tag, points, count in [(kind, xpoints, xcount), ('yVal', ypoints, ycount)]:
        axis = ET.SubElement(ser, c + tag)
        cache = ET.SubElement(axis, c + ('strCache' if tag == 'cat' else 'numCache'))
        if count is not None:
            ET.SubElement(cache, c + 'ptCount', {'val': str(count)})
        for idx, value in points:
            point = ET.SubElement(cache, c + 'pt', {} if idx is None else {'idx': str(idx)})
            if value is not None:
                ET.SubElement(point, c + 'v').text = str(value)
    return _chart_series(chart)[0]


def test_numeric_cache_pairs_by_original_index_without_changing_raw_precision():
    series = chart_series([(7, '2.00'), (3, '0.00')], [(3, '15.0'), (7, '84.0')])
    assert series['x_kind'] == 'numeric' and series['pairable']
    assert series['x'] == [0.0, 2.0] and series['y'] == [15.0, 84.0]
    assert series['points'] == [{'idx': '3', 'x': 0.0, 'y': 15.0}, {'idx': '7', 'x': 2.0, 'y': 84.0}]
    assert series['x_points'][1]['raw_value'] == '2.00'
    assert series['y_points'][0]['raw_value'] == '15.0'


@pytest.mark.parametrize('xp,yp,xcount,reason', [
    ([(0, 1)], [(0, 2), (1, 3)], None, 'cache_index_mismatch'),
    ([(0, 1), (2, 3)], [(0, 2), (1, 3)], None, 'cache_index_mismatch'),
    ([(0, 1), (0, 2)], [(0, 2), (1, 3)], None, 'invalid_index'),
    ([(None, 1)], [(0, 2)], None, 'invalid_index'),
    ([('bad', 1)], [(0, 2)], None, 'invalid_index'),
    ([], [(0, 2)], None, 'missing_axis'),
    ([(0, 1)], [(0, None)], None, 'invalid_numeric'),
    ([(0, 'NaN')], [(0, 2)], None, 'invalid_numeric'),
    ([(0, 1)], [(0, 'Infinity')], None, 'invalid_numeric'),
    ([(2, 1)], [(2, 2)], 2, 'cache_count_mismatch'),
])
def test_ambiguous_numeric_caches_are_preserved_but_not_paired(xp, yp, xcount, reason):
    series = chart_series(xp, yp, xcount=xcount)
    assert not series['pairable'] and series['pairing_reason'] == reason
    assert not series['points']
    assert len(series['x_points']) == len(xp) and len(series['y_points']) == len(yp)


def test_category_axis_keeps_explicit_labels_including_numeric_looking_labels():
    series = chart_series([(0, '干样'), (1, '1.00')], [(0, 2), (1, 3)], kind='cat')
    assert series['x_kind'] == 'category' and series['pairable']
    assert [p['x'] for p in series['points']] == ['干样', '1.00']
    assert chart_series([(0, '')], [(0, 2)], kind='cat')['pairing_reason'] == 'missing_category'


def test_matching_sparse_cache_indices_do_not_turn_blank_positions_into_points():
    series = chart_series([(0, 1), (3, 2)], [(0, 10), (3, 20)], xcount=5, ycount=5)
    assert series['pairable']
    assert [p['idx'] for p in series['points']] == ['0', '3']
    assert series['x_count'] == series['y_count'] == '5'


def test_verified_viscosity_aliases_do_not_infer_other_unit_scales():
    assert unit_info('mPa×s') == ('dynamic_viscosity', 'mPa·s', 1.0)
    assert unit_info('mPa·s') == unit_info('mPa×s')
    assert split_heading('饱和水粘度(mPa×s)') == ('饱和水粘度', 'mPa×s')
    assert unit_info('MPa×s')[0].startswith('unknown:')
    assert unit_info('mPa×10^3s')[0].startswith('unknown:')
