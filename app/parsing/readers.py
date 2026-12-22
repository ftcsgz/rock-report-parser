"""Format readers. These preserve source structure; business extraction lives elsewhere."""
from __future__ import annotations
import hashlib
import json
import math
import posixpath
import subprocess
import shutil
import zipfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
      'a':'http://schemas.openxmlformats.org/drawingml/2006/main',
      'c':'http://schemas.openxmlformats.org/drawingml/2006/chart',
      'v':'urn:schemas-microsoft-com:vml'}
W= '{'+NS['w']+'}'
R= '{'+NS['r']+'}'

def text_of(node):
    """Read visible Word tokens once, in XML order (including text boxes).

    Symbol's private-use codes are font glyphs, not Unicode code points. Only
    the two mappings verified against the source reports are translated.
    """
    symbols={('symbol','F06D'):'μ',('symbol','F0D7'):'×'}
    parts=[]
    def walk(element):
        tag=element.tag
        if tag==W+'p' and parts and not parts[-1].endswith('\n'):
            parts.append('\n')
        if tag==W+'t': parts.append(element.text or '')
        elif tag==W+'sym':
            font=element.get(W+'font','');code=element.get(W+'char','')
            parts.append(symbols.get((font.casefold(),code.upper()),f'[w:sym font={font} char={code}]'))
        elif tag==W+'tab': parts.append('\t')
        elif tag in (W+'br',W+'cr'): parts.append('\n')
        for child in element: walk(child)
        if tag==W+'p': parts.append('\n')
    walk(node)
    return ''.join(parts).strip()

def _chart_value(raw):
    try:
        value=float(raw)
        return value if math.isfinite(value) else raw
    except (TypeError,ValueError): return raw

def _chart_series(chart):
    """Keep cache evidence and require a complete index match before plotting."""
    series=[]
    for ser in chart.findall('.//c:ser',NS):
        item={'name':' '.join(t.text or '' for t in ser.findall('./c:tx//c:v',NS)),
              'x_kind':'missing','x_points':[],'y_points':[],'pairable':False,'points':[]}
        counts={}
        for key,tags in [('x',['xVal','cat']),('y',['yVal','val'])]:
            for tag in tags:
                axis=ser.find('c:'+tag,NS)
                if axis is None: continue
                values=axis.findall('.//c:pt',NS)
                # An explicit but empty numeric axis must not fall back to cat.
                if key=='x': item['x_kind']='numeric' if tag=='xVal' else 'category'
                item[key+'_source']=tag
                count=axis.find('.//c:ptCount',NS)
                counts[key]=count.get('val') if count is not None else None
                item[key+'_count']=counts[key]
                points=[]
                for pt in values:
                    value=pt.find('c:v',NS);raw=value.text if value is not None else None
                    points.append({'idx':pt.get('idx'),'value':raw if key=='x' and tag=='cat' else _chart_value(raw),'raw_value':raw})
                def order(point):
                    idx=point['idx']
                    return (0,int(idx)) if idx is not None and idx.isdecimal() else (1,0)
                points.sort(key=order)
                item[key+'_points']=points
                # Preserve the old x/y shape for saved payload consumers. Exact
                # category labels and original precision remain in *_points.
                item[key]=[_chart_value(p['raw_value']) for p in points]
                break
        xp=item['x_points'];yp=item['y_points'];reason='ok'
        if not xp or not yp: reason='missing_axis'
        elif any(p['idx'] is None or not p['idx'].isdecimal() for p in xp+yp): reason='invalid_index'
        else:
            xi=[int(p['idx']) for p in xp];yi=[int(p['idx']) for p in yp]
            if len(set(xi))!=len(xi) or len(set(yi))!=len(yi): reason='invalid_index'
            elif xi!=yi: reason='cache_index_mismatch'
            # ptCount is the source range length: matching sparse caches may
            # legitimately omit the same blank positions on both axes.
            elif any(count is not None and (not count.isdecimal() or any(int(p['idx'])>=int(count) for p in item[key+'_points'])) for key,count in counts.items()): reason='cache_count_mismatch'
            elif any(not isinstance(p['value'],(int,float)) for p in yp): reason='invalid_numeric'
            elif item['x_kind']=='numeric' and any(not isinstance(p['value'],(int,float)) for p in xp): reason='invalid_numeric'
            elif item['x_kind']=='category' and any(p['value'] is None or not str(p['value']).strip() for p in xp): reason='missing_category'
        item['pairing_reason']=reason;item['pairable']=reason=='ok'
        if item['pairable']:
            item['points']=[{'idx':x['idx'],'x':x['value'],'y':y['value']} for x,y in zip(xp,yp)]
        series.append(item)
    return series

def file_hash(path):
    digest=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()

class DocxReader:
    def read(self,path,output_dir):
        output_dir=Path(output_dir); output_dir.mkdir(parents=True,exist_ok=True)
        assets_dir=output_dir/'assets'; assets_dir.mkdir(exist_ok=True)
        doc={'id':file_hash(path)[:24],'file_name':Path(path).name,'format':'docx','blocks':[],'warnings':[]}
        assets=[]; counter=0; table_count=0
        def block(kind,text,location,**kw):
            nonlocal counter
            counter+=1
            b={'id':f's{counter:06d}','kind':kind,'text':text,'location':location,**kw}
            doc['blocks'].append(b); return b
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist())>3*1024**3: raise ValueError('解压后文档过大（超过3GB）')
            names=set(z.namelist())
            parts=['word/document.xml']+sorted(n for n in names if n.startswith(('word/header','word/footer')) and n.endswith('.xml'))
            for part in parts:
                root=ET.fromstring(z.read(part)); rels={}
                rp=posixpath.join(posixpath.dirname(part),'_rels',posixpath.basename(part)+'.rels')
                if rp in names:
                    for rel in ET.fromstring(z.read(rp)):
                        if rel.get('TargetMode')!='External':
                            rels[rel.get('Id')]=posixpath.normpath(posixpath.join(posixpath.dirname(part),rel.get('Target','')))
                def media(node,source,loc):
                    refs=[]
                    for n in node.iter():
                        if n.tag=='{'+NS['a']+'}blip': refs.append(('image',n.get(R+'embed')))
                        elif n.tag=='{'+NS['v']+'}imagedata': refs.append(('image',n.get(R+'id')))
                        elif n.tag=='{'+NS['c']+'}chart': refs.append(('chart',n.get(R+'id')))
                    seen=set()
                    for kind,rid in refs:
                        target=rels.get(rid)
                        if not target or target not in names or (kind,rid) in seen: continue
                        seen.add((kind,rid))
                        aid=f'a{len(assets)+1:05d}'
                        suffix=Path(target).suffix.lower(); dest=assets_dir/(aid+suffix)
                        dest.write_bytes(z.read(target))
                        mb=block(kind,'',dict(loc,relationship=rid,package_part=target),parent_id=source['id'])
                        asset={'id':aid,'kind':kind,'path':str(dest.resolve()),'caption':'','source_id':mb['id'],'record_ids':[],'parent_source_id':source['id'],'package_part':target}
                        if kind=='chart':
                            chart=ET.fromstring(z.read(target)); series=_chart_series(chart)
                            asset['series']=series
                            asset['caption']=' '.join(t.text or '' for t in chart.findall('.//c:title//a:t',NS))
                            if not any(s.get('y') for s in series): doc['warnings'].append('原生图表无可读取的数值缓存：'+target)
                        assets.append(asset)
                def walk(container,base):
                    nonlocal table_count
                    for child in container:
                        if child.tag==W+'p':
                            b=block('paragraph',text_of(child),dict(base,paragraph=counter+1))
                            style=child.find('w:pPr/w:pStyle',NS)
                            if style is not None: b['style']=style.get(W+'val')
                            media(child,b,b['location'])
                        elif child.tag==W+'tbl':
                            table_count+=1; tn=table_count
                            tb=block('table','',dict(base,table=tn),rows=[])
                            previous={}
                            for ri,tr in enumerate(child.findall('w:tr',NS),1):
                                row=[]; col=1
                                before=tr.find('w:trPr/w:gridBefore',NS)
                                if before is not None: col+=int(before.get(W+'val','0'))
                                for tc in tr.findall('w:tc',NS):
                                    span=tc.find('w:tcPr/w:gridSpan',NS); width=int(span.get(W+'val','1')) if span is not None else 1
                                    vm=tc.find('w:tcPr/w:vMerge',NS); merge=vm.get(W+'val','continue') if vm is not None else None
                                    loc=dict(base,table=tn,row=ri,column=col)
                                    direct='\n'.join(text_of(p) for p in tc.findall('w:p',NS)).strip()
                                    cb=block('cell',direct,loc,parent_id=tb['id'],rowspan=None,colspan=width,vertical_merge=merge)
                                    if merge=='continue' and col in previous: cb['merge_origin']=previous[col]
                                    elif merge=='restart':
                                        for c in range(col,col+width): previous[c]=cb['id']
                                    else:
                                        for c in range(col,col+width): previous.pop(c,None)
                                    cell={'id':cb['id'],'text':direct,'row':ri,'column':col,'colspan':width,'vertical_merge':merge,'merge_origin':cb.get('merge_origin')}
                                    row.append(cell)
                                    for p in tc.findall('w:p',NS): media(p,cb,loc)
                                    nested=tc.findall('w:tbl',NS)
                                    for nt in nested:
                                        holder=ET.Element('holder');holder.append(nt);walk(holder,dict(loc,parent_cell=cb['id']))
                                    col+=width
                                tb['rows'].append(row)
                            tb['text']='\n'.join(' | '.join(c['text'] for c in row) for row in tb['rows'])
                body=root.find('w:body',NS)
                walk(body if body is not None else root,{'part':part,'section':'正文' if part.endswith('document.xml') else ('页眉' if 'header' in part else '页脚')})
        by_id={b['id']:b for b in doc['blocks']}
        for asset in assets:
            if asset['kind']!='image': continue
            parent=by_id[asset['parent_source_id']]; loc=parent['location']
            if parent['kind']=='cell':
                table=by_id.get(parent.get('parent_id'))
                if table:
                    # Captions in the same cell, or directly below at the same grid column.
                    if parent['text'] and len(parent['text'])<700: asset['caption']=parent['text'];asset['caption_source_id']=parent['id']
                    if not asset['caption']:
                        nextrow=next((row for row in table['rows'] if row and row[0]['row']==loc['row']+1),[])
                        candidate=next((c for c in nextrow if c['column']==loc['column']),None)
                        if candidate and candidate['text'] and len(candidate['text'])<700 and not any(a['parent_source_id']==candidate['id'] for a in assets): asset['caption']=candidate['text'];asset['caption_source_id']=candidate['id']
            else:
                idx=doc['blocks'].index(parent)
                following=next((b for b in doc['blocks'][idx+1:idx+5] if b['kind']=='paragraph' and b['text']),None)
                if following and (following['text'].startswith(('图','照片','Fig')) or ('曲线' in following['text'] and len(following['text'])<70)): asset['caption']=following['text'];asset['caption_source_id']=following['id']
        return doc,assets

def _doc_cache_root(cache_dir=None):
    if cache_dir is not None:
        return Path(cache_dir)
    from app.config import DATA_DIR
    return DATA_DIR/'doc_conversion_cache'


def _valid_converted_docx(path):
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > 3*1024**3:
                return False
            if not {'[Content_Types].xml', 'word/document.xml'}.issubset(archive.namelist()):
                return False
            if archive.testzip() is not None:
                return False
            return ET.fromstring(archive.read('word/document.xml')).tag == W+'document'
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, ET.ParseError):
        return False


def _verified_doc_conversion(converted, manifest_path, source_sha256):
    try:
        manifest=json.loads(Path(manifest_path).read_text(encoding='utf-8'))
        if (manifest.get('version') != 1 or manifest.get('source_sha256') != source_sha256
                or manifest.get('source_read_only') is not True
                or not isinstance(manifest.get('tool'),str) or not manifest['tool'].strip()
                or manifest.get('converted_sha256') != file_hash(converted)
                or not _valid_converted_docx(converted)):
            return None
        return manifest
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def store_doc_conversion(source, converted, *, cache_dir=None, tool='本机 Word/WPS COM', provenance=None):
    """Register an explicitly verified conversion; no existing artifact is overwritten.

    A historical conversion must be checked against its original copy and saved
    evidence by the caller before registration. Runtime-created conversions are
    registered only after the read-only input hash and output package checks.
    """
    source_sha256=file_hash(source);converted=Path(converted)
    if not _valid_converted_docx(converted):
        raise ValueError('DOC 转换结果不是有效的 DOCX，未登记转换缓存。')
    converted_sha256=file_hash(converted)
    entry=_doc_cache_root(cache_dir)/source_sha256/converted_sha256
    if entry.exists():
        existing=_verified_doc_conversion(entry/'converted.docx',entry/'manifest.json',source_sha256)
        if existing:
            return {'path':str((entry/'converted.docx').resolve()),'manifest_path':str((entry/'manifest.json').resolve()),**existing}
        # Keep corrupt/incomplete entries as evidence, never overwrite them.
        entry=entry.with_name(entry.name+'-'+uuid.uuid4().hex)
    entry.mkdir(parents=True,exist_ok=False)
    target=entry/'converted.docx';shutil.copy2(converted,target)
    if file_hash(source) != source_sha256 or file_hash(target) != converted_sha256:
        raise ValueError('DOC 转换来源或输出在登记时发生变化，未登记转换缓存。')
    manifest={'version':1,'source_sha256':source_sha256,'converted_sha256':converted_sha256,
              'source_read_only':True,'tool':tool,'created_at':datetime.now(timezone.utc).isoformat()}
    if provenance is not None:
        manifest['provenance']=provenance
    manifest_path=entry/'manifest.json'
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return {'path':str(target.resolve()),'manifest_path':str(manifest_path.resolve()),**manifest}


def _cached_doc_conversion(source_sha256, cache_dir=None):
    root=_doc_cache_root(cache_dir)/source_sha256
    if root.is_dir():
        for entry in sorted(root.iterdir()):
            if not entry.is_dir():
                continue
            manifest=_verified_doc_conversion(entry/'converted.docx',entry/'manifest.json',source_sha256)
            if manifest:
                return entry/'converted.docx',manifest
    return None


def _preserve_conversion_file(path):
    if path.exists():
        path.rename(path.with_name(path.stem+'.unverified-'+uuid.uuid4().hex+path.suffix))


class LegacyDocReader:
    def __init__(self, cache_dir=None):
        self.cache_dir=cache_dir

    def read(self,path,output_dir):
        path=Path(path);source_sha256=file_hash(path)
        output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
        converted=output_dir/'converted.docx';manifest_path=output_dir/'converted.manifest.json'
        copied=output_dir/'input.doc'
        if copied.exists() and file_hash(copied) != source_sha256:
            _preserve_conversion_file(copied)
        if not copied.exists():
            shutil.copy2(path,copied)
        if file_hash(copied) != source_sha256:
            raise ValueError('DOC 只读副本校验失败，未进行转换；原文件未修改。')
        manifest=_verified_doc_conversion(converted,manifest_path,source_sha256)
        cache_hit=False
        if manifest is None:
            _preserve_conversion_file(converted);_preserve_conversion_file(manifest_path)
            cached=_cached_doc_conversion(source_sha256,self.cache_dir)
            if cached:
                cached_path,manifest=cached;shutil.copy2(cached_path,converted);cache_hit=True
            else:
                script=Path(__file__).with_name('convert_word.ps1')
                pending=output_dir/('conversion-'+uuid.uuid4().hex+'.docx')
                try:
                    process=subprocess.run(['powershell','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(script),'-Source',str(copied.resolve()),'-Destination',str(pending.resolve())],capture_output=True,timeout=180)
                except subprocess.TimeoutExpired:
                    raise ValueError('旧版 DOC 转换超时：Word/WPS 自动转换未完成；原文件未修改。可重试或上传另存为的 DOCX 副本。') from None
                except OSError:
                    raise ValueError('旧版 DOC 转换无法启动：本机 PowerShell 或 Word/WPS 转换环境不可用；原文件未修改。') from None
                if process.returncode:
                    # Never expose native stderr: it may contain local paths,
                    # private document text, ANSI Chinese, or COM stack traces.
                    raise ValueError('旧版 DOC 转换失败：本机 Word/WPS 自动转换未完成；原文件未修改。可重试或上传另存为的 DOCX 副本。')
                if not _valid_converted_docx(pending):
                    raise ValueError('旧版 DOC 转换结果不是有效的 DOCX，未用于解析；原文件未修改。')
                if file_hash(path) != source_sha256 or file_hash(copied) != source_sha256:
                    raise ValueError('DOC 来源在转换过程中发生变化，未使用转换结果；原文件未修改。')
                pending.rename(converted)
                registered=store_doc_conversion(path,converted,cache_dir=self.cache_dir)
                manifest={key:value for key,value in registered.items() if key not in ('path','manifest_path')}
            manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        if (file_hash(path) != source_sha256
                or _verified_doc_conversion(converted,manifest_path,source_sha256) is None):
            raise ValueError('DOC 转换来源或输出校验失败，未用于解析；原文件未修改。')
        doc,assets=DocxReader().read(converted,output_dir)
        doc.update(file_name=path.name,format='doc',id=source_sha256[:24],conversion={
            'tool':manifest['tool'],'path':str(converted.resolve()),'source_sha256':source_sha256,
            'converted_sha256':manifest['converted_sha256'],'source_read_only':True,'cache_hit':cache_hit})
        return doc,assets

class PdfReader:
    def read(self,path,output_dir):
        import pymupdf as fitz
        from app.pdf_evidence import PDF_LOCK, page_part, table_rows
        output_dir=Path(output_dir);(output_dir/'assets').mkdir(parents=True,exist_ok=True)
        doc={'id':file_hash(path)[:24],'file_name':Path(path).name,'format':'pdf','blocks':[],'warnings':[]};assets=[]
        def add(kind,text,loc,**kw):
            b={'id':f's{len(doc["blocks"])+1:06d}','kind':kind,'text':text,'location':loc,**kw};doc['blocks'].append(b);return b
        with PDF_LOCK, fitz.open(path) as pdf:
            if pdf.is_encrypted: raise ValueError('PDF 已加密，需要未加密的报告副本')
            for pi,page in enumerate(pdf,1):
                if not page.get_text().strip(): doc['warnings'].append(f'第{pi}页无文本层；扫描页需要 OCR，当前未提取文字')
                tables=page.find_tables()
                table_boxes=[];events=[]
                for ti,table in enumerate(tables.tables,1):
                    table_boxes.append(fitz.Rect(table.bbox));events.append((table.bbox[1],table.bbox[0],'table',(ti,table)))
                for x0,y0,x1,y1,text,*_ in page.get_text('blocks',sort=True):
                    rect=fitz.Rect(x0,y0,x1,y1)
                    if any(box.contains(rect) for box in table_boxes): continue
                    events.append((y0,x0,'paragraph',(text.strip(),[x0,y0,x1,y1])))
                for im in page.get_images(full=True):
                    xref=im[0]
                    for rect in page.get_image_rects(xref):events.append((rect.y0,rect.x0,'image',(xref,list(rect))))
                for _,__,kind,payload in sorted(events,key=lambda e:(e[0],e[1])):
                    if kind=='table':
                        ti,table=payload
                        ref={'part':page_part(pi),'page':pi,'table':ti}
                        rows=list(table_rows(table))
                        tb=add('table','',{**ref,'bbox':list(table.bbox)},rows=rows)
                        for row in rows:
                            for cell in row:
                                loc={**ref,'row':cell['row'],'column':cell['column'],'bbox':cell.pop('bbox')}
                                cell['id']=add('cell',cell['text'],loc,parent_id=tb['id'])['id']
                        tb['text']='\n'.join(' | '.join(c['text'] for c in row) for row in rows)
                    elif kind=='paragraph':
                        text,bbox=payload;add('paragraph',text,{'page':pi,'bbox':bbox})
                    else:
                        xref,bbox=payload;info=pdf.extract_image(xref);aid=f'a{len(assets)+1:05d}';dest=output_dir/'assets'/(aid+'.'+info['ext']);dest.write_bytes(info['image'])
                        b=add('image','',{'page':pi,'xref':xref,'bbox':bbox});assets.append({'id':aid,'kind':'image','path':str(dest.resolve()),'caption':'','source_id':b['id'],'record_ids':[]})
        if not any(b['text'] for b in doc['blocks']): raise ValueError('扫描 PDF 无可读文本层，当前未配置 OCR；未标记成功')
        return doc,assets
