from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install", "livestream")
class TestLegalPages(HttpCase):
    def test_pages_public_and_bilingual(self):
        for path, vi, en in [
            ("/privacy", "Chính sách quyền riêng tư", "Privacy Policy"),
            ("/data-deletion", "Hướng dẫn xoá dữ liệu", "Data Deletion Instructions"),
            ("/terms-of-service", "Điều khoản sử dụng", "Terms of Service"),
        ]:
            res = self.url_open(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertIn("text/html", res.headers["Content-Type"])
            self.assertIn(vi, res.text, path)
            self.assertIn(en, res.text, path)
            self.assertIn("Fit2hand", res.text, path)
            self.assertIn("privacy@fit2hand.io.vn", res.text, path)
            self.assertNotIn("/web/login", res.url)

    def test_privacy_mentions_meta_data_and_deletion(self):
        text = self.url_open("/privacy").text
        for needle in ("Facebook", "Instagram", "SePay", "/data-deletion", "30"):
            self.assertIn(needle, text)

    def test_settings_are_used_and_escaped(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str("livestream_legal.operator_name", "ACME <b>Shop</b>")
        icp.set_str("livestream_legal.contact_email", "dpo@acme.vn")
        icp.set_int("livestream_legal.deletion_days", 15)
        text = self.url_open("/data-deletion").text
        self.assertIn("ACME &lt;b&gt;Shop&lt;/b&gt;", text)
        self.assertNotIn("<b>Shop</b>", text)
        self.assertIn("dpo@acme.vn", text)
        self.assertIn("15", text)
