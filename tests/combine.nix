{ pkgs }:
let
  inherit (pkgs) lib;
  system = dns: lib.evalModules { modules = [ ../nix/module.nix { inherit dns; } ]; };
  combine = nixosConfigurations: import ../nix/combine.nix { inherit pkgs nixosConfigurations; };
  owner = system {
    zones."example.com" = {
      id = "zone-id";
      key = "env:TOKEN";
      ignore_types = [ "NS" ];
    };
    records = [ { name = "first.example.com"; type = "A"; value = "192.0.2.1"; } ];
  };
  contributor = system {
    zones."example.com".ignore_names = [ "_acme-challenge" ];
    zones."other.example" = {
      id = "other-id";
      key = "env:OTHER_TOKEN";
    };
    records = [
      { name = "second.example.com"; type = "A"; value = "192.0.2.2"; }
      { name = "example.com"; type = "A"; value = "192.0.2.3"; }
      { name = "other.example"; type = "A"; value = "192.0.2.4"; }
    ];
  };
  skipped = { options = { }; };
  raw = builtins.fromJSON (combine { server2 = contributor; server1 = owner; inherit skipped; }).text;
  output = lib.mapAttrs (_: z: z // { records = lib.sort (a: b: a.value < b.value) z.records; }) raw;
  fails = configs: !(builtins.tryEval (builtins.deepSeq (combine configs).drvPath true)).success;
in
assert builtins.fromJSON (combine { }).text == { };
assert builtins.fromJSON (combine { inherit skipped; }).text == { };
assert output == {
  "example.com" = {
    id = "zone-id";
    key = "env:TOKEN";
    ignore_types = [ "NS" ];
    ignore_types_root = [ ];
    ignore_names = [ "_acme-challenge" ];
    records = [
      { name = "first.example.com"; type = "A"; value = "192.0.2.1"; }
      { name = "second.example.com"; type = "A"; value = "192.0.2.2"; }
      { root = true; type = "A"; value = "192.0.2.3"; }
    ];
  };
  "other.example" = {
    id = "other-id";
    key = "env:OTHER_TOKEN";
    ignore_types = [ ];
    ignore_types_root = [ ];
    ignore_names = [ ];
    records = [ { root = true; type = "A"; value = "192.0.2.4"; } ];
  };
};
assert fails { inherit contributor; };
assert fails { partial = system { zones."example.com".id = "zone-id"; }; };
assert fails { inherit owner; conflict = system { zones."example.com".id = "different-id"; }; };
assert fails { inherit owner; conflict = system { zones."example.com".key = "env:OTHER_TOKEN"; }; };
assert fails { inherit owner; orphan = system { records = [ { name = "foo.nowhere.test"; type = "A"; value = "192.0.2.9"; } ]; }; };
true
