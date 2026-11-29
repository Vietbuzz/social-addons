from odoo import http
from odoo.http import request

from odoo.addons.account.controllers.terms import TermsController
from odoo.addons.web.controllers.home import Home

LEGAL_PATHS = ["/privacy", "/data-deletion", "/terms", "/terms-of-service"]
# Meta validates the policy URLs with these crawlers; they honour robots.txt.
META_CRAWLERS = ["facebookexternalhit", "meta-externalagent", "facebookcatalog"]

DEFAULTS = {
    "operator_name": "Fit2hand",
    "service_name": "",
    "contact_email": "privacy@fit2hand.io.vn",
    "address": "",
    "deletion_days": 30,
    "updated_on": "29/11/2026",
}


class LegalPages(http.Controller):
    def _values(self):
        icp = request.env["ir.config_parameter"].sudo()
        values = {
            key: (icp.get_int(f"livestream_legal.{key}") if isinstance(default, int)
                  else icp.get_str(f"livestream_legal.{key}")) or default
            for key, default in DEFAULTS.items()
        }
        values["service_name"] = values["service_name"] or values["operator_name"]
        values["base_url"] = request.httprequest.host_url.rstrip("/")
        return values

    def _render(self, template, title):
        html = request.env["ir.ui.view"].sudo()._render_template(
            template, {**self._values(), "page_title": title},
        )
        return request.make_response(html, headers=[("Content-Type", "text/html; charset=utf-8")])

    @http.route("/privacy", type="http", auth="public", methods=["GET"], sitemap=False)
    def privacy(self):
        return self._render("livestream_legal.privacy_page", "Privacy Policy")

    @http.route("/data-deletion", type="http", auth="public", methods=["GET"], sitemap=False)
    def data_deletion(self):
        return self._render("livestream_legal.data_deletion_page", "Data Deletion Instructions")

    @http.route("/terms-of-service", type="http", auth="public", methods=["GET"], sitemap=False)
    def terms(self):
        return self._render("livestream_legal.terms_page", "Terms of Service")


class LegalTermsAlias(TermsController):
    """/terms belongs to Odoo's invoice terms page, which 404s while invoice terms are off:
    serve our Terms of Service there instead, unless the company publishes HTML invoice terms."""

    @http.route()
    def terms_conditions(self, **kwargs):
        icp = request.env["ir.config_parameter"].sudo()
        if icp.get_bool("account.use_invoice_terms") and request.env.company.terms_type == "html":
            return super().terms_conditions(**kwargs)
        return LegalPages()._render("livestream_legal.terms_page", "Terms of Service")


class LegalRobots(Home):
    """Odoo's default robots.txt disallows everything, so Meta rejects the policy URLs
    ("should represent a valid URL"). Allow the public legal pages, keep the rest closed."""

    def _get_allowed_robots_routes(self):
        return [*super()._get_allowed_robots_routes(), *LEGAL_PATHS]

    @http.route()
    def robots(self, **kwargs):
        allowed = list(dict.fromkeys(self._get_allowed_robots_routes()))
        rules = [f"Allow: {route}" for route in allowed] + ["Disallow: /"]
        blocks = [[f"User-agent: {agent}" for agent in META_CRAWLERS] + rules,
                  ["User-agent: *"] + rules]
        body = "\n\n".join("\n".join(block) for block in blocks) + "\n"
        return request.make_response(body, [("Content-Type", "text/plain")])
