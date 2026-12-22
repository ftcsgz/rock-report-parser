"""Drag the native scrollbar in the real report picker. HTTP data is synthetic and read-only."""
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from edge_query_report_name import FilenameFixture, ORIGIN

REPORTS = [{"id": f"report-{i}", "file_name": f"合成报告 {i:02}.docx"} for i in range(1, 52)]


def drag_thumb(page, popup):
    # Windows' native vertical scrollbar has an arrow button at each end.
    x, y, bottom, old_top = popup.evaluate("""box => {
        const r = box.getBoundingClientRect();
        const gutter = box.offsetWidth - box.clientWidth - 2 * box.clientLeft;
        if (gutter < 4 || box.scrollHeight <= box.clientHeight) throw Error('No draggable scrollbar');
        const trackTop = r.top + box.clientTop + gutter;
        const track = box.clientHeight - 2 * gutter;
        const thumbCenter = track * (box.scrollTop + box.clientHeight / 2) / box.scrollHeight;
        return [r.left + box.clientLeft + box.clientWidth + gutter / 2,
                trackTop + thumbCenter, trackTop + track - 1, box.scrollTop];
    }""")
    page.mouse.move(x, y)
    page.mouse.down()
    try:
        expect(popup).to_be_visible()
        page.mouse.move(x, bottom, steps=12)
        page.wait_for_function(
            "old => document.querySelector('.report-picker-popup').scrollTop > old", arg=old_top
        )
    finally:
        page.mouse.up()
    expect(popup).to_be_visible()


def run():
    pages_read, errors = [], []
    fixture = FilenameFixture()

    def route(req):
        url = urlsplit(req.request.url)
        if req.request.method == "GET" and url.netloc == urlsplit(ORIGIN).netloc and url.path == "/api/reports":
            query = parse_qs(url.query)
            number, size = int(query["page"][0]), int(query["page_size"][0])
            term = query.get("search", [""])[0]
            matches = [r for r in REPORTS if term in r["file_name"]]
            pages_read.append((term, number))
            return req.fulfill(json={"items": matches[(number-1)*size:number*size], "total": len(matches)})
        return fixture.route(req)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True, ignore_default_args=["--hide-scrollbars"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(5000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", route)
            page.goto(ORIGIN + "/#query")
            expect(page.locator("nav [data-nav]")).to_have_count(3)
            page.get_by_role("button", name="条件 1 字段", exact=True).click()
            page.get_by_role("option", name="报告名称", exact=True).click()
            page.get_by_label("条件 1 运算符", exact=True).select_option("eq")
            picker = page.get_by_role("combobox", name="条件 1 值", exact=True)
            popup = page.locator(".report-picker-popup")
            options = popup.get_by_role("option")
            picker.click()
            expect(options).to_have_count(20)
            for count in (40, 51):
                drag_thumb(page, popup)
                expect(options).to_have_count(count)
                expect(picker).to_be_focused()
            assert pages_read == [("", 1), ("", 2), ("", 3)]
            top = popup.evaluate("box => box.scrollTop")
            popup.hover(position={"x": 80, "y": 150})
            page.mouse.wheel(0, -350)
            page.wait_for_function("top => document.querySelector('.report-picker-popup').scrollTop < top", arg=top)

            page.keyboard.type("51")
            expect(options).to_have_count(1)
            expect(options).to_have_text(REPORTS[-1]["file_name"])
            options.click()
            expect(popup).to_be_hidden()
            expect(picker).to_have_value(REPORTS[-1]["file_name"])
            assert page.url.endswith("#query") and not fixture.queries

            picker.fill("")
            for key in ("Escape", "Tab"):
                picker.click()
                expect(options).to_have_count(20)
                drag_thumb(page, popup)
                page.keyboard.press(key)
                expect(popup).to_be_hidden()
                expect(picker).to_have_value("")
            picker.click()
            page.locator("#breadcrumb-current").click()
            expect(popup).to_be_hidden()
            assert not errors and not fixture.audit["unexpected_requests"] and not fixture.queries, (errors, fixture.audit)
        finally:
            browser.close()


if __name__ == "__main__":
    run()
    print("PASS: native thumb drag, pagination, wheel, typing, selection, Escape, Tab and outside click")
