"""Shared browser expectations for both Video Craft workbenches."""
from pathlib import Path
from urllib.parse import unquote


def assert_workbench_brand(case, page, stage):
    case.assertIn(stage, page.title())
    case.assertEqual(page.locator("#wb-stage-badge").inner_text(), stage)
    mark = page.get_by_role("img", name="Video Craft", exact=True)
    case.assertTrue(mark.is_visible())
    case.assertEqual(mark.get_attribute("viewBox"), "0 0 24 24")
    box = mark.bounding_box()
    case.assertEqual((box["width"], box["height"]), (20, 20))
    case.assertEqual(mark.locator("path").evaluate_all("paths => paths.map(p => p.getAttribute('d'))"), [
        "M2.5 8H8.5V12H2.5ZM2.5 14H8.5V18H2.5ZM15.5 8H21.5V12H15.5Z",
        "M8 3H16V6L13.5 8.5V21H10.5V8.5L8 6Z",
    ])
    icon = page.locator('link[rel="icon"]').get_attribute("href")
    expected = (Path(__file__).parents[1] / "assets/video-craft.svg").read_text(encoding="utf-8")
    case.assertEqual(unquote(icon), "data:image/svg+xml," + expected)
