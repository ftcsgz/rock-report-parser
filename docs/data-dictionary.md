# 数据字典与 MySQL 结构

## 建库与版本

应用只连接 MySQL。默认数据库名为 `rock_report_app`，字符集为 `utf8mb4`。本机设置来自 `local_config.json`。隔离测试环境可用 `ROCK_REPORT_QA_DATABASE` 指向符合命名限制的测试库，数据文件也单独保存。禁止将真实凭据、数据库转储、上传目录、备份、缓存、原文片段或真实验收快照提交到公开仓库。

[app/models.py](../app/models.py) 定义 13 张业务和辅助表，[app/db_schema.py](../app/db_schema.py) 定义项目归属与结构版本。当前 `schema_version` 为 `3`。普通启动核对归属、版本和所需表。新库没有 AI 任务、模型解读结果或候选采纳表，不需要模型密钥。

| 操作 | 用途 |
|---|---|
| `python scripts/init_db.py --print-schema` | 离线生成带注释的 SQL 参考，与 `sql/schema.sql` 对照。 |
| `python scripts/init_db.py --check` | 只读核对已配置数据库的项目标记、版本、表、列和关键约束。 |
| `python scripts/init_db.py` | 显式初始化独立项目库，按检查结果补建缺表并核验读写。不会自动修复不兼容列。 |

如果现有库含不兼容的旧结构，启动与初始化会停止。请备份原库，另选独立空库。此版本不附带历史数据迁移工具。

## 表与关系

| 表 | 主键 | 内容和约束 |
|---|---|---|
| `app_meta` | `key` | 项目归属、结构版本、编码校验值、查询投影签名。 |
| `reports` | `id` | 文件名、格式、唯一 SHA-256、保存路径、报告类型、状态和数量。`document` 保存块、位置与内容分组，`summaries` 保存有来源的原文摘要。 |
| `tasks` | `id` | `report_id` 对应的解析状态、处理阶段、消息、错误和时间。同一报告复用进行中的任务。 |
| `records` | `id` | 检测实例及其 `report_id`、`local_id`、样品号、井号、层位、深度、检测编号、检测类型和完整 `payload`。 |
| `details` | `id` | 通过 `record_id` 关联测点、子芯或多次实验，保留本地编号、标签和明细内容。 |
| `field_definitions` | `key` | 解析字段名称、类型和原始单位。入库时按实际字段增补。 |
| `field_values` | 自增 `id` | 每次出现的字段，含 `record_id`、可空 `detail_id`、原始字段键、名称、原值、数值或区间、单位、来源、提取方式和核对标记。 |
| `query_field_values_v2` | `id` | 可重建的查询投影。`origin_id` 追溯解析值，`legacy_key` 记录旧键，另存规范字段、值、单位、上下文、质量状态与证据。表名保留 v2 后缀。 |
| `record_corrections` | `record_id, field_key` | 修正值、版本、记录指纹、字段和来源快照。数值边界 `low`、`high` 为 `DECIMAL(65,30)`。 |
| `sources` | `report_id, id` | 原文块类型、文字和含实际定位的 `payload`。 |
| `assets` | `report_id, id` | 媒体路径、类型、图注、来源及关联记录。图表可带缓存系列。预览是独立派生文件。 |
| `issues` | 自增 `id` | 当前报告的检查项、问题代码、说明，及可用的记录和来源关联。 |
| `issue_reviews` | 自增 `id` | 人工核对事件，保存问题指纹、决定和当时快照。重解析替换当前问题时保留历史。 |

报告和任务使用 UUID。检测记录 ID 由报告 ID 和内部记录 ID 派生，明细 ID 由记录 ID 和内部明细 ID 派生。内部组织不变时可稳定重建。跨报告的同号样品只作为待核对候选。MySQL 时间按 UTC 保存，API 输出带 `Z`。

## 查询值与质量

结构版本、查询投影表名和数值规则独立管理。当前数值规则标识为 `numeric-quality-v3.5-source-fidelity`。投影按签名检查，可为新增、删除的原始值增量维护，必要时重建。不能假定替换程序后历史报告已按新解析规则重算。

- `raw_name` 和 `raw_value` 保留提取时的名称和值。完整原文通过 `source_id` 返回报告内的来源块。投影的 `evidence` 记录原单位、定位、换算系数、修正说明和限制原因。
- `value_type` 可为 `number`、`range`、`text`、`date`、`null`。区间保留上下限，不取中点。零、空白、定性描述和无法解释的数字分别处理。
- 数值筛选与数值排序只使用符合[数值资格规则](../app/numeric_quality.py)的投影值。`value_status` 必须为 `valid`，`field_status` 必须为 `canonical` 或 `value_issues`，数值必须有限，区间两端必须齐全、有限且下限不大于上限。字段有其他问题值时仍可使用其中合格的值。
- `parse_issue`、`unit_unresolved`、`interpretation_unresolved` 等状态保留问题依据并排除该次数值比较。`missing_in_source` 和 `missing_unconfirmed` 区分已核实缺失与未确认缺失。`header_as_value` 排除误入数据的说明行。`is_empty` 匹配没有保存非空业务值的记录，含异常原文的值不能一律视为空。
- 通用键为 `sample_no`、`well`、`stratum`、`depth`、`testing_no`、`record_type`。可用专业字段与单位通过 `GET /api/fields` 获取。相同文本在不同实验中可能对应不同字段键。精简响应的 `display_values` 仅供展示原始有效小数位。
- 条件按检测记录做 AND。多值字段按存在匹配，不同条件可命中不同明细行。区间的 `gt` 比较下限，`lt` 比较上限，`between` 检查含端点相交，数值 `eq` 要求上下限都等于目标。混合单位未能统一时拒绝数值比较和排序。
- 文本包含按字面处理 `%`、`_`。报告名称 `file_name` 精确匹配完整文件名且区分大小写。数据库先筛选、排序并分页记录 ID，再读取业务内容。CSV 沿用完整筛选结果，保留质量信息。接口详见[本机 API 约定](api-contract.md)。

## 修改、重解析与删除

人工修正通过独立表覆盖查询和详情中的生效值。字段修正可单独撤销。`__deleted__` 标记被隐藏的检测记录，撤销隐藏后仍保留已有修正。重解析会核对人工操作涉及的记录指纹、原文与位置，冲突时回滚本次原始结果替换。

解析队列由 MySQL 连接锁协调，最多两个后台线程处理。重启恢复时遗留的 `processing` 任务标为 `interrupted`，`queued` 任务可继续执行。原始解析结果在一个事务中替换，随后单独维护查询投影。任务在两步完成后才结束。若第二步失败，原始结果可能已经提交，应先核查任务阶段和投影状态。

删除整份报告时，服务先归档并核验相关文件和数据，再移除活动记录。归档不通过原报告接口提供下载，仍须作为敏感本机资料保存。
