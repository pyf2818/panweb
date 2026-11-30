import os
import unittest
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui", "src")


def read(*parts):
    with open(os.path.join(UI, *parts), encoding="utf-8") as fh:
        return fh.read()


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.ids = set()
        self.id_list = []
        self.labels = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if attrs.get("id"):
            self.ids.add(attrs["id"])
            self.id_list.append(attrs["id"])
        if tag == "label" and attrs.get("for"):
            self.labels.add(attrs["for"])


class AccessibilityContractTests(unittest.TestCase):
    def test_static_form_controls_have_accessible_names(self):
        markup = Markup()
        markup.feed(read("index.html") + read("partials", "pages.html") +
                    read("partials", "overlays.html"))
        for tag, attrs in markup.tags:
            if tag not in ("input", "select", "textarea"):
                continue
            control = attrs.get("id", "<unknown>")
            self.assertTrue(attrs.get("aria-label") or attrs.get("aria-labelledby") or
                            attrs.get("id") in markup.labels,
                            "%s 缺少 label 或 aria-label" % control)
        self.assertEqual(len(markup.id_list), len(markup.ids), "静态 HTML 有重复 id")

    def test_click_targets_use_native_controls(self):
        for name in os.listdir(os.path.join(UI, "js")):
            if not name.endswith(".js") or name.startswith(("qrcode", "._")):
                continue
            src = read("js", name)
            self.assertNotIn("'<div class=\"asset-item", src, name)
            self.assertNotIn("'<div class=\"cand", src, name)
            self.assertNotIn("'<div class=\"kz-item", src, name)
            self.assertNotIn("'<div class=\"say", src, name)
        markup = Markup()
        for part in ("index.html", "partials/pages.html", "partials/overlays.html"):
            markup.feed(read(*part.split("/")))
        masks = {"drawer-mask", "rail-backdrop", "viz-backdrop"}
        for tag, attrs in markup.tags:
            if tag == "div" and "onclick" in attrs:
                self.assertIn(attrs.get("id"), masks, "只有背景遮罩应为 div 点击目标")

    def test_tabs_and_toggle_buttons_expose_state(self):
        pages = read("partials", "pages.html")
        overlays = read("partials", "overlays.html")
        pub = read("js", "publish_form.js")
        self.assertIn('role="tablist"', pages)
        self.assertEqual(pages.count('role="tabpanel"'), 4)
        self.assertEqual(pages.count('role="tab"'), 4)
        self.assertIn('aria-selected="true"', pages)
        self.assertIn('aria-controls="pane-port"', pages)
        self.assertIn("setAttribute(\"aria-selected\"", pub)
        self.assertIn("tabIndex", pub)
        self.assertIn("ArrowRight", pub)
        self.assertIn('id="ct-24"', overlays)
        self.assertIn('aria-pressed="true"', overlays)
        self.assertIn("aria-pressed", read("js", "apps.js"))

    def test_modal_focus_is_trapped_and_restored(self):
        a11y = read("js", "a11y.js")
        manifest = read("manifest.json")
        for marker in ("function openLayer", "function closeLayer", "inert = true",
                       'e.key === "Escape"', 'e.key !== "Tab"', "layerReturnFocus.focus", "setTimeout",
                       'classList.contains("drawer-backdrop")', 'remove("rail-open")',
                       'remove("viz-open")',
                       "document.addEventListener(\"keydown\", trapLayerFocus, true)"):
            self.assertIn(marker, a11y)
        self.assertIn('"js/a11y.js"', manifest)
        for name in ("apps.js", "license.js", "picker.js", "sharing.js",
                     "workbench.js", "workspace.js", "viz_qr.js"):
            self.assertIn("openLayer", read("js", name), name)
            self.assertIn("closeLayer", read("js", name), name)
        self.assertNotIn('querySelectorAll(".overlay.show")', read("js", "sharing.js"))

    def test_command_palette_uses_combobox_semantics(self):
        overlays = read("partials", "overlays.html")
        workspace = read("js", "workspace.js")
        self.assertIn('role="combobox"', overlays)
        self.assertIn('aria-controls="kz-list"', overlays)
        self.assertIn('role="listbox"', overlays)
        self.assertIn('role="option"', workspace)
        self.assertIn('aria-selected="', workspace)
        self.assertIn('aria-activedescendant', workspace)
        self.assertIn('setAttribute("aria-expanded", "false")', workspace)

    def test_notification_panel_and_assets_expose_state(self):
        pages = read("partials", "pages.html")
        notify = read("js", "notify.js")
        wb = read("js", "workbench.js")
        self.assertIn('aria-controls="bell-panel"', pages)
        self.assertIn('aria-expanded="false"', pages)
        self.assertIn('role="region"', pages)
        self.assertIn('setAttribute("aria-expanded", "true")', notify)
        self.assertIn('setAttribute("aria-expanded", "false")', notify)
        self.assertIn(" disabled", notify)
        self.assertIn('querySelector("#bell-panel .ctab")', notify)
        self.assertNotIn('getElementById("bell-panel .ctab")', notify)
        self.assertIn('<button type="button" class="asset-item', wb)
        self.assertIn('aria-pressed="', wb)
        self.assertIn('setAttribute("aria-current", "page")', read("js", "workspace.js"))

    def test_touch_targets_and_focus_indicators_are_sized(self):
        base = read("styles", "base.css")
        overlays = read("styles", "overlays.css")
        workbench = read("styles", "workbench.css")
        console = read("styles", "responsive.css")
        self.assertIn(":focus-visible", base)
        self.assertIn("@media (pointer: coarse)", overlays)
        self.assertIn("min-height: 44px", overlays)
        self.assertIn("@media (max-width: 900px)", workbench)
        self.assertIn("min-height: 48px", workbench)
        self.assertIn("min-height: 48px", console)
        self.assertIn("visibility: hidden", console)
        self.assertIn("body.rail-open .rail", console)
        self.assertIn("body.viz-open .viz", console)


if __name__ == "__main__":
    unittest.main()
