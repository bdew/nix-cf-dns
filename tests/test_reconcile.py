import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

import jsonschema


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nix_cf_dns_apply", ROOT / "src/nix-cf-dns-apply.py")
dns = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = dns
SPEC.loader.exec_module(dns)


def existing(record_id, name, record_type, content, ttl=3600, proxied=False):
    return {
        "id": record_id, "name": name, "type": record_type,
        "content": content, "ttl": ttl, "proxied": proxied,
    }


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.schema = json.loads(dns.SCHEMA_PATH.read_text())
        self.config = {"example.com": {"id": "zone", "key": "env:TOKEN", "records": [
            {"name": "www", "type": "A", "value": "192.0.2.1"},
        ]}}

    def test_unknown_zone_and_record_keys_are_rejected(self):
        for target in (self.config["example.com"], self.config["example.com"]["records"][0]):
            target["typo"] = True
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(self.config, self.schema)
            del target["typo"]

    def test_ignore_rules_reject_configured_records_and_skip_existing(self):
        settings = {
            "ignore_types": ["txt"],
            "ignore_types_root": ["NS"],
            "ignore_names": ["www", "other.example.com", "@"],
        }
        cases = [
            {"name": "a", "type": "TXT", "value": "v"},
            {"root": True, "type": "NS", "value": "ns.example.com"},
            {"name": "WWW", "type": "A", "value": "192.0.2.1"},
            {"name": "other", "type": "A", "value": "192.0.2.1"},
            {"root": True, "type": "A", "value": "192.0.2.1"},
        ]
        for record in cases:
            with self.subTest(record=record), self.assertRaisesRegex(ValueError, "ignore rule"):
                dns.desired_records("example.com", {**settings, "records": [record]})
        records = [
            existing("1", "www.example.com", "A", "192.0.2.1"),
            existing("2", "example.com", "NS", "ns.example.com"),
            existing("3", "sub.example.com", "NS", "ns.example.com"),
        ]
        self.assertEqual([(c.status, c.current["id"]) for c in dns.plan("example.com", settings, [], records)],
                         [("ignored", "1"), ("ignored", "2"), ("remove", "3")])

    def test_key_sources_and_duplicate_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "token").write_text(" secret\n")
            self.assertEqual(dns.read_token("file:token", path), "secret")
            with mock.patch.dict(os.environ, {"TOKEN": " value "}):
                self.assertEqual(dns.read_token("env:TOKEN", path), "value")
            with self.assertRaises(ValueError):
                dns.read_token("other:token", path)
        settings = {"records": [
            {"name": "WWW", "type": "CNAME", "value": "TARGET.EXAMPLE.COM."},
            {"name": "www.example.com", "type": "cname", "value": "target.example.com"},
        ]}
        with self.assertRaisesRegex(ValueError, "duplicate"):
            dns.desired_records("example.com", settings)

    def test_ignore_name_globs_skip_cloudflare_records_and_reject_configured_records(self):
        settings = {"ignore_names": ["_acme-challenge.*", "host[12].EXAMPLE.COM.", "test?"]}
        records = [
            existing("1", "_ACME-CHALLENGE.foo.example.com", "TXT", "challenge"),
            existing("2", "_acme-challenge.foo.bar.example.com", "TXT", "challenge"),
            existing("3", "host2.example.com", "A", "192.0.2.1"),
            existing("4", "test1.example.com", "A", "192.0.2.2"),
            existing("5", "_acme-challenge.example.com", "TXT", "challenge"),
            existing("6", "host3.example.com", "A", "192.0.2.3"),
        ]
        changes = dns.plan("example.com", settings, [], records)
        self.assertEqual({change.current["id"] for change in changes if change.status == "ignored"}, {"1", "2", "3", "4"})
        self.assertEqual({change.current["id"] for change in changes if change.status == "remove"}, {"5", "6"})
        for name in ("_acme-challenge.foo", "host1", "test2"):
            record = {"name": name, "type": "A", "value": "192.0.2.1"}
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "ignore rule"):
                dns.desired_records("example.com", {**settings, "records": [record]})


class PlanningTests(unittest.TestCase):
    def test_sort_by_reversed_name_labels_then_type_and_full_value(self):
        prefix = "x" * 40
        records = [
            existing("z", "foo.bar.example.com", "TXT", prefix + "z"),
            existing("a", "foo.bar.example.com", "TXT", prefix + "a"),
            existing("other-type", "foo.bar.example.com", "A", "192.0.2.1"),
            existing("baz", "baz.bar.example.com", "A", "192.0.2.2"),
            existing("abc", "foo.abc.example.com", "A", "192.0.2.3"),
            existing("bar", "bar.example.com", "A", "192.0.2.4"),
            existing("root", "example.com", "A", "192.0.2.5"),
        ]
        changes = dns.plan("example.com", {"ignore_types": ["TXT"]}, [], records)
        self.assertEqual([c.current["id"] for c in sorted(changes, key=dns.sort_key)],
                         ["root", "abc", "bar", "baz", "other-type", "a", "z"])

    def test_structured_values_plan_and_api_payloads(self):
        examples = [
            ("MX", "10 Mail.Example.com.", {"content": "Mail.Example.com", "priority": 10},
             {"content": "mail.example.com", "priority": 10}, {"priority": 20}),
            ("SRV", "10 5 443 service", {"data": {"priority": 10, "weight": 5, "port": 443, "target": "service.example.com"}},
             {"data": {"priority": 10, "weight": 5, "port": 443, "target": "SERVICE.EXAMPLE.COM.", "service": "_sip"}}, {"data": {"priority": 10, "weight": 6, "port": 443, "target": "service.example.com"}}),
            ("CAA", '0 issue "letsencrypt.org"', {"data": {"flags": 0, "tag": "issue", "value": "letsencrypt.org"}},
             {"data": {"flags": 0, "tag": "ISSUE", "value": "letsencrypt.org"}}, {"data": {"flags": 0, "tag": "issue", "value": "other.example"}}),
            ("URI", '10 20 "https://example.com/a"', {"priority": 10, "data": {"weight": 20, "target": "https://example.com/a"}},
             {"priority": 10, "data": {"weight": 20, "target": "https://example.com/a"}}, {"priority": 11}),
        ]
        client = dns.Cloudflare("token", "zone")
        for record_type, value, fields, response_fields, mutation in examples:
            with self.subTest(record_type=record_type):
                settings = {"records": [{"name": "mail", "type": record_type, "value": value}]}
                desired = dns.desired_records("example.com", settings)
                for key, expected in fields.items():
                    self.assertEqual(desired[0][key], expected)
                current = {"id": "1", "name": "mail.example.com", "type": record_type,
                           "ttl": 3600, "proxied": False, **response_fields}
                self.assertEqual(dns.plan("example.com", settings, desired, [current])[0].status, "keep")
                changed = {**current, **mutation}
                update = dns.plan("example.com", settings, desired, [changed])[0]
                self.assertEqual(update.status, "update")
                with mock.patch.object(client, "request") as request:
                    client.apply(update)
                    for field, expected in fields.items():
                        self.assertEqual(request.call_args.args[2][field], expected)
                    client.apply(dns.Change("add", desired=desired[0]))
                    for field, expected in fields.items():
                        self.assertEqual(request.call_args.args[2][field], expected)
                self.assertIn("was ", self._display(update))

    def _display(self, change):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            dns.display(change)
        return output.getvalue()

    def test_mx_priority_and_duplicate_matching(self):
        settings = {"records": [
            {"root": True, "type": "MX", "value": "10 mail.example.com."},
            {"root": True, "type": "MX", "value": "20 mail.example.com."},
        ]}
        desired = dns.desired_records("example.com", settings)
        current = [
            {"id": "20", "name": "example.com", "type": "MX", "content": "mail.example.com", "priority": 20, "ttl": 3600},
            {"id": "10", "name": "example.com", "type": "MX", "content": "mail.example.com", "priority": 10, "ttl": 3600},
        ]
        changes = dns.plan("example.com", settings, desired, current)
        self.assertEqual([(c.status, c.current["id"]) for c in changes], [("keep", "10"), ("keep", "20")])
        settings["records"].append({"root": True, "type": "MX", "value": "10 MAIL.EXAMPLE.COM."})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            dns.desired_records("example.com", settings)

    def test_invalid_or_incomplete_structured_values_fail(self):
        for record_type, value in [("MX", "mail.example.com."), ("MX", "65536 mail."),
                                   ("SRV", "10 5 65536 example.com."), ("CAA", '256 issue "ca"'),
                                   ("URI", '1 2 "unterminated')]:
            with self.subTest(record_type=record_type, value=value), self.assertRaisesRegex(ValueError, "invalid"):
                dns.parse_value("example.com", record_type, value)
        with self.assertRaisesRegex(ValueError, "incomplete record fields"):
            dns.plan("example.com", {}, [], [{"id": "1", "name": "example.com", "type": "MX", "content": "mail.example.com"}])

    def test_zone_file_quoting_and_root_targets(self):
        self.assertEqual(dns.parse_value("example.com", "MX", "0 ."), {"priority": 0, "content": "."})
        caa = dns.parse_value("example.com", "CAA", '0 issue "ca.example; account=foo bar"')
        self.assertEqual(caa["data"]["value"], "ca.example; account=foo bar")
        uri = dns.parse_value("example.com", "URI", r'1 2 "https://example.com/a\"b"')
        self.assertEqual(uri["data"]["target"], 'https://example.com/a"b')

    def test_exact_value_matching_before_updates_and_ttl(self):
        settings = {"records": [
            {"name": "www", "type": "A", "value": "192.0.2.2"},
            {"name": "www", "type": "A", "value": "192.0.2.3", "ttl": 600},
            {"name": "new", "type": "A", "value": "192.0.2.4"},
        ]}
        current = [
            existing("1", "www.example.com", "A", "192.0.2.1"),
            existing("2", "www.example.com", "A", "192.0.2.2"),
            existing("3", "old.example.com", "A", "192.0.2.5"),
        ]
        changes = dns.plan("example.com", settings, dns.desired_records("example.com", settings), current)
        self.assertEqual([(c.status, c.current["id"] if c.current else None) for c in changes],
                         [("add", None), ("remove", "3"), ("keep", "2"), ("update", "1")])
        self.assertEqual(changes[-1].patch, {"content": "192.0.2.3", "ttl": 600})

    def test_proxy_ignores_ttl_and_unproxied_defaults_to_3600(self):
        settings = {"records": [
            {"name": "proxied", "type": "A", "value": "192.0.2.1", "proxied": True},
            {"name": "plain", "type": "A", "value": "192.0.2.2"},
        ]}
        current = [
            existing("1", "proxied.example.com", "A", "192.0.2.1", ttl=1, proxied=True),
            existing("2", "plain.example.com", "A", "192.0.2.2", ttl=300),
        ]
        changes = dns.plan("example.com", settings, dns.desired_records("example.com", settings), current)
        self.assertEqual([(c.status, c.patch) for c in changes],
                         [("update", {"ttl": 3600}), ("keep", {})])
        current[0]["proxied"] = False
        current[0]["ttl"] = 3600
        changes = dns.plan("example.com", settings, dns.desired_records("example.com", settings), current)
        self.assertEqual(changes[1].patch, {"proxied": True})
        current[1]["proxied"] = True
        current[1]["ttl"] = 3600
        changes = dns.plan("example.com", settings, dns.desired_records("example.com", settings), current)
        self.assertEqual(changes[0].patch, {"proxied": False, "ttl": 3600})

    def test_value_display_is_bounded_and_escapes_control_characters(self):
        change = dns.Change("add", desired={"name": "example.com", "type": "TXT", "content": "x" * 50 + "\x1b"})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            dns.display(change)
        self.assertEqual(output.getvalue().strip().split("  ")[-1], "x" * 37 + "...")


class APITests(unittest.TestCase):
    def test_apply_heading_only_for_zones_with_changes(self):
        config = {
            "empty.test": {"id": "empty", "key": "env:TOKEN"},
            "unchanged.test": {"id": "unchanged", "key": "env:TOKEN", "ignore_names": ["ignored"],
                               "records": [{"name": "kept", "type": "A", "value": "192.0.2.1"}]},
            "changed.test": {"id": "changed", "key": "env:TOKEN",
                             "records": [{"name": "new", "type": "A", "value": "192.0.2.2"}]},
        }
        empty, unchanged, changed = mock.Mock(), mock.Mock(), mock.Mock()
        empty.list_records.return_value = []
        unchanged.list_records.return_value = [
            existing("kept", "kept.unchanged.test", "A", "192.0.2.1"),
            existing("ignored", "ignored.unchanged.test", "A", "192.0.2.3"),
        ]
        changed.list_records.return_value = []
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "zones.json"
            config_path.write_text(json.dumps(config))
            stdout = io.StringIO()
            with (mock.patch.dict(os.environ, {"TOKEN": "token"}),
                  mock.patch.object(dns, "Cloudflare", side_effect=[empty, unchanged, changed]),
                  mock.patch.object(sys, "argv", ["dns", str(config_path), "--apply", "--all"]),
                  contextlib.redirect_stdout(stdout)):
                self.assertEqual(dns.main(), 0)
        output = stdout.getvalue()
        self.assertIn("empty.test:", output)
        self.assertIn("unchanged.test:", output)
        self.assertNotIn("Applying empty.test:", output)
        self.assertNotIn("Applying unchanged.test:", output)
        self.assertIn("Applying changed.test:", output)
        empty.apply.assert_not_called()
        unchanged.apply.assert_not_called()
        self.assertEqual(changed.apply.call_args.args[0].status, "add")

    def test_default_output_hides_unchanged_and_ignored(self):
        config = {
            "quiet.test": {"id": "quiet", "key": "env:TOKEN", "ignore_names": ["hidden"],
                           "records": [{"name": "kept", "type": "A", "value": "192.0.2.1"}]},
        }
        client = mock.Mock()
        client.list_records.return_value = [
            existing("kept", "kept.quiet.test", "A", "192.0.2.1"),
            existing("hidden", "hidden.quiet.test", "A", "192.0.2.3"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "zones.json"
            config_path.write_text(json.dumps(config))
            stdout = io.StringIO()
            with (mock.patch.dict(os.environ, {"TOKEN": "token"}),
                  mock.patch.object(dns, "Cloudflare", return_value=client),
                  mock.patch.object(sys, "argv", ["dns", str(config_path)]),
                  contextlib.redirect_stdout(stdout)):
                self.assertEqual(dns.main(), 0)
        self.assertEqual(stdout.getvalue().strip(), "")

    def test_ignored_rows_are_gray_aligned_and_never_applied(self):
        config = {
            "example.com": {"id": "zone", "key": "env:TOKEN", "ignore_names": ["hidden", "bad"], "records": [
                {"name": "new.bar", "type": "A", "value": "192.0.2.1"},
            ]},
            "other.test": {"id": "zone2", "key": "env:TOKEN", "records": []},
        }
        first_client, second_client = mock.Mock(), mock.Mock()
        first_client.list_records.return_value = [
            existing("one", "foo.bar.example.com", "AAAA", "::1"),
            existing("two", "baz.bar.example.com", "A", "192.0.2.2"),
            existing("hidden", "hidden.example.com", "TXT", "private"),
            {"id": "bad", "name": "bad.example.com", "type": "MX", "content": "mail.example.com"},
        ]
        second_client.list_records.return_value = [existing("long", "longer-name.other.test", "CNAME", "example.com")]
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "zones.json"
            config_path.write_text(json.dumps(config))
            stdout = io.StringIO()
            with (mock.patch.dict(os.environ, {"TOKEN": "token"}, clear=True),
                  mock.patch.object(dns, "Cloudflare", side_effect=[first_client, second_client]),
                  mock.patch.object(sys, "argv", ["dns", str(config_path), "--apply", "--all"]),
                  mock.patch.object(stdout, "isatty", return_value=True),
                  contextlib.redirect_stdout(stdout)):
                self.assertEqual(dns.main(), 0)
        output = stdout.getvalue()
        self.assertRegex(output, r"\x1b\[90m\s*ignored\s+hidden\.example\.com")
        self.assertRegex(output, r"\x1b\[90m\s*ignored\s+bad\.example\.com\s+MX\s+mail\.example\.com")
        plan_output = output.split("Applying example.com:")[0]
        plain = re.sub(r"\x1b\[[0-9;]*m", "", plan_output)
        rows = [line for line in plain.splitlines() if re.match(r"\s*(ignored|remove|add)\s", line)]
        matches = [re.search(r"(\S+\.(?:example\.com|other\.test))\s+(\S+)\s+(\S+)", line) for line in rows]
        self.assertTrue(all(matches))
        self.assertEqual([m.group(1) for m in matches], [
            "bad.example.com", "baz.bar.example.com", "foo.bar.example.com",
            "new.bar.example.com", "hidden.example.com", "longer-name.other.test",
        ])
        self.assertEqual(len({(m.start(1), m.start(2), m.start(3)) for m in matches}), 1)
        self.assertEqual([call.args[0].current["id"] for call in first_client.apply.call_args_list
                          if call.args[0].status == "remove"], ["two", "one"])
        self.assertNotIn("ignored", [call.args[0].status for call in first_client.apply.call_args_list])

    def test_pagination_and_request_payloads(self):
        client = dns.Cloudflare("token", "zone")
        pages = [
            {"result": [existing("1", "a.example.com", "A", "192.0.2.1")], "result_info": {"total_pages": 2}},
            {"result": [existing("2", "b.example.com", "A", "192.0.2.2")], "result_info": {"total_pages": 2}},
        ]
        with mock.patch.object(client, "request", side_effect=pages) as request:
            self.assertEqual(len(client.list_records()), 2)
            self.assertIn("page=2", request.call_args_list[1].args[1])
        desired = {"name": "a.example.com", "type": "A", "content": "192.0.2.1", "proxied": True, "ttl": 3600}
        with mock.patch.object(client, "request") as request:
            client.apply(dns.Change("add", desired=desired))
            self.assertNotIn("ttl", request.call_args.args[2])
            client.apply(dns.Change("update", current={"id": "1"}, desired=desired, patch={"proxied": True}))
            self.assertEqual(request.call_args.args, ("PATCH", "/zones/zone/dns_records/1", {"proxied": True}))

    def test_failed_response_is_an_error(self):
        client = dns.Cloudflare("token", "zone")
        response = io.BytesIO(b'{"success": false, "errors": [{"message": "failed"}]}')
        with mock.patch.object(dns, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                client.request("GET", "/zones/zone/dns_records")

    def test_apply_stops_after_failure_and_plans_before_mutation(self):
        config = {
            "example.com": {"id": "zone", "key": "env:TOKEN", "records": [
                {"name": "new", "type": "A", "value": "192.0.2.1"},
            ]},
        }
        client = mock.Mock()
        client.list_records.return_value = [existing("old", "old.example.com", "A", "192.0.2.2")]
        client.apply.side_effect = RuntimeError("API failed")
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "zones.json"
            config_path.write_text(json.dumps(config))
            stdout, stderr = io.StringIO(), io.StringIO()
            with (mock.patch.dict(os.environ, {"TOKEN": "token"}),
                  mock.patch.object(dns, "Cloudflare", return_value=client),
                  mock.patch.object(sys, "argv", ["dns", str(config_path), "--apply"]),
                  contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
                self.assertEqual(dns.main(), 1)
            self.assertEqual(client.apply.call_count, 1)
            self.assertEqual(client.apply.call_args.args[0].status, "remove")
            self.assertIn("add", stdout.getvalue())
            self.assertIn("remove", stdout.getvalue())
            self.assertIn("API failed", stderr.getvalue())

    def test_apply_reports_each_success_in_safe_order(self):
        config = {"example.com": {"id": "zone", "key": "env:TOKEN", "records": [
            {"name": "new", "type": "A", "value": "192.0.2.1"},
            {"name": "existing", "type": "A", "value": "192.0.2.3"},
        ]}}
        client = mock.Mock()
        client.list_records.return_value = [
            existing("old", "old.example.com", "A", "192.0.2.2"),
            existing("existing", "existing.example.com", "A", "192.0.2.4"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "zones.json"
            config_path.write_text(json.dumps(config))
            stdout = io.StringIO()
            with (mock.patch.dict(os.environ, {"TOKEN": "token"}),
                  mock.patch.object(dns, "Cloudflare", return_value=client),
                  mock.patch.object(sys, "argv", ["dns", str(config_path), "--apply"]),
                  contextlib.redirect_stdout(stdout)):
                self.assertEqual(dns.main(), 0)
        self.assertEqual([call.args[0].status for call in client.apply.call_args_list],
                         ["remove", "update", "add"])
        self.assertIn("was 192.0.2.4", stdout.getvalue())
        self.assertIn("removed", stdout.getvalue())
        self.assertIn("updated", stdout.getvalue())
        self.assertIn("added", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
