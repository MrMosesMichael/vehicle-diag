#!/usr/bin/env bash
# End-to-end demo on recorded/synthetic fixtures. No network; everything is written to a temp dir.
# Set VFD_DEMO_MANUAL to your own manual folder to run step 4 against it.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
S="$here/vehicle-fault-diagnosis/scripts"
FX="$here/tests/fixtures"
FMT="$here/examples/fmt.py"
work="$(mktemp -d)"
export VFD_CACHE_DIR="$work/cache" VFD_CASES_DIR="$work/cases"
MAN="${VFD_DEMO_MANUAL:-$FX/manual/Example Truck Manual}"
VIN=1GCHK23D06F100001   # synthetic
step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
nhtsa() { python3 "$S/nhtsa.py" --offline --cache-dir "$FX/nhtsa" "$@"; }

step "1. Normalize the pasted Silverado codes"
python3 "$S/parse_scan.py" "$FX/scans/silverado_plain.txt" > "$work/scan.json"
python3 "$FMT" scan < "$work/scan.json"

step "2. Open a case"
id=$(python3 "$S/case_log.py" new --vehicle "2006 Silverado 2500HD 6.6 LBZ" \
      --odometer "212000 mi" --complaint "Loss of power under load, MIL on" \
      --scan "$work/scan.json" | python3 "$FMT" id)
echo "  case: $id"

step "3. NHTSA (offline, recorded responses)"
nhtsa vin "$VIN" | python3 "$FMT" vin
nhtsa recalls --vin "$VIN" | python3 "$FMT" recalls
nhtsa complaints --vin "$VIN" --same-config | python3 "$FMT" complaints

step "4. Service manual lookup: $(basename "$MAN")"
python3 "$S/manual_lookup.py" dtc P0087 --manual "$MAN" --limit 4 | python3 "$FMT" hits
python3 "$S/manual_lookup.py" tsb P0087 --manual "$MAN" | python3 "$FMT" hits

step "5. Rank (evidence-checked) and set the next test"
python3 "$S/case_log.py" rank "$id" "$here/examples/silverado_ranking.json" | python3 "$FMT" event
python3 "$S/case_log.py" next "$id" \
  --test "Fuel supply check per manual Fuel System Diagnosis (restriction/air)" \
  --why "cheapest test that splits supply side from FRP circuit and HP side" \
  --if "restriction or air found => supply cause up; repair and verify" \
  --if "supply OK => rule out supply; next: desired vs actual FRP and 5 V reference" \
  | python3 "$FMT" event

step "6. Report a (simulated) result"
python3 "$S/case_log.py" add-test "$id" \
  --test "Fuel supply check per manual Fuel System Diagnosis (restriction/air)" \
  --conditions "engine running, per manual" \
  --result "SIMULATED FOR DEMO: air bubbles in clear line at filter outlet" \
  --supports "Low-pressure fuel supply restriction or air intrusion" | python3 "$FMT" event

step "7. Case file (case.md)"
python3 "$S/case_log.py" show "$id" | python3 "$FMT" md
echo "(case files in $work/cases/$id)"
