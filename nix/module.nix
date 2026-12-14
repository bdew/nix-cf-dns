{ lib, config, ... }:
let
  inherit (lib) mkOption types;

  recordType = types.submodule {
    options = {
      name = mkOption {
        type = types.str;
        description = "Fully qualified DNS name; must belong to a configured zone.";
      };
      type = mkOption {
        type = types.str;
        description = "DNS record type, e.g. A, AAAA, CNAME, MX or TXT.";
      };
      value = mkOption {
        type = types.str;
        description = "Record value; MX, SRV, CAA and URI use zone-file RDATA syntax.";
      };
      ttl = mkOption {
        type = types.nullOr types.int;
        default = null;
        description = "TTL in seconds; unset means 3600. Must not be set for proxied records.";
      };
      proxied = mkOption {
        type = types.nullOr types.bool;
        default = null;
        description = "Whether the record is proxied through Cloudflare; unset means false.";
      };
    };
  };

  zoneType = types.submodule {
    options = {
      id = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "Cloudflare zone ID.";
      };
      key = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "Cloudflare API token reference, either file:<path> or env:<variable>.";
      };
      ignore_types = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Record types left untouched everywhere in the zone.";
      };
      ignore_types_root = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Record types left untouched at the zone apex only.";
      };
      ignore_names = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Names (relative, fully qualified, or @ for the apex; glob wildcards allowed) whose records of every type are left untouched.";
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
    generateCanonicalRecords = mkOption {
      type = types.bool;
      default = false;
      description = ''
        Add A and AAAA records for `canonicalName`, based on the addresses in
        `networking.interfaces.*.ipv4.addresses` and
        `networking.interfaces.*.ipv6.addresses`.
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

  config.dns.records = lib.mkIf config.dns.generateCanonicalRecords (
    let
      name =
        if config.dns.canonicalName == null then
          throw "dns.generateCanonicalRecords requires dns.canonicalName to be set."
        else
          config.dns.canonicalName;
      interfaces = lib.attrValues (config.networking.interfaces or { });
      addresses = family: lib.concatMap (i: map (a: a.address) i.${family}.addresses) interfaces;
      mk = type: value: { inherit name type value; };
    in
    builtins.seq name (map (mk "A") (addresses "ipv4") ++ map (mk "AAAA") (addresses "ipv6"))
  );
}
