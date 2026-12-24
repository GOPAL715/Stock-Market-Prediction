import re
import unittest
from html.parser import HTMLParser
from pathlib import Path


class _ControlCollector(HTMLParser):
    """Collect form controls and buttons with their labelling context."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.controls = []
        self.buttons = []
        self.label_depth = 0
        self.label_for = set()
        self._button = None

    def handle_starttag(self, tag, attrs):
        attrs = {k.lower(): (v or "") for k, v in attrs}
        tag = tag.lower()
        if tag == "label":
            self.label_depth += 1
            if attrs.get("for"):
                self.label_for.add(attrs["for"])
        elif tag in ("input", "select", "textarea"):
            self.controls.append({
                "tag": tag,
                "attrs": attrs,
                "wrapped": self.label_depth > 0,
                "line": self.getpos()[0],
            })
        elif tag == "button":
            self._button = {
                "attrs": attrs,
                "text": [],
                "line": self.getpos()[0],
            }
        elif tag == "img" and self._button is not None:
            # e.g. an icon-only button with alt text
            if attrs.get("alt"):
                self._button["text"].append(attrs["alt"])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "label" and self.label_depth:
            self.label_depth -= 1
        elif tag == "button" and self._button is not None:
            text = "".join(self._button["text"])
            self.buttons.append({
                "attrs": self._button["attrs"],
                "text": text,
                "line": self._button["line"],
            })
            self._button = None

    def handle_data(self, data):
        if self._button is not None:
            self._button["text"].append(data)


def _has_name(attrs, text="", wrapped=False, label_for=()):
    for key in ("aria-label", "aria-labelledby", "title"):
        if attrs.get(key, "").strip():
            return True
    if wrapped:
        return True
    control_id = attrs.get("id", "").strip()
    if control_id and control_id in label_for:
        return True
    if attrs.get("type", "").lower() in ("submit", "button", "reset"):
        if attrs.get("value", "").strip():
            return True
    if attrs.get("type", "").lower() == "image":
        if attrs.get("alt", "").strip():
            return True
    # Jinja-rendered labels (e.g. {% for r in ranges %}{{ r }})
    # are visible text; only whitespace-only inner markup lacks a name.
    return bool(text.strip())


class AccessibilityContractTests(unittest.TestCase):
    """Static accessibility contract for templates (no browser required)."""

    def setUp(self):
        self.root = Path(__file__).resolve().parent.parent
        self.templates = sorted((self.root / "templates").glob("*.html"))

    def _parsed(self, path):
        parser = _ControlCollector()
        parser.feed(path.read_text(encoding="utf-8"))
        parser.close()
        return parser

    def test_every_form_control_has_an_accessible_name(self):
        failures = []
        for path in self.templates:
            p = self._parsed(path)
            for c in p.controls:
                attrs = c["attrs"]
                if attrs.get("type", "").lower() == "hidden":
                    continue
                if not _has_name(attrs, wrapped=c["wrapped"],
                                 label_for=p.label_for):
                    failures.append(
                        f"{path.name}:{c['line']} <{c['tag']} "
                        f"name={attrs.get('name', '')!r} id={attrs.get('id', '')!r}>")
        self.assertEqual(failures, [], "unlabelled form controls:\n" +
                         "\n".join(failures))

    def test_every_button_has_an_accessible_name(self):
        failures = []
        for path in self.templates:
            p = self._parsed(path)
            for b in p.buttons:
                if not _has_name(b["attrs"], text=b["text"]):
                    failures.append(f"{path.name}:{b['line']} <button>")
        self.assertEqual(failures, [], "unlabelled buttons:\n" +
                         "\n".join(failures))

    def test_every_image_has_alt_text(self):
        failures = []
        for path in self.templates:
            src = path.read_text(encoding="utf-8")
            for m in re.finditer(r"<img\b[^>]*>", src, re.I | re.S):
                if not re.search(r"\balt\s*=", m.group(0), re.I):
                    line = src[:m.start()].count("\n") + 1
                    failures.append(f"{path.name}:{line}")
        self.assertEqual(failures, [], "images without alt:\n" +
                         "\n".join(failures))

    def test_charts_have_role_and_accessible_name(self):
        failures = []
        for path in self.templates:
            src = path.read_text(encoding="utf-8")
            for m in re.finditer(r"<canvas\b[^>]*>", src, re.I | re.S):
                tag = m.group(0)
                line = src[:m.start()].count("\n") + 1
                if not re.search(r'role\s*=\s*"img"', tag, re.I):
                    failures.append(f"{path.name}:{line} canvas missing role=img")
                if not re.search(r'aria-label\s*=\s*"[^"]+"', tag, re.I):
                    failures.append(f"{path.name}:{line} canvas missing aria-label")
        self.assertEqual(failures, [], "chart accessibility gaps:\n" +
                         "\n".join(failures))

    def test_shell_landmarks_skip_link_and_focus_styles(self):
        base = (self.root / "templates" / "base.html").read_text(encoding="utf-8")
        css = (self.root / "static" / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn('<html lang="en">', base)
        self.assertIn('class="skip-link" href="#main"', base)
        self.assertIn('<main id="main"', base)
        self.assertIn("<nav aria-label=", base)
        self.assertIn(":focus-visible", css)


if __name__ == "__main__":
    unittest.main()
