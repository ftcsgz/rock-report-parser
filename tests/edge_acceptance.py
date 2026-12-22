"""真实 Edge 只访问本次启动的隔离服务，上传程序生成的三份合成样例。"""
from __future__ import annotations

import argparse
import hashlib
import re

import httpx
from playwright.sync_api import expect

from edge_record_edit import download_rows, run_in_isolation, wait_for
from scripts.create_demo import create_demo


def exercise(page, base, out, audit):
    checks = audit["checks"]
    mixed, separate, pdf = create_demo(out / "demo")
    samples = ["QA-A", "QA-B", "QA-C", "QA-D"]
    expected = {mixed: samples, separate: samples, pdf: samples[:2]}

    def screenshot(name):
        page.screenshot(path=out / name, full_page=True)

    def check_detail_layout():
        initial = page.viewport_size
        try:
            for width in (1366, 390, 320, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                bounds = page.locator(".page-heading").first.evaluate("""header => {
                    const box = selector => header.querySelector(selector).getBoundingClientRect();
                    const title = box("h1"), actions = box(".toolbar-group");
                    const overflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
                    return {overflow, below: actions.top >= title.bottom, beside: actions.left >= title.right - 1};
                }""")
                assert bounds["overflow"] <= 1 and bounds["below" if width < 760 else "beside"], (width, bounds)
                if width in (390, 1366):
                    page.screenshot(path=out / f"detail-{width}.png")
        finally:
            page.set_viewport_size(initial)
        checks.append("在桌面和窄屏间切换后，详情标题与操作按钮的排列正确且页面无横向溢出")

    def available_reports():
        reports = read("/api/reports")["items"]
        if any(r["status"] in {"failed", "interrupted"} for r in reports):
            raise AssertionError("合成报告解析失败")
        if len(reports) == 3 and all(r["status"] in {"success", "partial", "completed"} for r in reports):
            return {r["file_name"]: r["id"] for r in reports}
        return None

    def search_metric(name, op, value, expected_sample, files):
        page.get_by_role("button", name="条件 1 字段", exact=True).click()
        page.get_by_role("option", name=re.compile("^" + name)).click()
        page.get_by_label("条件 1 运算符", exact=True).select_option(op)
        page.get_by_label("条件 1 值", exact=True).fill(value)
        with page.expect_response(lambda r: r.url == base + "/api/query" and r.request.method == "POST") as response:
            page.get_by_role("button", name="查询记录", exact=True).click()
        assert response.value.ok, response.value.text()
        data = response.value.json()
        assert data["total"] == len(files)
        assert {(r["sample_no"], r["file_name"]) for r in data["items"]} == {(expected_sample, f.name) for f in files}
        expect(page.locator(".query-record-table tbody tr")).to_have_count(len(files))

    with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
        def read(path):
            return client.get(path).raise_for_status().json()

        read("/api/fields?compact=true")
        with page.expect_response(lambda r: r.url.startswith(base + "/api/fields?") and
                                  "prefetch=true" in r.url) as prefetched:
            page.goto(base)
        assert prefetched.value.ok, prefetched.value.text()
        assert "Edg/" in page.evaluate("navigator.userAgent")
        expect(page.locator("nav [data-nav]")).to_have_text(["报告管理", "解析详情", "数据查询"])
        page.get_by_role("button", name="连接与配置", exact=True).click()
        expect(page.get_by_role("dialog")).to_contain_text("MySQL 已连接")
        page.get_by_role("button", name="关闭面板").click()
        checks.append("Edge 导航与独立 MySQL 配置面板可用")

        picker = page.get_by_label("选择需要上传的报告文件")
        picker.set_input_files([str(path) for path in expected])
        expect(page.locator(".upload-item")).to_have_count(3, timeout=60000)
        identifiers = wait_for(available_reports, timeout=120)
        for path, wanted in expected.items():
            data = read("/api/reports/" + identifiers[path.name])
            assert sorted(r["sample_no"] for r in data["records"]) == wanted
        expect(page.locator(".file-name")).to_have_count(3, timeout=15000)
        screenshot("01-reports.png")
        checks.append("混合表头、分表 Word 和文字型 PDF 的样品数和编号符合预期")

        for index, path in enumerate((mixed, pdf), start=2):
            page.get_by_label("搜索报告", exact=True).fill(path.name)
            page.get_by_role("button", name="查询", exact=True).click()
            expect(page.locator(".file-name")).to_have_count(1)
            page.get_by_role("link", name=path.name, exact=True).click()
            expect(page.locator(".record-heading")).to_contain_text("QA-A")
            if path == mixed:
                check_detail_layout()
            row = page.locator(".fields-table tbody tr").filter(has_text="真密度")
            expect(row).to_contain_text("1.25")
            layout = page.locator(".source-compare-layout").filter(has=row)
            panel = layout.locator(".source-compare-panel")
            page.locator("button[aria-controls=" + panel.get_attribute("id") + "]").click()
            row.click()
            expect(panel.locator(".source-compare-hit")).to_have_text("1.25")
            if path.suffix == ".pdf":
                expect(panel.locator(".source-compare-location")).to_contain_text("第 1 页")
            screenshot(f"{index:02d}-{path.stem}-source.png")
            with page.expect_download() as download:
                page.get_by_role("link", name="下载原报告", exact=True).first.click()
            original = out / ("downloaded-" + path.name)
            download.value.save_as(original)
            assert hashlib.sha256(original.read_bytes()).digest() == hashlib.sha256(path.read_bytes()).digest()
            page.get_by_role("link", name="报告管理", exact=True).click()
        checks.append("Word 和 PDF 详情显示真密度，原文对照高亮对应格，下载的文件与原件一致")

        picker.set_input_files(str(pdf))
        expect(page.locator(".upload-item")).to_contain_text("重复文件")
        assert read("/api/reports")["total"] == 3
        checks.append("重复上传保留原有三份报告")
        page.get_by_role("link", name="数据查询", exact=True).click()
        search_metric("真密度", "gt", "1.40", "QA-B", expected)
        with page.expect_response(lambda r: r.url == base + "/api/query" and r.request.method == "POST") as sorted_rows:
            page.get_by_role("button", name=re.compile(r"^按真密度.*排序$")).click()
        assert sorted_rows.value.ok and sorted_rows.value.json()["total"] == 3
        exported = download_rows(page, out / "density.csv")
        assert len(exported) == 4
        assert all("QA-B" in row and "1.52" in row for row in exported[1:])
        screenshot("04-density.png")
        checks.append("真密度筛选、排序和 CSV 导出均保留三份报告中的 QA-B")
        search_metric("孔隙度", "eq", "0", "QA-D", (mixed, separate))
        page.set_viewport_size({"width": 1366, "height": 768})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        screenshot("05-zero.png")
        checks.append("孔隙度等于零命中两份 Word 的 QA-D，笔记本宽度无整页横向溢出")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headless", action="store_true", help="后台运行 Microsoft Edge")
    args = parser.parse_args()
    run_in_isolation("edge_acceptance", exercise, headless=args.headless)


if __name__ == "__main__":
    main()
