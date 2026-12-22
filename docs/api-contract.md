# 本机 API 约定

服务入口为 [app/api.py](../app/api.py)。默认地址为 `http://127.0.0.1:8000`，下文路径相对此地址。接口供本机工作区使用，没有多用户鉴权。不要把运行中的服务直接暴露到公网。接口结构可在本机查看 /openapi.json。服务关闭了依赖外部资源的交互式文档页面。请勿把本地配置、原件、真实响应、导出文件或数据库备份加入版本库。

除文件上传和下载外，请求与响应采用 JSON。时间使用 UTC，带 `Z`。业务异常通常返回中文 `detail`，请求模型校验失败时 `detail` 可能为数组。资源不存在通常返回 404，任务冲突或版本过期返回 409，参数校验失败返回 422，依赖数据库的接口在数据库不可用时返回 503。

## 从上传到追溯

| 方法与路径 | 用法与结果 |
|---|---|
| `GET /api/health` | 返回 `app`、`status`、`database`、`counts`、`formats`、`version`。未连接时通常为 `configuration_required`，计数为 null。当前无 AI 状态、解读任务或模型调用接口。 |
| `POST /api/reports` | 以 multipart 的 `file` 上传一个文件，返回 `report`、`duplicate`、`message`。按 SHA-256 去重，重复内容返回已有报告。 |
| `POST /api/reports/{report_id}/parse` | 开始解析或重解析，返回 `task_id`、`status`、`message`。已有进行中任务时复用。 |
| `GET /api/tasks/{task_id}` | 读取 `id`、`report_id`、`status`、`stage`、`message`、`error`、`created_at`、`updated_at`。按阶段轮询，不提供百分比。 |
| `GET /api/reports` | 支持 `page`、`page_size`、文件名关键词 `search`、`status`、`report_type`。返回 `items`、`total`、`page`、`page_size`、`report_types`。 |
| `GET /api/reports/{report_id}` | 返回 `report`、`records`、`assets`、`issues`、`summaries`、`document`、`content_groups` 和最近的 `task`。 |
| `GET /api/reports/{report_id}/sources/{source_id}` | 读取原文块、定位、文件名及 `original_available`、`original_status`。保存的原文片段可在原件缺失时继续显示。 |
| `GET /api/reports/{report_id}/original` | 下载原始报告。 |
| `GET /api/reports/{report_id}/assets/{asset_id}` | 下载媒体源文件。`preview=1` 请求预览，无法生成时返回 422。 |
| `POST /api/reports/{report_id}/issues/{issue_id}/review` | 后台核对接口。提交当前问题的 `fingerprint` 和 `decision`，决定可为 `original_confirmed` 或 `pending`。返回 `issue` 与 `report`。 |
| `DELETE /api/reports/{report_id}` | 整份报告先归档并校验，再移除活动数据。处理中返回 409，归档失败返回 503。成功返回 `deleted`、`report_id`、`message`。 |

上传支持 DOCX、DOC 和 PDF，以 `formats` 为准。默认单文件上限 512 MiB，可在本机配置中用 `max_upload_mb` 设为 1 至 4096 的整数。文件名最长 255 字符，按 1 MiB 分块保存。DOCX 展开内容最多 2 GiB、最多 10,000 个条目。超出上传大小返回 413，空文件、格式或结构不符通常返回 400。旧 DOC 转换和 PDF 文本层限制见[解析设计](parser-design.md)。

任务状态包括 `queued`、`processing`、`success`、`partial`、`failed`、`interrupted`。列表与详情的 `report.display_status` 只分 `uploaded`、`processing`、`success` 三组，完成组包含 `partial`。通过任务状态、错误及 `parse_summary` 判断实际结果。检测记录使用数据库 `id`，来源和媒体 ID 只在同一报告内有效。

## 字段、筛选与导出

`GET /api/fields?report_type=` 返回常规字段 `items`、候选字段 `review_items`、`report_types`、`catalog_summary` 和 `statistics`。精简模式 `compact=true` 只取常规目录并返回 `version`。再次传入相同的 `known_version` 时可收到 `not_modified=true` 和版本号。只读预取 `prefetch=true` 限于未选报告类型的精简目录。客户端应使用返回的字段 `key`、`unit` 和 `supported_ops` 构建查询。

`POST /api/query` 接受以下格式的请求。示例使用虚构样品号。

```json
{
  "report_type": "",
  "filters": [
    {"field": "sample_no", "op": "eq", "value": "QA-A"},
    {"field": "true_density", "op": "between", "value": [1.1, 1.6]}
  ],
  "page": 1,
  "page_size": 20,
  "sort_by": "sample_no",
  "sort_order": "asc",
  "compact": false
}
```

- 报告列表与查询默认第 1 页，每页 20 条，上限 100 条。查询最多 20 个条件，按 AND 组合。不同条件可命中同一检测记录的不同测点。
- 支持 `eq`、`contains`、`gt`、`lt`、`between`、`is_empty`，各字段可用操作以目录为准。区间按包含端点的相交规则匹配 `between`。数值比较、缺失和质量限制见[数据字典](data-dictionary.md)。
- `file_name` 可按上传文件名筛选。`original_text` 按报告匹配，返回整份报告的记录。`caption` 匹配记录关联图注，未归属图片按报告匹配。原文与图注只用于检索。
- 响应包含 `items`、`total`、`page`、`page_size` 和 `columns`。精简模式附带 `version`，记录可带 `display_values`。完整模式附带 `match_notes`、`numeric_quality`、`quality_scopes`，供核对原值和判断统计范围。

| 方法与路径 | 请求与范围 |
|---|---|
| `POST /api/query/quality` | 传 `report_type` 和 `fields`（至多 40 个字段键），统计应用查询条件之前的质量。 |
| `POST /api/query/problems` | 可指定 `scope`、`page`、`page_size`。支持 `global`、`type_fields`（默认）、`matched_records`。全库范围不能指定类型、字段或查询，其余需提供非空字段列表。仅最后一种需另带报告类型一致的 `query`，范围覆盖全部命中记录。 |
| `POST /api/export` | 使用查询请求体，按全部命中记录导出带 BOM 的 UTF-8 CSV。分页参数仍需合法。末列为非可靠数值的原文与质量 JSON，对可能触发公式的文本加前缀保护。 |
| `POST /api/export/comparison` | 提交当前对比快照，返回单工作表 XLSX。请求体含 `headings` 和 `rows`。每行含 `label`、`unit`、`cells`，单元格为 null 或含 `text` 和 `numeric` 的对象。每行宽度与样品标题数相等，至少两个样品。上限为 32 MiB、含表头和指标单位列在内共 100 万格。 |

## 检测记录与运行会话

| 方法与路径 | 用法 |
|---|---|
| `GET /api/records/{record_id}` | 读取生效的检测记录、明细与质量提示。 |
| `GET /api/records/{record_id}/related` | 按样品号和已知井号、层位返回待核对候选。缺少样品号时返回空列表，不自动合并。 |
| `GET /api/records/{record_id}/edit` | 读取可改字段 `fields`、原值、当前值及 `version`。 |
| `PATCH /api/records/{record_id}` | 提交 `version` 与 `changes` 字段键值映射。区间提交 `min` 和 `max`。已有修正的字段传 null 可撤销该修正。 |
| `DELETE /api/records/{record_id}?version=…` | 隐藏一条记录，保留成功响应中的新 `version` 供撤销。 |
| `POST /api/records/{record_id}/restore` | 提交删除时返回的 `version`，恢复记录并保留已有修正。 |

`GET /api/runtime` 返回窗口管理状态。启用关页退出时，本机同源页面使用 `POST /api/runtime/heartbeat` 与 `POST /api/runtime/release` 更新租约。请求携带 `session_id`、`token`、`client_id` 及递增的 `sequence`。不要公开会话令牌。
