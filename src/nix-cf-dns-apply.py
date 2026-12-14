#!/usr/bin/env python3
"""Reconcile declarative DNS zones with Cloudflare."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from fnmatch import fnmatchcase
import ipaddress
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import dns.exception
import dns.name
import dns.rdata
import jsonschema


API_URL = "https://api.cloudflare.com/client/v4"
SCHEMA_PATH = Path(__file__).with_name("zones.schema.json")
COLORS = {"keep": "32", "add": "36", "update": "33", "remove": "31", "ignored": "90"}
STRUCTURED_TYPES = {"MX", "SRV", "CAA", "URI"}


def dns_name(name):
    return name.rstrip(".").encode("idna").decode("ascii").lower()


def full_name(name, zone):
    zone = dns_name(zone)
    if name in ("", "@"):
        return zone
    name = dns_name(name)
    if name == zone or name.endswith("." + zone):
        return name
    return f"{name}.{zone}"


def normalized_value(record_type, value):
    if record_type in ("A", "AAAA"):
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            return value
    if record_type in ("CNAME", "NS", "PTR"):
        return dns_name(value)
    return value


def parse_value(zone, record_type, value):
    if record_type not in STRUCTURED_TYPES:
        return {"content": value}
    try:
        origin = dns.name.from_text(zone if zone.endswith(".") else zone + ".")
        parsed = dns.rdata.from_text("IN", record_type, value, origin=origin, relativize=False)
        if record_type == "MX":
            return {"priority": parsed.preference, "content": parsed.exchange.to_text(omit_final_dot=True)}
        if record_type == "SRV":
            return {"data": {
                "priority": parsed.priority, "weight": parsed.weight, "port": parsed.port,
                "target": parsed.target.to_text(omit_final_dot=True),
            }}
        if record_type == "CAA":
            return {"data": {
                "flags": parsed.flags, "tag": parsed.tag.decode("ascii"),
                "value": parsed.value.decode("utf-8"),
            }}
        return {
            "priority": parsed.priority,
            "data": {"weight": parsed.weight, "target": parsed.target.decode("utf-8")},
        }
    except (dns.exception.DNSException, UnicodeError, ValueError) as error:
        raise ValueError(f"{zone}: invalid {record_type} value {value!r}: {error}") from error


def value_key(record):
    record_type = record["type"].upper()
    try:
        if record_type == "MX":
            return record["priority"], dns_name(record["content"])
        if record_type == "SRV":
            data = record["data"]
            return data["priority"], data["weight"], data["port"], dns_name(data["target"])
        if record_type == "CAA":
            data = record["data"]
            return data["flags"], data["tag"].lower(), data["value"]
        if record_type == "URI":
            data = record["data"]
            return record["priority"], data["weight"], data["target"]
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"{record.get('name', '<unknown>')} {record_type}: incomplete record fields: {error}") from error
    return normalized_value(record_type, record.get("content", ""))


def ignored(zone, settings, name, record_type):
    name = dns_name(name)
    record_type = record_type.upper()
    return (
        record_type in {t.upper() for t in settings.get("ignore_types", [])}
        or (
            name == dns_name(zone)
            and record_type in {t.upper() for t in settings.get("ignore_types_root", [])}
        )
        or any(fnmatchcase(name, full_name(pattern, zone)) for pattern in settings.get("ignore_names", []))
    )


def desired_records(zone, settings):
    records = []
    seen = set()
    for record in settings.get("records", []):
        if "root" in record and not record["root"]:
            raise ValueError(f"{zone}: root must be true when specified")
        name = dns_name(zone) if record.get("root") else full_name(record["name"], zone)
        record_type = record["type"].upper()
        if ignored(zone, settings, name, record_type):
            raise ValueError(f"{zone}: configured record {name} {record_type} matches an ignore rule")
        target = {
            "name": name,
            "type": record_type,
            "proxied": record.get("proxied", False),
            "ttl": record.get("ttl", 3600),
            **parse_value(zone, record_type, record["value"]),
        }
        identity = (name, record_type, value_key(target))
        if identity in seen:
            raise ValueError(f"{zone}: duplicate configured record {name} {record_type} {record['value']}")
        seen.add(identity)
        records.append(target)
    return records


def read_token(spec, config_dir):
    kind, separator, value = spec.partition(":")
    if not separator or not value:
        raise ValueError("key must be file:<filename> or env:<variable>")
    if kind == "file":
        token = (config_dir / value).read_text(encoding="utf-8").strip()
    elif kind == "env":
        token = os.environ.get(value, "").strip()
    else:
        raise ValueError("key must be file:<filename> or env:<variable>")
    if not token:
        raise ValueError(f"empty or missing API token for {kind}:{value}")
    return token


class Cloudflare:
    def __init__(self, token, zone_id):
        self.token = token
        self.path = f"/zones/{quote(zone_id, safe='')}/dns_records"

    def request(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        request = Request(
            API_URL + path,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.load(response)
        except HTTPError as error:
            try:
                payload = json.load(error)
                message = "; ".join(str(item.get("message", item)) for item in payload.get("errors", []))
            except (ValueError, AttributeError):
                message = ""
            raise RuntimeError(f"Cloudflare HTTP {error.code}: {message or error.reason}") from error
        except URLError as error:
            raise RuntimeError(f"Cloudflare request failed: {error.reason}") from error
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise RuntimeError(f"Cloudflare API error: {payload.get('errors', payload) if isinstance(payload, dict) else payload}")
        return payload

    def list_records(self):
        records = []
        page = 1
        while True:
            query = urlencode({"page": page, "per_page": 100})
            payload = self.request("GET", f"{self.path}?{query}")
            result = payload.get("result")
            info = payload.get("result_info")
            if not isinstance(result, list) or not isinstance(info, dict):
                raise RuntimeError("Cloudflare returned an invalid DNS record list")
            total_pages = info.get("total_pages")
            if not isinstance(total_pages, int) or total_pages < 0:
                raise RuntimeError("Cloudflare returned invalid DNS pagination")
            records.extend(result)
            if page >= total_pages:
                return records
            page += 1

    def apply(self, change):
        if change.status == "remove":
            self.request("DELETE", f"{self.path}/{quote(change.current['id'], safe='')}")
        elif change.status == "add":
            data = dict(change.desired)
            if data["proxied"]:
                data.pop("ttl")
            else:
                data.pop("proxied")
            self.request("POST", self.path, data)
        elif change.status == "update":
            self.request("PATCH", f"{self.path}/{quote(change.current['id'], safe='')}", change.patch)


@dataclass
class Change:
    status: str
    current: dict | None = None
    desired: dict | None = None
    patch: dict | None = None


def record_patch(current, desired):
    patch = {}
    if value_key(current) != value_key(desired):
        if desired["type"] in STRUCTURED_TYPES:
            for field in ("content", "priority", "data"):
                if field in desired:
                    patch[field] = desired[field]
        else:
            patch["content"] = desired["content"]
    if current.get("proxied", False) != desired["proxied"]:
        patch["proxied"] = desired["proxied"]
    if not desired["proxied"] and (
        current.get("proxied", False) or current.get("ttl") != desired["ttl"]
    ):
        patch["ttl"] = desired["ttl"]
    return patch


def plan(zone, settings, desired, current):
    groups = defaultdict(lambda: ([], []))
    changes = []
    for record in current:
        name = dns_name(record["name"])
        record_type = record["type"].upper()
        if ignored(zone, settings, name, record_type):
            changes.append(Change("ignored", current=record))
            continue
        if record_type in STRUCTURED_TYPES:
            value_key(record)
        groups[(name, record_type)][0].append(record)
    for record in desired:
        groups[(record["name"], record["type"])][1].append(record)

    for (name, record_type), (existing, wanted) in sorted(groups.items()):
        # Preserve exact value matches before pairing remaining records for updates.
        unmatched = list(existing)
        remaining = []
        for target in wanted:
            value = value_key(target)
            match = next((r for r in unmatched if value_key(r) == value), None)
            if match is None:
                remaining.append(target)
            else:
                unmatched.remove(match)
                patch = record_patch(match, target)
                changes.append(Change("update" if patch else "keep", match, target, patch))
        for old, target in zip(unmatched, remaining):
            changes.append(Change("update", old, target, record_patch(old, target)))
        changes.extend(Change("remove", current=r) for r in unmatched[len(remaining):])
        changes.extend(Change("add", desired=r) for r in remaining[len(unmatched):])
    return changes


def record_value(record, allow_incomplete=False):
    record_type = record["type"].upper()
    try:
        if record_type == "MX":
            value = f"{record['priority']} {record['content']}"
        elif record_type == "SRV":
            data = record["data"]
            value = f"{data['priority']} {data['weight']} {data['port']} {data['target']}"
        elif record_type == "CAA":
            data = record["data"]
            value = f"{data['flags']} {data['tag']} {json.dumps(data['value'], ensure_ascii=False)}"
        elif record_type == "URI":
            data = record["data"]
            value = f"{record['priority']} {data['weight']} {json.dumps(data['target'], ensure_ascii=False)}"
        else:
            value = record.get("content")
    except (KeyError, TypeError):
        if not allow_incomplete:
            raise
        value = record.get("content")
    if value is None:
        value = json.dumps(record.get("data", ""), ensure_ascii=True)
    return str(value)


def display_value(record, allow_incomplete=False):
    value = record_value(record, allow_incomplete).encode("unicode_escape").decode("ascii")
    if len(value) > 40:
        value = value[:37] + "..."
    return value


def sort_key(change):
    record = change.desired or change.current
    return (
        tuple(reversed(dns_name(record["name"]).split("."))),
        record["type"].upper(),
        record_value(record, change.status == "ignored"),
    )


def display(change, applied=False, widths=None):
    record = change.desired or change.current
    value = display_value(record, change.status == "ignored")
    name_width, type_width, value_width = widths or (len(record["name"]), len(record["type"]), len(value))
    status = change.status
    if applied:
        status = {"add": "added", "update": "updated", "remove": "removed"}[status]
    status = f"{status:>7}"
    use_color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    if use_color and change.status != "ignored":
        status = f"\033[{COLORS[change.status]}m{status}\033[0m"
    details = ""
    if change.status == "update":
        parts = []
        if any(field in change.patch for field in ("content", "priority", "data")):
            parts.append(f"was {display_value(change.current)}")
        for field in ("ttl", "proxied"):
            if field in change.patch:
                parts.append(f"{field}: {change.current.get(field)} -> {change.patch[field]}")
        details = "  (" + ", ".join(parts) + ")"
    value = f"{value:<{value_width}}" if details else value
    line = f"{status}  {record['name']:<{name_width}}  {record['type']:<{type_width}}  {value}{details}"
    if use_color and change.status == "ignored":
        line = f"\033[{COLORS['ignored']}m{line}\033[0m"
    print(line, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="zones JSON file")
    parser.add_argument("--apply", action="store_true", help="apply the displayed changes")
    parser.add_argument("--all", action="store_true", help="also show unchanged and ignored records")
    args = parser.parse_args()

    try:
        with args.file.open(encoding="utf-8") as file:
            config = json.load(file)
        with SCHEMA_PATH.open(encoding="utf-8") as file:
            schema = json.load(file)
        jsonschema.validate(config, schema)

        zones = []
        for zone, settings in config.items():
            if zone == "$schema":
                continue
            desired = desired_records(zone, settings)
            token = read_token(settings["key"], args.file.resolve().parent)
            zones.append((zone, settings, desired, Cloudflare(token, settings["id"])))

        plans = []
        for zone, settings, desired, client in zones:
            changes = plan(zone, settings, desired, client.list_records())
            plans.append((zone, client, changes))

        def shown(changes):
            return [c for c in changes if args.all or c.status not in ("keep", "ignored")]

        all_changes = [change for _, _, changes in plans for change in shown(changes)]
        widths = (
            max((len((c.desired or c.current)["name"]) for c in all_changes), default=0),
            max((len((c.desired or c.current)["type"]) for c in all_changes), default=0),
            max((len(display_value(c.desired or c.current, c.status == "ignored")) for c in all_changes), default=0),
        )
        for zone, client, changes in plans:
            visible = shown(changes)
            if not visible and not args.all:
                continue
            print(f"\n{zone}:")
            for change in sorted(visible, key=sort_key):
                display(change, widths=widths)

        if args.apply:
            action_statuses = ("remove", "update", "add")
            for zone, client, changes in plans:
                if not any(change.status in action_statuses for change in changes):
                    continue
                print(f"\nApplying {zone}:", flush=True)
                for status in action_statuses:
                    for change in sorted(changes, key=sort_key):
                        if change.status == status:
                            client.apply(change)
                            display(change, applied=True, widths=widths)
    except (OSError, ValueError, RuntimeError, jsonschema.ValidationError, jsonschema.SchemaError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())