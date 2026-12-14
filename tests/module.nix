{ lib }:
let
  evaluate =
    modules:
    (lib.evalModules {
      modules = [ ../nix/module.nix ] ++ modules;
    }).config.dns;
  zone = {
    id = "zone-id";
    key = "env:CLOUDFLARE_API_TOKEN";
  };
  record = {
    name = "www.example.com";
    type = "CNAME";
    value = "example.com";
  };
  fails = modules: !(builtins.tryEval (builtins.deepSeq (evaluate modules) true)).success;
  actual = evaluate [
    { dns.zones."example.com" = zone; }
    { dns.records = [ record (record // { name = "proxied.example.com"; proxied = true; ttl = null; }) ]; }
  ];
  interfaces = {
    options.networking.interfaces = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; };
  };
  generated = evaluate [
    interfaces
    {
      networking.interfaces.eth0 = {
        ipv4.addresses = [ { address = "192.0.2.1"; prefixLength = 24; } ];
        ipv6.addresses = [ { address = "2001:db8::1"; prefixLength = 64; } ];
      };
      dns.canonicalName = "host.example.com";
      dns.generateCanonicalRecords = true;
    }
  ];
in
assert evaluate [ ] == { generateCanonicalRecords = false; canonicalName = null; zones = { }; records = [ ]; };
assert (evaluate [ { dns.canonicalName = "host.example.com"; } ]).canonicalName == "host.example.com";
assert actual == {
  generateCanonicalRecords = false;
  canonicalName = null;
  zones."example.com" = zone // {
    ignore_types = [ ];
    ignore_types_root = [ ];
    ignore_names = [ ];
  };
  records = [
    record
    (record // { name = "proxied.example.com"; proxied = true; })
  ];
};
assert (evaluate [ { dns.zones."example.com".id = "zone-id"; } ]).zones."example.com".id == "zone-id";
assert fails [ { dns.records = [ (removeAttrs record [ "value" ]) ]; } ];
assert fails [ { dns.records = [ (removeAttrs record [ "name" ]) ]; } ];
assert fails [ { dns.records = [ (record // { proxied = true; ttl = 120; }) ]; } ];
assert fails [ { dns.records = [ (record // { ttl = "120"; }) ]; } ];
assert fails [ { dns.records = [ (record // { unknown = true; }) ]; } ];
assert generated.records == [
  { name = "host.example.com"; type = "A"; value = "192.0.2.1"; }
  { name = "host.example.com"; type = "AAAA"; value = "2001:db8::1"; }
];
assert fails [ { dns.generateCanonicalRecords = true; } ];
true
