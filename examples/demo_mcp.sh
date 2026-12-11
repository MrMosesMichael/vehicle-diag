#!/usr/bin/env bash
# Phase 2 demo: live-read tools on the simulator, a read straight into a case, and the guard.
# No car, no network. Run from the repo root: bash examples/demo_mcp.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export VFD_CASES_DIR="$(mktemp -d)"
S=vehicle-fault-diagnosis/scripts
run() { uv run -q vfd-obd-mcp "$@"; }

echo "== 1. Connection (simulated 2006 Silverado, J1850 VPW)"
run --sim silverado_j1850_p0087 --once info | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["protocol"]); [print(" -", n) for n in d["notes"]]'

echo; echo "== 2. read_dtcs on each simulated vehicle"
for s in sequoia_can_lean silverado_j1850_p0087 atlas_can_low_voltage; do
  run --sim "$s" --once dtcs > "$VFD_CASES_DIR/$s.json"
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sys.argv[2]+":", ", ".join(f["code"]+" "+"/".join(f["status"]) for f in d["faults"]))' "$VFD_CASES_DIR/$s.json" "$s"
done

echo; echo "== 3. Mode 6 (Sequoia, CAN): failed tests"
run --sim sequoia_can_lean --once mode6 | python3 -c 'import json,sys; print(json.load(sys.stdin)["failed"])'

echo; echo "== 4. Live read into a skill case"
python3 $S/case_log.py new --vehicle "2008 Sequoia (simulated)" --complaint "MIL on" >/dev/null
ID=$(ls "$VFD_CASES_DIR" | grep -v json | head -1)
python3 $S/case_log.py add-scan "$ID" "$VFD_CASES_DIR/sequoia_can_lean.json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["event"])'

echo; echo "== 5. The guard: a write attempt never reaches the adapter"
uv run -q python - <<'PY'
from vfd_mcp.obdlink import ObdLink
from vfd_mcp.policy import ReadOnlyViolation
from vfd_mcp.sim import SimulatedElm327, load_scenario
link = ObdLink(SimulatedElm327(load_scenario("atlas_can_low_voltage"))); link.open()
for svc in (0x04, 0x2E, 0x27):
    try:
        link.request(svc, "F190" if svc == 0x2E else ("01" if svc == 0x27 else ""))
    except ReadOnlyViolation as e:
        print(f"  ${svc:02X}: refused ({e})")
PY
echo; echo "Data above is SIMULATED. Cases dir: $VFD_CASES_DIR"
