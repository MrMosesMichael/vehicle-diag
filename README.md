# vehicle-fault-diagnosis

The reasoning layer for vehicle diagnostics, packaged as an Agent Skill. It's not a code
reader. It takes scan results and symptoms, ranks causes with **cited evidence**, picks the
cheapest test that separates the top causes, re-ranks as you report results, and walks you
through confirming the fix. Every case is kept in a resumable case file.

```
vehicle-fault-diagnosis/          <- the skill (what gets installed)
  SKILL.md                        workflow: intake → normalize → cluster → research → rank → test → loop → verify
  references/                     clustering rules, test playbook, platform notes, safety, evidence rules
  scripts/                        stdlib-only Python 3.11+, JSON out
    parse_scan.py                 VCDS / OBDeleven / python-OBD / pasted list  → one schema (vfd.scan/1)
    nhtsa.py                      VIN decode, recalls, complaints (filters, counts, cache)
    manual_lookup.py              DTC charts, TSBs, page search in YOUR local service manual
    case_log.py                   case.json + case.md: codes, tests, ranking history, resolution
tests/                            pytest, offline (recorded NHTSA responses, synthetic scans/manual)
examples/demo.sh                  end-to-end run on fixtures
```

**Evidence rules.** Every claim about a cause is labelled **measured** (your scan/test),
**documented** (manual, TSB, recall, datasheet) or **pattern** (complaints, forums), and
documented/pattern claims need a source. `case_log.py` rejects rankings that break this.
Specs, pinouts and torque values are never invented: they come from a cited manual page or
the skill tells you where to find them.

**Safety.** Stops are built in for SRS, brakes/steering, diesel high-pressure fuel, HV,
pressurized cooling and lifted vehicles. Nothing is written to the vehicle. No
emissions-defeat help, no coding/adaptations/flashing.

## Install

The scripts need only Python 3.11+. Nothing to `pip install` for the skill itself.

### Claude Code

```bash
git clone <this repo> ~/src/vehicle-diag
ln -s ~/src/vehicle-diag/vehicle-fault-diagnosis ~/.claude/skills/vehicle-fault-diagnosis
```

Restart Claude Code. The skill triggers on pasted codes/scans or symptom descriptions, or you
can ask for it by name. If you already uploaded an earlier draft with the same name (e.g. via
claude.ai), disable that one so only one `vehicle-fault-diagnosis` is active.

Optional, so the skill can read your service manuals (local HTML exports from Operation CHARM /
LEMON):

```bash
mkdir -p ~/.config/vehicle-fault-diagnosis
cat > ~/.config/vehicle-fault-diagnosis/manuals.json <<'EOF'
{
  "silverado": "/Users/you/manuals/2006 Chevrolet Silverado 2500 4WD V8-6.6L DSL Turbo"
}
EOF
python3 ~/src/vehicle-diag/vehicle-fault-diagnosis/scripts/manual_lookup.py list-vehicles
```

Manuals are copyrighted. They stay on your disk, are never bundled, and `.gitignore` keeps
`manuals.json` and case folders out of the repo.

### Claude Desktop (and claude.ai)

1. Package the skill folder:
   ```bash
   cd ~/src/vehicle-diag
   zip -r vehicle-fault-diagnosis.skill vehicle-fault-diagnosis -x '*/__pycache__/*'
   ```
2. Settings → Capabilities: turn on code execution, then under Skills upload
   `vehicle-fault-diagnosis.skill`.
3. Limits there: scripts run in Claude's sandbox, so
   - `manual_lookup.py` can't see manuals on your disk (use Claude Code for that);
   - `nhtsa.py` needs the sandbox to allow network access to `vpic.nhtsa.dot.gov` and
     `api.nhtsa.gov`;
   - case files live in the sandbox and won't persist between conversations. Download
     `case.md`/`case.json`, or let the skill keep the case log inline.

### Live reads (optional MCP server)

`mcp-server/` is a read-only MCP server for a USB/Wi-Fi ELM327 adapter, with a simulator. Its
`read_dtcs` output drops straight into a case. Setup and the safety model are in
[mcp-server/README.md](mcp-server/README.md). Try it without a car:

```bash
uv sync
uv run vfd-obd-mcp --sim sequoia_can_lean --once dtcs
claude mcp add vfd-obd -- uv run --directory "$PWD" vfd-obd-mcp --sim sequoia_can_lean
bash examples/demo_mcp.sh      # simulator tour: reads, Mode 6, read -> case, guard refusals
```

## Use

Paste a scan export (or attach the file) and describe the symptom:

> 2006 Silverado 2500HD LBZ, 212k miles. Loss of power under load, MIL on.
> ECM: P0087 current, P0191 history. TCM: U0100 history.

The skill opens a case, normalizes the codes, clusters them, pulls recalls/complaints and
your manual's DTC chart and TSBs, shows a ranked table with evidence tags, and gives one
next test with what each outcome means. Report the result and it re-ranks. Next session,
ask it to resume the case (`case_log.py list`).

### Scripts on their own

```bash
S=vehicle-fault-diagnosis/scripts
python3 $S/parse_scan.py autoscan.txt > scan.json             # format auto-detected
python3 $S/nhtsa.py vin 1GCHK23D06F100001                     # warnings flag ambiguous decodes
python3 $S/nhtsa.py recalls --vin 1GCHK23D06F100001 --component engine
python3 $S/nhtsa.py complaints --vin 1GCHK23D06F100001 --same-config --keyword stall
python3 $S/manual_lookup.py dtc P0087 --vehicle silverado --text
python3 $S/manual_lookup.py tsb "no communication" --vehicle silverado
python3 $S/case_log.py new --vehicle "2006 Silverado 2500HD" --complaint "..." --scan scan.json
python3 $S/case_log.py --help                                  # ranking JSON format
```

### Capturing with python-OBD

`parse_scan.py` reads either the plain `repr()` of a `GET_DTC` response or this JSON (which
also carries pending codes and freeze frame). python-OBD is GPL-2.0 and isn't a dependency
of this project; install it yourself if you use this snippet.

```python
import json, datetime, obd
c = obd.OBD()                     # ELM327 on the default port
q = lambda name: c.query(obd.commands[name]).value
status = q("STATUS")
ff_dtc = q("FREEZE_DTC")          # (code, description) that triggered the freeze frame
out = {
    "capture": "vfd python-obd capture",
    "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
    "protocol": c.protocol_name(),
    "mil": bool(status and status.MIL),
    "dtcs": q("GET_DTC") or [],
    "pending": q("GET_CURRENT_DTC") or [],
    "freeze_frame": {
        "DTC": list(ff_dtc) if ff_dtc else None,
        **{k: str(q(k)) for k in ["DTC_RPM", "DTC_COOLANT_TEMP", "DTC_ENGINE_LOAD",
                                  "DTC_SHORT_FUEL_TRIM_1", "DTC_LONG_FUEL_TRIM_1", "DTC_SPEED"]
           if obd.commands.has_name(k)},
    },
}
print(json.dumps(out, indent=2, default=list))
```

On GM Class 2 trucks (≤2007 GMT800) this reaches generic OBD-II over J1850 VPW only. See
`references/platform-gm-class2.md` for what needs a GM-capable tool.

## Worked example (fixtures, no car, no network)

```bash
./examples/demo.sh
```

It runs the whole loop on a synthetic 2006 Silverado case (output abridged):

```
== 1. Normalize the pasted Silverado codes
  ECM  P0087 ['active']
  ECM  P0191 ['history']
  TCM  U0100 ['history']
== 3. NHTSA (offline, recorded responses)
  2006 CHEVROLET Silverado 2500 (3/4 ton) engine=L61/LBZ
  WARNING: EngineModel 'L61/LBZ' lists several engines for this VIN pattern; DisplacementL=2.2 ...
  recalls: 10 (NHTSA model used: SILVERADO)
  NOTE: NHTSA files these under 'SILVERADO', which mixes every series ...
  complaints: 130 (sampled fixture), 6 with the same VIN config HK23D
== 4. Service manual lookup
  - Repair and Diagnosis > A L L Diagnostic Trouble Codes ( DTC ) > ... > P Code Charts > P0087
  - TSB 99-99-99-001B (current) ...          # synthetic manual; your real one is below
== 5. Rank (evidence-checked) and set the next test
== 6. Report a (simulated) result
== 7. Case file (case.md)
| # | Cause | Evidence for | Evidence against | Likelihood | Cost | Difficulty |
| 1 | Low-pressure fuel supply restriction or air intrusion ... | [M] P0087 ... current (scan 1)<br>[D] Supply path ... (Manual: ... Fuel System Diagnosis)<br>[D] TSB 08-06-04-029C covers LBZ P0087 ... | - | medium | $ | easy |
| 2 | FRP sensor or its 5 V reference / signal / low-reference circuit | [M] P0191 ... in history | [M] No 5 V reference codes stored | medium | $$ | moderate |
| 3 | High-pressure side ... | [D] ... | [D] TSB 08-06-04-029C warns against installing another injection pump ... | low | $$$$ | shop |
```

Point step 4 at your own manual with
`VFD_DEMO_MANUAL="/path/to/manual" ./examples/demo.sh`. On the 2006 Silverado export it
groups 17 copies of TSB **08-06-04-029C** into one hit and reads the full text from the
copy that has it (the top-level copy is title-only). It also lists 029, 029A and 029B as
superseded by 029C.

The Atlas fixture shows the clustering rule at work:

```bash
python3 vehicle-fault-diagnosis/scripts/parse_scan.py tests/fixtures/scans/atlas_vcds_autoscan.txt
```

Six faults in five modules share one timestamp (2026-12-01 07:02), with P0562 / U3003 supply
voltage codes and module 5F unreachable. Per `references/code-clustering.md` that's a
power/network event: battery, charging and grounds get tested before any module.

## Development

```bash
uv sync
uv run pytest          # skill + MCP server; offline: a guard fails any test that opens a socket
uv run ruff check . && uv run ruff format --check .
```

Fixture provenance is in `tests/fixtures/README.md`. Real exports (VIN masked to 11
characters) go in `tests/fixtures/scans/real/`. The OBDeleven parser stays provisional until
some are there.

## Status

- **Phase 1:** skill, references, four scripts, tests, demo.
- **Phase 2:** read-only MCP server `vfd-obd-mcp` in [`mcp-server/`](mcp-server/README.md),
  for ELM327 adapters via py-obdii. Tools: list_modules, read_dtcs, freeze_frame, read_pids,
  mode6. clear_dtcs exists only with `--allow-clear` plus the person's confirmation. Includes a
  byte-level simulator. Tested on the simulator only; not yet on a real adapter or vehicle.
- **Waiting on inputs:** real Atlas OBDeleven/VCDS exports (to finalize the OBDeleven
  parser), and Atlas/Sequoia service manuals (for their platform notes and `manual_lookup`).

## License

MIT. Service manuals, NHTSA data and vendor tool names belong to their owners. Nothing here
is affiliated with GM, VW, Toyota, Ross-Tech, Voltas IT (OBDeleven) or Operation CHARM/LEMON.
