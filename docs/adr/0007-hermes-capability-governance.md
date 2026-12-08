# ADR 0007 — Capability and collaboration governance for Hermes

**Status:** Proposed — pending explicit owner ratification in WHF-002 #223.
**Scope:** D05–D08.
**Normative source:** migration package v1.0, SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.

This ADR describes proposed policy boundaries only. It adds no capability, tool, plugin, child Agent, Goal, Kanban board or scheduler.

## Context

The Woobe baseline locates policy enforcement in Core's Agent tool gateway and Network execution boundary. The Hermes registry, plugin hooks, subagent tools, memory and browser/terminal backends are candidates for reuse; the baseline does not certify their compatibility or isolation. A UI toggle alone is not enforcement, and a hidden tool is not an authorization boundary.

## Proposed decisions

| ID | Proposal — still pending owner ratification | Required evidence before dependent behavior |
| --- | --- | --- |
| D05 | New and dangerous capabilities default OFF; retain legacy behavior only through an explicit compatibility mapping | Inventory; unknown/incompatible schema fails closed; OFF blocks discovery, initialization, dispatch, callbacks and alternate paths |
| D06 | Protected/secret External Context stays outside prompts, logs, traces and public streams; existing model-visible projections are allowed only when declared and authorized | Synthetic canaries across Agent, child, logs, traces, SSE and export; unauthorized projection denied |
| D07 | Managed delegation is a Woobe-authorized DAG. Temporary Hermes children inherit NetworkLimits, receive a strict capability subset, have no independent Woobe key/Release, and return bounded structured results. Candidate fan-out cap: 4 concurrent children per parent | Chain/fan-out, root-target denial, edge denial, repeated distinct task, retry deduplication, atomic budget reservation and cancellation; token/cost source and exact fallback remain owner decisions |
| D08 | Persistent Goals, Kanban and scheduling are opt-in adapters to verified Hermes primitives; every finite Run enters Woobe Acceptance. Candidate Goal caps: 5 iterations, 24 hours per activation, 1 active Run per Goal | Inventory and license review; leases, idempotency, finite limits, revocation and no duplicate scheduling; no Goal/Scheduling numeric baseline exists |

The capability descriptor/binding schemas, stable IDs, alias versioning and inherited policy intersection in `specs/02-CAPABILITIES.md` are conceptual contracts. The spec says non-tool capabilities (for example memory lifecycle, compression and scheduling) need equivalent OFF enforcement. Dependencies do not auto-enable a capability. Revocation remains authoritative even when a Release freezes configuration.

## Threats and alternatives

| Alternative / threat | Why it is not the proposal |
| --- | --- |
| Enable new upstream capabilities by default | A default would silently grant discovery or execution authority to existing Agents and Releases |
| Enforce OFF only in UI or tool listing | Direct dispatch, plugin callbacks, skills, child paths or initialization could bypass presentation controls |
| Treat protected context as safe because it is outside a tool schema | Context can still leak through prompt assembly, traces, logs, child calls, subprocess environment or exports |
| Let Hermes create Managed Agent Runs directly | It could bypass Woobe Release pinning, Network edges, run identity, budgets and durable journal ownership |
| Add an unrestricted message bus or scheduler | It creates a second task authority, can create loops, and bypasses finite Acceptance and cancellation |
| Promise browser/terminal/computer safety without OS/network isolation | Policy flags do not constrain a process that retains host filesystem, socket or unrestricted egress access |

If the selected Hermes revision lacks a suitable primitive, the downstream ticket must document the exact missing symbol/contract, inspected commit, alternatives, impact and tests, then block for owner disposition. A replacement implementation or “secure by toggle” claim is not silently approved here.

## Proposed ownership and limits

- Woobe owns descriptor catalog, effective policy, binding provenance, authorization, budgets, revocation and audit/event identity.
- Hermes may provide execution registries, skills, plugins, memory and temporary subagents through a narrow adapter after upstream symbols and licenses are verified.
- Woobe owns Managed Agent graph edges, immutable Agent/Release bindings and Network Session/Run identity. Child output is schema-checked, bounded, redacted and returned to its caller; no raw chain-of-thought is a contract.
- `spawn` for a temporary subagent does not grant a new Woobe identity, key, Release or access to other nodes. The candidate base limits above require owner ratification in #223; implementation tickets may impose stricter limits for their scope, but may not expand the ratified ceilings or reset inherited budgets without owner disposition.
- A Goal, task claim or cron event cannot execute indefinitely or skip Acceptance. Pause/revoke prevents new cycles; in-flight runs still use the existing governed lifecycle.

## Observed NetworkLimits and proposed child budget

WHF-001's source snapshot has a concrete Woobe baseline. `NetworkLimits` in `packages/woobe-core/src/modules/network/domain/entities.py` defaults to `max_depth=4`, `max_invocations=16`, `timeout_seconds=90` and `tool_result_max_chars=16_000`. `validate_network_definition()` in `packages/woobe-core/src/modules/network/domain/graph.py` enforces hard maxima of depth `8`, invocations `64`, timeout `300` seconds and result size `64_000` characters. `tests/modules/network/unit/test_graph.py` covers defaults and hard-limit rejection. These are observed Woobe values, not new Hermes limits.

| Limit | Current default | Current hard cap | D07/D08 proposal |
| --- | ---: | ---: | --- |
| Delegation depth | 4 | 8 | Preserve; child depth counts in the parent's depth |
| Total invocations | 16 | 64 | Preserve; count root, Managed Agents and temporary children together |
| Network timeout | 90 seconds | 300 seconds | Preserve; each child inherits the parent deadline and cannot reset it |
| Tool/child result size | 16,000 characters | 64,000 characters | Preserve; apply the bound to the child result and any materialized summary |

No common numeric token/cost budget or temporary-child fan-out limit was found in the Woobe baseline. These are open owner decisions. Candidate policy pending ratification:

| Budget / concurrency rule | Candidate proposal | Evidence status |
| --- | --- | --- |
| Concurrent temporary children | At most 4 per parent invocation; total invocation count remains within the existing Network limit | No Woobe fan-out default observed; candidate only |
| Tokens | A child may reserve only from the remaining token budget of its accepted parent Run; children share one atomic parent reservation and cannot reset the budget | No single aggregate Acceptance token ceiling observed; exact source/unit is an owner decision. If absent or unmeasurable, fail closed and do not dispatch the budgeted capability |
| Cost | A child may reserve only from a declared/measurable cost ceiling already carried by the accepted parent Run; unknown pricing is not treated as zero | No generic Acceptance cost ceiling observed; exact source/currency is an owner decision. If absent or unmeasurable, fail closed and do not dispatch the budgeted capability |
| Goal concurrency | At most 1 active Run per Goal, guarded by a durable lease and idempotency key | No Goal baseline observed; candidate only |
| Goal lifetime | At most 5 cycles and 24 hours per activation; first exhausted bound stops scheduling | No Goal baseline observed; candidate only |

The baseline does expose model context/input policy and provider-reported token/cost usage, but these are not a uniform aggregate accepted-Run ceiling. D07/D08 must not create an independent child budget authority. The owner must either ratify inherited fail-closed budgeting or name a single canonical Acceptance budget field/unit before implementation. Exact token/cost limits remain open; no synthetic numeric value is asserted as evidence.

## Owner disposition

**Pending.** The owner must record `ratified`, `amended` (with the affected D IDs), or `rejected/deferred` for each proposal in #223. No capability or collaboration behavior is authorized until then.

## Normative references

- `specs/00-DECISOES.md`: D05–D08.
- `specs/02-CAPABILITIES.md`: catalog, effective policy, OFF enforcement, visibility and bypass threats.
- `specs/06-NETWORKS.md`: Managed delegation, temporary children, bounds, dedup and structured return.
- `specs/07-AUTONOMIA.md`: finite Goals/Scheduling and Acceptance entry.
- `specs/05-DURABILITY.md`: durable identity, cancellation and event ownership.
