"""Exercise sample comparison in Edge with the synthetic wide-query HTTP fixture."""
from playwright.sync_api import expect, sync_playwright

from edge_query_columns import Fixture, ORIGIN


def run():
    fixture = Fixture({"unexpected_requests": []})
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 700})
            page.route("**/*", fixture.route)
            # Capture the exact paste content without changing the desktop clipboard.
            page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => { window.copiedTable = text; }
            }});""")
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(ORIGIN + "/#query")

            def button(name):
                return page.get_by_role("button", name=name, exact=True)

            def select(sample):
                return page.locator(".query-record-table tbody tr").filter(
                    has_text=sample).locator("td.query-record-select input")

            records = page.locator(".query-record-table")
            compare = page.locator(".query-compare-table")
            enter, back = button("查看对比"), button("返回查询结果")
            query = button("查询记录")
            query.click()
            first, second, third = (select(sample) for sample in ("QA-01", "QA-23", "QA-03"))
            first.check()
            expect(enter).to_be_hidden()
            button("下一页").click()
            second.check()
            expect(enter).to_be_visible()
            expect(button("已选 2 条")).to_be_visible()
            expect(button("导出查询结果（23 条）")).to_be_visible()

            button("全部列").click()
            table_scroll = records.locator("..")
            horizontal = table_scroll.evaluate("e => (e.scrollLeft = 230, e.scrollLeft)")
            assert horizontal > 0, horizontal
            enter.evaluate("e => e.scrollIntoView({block: 'start'})")
            saved_y = page.evaluate("scrollY")
            assert saved_y > 0, saved_y
            calls = len(fixture.queries)
            enter.click()
            expect(page.get_by_role("heading", name="样品对比（2）", exact=True)).to_be_visible()
            expect(records).to_be_hidden()
            expect(button("导出查询结果（23 条）")).to_be_hidden()
            expect(button("导出对比表（2 个样品）")).to_be_visible()
            headers = compare.locator("thead th")
            expect(headers).to_have_count(3)
            expect(headers.nth(1)).to_contain_text("QA-01")
            expect(headers.nth(2)).to_contain_text("QA-23")
            expect(compare.locator("tr[data-field-key=metric_42] td").nth(1)).to_have_text("0")
            common = page.get_by_label("只看共有指标", exact=True)
            common.check()
            expect(compare.locator("tr[data-field-key=metric_43]")).to_be_hidden()
            search = page.get_by_role("searchbox", name="查找指标")
            search.fill("合成专业指标42")
            expect(compare.locator("tr[data-field-key]:visible")).to_have_count(1)
            button("复制对比表").click()
            page.wait_for_function("Boolean(window.copiedTable)")
            copied = page.evaluate("window.copiedTable").splitlines()
            assert len(copied) == 2 and copied[1].split("\t")[-1] == "0", copied
            assert copied[0].split("\t") == ["指标", "单位", "QA-01", "QA-23"], copied

            button("已选 2 条").click()
            manager = page.get_by_role("dialog", name="已选样品")
            manager.get_by_role("button", name="左移：QA-23", exact=True).click()
            manager.get_by_role("button", name="关闭面板").click()
            expect(headers.nth(1)).to_contain_text("QA-23")
            expect(common).to_be_checked()
            expect(search).to_have_value("合成专业指标42")
            expect(compare.locator("tr[data-field-key=metric_42] td").first).to_have_text("0")
            headers.nth(1).get_by_role("button").click()
            detail = page.get_by_role("dialog", name="检测记录详情")
            expect(detail).to_contain_text("QA-23")
            detail.get_by_role("button", name="关闭面板").click()
            expect(search).to_have_value("合成专业指标42")
            button("已选 2 条").click()
            manager.get_by_role("button", name="右移：QA-23", exact=True).click()
            manager.get_by_role("button", name="关闭面板").click()
            back.click()
            expect(second).to_be_checked()
            expect(select("QA-16")).to_be_visible()
            expect(button("全部列")).to_have_attribute("aria-pressed", "true")
            page.wait_for_function("y => Math.abs(scrollY - y) <= 1", arg=saved_y)
            assert abs(table_scroll.evaluate("e => e.scrollLeft") - horizontal) <= 1
            assert len(fixture.queries) == calls

            button("条件 1 字段").click()
            page.get_by_role("option", name="合成专业指标47", exact=True).click()
            page.get_by_label("条件 1 运算符", exact=True).select_option("gt")
            threshold = page.get_by_label("条件 1 值", exact=True)
            threshold.fill("4702")
            query.click()
            expect(third).to_be_visible()
            expect(first).to_have_count(0)
            third.check()
            page.set_viewport_size({"width": 390, "height": 700})
            expect(third).to_be_visible()
            calls = len(fixture.queries)
            enter.click()
            expect(page.get_by_role("heading", name="样品对比（3）", exact=True)).to_be_visible()
            expect(headers).to_have_count(4)
            for column, sample in enumerate(("QA-01", "QA-23", "QA-03"), 1):
                expect(headers.nth(column)).to_contain_text(sample)
            wrap = page.locator(".query-compare-scroll")
            dims = wrap.evaluate("""e => {
                e.scrollLeft = e.scrollWidth;
                const end = e.querySelector('thead th:last-child').getBoundingClientRect().right;
                return [e.clientWidth, e.scrollWidth, e.scrollLeft, end, e.getBoundingClientRect().right];
            }""")
            assert dims[1] > dims[0] and dims[2] > 0 and dims[3] <= dims[4] + 1, dims
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            back.click()
            expect(threshold).to_have_value("4702")
            expect(third).to_be_checked()
            button("已选 3 条").click()
            manager.get_by_role("button", name="移除：QA-03", exact=True).click()
            manager.get_by_role("button", name="关闭面板").click()
            expect(third).not_to_be_checked()
            enter.click()
            expect(headers).to_have_count(3)
            back.click()
            assert len(fixture.queries) == calls

            threshold.fill("9999")
            query.click()
            expect(page.get_by_text("未找到满足条件的结果", exact=True)).to_be_visible()
            enter.click()
            expect(headers).to_have_count(3)
            back.click()
            expect(threshold).to_have_value("9999")
            expect(page.get_by_text("未找到满足条件的结果", exact=True)).to_be_visible()

            threshold.fill("4700")
            query.click()
            expect(first).to_be_checked()
            first.uncheck()
            expect(enter).to_be_hidden()
            assert not errors and not fixture.audit["unexpected_requests"], (errors, fixture.audit)
            print(f"PASS: 2- and 3-record comparisons, paging, filters, zero, empty results, "
                  f"390px scrolling and restoration (x={horizontal}, y={saved_y})")
        finally:
            browser.close()


if __name__ == "__main__":
    run()
