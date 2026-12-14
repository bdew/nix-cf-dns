{ pkgs, nixosConfigurations }:
let
  inherit (pkgs) lib;
  dnsConfigurations = builtins.filter (system: system.options ? dns) (builtins.attrValues nixosConfigurations);
  combined = (lib.evalModules {
    modules = [ ./module.nix ] ++ map (system: { dns = { inherit (system.config.dns) zones records; }; }) dnsConfigurations;
  }).config.dns;
  zones = lib.mapAttrs (
    name: zone:
    if !(zone ? id) then
      throw "DNS zone '${name}' is missing its id."
    else if !(zone ? key) then
      throw "DNS zone '${name}' is missing its key."
    else
      zone // { records = [ ]; }
  ) combined.zones;

  # Longest matching zone wins, so delegated subzones take precedence.
  zoneFor =
    fqdn:
    let
      name = lib.removeSuffix "." (lib.toLower fqdn);
      matches = builtins.filter (
        zone:
        let z = lib.toLower zone; in
        name == z || lib.hasSuffix ".${z}" name
      ) (builtins.attrNames zones);
      sorted = lib.sort (a: b: builtins.stringLength a > builtins.stringLength b) matches;
    in
    if sorted == [ ] then throw "DNS record '${fqdn}' does not belong to any configured zone." else builtins.head sorted;

  place =
    record:
    let
      zone = zoneFor record.name;
      name = lib.removeSuffix "." (lib.toLower record.name);
      isRoot = name == lib.toLower zone;
    in
    {
      inherit zone;
      record = (removeAttrs record [ "name" ]) // (if isRoot then { root = true; } else { inherit (record) name; });
    };

  placed = map place combined.records;
  complete = lib.mapAttrs (
    name: zone: zone // { records = map (p: p.record) (builtins.filter (p: p.zone == name) placed); }
  ) zones;
in
# Force every record to be matched, even if its zone is later filtered out.
builtins.seq (builtins.length placed) (pkgs.writeText "dns-zones.json" (builtins.toJSON complete))
