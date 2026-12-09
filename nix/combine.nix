{ pkgs, nixosConfigurations }:
let
  inherit (pkgs) lib;
  dnsConfigurations = builtins.filter (system: system.options ? dns) (builtins.attrValues nixosConfigurations);
  combined = (lib.evalModules {
    modules = [ ./module.nix ] ++ map (system: { dns = system.config.dns; }) dnsConfigurations;
  }).config.dns;
  complete = lib.mapAttrs (
    name: zone:
    if !(zone ? id) then
      throw "DNS zone '${name}' is missing its id."
    else if !(zone ? key) then
      throw "DNS zone '${name}' is missing its key."
    else
      zone
  ) combined;
in
pkgs.writeText "dns-zones.json" (builtins.toJSON complete)
