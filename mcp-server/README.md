# vfd-obd-mcp

A read-only MCP server for generic OBD-II (SAE J1979) through an ELM327-compatible adapter, with
a byte-level simulator so everything can be tried without a car. It is the live-data companion
to the `vehicle-fault-diagnosis` skill: `read_dtcs` returns the skill's `vfd.scan/1` schema, so a
live read can go straight into a case (`case_log.py add-scan`).

MIT licensed. Depends on [py-obdii](https://github.com/PaulMarisOUMary/OBDII) (MIT) for the
adapter conversation and [the MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
(MIT).

## What it does and doesn't do

| Tool | Service | Notes |
|---|---|---|
| `connection_info` | AT I, AT DPN, AT RV, $09 02 | Adapter, protocol, VIN if reported, voltage at DLC pin 16 |
| `list_modules` | $01 00/20/40…, $01 01 | ECUs that answer generic OBD-II, MIL, DTC count, readiness monitors |
| `read_dtcs` | $03, $07, $0A | Stored, pending and permanent codes, merged per ECU, in `vfd.scan/1` |
| `freeze_frame` | $02 (frame 0) | Trigger DTC plus the PIDs the ECU stored with it |
| `list_supported_pids` | $01 bitmaps | Names usable with `read_pids` |
| `read_pids` | $01 | Up to 16 PIDs per call. Raw bytes are always included alongside any decoded value |
| `mode6` | $06 | CAN: 9-byte test records with pass/FAIL. Older protocols: raw bytes and a note |
| `clear_dtcs` | $04 | **Only exists with `--allow-clear`**, and needs the person's confirmation (below) |

Never, in any mode: writes, coding, adaptations, flashing, security access, actuator tests
($08), UDS/KWP services, or custom headers. That is enforced where bytes leave the process, not
just by which tools exist. `policy.GuardedTransport` wraps the adapter transport and refuses
everything except:

- the read services $01, $02, $03, $05, $06, $07, $09, $0A;
- an allowlist of ELM327 configuration commands. `AT SH`, `AT CRA`, `AT CV`, `AT PP`, `AT MA`
  and the rest are refused;
- $04, only within a one-shot arming that only the confirmed clear workflow uses.

**Scope: generic OBD-II only.** That means the emissions ECUs, through generic services. Body
and chassis modules (ABS, SRS, BCM…), manufacturer DTCs and enhanced data need an OEM-capable
tool: OBDeleven/VCDS on VW, Techstream on Toyota, Tech 2 or equivalent on GM. Export those
scans and feed them to the skill's `parse_scan.py`.

## Install

```bash
cd vehicle-diag
uv sync                                   # installs the workspace, including this package
uv run vfd-obd-mcp --sim sequoia_can_lean --once dtcs   # try it without a car
```

### Claude Code

```bash
# simulator
claude mcp add vfd-obd -- uv run --directory /ABS/PATH/vehicle-diag vfd-obd-mcp --sim atlas_can_low_voltage
# USB adapter (macOS device name example)
claude mcp add vfd-obd -- uv run --directory /ABS/PATH/vehicle-diag vfd-obd-mcp --port /dev/tty.usbserial-XXXX
# Wi-Fi adapter
claude mcp add vfd-obd -- uv run --directory /ABS/PATH/vehicle-diag vfd-obd-mcp --tcp 192.168.0.10:35000
```

### Claude Desktop

In `claude_desktop_config.json` (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "vfd-obd": {
      "command": "uv",
      "args": ["run", "--directory", "/ABS/PATH/vehicle-diag", "vfd-obd-mcp",
               "--port", "/dev/tty.usbserial-XXXX"]
    }
  }
}
```

If Desktop can't find `uv`, give its full path (`which uv`).

### Options

```
--sim SCENARIO | --port DEV | --tcp HOST:PORT    where to read from (one is required)
--baud 38400           serial speed (adapter-dependent)
--protocol N           ELM327 protocol; 0 = auto (default), 2 = J1850 VPW, 6 = CAN 11/500
--allow-clear          register clear_dtcs
--snapshot-dir DIR     pre-clear snapshots (default ~/vehicle-cases/snapshots)
--once info|modules|dtcs|freeze|mode6   one read to stdout, no MCP (adapter check)
-v                     adapter traffic on stderr
```

The adapter connection opens on the first tool call. If it fails (ignition off, adapter not
seated), the tool returns the error and the next call retries.

## Clearing codes

`clear_dtcs` is there for after a repair: to clear codes and then confirm they don't come
back. It's off unless you start the server with `--allow-clear`. When it's on, each call does
the following:

1. **Preflight.** Engine speed and vehicle speed must both read 0. If either can't be read, it
   refuses.
2. **Confirmation by the person.**
   - If the client supports MCP elicitation, a form lists the codes and what clearing does
     (MIL off, freeze frames erased, readiness monitors reset, permanent DTCs not cleared). You
     have to type `CLEAR <n> CODES` exactly.
   - If the client doesn't support elicitation, the tool returns a single-use token (5 minutes)
     tied to the exact set of codes. The model must show you the codes and ask you to type the
     phrase. The tool description tells it never to type the phrase for you.
3. **Snapshot.** DTCs, freeze frame and monitor status go to a JSON file before anything is
   sent.
4. One $04 request, then a re-read so you can see the result.

Trust note: an MCP server can't prove a human answered. Some clients let the agent answer
elicitation forms, and the token path depends on the model relaying your words honestly. If
that's not good enough for a vehicle, leave `--allow-clear` off and clear with your scan tool.

## Simulator

`--sim NAME` runs the same code as real hardware. The simulated adapter speaks ELM327 bytes:
CAN responses are split into ISO 15765-2 frames, and J1850 frames get a real CRC-8 that
py-obdii verifies. Clearing actually clears the scenario's codes. All three scenarios are
**synthetic**: values are invented for testing and are not specifications.

| Scenario | Protocol | Story |
|---|---|---|
| `sequoia_can_lean` | CAN 11/500 | Idling: P0171+P0174 confirmed, P0300 pending, LTFT about +23% both banks, one Mode 6 FAIL. Engine is running, so clear is refused |
| `silverado_j1850_p0087` | J1850 VPW | Diesel (compression readiness set): P0087 stored with freeze frame; Mode 6 raw only |
| `atlas_can_low_voltage` | CAN 11/500 | Key on, engine off: P0562 and U0101, 11.9 V. Clear works |

Your own scenario: copy one, edit the `responses` (request hex → per-ECU reply), and pass the
path: `--sim ./my.json`.

## GM Class 2 (2006 Silverado/LBZ) and hardware

From the GM service manual (Data Link Connector, Description and Operation) and the ELM327
datasheet. Details and citations are in
`vehicle-fault-diagnosis/references/platform-gm-class2.md`.

- The truck's diagnostic bus is Class 2, which is SAE J1850 VPW on DLC pin 2. The ECM↔TCM CAN
  on the 6.6L **doesn't reach the DLC**, so every scan-tool conversation goes over J1850 VPW.
  The adapter must support ELM327 protocol 2 ("SAE J1850 VPW (10.4 kbaud)"). Check the
  adapter's documentation: J1850 needs its own interface hardware, so CAN-only adapters can't
  talk to this truck at all.
- With such an adapter, this server reads **generic OBD-II** from the emissions ECUs: P-codes,
  freeze frame, PIDs and raw Mode 6.
- For codes in the TCM/BCM/EBCM/SDM etc., GM Failure Records, injector balance rates and
  output controls, plan on a **GM-capable tool** (Tech 2 or a tool that supports GM enhanced
  diagnostics). The manual's procedures are written for Tech 2. The server deliberately
  refuses `AT SH` (physical addressing), so it won't try GM enhanced requests.
- Non-CAN Mode 6 has a different, manufacturer-defined layout. `mode6` returns raw bytes. Decode
  them with the manual's *Mode $06 Data Vehicles With Class 2 Diagnostic Data Link* (Powertrain
  Management > Computers and Control Systems > Testing and Inspection > Mode 6 Data).

The 2018 Atlas and 2008 Sequoia are ISO 15765-4 CAN for generic OBD-II, so any ELM327 that
supports protocols 6-9 works for this server. Module-level scans still need OBDeleven/VCDS
or Techstream.

## py-obdii notes (0.10.5b0, pinned)

py-obdii handles the serial/TCP link, the ELM327 init sequence, protocol detection, line
splitting, CAN headers and the J1850 CRC check. This package does its own message assembly
and decoding because of these gaps in that version:

- The `Mode` enum calls $06 `PENDING_DTC` and $07 `CONTROL_MODULE`. Per SAE J1979, $06 is
  on-board monitoring results and $07 is pending DTCs. This package always uses numeric
  services.
- `DTC.parse` assumes the CAN count byte, which misreads non-CAN $03 replies.
- The J1850 multi-frame merge sorts by a sequence byte that $03 replies don't have.
- The response service byte is stripped before callers see it, so a negative response
  (`7F …`) can't be told apart from data.
- No $06/$07/$0A command sets. Mode $02 commands lack the frame-number byte.
- About 70 of its Mode 01 PIDs have no decoder. `read_pids` returns raw bytes for those.
- `Connection` installs an INFO log handler on the root logger unless `log_handler=None` is
  passed. This package passes it.

Reported upstream on 2026-12-10: [#18](https://github.com/PaulMarisOUMary/OBDII/issues/18) (non-CAN DTC parse), [#19](https://github.com/PaulMarisOUMary/OBDII/issues/19) (J1850 multi-frame merge), [#20](https://github.com/PaulMarisOUMary/OBDII/issues/20) (Mode enum), [#21](https://github.com/PaulMarisOUMary/OBDII/issues/21) (negative responses), [#22](https://github.com/PaulMarisOUMary/OBDII/issues/22) (Mode 02 frame byte). Re-check the workarounds here if py-obdii fixes them and the pin is bumped.

## Tests

```bash
uv run pytest mcp-server/tests     # simulator only; a guard fails any test that opens a socket
```

The tests cover the policy (every refused service and AT command, one-shot $04 arming),
decoding on CAN and J1850, all three scenarios, and the MCP round trip in-process. The clear
workflow is covered for: accept, wrong phrase, decline, engine running, RPM unreadable, the
token fallback, and token reuse.

Not yet tested against a real vehicle or adapter.
