"""Real Edge + explicit synthetic HTTP fixtures. No application/database connection."""
from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
import traceback
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
ORIGIN = "http://query-columns.invalid"
KIND = "合成宽表检测报告"
NAME = "合成验收样品宽表（54个字段）.docx"
COMMON = [("sample_no", "样品编号"), ("well", "井号"), ("stratum", "层位"), ("depth", "深度"),
          ("testing_no", "检测编号"), ("record_type", "检测类型")]
METRICS = [("true_density", "真密度"), ("porosity", "孔隙度")] + [
    (f"metric_{number:02d}", f"合成专业指标{number:02d}") for number in range(3, 49)]


def fixture_columns():
    columns = []
    for key, label in COMMON + METRICS:
        metric = (key, label) in METRICS
        numeric = metric or key == "depth"
        columns.append({"key": key, "label": label, "group": "metrics" if metric else "common",
                        "value_type": "number" if numeric else "text", "catalog_status": "canonical",
                        "unit": "m" if key == "depth" else "g/cm³" if key == "true_density" else "%" if metric else None,
                        "common_priority": key in {"sample_no", "well", "depth"},
                        "storage_keys": [key], "report_types": [KIND],
                        "supported_ops": ["eq", "gt", "lt", "between", "is_empty"] if numeric
                        else ["eq", "contains", "is_empty"]})
    return columns


def fixture_records():
    records = []
    for number in range(1, 24):
        values = dict(sample_no=f"QA-{number:02d}", well="合成井1", stratum="合成层", depth=100 + number,
                      testing_no=f"T-{number:02d}", record_type=KIND)
        for column, (key, _) in enumerate(METRICS, 1):
            values[key] = 2 + number / 100 if key == "true_density" else 100 * column + number
        if number == 23:
            values["metric_42"] = 0
            values["metric_43"] = None
        records.append({"id": f"row-{number:02d}", "report_id": "synthetic-report",
                        "file_name": NAME, "report_type": KIND, **values, "values": values})
    return records


class Fixture:
    def __init__(self, audit):
        self.audit = audit
        self.columns = fixture_columns()
        self.records = fixture_records()
        self.queries = []
        self.exports = []

    def matching(self, payload):
        rows = self.records
        for field in payload["filters"]:
            assert field["field"] == "metric_47" and field["op"] == "gt"
            rows = [r for r in rows if r["values"]["metric_47"] > float(field["value"])]
        return sorted(rows, key=lambda r: r["values"][payload["sort_by"]],
                      reverse=payload["sort_order"] == "desc")

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        method = request.method
        if url.scheme in ("blob", "data"):
            return route.continue_()
        if url.netloc != urlsplit(ORIGIN).netloc:
            self.audit["unexpected_requests"].append([method, request.url])
            return route.abort()
        if method == "GET" and (path == "/" or path.startswith("/static/")):
            file = STATIC / "index.html" if path == "/" else (ROOT / path.lstrip("/")).resolve()
            if STATIC in file.parents and file.is_file():
                return route.fulfill(body=file.read_bytes(), content_type=mimetypes.guess_type(file)[0])
        if path == "/api/runtime" and method == "GET":
            data = {"enabled": False}
        elif path == "/api/health" and method == "GET":
            data = {"database": {"connected": True}, "counts": {"reports": 1, "records": 23},
                    "formats": ["docx"]}
        elif path == "/api/fields" and method == "GET":
            data = {"version": "wide-v1", "items": self.columns, "report_types": [KIND]}
            if parse_qs(url.query).get("known_version") == ["wide-v1"]:
                data = {"version": "wide-v1", "not_modified": True}
        elif path in ("/api/query", "/api/export") and method == "POST":
            body = request.post_data_json
            rows = self.matching(body)
            if path == "/api/export":
                self.exports.append(body)
                text = io.StringIO()
                writer = csv.writer(text)
                writer.writerow(["来源报告", "报告类型", "记录ID", *[c["label"] for c in self.columns]])
                for row in rows:
                    writer.writerow([NAME, KIND, row["id"], *[row["values"][c["key"]] for c in self.columns]])
                return route.fulfill(body=("\ufeff" + text.getvalue()).encode("utf-8"), content_type="text/csv")
            self.queries.append(body)
            start = (body["page"] - 1) * body["page_size"]
            data = {"total": len(rows), "items": rows[start:start + body["page_size"]], "columns": self.columns,
                    "version": "wide-v1", "page": body["page"], "page_size": body["page_size"]}
        elif path.startswith("/api/records/") and method == "GET":
            record = next(r for r in self.records if r["id"] == path.split("/")[3])
            field = dict(key="true_density", label="真密度", kind="number", value_type="number", unit="g/cm³",
                         value=record["true_density"], original_value=record["true_density"])
            data = {**record, "fields": [field], "details": [], "version": "fixture-form"}
        else:
            self.audit["unexpected_requests"].append([method, path])
            return route.abort()
        return route.fulfill(json=data)


def measure(page, width, scope):
    page.set_viewport_size({"width": width, "height": 950})
    result = page.evaluate("""() => {
      const root = document.documentElement;
      const wrap = document.querySelector('.query-results .table-wrap');
      const row = document.querySelector('.query-results tbody tr');
      const buttons = [...row.querySelectorAll('button')].filter(b => ['详情','编辑','删除'].includes(b.textContent));
      return {viewport: innerWidth, pageWidth: root.scrollWidth, clientWidth: root.clientWidth,
        tableClient: wrap.clientWidth, tableScroll: wrap.scrollWidth, buttons: buttons.map(b => {
          const r = b.getBoundingClientRect(); return {name: b.textContent, x: r.x, right: r.right, width: r.width};
        })};
    }""")
    result["mode"] = scope
    assert result["pageWidth"] <= result["clientWidth"] + 1, result
    assert {b["name"] for b in result["buttons"]} == {"详情", "编辑", "删除"}
    assert all(b["x"] >= -1 and b["right"] <= width + 1 and b["width"] > 0 for b in result["buttons"]), result
    return result


def exercise(page, fixture, audit, out):
    page.goto(ORIGIN + "/#query")
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    query = button("查询记录")
    query.click()
    table = page.locator(".query-record-table")
    rows = table.locator("tbody tr")
    headers = table.locator("thead th")
    expect(rows).to_have_count(15)
    initial_headers = headers.all_inner_texts()
    assert 4 <= len(initial_headers) < 20, initial_headers
    assert any("样品编号" in h for h in initial_headers) and any("来源报告" in h for h in initial_headers)
    assert any(label in h for _, label in METRICS for h in initial_headers)
    assert "合成专业指标47" not in "".join(initial_headers)
    audit["initial_headers"] = initial_headers
    audit["measurements"].append(measure(page, 1440, "常用列"))
    desktop_default = audit["measurements"][-1]
    assert desktop_default["tableScroll"] <= desktop_default["tableClient"] + 1, desktop_default
    page.screenshot(path=out / "desktop-common.png")
    audit["checks"].append("54 个数据字段的常用视图包含身份和专业指标，桌面无整页和表内横向滚动")

    button("条件 1 字段").click()
    page.get_by_role("option", name="合成专业指标47", exact=True).click()
    page.get_by_label("条件 1 运算符", exact=True).select_option("gt")
    page.get_by_label("条件 1 值", exact=True).fill("4702")
    query.click()
    expect(rows.first).to_contain_text("QA-03")
    expect(table.locator("th").filter(has_text="合成专业指标47")).to_have_count(1)
    assert fixture.queries[-1]["filters"][0]["field"] == "metric_47"
    audit["checks"].append("筛选不在常用列表中的专业指标时，该列自动进入结果，并匹配 21 条记录")

    calls = len(fixture.queries)
    button("全部列").click()
    # One selection column, the source report and the record actions.
    expect(headers).to_have_count(len(fixture.columns) + 3)
    audit["measurements"].append(measure(page, 1440, "全部列"))
    assert audit["measurements"][-1]["tableScroll"] > audit["measurements"][-1]["tableClient"]
    button("常用列").click()
    expect(table.locator("th").filter(has_text="合成专业指标47")).to_have_count(1)
    button("显示列").click()
    search = page.get_by_role("searchbox", name="搜索显示列")
    search.fill("指标48")
    checkbox = page.get_by_role("checkbox", name="显示合成专业指标48", exact=True)
    checkbox.check()
    button("取消").click()
    expect(table.locator("th").filter(has_text="合成专业指标48")).to_have_count(0)
    button("显示列").click()
    search.fill("指标48")
    checkbox.check()
    button("应用").click()
    expect(table.locator("th").filter(has_text="合成专业指标48")).to_have_count(1)
    assert len(fixture.queries) == calls
    audit["checks"].append("常用列、全部列、搜索选列、取消和应用均只改变展示；切换视图不重查")

    button("下一页").click()
    expect(rows).to_have_count(6)
    expect(rows.first).to_contain_text("QA-18")
    assert fixture.queries[-1]["page"] == 2
    sort = page.get_by_role("button", name=re.compile("^按合成专业指标48.*排序$"))
    sort.click()
    expect(rows.first).to_contain_text("QA-03")
    sort.click()
    expect(rows.first).to_contain_text("QA-23")
    assert fixture.queries[-1]["sort_by"] == "metric_48" and fixture.queries[-1]["sort_order"] == "desc"
    assert fixture.queries[-1]["page"] == 1
    calls = len(fixture.queries)
    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile("^导出查询结果")).click()
    file = out / "all-matching-fields.csv"
    download.value.save_as(file)
    with file.open(encoding="utf-8-sig", newline="") as stream:
        export = list(csv.reader(stream))
    assert fixture.exports == [fixture.queries[-1]]
    assert set(export[0][3:]) == {f["label"] for f in fixture.columns}
    assert len(export) == 22 and export[1][2] == "row-23" and export[-1][2] == "row-03"
    audit["checks"].append("浏览器翻页、按自选指标升降序后显示正确记录；导出仍请求完整已执行条件并下载全部 21 行、54 字段")
    button("显示列").click()
    button("恢复默认").click()
    expect(table.locator("th").filter(has_text="合成专业指标47")).to_have_count(1)
    expect(button("常用列")).to_have_attribute("aria-pressed", "true")
    expect(table.locator("th").filter(has_text="合成专业指标48")).to_have_count(0)
    assert len(fixture.queries) == calls

    for width in [1024, 768, 390, 320]:
        metrics = measure(page, width, "常用列")
        audit["measurements"].append(metrics)
        assert metrics["tableScroll"] <= metrics["tableClient"] + 1, metrics
    page.set_viewport_size({"width": 390, "height": 844})
    first = rows.first
    second = rows.nth(1)
    first.evaluate("row => row.scrollIntoView({block:'start'})")
    page.screenshot(path=out / "mobile-common.png")
    toggle = first.locator(".query-record-toggle")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(first.locator(".query-record-extra:visible")).to_have_count(0)
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    assert first.locator(".query-record-extra:visible").count() > 0
    expect(first.locator("td[data-field-key=metric_48]")).to_be_visible()
    expect(first.locator("td[data-field-key=metric_42]")).to_have_text("0")
    expect(first.locator("td[data-field-key=metric_43].query-record-additional")).to_have_count(0)
    expect(second.locator(".query-record-extra:visible")).to_have_count(0)
    expect(second.locator(".query-record-toggle")).to_have_attribute("aria-expanded", "false")
    audit["measurements"].append(measure(page, 390, "展开单条"))
    first.evaluate("row => row.scrollIntoView({block:'start'})")
    page.screenshot(path=out / "mobile-expanded.png")
    toggle.click()
    expect(first.locator(".query-record-extra:visible")).to_have_count(0)
    for name, title in [("详情", "检测记录详情"), ("编辑", "编辑检测记录"), ("删除", "删除检测记录")]:
        first.get_by_role("button", name=name, exact=True).click()
        dialog = page.get_by_role("dialog", name=title, exact=True)
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("QA-23")
        if name == "详情":
            dialog.get_by_role("button", name="关闭面板").click()
        else:
            dialog.get_by_role("button", name="取消").click()
    button("全部列").click()
    metrics = measure(page, 320, "全部列")
    audit["measurements"].append(metrics)
    assert metrics["tableScroll"] <= metrics["tableClient"] + 1, metrics
    button("显示列").click()
    search.fill("指标48")
    expect(checkbox).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    button("取消").click()
    assert len(fixture.queries) == calls
    audit["checks"].append("1024、768、390、320 像素宽度无整页溢出；窄屏只展开当前记录，详情、编辑、删除可直接操作")


def main():
    out = ROOT / "data/maintenance/qa-evidence/query-columns" / uuid.uuid4().hex[:12]
    out.mkdir(parents=True)
    audit = {"kind": "真实 Edge，合成 HTTP 回放", "fixture_records": 23, "fixture_data_fields": 54,
             "checks": [], "measurements": [], "page_errors": [], "unexpected_requests": [],
             "http_errors": [], "passed": False}
    fixture = Fixture(audit)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 950}, accept_downloads=True)
                page.set_default_timeout(10000)
                page.route("**/*", fixture.route)
                page.on("pageerror", lambda error: audit["page_errors"].append(str(error)))
                page.on("response", lambda r: audit["http_errors"].append([r.status, r.url]) if r.status >= 400 else None)
                exercise(page, fixture, audit, out)
                assert not any(audit[k] for k in ("page_errors", "unexpected_requests", "http_errors")), audit
            finally:
                browser.close()
        audit["passed"] = True
    except Exception:
        audit["failure"] = traceback.format_exc()
        raise
    finally:
        audit["queries"] = fixture.queries
        audit["exports"] = fixture.exports
        (out / "result.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
        print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
