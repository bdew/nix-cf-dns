# nix-cf-dns

nix-cf-dns manages Cloudflare DNS records declaratively with NixOS.

## Setup

Import the module in the relevant NixOS configurations:

```nix
{
  imports = [ inputs.nix-cf-dns.nixosModules.default ];
}
```

Configure one or more zones and records:

```nix
dns.zones."example.com" = {
  id = "cloudflare-zone-id";
  key = "env:CLOUDFLARE_API_TOKEN"; # or file:/path/to/token
  ignore_types = [ "NS" ];
  ignore_types_root = [ ];
  ignore_names = [ "_acme-challenge.*" ];
};

dns.records = [
  {
    name = "www.example.com";
    type = "CNAME";
    value = "example.com";
  }
];
```

Zones and records may be defined in different server configurations. Their
definitions are merged before they are applied. Zone settings and records are
combined across the supplied NixOS configurations.

## Module options

- `dns.zones.<zone>.id` — Cloudflare zone ID.
- `dns.zones.<zone>.key` — API token reference: `env:VARIABLE` or `file:/path`.
- `dns.zones.<zone>.ignore_types` — record types left untouched throughout the zone.
- `dns.zones.<zone>.ignore_types_root` — record types left untouched at the zone apex.
- `dns.zones.<zone>.ignore_names` — names left untouched; names may be relative,
  fully qualified, `@` for the apex, or contain glob wildcards.
- `dns.records` — desired records. Each record has `name`, `type`, `value`, and
  optional `ttl` and `proxied` fields.
- `dns.canonicalName` — canonical server name for generated service CNAMEs.
  Defaults to `networking.fqdn`.
- `dns.generateCanonicalRecords` — when true, generate A and AAAA records for
  `canonicalName` from configured network interface addresses.

Record names must belong to a configured zone. Proxied records cannot specify a
TTL. If `ttl` is omitted, it defaults to 3600 seconds; if `proxied` is omitted,
it defaults to false.

## Applying changes

`lib.make-apply` generates an app that reconciles the merged DNS configuration:

```nix
apps.${system}.dns-apply = inputs.nix-cf-dns.lib.make-apply {
  inherit nixosConfigurations;
  pkgs = nixpkgs.legacyPackages.${system};
};
```

```sh
nix run .#dns-apply             # dry-run: show changes only
nix run .#dns-apply -- --all    # also show unchanged and ignored records
nix run .#dns-apply -- --apply  # apply the displayed changes
```