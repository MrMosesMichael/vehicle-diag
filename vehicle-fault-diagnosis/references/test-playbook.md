# Test-selection playbook

Pick the test that best **separates the top causes** per unit of time, money and risk. For
each candidate, ask: *what result would move which cause up or down?* If no plausible result
changes the ranking, skip it.

Limits, specs and pin numbers come from the service manual for this vehicle
(`manual_lookup.py`). This file deliberately has none.

## Rough order (cheapest discriminating first)

1. Visual, connector and harness inspection at the suspect circuit, including TSB-named
   chafe points.
2. Live data (PIDs) for the suspect circuit or system, compared with a related PID.
3. Wiggle test while watching live data or a meter.
4. Voltage drop on power and ground paths, under load.
5. Resistance and continuity (circuit unloaded and disconnected).
6. Fuel trims (gasoline) / balance rates (diesel), and Mode 6 results.
7. Smoke test (intake/EVAP).
8. Bidirectional/actuator tests with a capable scan tool.
9. Swapping components between cylinders/banks/sides.
10. What a shop does next: scope, enhanced tool, pinpoint test.

## Tests

### Voltage drop
- **Separates:** a bad feed/ground/connection vs a bad component or module.
- **How:** meter across the path being tested (battery post → component terminal, or
  component ground → battery negative) **with the circuit operating**. An unloaded circuit
  shows no drop even if it is bad.
- **Read:** compare against the manual's allowed drop for that circuit. A high drop: work
  along the path halving it until the bad section is found.
- **Source for procedure:** Manual (2006 Silverado 2500HD 6.6L): ... Diagnostic Aids >
  General Electrical Diagnostic Procedures > Measuring Voltage Drop. Ask for the vehicle's
  manual.
- **Safety:** keep leads clear of fans/belts when testing with the engine running.

### Wiggle test
- **Separates:** intermittent connection/harness fault vs steady component fault.
- **How:** watch the PID or meter reading while flexing the harness and connectors section by
  section. The GM manual covers this as *Testing for Intermittent Conditions and Poor
  Connections* and *Inducing Intermittent Fault Conditions*.
- **Read:** a dropout or spike that you can reproduce at one spot locates the fault. Nothing
  happening doesn't clear the harness: heat, moisture and vibration may be needed.

### Live-data plausibility
- Compare redundant or related signals: desired vs actual (rail pressure, boost, idle),
  sensor vs sensor (IAT vs ECT on a cold soak), commanded vs measured.
- A sensor stuck at a rail value (about 0 V or about 5 V on a 5 V sensor) suggests a circuit
  fault. A plausible but wrong value suggests the sensor or the actual condition.

### Fuel trims (gasoline, closed loop)
- STFT/LTFT positive = ECM adding fuel (sees lean); negative = removing fuel (SAE J1979 PID
  definitions).
- Compare **idle vs ~2,500 rpm**, and **bank 1 vs bank 2**:
  - lean at idle that improves with rpm → unmetered air (vacuum leak);
  - lean everywhere → fuel delivery or air metering (MAF) under-reading;
  - one bank only → bank-specific cause.
- Doesn't apply to diesels without closed-loop O2 fueling. Use balance rates there.

### Balance rates / cylinder power balance (diesel)
- GM LBZ: the *Fuel Injector Balance Test With Tech 2* uses balance rates (ECM per-cylinder
  fuel corrections from crank speed variation, used only at idle) and a cylinder power balance
  (ECM turns injectors off one at a time). Run when misfire, knock, excess smoke or rough
  running is present with no electrical DTCs. Balance rates differ in Neutral vs Drive.
  (Manual: Powertrain Management > Computers and Control Systems > Testing and Inspection >
  Component Tests and General Diagnostics > Fuel Injector Balance Test With Tech 2.)
- Needs a GM-capable tool. A generic ELM327 app won't show these PIDs.

### Mode 6 (on-board monitor test results)
- Shows each monitor's test value and limits, including tests that are passing but close to
  the limit. Good for misfire counts per cylinder, catalyst and O2 tests.
- **Format depends on the bus.** The GM manual has separate tables for *Mode $06 Data Vehicles
  With CAN System* and *Mode $06 Data Vehicles With Class 2 Diagnostic Data Link*. python-OBD
  decodes Mode 6 as 9-byte CAN-style records (`obd/decoders.py: monitor`), so on a J1850 truck
  expect raw bytes that need the manufacturer's table. Don't trust a decoded value until it
  matches the table.
- Use the manual's Test ID table for the vehicle; generic apps often mislabel manufacturer
  TIDs.

### Smoke test
- **Separates:** intake/vacuum/EVAP/boost leaks vs metering/fuel causes.
- Low-pressure smoke into the intake or EVAP service port, engine off. Boost-side leaks on
  turbo engines need the system sealed and the manual's maximum test pressure.
- **Safety:** use a purpose-built smoke machine (inert or low-pressure). Don't improvise
  around fuel vapor.

### Actuator / bidirectional tests
- Command the output (relay, injector cut-out, solenoid, fan, EGR, throttle) and watch the
  response. Separates driver/wiring vs the actuator itself.
- Read-only toolchains (python-OBD, the Phase 2 MCP server) **can't** do this. It needs
  OBDeleven/VCDS/Techstream/Tech2-class tools.
- Run with the vehicle secured; some tests move parts (throttle, fans, transfer case).

### Resistance / continuity
- Circuit de-energized and disconnected at both ends. Compare with the manual and the other
  side or another cylinder. Treat it as secondary to voltage drop for power/ground faults,
  because a single strand can pass an ohmmeter test and fail under load.

### Swap test
- Swapping a like part between cylinders/sides moves the fault if the part is bad. Only for
  parts that are cheap, safe and quick to swap. Record the swap in the case log.

## Writing the next test (template)

```
NEXT TEST: <name> at <location>, <conditions: KOEO / idle warm / loaded road test>
Tool: <meter / scan tool + PIDs / smoke machine>
Measure/watch: <exactly what>
If <result A>: <cause X> up, because ...
If <result B>: rule out <cause X>, next look at <cause Y>.
Spec/limit: <from manual page ..., or "look up in ...">
Safety: <if any>
```
