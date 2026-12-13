"""Slice C demo checks: files exist, zero external resources, labelled simulation."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def read(path):
    return path.read_text(encoding="utf-8")


class TestDemoFiles(unittest.TestCase):
    def test_files_exist(self):
        for path in (ROOT / "index.html", WEB / "index.html",
                     WEB / "style.css", WEB / "app.js"):
            self.assertTrue(path.is_file(), f"missing {path}")

    def test_root_loads_demo(self):
        html = read(ROOT / "index.html")
        self.assertIn("web/", html)

    def test_no_external_resources(self):
        for path in (ROOT / "index.html", WEB / "index.html",
                     WEB / "style.css", WEB / "app.js"):
            text = read(path)
            self.assertNotRegex(text, r"https?://", f"external URL in {path}")
            self.assertNotRegex(text, r'(?:src|href)\s*=\s*["\']//',
                                f"protocol-relative resource in {path}")
            self.assertNotIn("@import", text, f"CSS import in {path}")
            self.assertNotRegex(text, r"url\(\s*['\"]?https?:",
                                f"external CSS url in {path}")

    def test_simulation_label_present(self):
        html = read(WEB / "index.html").lower()
        self.assertIn("in-browser simulation", html)
        self.assertIn("authoritative", html)
        self.assertIn("digitisation is not preservation", html)

    def test_loading_state_and_reduced_motion(self):
        html = read(WEB / "index.html")
        self.assertIn('id="loading"', html)
        css = read(WEB / "style.css")
        self.assertIn("prefers-reduced-motion", css)
        js = read(WEB / "app.js")
        self.assertIn("prefers-reduced-motion", js)

    def test_policies_and_scenarios_present(self):
        html = read(WEB / "index.html")
        for policy in ("archive", "archive_no_digitise", "hot"):
            self.assertIn(f'value="{policy}"', html)
        for scenario in ("rare_access", "popular", "bursty", "fragile_heavy"):
            self.assertIn(f'value="{scenario}"', html)

    def test_keyboard_operable_controls(self):
        html = read(WEB / "index.html")
        # Native buttons/inputs/selects are keyboard operable by default.
        self.assertRegex(html, r"<button[^>]*id=\"playBtn\"")
        self.assertRegex(html, r"<button[^>]*id=\"stepBtn\"")
        self.assertIn('type="radio"', html)
        self.assertIn("<select", html)
        css = read(WEB / "style.css")
        self.assertIn(":focus-visible", css)

    def test_counters_in_words(self):
        js = read(WEB / "app.js")
        for phrase in ("Mean latency", "Total cost", "Mean condition",
                       "Digitised items", "Restoration backlog",
                       "queued for restoration", "in reading room"):
            self.assertIn(phrase, js)


if __name__ == "__main__":
    unittest.main()
