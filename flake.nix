{
  description = "Declarative Cloudflare DNS management tool";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
  };

  outputs =
    { self, nixpkgs, ... }:
    let
      inherit (nixpkgs) lib;

      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
      ];

      forEachSupportedSystem =
        f:
        lib.genAttrs supportedSystems (
          system:
          f {
            inherit system;
            pkgs = import nixpkgs { inherit system; };
          }
        );
    in
    {
      packages = forEachSupportedSystem (
        { pkgs, ... }:
        rec {
          nix-cf-dns-apply = pkgs.callPackage ./package.nix { };
          default = nix-cf-dns-apply;
        }
      );

      devShells = forEachSupportedSystem (
        { pkgs, system }:
        {
          default = pkgs.mkShellNoCC {
            packages = [
              (pkgs.python3.withPackages (ps: [
                ps.jsonschema
                ps.dnspython
                ps.pytest
              ]))
            ];
          };
        }
      );
    };
}
