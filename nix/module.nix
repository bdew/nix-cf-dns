{ lib, ... }:
let
  inherit (lib) mkOption types;

  recordType = types.submodule {
    options = {
      root = mkOption {
        type = types.nullOr types.bool;
        default = null;
      };
      name = mkOption {
        type = types.nullOr types.str;
        default = null;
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
      records = mkOption {
        type = types.listOf recordType;
        default = [ ];
        apply = map (
          record:
          if (record.root != null) == (record.name != null) then
            throw "A DNS record must specify exactly one of root or name."
          else if record.root != null && !record.root then
            throw "A DNS record's root must be true when specified."
          else if record.proxied == true && record.ttl != null then
            throw "A proxied DNS record cannot specify a TTL."
          else
            lib.filterAttrs (_: value: value != null) record
        );
      };
    };
  };
in
{
  options.dns = mkOption {
    type = types.attrsOf zoneType;
    default = { };
    description = "Cloudflare DNS zones and their desired records.";
    apply = lib.mapAttrs (_: zone: lib.filterAttrs (_: value: value != null) zone);
  };
}
