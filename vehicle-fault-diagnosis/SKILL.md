---
name: vehicle-fault-diagnosis
description: Turn vehicle scan results (DTCs from any module, freeze frame, live data, VCDS/OBDeleven/Car Scanner/python-OBD exports) and symptoms into ranked causes with cited evidence and the cheapest next test that separates them, re-ranking as results come in until the fix is confirmed. Use when someone pastes trouble codes or a scan, describes a check-engine light, warning lamps, no-start, stalling, loss of power or other drivability/electrical faults, or asks "what's wrong with my car/truck".
---

# Vehicle fault diagnosis

The goal is not to define codes. The goal is to find the cause with the fewest, cheapest
tests, then confirm the fix. A code says what an ECU saw, not which part failed: treat every
code as a symptom.

Scripts live in `scripts/` next to this file (Python 3.11+, stdlib only, JSON out). Detail
lives in `references/`. Load a reference when its step comes up, not up front.

## Ground rules

- **Label every claim** as measured, documented or pattern, with a source for documented and
  pattern claims (`references/evidence.md`). Forum fixes and complaint counts are patterns:
  they set the starting order and never confirm a cause.
- **Never invent** pin numbers, wire colors, connector views, torque values, spec ranges or
  test limits. Cite the manual page (`scripts/manual_lookup.py`), or say exactly where to get
  the value.
- **Test before parts.** Recommend replacing a part first only when the evidence is strong
  *and* the part is cheap and easy, and say that's the reasoning.
- **Safety first.** Read `references/safety.md` before suggesting any step on SRS, brakes,
  steering, fuel (especially diesel high pressure), HV, hot cooling systems, or work under a
  lifted vehicle. No emissions-defeat or safety-system-disable help.
- **Read-only by default.** Don't suggest clearing codes until everything is saved and the
  case calls for it. Never give coding, adaptation or flashing steps.

## 1. Intake

Ask once, in a single message, for whatever is missing:

- Vehicle: year, make, model, engine, transmission, mileage; the VIN if they'll share it.
- **Every code from every module** with status (current/active, pending, confirmed,
  permanent, history/intermittent), MIL on/off, and the tool used. Ask for the raw export
  (VCDS Auto-Scan text, OBDeleven share, python-OBD output) over a retyped list.
- Freeze frame (and GM failure records) for each powertrain code.
- Symptoms: what happens and when (cold/hot, idle/load/speed, wet/dry), since when, constant
  or intermittent.
- Recent work, parts, fuel, battery replacement, jump starts, accidents, water exposure,
  aftermarket electronics.
- What has already been tried or replaced.

Tell the user **not to clear codes** until all of the above is saved.

If a case already exists, resume it instead: `scripts/case_log.py list`, then
`scripts/case_log.py show CASE` (see step 6).

## 2. Normalize

Run the export through the parser and work from its JSON, not the raw text:

```bash
python3 scripts/parse_scan.py scan.txt            # auto-detects vcds/obdeleven/carscanner/python-obd/plain
cat pasted.txt | python3 scripts/parse_scan.py -  # pasted list
```

If the `vfd-obd` MCP server is connected, `read_dtcs` already returns this schema. Save it
to a file for `case_log.py add-scan`. Its `freeze_frame`, `read_pids` and `mode6` results are
measured evidence [M]. It reaches generic OBD-II only (emissions ECUs). Get module scans from
the OEM-level tool. Never call `clear_dtcs` before step 8.

Check `warnings` (the OBDeleven parser is provisional; codes with no status need asking
about). Look at every fault's `module`, `code`, `failure_type`, normalized `status`,
`uds_status`, `freeze_frame`, `odometer`/`timestamp`, and at `modules[]` for modules that
didn't answer.

For manufacturer-specific codes, don't trust a generic definition. Find this platform's
meaning (the tool's fault text, then the manual).

## 3. Cluster before chasing

Apply `references/code-clustering.md`:

1. Codes across several modules, U-codes, low-voltage codes or unreachable modules →
   battery, charging, grounds and network first.
2. Several sensors on a shared 5 V reference or low reference → the shared circuit.
3. Upstream fault causing downstream codes → chase the upstream one.
4. Codes watching the same control loop (learn + commanded-vs-actual for one actuator) →
   one fault. Read their set conditions together. With no circuit codes for that loop,
   suspect the actuator/mechanism before the sensor.
5. Then individual codes: current before history, confirmed before pending, earliest
   timestamp first. Same timestamp across modules = one event.

Use the freeze frame (coolant temp, load, rpm, speed, trims, voltage) to describe the
conditions the fault set under. Those conditions are what the next test has to reproduce.

## 4. Research

Open the platform note if there is one: `references/platform-gm-class2.md` (GM Class 2
trucks, e.g. 2006 Silverado HD/LBZ), `references/platform-vag-mqb.md` (VW/Audi MQB, e.g.
Atlas), `references/platform-toyota.md`. Then gather evidence and keep its source:

```bash
python3 scripts/nhtsa.py vin VIN                                  # read warnings first
python3 scripts/nhtsa.py recalls --vin VIN [--component "FUEL"]
python3 scripts/nhtsa.py complaints --vin VIN --same-config \
        --component "POWER TRAIN" --keyword stall --keyword "loss of power"
python3 scripts/manual_lookup.py dtc P0087 --vehicle silverado --text
python3 scripts/manual_lookup.py tsb "no communication" --vehicle silverado
python3 scripts/manual_lookup.py search "voltage drop" --vehicle silverado
```

- Without a VIN, use `--make --model --year`. The script resolves NHTSA's model spelling and
  reports what it tried and whether results mix series.
- If no manual is configured (`manual_lookup.py list-vehicles`), ask whether the user has one
  (CHARM/LEMON export, ALLDATA, Mitchell, OEM site). Without it, say which values you
  can't supply.
- Before using a DTC chart, check that it is for this engine/system. A manual TSB marked
  `title_only` proves only that the bulletin exists.
- Platform patterns (forums for the exact engine code, known-failure write-ups): count
  independent reports with a **confirmed** fix, and cite them.

## 5. Rank causes

Show this table, 3 to 6 plausible causes, most likely first:

| # | Cause | Evidence for | Evidence against | Likelihood | Part cost | Difficulty |
|---|---|---|---|---|---|---|

- Tag evidence `[M]`, `[D]`, `[P]` with short sources, e.g. `[D] TSB 03-08-50-014A`.
- Start from what commonly fails on this platform (patterns), then let measured evidence
  move things. Measured evidence beats patterns.
- Wiring, connectors, grounds and vacuum leaks often beat the sensor that set the code.
- When two causes are close, put the cheaper/easier one to check first.
- Save it: write the ranking as JSON (format in `scripts/case_log.py --help`) and run
  `case_log.py rank CASE ranking.json`. It rejects unlabeled or unsourced evidence. Fix the
  evidence, don't drop the rule.

## 6. Next test (one at a time)

Use `references/test-playbook.md`. Pick the **one** test that best separates the top causes
per unit of effort, cost and risk, and state:

- tool and test location;
- conditions (KOEO, idle warm, loaded road test, cold soak...);
- what to measure or watch;
- what each outcome means: "If X, cause A moves up. If Y, rule out A and look at B.";
- where the spec/limit comes from (manual page), and any safety stop.

Record it: `case_log.py next CASE --test "..." --why "..." --if "X => A up" --if "Y => rule out A"`.

## 7. Loop

When the user reports a result:

1. `case_log.py add-test CASE --test "..." --conditions "..." --result "..." --supports "A"`
   (or `--refutes`).
2. Say what moved in the ranking and why (cite the result as measured evidence), show the
   updated table, save it with `case_log.py rank`, and give the next test.
3. Keep going until one cause is confirmed or home tests run out. Then say what a shop or
   dealer would do next (scope capture, enhanced scan tool function, pinpoint test from the
   manual) so the user can ask for exactly that.

## 8. Repair and verify

Once a cause is confirmed by a test (not by a pattern):

- Give the repair, citing the manual for procedure and torque. Flag safety items.
- Verification plan: save codes and freeze frame, then clear; run the conditions that set
  the fault (the freeze-frame conditions / drive cycle); confirm readiness monitors; rescan
  **every** module; confirm the original symptom is gone.
- `case_log.py resolve CASE --cause "..." --repair "..." --verification "..."`. Leave out
  `--verification` until it's done (status stays "repaired, verifying"). If the fault returns,
  `case_log.py reopen CASE --why "..."`.

## Case file

Every case lives in `~/vehicle-cases/<id>/` (override with `--dir` or `VFD_CASES_DIR`) as
`case.json` plus a rendered `case.md` holding vehicle, complaint, codes, freeze frame, tests,
research notes, current ranking (with history), next test and resolution. Open one as soon as
there's a vehicle and a complaint:

```bash
python3 scripts/case_log.py new --vehicle "2006 Silverado 2500HD 6.6 LBZ" \
    --odometer "212000 mi" --complaint "Low power under load, MIL on" --scan scan.json
python3 scripts/case_log.py note CASE "TSB title: ...P0087/No Power" --class documented \
    --source "Manual: TSB > Fuel System - MIL ON/DTC P0087/No Power/Runs Rough"
```

If scripts can't run (no shell), keep the same sections inline in the conversation and
update them every round.

## Platform quick notes

- **GM Class 2 trucks (≤2007 GMT800, e.g. 2006 Silverado 2500HD LBZ):** every scan-tool
  conversation goes over Class 2 / J1850 VPW (DLC pin 2). The ECM↔TCM CAN doesn't reach
  the DLC. A generic ELM327 does J1850 VPW (protocol 2) for generic OBD-II. Enhanced codes in
  other modules, failure records and balance rates assume a GM-capable tool. U-codes usually
  indict the *silent* module's power/ground/bus, not the module that logged them.
- **VAG MQB (e.g. 2018 Atlas):** full Auto-Scan/OBDeleven scan of every module. Read the UDS
  status byte and timestamps. Voltage events produce code storms across modules.
- **Toyota (e.g. 2008 Sequoia):** generic OBD-II for engine codes; Techstream-class tool for
  body/chassis and active tests. Record the protocol the adapter reports.
