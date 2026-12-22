"""One public entry point for every supported report format."""
from pathlib import Path
from .readers import DocxReader, LegacyDocReader, PdfReader
from .extract import extract

class ReportParser:
    plugins={'.docx':DocxReader,'.doc':LegacyDocReader,'.pdf':PdfReader}
    def parse(self,path,output_dir,progress=None):
        path=Path(path);suffix=path.suffix.lower()
        def stage(s):
            if progress:progress(s)
        if path.name.startswith('~$'):raise ValueError('Word 临时锁文件不是报告')
        if suffix not in self.plugins:raise ValueError('不支持的文件格式：'+suffix)
        stage('读取文件')
        document,assets=self.plugins[suffix]().read(path,output_dir)
        stage('识别表格与抽取字段')
        result=extract(document,assets)
        stage('校验来源与关联')
        valid={b['id'] for b in document['blocks']}
        for record in result['records']:
            for field in record['fields']+[f for d in record['details'] for f in d['fields']]:
                if field['source_id'] not in valid:raise ValueError('内部校验失败：字段来源不存在')
        for asset in result['assets']:
            if asset['source_id'] not in valid:raise ValueError('内部校验失败：图片来源不存在')
        return result
