# Code clustering

Cluster all codes from all modules *before* chasing any single code. The rules below are
diagnostic heuristics (they decide what to *test first*, never what is broken). Where a
platform source backs a rule, it is cited.

## Order of operations

1. **Power, ground and network first** when any of these is true:
   - codes are spread across several modules;
   - there are U-codes (lost communication) in more than one module;
   - there are low-voltage codes (P0562, "supply voltage too low", U3003 and similar) or
     freeze-frame battery voltage is low;
   - a module didn't answer during the scan (`modules[].status == "unreachable"`).

   Why: a module that loses power or ground stops talking, and *other* modules log the loss.
   GM puts it plainly for the 2006 GMT800 trucks: each Class 2 module sends a state-of-health
   message every 2 s, modules that stop hearing it set a U-code for the silent module, and
   "a loss of serial data DTC does not normally represent a failure of the module that set
   it." (Manual (2006 Silverado 2500HD 6.6L): Powertrain Management > Computers and Control
   Systems > Data Link Connector > Description and Operation.)

   First tests: battery state of charge and load test, charging voltage, voltage drop on main
   grounds and feeds (see `test-playbook.md`), then the network.

2. **Shared supply/reference circuits.** Several sensor codes that share a 5 V reference or a
   low reference (signal ground) point at the shared circuit, not at each sensor.
   - Source (GM LBZ ECM): "These 5-volt reference circuits are independent of each other
     outside the ECM, but are bussed together in three reference groups inside the ECM.
     Therefore, a circuit condition on one sensor 5-volt reference circuit may affect multiple
     components." (Manual: DTC P0652/P0653 chart.) Which sensors are in which group comes
     from the wiring diagram for the exact vehicle. Look it up; don't guess.
   - A 5 V reference code (e.g. P0641/P0651/P0652/P0697 family) plus several sensor codes:
     unplug sensors on that reference one at a time while watching reference voltage.

3. **Upstream before downstream.** One fault can cause codes downstream of it. Chase the cause
   first:
   - airflow/sensor fault → fuel trim or lean/rich codes;
   - fuel supply/pressure fault → misfire, power or rail pressure codes;
   - module power/ground fault → that module's codes plus other modules' U-codes for it;
   - charging fault → low-voltage codes everywhere → U-codes.

4. **One mechanism, several codes.** Look at the gestalt: codes that watch the *same* control
   loop (command → driver circuit → actuator → mechanism → position/feedback sensor) are
   usually one fault seen by several monitors. Read each code's *Conditions for Running* and
   *Conditions for Setting* side by side and ask what single fault would trip all of them.
   - Learn/range codes plus a commanded-vs-actual code for the same actuator (e.g. LBZ VGT:
     P003A position not learned + P2563 position sensor performance) mean the actuator is not
     following the command. Suspect the actuator and the mechanism it moves (sticking vanes,
     seized linkage, carbon/rust) before the feedback sensor.
   - Circuit codes are the discriminator. If that loop's circuit-low/high/open codes are
     *absent* (often they're preconditions: the performance monitor only runs when they
     aren't set), wiring and sensor-circuit faults move down. A mechanical or actuator
     cause moves up.
   - Fold in conditions: season, temperature and recent work. Cold-sensitive mechanical
     binding (sticking, thick oil, ice) shows up as the weather turns.
   - Still one test at a time: the cluster sets the order. The test that separates actuator
     from mechanism (commanded sweep, actuator resistance per the manual) confirms it.
   - Codes in the same report that *don't* share the loop (a U-code, an unrelated sensor)
     are separate threads. Rank them separately unless something documented links them.

5. **Then individual codes**, current/active before history, confirmed before pending, ordered
   by odometer/timestamp when the tool gives them (the earliest code in a burst is usually
   closest to the cause).

## Using status and time

- `parse_scan.py` normalizes status to: `active`, `pending`, `confirmed`, `permanent`,
  `intermittent`, `history`, `tested_since_clear`, `not_tested_since_clear`, `mil_on`.
- **UDS status byte** (VAG, newer vehicles): bit 0 test failed now, bit 2 pending, bit 3
  confirmed, bit 7 warning lamp requested (ISO 14229-1; same field order as
  `udsoncan.Dtc.Status`, https://udsoncan.readthedocs.io/en/latest/udsoncan/helper_classes.html).
  Confirmed but not currently failing means intermittent or already fixed.
- **GM** current vs history: per the GM type definitions, "A current DTC, Last Test Failed,
  clears when the diagnostic runs and passes", and "A history DTC clears after 40 consecutive
  warm-up cycles" if no emission-related failures occur (Manual: DTC P0652 chart, *Conditions
  for Clearing the MIL/DTC*).
- Codes from several modules with the **same timestamp/odometer** (VCDS/OBDeleven freeze
  frame `Mileage`/`Date`/`Time`) are one event. Treat that as a power/network event unless
  something shows otherwise.
- **Fault frequency/occurrence counters** separate a one-off (jump start, battery swap) from
  a recurring fault.

## Recognizing common cluster shapes

| Shape | First suspicion | First test |
|---|---|---|
| Many modules, U-codes + low-voltage codes, same timestamp | Battery/charging/main ground event | Battery test, charging voltage, voltage drop on grounds |
| U-codes all naming *one* module | That module's power, ground or bus connection | Power/ground at that module; is it awake on the bus? |
| U-codes in many modules naming *different* modules | Bus wiring/splice, a module pulling the bus down | Bus voltage/resistance per platform procedure; isolate splice packs |
| Several sensor codes, one reference group | Shared 5 V reference or low reference | Reference voltage with sensors unplugged one at a time |
| Lean/rich on both banks | Something common to both banks (air metering, fuel pressure, big vacuum leak) | Fuel trims at idle vs 2,500 rpm; smoke test |
| Lean/rich on one bank | Bank-specific (intake leak that side, injector, exhaust leak before O2) | Smoke test; compare banks |
| Misfire + rail/fuel pressure code (diesel) | Fuel supply or pressure control | Supply-side checks per manual before injectors |
| Learn/range + commanded-vs-actual codes for one actuator, no circuit codes | Actuator or the mechanism it moves (sticking, binding) | Commanded sweep with a bidirectional tool; actuator resistance per the manual |

## Anti-patterns

- Replacing the module that *reported* a U-code.
- Treating a code that has never been confirmed (`pending`, "Not Confirmed") as proven.
- Clearing codes before freeze frame and the full module scan are saved.
- Chasing five codes as five problems when they share one timestamp.
- Replacing the position sensor when a commanded-vs-actual code points at the mechanism it
  watches.
