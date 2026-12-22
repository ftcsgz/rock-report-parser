# 岩心报告智能解析系统

面向本机浏览器的岩心检测报告工作台。用确定性规则提取样品、实验明细和图表，支持回看原文、组合筛选、人工修正、样品对比和导出。无需模型账号或 API 密钥。

![合成 PDF 的原文对照，显示数值和对应单元格](docs/images/source.png)

[报告管理](docs/images/reports.png) · [样品对比](docs/images/comparison.png) · [使用样例](#用三份合成样例试用) · [解析规则](docs/parser-design.md) · [API](docs/api-contract.md)

## 第一次启动

已验证的组合为 Windows x64、Python 3.14、MySQL 9.6 和 Microsoft Edge。先启动本机 MySQL，准备一个独立空库和有该库建表、临时表、读写权限的用户。若让程序建库，用户还需有对应的建库权限。无需 Node.js 即可运行网站。

下载或克隆项目后，在根目录打开 PowerShell。先创建项目虚拟环境并安装锁定依赖。已有可用环境时可直接进入配置步骤。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe setup_local.py --db-only
.\.venv\Scripts\python.exe scripts/init_db.py --check
.\.venv\Scripts\python.exe run.py
```

配置工具隐藏密码输入，保存到本机 `local_config.json`，随后显式初始化数据库。`.env.example` 只说明字段。可用 `python scripts/init_db.py` 对已配置的兼容库补建缺表，用 `--check` 只读核对 v3 的 13 张表。遇到不兼容的旧库请先备份，另选独立空库。请勿直接执行 [SQL 参考](sql/schema.sql)。

打开终端打印的地址，默认是 [http://127.0.0.1:8000](http://127.0.0.1:8000)。以后可在 PyCharm 中用项目解释器运行 [run.py](run.py)，也可双击 [start.bat](start.bat)。默认关闭浏览器后服务继续运行，在原终端按 Ctrl+C 停止。可选 `--port 8001` 临时换端口，`--open-browser` 打开独立 Edge 窗口。

## 用三份合成样例试用

```powershell
.\.venv\Scripts\python.exe scripts/create_demo.py
```

[生成器](scripts/create_demo.py)在 `data/demo/` 创建以下材料。样品、井号及测量值仅用于软件测试。重复运行会保留相同文件，有冲突时可用 `--output-dir` 指向新目录。生成过程不会上传或写库。

| 文件 | 验证目标 | 预期检测记录 |
| --- | --- | ---: |
| `01-mixed.docx` | 同表中途切换表头，前后两段的指标和单位独立 | 4 |
| `02-separate.docx` | 相同样品与指标分列在两张表中 | 4 |
| `03-density.pdf` | 可提取文字的 PDF，逐格回到原文 | 2 |

1. 使用空演示库，在「报告管理」上传三份样例，等解析完成。重复上传同一文件不会新增报告。
2. 在「解析详情」切换样品，用「原文对照」核对字段。真密度 1.25 和 1.52 分别属于 QA-A 和 QA-B。
3. 在「数据查询」筛选真密度大于 1.40，应出现三条 QA-B。筛选孔隙度等于 0，应出现两条 QA-D。零值和缺值含义不同。
4. 重置条件，查询全部 10 条记录。可导出完整筛选集 CSV，或勾选多个样品，在对比页导出 XLSX。只有在专用演示库中才建议试验编辑、删除和撤销。

## 适用范围

- DOCX 和带文字层的表格 PDF 可直接读取。旧 DOC 还需要本机可用的 Word 或能提供 `Word.Application` 的 WPS 自动化组件来只读转换副本。扫描件没有 OCR。表头、单位、样品或原文证据不足时请核对原件，部分值不进入数值比较。
- 解析规则更新后，现有报告保留原结果。需要新解析结果时先备份并选取个别报告验证重解析，尤其要核对多段表、来源和人工修正。CSV 按 128 条分批写入，超过 2 MiB 时转临时文件。对比工作簿限制为 100 万格，含标题、指标名和单位，提交正文上限 32 MiB。
- 网站仅监听本机，缺少多人访问控制。请勿端口转发或直接部署到公网。窄屏支持用于小窗口阅读，不改变访问范围。原始报告、本机配置、导出表及备份都应留在本机。

## 验证与维护

以下命令可在没有 MySQL、原始报告及本机配置的环境执行。前端测试使用 Node.js 24。

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not mysql"
$files = @(Get-ChildItem -Path tests -Filter '*.test.mjs' -File | ForEach-Object FullName)
node --test @files
.\.venv\Scripts\python.exe scripts/project_maintenance.py verify
```

[项目地图](PROJECT_MAP.md)列出模块、隔离库验收和结构检查说明。另见[解析规则](docs/parser-design.md)、[接口](docs/api-contract.md)、[数据字典](docs/data-dictionary.md)和[离线持续集成配置](.github/workflows/offline.yml)。页面直接使用本地 [Axios 1.12.2](static/vendor/axios.min.js)，随附[许可文件](static/vendor/axios.LICENSE.txt)。

## 数据与依赖

仓库只附带生成器和使用合成样例拍摄的界面截图。配置保存在 `local_config.json`，上传原件、派生文件及删除归档保存在 `data/`，解析内容还保存在 MySQL 中。备份时请一并保留原文件目录和独立数据库，避免将本机内容加入 Git。测试环境使用专用数据库，详见[隔离验证](PROJECT_MAP.md#隔离验证)。

[依赖清单](requirements.txt)和[锁定版本](requirements.lock.txt)列出 Python 依赖。各组件的许可、来源和再分发注意事项见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 开源许可

Copyright © 2026 ftcsgz。项目自有代码按 [GNU Affero 通用公共许可证第 3 版](LICENSE)（`AGPL-3.0-only`）授权。在遵守许可条件的前提下，可以使用、修改、再分发和商用。软件按现状提供，在法律允许的范围内不提供担保。

本项目采用 [PyMuPDF 的 AGPLv3 许可](https://pymupdf.io/licensing)。[完整项目源码](https://github.com/ftcsgz/rock-report-parser)包含安装、运行和测试说明。分发修改版或通过网络提供修改版时，请遵守 AGPLv3 的源码提供要求。部署时请让页脚的“查看源码”指向实际运行版本的完整对应源码，方便用户免费获取。请将凭据、原始报告和业务数据保留在本地。
