# 项目地图

面向本机浏览器的岩心报告解析系统。安装和样例见 [README](README.md)，数据模型见[数据字典](docs/data-dictionary.md)，请求与响应见[接口说明](docs/api-contract.md)。

## 功能索引

| 功能 | 入口与处理过程 |
| --- | --- |
| 启动 | [启动器](run.py) 读取 [本机配置](app/config.py) 并检查数据库和回环端口，再启动 [FastAPI](app/api.py)。同一个库使用单工作进程，关闭服务时等待正在写入的任务。 |
| 配置与建库 | [配置向导](setup_local.py) → [数据库](app/db.py) → [结构检查](app/db_schema.py) → [模型](app/models.py)。工具校验项目归属和版本，避免覆盖其他业务库。 |
| 上传和解析 | [报告管理](static/js/reports.js) 上传文件，后端按内容识别重复文件并保存原件。[解析任务](app/jobs.py) 调用 [ReportParser](app/parsing/__init__.py) 生成检测记录、明细、来源和图表。 |
| 原文与数值 | [分段](app/parsing/table_segments.py) 与 [抽取](app/parsing/extract.py) 确定局部表头和样品。[原文证据](app/field_evidence.py) 与 [PDF 证据](app/pdf_evidence.py) 复核位置，[规范值](app/field_quality.py) 记录原始单位和换算。 |
| 查看和修正 | [解析详情](static/js/detail.js) 提供[原文对照](static/js/source-compare.js)。[记录修正](app/record_corrections.py) 另存人工改动与版本，保留原始解析证据。整份报告删除前会[归档和校验](app/report_deletion.py)。 |
| 查询与导出 | [查询页](static/js/query.js) 组合筛选和排序，[已选记录](static/js/query-selection.js) 维护对比顺序。[完整查询导出](app/csv_export.py) 分批生成 CSV，[样品对比](static/js/query-compare.js) 使用当前快照导出 [XLSX](app/comparison_export.py)。 |
| 授权与源码 | [页面页脚](static/index.html)提供源码、[AGPLv3 全文](LICENSE)和[第三方声明](THIRD_PARTY_NOTICES.md)入口，依赖升级后同步核对锁定版本与声明。 |
| 布局 | [页面入口](static/index.html) 引用本地资源和 [CSS](static/styles.css)，桌面保留侧栏，窄屏切换到上下布局。前端无需打包工具。 |

## 本机数据

`local_config.json` 保存数据库和服务配置，`.env.example` 仅说明字段。需要调整单文件上传上限时，可以设置配置顶层的整数 `max_upload_mb`，范围从 1 到 4096，默认 512。数据库名与原件路径应保持稳定。不要把网站或数据库端口暴露到公网。

安装过程通过 `python scripts/init_db.py` 显式建表，`--check` 只读核对，`--print-schema` 离线生成 SQL 参考。结构版本 v3 共 13 张表。现有库含旧版解读表、冲突列或其他项目内容时，先备份并另选独立空库。此版本不附带旧库迁移工具。

可选的 `data/query-hidden-fields.json` 为报告 UUID 到需排除字段键数组的映射。文件不存在时不排除任何字段。按报告整列作用于查询及导出，保留原件和原始值。更新后重启应用。请勿把本地排除清单加入版本库。

## 隔离验证

默认测试不依赖 MySQL 或私有材料。需要复核数据库事务、数值比较和人工修正时，在新副本中使用独立测试账号及本机 MySQL。账号需要对应测试库的建库、建表、临时表和读写权限。以下 PowerShell 命令使用随机命名的独立库，测试结束后保留测试库及对应的本地文件以便核对。

```powershell
$env:ROCK_REPORT_QA_DATABASE = 'rock_report_numeric_qa_' + [guid]::NewGuid().ToString('N')
try {
    .\.venv\Scripts\python.exe scripts/init_db.py
    if ($LASTEXITCODE) { throw '隔离库初始化失败' }
    .\.venv\Scripts\python.exe -m pytest -q --mysql -m mysql
} finally {
    Remove-Item Env:ROCK_REPORT_QA_DATABASE -ErrorAction SilentlyContinue
}
```

安装 Microsoft Edge 后，可进一步运行以下两个脚本。它们各自创建独立测试库并只在本机回环地址启动临时服务，用合成文件核对上传、来源、查询、编辑、撤销、下载及不同视口布局。证据输出到 `data/maintenance/qa-evidence/`。

```powershell
.\.venv\Scripts\python.exe tests/edge_acceptance.py --headless
.\.venv\Scripts\python.exe tests/edge_record_edit.py
```

## 文件职责

新增、移除或移动文件时同步更新下表，用 `python scripts/project_maintenance.py verify` 检查文件覆盖、文档链接及前端依赖。

### 项目入口与配置

| 文件 | 职责 |
| --- | --- |
| [.env.example](.env.example) | 说明本地 MySQL 和网站配置字段，运行时不读取此文件 |
| [.gitattributes](.gitattributes) | 约定源码、Windows 启动脚本、第三方组件和图片的 Git 换行与二进制规则 |
| [.github/workflows/offline.yml](.github/workflows/offline.yml) | Windows、Python 3.14 和 Node 24 的无库测试，不使用私有材料 |
| [.gitignore](.gitignore) | 忽略凭据、虚拟环境、业务材料和可再生缓存 |
| [README.md](README.md) | 安装、启动、配置、操作及开源许可 |
| [LICENSE](LICENSE) | GNU AGPL 第 3 版许可全文 |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | 随附组件与安装依赖的版本、来源和许可 |
| [pytest.ini](pytest.ini) | 指定测试目录、导入路径及需显式隔离库的 mysql 标记 |
| [requirements.lock.txt](requirements.lock.txt) | 固定本机可复现依赖版本 |
| [requirements.txt](requirements.txt) | 声明Python运行及验收依赖范围 |
| [run.py](run.py) | MySQL/端口预检查、前台Server与默认手动点击网址/常驻，显式可选开窗/关页退出 |
| [setup_local.py](setup_local.py) | 交互保存本机数据库配置，调用显式初始化并隐藏密码输入 |
| [start.bat](start.bat) | 定位项目并使用.venv无参数运行run.py，手动点击网址且前台常驻 |
| [PROJECT_MAP.md](PROJECT_MAP.md) | 功能索引、数据隔离、测试方式和逐文件职责 |

### 后端与解析

| 文件 | 职责 |
| --- | --- |
| [app/__init__.py](app/__init__.py) | 应用包声明，供app模块导入命名空间 |
| [app/api.py](app/api.py) | 本机 API 和静态资源入口，关闭外部文档界面，保留 OpenAPI JSON |
| [app/catalog_stats.py](app/catalog_stats.py) | 目录/值统计与报告成员集缓存失效，删除空报告/重传也更新 |
| [app/comparison_export.py](app/comparison_export.py) | 将已显示的对比数据写入 Excel，保留编号和显示精度 |
| [app/config.py](app/config.py) | 读取本机配置，在确定数据目录前校验隔离库名，阻止运行中切库 |
| [app/csv_export.py](app/csv_export.py) | 按序分批读取，应用人工修正和可见性规则，保护公式字符并管理临时文件 |
| [app/db.py](app/db.py) | MySQL连接、归属验证、会话与显式初始化 |
| [app/db_schema.py](app/db_schema.py) | 库归属、版本、列、主键、唯一约束检查和 DDL 参考生成 |
| [app/desktop_browser.py](app/desktop_browser.py) | 使用独立 Edge 用户目录启动应用窗口，仅回收本次会话 |
| [app/field_catalog.py](app/field_catalog.py) | 旧目录结构筛查、精确别名归并、兼容响应值与纯单位深度判定 |
| [app/field_evidence.py](app/field_evidence.py) | 复核 DOCX、可核验的 DOC 转换副本与 PDF 来源，保留纵向合并信息 |
| [app/field_quality.py](app/field_quality.py) | 按原件证据规范逐值投影和单位，校验签名并提供目录与合格值 |
| [app/field_units.py](app/field_units.py) | 解析字段尾单位、维度和明确换算比例 |
| [app/issue_reviews.py](app/issue_reviews.py) | 三态公开状态、后台提示分类/指纹及独立追加事件 |
| [app/jobs.py](app/jobs.py) | 持久解析/事务投影及退出时停止领取、完成当前入库、释放线程和自有锁 |
| [app/measurement_display.py](app/measurement_display.py) | 核对数值和区间的来源写法及有原文依据的边界、尺寸文字换算 |
| [app/media.py](app/media.py) | 给浏览器不支持的嵌图生成可追溯PNG预览 |
| [app/models.py](app/models.py) | 13 张 ORM 表，覆盖报告、解析任务、样品、原文、修正、质量和查询投影 |
| [app/numeric_quality.py](app/numeric_quality.py) | SQL与展示共用的正向数值资格、质量条目及旧兼容统计 |
| [app/parsing/__init__.py](app/parsing/__init__.py) | 统一ReportParser按格式分派并验证字段/图片来源 |
| [app/parsing/convert_word.ps1](app/parsing/convert_word.ps1) | Word/WPS只读转换副本为DOCX，禁宏/恢复设置并保护用户已有实例，失败输出固定代码 |
| [app/parsing/extract.py](app/parsing/extract.py) | 共用表格/文本抽取、样品分段、实验明细与图像归属 |
| [app/parsing/fields.py](app/parsing/fields.py) | 精确业务词汇、字段键、原值类型和单位提取 |
| [app/parsing/headings.py](app/parsing/headings.py) | 检测标题/单位行、连接多级表头、参数表达式和转置属性 |
| [app/parsing/readers.py](app/parsing/readers.py) | 读取DOCX/PDF结构和资产、Symbol/chart索引，DOC只读转换及源/输出SHA凭证缓存 |
| [app/parsing/sections.py](app/parsing/sections.py) | 有证据的字段角色、标题边界、报告内样品组和组合样号索引 |
| [app/parsing/table_segments.py](app/parsing/table_segments.py) | 检测同表表头切换，保留各段适用的标题、单位和数据行范围 |
| [app/pdf_evidence.py](app/pdf_evidence.py) | 读取 PDF 表格、页码与单元格坐标，匹配原文、指标、单位和样品 |
| [app/query_cache.py](app/query_cache.py) | 基于已验证投影签名/报告成员/数据库的有界目录深拷贝LRU |
| [app/query_quality.py](app/query_quality.py) | 明确字段/完整命中范围，去重质量及问题值分页和归属 |
| [app/query_visibility.py](app/query_visibility.py) | 加载本地按报告限定的字段排除清单，过滤查询、导出和响应副本 |
| [app/record_corrections.py](app/record_corrections.py) | 单条检测记录可编辑字段、有效值、删除标记和版本冲突处理 |
| [app/report_deletion.py](app/report_deletion.py) | 拒绝删除忙碌报告，先归档校验，再删除相关记录与投影并释放去重标记 |
| [app/runtime_lifecycle.py](app/runtime_lifecycle.py) | 纯内存运行会话凭证、页面序号/租约和最后关页关闭宽限 |

### 前端和第三方组件

| 文件 | 职责 |
| --- | --- |
| [static/favicon.svg](static/favicon.svg) | 网站图标，由首页link引用 |
| [static/index.html](static/index.html) | 挂载工作区与浮层，提供源码和许可入口，统一共用模块版本并提供加载失败提示 |
| [static/js/app.js](static/js/app.js) | 三个页面的路由、挂载、卸载、运行会话与健康检查 |
| [static/js/common.js](static/js/common.js) | DOM 构造、同源请求、连接状态、成功提示收起、取消和查询缓存失效事件 |
| [static/js/detail-content.js](static/js/detail-content.js) | 组织样品、明细和已知归属的图库及图表 |
| [static/js/detail.js](static/js/detail.js) | 按原件顺序显示样品、试验、字段、明细、正文和图像，提供原文对照 |
| [static/js/field-catalog.js](static/js/field-catalog.js) | 纯函数匹配别名单位上下文，协调类型切换后的条件 |
| [static/js/field-picker.js](static/js/field-picker.js) | 字段分组搜索、键盘选择及浮层定位 |
| [static/js/numeric-presentation.js](static/js/numeric-presentation.js) | 查询表、字段表及实验明细的数值写法与对齐 |
| [static/js/query-cache.js](static/js/query-cache.js) | 字段目录12项/5分钟缓存、共享请求独立订阅取消和版本失效世代 |
| [static/js/query-columns.js](static/js/query-columns.js) | 选择默认字段以及常用、全部和自选列控件 |
| [static/js/query-compare.js](static/js/query-compare.js) | 并列样品、字段与单位对齐、分组阅读和两种导出范围 |
| [static/js/query-quality.js](static/js/query-quality.js) | 历史问题值抽屉与原文返回实现，当前普通查询页不加载 |
| [static/js/query-record-view.js](static/js/query-record-view.js) | 窄屏字段预览、单记录展开和收起 |
| [static/js/query-selection.js](static/js/query-selection.js) | 已选清单、列顺序、移除与底部快捷入口 |
| [static/js/query.js](static/js/query.js) | compact查询、版本字段缓存、分帧表格、导出、按需详情及同页勾选对比 |
| [static/js/record-actions.js](static/js/record-actions.js) | 查询页单条编辑、原值展示、删除确认及失败提示 |
| [static/js/report-fields.js](static/js/report-fields.js) | 在解析详情及记录视图复用原值、单位和人工修正的展示逻辑 |
| [static/js/report-picker.js](static/js/report-picker.js) | 搜索并选择报告、原生滚动条拖动、候选续页及键盘选择 |
| [static/js/report-sections.js](static/js/report-sections.js) | 基于实际原文标题/位置组织当前记录字段、明细、文字和资产顺序 |
| [static/js/reports.js](static/js/reports.js) | 列表筛选恢复、上传传输进度、三态解析与恢复、删除和迟响应保护 |
| [static/js/runtime-session.js](static/js/runtime-session.js) | 受管页面独立ID/有序heartbeat、beacon释放与刷新/BFCache恢复 |
| [static/js/source-compare.js](static/js/source-compare.js) | 解析字段或实验行与原文片段对照、精确来源标识核验与高亮 |
| [static/query-compare-view.css](static/query-compare-view.css) | 对比指标分组、工具栏、样品列与缺值排版 |
| [static/query-selection.css](static/query-selection.css) | 选中行、管理清单和长结果快捷栏样式 |
| [static/styles.css](static/styles.css) | 桌面布局、表格、抽屉、筛选菜单及独立的窄屏媒体查询 |
| [static/vendor/axios.LICENSE.txt](static/vendor/axios.LICENSE.txt) | Axios 随附许可 |
| [static/vendor/axios.min.js](static/vendor/axios.min.js) | 本地打包的 Axios 1.12.2 请求库 |

### 工具

| 文件 | 职责 |
| --- | --- |
| [scripts/create_demo.py](scripts/create_demo.py) | 生成两份合成 Word 和一份带生成工具署名的文字层 PDF，遇到同名异内容文件停止 |
| [scripts/init_db.py](scripts/init_db.py) | 显式初始化、只读结构核对或离线输出 SQL 参考 |
| [scripts/project_maintenance.py](scripts/project_maintenance.py) | 只读核对项目地图覆盖、文档链接、前端导入与页面资源 |

### 结构参考

| 文件 | 职责 |
| --- | --- |
| [sql/schema.sql](sql/schema.sql) | 由 ORM 生成的 v3 只读结构参考，实际建表使用初始化命令 |

### 合成测试

| 文件 | 职责 |
| --- | --- |
| [tests/conftest.py](tests/conftest.py) | 隔离外部连接和应用配置，显式启用时检查测试库归属 |
| [tests/detail_content.test.mjs](tests/detail_content.test.mjs) | 原表分组、图表降级及合成原文行的来源核验 |
| [tests/edge_acceptance.py](tests/edge_acceptance.py) | 独立库合成 Word/PDF 上传、桌面与窄屏切换、原文证据、重复文件和查询导出 |
| [tests/edge_query_columns.py](tests/edge_query_columns.py) | 宽表、多种屏宽、控件操作和导出验证 |
| [tests/edge_query_compare.py](tests/edge_query_compare.py) | 跨页选样、滚动恢复、选样重排与移除、共有筛选、搜索、复制、详情和手机阅读 |
| [tests/edge_query_presentation.py](tests/edge_query_presentation.py) | 收折及进度、桌面与手机显示、两处详情、人工精度与导出 |
| [tests/edge_query_report_name.py](tests/edge_query_report_name.py) | 报告名称条件的手工输入、同名候选、多行独立输入和键盘选择 |
| [tests/edge_record_edit.py](tests/edge_record_edit.py) | 提供 Edge 隔离服务，在合成库验证编辑、取消、删除、撤销和导出 |
| [tests/edge_report_picker.py](tests/edge_report_picker.py) | 在真实 Edge 拖动报告候选滚动条、跨页选取、继续输入及关闭 |
| [tests/field_catalog_v4.test.mjs](tests/field_catalog_v4.test.mjs) | 别名、单位、上下文搜索及有效条件保留的Node测试 |
| [tests/fixture_sources.py](tests/fixture_sources.py) | 为SQL夹具写明确标注的合成Word并返回路径/哈希 |
| [tests/numeric_presentation.test.mjs](tests/numeric_presentation.test.mjs) | 查询与详情显示规则 |
| [tests/query_cache.test.mjs](tests/query_cache.test.mjs) | 共享取消/迟响应/世代/TTL及写入终态失效、只读/失败取消不失效 |
| [tests/query_columns.test.mjs](tests/query_columns.test.mjs) | 零值、筛选字段优先、同名字段与失效字段的列选择回归 |
| [tests/query_compare.test.mjs](tests/query_compare.test.mjs) | 字段归属、单位、精度、同名样品消歧与导出范围 |
| [tests/query_filters.test.mjs](tests/query_filters.test.mjs) | 筛选摘要和提交共用的条件校验 |
| [tests/report_fields.test.mjs](tests/report_fields.test.mjs) | 原文、单位和修正值在不同视图中的展示回归 |
| [tests/report_sections.test.mjs](tests/report_sections.test.mjs) | 合成章节顺序、样品归属和零值保留 |
| [tests/runtime_session.test.mjs](tests/runtime_session.test.mjs) | 页面会话次序、释放、恢复、重试及延迟响应回归 |
| [tests/test_api.py](tests/test_api.py) | 真实MySQL查询、事务替换、上传去重、任务和失败分支回归 |
| [tests/test_catalog_stats.py](tests/test_catalog_stats.py) | 统计去重/多原因、类型范围及重解析缓存刷新 |
| [tests/test_comparison_export.py](tests/test_comparison_export.py) | Excel HTTP 下载、数值和文本类型、长度与形状校验 |
| [tests/test_db_schema.py](tests/test_db_schema.py) | 版本、归属、不兼容列、缺表和已停用结构的拦截 |
| [tests/test_demo.py](tests/test_demo.py) | 合成材料内容、PDF 署名、可重复生成及冲突保护 |
| [tests/test_desktop_browser.py](tests/test_desktop_browser.py) | 独立profile命令、交互沙箱和严格归属目录清理保护 |
| [tests/test_field_catalog.py](tests/test_field_catalog.py) | 旧键别名、候选目录、冲突值和cm/mm查询排序CSV回归 |
| [tests/test_field_quality_v2.py](tests/test_field_quality_v2.py) | 0/缺失、不同指标、单位、转置和日期的规范化边界 |
| [tests/test_issue_reviews.py](tests/test_issue_reviews.py) | 三态/列表筛选分页、持久事件、指纹变化和旧状态/错误保护回归 |
| [tests/test_numeric_quality.py](tests/test_numeric_quality.py) | 逐值可靠性、0/空、区间、缩放与查询CSV一致性 |
| [tests/test_offline_release.py](tests/test_offline_release.py) | 源码入口与许可清单、健康状态、本地 API 文档、隔离目录、字段隐藏和导出预算 |
| [tests/test_parser.py](tests/test_parser.py) | 合成报告的文件改名、列序、PDF 表格原文和格式错误处理 |
| [tests/test_parser_scopes.py](tests/test_parser_scopes.py) | 合成材料的样品范围、未知指标、无归属表和参数卡片 |
| [tests/test_pdf_evidence.py](tests/test_pdf_evidence.py) | 文字层 PDF 来源位置、归属与无证据时禁止比较 |
| [tests/test_quality_trace.py](tests/test_quality_trace.py) | 完整匹配范围、问题值分页及原文明细追踪 |
| [tests/test_query_speed.py](tests/test_query_speed.py) | 精简与完整查询的一致性、字段版本、多值顺序与缓存失效 |
| [tests/test_reader_fidelity.py](tests/test_reader_fidelity.py) | 文本XML顺序、Symbol字形、未知符号与chart索引完整性回归 |
| [tests/test_record_edits.py](tests/test_record_edits.py) | 单条人工修正、删除、撤销、并发、重解析与原值保护回归 |
| [tests/test_reparse_preservation.py](tests/test_reparse_preservation.py) | 合成 Word 重解析时复核实验归属、数值质量与原文证据 |
| [tests/test_report_deletion.py](tests/test_report_deletion.py) | 删除关联/不可搜索/重传、忙碌与归档回滚/实际恢复、入队并发及缓存边界 |
| [tests/test_run_lifecycle.py](tests/test_run_lifecycle.py) | 数据库不可用、重复启动、端口占用等启动前置保护 |
| [tests/test_runtime_lifecycle.py](tests/test_runtime_lifecycle.py) | 多页/刷新/迟心跳墓碑、休眠/浏览器异常和凭证关闭判定 |
| [tests/test_runtime_shutdown.py](tests/test_runtime_shutdown.py) | worker drain/线程等待/锁释放、API同源凭证及启动失败清理 |
| [tests/test_table_segments.py](tests/test_table_segments.py) | 同表重设表头、符号与单位、样品边界、跨行和误提取回归 |

### 文档与界面示例

| 文件 | 职责 |
| --- | --- |
| [docs/api-contract.md](docs/api-contract.md) | 现行 API 路由、参数和响应边界 |
| [docs/data-dictionary.md](docs/data-dictionary.md) | v3 的表关系、有效值、原值及事务边界 |
| [docs/images/comparison.png](docs/images/comparison.png) | 四个合成样品的指标对比 |
| [docs/images/reports.png](docs/images/reports.png) | 合成报告的列表与上传页面 |
| [docs/images/source.png](docs/images/source.png) | 合成 PDF 数值与原文单元格对照 |
| [docs/parser-design.md](docs/parser-design.md) | 当前抽取策略、未确认值的处理、样例核验和局限 |
