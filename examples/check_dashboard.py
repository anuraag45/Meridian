import os
from playwright.sync_api import sync_playwright
from pathlib import Path

with sync_playwright() as engine:
    browser = engine.chromium.launch(
        channel=os.getenv("BROWSER_CHANNEL"), headless=True
    )
    for size, scheme in [(1280, "light"), (390, "dark")]:
        page = browser.new_page(viewport={"width": size, "height": 900}, color_scheme=scheme)
        page.goto(Path("examples/dashboard.html").resolve().as_uri())
        page.locator("input").fill("export")
        page.locator("input").fill("")
        page.get_by_role("button", name="CSV export", exact=False).click()
        page.locator("article:visible summary").nth(1).click()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=f"examples/dashboard-{size}.png")
        page.locator("input").fill("search")
        assert page.locator("article:visible h1").inner_text() == "search"
        page.locator("input").fill("missing")
        assert page.locator("#empty").is_visible()
        page.locator("input").fill("")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        assert page.locator("article:visible h1").count() == 1
        print(size, scheme, "passed")
    browser.close()
