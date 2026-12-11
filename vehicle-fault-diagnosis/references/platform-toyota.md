# Toyota (example: 2008 Sequoia)

Sources are thin here until a Sequoia service manual is added (LEMON). Treat anything not
cited below as unknown.

## Scanning

- Generic OBD-II via ELM327/python-OBD reads emissions-related codes, freeze frame, PIDs and
  Mode 6 from the engine ECU. Record the protocol the adapter reports
  (`connection.protocol_name()` in python-OBD) instead of assuming it. That is measured
  evidence; a model-year assumption isn't.
- Body, chassis and other non-emissions modules, enhanced PIDs and active tests need
  Techstream or a compatible tool.
- python-OBD Mode 6 decoding expects CAN-format records (`obd/decoders.py: monitor`). If the
  adapter reports a CAN protocol, decoded Mode 6 values are usable. Still use the
  manufacturer's TID table for units and meaning.

## Engine identification

- Decode the VIN (`nhtsa.py vin VIN`) and read `EngineModel`/`DisplacementL`, then confirm
  against the engine label or the owner, because vPIC can be ambiguous (see the GM VIN caveat
  in `platform-gm-class2.md`). Engine-specific procedures depend on getting this right.

## Recalls and complaints

- `nhtsa.py recalls --make toyota --model sequoia --year 2008` lists 9 campaigns at time of
  writing. Check each applies to the VIN.
- Complaints: `nhtsa.py complaints --vin VIN --same-config ...`.

## To fill in (needs sources)

- Toyota DTC status conventions (current/pending/history) as Techstream shows them.
- Common Toyota diagnostic procedures (e.g. utility/data list items) from the repair manual.
