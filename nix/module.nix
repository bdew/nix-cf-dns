{ lib, config, ... }:
let
  inherit (lib) mkOption types;

  recordType = types.submodule {
    options = {
      name = mkOption {
        type = types.str;
        description = "Fully qualified DNS name; must belong to a configured zone.";
      };
      type = mkOption { type = types.str; };
      value = mkOption { type = types.str; };
      ttl = mkOption {
        type = types.nullOr types.int;
        default = null;
      };
      proxied = mkOption {
        type = types.nullOr types.bool;
        default = null;
      };
    };
  };

  zoneType = types.submodule {
    options = {
      id = mkOption {
        type = types.nullOr types.str;
        default = null;
      };
      key = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "Cloudflare API token reference, either file:<path> or env:<variable>.";
      };
      ignore_types = mkOption {
        type = types.listOf types.str;
        default = [ ];
      };
      ignore_types_root = mkOption {
        type = types.listOf types.str;
        default = [ ];
      };
      ignore_names = mkOption {
        type = types.listOf types.str;
        default = [ ];
      };
    };
  };
in
{
  options.dns = {
    canonicalName = mkOption {
      type = types.nullOr types.str;
      default = config.networking.fqdn or null;
      defaultText = lib.literalExpression "config.networking.fqdn";
      description = ''
        Canonical name of this server, for CNAME records of services to point
        to. Not used by nix-cf-dns itself.
      '';
    };
    zones = mkOption {
      type = types.attrsOf zoneType;
      default = { };
      description = "Cloudflare DNS zones, keyed by zone name.";
      apply = lib.mapAttrs (_: zone: lib.filterAttrs (_: value: value != null) zone);
    };
    records = mkOption {
      type = types.listOf recordType;
      default = [ ];
      description = "Desired DNS records from all zones, with fully qualified names.";
      apply = map (
        record:
        if record.proxied == true && record.ttl != null then
          throw "A proxied DNS record cannot specify a TTL."
        else
          lib.filterAttrs (_: value: value != null) record
      );
    };
  };
}
