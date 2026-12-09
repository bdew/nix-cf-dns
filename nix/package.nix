{
  python3,
  stdenvNoCC,
  makeWrapper,
  ...
}:
let
  runtimePython = python3.withPackages (ps: [
    ps.jsonschema
    ps.dnspython
  ]);
in
stdenvNoCC.mkDerivation {
  name = "nix-cf-dns-apply";
  src = ../src;
  nativeBuildInputs = [ makeWrapper ];
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    mkdir -p test-root/src test-root/tests
    cp -r "$src/." test-root/src/
    cp -r ${../tests}/. test-root/tests/
    ${runtimePython}/bin/python -m unittest discover -s test-root/tests -v
    runHook postCheck
  '';
  installPhase = ''
    install -Dm644 "$src/zones.schema.json" "$out/lib/nix-cf-dns/zones.schema.json"
    install -Dm755 "$src/nix-cf-dns-apply.py" "$out/lib/nix-cf-dns/nix-cf-dns-apply.py"
    makeWrapper "${runtimePython}/bin/python3" "$out/bin/nix-cf-dns-apply" \
      --add-flags "$out/lib/nix-cf-dns/nix-cf-dns-apply.py"
  '';
}
