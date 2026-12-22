# 解析流程与验证边界

解析在本机按规则完成，不使用 AI、付费接口或 OCR。支持 DOCX、旧版 DOC 和带文本层的 PDF。文件可读取、能找到原文、数据可比较是三项不同的检查。

## 用合成报告复现

在项目根目录激活已安装依赖的虚拟环境，运行以下命令。生成器只写本机合成样例，无需启动网站或连接 MySQL。

```powershell
python scripts/create_demo.py
python -m pytest -q tests/test_demo.py tests/test_table_segments.py tests/test_pdf_evidence.py
```

| 默认输出 | 检查重点 |
|---|---|
| `data/demo/01-mixed.docx` | 同一物理表内先列密度，再换表头列孔隙度、渗透率。检查后半段的字段和单位。 |
| `data/demo/02-separate.docx` | 相同数据分成两张表。按样品对照两份 Word 的名称、数值、单位和来源。 |
| `data/demo/03-density.pdf` | 文本层密度表。核对页码、单元格位置、样品和原单位。 |

如需单独调用解析器，可在生成样例后运行以下 Python 代码。输出目录用于保存派生文件。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from app.parsing import ReportParser

with TemporaryDirectory() as output:
    result = ReportParser().parse(Path("data/demo/01-mixed.docx"), Path(output))
    print(result["status"], len(result["records"]), len(result["issues"]))
```

示例和测试仅使用合成材料。请勿提交真实报告、样品或井号清单、原文片段、真实数据截图、导出表、转换副本、数据库、验收快照或本机配置。

## 从输入到检测记录

[ReportParser](../app/parsing/__init__.py) 的入口是 `parse(path, output_dir, progress=None)`。回调依次提供读取文件、识别表格与抽取字段、校验来源与关联等实际阶段。读取器由扩展名选择。遇到 Word 临时锁文件、不支持的格式或不可读文件时抛出异常。

1. [格式读取器](../app/parsing/readers.py) 建立文档块并保存媒体。每个块都有报告内的 `id`、`kind`、`text` 和 `location`。原文、业务字段与展示分组分别保留。
2. [抽取器](../app/parsing/extract.py) 识别报告标题、样品卡、实验段、测点与共享说明。依据正文确定检测实例和归属，文件名只作文件信息。重复实验保留在 `details`，组合样品可记录成员编号。无法唯一归属的内容保留在适当的共享、报告或未决范围。
3. 解析器验证主字段、明细字段和媒体的 `source_id` 均能定位到文档块。结果包含 `document`、`report_type`、`records`、`assets`、`issues`、`summaries`、`content_groups` 和 `status`。存在检查项时返回 `partial`，包括读到正文但未可靠识别检测记录的情形。
4. 网站另由 [jobs.py](../app/jobs.py) 持久化结果，并生成用于检索的规范字段与数值质量信息。单独调用解析器不会执行数据库查询投影。任务状态与前台三态展示的关系见[接口约定](api-contract.md)。

## Word 表格和媒体

DOCX 按 XML 顺序读取正文、表格、嵌套表格、文本框、页眉和页脚中的可见内容。定位使用文档部件、表号、行列等可得信息，不推算 Word 页码。已核实的 Symbol 字形可还原为 μ、×，其余保留原始字形标记。图表仅使用能按索引配对的缓存数据，不从图片像素反推测量值。

旧版 DOC 先校验原件和副本的哈希，优先复用通过核验的 DOCX 转换结果。首次转换依赖 Windows PowerShell 和本机可用的 Word 或 WPS 自动化环境。转换超时、文件无效或来源不符时停止，保留原件。也可另存 DOCX 副本后上传。

[表格分段规则](../app/parsing/table_segments.py) 与抽取器共同处理以下情况。

- 同一张表重新出现样品表头时，按新段重建列映射，允许列重排、多层名称和单独的单位行。保留物理表号及原始行列。重复样号需结合井号、检测类型和记录上下文判断归属。
- 横向汇总采用相邻的名称和值。纵向统计保留合并的指标名称和最大值、最小值等统计项，字段来源指向实际读数。遇到新指标表头却缺少可确认的样品轴时，保留原文并提示核对，避免沿用上一段样品。
- 数字间空格、未说明含义的下行和不完整符号保留核对依据。日期空模板不生成测量值。英文词尾不直接认作单位，例如 `Test Items` 不拆成毫秒。单位表与换算规则见 [field_units.py](../app/field_units.py)。

## PDF 与可比较数值

PyMuPDF 读取每页文本、可识别的表格和图片。表号在每页重新计数，来源位置包含页码和矩形，单元格另存表号及行列。加密文件需要未加密副本。混合文档中没有文本层的页会产生警告，整份没有可读文字时解析失败。图片中的表格和曲线不自动转为实验数值。

生成查询数据时会复读原件并核对文件哈希。[PDF 证据校验](../app/pdf_evidence.py) 仅对可确认的单层样品矩阵建立测量归属。表头必须可复核，样品编号列唯一，井号列至多一列，指标列须唯一且有已知单位。原格文字、矩形、局部表头、单位和同行样品必须匹配，有井号时也要核实。新表头会终止上一段的证据。复杂合并、多层标题或缺少定位的内容可能仍可阅读，未经核实的数值不参与比较。

Word 校验以当前表段同列名称、同一行的相邻标签或明确的行内表达式为依据。不同表段不共用单位说明，原文与保存单位冲突时保留核对原因。最终资格还要求字段含义、数值格式和区间端点符合[数据字典](data-dictionary.md)中的条件。合成测试覆盖这些版式和错误路径，不能据此承诺所有报告布局都能自动识别。
