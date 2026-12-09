# WHF-003 — Hermes distribution record

This record scopes the isolated Hermes distribution evidence for WHF-003. It
does not authorize production runtime integration or a Woobe release.

## Pinned source and build contract

| Field | Value |
| --- | --- |
| Upstream | `https://github.com/NousResearch/hermes-agent` |
| Release | `v1.0.0` |
| Commit | `2e0157dd930767521e3f9ed1a7f61a7b59a0576d` |
| Upstream `pyproject.toml` version | `0.0.0`; the tag and commit identify this source release |
| Upstream Python range | `>=3.11,<3.15`, as declared by `pyproject.toml` |
| Woobe Python requirement | `>=3.14`, declared in root `pyproject.toml` and `packages/woobe-core/pyproject.toml` |
| Nix runtime Python | `3.14.8`, resolved from the pinned nixpkgs input |
| Standalone Python in `pm/lock.json` | `3.14.9+20261021` (separate from the Nix runtime) |
| Build output | Upstream-supported Nix flake `minimal` |
| Target | `x86_64-linux`; isolated CI job with Nix sandboxing |

The exact SHA-256 values at the pinned source commit are:

| Input | SHA-256 |
| --- | --- |
| `flake.lock` | `f58b8a4f5191671555507b1d3e852e6b535b6cfd441d2177ced0860de5123055` |
| `uv.lock` | `b2809c540cc550b192e2112c415183e559ce7472bea6f0be61238c3830aa4dea` |
| `pm/lock.json` | `992c874b1d3993e8a4343a2b9fb2b109022cd89a3c9b33fc084514e3288a6163` |

The Nix-aware SBOM generator is `tiiuae/sbomnix` commit
`ba477ebb5b819adb731168ee47d36ce4b43807d5`; its own `flake.lock` SHA-256 is
`314d3aafe34797ce7dfbea28ca5f6a537f7917c15c9357182f55102891cdea95`. The
verified legal/plugin overlay is wrapped in a `runCommand` derivation using
the Hermes pin's locked nixpkgs input, so the final distribution path retains
Nix derivation metadata. `sbomnix` generates SPDX, CycloneDX and CSV
inventories from that final derived output and its runtime closure. Missing
license conclusions remain `NOASSERTION`.

The build must use the upstream `minimal` output and must not bypass the
upstream wheel/build guard. The pinned upstream output omits the root MIT
`LICENSE`, so CI makes a content-hashed distribution copy and places that
file alongside the plugin-scoped LICENSE/NOTICE files from the same clean,
pinned source. The plugin tree is materialized only in that copy so its
notices are part of the distributed payload; plugin bytes are rechecked
against the pin. This packaging overlay does not patch upstream source or
change runtime code. CI checks out the release tag, requires its exact commit,
verifies all three lock digests and the upstream Python lock, and builds with
lockfile writes disabled. It records hashes and recursive closure inventories
for both the upstream `.#minimal` output and the final derived distribution
path, plus SPDX/CycloneDX SBOM evidence for the final runtime closure. The
clean build uses the Nix sandbox and may fetch only the declared, lock-pinned
inputs. The CLI smoke runs from the final distribution store path in a Docker
`scratch` container with `--network none`, a read-only root filesystem, an
empty temporary home, and no credentials.

## Included plugins and licensing evidence

The pinned source contains 95 `plugin.yaml` manifests under `plugins/` plus a
Hermes Achievements subtree that has no manifest. The `minimal` output includes
the upstream `all` dependency group and bundles the complete `plugins/` tree;
it does not make each plugin an enabled Woobe capability. CI inventories every
file in that tree by path and SHA-256 and compares the packaged tree with the
pinned source. The 94 MIT manifests map to the root MIT license and the
security-guidance manifest maps to its plugin-scoped Apache-2.0 license. The
unmanifested Hermes Achievements subtree maps to its separate MIT license. CI
fails if any plugin file or legal file is added, removed, or changed.

The root Hermes `LICENSE` is MIT. The pinned source also contains these
plugin-scoped legal files, which must be preserved in the distribution and
artifact evidence:

- `plugins/hermes-achievements/LICENSE`
- `plugins/security-guidance/LICENSE`
- `plugins/security-guidance/NOTICE`

The Nix-aware SPDX/CycloneDX SBOM and recursive Nix closure inventory are
generated from the final derived distribution output. A companion
dependency table preserves each discovered package's declared and concluded
license values, including `NOASSERTION` where no conclusion is available.
Those entries require review against original package texts before any
further redistribution; SBOM generation alone is not legal certification.
The plugin license mapping and all four applicable source license/notice
files are verified against exact hashes and preserved inside the final Nix
store path. No Hermes artifact is included in a Woobe Core/EE image or
published as a Woobe product release by this ticket.

## Patch and update policy

The upstream source is consumed without local patches. The packaging overlay
only materializes plugin files and adds unchanged license texts, so the source
patch ledger remains empty for this pin. Any future source patch must identify
the upstream file and commit, exact patch, rationale, affected tests, and
removal condition; an undocumented fork or patch is not acceptable.

To update Hermes, change the full source commit and tag together, review the
upstream `flake.lock`, `uv.lock`, and `pm/lock.json`, regenerate the complete
plugin and realized dependency inventories, rebuild the SBOM and closure
evidence, compare legal files and output NAR hashes, run the isolated CLI
smoke, and obtain the required ticket and owner reviews. Moving a tag or lock
input without regenerating that evidence is not an update process.

The reproducible gate is
`.github/workflows/hermes-distribution.yml`; its small source and packaged
payload checks are in `scripts/ci/verify_hermes_distribution.py` with unit
coverage in `tests/unit/test_hermes_distribution_evidence.py`. The standard
Woobe `package-build` workflow still runs as a separate applicable PR check.

## Scope and evidence limits

The distribution is isolated from Woobe's runtime, databases, public API,
container images, and release pipeline. The smoke test imports the packaged
Hermes CLI, captures help and version output, and checks the runtime version
against the version evaluated from the pinned Nix output (currently 3.14.8)
from a fresh empty home with no credentials. The 3.14.9+20261021 Python entry
in `pm/lock.json` is a separate standalone toolchain pin. Docker disables
network access for both commands. The test does not use real model endpoints,
external services, or live capabilities. Passing the build and smoke proves
packaging and importability for this pin only, not semantic compatibility,
security of every plugin, or production readiness.
