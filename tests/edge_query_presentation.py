"""Presentation QA in real Edge. All HTTP data is explicitly synthetic and local to the browser."""
from __future__ import annotations

import csv
import json
import re
import traceback
import uuid
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from edge_query_columns import Fixture, ORIGIN, ROOT

NAME = "合成验收：数值与条件显示.docx"
REPORT = "synthetic-report"
KIND = "合成数值报告"
MANUAL = "1.87000000000000000001"
TINY = "0.00000000341"
LONG_NOTE = "观察描述显示试样存在不同颜色的纹理。" * 12
# Raw, machine, and on-screen representations are deliberately distinct.
SCHEMA = [
    ("sample_no", "样品编号", "text", None),
    ("true_density", "真密度", "number", "g/cm³"),
    ("depth", "深度", "number", "m"),
    ("strain", "微量测量", "number", "Pa"),
    ("apparent_density", "视密度", "number", "g/cm³"),
    ("interval", "测量区间", "range", "mm"),
    ("note", "观察描述", "text", None),
    ("limited", "检出限原文", "text", None),
    ("testing_no", "检测编号", "text", None),
    ("absent", "缺数据字段", "number", "m"),
]
EXPECTED = {
    "sample_no": ("0012", False), "true_density": ("1.20", True), "depth": ("0.00", True),
    "strain": (TINY, True), "apparent_density": (MANUAL, True),
    "interval": (("1.20", "2.350"), True), "note": ("灰黑色", False),
    "limited": ("<0.01", False), "testing_no": ("0007", False), "absent": ("—", False),
}


class PresentationFixture(Fixture):
    def __init__(self, audit):
        super().__init__(audit)
        self.uploads = 0
        self.pending_upload = None
        self.task_completed = False
        self.columns = [dict(key=key, label=label, value_type=kind, unit=unit,
                             catalog_status="canonical", group="common" if key in {"sample_no", "depth", "testing_no"} else "metrics",
                             storage_keys=[key], supported_ops=["eq", "contains", "is_empty"] if kind == "text" else ["eq", "gt", "lt", "between"])
                        for key, label, kind, unit in SCHEMA]
        self.report = dict(id=REPORT, file_name=NAME, status="success", display_status="success",
                           format="docx", report_type=KIND, record_count=2, asset_count=0)
        self.records = []
        for index, sample in enumerate(("0012", "0013")):
            density = [1.2, 1.2345][index]
            raw_density = ["1.2", "1.23450"][index]
            raw_interval = {"min": "1.20", "max": "2.350"}
            values = dict(sample_no=sample, true_density=density, depth=0, strain=3.41e-9,
                          apparent_density=MANUAL, interval={"min": 1.2, "max": 2.35}, note="灰黑色",
                          limited="<0.01", testing_no="0007", absent=None)
            display_values = dict(true_density=raw_density, depth="0", strain=TINY, interval=raw_interval)
            fields = []
            for key, label, kind, unit in SCHEMA:
                fields.append(dict(key=key, label=label, raw_name=label, raw_value=display_values.get(key, values[key]),
                                   value=values[key], value_type=kind, unit=unit, source_id="s-" + key,
                                   manual_correction={"original_value": "1.64"} if key == "apparent_density" else None))
            details = []
            for number, (raw, value) in enumerate([("0", 0), ("1.23450", 1.2345)]):
                details.append(dict(id=f"measure-{number}", label="合成实验明细", table_source_id="s-table",
                                    fields=[dict(key="true_density", label="真密度", value_type="number", unit="g/cm³",
                                                 raw_value=raw, value=value, source_id=f"s-detail-{number}"),
                                            dict(key="custom_no", label="点位编号", value_type="text", unit=None,
                                                 value=f"000{number}", raw_value=f"000{number}", source_id=f"s-code-{number}")]))
            details[0]["fields"].append(dict(key="true_density", label="真密度", value_type="number", unit="g/cm³",
                                             raw_value="0.50", value=0.5, source_id="s-detail-repeat"))
            details[0]["fields"].append(dict(key="observation", label="观察记录", value_type="text", unit=None,
                                             raw_value=LONG_NOTE, value=LONG_NOTE, source_id="s-long-observation"))
            self.records.append(dict(id=f"record-{index}", report_id=REPORT, file_name=NAME, report_type=KIND,
                                     **values, fields=fields, details=details, values=values, display_values=display_values))

    def matching(self, payload):
        rows = self.records
        for item in payload["filters"]:
            assert item["field"] == "sample_no" and item["op"] == "eq"
            rows = [r for r in rows if r["sample_no"] == item["value"]]
        return rows

    def route(self, route):
        req = route.request
        parsed = urlsplit(req.url)
        if parsed.netloc != urlsplit(ORIGIN).netloc:
            return super().route(route)
        path = parsed.path
        if req.method == "GET" and path == "/api/reports":
            return route.fulfill(json={"total": 1, "items": [self.report], "report_types": [KIND]})
        if req.method == "POST" and path == "/api/reports":
            self.uploads += 1
            if self.uploads == 1:
                self.pending_upload = route
                return
            return self.finish_upload(route)
        if req.method == "GET" and path == "/api/tasks/test-task":
            return route.fulfill(json={"id": "test-task", "status": "success" if self.task_completed else "processing",
                                       "stage": "解析完成" if self.task_completed else "读取合成原表"})
        if req.method == "GET" and path == "/api/reports/" + REPORT:
            return route.fulfill(json={"report": self.report, "records": self.records,
                                       "assets": [], "document": {"blocks": []}})
        if req.method == "GET" and path.startswith("/api/records/"):
            found = next(row for row in self.records if row["id"] == path.split("/")[3])
            return route.fulfill(json=found)
        if req.method == "GET" and path == "/api/fields":
            return route.fulfill(json={"version": "wide-v1", "items": self.columns, "report_types": [KIND]})
        return super().route(route)

    def finish_upload(self, route):
        route.fulfill(json={"report": {**self.report, "id": "test-upload", "status": "processing",
                                      "display_status": "processing", "task_id": "test-task"},
                            "duplicate": True})


def check_value(cell, expected, right_aligned):
    cell.wait_for()
    actual = cell.inner_text().strip()
    if cell.locator(":scope > .field-raw").count():
        assert "人工修改 · 原始解析值：1.64" in actual
        actual = actual.splitlines()[0]
    if isinstance(expected, tuple):
        for part in expected:
            assert part in actual, (expected, actual)
    else:
        assert actual == expected, (expected, actual)
    style = cell.evaluate("el => getComputedStyle(el).textAlign")
    assert style in (("right", "end") if right_aligned else ("left", "start")), (actual, style, right_aligned)
    return actual


def check_header_alignment(element):
    offset = element.evaluate("""element => {
        const textStart = node => {
            const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
            let text = walker.nextNode();
            while (text && !text.textContent.trim()) text = walker.nextNode();
            const range = document.createRange();
            range.selectNodeContents(text);
            return range.getClientRects()[0].left;
        };
        const cell = element.closest('th, td');
        const header = cell.closest('table').tHead.rows[0].cells[cell.cellIndex];
        return textStart(element) - textStart(header);
    }""")
    assert abs(offset) <= 1, (element.inner_text(), offset)


def check_field_table(scope, expected):
    seen = {}
    for key, label, _, _ in SCHEMA:
        if key not in expected:
            continue
        row = scope.locator(".fields-table tbody tr").filter(has=scope.page.get_by_text(label, exact=True))
        cell = row.locator("td").nth(1)
        value = cell.locator(".detail-cell-value")
        actual = check_value(value if value.count() else cell, expected[key][0], right_aligned=False)
        check_header_alignment(value if value.count() else cell)
        seen[key] = actual
    return seen


def upload_fold(page, fixture, audit, out):
    # Hold the first HTTP response and deliver controlled XHR byte-progress events.
    # The application runs its real Axios callbacks, folded summary, and live-region logic.
    page.add_init_script("""(() => {
      const send = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function(data) {
        if (data instanceof FormData && data.has('file')) window.fixtureUpload = this.upload;
        return send.call(this, data);
      };
    })();""")
    page.goto(ORIGIN + "/#reports")
    expand = page.get_by_role("button", name="展开导入报告", exact=True)
    collapse = page.get_by_role("button", name="收起导入报告", exact=True)
    body = page.locator("#report-import-body")
    expect(expand).to_have_attribute("aria-expanded", "false")
    expect(body).to_be_hidden()
    expand.click()
    expect(page.get_by_text("拖放报告到这里，或选择本地文件", exact=True)).to_be_visible()
    collapse.click()
    with page.expect_file_chooser() as selecting:
        page.get_by_role("button", name=re.compile("上传报告")).click()
    selecting.value.set_files({"name": "演示一.docx", "mimeType": "application/octet-stream", "buffer": b"fixture"})
    expect(body).to_be_visible()
    expect(body).to_contain_text("演示一.docx")
    collapse.click()
    card = page.locator(".report-import-card")
    summary = card.locator(".fold-card-summary")
    expect(summary).to_contain_text("演示一.docx")
    live = page.locator(".import-announcement[role=status]")
    expect(live).to_have_count(1)
    def progress(number):
        page.evaluate("""n => window.fixtureUpload.dispatchEvent(new ProgressEvent('progress',
            {lengthComputable:true, loaded:n, total:100}))""", number)
        expect(summary).to_contain_text(str(number) + "%")
    progress(25)
    live.evaluate("""node => {
      window.percentAnnouncements = [];
      new MutationObserver(() => window.percentAnnouncements.push(node.textContent))
        .observe(node, {childList:true, subtree:true, characterData:true});
    }""")
    progress(45)
    assert page.evaluate("window.percentAnnouncements") == []
    assert fixture.pending_upload is not None
    fixture.finish_upload(fixture.pending_upload)
    expect(summary).to_contain_text("读取合成原表")
    page.screenshot(path=out / "import-summary.png")
    fixture.task_completed = True
    expect(live).to_contain_text("演示一.docx")
    expect(live).to_contain_text("解析完成", timeout=10000)
    audit["checks"].append("收起时可见进度从 25% 到 45%，状态播报区没有重复更新；解析完成后状态区写入文件名与终态")
    card.evaluate("""node => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(['explicit synthetic fixture'], '演示二.docx'));
      node.dispatchEvent(new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer:transfer}));
    }""")
    expect(body).to_be_visible()
    expect(body).to_contain_text("演示二.docx")
    assert fixture.uploads == 2
    audit["checks"].append("导入区默认收起，可手动展开；页头选文件和收起时拖放均打开导入区，收起后仍能看见文件与当前解析阶段")


def query_presentation(page, fixture, audit, out):
    page.goto(ORIGIN + "/#query")
    body = page.locator("#query-filter-body")
    summary = page.locator(".query-filter-card .fold-card-summary")
    expand = page.get_by_role("button", name="展开筛选条件", exact=True)
    collapse = page.get_by_role("button", name="收起筛选条件", exact=True)
    query = page.get_by_role("button", name="查询记录", exact=True)
    expect(body).to_be_visible()
    page.get_by_label("查询报告类型").select_option(KIND)
    page.get_by_label("条件 1 值", exact=True).fill("0012")
    collapse.click()
    expect(body).to_be_hidden()
    expect(summary).to_contain_text(KIND)
    expect(summary).to_contain_text("0012")
    expect(summary).to_contain_text("待查询")
    assert not fixture.queries
    expand.click()
    expect(page.get_by_label("条件 1 值", exact=True)).to_have_value("0012")
    query.click()
    table = page.locator(".query-record-table")
    rows = table.locator("tbody tr")
    expect(rows).to_have_count(1)
    collapse.click()
    expect(summary).to_contain_text("已执行")
    expect(summary).to_contain_text("0012")
    assert len(fixture.queries) == 1
    audit["checks"].append("筛选区折叠保留报告类型、字段、输入值和执行状态，折叠展开自身不会提交查询")

    page.get_by_role("button", name="全部列", exact=True).click()
    row = rows.first
    query_values = {}
    for key, (expected, numeric) in EXPECTED.items():
        query_values[key] = check_value(row.locator(f"td[data-field-key='{key}'] .cell-value"), expected, numeric)
    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile("^导出查询结果")).click()
    csv_path = out / "original-export.csv"
    download.value.save_as(csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == 1 and exported[0]["真密度"] == "1.2" and exported[0]["深度"] == "0"
    assert exported[0]["视密度"] == MANUAL and exported[0]["检测编号"] == "0007"
    assert fixture.queries[-1] == fixture.exports[-1]
    audit["checks"].append("桌面查询按字段语义左右对齐；补零只影响显示，CSV 下载保留既有值与编号、人工小数")

    page.set_viewport_size({"width": 390, "height": 844})
    row.locator(".query-record-toggle").click()
    for key, (expected, numeric) in EXPECTED.items():
        assert check_value(row.locator(f"td[data-field-key='{key}'] .cell-value"), expected, numeric) == query_values[key]
    width = page.evaluate("({viewport:innerWidth,page:document.documentElement.scrollWidth})")
    assert width["page"] <= width["viewport"] + 1
    audit["mobile_width"] = width
    row.evaluate("node=>node.scrollIntoView({block:'start'})")
    page.screenshot(path=out / "mobile-numbers.png")
    page.set_viewport_size({"width": 1440, "height": 950})
    row.get_by_role("button", name="详情", exact=True).click()
    dialog = page.get_by_role("dialog", name="检测记录详情")
    detail_expected = {k: v for k, v in EXPECTED.items() if k != "absent"}
    drawer = check_field_table(dialog, detail_expected)
    dialog.get_by_role("link", name="打开完整报告详情").click()
    sections = page.locator(".record-content-sections")
    full = check_field_table(sections, detail_expected)
    assert drawer == full == {key: query_values[key] for key in detail_expected}
    audit["checks"].append("查询和窄屏展开显示同一数值；查询详情与完整报告字段表的值从“值”表头起点排版")
    experiment = sections.locator(".detail-data-table")
    expect(experiment.locator(".detail-column-heading span")).to_have_text(["真密度", "点位编号", "观察记录"])
    units = experiment.locator(".detail-column-heading .field-unit")
    expect(units).to_have_text(["g/cm³", "—", "—"])
    for unit in units.all():
        check_header_alignment(unit)
    rows_in_experiment = experiment.locator("tbody tr")
    expect(rows_in_experiment).to_have_count(2)
    for row_index, expected_cells in enumerate([(["0.00", "0.50"], ["0000"]), (["1.23450"], ["0001"])]):
        for column, expected_values in enumerate(expected_cells):
            values = rows_in_experiment.nth(row_index).locator("td").nth(column).locator(".detail-cell-value")
            expect(values).to_have_count(len(expected_values))
            for element, expected_value in zip(values.all(), expected_values):
                check_value(element, expected_value, right_aligned=False)
                check_header_alignment(element)
    observation = rows_in_experiment.first.locator("td").nth(2)
    preview = observation.locator("summary")
    expect(preview).to_contain_text(LONG_NOTE[:70])
    check_header_alignment(preview)
    preview.click()
    expanded = observation.locator(".paragraph")
    expect(expanded).to_be_visible()
    expect(expanded).to_have_text(LONG_NOTE)
    check_header_alignment(expanded)
    preview.click()
    expect(expanded).to_be_hidden()
    missing = rows_in_experiment.last.locator("td").nth(2)
    expect(missing).to_have_text("—")
    check_header_alignment(missing)
    audit["checks"].append("实验表的单位、重复测量值、编号、缺项、长文本预览和展开原文都与各自表头左对齐")
    audit["displays"] = query_values
    sections.locator(".detail-data-table").scroll_into_view_if_needed()
    page.screenshot(path=out / "detail-values.png")
    page.goto(ORIGIN + "/#query")
    query.click()
    expect(rows).to_have_count(2)
    page.get_by_role("button", name="全部列", exact=True).click()
    check_value(rows.nth(1).locator("td[data-field-key=true_density] .cell-value"), "1.23450", True)
    check_value(rows.first.locator("td[data-field-key=true_density] .cell-value"), "1.20", True)
    audit["checks"].append("同一密度列中较短精度达到两位，原文五位小数及尾零保留")
    page.get_by_role("button", name="条件 1 字段", exact=True).click()
    page.get_by_role("option", name="真密度", exact=True).click()
    page.get_by_label("条件 1 运算符", exact=True).select_option("between")
    page.get_by_label("条件 1 下限", exact=True).fill("2")
    calls = len(fixture.queries)
    for high, error in [("", "区间条件需同时填写下限和上限"), ("1", "区间下限不能大于上限")]:
        page.get_by_label("条件 1 上限", exact=True).fill(high)
        collapse.click()
        expect(summary).to_contain_text("0 个有效条件")
        expect(summary).to_contain_text("1 个待修正")
        expect(summary).to_contain_text("尚未执行")
        assert error in summary.get_attribute("title")
        expand.click()
        query.click()
        expect(page.locator("#toasts")).to_contain_text(error)
        assert len(fixture.queries) == calls
    audit["checks"].append("半填与倒序区间分别报告 0 个有效条件、1 个待修正；点击查询出示对应错误且无查询请求")


def main():
    out = ROOT / "data/maintenance/qa-evidence/query-presentation" / uuid.uuid4().hex[:12]
    out.mkdir(parents=True)
    audit = dict(kind="真实 Edge；明确合成数据与任务状态 HTTP 回放", checks=[], page_errors=[],
                 http_errors=[], unexpected_requests=[], passed=False)
    fixture = PresentationFixture(audit)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 950}, accept_downloads=True)
                page.set_default_timeout(10000)
                page.route("**/*", fixture.route)
                page.on("pageerror", lambda err: audit["page_errors"].append(str(err)))
                page.on("response", lambda r: audit["http_errors"].append([r.status, r.url]) if r.status >= 400 else None)
                upload_fold(page, fixture, audit, out)
                query_presentation(page, fixture, audit, out)
                assert not any(audit[k] for k in ("unexpected_requests", "page_errors", "http_errors")), audit
            finally:
                browser.close()
        audit["passed"] = True
    except Exception:
        audit["failure"] = traceback.format_exc()
        raise
    finally:
        (out / "result.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
        print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
