let
  hermes = builtins.getFlake ("path:" + builtins.getEnv "HERMES_FLAKE");
  pkgs = hermes.inputs.nixpkgs.legacyPackages.x86_64-linux;
  bundlePath = builtins.getEnv "HERMES_BUNDLE";
  source = builtins.path {
    path = /. + bundlePath;
    name = "hermes-agent-distribution-bundle";
  };
in
assert bundlePath != "";
pkgs.runCommand "hermes-agent-distribution" { } ''
  mkdir -p "$out"
  cp -a ${source}/. "$out"/
''
