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
in
assert evaluate [ ] == { canonicalName = null; zones = { }; records = [ ]; };
assert (evaluate [ { dns.canonicalName = "host.example.com"; } ]).canonicalName == "host.example.com";
assert actual == {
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
true
