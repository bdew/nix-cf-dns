{ pkgs }:
let
  inherit (pkgs) lib;
  system = dns: lib.evalModules { modules = [ ../nix/module.nix { inherit dns; } ]; };
  combine = nixosConfigurations: import ../nix/combine.nix { inherit pkgs nixosConfigurations; };
  owner = system {
    "example.com" = {
      id = "zone-id";
      key = "env:TOKEN";
      ignore_types = [ "NS" ];
      records = [ { name = "first"; type = "A"; value = "192.0.2.1"; } ];
    };
  };
  contributor = system {
    "example.com" = {
      ignore_names = [ "_acme-challenge" ];
      records = [ { name = "second"; type = "A"; value = "192.0.2.2"; } ];
    };
    "other.example" = {
      id = "other-id";
      key = "env:OTHER_TOKEN";
    };
  };
  skipped = { options = { }; };
  output = builtins.fromJSON (combine { server2 = contributor; server1 = owner; inherit skipped; }).text;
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
      { name = "first"; type = "A"; value = "192.0.2.1"; }
      { name = "second"; type = "A"; value = "192.0.2.2"; }
    ];
  };
  "other.example" = {
    id = "other-id";
    key = "env:OTHER_TOKEN";
    ignore_types = [ ];
    ignore_types_root = [ ];
    ignore_names = [ ];
    records = [ ];
  };
};
assert fails { inherit contributor; };
assert fails { partial = system { "example.com".id = "zone-id"; }; };
assert fails { inherit owner; conflict = system { "example.com".id = "different-id"; }; };
assert fails { inherit owner; conflict = system { "example.com".key = "env:OTHER_TOKEN"; }; };
true
