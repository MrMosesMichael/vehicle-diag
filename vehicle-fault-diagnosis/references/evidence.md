# Evidence and sources

Every statement the skill makes about a cause carries one of three labels. The case log
(`scripts/case_log.py`) refuses ranking entries that break these rules.

| Class | What counts | Needs `source`? | Example |
|---|---|---|---|
| **measured** | Scan data from *this* vehicle, freeze frame, live data, the user's own test results | Optional (name the scan/test) | "Term. 30 voltage 10.8 V in P0562 freeze frame (scan 1)" |
| **documented** | OEM service information, TSBs, recalls, standards, datasheets | **Yes** | "TSB 03-08-50-014A: chafed harness under driver seat → multiple U-codes" |
| **pattern** | NHTSA complaints, forums, known-failure write-ups, "common on this engine" | **Yes** | "6 of 130 sampled NHTSA complaints share this VIN's VDS (nhtsa.py --same-config)" |

Rules:

- A **pattern** never confirms a cause; it only sets the starting order. Weight it by how
  many *independent* reports name a *confirmed* fix. One forum thread is one report.
- A **documented** fact applies only to the vehicles it lists. Check the model, year, engine
  and RPO/option codes in the bulletin before using it.
- The same bulletin is often filed in several places, and some copies are title-only stubs.
  `manual_lookup.py tsb` groups the copies and reads content from whichever one has it
  (`content_cite`). `title_only: true` means *no* copy had content: that's evidence the
  bulletin exists, not of what it says. Superseded bulletins come back with
  `superseded_by`. Cite the current one.
- Generic code definitions are documented only for generic (P0xxx/U0xxx) codes. For
  manufacturer-specific codes, find the manufacturer's meaning for this platform.
- If you can't source a spec (pinout, wire color, voltage limit, torque), say where to get it
  instead of giving a number. "Typical" values must be labelled typical and sourced too.

## Where sources come from

| Need | Tool | Evidence class |
|---|---|---|
| VIN decode | `nhtsa.py vin VIN` | documented (NHTSA vPIC). Read `warnings` first: vPIC can list several engines for one VIN pattern. |
| Recalls | `nhtsa.py recalls --vin VIN [--component X]` | documented |
| Complaints | `nhtsa.py complaints --vin VIN --same-config --keyword ... --component ...` | pattern |
| Service manual, DTC charts, TSBs | `manual_lookup.py --vehicle KEY dtc CODE --text` / `tsb WORDS` / `search WORDS` | documented |
| Scan exports | `parse_scan.py FILE` | measured |

### NHTSA notes

- The API serves model names its own way. `nhtsa.py` decodes the VIN, asks NHTSA for its
  model list, and tries variants. `query.models_tried` shows what it tried.
- NHTSA often files every series under the base model (all 2006 Silverados as `SILVERADO`).
  Use `--same-config` (matches VIN positions 4-8 against each complaint's partial VIN) or
  `--product-model "SILVERADO 2500"` to narrow down, and say which filter you used.
- Complaint counts tell you what owners noticed, not what failed. Report them as
  "N of M complaints mention X".
- Responses are cached for 7 days (`--refresh` to refetch, `--offline` for cache only).

### Service manual notes

- Manuals are user-supplied local copies (Operation CHARM / LEMON HTML exports) and are
  copyrighted. Quote briefly, cite the breadcrumb, never paste whole procedures into shared
  output, and never commit them.
- Configure once in `~/.config/vehicle-fault-diagnosis/manuals.json`:
  `{"silverado": "/path/to/2006 Chevrolet Silverado 2500 4WD V8-6.6L DSL Turbo"}`.
- The consolidated "A L L Diagnostic Trouble Codes" section can cover every engine sold in
  that body style. Check that the chart describes this vehicle's system (for example,
  diesel high-pressure fuel vs gasoline) before citing it.

## Citation format

Use the shortest form that lets someone find the page:

- `Manual (2006 Silverado 2500HD 6.6L): Repair and Diagnosis > ... > P0652`
- `TSB 03-08-50-014A (Jan 20, 2006)`
- `NHTSA recall 06V289000`
- `NHTSA complaints, 2006 SILVERADO, --same-config HK23D: 6/130 (sampled)`
- `ELM327 datasheet ELM327DSJ, "Selecting Protocols"`
