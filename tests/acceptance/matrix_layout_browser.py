"""Optional real-browser acceptance for Matrix layout; no project runtime dependency.

Run in an isolated Playwright environment, preferably a disabled network namespace.
Inputs: {"reports": {"name": "/absolute/report.html"}, "references": {...}}.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def check_selected_point(page):
    """Check the rendered grid and pointer state in both Event and Matrix."""
    geometry = page.locator(".point-kpis").evaluate("""grid => {
      const outer = grid.getBoundingClientRect();
      return Array.from(grid.children, el => {
        const r = el.getBoundingClientRect();
        return [r.top, r.left - outer.left, outer.right - r.right, r.width];
      });
    }""")
    assert len(geometry) in (9, 10)
    for _, left, right, _ in geometry[:2] + geometry[8:]:
        assert abs(left) < 1 and abs(right) < 1, geometry
    first, second = geometry[2:5], geometry[5:8]
    for row in (first, second):
        assert len({v[0] for v in row}) == 1 and abs(row[0][1]) < 1 and abs(row[-1][2]) < 1, row
        assert max(v[3] for v in row) - min(v[3] for v in row) < 1, row
    assert first[0][0] < second[0][0]
    assert [v[1:] for v in first] == [v[1:] for v in second]
    overlay = page.locator(".chart-overlay")
    overlay.hover()
    assert page.locator("#chart-tooltip").is_visible()
    page.mouse.move(1, 1)
    assert page.locator("#chart-tooltip").is_hidden()
    assert not page.locator("#interactive-equity [hidden]:visible").count()


def check_report(page, path, width, output, name):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(Path(path).resolve().as_uri(), wait_until="load")
    page.locator("#selected-marker").wait_for(state="visible")
    assert not errors, errors
    assert page.locator(".nav-kpis > .kpi").count() == 4
    dimensions = page.evaluate("""() => {
      const rect = node => {
        const r = node.getBoundingClientRect();
        return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom};
      };
      return {
        page:document.documentElement.scrollWidth, viewport:innerWidth,
        header:rect(document.querySelector('.report-header')),
        chart:rect(document.querySelector('.chart-card')),
        kpis:Array.from(document.querySelectorAll('.nav-kpis .kpi')).map(node => ({
          label:rect(node.querySelector('span')), value:rect(node.querySelector('strong'))
        })),
        frontLinks:document.querySelectorAll('[data-report-view="analysis"] .matrix-links a').length
      };
    }""")
    assert dimensions["page"] <= width + 1, dimensions
    assert dimensions["frontLinks"] <= 1, dimensions
    for card in dimensions["kpis"]:
        assert card["value"]["y"] >= card["label"]["bottom"] + 1, card
        assert card["value"]["right"] <= width + 1, card
    paged = Path(path).parent.name == "rebalance-pages"
    if width >= 1024:
        assert dimensions["chart"]["y"] < (360 if paged else 310), dimensions
        assert dimensions["header"]["height"] < 125, dimensions
    else:
        assert dimensions["chart"]["y"] < (515 if paged else 455), dimensions
    page.screenshot(path=str(output / f"{name}-{width}.png"))
    check_selected_point(page)
    # Meaningful behavior checks in the actual browser, beyond a DOM stub.
    page.locator('[data-chart-action="end"]').click()
    last = page.locator("#point-time").inner_text()
    page.locator('[data-chart-action="start"]').click()
    first = page.locator("#point-time").inner_text()
    assert first <= last
    page.locator('[data-chart-action="worst"]').click()
    point = page.locator("#point-time").inner_text()
    assert first <= point <= last
    svg = page.locator("#interactive-equity")
    svg.click(position={"x": max(10, svg.bounding_box()["width"] * .5), "y": 80})
    assert page.locator("#point-time").inner_text()
    for target in ("strategy", "details"):
        page.locator(f'[data-report-target="{target}"]').click()
        assert page.locator(f'[data-report-view="{target}"]').is_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= width + 1
    for target in ("trades", "warnings", "positions", "overview"):
        page.locator(f'[data-local-target="{target}"]').click()
        assert page.locator(f'[data-local-panel="{target}"]').is_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= width + 1, target
    # All technical evidence remains reachable in Details, despite removal from the hero.
    if Path(path).parent.name == "rebalance-pages":
        assert page.locator('[data-report-view="analysis"] .matrix-pagination a').count() >= 2
    else:
        assert page.locator('[data-local-panel="overview"] .matrix-evidence a').count() >= 3
    for link in page.locator('[data-local-panel="overview"] .matrix-evidence a').all():
        href = link.get_attribute("href")
        relative = href.split("#", 1)[0]
        assert (Path(path).parent / relative).resolve().is_file(), href
    assert not errors, errors
    return dimensions


def check_event_report(page, path, width, output, name):
    """Check the common toolbar in the actual Event profile, including risk tabs."""
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(Path(path).resolve().as_uri(), wait_until="load")
    page.locator("#selected-marker").wait_for(state="visible")
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
    page.screenshot(path=str(output / f"{name}-{width}.png"))
    check_selected_point(page)
    for action in ("end", "start", "worst", "next-trade", "previous-trade", "next-position", "previous-position"):
        button = page.locator(f'[data-chart-action="{action}"]')
        if button.is_enabled():
            button.click(timeout=3000)
            assert page.locator("#point-time").inner_text()
    page.locator(".chart-overlay").click()
    for target in ("rankings", "instructions", "risk-events"):
        page.locator(f'[data-snapshot-tab="{target}"]').click()
        assert page.locator(f'[data-snapshot-panel="{target}"]').is_visible()
    for target in ("strategy", "details"):
        page.locator(f'[data-report-target="{target}"]').click()
        assert page.locator(f'[data-report-view="{target}"]').is_visible()
    assert not errors, errors
    return {"page_width": page.evaluate("document.documentElement.scrollWidth"), "viewport": width}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if ("data", "backtest") not in tuple(zip(output.parts, output.parts[1:])):
        raise ValueError("browser evidence must live under data/backtest")
    output.mkdir(parents=True, exist_ok=False)
    inputs = json.loads(args.inputs.read_text())
    results = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=[
            "--no-sandbox", "--disable-dev-shm-usage", "--font-render-hinting=none",
        ])
        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
        # The process may also run in an offline namespace. Never contact external sites.
        context.route("http://**/*", lambda route: route.abort())
        context.route("https://**/*", lambda route: route.abort())
        version = browser.version
        for name, path in inputs.get("references", {}).items():
            page = context.new_page()
            page.goto(Path(path).resolve().as_uri(), wait_until="load")
            page.screenshot(path=str(output / f"{name}-1280.png"))
            page.close()
        for name, path in inputs["reports"].items():
            for width in (1440, 1280, 1024, 390, 360):
                page = context.new_page()
                dimensions = check_report(page, path, width, output, name)
                results.append({"name": name, "width": width, "status": "passed", "dimensions": dimensions})
                print(json.dumps({"name": name, "width": width, "status": "passed"}), flush=True)
                page.close()
        for name, path in inputs.get("event_reports", {}).items():
            for width in (1440, 1280, 1024, 390, 360):
                page = context.new_page()
                dimensions = check_event_report(page, path, width, output, name)
                results.append({"name": name, "width": width, "engine": "event",
                                "status": "passed", "dimensions": dimensions})
                print(json.dumps({"name": name, "width": width, "status": "passed"}), flush=True)
                page.close()
        browser.close()
    (output / "results.json").write_text(json.dumps({
        "chromium": version, "checks": results, "external_requests_allowed": False,
    }, indent=2) + "\n")
    print(json.dumps({"chromium": version, "passed": len(results), "output": str(output)}))


if __name__ == "__main__":
    main()
