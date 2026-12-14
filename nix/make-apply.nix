{ pkgs, nixosConfigurations }:
let
  dnsConfig = import ./combine.nix {
    inherit pkgs;
    inherit nixosConfigurations;
  };

  dnsApply = pkgs.callPackage ./package.nix { };

  wrappedApp = pkgs.writeShellApplication {
    name = "dns-apply";
    text = ''
      exec ${dnsApply}/bin/nix-cf-dns-apply "${dnsConfig}" "$@"
    '';
  };
in
{
  type = "app";
  program = "${wrappedApp}/bin/dns-apply";
}
