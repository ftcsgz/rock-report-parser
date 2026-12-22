"""Run the record editing workflow in real Edge against a fresh, isolated MySQL database."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import socket
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

import httpx
import uvicorn
from docx import Document
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def make_fixture():
    document = Document()
    document.add_paragraph("明确合成夹具：煤岩真密度、视密度检测报告")
    table = document.add_table(rows=0, cols=4)
    for row in [
        ["样品编号", "井号", "真密度(g/cm3)", "视密度(g/cm3)"],
        ["QA-A", "QA井", "1.25", "1.15"],
        ["QA-B", "QA井", "1.52", "1.32"],
    ]:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def wait_for(check, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.15)
    raise AssertionError("Timed out waiting for " + check.__name__)


def download_rows(page, path):
    with page.expect_download() as event:
        page.get_by_role("button", name=re.compile("^导出查询结果")).click()
    event.value.save_as(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def exercise(page, base, out, audit):
    fixture = make_fixture()
    report_name = "合成样品密度记录验收.docx"
    with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
        def read(path):
            return client.get(path).raise_for_status().json()

        # Start with a ready field catalogue, as on a previously initialized site.
        # Uploading during the initial idle prefetch can legitimately return 409
        # while the parser is rebuilding that catalogue.
        read('/api/fields?compact=true')
        with page.expect_response(lambda r: r.url.startswith(base + '/api/fields?') and
                                  'prefetch=true' in r.url) as prefetched:
            page.goto(base)
        assert prefetched.value.ok, prefetched.value.text()
        with page.expect_response(lambda response: response.url == base + "/api/reports"
                                  and response.request.method == "POST") as uploaded:
            page.locator("input[type=file]").set_input_files({
                "name": report_name,
                "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "buffer": fixture,
            })
        assert uploaded.value.ok
        report_id = uploaded.value.json()["report"]["id"]
        report_url = f"/api/reports/{report_id}"
        original_url = report_url + "/original"
        def parsed():
            report = read(report_url)
            if report["report"]["status"] in ("failed", "interrupted"):
                raise AssertionError("Fixture parser failed")
            return report if len(report["records"]) == 2 else None
        report = wait_for(parsed)
        records = {r["sample_no"]: r["id"] for r in report["records"]}
        assert set(records) == {"QA-A", "QA-B"}, records
        target = "/api/records/" + records["QA-A"]
        sibling = "/api/records/" + records["QA-B"]
        sibling_before = read(sibling)
        source_hash = hashlib.sha256(fixture).hexdigest()
        assert hashlib.sha256(client.get(original_url).raise_for_status().content).hexdigest() == source_hash
        audit.update(report_id=report_id, records=records, original_sha256=source_hash)
        checks = audit["checks"]
        checks.append("真实浏览器上传合成 DOCX，经规则解析出同一报告的两个样品，下载原件与上传字节一致")

        page.goto(base + "/#query")
        query = page.get_by_role("button", name="查询记录", exact=True)
        query.click()
        rows = page.locator(".query-results tbody tr")
        first = rows.filter(has_text="QA-A")
        second = rows.filter(has_text="QA-B")
        expect(rows).to_have_count(2)
        expect(first).to_contain_text("1.25")
        expect(second).to_contain_text("1.52")
        page.get_by_role("button", name=re.compile(r"^按真密度.*排序$")).click()
        expect(rows.first).to_contain_text("QA-A")
        editable = read(target + "/edit")
        density = next(field for field in editable["fields"] if "真密度" in field["label"])
        panel = page.get_by_role("dialog")
        edit = first.get_by_role("button", name="编辑", exact=True)
        delete = first.get_by_role("button", name="删除", exact=True)
        value = panel.get_by_label(density["label"], exact=True)

        edit.click()
        expect(panel.get_by_role("button", name="保存修改")).to_be_disabled()
        value.fill("")
        panel.get_by_role("button", name="保存修改").click()
        assert not value.evaluate("input => input.checkValidity()")
        expect(panel).to_be_visible()
        value.fill("1.99")
        panel.get_by_role("button", name="取消").click()
        expect(panel).to_have_count(0)
        expect(first).to_contain_text("1.25")
        assert read(target + "/edit")["version"] == editable["version"]
        checks.append("空白数值不能保存，未改动时禁用保存；取消编辑保留原值和记录版本")

        blank = next(field for field in editable["fields"] if field["key"] == "testing_no")
        assert blank["original_value"] in (None, "") and not blank["corrected"]
        # This initially empty identifier may be outside the default business columns.
        page.get_by_role("button", name="全部列", exact=True).click()
        edit.click()
        testing_number = panel.get_by_label(blank["label"], exact=True)
        testing_number.fill("QA-NEW-42")
        panel.get_by_role("button", name="保存修改").click()
        expect(first).to_contain_text("QA-NEW-42")
        edit.click()
        expect(testing_number).to_have_value("QA-NEW-42")
        testing_number.fill("")
        with page.expect_response(lambda r: r.request.method == "PATCH" and r.url == base + target) as cleared:
            panel.get_by_role("button", name="保存修改").click()
        assert cleared.value.ok, cleared.value.text()
        assert cleared.value.request.post_data_json["changes"] == {blank["key"]: None}
        expect(panel).to_have_count(0)
        expect(first).not_to_contain_text("QA-NEW-42")
        cleared_field = next(field for field in read(target + "/edit")["fields"] if field["key"] == blank["key"])
        assert not cleared_field["corrected"] and cleared_field["value"] == blank["original_value"]
        checks.append("补填原本为空的检测编号，再清空保存；列表和重新读取的记录均恢复到原始空值")

        precise_density = "1.87000000000000000001"
        expect(page.locator("#toasts .success")).to_contain_text("已保存记录修改")
        edit.click()
        value.fill(precise_density)
        expect(page.locator("#toasts .success")).to_have_count(0)
        for name in ("取消", "保存修改"):
            # Check interactability without waiting for the seven-second timeout.
            panel.get_by_role("button", name=name, exact=True).click(trial=True, timeout=1500)
        checks.append("保存后立即再次编辑，旧成功提示不会遮盖取消和保存修改按钮")
        page.screenshot(path=out / "edit.png")
        with page.expect_response(lambda r: r.request.method == "PATCH" and r.url == base + target) as patch:
            panel.get_by_role("button", name="保存修改").click()
        assert patch.value.ok, patch.value.text()
        assert patch.value.request.post_data_json["changes"] == {density["key"]: precise_density}
        expect(panel).to_have_count(0)
        expect(first).to_contain_text(precise_density)
        expect(second).to_contain_text("1.52")
        expect(rows.first).to_contain_text("QA-B")
        saved_field = next(field for field in read(target + "/edit")["fields"] if field["key"] == density["key"])
        assert saved_field["value"] == precise_density and float(saved_field["original_value"]) == 1.25
        page.reload()
        query.click()
        expect(first).to_contain_text(precise_density)
        first.get_by_role("button", name="详情", exact=True).click()
        expect(panel).to_contain_text(precise_density)
        panel.get_by_role("link", name="打开完整报告详情").click()
        expect(page.locator(".record-content-sections")).to_contain_text(precise_density)
        page.goto(base + "/#query")
        query.click()
        expect(rows).to_have_count(2)
        export = download_rows(page, out / "edited.csv")
        assert len(export) == 3 and any("QA-A" in row and precise_density in row for row in export), export
        assert any("QA-B" in row and "1.52" in row for row in export)
        filtered = client.post("/api/query", json={"filters": [{"field": density["key"], "op": "gt",
                                                               "value": 1.8}], "compact": True}).raise_for_status().json()
        assert [r["id"] for r in filtered["items"]] == [records["QA-A"]]
        checks.append("修改后按新密度重新排序；刷新、查询详情、完整报告详情、数值筛选及浏览器下载 CSV 读到同一新值")

        page.get_by_role("button", name="条件 1 字段", exact=True).click()
        page.get_by_role("option", name=density["label"], exact=True).click()
        page.get_by_label("条件 1 运算符", exact=True).select_option("eq")
        condition_value = page.get_by_label("条件 1 值", exact=True)
        exact_checks = []
        for typed, expected in [(precise_density, [records["QA-A"]]), ("1.87000000000000000002", [])]:
            condition_value.fill(typed)
            expect(condition_value).to_have_value(typed)
            with page.expect_response(lambda r: r.request.method == "POST" and r.url == base + "/api/query") as match:
                query.click()
            assert match.value.ok, match.value.text()
            posted = match.value.request.post_data_json["filters"]
            assert posted == [{"field": density["key"], "op": "eq", "value": typed}], {
                "expected_field": density["key"], "typed": typed, "posted": posted}
            assert [record["id"] for record in match.value.json()["items"]] == expected
            expect(rows).to_have_count(len(expected))
            exact_checks.append({"typed": typed, "matched": expected})
        audit["exact_decimal_filters"] = exact_checks
        page.reload()
        query.click()
        expect(rows).to_have_count(2)
        checks.append("20 位小数在浏览器编辑和筛选请求、页面与 CSV 中保持精确；相差末位的等于查询分别命中一条和零条")

        delete.click()
        expect(panel).to_contain_text("QA-A")
        panel.get_by_role("button", name="取消").click()
        expect(rows).to_have_count(2)
        expect(first).to_contain_text(precise_density)
        assert read(target)["id"] == records["QA-A"]
        checks.append("取消删除保留当前记录")
        delete.click()
        expect(panel.get_by_role("button", name="确认删除")).to_be_enabled()
        expect(panel).to_contain_text("QA-A")
        page.screenshot(path=out / "confirm-delete.png")
        with page.expect_response(lambda r: r.request.method == "DELETE"
                                  and r.url.split("?")[0] == base + target) as deleted:
            panel.get_by_role("button", name="确认删除").click()
        assert deleted.value.ok, deleted.value.text()
        expect(panel).to_have_count(0)
        expect(rows).to_have_count(1)
        expect(second).to_contain_text("1.52")
        assert client.get(target).status_code == 404
        with page.expect_response(lambda r: r.request.method == "POST" and r.url == base + target + "/restore") as restored:
            page.get_by_role("button", name="撤销删除", exact=True).click()
        assert restored.value.ok, restored.value.text()
        expect(rows).to_have_count(2)
        expect(first).to_contain_text(precise_density)
        assert read(target)["id"] == records["QA-A"]
        restored_export = download_rows(page, out / "restored.csv")
        assert restored_export == export
        assert read(sibling) == sibling_before
        page.screenshot(path=out / "restored.png")
        checks.append("撤销删除后恢复同一条记录、之前保存的更正值和导出内容，另一条记录不受影响")
        delete.click()
        panel.get_by_role("button", name="确认删除").click()
        expect(rows).to_have_count(1)
        page.reload()
        query.click()
        expect(rows).to_have_count(1)
        expect(first).to_have_count(0)
        export = download_rows(page, out / "deleted.csv")
        assert len(export) == 2 and "QA-B" in export[1] and "QA-A" not in export[1]
        page.screenshot(path=out / "remaining-record.png")
        assert client.get(target).status_code == 404
        assert [r["id"] for r in read(report_url)["records"]] == [records["QA-B"]]
        assert read(sibling) == sibling_before
        assert hashlib.sha256(client.get(original_url).raise_for_status().content).hexdigest() == source_hash
        checks.append("确认删除仅影响目标记录，刷新、报告详情、CSV 和旧链接一致，同报告另一记录与上传原件保持原貌")

        report_type = report["report"]["report_type"]
        page.get_by_label("查询报告类型").select_option(report_type)
        query.click()
        expect(second).to_contain_text("1.52")
        second.get_by_role("button", name="删除", exact=True).click()
        expect(panel).to_contain_text("QA-B")
        panel.get_by_role("button", name="确认删除").click()
        expect(rows).to_have_count(0)
        expect(page.get_by_text("未找到满足条件的结果", exact=True)).to_be_visible()
        assert read(report_url)["records"] == []
        expect(page.get_by_role("button", name="撤销删除", exact=True)).to_be_enabled()
        page.screenshot(path=out / "undo-last-record.png")
        page.get_by_role("button", name="撤销删除", exact=True).click()
        expect(rows).to_have_count(1)
        expect(second).to_contain_text("1.52")
        assert read(sibling) == sibling_before and client.get(target).status_code == 404
        assert [r["id"] for r in read(report_url)["records"]] == [records["QA-B"]]
        assert hashlib.sha256(client.get(original_url).raise_for_status().content).hexdigest() == source_hash
        checks.append("按报告类型查询，在最后一条记录删除后的空结果页撤销，恢复同一样品且不恢复此前删除的另一条")

def run_in_isolation(case, exercise_case, *, headless=True):
    """Run one browser test against a unique MySQL schema and owned loopback server."""
    if not __debug__:
        raise RuntimeError("Browser test assertions require Python without -O.")
    run_id = uuid.uuid4().hex[:12]
    database = f"rock_report_numeric_qa_{case}_{run_id}"
    os.environ["ROCK_REPORT_QA_DATABASE"] = database
    from app.config import DATA_DIR, get_settings
    from app.db import get_engine, initialize_database
    if (get_settings()["mysql"]["database"] != database or
            DATA_DIR != ROOT / "data" / "numeric-qa" / database):
        raise RuntimeError("Refusing to run outside a dedicated test schema and data directory.")
    out = ROOT / "data/maintenance/qa-evidence" / case.replace("_", "-") / run_id
    out.mkdir(parents=True)
    audit = {"database": database, "checks": [], "page_errors": [], "http_errors": [],
             "blocked_requests": [], "passed": False}
    server = thread = None
    try:
        initialize_database()
        with get_engine().connect() as connection:
            assert connection.exec_driver_sql("SELECT DATABASE()").scalar_one() == database
            assert connection.exec_driver_sql("SELECT COUNT(*) FROM reports").scalar_one() == 0
        from app.api import app
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            audit["url"] = base
            print("E2E", database, base, flush=True)
            server = uvicorn.Server(uvicorn.Config(app, loop="asyncio", http="h11", ws="none", log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            wait_for(lambda: server.started)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge", headless=headless)
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 950}, locale="zh-CN", accept_downloads=True)
                    page.set_default_timeout(20000)
                    def route(request_route):
                        url = request_route.request.url
                        if url.startswith(base + "/"):
                            return request_route.continue_()
                        if url.startswith(("blob:", "data:")):
                            return request_route.continue_()
                        audit["blocked_requests"].append(url)
                        return request_route.abort()
                    page.route("**/*", route)
                    page.on("pageerror", lambda error: audit["page_errors"].append(str(error)))
                    page.on("response", lambda r: audit["http_errors"].append([r.status, r.url]) if r.status >= 400 else None)
                    exercise_case(page, base, out, audit)
                    assert not any(audit[k] for k in ("blocked_requests", "page_errors", "http_errors")), audit
                finally:
                    browser.close()
                    server.should_exit = True
                    thread.join(30)
                    assert not thread.is_alive(), "Owned test service did not exit"
        audit["passed"] = True
    except Exception:
        audit["failure"] = traceback.format_exc()
        raise
    finally:
        if server and thread and thread.is_alive():
            server.should_exit = True
            thread.join(30)
        audit["server_stopped"] = not thread or not thread.is_alive()
        (out / "result.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
        print(out / "result.json", flush=True)


if __name__ == "__main__":
    run_in_isolation("record_edit_browser", exercise)
