# GM full-size trucks, Class 2 era (example: 2006 Silverado 2500HD, 6.6L LBZ, Allison)

Verify each fact for the specific vehicle. "Manual" means the user's local *2006 Chevrolet
Silverado 2500 4WD V8-6.6L DSL Turbo* export (Operation CHARM; successor site
lemon-manuals.la). Paths are breadcrumbs under `Repair and Diagnosis`. Look them up with
`manual_lookup.py --vehicle silverado search ...` / `show ...`.

## Networks and scan-tool access

- **Class 2 is the diagnostic bus.** "The class 2 serial data line is always present." It is a
  single wire at "an average of 10.4 kbps", floating "at a nominal 7 volts" and pulled lower by
  transmitting modules. DLC pin 2 = Class 2; 4 = chassis ground; 5 = signal ground; 16 = B+;
  6/14 = high-speed GMLAN where fitted.
  (Manual: Powertrain Management > Computers and Control Systems > Data Link Connector >
  Description and Operation.)
- **ECM↔TCM CAN on the 6.6L doesn't reach the DLC.** "The controller area network (CAN) serial
  data line does not communicate with the scan tool via the data link connector (DLC)."
  ECM and TCM are on it; their data reaches the scan tool through Class 2. (Same page.)
  So every scan-tool conversation with this truck, including generic OBD-II, goes over
  J1850 VPW.
- **Class 2 is a star**, bussed through splice packs SP205 (behind the I/P near the headlamp
  switch connector) and SP207 (in the I/P harness). The PCM has a second Class 2 circuit to
  the BCM, so one open PCM leg doesn't interrupt communication. (Same page.)
- **State-of-health U-codes.** Each module sends an SOH message every 2 s with ignition in RUN.
  When it stops, the others set a U-code for that module (example given: SDM silent → several
  modules set U1088). "A loss of serial data DTC does not normally represent a failure of the
  module that set it." (Same page.)

## Tools

| Tool | What it reaches | Source |
|---|---|---|
| Generic ELM327 (protocol 2 = "SAE J1850 VPW (10.4 kbaud)") | Generic OBD-II services from emissions modules | ELM327 datasheet ELM327DSJ, "Selecting Protocols" |
| ELM327 with `AT SH xx yy zz` | Lets you set the three J1850 header bytes (priority, target, source) to address a module physically. Whether a given GM enhanced request works is **unverified** here. | ELM327DSJ, "SH xx yy zz" |
| `vfd-obd` MCP server (this repo) over an ELM327 with protocol 2 | Generic OBD-II from the ECM: P-codes, freeze frame, PIDs, raw Mode 6. Refuses `AT SH`, so no enhanced requests. | `mcp-server/README.md` |
| Tech 2 / GM-capable tool | Enhanced DTCs in every Class 2 module, GM PIDs, balance rates, output controls | The manual's procedures are written for Tech 2 (e.g. *Fuel Injector Balance Test With Tech 2*) |

Practical upshot: an ELM327/python-OBD setup can read generic P-codes, freeze frame and
PIDs from the ECM. For TCM/BCM/EBCM/SDM codes, failure records and balance rates, assume a
GM-capable tool is needed until shown otherwise.

## DTC behavior (powertrain)

From *Diagnostic Trouble Code (DTC) Type Definitions > Powertrain Controls* (A L L DTC
section):

- **Type A**: MIL on the first failed run; operating conditions stored in Freeze
  Frame/Failure Records.
- **Type B**: MIL on the second consecutive failed ignition cycle. The first failure stores
  only Failure Records.
- Misfire and fuel-trim type B rules compare load (within 20 %), rpm (within 375 rpm) and
  coolant range against the earlier failure.
- **Failure Records** (GM-specific) hold conditions for failures that haven't yet set the
  MIL. Ask for them along with freeze frame.
- Clearing (e.g. DTC P0652 chart): MIL off after 3 consecutive passing ignition cycles;
  current DTC clears when the diagnostic passes; history DTC clears after 40 warm-up cycles.

## Engine systems (LBZ)

- **5 V references**: bussed in three groups inside the ECM, so one shorted sensor can take
  down others in its group (DTC P0652/P0653 chart). Get the group membership from the wiring
  diagram.
- **Fuel system layout**: in-tank pre-filter screen → fuel filter/heater/water separator
  housing with hand primer → engine-driven pump (supply pump + high-pressure pump) → left rail
  → balance pipe → right rail; FRP sensor mid right rail; return system cools and lubricates
  injectors/pump. (Manual: Powertrain Management > Computers and Control Systems > Testing
  and Inspection > Component Tests and General Diagnostics > Fuel System Diagnosis.)
- **DTC P0087/P0088** (FRP too low/high): FRP sensor is three-wire (5 V reference, signal, low
  reference) in the right rail. (Manual: A L L DTC > P Code Charts > P0087.)
- **TSB 08-06-04-029C** (July 20, 2009): "LBZ, LLY, LMM MIL/SES Light On, DTC P0087 - Fuel
  Rail Pressure (FRP) Too Low, Lack of Performance, No Power, Engine Runs Rough, No Start
  (Diagnose Fuel System Components)". Models: 2006-2007 Silverado/Sierra (and Classic),
  Express/Savana, Kodiak/TopKick C4500/C5500 with 6.6L Duramax RPO LBZ, LLY, LMM. It warns not
  to fit another injection pump if one was already replaced for these symptoms. It
  supersedes 08-06-04-029, -029A and -029B. The top-level copy in this export is title-only;
  the full text is split into subpages under Powertrain Management, and
  `manual_lookup.py tsb p0087 --text` finds it.
- **VGT vane control (P003A, P2563)**: P003A = vane position not learned. The learn sweeps
  0-100% once per key cycle at 600-750 rpm, ECT 73-96 °C, and fails if not valid within 45 s.
  P2563 = actual vs desired vane position >15% for >5 s. It runs only if P0045/P2564/P2565
  are not set, and the chart sends you to the DTC list first when P003A is set. The P003A
  chart tests the solenoid (3-7 Ω) and its circuits, then "inspect the turbocharger for
  debris, damage, or sticking vanes", then replace the turbo. P2563 diagnostic aids include a
  skewed MAP sensor and "a restricted oil supply feed to the turbocharger" (see TSB
  03-06-93-001D below). (Manual: A L L DTC > P Code Charts > P003A, P2563.)
  - [P] Rust between the unison ring and the turbo cartridge sticks the vanes. Cold, thick oil
    can push through the sticking point; hot oil can't. The position sensor is a common
    misdiagnosis. Commanded sweep hot should be about 1 s end to end. Fix: clean the
    cartridge (temporary) or replace with a pinned/scraper cartridge. (Schultz Diesel blog,
    "How to fix DTC P003A in Duramax trucks", 2022-09-21; a turbo seller. It doesn't name
    engine years or mention P2563.)
- **TSB 03-06-93-001D** (Oct 9, 2008): turbo lack of oil on LB7/LLY/LBZ/LMM. The #4 cam bearing
  feeds the turbo oil supply hose; a spun bearing starves the turbo; the plastic supply line
  can kink, hidden under its braid. (Manual: Engine, Cooling and Exhaust > Technical Service
  Bulletins > Engine - Turbocharger Lubrication Issues.)
- **Oil pressure**: minimum 98 kPa (14 psi) hot idle, 294 kPa (42 psi) at 1800 rpm (Manual:
  same TSB page). The dash gauge reads the ECM's oil pressure sensor, so it can't
  rule out a sensor fault. Use a mechanical gauge for that.
- **Block heater (RPO K05)**: 110 V AC, detachable cord. No documented electrical link to the
  12 V glow plug system (Manual: Cooling System Description and Operation).
- **Recall/campaign 06522** (Mar 24, 2006): GPCM reprogramming on certain 2006 LLY/LBZ within
  VIN breakpoints. It's an emissions campaign, not in NHTSA's data; a dealer checks the VIN.
  Its title doesn't mention U0106, so a code search won't find it.
- **Balance rates / cylinder power balance**: see `test-playbook.md`.

## Known documented issues to check early

- **TSB 03-08-50-014A** (Jan 20, 2006): no communication with any modules, multiple U-DTCs, IPC
  warning lamps, crank/no start, memory seat/RKE/radio/HVAC symptoms. Causes: chafed
  seat harness under the driver seat (RPO AN3), and on listed vehicles a PCM harness chafing
  on the precharge pump bracket or battery tray. Applies to 2003-2006 Silverado/Sierra and
  related trucks with AN3 and/or JL4. (Manual: Technical Service Bulletins > All Technical
  Service Bulletins > Electrical - No Module Communication/DTCs/Warning Lamps.)
- **Recalls**: `nhtsa.py recalls --vin VIN`. NHTSA files all 2006 Silverados under
  `SILVERADO` (10 campaigns at time of writing), so check each campaign applies to this
  series/engine.

## VIN decode caveat

vPIC decodes 8th-digit `D` on 2006 Silverado 2500 VINs as `EngineModel: "L61/LBZ"` with
`DisplacementL: 2.2`, mixing a 2.2 L gasoline engine with the 6.6 L LBZ. Confirm the engine
from the RPO label (glovebox) or the owner. (Observed in the recorded fixture
`tests/fixtures/nhtsa/vpic_DecodeVinValues_1GCHK23D06F100001.json`.)

## Patterns

No pattern claims are bundled. Collect them per case (forums for the exact engine code,
NHTSA complaints with `--same-config`), label them `pattern` with a source, and weight them
by independent confirmed fixes.
