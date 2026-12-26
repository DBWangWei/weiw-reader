"""Check dolphin branding in both readers with all network assets blocked."""

import os
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from document import packed
from reader import Reader
from version import APP_VERSION
from workspace import Workspace


class BrandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel=os.getenv("WEIW_TEST_BROWSER"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.page = p = self.browser.new_page()
        self.addCleanup(p.close)
        p.set_default_timeout(5000)
        self.errors = []
        p.on("pageerror", lambda err: self.errors.append(str(err)))

    def tearDown(self):
        self.assertFalse(self.errors)

    def test_prompt_editor(self):
        self.page.set_content(self.slides().prompt_editor().decode())
        self.check_about(self.page.locator("#aboutButton"))

    def test_offline_algorithms(self):
        programs = Path(__file__).resolve().parents[1] / "examples" / "programs"
        self.page.set_viewport_size({"width": 375, "height": 740})
        for name in ("quicksort.html", "quicksort-partition.html"):
            with self.subTest(name=name):
                self.page.goto((programs / name).as_uri())
                self.check_about(self.page.locator("#aboutButton"))

    def test_workspace(self):
        source = self.root / "报告.md"
        source.write_text("# 样品", encoding="utf-8")
        workspace = Workspace([source], self.root / "工作台")
        self.addCleanup(workspace.close)
        self.check_branding(workspace, ".mast")

    def slides(self):
        source = self.root / "演示.json"
        blocks = {"a": dict(page=1, group="heading", label="标题", text="样品")}
        source.write_text(packed(blocks), encoding="utf-8")
        reader = Reader(source, self.root / "工作台")
        self.addCleanup(reader.close)
        return reader

    def test_slide_reader(self):
        self.check_branding(self.slides(), "#toolbar")

    def test_offline_slide_snapshot(self):
        self.check_branding(self.slides(), "#toolbar", offline=True)

    def check_branding(self, app, masthead, *, offline=False):
        p = self.page
        url = "http://127.0.0.1/"
        if offline:
            html = app.output.read_bytes()
        else:
            html = app.document(dict(app.view(), token=app.token))

        def route_request(route):
            request = route.request.url
            if request == url:
                route.fulfill(body=html, content_type="text/html; charset=utf-8")
            elif not offline and request.startswith(url + "updates?since="):
                route.fulfill(json=app.view(request.split("=")[1]))
            else:
                route.abort()

        p.route("**/*", route_request)
        for width in (1440, 1280, 375, 320):
            with self.subTest(width=width):
                # The slide reader chooses its initial chat layout at page load.
                p.set_viewport_size(dict(width=width, height=740))
                p.goto(url)
                bar = p.locator(masthead)
                name = bar.locator("#brandName")
                icon = bar.locator("img#brandIcon")
                expect(name).to_have_text("dolphin")
                if width == 1440:
                    expect(name).to_be_visible()
                    expect(icon).to_be_visible()
                icon.evaluate("img => img.decode()")
                p.locator('head link[rel~="icon"]').first.evaluate(
                    """link => {
                      const img = new Image();
                      img.src = link.href;
                      return img.decode();
                    }"""
                )
                self.check_layout(
                    bar,
                    "#brandIcon, #brandName, #tabs, button:not(#tabs *), select, #pageStatus",
                )
                self.check_about(bar.locator("#aboutButton"))

    def check_about(self, button):
        p = self.page
        dialog = p.locator("dialog#aboutDialog")
        expect(button).to_be_in_viewport(ratio=1)
        expect(dialog).to_be_hidden()
        button.click()
        expect(dialog).to_be_visible()
        heading = dialog.locator("#aboutHeading")
        expect(heading).to_be_visible()
        expect(heading).to_have_text("关于 dolphin")
        version = dialog.locator(".about-version")
        expect(version).to_be_visible()
        expect(version).to_have_text(f"Version {APP_VERSION}")
        image = dialog.locator("img.about-icon, .about-icon img")
        expect(image).to_be_visible()
        image.evaluate("img => img.decode()")
        self.check_layout(dialog, "img, #aboutHeading, .about-version, #aboutClose")
        repo = "https://github.com/DBWangWei/weiw-dolphin"
        link = dialog.get_by_role("link", name=repo, exact=True)
        expect(link).to_be_visible()
        expect(link).to_have_text(repo)
        expect(link).to_have_attribute("href", repo)
        p.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(button).to_be_focused()
        p.keyboard.press("Enter")
        expect(dialog).to_be_visible()
        dialog.locator("#aboutClose").click()
        expect(dialog).to_be_hidden()
        expect(button).to_be_focused()

    def check_layout(self, container, selector):
        self.assertTrue(container.evaluate("el => el.scrollWidth <= el.clientWidth"))
        # Compare visible controls, allowing an icon or label inside its own button.
        collisions = container.locator(selector).evaluate_all(
            """elements => {
              const visible = elements.filter(el => el.getClientRects().length);
              const collisions = [];
              for (const [i, a] of visible.entries()) {
                for (const b of visible.slice(i + 1)) {
                  if (a.contains(b) || b.contains(a)) continue;
                  const x = a.getBoundingClientRect(), y = b.getBoundingClientRect();
                  if (x.left < y.right && y.left < x.right &&
                      x.top < y.bottom && y.top < x.bottom)
                    collisions.push([a.id || a.className, b.id || b.className]);
                }
              }
              return collisions;
            }"""
        )
        self.assertFalse(collisions)


if __name__ == "__main__":
    unittest.main()
