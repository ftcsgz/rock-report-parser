"""Non-destructive query catalogue. Status is structural screening, not scientific approval."""
from __future__ import annotations

import re
from sqlalchemy import and_, func
from app.field_units import UNITS

# Older reports may have an empty depth followed by the printed length unit.
# This is specific to the depth field; a unit symbol in a text field is data.
DEPTH_UNIT_MARKERS = tuple(k for k, v in UNITS.items() if v[0] == 'length')


def unit_only_depth_sql(value):
    return and_(value.field_key == 'depth', value.value_type == 'text', value.text_value.is_not(None),
                func.lower(func.trim(value.text_value)).in_(DEPTH_UNIT_MARKERS))


def _unit_only_depth(value):
    return isinstance(value, str) and value.strip().lower() in DEPTH_UNIT_MARKERS

# Exact bilingual headings checked against the source paragraphs and record metadata.
# Do not infer synonyms from substrings or merge quantities with different units.
ALIASES = {
    "井号WellNo": "well",
    "层位Layer": "stratum",
    "层位Wellposition": "stratum",
}


def screening_reasons(field):
    label = field["label"].strip()
    if field.get("search_only") or field["key"] in {"sample_no", "well", "stratum", "depth", "testing_no", "record_type"}:
        return []
    reasons = []
    if len(label) > 40 or re.search(r"[。；;]|岩石镜下|岩石主要成分", label):
        reasons.append("名称含长描述或多个表头，需核对原表")
    headers = ("自生矿物和胶结物", "原生孔隙", "次生孔隙", "发光颜色", "硅质加大", "溶蚀程度", "生物碎屑特征", "孔隙及裂缝特征", "成岩及环带特征", "结构与构造")
    if sum(token in label for token in headers) >= 3 or label == "结构主要粒径区间最大粒径":
        reasons.append("多个不同指标被拼接成一个表头")
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", label):
        reasons.append("数值被用作字段名")
    if re.search(r"[=＝]\s*[+-]?\d", label):
        reasons.append("名称混入了具体测量值")
    elif re.search(r"[\u4e00-\u9fff]{2,}\d+\.\d+$", label):
        reasons.append("名称末尾混入了具体测量值")
    if re.fullmatch(r"第\d+组[,，]共\d+组", label):
        reasons.append("实验分组标题，不是独立指标")
    if "原文下行未注明含义" in label:
        reasons.append("原文未注明该行数值的含义")
    if label.endswith(("，", ",", "、")) or label.count("(") != label.count(")"):
        reasons.append("表头不完整或层级缺失")
    if label in {"g/cm3", "g/cm³", "MPa", "mD", "cm", "mm", "μm", "%"}:
        reasons.append("仅有单位，缺少指标名称")
    if re.search(r"工作原理|基本原理|三维重建功能|统计直方图|^得知.*特点", label):
        reasons.append("说明文字或图表标题，需核对是否适合做筛选字段")
    if re.search(r"橙黄|橙红|暗棕|不发光|长石蓝色|陆源碎屑复杂|粒径鲕粒灰岩|粒间颗粒云岩", label):
        reasons.append("名称疑似混入观察结果")
    if field.get("value_type") == "null":
        reasons.append("当前仅提取到空值")
    if len(field.get("observed_units", [])) > 1:
        reasons.append("同名字段存在多种单位，尚未统一换算")
    if label in {"电话", "邮政编码"} and field.get("value_type") in {"number", "range"}:
        reasons.append("标识文本被识别为数值，需核对类型")
    return reasons


def make_catalog(raw):
    by_key = {field["key"]: dict(field, storage_keys=[field["key"]], aliases=[]) for field in raw}
    for field in raw:
        target = ALIASES.get(field["label"])
        if not target or target not in by_key or field.get("unit"):
            continue
        canonical = by_key[target]
        canonical["storage_keys"].append(field["key"])
        canonical["aliases"].append(field["label"])
        canonical["report_types"] = list(dict.fromkeys(canonical["report_types"] + field["report_types"]))
        by_key.pop(field["key"], None)
    for field in by_key.values():
        field["review_reasons"] = screening_reasons(field)
        field["catalog_status"] = "candidate" if field["review_reasons"] else "regular"
        field["category"] = "search" if field.get("search_only") else "field"
    return list(by_key.values())


def query_values(data, columns):
    """Expose alias values without overwriting the original record or source fields."""
    values = dict(data["values"])
    depth = values.get('depth')
    if _unit_only_depth(depth):
        values['depth'] = None
    elif isinstance(depth, list) and any(_unit_only_depth(item) for item in depth):
        values['depth'] = [item for item in depth if not _unit_only_depth(item)] or None
    for column in columns:
        if len(column.get("storage_keys", [])) <= 1:
            continue
        found = []
        for key in column["storage_keys"]:
            value = values.get(key)
            for item in value if isinstance(value, list) else [value]:
                if item is not None and str(item).strip() and item not in found:
                    found.append(item)
        values[column["key"]] = found[0] if len(found) == 1 else found or None
    return dict(data, values=values)
