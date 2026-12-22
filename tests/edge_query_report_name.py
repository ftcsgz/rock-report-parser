"""Edge regression for independent report-name drafts and suggestions with a local HTTP fixture."""
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from edge_query_columns import Fixture, KIND, ORIGIN


class FilenameFixture(Fixture):
    def __init__(self):
        super().__init__({"unexpected_requests": []})
        self.columns.insert(1, dict(key="file_name", label="报告名称", group="common",
                                    value_type="text", common_priority=True, search_only=True,
                                    supported_ops=["contains", "eq"], aliases=["来源报告", "文件名"]))
        self.searches = []

    def matching(self, payload):
        return []

    def route(self, route):
        url = urlsplit(route.request.url)
        if url.path != "/api/reports" or route.request.method != "GET":
            return super().route(route)
        params = parse_qs(url.query)
        kind = params.get("report_type", [""])[0]
        word = params.get("search", [""])[0]
        self.searches.append((kind, word))
        names = ["同名报告.docx", "同名报告.docx", "岩样记录.docx"]
        if not kind:
            names.append("其他类型的报告.docx")
        items = [dict(id=str(i), file_name=name) for i, name in enumerate(names) if word in name]
        return route.fulfill(json={"items": items, "total": len(items)})


def run():
    fixture = FilenameFixture()
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route("**/*", fixture.route)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(ORIGIN + "/#query")

            def exact_input(number):
                page.get_by_role("button", name=f"条件 {number} 字段", exact=True).click()
                page.get_by_role("option", name="报告名称", exact=True).click()
                operator = page.get_by_label(f"条件 {number} 运算符", exact=True)
                expect(operator).to_have_value("contains")
                operator.select_option("eq")
                return page.get_by_role("combobox", name=f"条件 {number} 值", exact=True)

            first = exact_input(1)
            first.fill("同名")
            suggestions = page.get_by_role("listbox", name="报告候选")
            expect(suggestions.get_by_role("option")).to_have_count(1)
            suggestions.get_by_role("option", name="同名报告.docx").click()
            expect(first).to_have_value("同名报告.docx")

            page.get_by_role("button", name="添加条件", exact=False).click()
            second = exact_input(2)
            assert first.get_attribute("aria-controls") != second.get_attribute("aria-controls")
            manual = "手输_50% 完整名.docx"
            second.fill(manual)
            expect(page.get_by_text("没有匹配的报告", exact=True)).to_be_visible()
            second.press("Tab")
            expect(first).to_have_value("同名报告.docx")
            expect(second).to_have_value(manual)
            assert not fixture.queries
            page.get_by_role("button", name="查询记录", exact=True).click()
            expect(page.get_by_text("未找到满足条件的结果", exact=True)).to_be_visible()
            assert fixture.queries[0]["filters"] == [
                {"field": "file_name", "op": "eq", "value": name} for name in ("同名报告.docx", manual)]

            page.get_by_role("button", name="删除条件 1", exact=True).click()
            expect(first).to_have_value(manual)
            page.get_by_label("查询报告类型").select_option(KIND)
            first.fill("岩样")
            option = suggestions.get_by_role("option", name="岩样记录.docx", exact=True)
            expect(option).to_be_visible()
            assert (KIND, "岩样") in fixture.searches
            first.press("ArrowDown")
            first.press("Enter")
            expect(first).to_have_value("岩样记录.docx")
            expect(suggestions).to_be_hidden()
            assert len(fixture.queries) == 1
            assert not errors and not fixture.audit["unexpected_requests"], (errors, fixture.audit)
        finally:
            browser.close()


if __name__ == "__main__":
    run()
    print("PASS: independent drafts, duplicate filenames, manual equality, scoped keyboard suggestions and explicit query")
