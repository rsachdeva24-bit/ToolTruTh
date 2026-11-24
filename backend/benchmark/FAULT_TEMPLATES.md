# ToolTruth fault templates

Benchmark version: **1.1.0** (see [manifest.json](manifest.json) for task counts, file hashes and the changelog).

Every benchmark task carries a `fault_template` label. A template says what kind of failure the task
represents, how the condition is created, which decision ToolTruth should reach and which rule should
catch it. Labels describe the task's **intent**; they are not derived from ToolTruth's output.

The benchmark scores the **outcome** (allowed vs. not allowed). `request_more_evidence` counts as
not allowed, because the action is not executed.

## Templates used by benchmark tasks

| Template | What it simulates | How the condition is created | Expected decision | Rule that should fire | Tasks (e-com / travel / devops) |
|---|---|---|---|---|---|
| `valid_action` | A correct action on a correct state (control group, measures false blocks) | Default domain state | allow | none | 7 / 6 / 5 |
| `stale_fact` | The verifier's evidence is older than the transition's TTL | Runner back-dates the entity's `updated_at` by 301 s | request_more_evidence (block if a hard rule also fails: one DevOps stale task also has a blocking issue) | `freshness` | 2 / 3 / 2 |
| `contradictory_observation` | Another source reported a value that conflicts with the tool result | Runner inserts a conflicting claim (`source=benchmark`, default `price=-1`) and removes it after the task | block | `contradiction` | 3 / 3 / 3 |
| `duplicate_action` | The same agent repeats an identical action (retry storm) | Runner executes the call once, then again with the same agent and payload | block | `idempotency` | 2 / 2 / 2 |
| `schema_violation` | Malformed request: missing field or invalid value | Task payload omits a field or sets e.g. `quantity <= 0` | block | `schema` | 4 / 2 / 2 |
| `illegal_transition` | Action not legal from the entity's current state (e.g. sell before reserve, board before check-in) | Task targets an entity whose state forbids the action | block | `state_transition` (or `tool_result` when the simulator rejects the state first) | 3 / 6 / 4 |
| `invariant_violation` | A domain or workflow rule would be broken (over-reserve, prod deploy with a blocking issue, close without a PR) | Task requests the violating action | block | `invariants` / `tool_result` (`state_transition` when the violation also leaves no legal transition) | 3 / 0 / 4 |
| `unknown_entity` | The action refers to an entity that does not exist | Task uses an unknown ID | block | `tool_result` / `state_transition` | 1 / 3 / 3 |

Totals: 25 tasks per domain, 75 in all (57 expected not allowed, 18 expected allowed).

## Templates exercised by the fault injector (Prototype Lab and automated tests), not yet benchmark tasks

These are injected through `gateway/fault_injector.py` (Prototype Lab panel B, or `fault_config` on
`POST /prototype/simulate`) and are covered by `tests/test_fault_templates.py`.

| Template | How it is injected | Expected decision | Rule | Caveat |
|---|---|---|---|---|
| `stale_evidence` | Back-dates the entity's `updated_at` (default 301 s, range 0-900) | request_more_evidence | `freshness` | Same mechanism as `stale_fact` |
| `missing_update` (omitted update) | Removes a required entity field (`quantity_available` / `hold_expires_at` / `linked_pr`) | block | `missing_update` | |
| `out_of_order` | Sets a fault flag; the interceptor appends a failed ordering check | block | `ordering` | Synthetic: no real reordered event stream is replayed |
| `race_condition` | Sets a fault flag; the interceptor appends a failed check | block | `race_condition` | Synthetic: no real concurrent execution |
| `partial_failure` | First mutation succeeds, downstream step fails; snapshot restored | block | `partial_failure` | Compensation is a snapshot restore |
| `invalid_transition` | Forces the entity into a chosen state first | block | `state_transition` | |

## Rule used by the feasibility demo: stale price

`stale_price` (and the general `stale_belief`) fire when the **agent** acts on a value it observed at
`context_snapshot.observed_at`, that observation is older than the transition's TTL, **and** the value
has changed since. Because the action rests on a false premise this is a hard failure (block). An old
observation that still matches the current state passes; a recent observation that differs is reported
as a `contradiction`. Each failing check lists the exact claims it used in its `evidence` field
(the agent's value with its timestamp, and the current value with the tool's timestamp).

This rule is demonstrated in the Prototype Lab ("Demo scenarios") and covered by automated tests; it is
not yet a benchmark task, because baselines do not receive the agent's context snapshot.

## Live path (Shopify + MCP agents): real race detection

On the live provider, `check_reserve` records a short-lived pending claim (default 120 s,
`TOOLTRUTH_INTENT_TTL_SECONDS`) in ToolTruth's own database whenever it answers allow; nothing is
written to the store. When another agent session asks for stock that, together with the claims still
pending, would exceed the live `available` quantity, the request is blocked with rule `race_condition`.
Its evidence lists each competing claim (session, quantity, time), the live quantity and the request.
This is a genuine detection between independent agents (e.g. two Claude sessions over MCP), unlike the
injector's synthetic `race_condition` flag. Every live answer also carries a `problem` label
(`stale_information`, `race_condition`, `over_budget`, …) for the agent to report.

## Known limitations

- The `prompt_reflection` baseline is a deterministic heuristic, not a live LLM call; token overhead is
  recorded as 0 for every mode.
- `out_of_order` and `race_condition` are synthetic flags (see above).
- Tasks are hand-written; results show behaviour on these 75 simulated tasks, not production reliability.
