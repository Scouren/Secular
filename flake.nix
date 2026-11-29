{
  description = "rla: relative layout on a Zig core (Zig 0.18.0-dev, CPython extension)";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    zig-overlay.url = "github:mitchellh/zig-overlay";
    zig-overlay.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs =
    {
      nixpkgs,
      flake-utils,
      zig-overlay,
      ...
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        # Schemify's and SpiceRack's Zig, 0.18.0-dev.1151 (build.zig.zon minimum_zig_version).
        zig = zig-overlay.packages.${system}."master-2026-11-14";
      in
      {
        devShells = rec {
          default = pkgs.mkShell {
            packages = [
              zig
              pkgs.python3
            ];
            shellHook = ''export ZIG_GLOBAL_CACHE_DIR="''${XDG_CACHE_HOME:-$HOME/.cache}/zig-${builtins.baseNameOf zig}"'';
          };
          # `nix develop .#check`: the open sign-off tools, for DRC/LVS of real-circuit examples.
          check = pkgs.mkShell {
            inputsFrom = [ default ];
            packages = [
              pkgs.magic-vlsi
              pkgs.netgen-vlsi
              pkgs.klayout
              # The PDKs' own KLayout DRC/LVS runner scripts import these (gf180mcu, IHP).
              (pkgs.python3.withPackages (p: [ p.klayout p.docopt ]))
            ];
            inherit (default) shellHook;
          };
        };
      }
    );
}
