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
      nixosModules.default = import ./nix/module.nix;

      packages = forEachSupportedSystem (
        { pkgs, ... }:
        rec {
          nix-cf-dns-apply = pkgs.callPackage ./nix/package.nix { };
          default = nix-cf-dns-apply;
        }
      );

      lib.combine-dns-zones = import ./nix/combine.nix;
      lib.make-apply = import ./nix/make-apply.nix;

      checks = forEachSupportedSystem (
        { pkgs, ... }:
        {
          module =
            assert import ./tests/module.nix { inherit lib; };
            assert import ./tests/combine.nix { inherit pkgs; };
            pkgs.runCommand "nix-cf-dns-module-test" { } "touch $out";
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
