# WHF-007 — Capability catalog

The Core application module `modules.agent.application.capability_catalog`
provides deterministic, read-only metadata for all 19 IDs in normative
`specs/02-CAPABILITIES.md`. The catalog does not discover, import, initialize,
enable, or dispatch runtime tools. Every descriptor has schema version `1`,
`implementation_revision: null`, `state: catalog_only`,
`runtime_available: false`, and `enabled_by_default: false`. This issue does
not implement a Woobe adapter or runtime binding.

## Pinned upstream audit

The upstream inventory is based on the static source at Hermes revision
`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`. `provenance.source_revision`
identifies this audited source pin. `upstream_status` describes only whether
that pin contains a corresponding feature; it never means that Woobe has
implemented, enabled, or made a capability available at runtime.

`HERMES-CAPABILITY-PROVENANCE.json` records each capability's upstream source
paths at that revision. Tests assert the catalog matches the manifest. To
verify the paths exist in a local Hermes checkout at the exact pin, run:

```bash
python scripts/validation/check_hermes_capability_provenance.py \
  --checkout /tmp/hermes-pinned
```

The manifest regression test was exercised RED by temporarily substituting
the incorrect `agent/plugin_capabilities.py` source path, then GREEN with the
corrected `hermes_cli/plugin_capabilities.py` path. The pinned checkout check
verified all 57 manifest path entries at the revision above.

| Capability | Upstream status | Audited tools or lifecycle |
| --- | --- | --- |
| `skills` | partial | `skills_list`, `skill_view`, `skill_manage` |
| `skill_learning` | partial | `skill_manage`, curator, skill ledger |
| `memory` | partial | `memory` |
| `session_search` | partial | `session_search` |
| `context_compression` | supported | `ContextEngine.should_compress()` / `compress()` lifecycle |
| `web_search` | partial | `web_search`, `web_extract` |
| `browser` | partial | `browser_exec`, `browser_cdp`, `browser_dialog`, `browser_vault` |
| `terminal` | partial | `terminal`, `process_manage` |
| `filesystem` | partial | `read_file`, `write_file`, `patch`, `search_files` |
| `code_execution` | partial | `execute_code` |
| `computer_use` | partial | `computer_use` |
| `subagents` | partial | `delegate_task` |
| `agent_delegation` | unavailable | No Managed Agents graph/contract equivalent; `delegate_task` is the distinct `subagents` feature |
| `kanban` | partial | 15 `kanban_*` registry entries |
| `persistent_goals` | supported | Session-keyed goal lifecycle |
| `scheduling` | supported | Cron job/scheduler lifecycle |
| `plugins` | partial | Dynamic manifest, hook, and tool registration (`hermes_cli/plugins.py`, `hermes_cli/plugin_capabilities.py`, `tools/registry.py`) |
| `approvals` | partial | Action-specific approval gates |
| `trajectories` | partial | Opt-in trajectory persistence lifecycle |

The source paths and evidence are stored per descriptor. Tool names come from
the pinned `ToolEntry`/toolset registration paths. Lifecycle features do not
receive invented tool names. Plugin tool names are dynamic and are not a
stable list. The pin's `ToolEntry` does not centralize dependencies,
`required_model_ops`, or visibility modes, so these fields serialize as
`null`, appear in `unknown_fields`, and carry diagnostics. They are not
silently represented as empty lists.

`required_environment` is populated only when the source explicitly declares
unconditional requirements. For `web_search`, `required_environment` is
unknown (`null`) and the registry's provider/gateway names are returned in
`conditional_environment`; a consumer cannot mistake them for universally
required variables. `computer_use` has an explicitly empty registry
declaration; its independent availability check still runs upstream. Other
capabilities report unknown environment requirements with diagnostics where
checks are dynamic.

Static resource metadata is recorded where the source gives concrete bounds:
web result/input caps, terminal result/timeout defaults, file and code result
caps, subagent defaults, kanban list/attachment limits, and the persistent
goal turn default. These are upstream facts, not Woobe policy. Runtime- or
backend-dependent limits remain `null` with diagnostics. The catalog does not
claim Woobe egress, filesystem isolation, budget, quota, or authorization
enforcement.

## Schemas and resolution

All capability configuration schemas use JSON Schema Draft 2020-12 and close
every object with `additionalProperties: false`. Their required fields reflect
the minimum ON parameters in `specs/02-CAPABILITIES.md`; schema version `1` is
catalog metadata only. No secret values are included.

`CapabilityCatalog.resolve(id)` resolves a canonical ID at its current schema
version. Aliases use separate explicit versions and target one exact schema
version. Unknown IDs, missing alias versions, unsupported versions, invalid
declared dependency edges/cycles, malformed schemas, unresolved references,
and external schema references fail closed. Unknown dependency metadata remains
explicitly unknown and cannot activate anything; no activation API exists.
Listings return copies.

`GET /ai/capabilities` returns descriptors and versioned aliases in the
standard API envelope. It is a read-only catalog diagnostic. `upstream_status`
is source-audit context; `state`, `runtime_available`, and
`enabled_by_default` continue to report the Woobe runtime as catalog-only and
OFF. This route does not report effective project/runtime policy, which has no
capability binding implementation in this ticket.

The API boundary requires Agent services to come through
`modules.agent.entrypoint`. The catalog builder is therefore re-exported via
`composition/public_api.py` and `entrypoint.py`. On base `587991e`, these are
two one-line additions in separate hunks near existing catalog imports and
exports. They do not overlap the current #220 hunks for OperationModel
builders at the end of `composition/public_api.py` or the #220 entrypoint
additions at the file start and end. Recheck those hunks before any later
branch update; do not copy or modify #220's changes as part of this ticket.

## Local checks

Focused contract coverage is in `tests/unit/agent/test_capability_catalog.py`
and `tests/unit/agent/test_capability_catalog_routes.py`. Tests cover every
normative ID, upstream status, pin provenance, tool mapping, known and unknown
metadata, the distinction between `agent_delegation` and `subagents`, disabled
catalog-only state, strict versioned schemas, dependency validation, aliases,
fail-closed errors, and copy isolation. HTTP tests check the read-only response
envelope and aggregator registration. Fake fixtures do not invoke external
services or runtime tools.
