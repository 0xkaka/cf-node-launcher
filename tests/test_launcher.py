#!/usr/bin/env python3
"""Offline unit & mock API tests for 一键部署工具 (cf-node-launcher)."""

from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cf_api
import proxy_screener
import server
import sub_builder


class TestSubBuilder(unittest.TestCase):
    SAMPLE_UUID = "11111111-2222-4333-8444-555555555555"

    def test_normalize_helpers(self) -> None:
        self.assertEqual(sub_builder.normalize_host("https://Demo.Pages.Dev/sub"), "demo.pages.dev")
        self.assertEqual(sub_builder.normalize_uuid(self.SAMPLE_UUID.upper()), self.SAMPLE_UUID)
        self.assertEqual(sub_builder.normalize_ws_path("ws"), "/ws")
        self.assertEqual(sub_builder.full_ws_path("/"), "/?ed=2048")
        self.assertEqual(sub_builder.full_ws_path("/ws"), "/ws?ed=2048")
        with self.assertRaises(ValueError):
            sub_builder.normalize_uuid("not-a-uuid")
        with self.assertRaises(ValueError):
            sub_builder.normalize_host("invalid host")

    def test_subscription_bundle_formats(self) -> None:
        bundle = sub_builder.build_subscription_bundle(
            host="cfnode-demo.pages.dev",
            user_uuid=self.SAMPLE_UUID,
            ws_path="/edge",
            node_prefix="测试节点",
        )
        self.assertEqual(bundle["host"], "cfnode-demo.pages.dev")
        self.assertEqual(len(bundle["nodes"]), 1 + len(sub_builder.DEFAULT_ENDPOINTS))
        self.assertIn("target=clash", bundle["clash_url"])
        self.assertIn("target=singbox", bundle["singbox_url"])
        self.assertIn("clash://install-config?", bundle["deep_links"]["clash"])
        self.assertIn("shadowrocket://add/sub://", bundle["deep_links"]["shadowrocket"])
        self.assertIn("v2rayng://install-sub?", bundle["deep_links"]["v2rayng"])

        # Clash YAML sanity
        self.assertIn("type: vless", bundle["clash_yaml"])
        self.assertIn("servername: cfnode-demo.pages.dev", bundle["clash_yaml"])
        self.assertIn('path: "/edge?ed=2048"', bundle["clash_yaml"])

        # sing-box JSON validity
        sb = json.loads(bundle["singbox_json"])
        self.assertEqual(sb["outbounds"][0]["type"], "selector")
        vless_nodes = [o for o in sb["outbounds"] if o["type"] == "vless"]
        self.assertEqual(len(vless_nodes), len(bundle["nodes"]))
        self.assertEqual(vless_nodes[0]["uuid"], self.SAMPLE_UUID)

        # Base64 decode sanity
        decoded = base64.b64decode(bundle["base64_content"]).decode("utf-8")
        self.assertTrue(decoded.startswith(f"vless://{self.SAMPLE_UUID}@cfnode-demo.pages.dev:443"))


class TestCloudflareApiFlows(unittest.TestCase):
    SAMPLE_TOKEN = "cfut_test_token_1234567890abcdef"
    SAMPLE_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

    def test_render_worker_and_multipart(self) -> None:
        rendered = cf_api.render_edgetunnel_worker(
            user_uuid=self.SAMPLE_UUID,
            proxy_ip="proxy.example.com:443",
            outbound_proxy="socks5://u:p@1.2.3.4:1080",
            ws_path="/myws",
            admin_password="Secret'Pass\\1",
            node_prefix="测试节点",
        ).decode("utf-8")
        self.assertIn("import { connect } from 'cloudflare:sockets';", rendered)
        self.assertIn("connectViaSocks5", rendered)
        self.assertIn("connectViaHttpProxy", rendered)
        self.assertIn(self.SAMPLE_UUID, rendered)
        self.assertIn("proxy.example.com:443", rendered)
        self.assertIn("socks5://u:p@1.2.3.4:1080", rendered)
        self.assertIn("/myws", rendered)
        self.assertNotIn("__YUNFAN_UUID__", rendered)
        self.assertNotIn("__YUNFAN_OUTBOUND_PROXY__", rendered)
        self.assertIn("Secret\\'Pass\\\\1", rendered)

        ctype, body = cf_api.build_multipart_form(
            fields=[("manifest", '{"/robots.txt":"abc"}'), ("branch", "main")],
            files=[("_worker.js", "_worker.js", "application/javascript", b"export default {};")],
        )
        self.assertTrue(ctype.startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="_worker.js"; filename="_worker.js"', body)
        self.assertIn(b"export default {};", body)

    def test_domain_hostname_normalization(self) -> None:
        self.assertEqual(cf_api._normalize_bind_hostname("myname.ccwu.cc"), "node.myname.ccwu.cc")
        self.assertEqual(cf_api._normalize_bind_hostname("myname.cc.cd"), "node.myname.cc.cd")
        self.assertEqual(cf_api._normalize_bind_hostname("w1.myname.cc.cd"), "w1.myname.cc.cd")
        self.assertEqual(cf_api._normalize_bind_hostname("example.com"), "node.example.com")

    def test_verify_and_deploy_mocked_pipeline(self) -> None:
        calls = []

        def fake_cf_request(method, path, token, **kwargs):
            calls.append((method, path))
            if path == "/user/tokens/verify":
                return {"success": True, "result": {"status": "active"}}
            if path.startswith("/accounts?"):
                return {"success": True, "result": [{"id": "acct-123", "name": "Demo Account"}]}
            if path.startswith("/zones?"):
                return {"success": True, "result": [{"id": "zone-1", "name": "demo.ccwu.cc", "status": "active"}]}
            if path == "/accounts/acct-123/pages/projects" and method == "GET":
                return {"success": True, "result": []}
            if path == "/accounts/acct-123/storage/kv/namespaces" and method == "POST":
                return {"success": True, "result": {"id": "kv-999"}}
            if "/values/meta" in path and method == "PUT":
                return {"success": True, "result": {}}
            if path == "/accounts/acct-123/pages/projects" and method == "POST":
                return {"success": True, "result": {"name": "cfnode-test1", "subdomain": "cfnode-test1.pages.dev"}}
            if path.endswith("/upload-token"):
                return {"success": True, "result": {"jwt": "jwt-upload-abc"}}
            if path in ("/pages/assets/upload", "/pages/assets/upsert-hashes"):
                return {"success": True, "result": []}
            if path.endswith("/deployments") and method == "POST":
                return {"success": True, "result": {"id": "dep-1", "url": "https://cfnode-test1.pages.dev"}}
            if path.startswith("/zones/zone-1/dns_records?"):
                return {"success": True, "result": []}
            if path == "/zones/zone-1/dns_records" and method == "POST":
                return {"success": True, "result": {"id": "rec-1"}}
            if path.endswith("/domains") and method == "POST":
                return {"success": True, "result": {"name": "node.demo.ccwu.cc", "status": "pending"}}
            if "/values/meta" in path and method == "GET":
                return json.dumps({"uuid": self.SAMPLE_UUID, "admin_password": "pw123"})
            raise AssertionError(f"Unexpected call: {method} {path}")

        with patch.object(cf_api, "cf_request", side_effect=fake_cf_request):
            v = cf_api.verify_token_and_inspect(self.SAMPLE_TOKEN)
            self.assertTrue(v["ok"])
            self.assertTrue(v["has_dns_permission"])
            self.assertEqual(v["default_account_id"], "acct-123")

            d = cf_api.deploy_edgetunnel_pages(
                token=self.SAMPLE_TOKEN,
                account_id="acct-123",
                project_name="cfnode-test1",
                user_uuid=self.SAMPLE_UUID,
                admin_password="pw123",
                custom_domain="demo.ccwu.cc",
            )
            self.assertTrue(d["ok"])
            self.assertEqual(d["active_host"], "node.demo.ccwu.cc")
            self.assertEqual(d["pages_host"], "cfnode-test1.pages.dev")
            self.assertEqual(d["subscription"]["host"], "node.demo.ccwu.cc")
            self.assertIn(("POST", "/accounts/acct-123/pages/projects/cfnode-test1/deployments"), calls)

    def test_server_dispatch_quick_sub_and_invalid_token(self) -> None:
        status, res = server.dispatch_api_post(
            "/api/quick-sub",
            {"host": "demo.pages.dev", "uuid": self.SAMPLE_UUID},
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["subscription"]["host"], "demo.pages.dev")

        status2, res2 = server.dispatch_api_post("/api/verify-token", {"token": "short"})
        self.assertEqual(status2, 400)
        self.assertFalse(res2["ok"])

    def test_kv_hot_update_without_pages_redeploy(self) -> None:
        calls = []

        def fake_cf_request(method, path, token, **kwargs):
            calls.append((method, path))
            if "/values/meta" in path and method == "GET":
                return json.dumps({"uuid": self.SAMPLE_UUID, "ws_path": "/", "node_prefix": "CF节点"})
            if "/values/meta" in path and method == "PUT":
                return {"success": True, "result": {}}
            raise AssertionError(f"Unexpected call: {method} {path}")

        with patch.object(cf_api, "cf_request", side_effect=fake_cf_request):
            res = cf_api.update_kv_meta(
                token=self.SAMPLE_TOKEN,
                account_id="acct-123",
                project_name="cfnode-test1",
                kv_id="kv-999",
                proxy_ip="1.2.3.4:443",
                outbound_proxy="socks5://user:pass@9.9.9.9:1080",
                endpoints=[{"host": "visa.cn", "port": 443, "label": "极速01"}],
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["proxy_ip"], "1.2.3.4:443")
            self.assertEqual(res["outbound_proxy"], "socks5://user:pass@9.9.9.9:1080")
            self.assertEqual(res["endpoints_count"], 1)
            self.assertFalse(any("deployments" in p for _, p in calls))


class TestProxyScreener(unittest.TestCase):
    def test_parse_and_classify_candidates(self) -> None:
        items = proxy_screener.parse_candidates_text(
            "# comment\n1.2.3.4:443#香港候选\n5.6.7.8 8443\n1.2.3.4:443\nproxy.example.com\n"
        )
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["raw"], "1.2.3.4:443")
        self.assertEqual(items[1]["raw"], "5.6.7.8:8443")
        self.assertEqual(items[2]["raw"], "proxy.example.com:443")

        strong = proxy_screener.classify_candidate(
            True,
            "82.68.1.1",
            {"isp": "Zen Internet Ltd", "hosting": False, "proxy": False, "mobile": False, "reverse": "host.zen.co.uk"},
        )
        self.assertEqual(strong[0], "RESIDENTIAL_STRONG")

        cand = proxy_screener.classify_candidate(
            True,
            "218.102.1.1",
            {"isp": "PCCW Limited", "hosting": False, "proxy": False, "mobile": False, "reverse": ""},
        )
        self.assertEqual(cand[0], "RESIDENTIAL_CANDIDATE")

        dc = proxy_screener.classify_candidate(
            True,
            "1.1.1.1",
            {"isp": "Amazon AWS", "hosting": True, "proxy": False, "mobile": False, "reverse": ""},
        )
        self.assertEqual(dc[0], "DATACENTER")

        self.assertEqual(proxy_screener.classify_candidate(False, None, {})[0], "UNREACHABLE")
        self.assertEqual(
            proxy_screener.classify_candidate(True, "218.102.1.1", {"isp": "PCCW"}, cf_proxy_ok=False)[0],
            "NOT_CF_PROXY",
        )
        ver_grade, ver_label, _ = proxy_screener.classify_candidate(
            True,
            "82.68.1.1",
            {"isp": "Zen Internet Ltd", "hosting": False, "proxy": False, "mobile": False, "reverse": "host.zen.co.uk"},
            cf_proxy_ok=True,
        )
        self.assertEqual(ver_grade, "RESIDENTIAL_STRONG")
        self.assertIn("真反代", ver_label)

    def test_auto_hunt_mocked_pipeline_and_api(self) -> None:
        fake_harvested = [
            {"raw": "218.102.1.9:443", "host": "218.102.1.9", "port": 443, "remark": "HK DNS池", "source": "HK DNS池"},
            {"raw": "47.239.4.246:443", "host": "47.239.4.246", "port": 443, "remark": "HK DNS池", "source": "HK DNS池"},
            {"raw": "162.158.242.66:443", "host": "162.158.242.66", "port": 443, "remark": "TW DNS池", "source": "TW DNS池"},
        ]
        fake_coarse = {
            "218.102.1.9": {
                "country_code": "HK",
                "city": "Hong Kong",
                "isp": "HKT Limited",
                "org": "HKT",
                "hosting": False,
                "proxy": False,
                "mobile": False,
                "reverse": "host-demo.netvigator.com",
            },
            "47.239.4.246": {
                "country_code": "HK",
                "city": "Hong Kong",
                "isp": "Alibaba Cloud",
                "org": "Alibaba",
                "hosting": True,
                "proxy": False,
                "mobile": False,
                "reverse": "",
            },
            "162.158.242.66": {
                "country_code": "TW",
                "city": "Taipei",
                "isp": "Cloudflare, Inc.",
                "org": "Cloudflare",
                "hosting": True,
                "proxy": False,
                "mobile": False,
                "reverse": "",
            },
        }

        def fake_probe(ip, port, timeout=3.5, caller_ip=None):
            if ip == "218.102.1.9":
                return {
                    "reachable": True,
                    "latency_ms": 120,
                    "cf_proxy_ok": True,
                    "cf_colo": "HKG",
                    "trace_ip": "218.102.1.9",
                    "conn_error": None,
                }
            return {
                "reachable": True,
                "latency_ms": 80,
                "cf_proxy_ok": True,
                "cf_colo": "HKG",
                "trace_ip": ip,
                "conn_error": None,
            }

        def fake_ipquery(ip):
            return dict(fake_coarse[ip])

        with patch.object(proxy_screener, "harvest_public_pools", return_value=(fake_harvested, ["HK DNS池(2)"])), \
             patch.object(proxy_screener, "_get_local_public_ip", return_value="1.2.3.4"), \
             patch.object(proxy_screener, "_batch_lookup_ipapi", return_value=fake_coarse), \
             patch.object(proxy_screener, "_probe_cf_proxy", side_effect=fake_probe), \
             patch.object(proxy_screener, "_lookup_ipquery", side_effect=fake_ipquery):
            status, payload = server.dispatch_api_post("/api/auto-hunt-proxyips", {"region": "HK"})
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["region"], "HK")
            self.assertEqual(payload["residential_count"], 1)
            self.assertEqual(payload["results"][0]["raw"], "218.102.1.9:443")
            self.assertEqual(payload["results"][0]["grade"], "RESIDENTIAL_STRONG")
            self.assertEqual(payload["results"][0]["cf_colo"], "HKG")

    def test_parse_custom_endpoints(self) -> None:
        eps = sub_builder.parse_endpoints_text("104.16.1.1:443#优选A\nvisa.cn\n")
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0]["label"], "优选A")
        self.assertEqual(eps[1]["port"], 443)


if __name__ == "__main__":
    unittest.main()
