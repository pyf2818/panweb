import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui", "src")


def ui(*parts):
    with open(os.path.join(UI, *parts), encoding="utf-8") as fh:
        return fh.read()


class HostedDetailsContractTests(unittest.TestCase):
    def test_hosted_asset_keeps_links_qr_and_redeploy_actions(self):
        viz = ui("js", "viz.js")
        html = ui("index.html")
        self.assertIn("function renderHosted(a)", viz)
        self.assertIn("renderHosted(found.a)", viz)
        self.assertIn("function vizRedeployHost", viz)
        self.assertNotIn('if (found.hosted) {\n    renderVizEmpty', viz)
        for marker in ('id="dep-host-actions"', 'id="dep-host-redeploy-btn"',
                       'id="dep-hosted-note"', 'id="dep-local-actions"'):
            self.assertIn(marker, html)
        self.assertIn("onclick=\"vizRedeployHost()\"", html)
        self.assertIn("renderLinks({a: a})", viz)

    def test_hosted_redeploy_uses_recoverable_job(self):
        core = ui("js", "core.js")
        self.assertIn("function redeployHost", core)
        self.assertIn('startPublishJob("/api/host-redeploy"', core)


if __name__ == "__main__":
    unittest.main()
