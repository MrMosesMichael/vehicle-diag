# VW/Audi MQB (example: 2018 VW Atlas)

Sources are thin here until an Atlas service manual is added (LEMON) and real OBDeleven/VCDS
exports are in `tests/fixtures/scans/real/`. Treat anything not cited below as unknown.

## Scanning

- Get a **full module scan**, not an engine-only read. VCDS Auto-Scan "scans each controller in
  the vehicle to retrieve controller information -- Part Numbers, Component number, Soft.
  Coding, WSC, and Fault codes"; results save as plain text in `VCDS\Logs` or can be copied.
  (https://www.ross-tech.com/vcds/tour/autoscan.php)
- VCDS adds freeze frame "for Fault Codes on control modules using the KWP-2000 protocols.
  Note: Not all control modules support this freeze-frame data." (Same page.) In UDS
  Auto-Scans, freeze frame shows inline under each fault, as in the example below (observed
  in exports; check against your own).
- OBDeleven: ask for the full-scan export/share text. `parse_scan.py` handles it
  **provisionally** until real exports are in the fixtures.

## Reading a VAG fault entry

A VCDS UDS entry looks like:

```
0B9A - System Voltage                       <- VAG code + component
          P0562 00 [008] - Too Low          <- SAE code, failure-type byte, [status], failure text
          Intermittent - Confirmed - Tested Since Memory Clear
             Freeze Frame:
                    Fault Status: 00001000  <- UDS status byte, MSB first
                    Fault Frequency: 4
                    Reset counter: 112
                    Mileage: 96512 km
                    Date: 2026.12.01   Time: 07:02:11
```

- UDS status bits per ISO 14229-1 (order as in `udsoncan.Dtc.Status`,
  https://udsoncan.readthedocs.io/en/latest/udsoncan/helper_classes.html): bit0 test failed,
  bit1 failed this operation cycle, bit2 pending, bit3 confirmed, bit4 not completed since
  clear, bit5 failed since clear, bit6 not completed this cycle, bit7 warning indicator
  requested. `parse_scan.py` decodes this into `uds_status`.
- When the tool's text ("Intermittent") and the status byte disagree, keep the text and
  note the disagreement (the parser does this).
- Same `Mileage`/`Date`/`Time` across several modules = one event. See
  `code-clustering.md`.
- `Fault Frequency` counts occurrences, so a high count is a recurring fault, not a one-off.
  How `Reset counter` behaves isn't sourced here; don't infer timing from it.

## Clustering on MQB

- Many modules with supply-voltage/U-codes at one timestamp: check battery state, charging,
  and recent battery work/jump starts first (`code-clustering.md` rule 1).
- A module that can't be reached in the scan: check its power/ground/bus first, before the
  module.
- Manufacturer meanings: use the VAG fault text the tool prints, not a generic SAE
  definition for manufacturer-range codes.

## Tool capability

- OBDeleven and VCDS can do coding, adaptations and output tests. **This skill never asks
  for coding, adaptations or flashing.** Output tests and basic settings only when a
  manual procedure calls for them, with the user's explicit agreement.

## To fill in (needs sources)

- Gateway/network topology for CA1 (needs Atlas service manual).
- Battery management/energy management behavior (needs manual/SSP).
- Atlas TSBs: `nhtsa.py recalls --make volkswagen --model atlas --year 2018` lists 17
  campaigns at time of writing. TSB content needs the manual or NHTSA manufacturer
  communications.
