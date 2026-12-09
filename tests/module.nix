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
    name = "www";
    type = "CNAME";
    value = "example.com";
  };
  fails = modules: !(builtins.tryEval (builtins.deepSeq (evaluate modules) true)).success;
  actual = evaluate [
    { dns."example.com" = zone; }
    {
      dns."example.com".records = [
        record
        {
          root = true;
          type = "A";
          value = "192.0.2.1";
          ttl = 120;
          proxied = false;
        }
        (record // { name = "proxied"; proxied = true; })
      ];
    }
  ];
in
assert evaluate [ ] == { };
assert actual == {
  "example.com" = zone // {
    ignore_types = [ ];
    ignore_types_root = [ ];
    ignore_names = [ ];
    records = [
      record
      {
        root = true;
        type = "A";
        value = "192.0.2.1";
        ttl = 120;
        proxied = false;
      }
      (record // { name = "proxied"; proxied = true; })
    ];
  };
};
assert (evaluate [ { dns."example.com" = { key = "env:TOKEN"; }; } ])."example.com" == {
  key = "env:TOKEN";
  ignore_types = [ ];
  ignore_types_root = [ ];
  ignore_names = [ ];
  records = [ ];
};
assert (evaluate [ { dns."example.com" = { id = "zone-id"; }; } ])."example.com".id == "zone-id";
assert fails [ { dns."example.com" = zone // { records = [ (removeAttrs record [ "value" ]) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ (removeAttrs record [ "name" ]) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ (record // { root = true; }) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ ((removeAttrs record [ "name" ]) // { root = false; }) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ (record // { proxied = true; ttl = 120; }) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ (record // { ttl = "120"; }) ]; }; } ];
assert fails [ { dns."example.com" = zone // { records = [ (record // { unknown = true; }) ]; }; } ];
true
