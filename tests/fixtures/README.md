# Test fixtures

| Path | Origin |
|---|---|
| `nhtsa/*.json` | **Recorded** live NHTSA responses (2026-12-10), stored in the same cache format `nhtsa.py` writes. `complaints_*SILVERADO*2006` is trimmed to every 6th complaint. The VIN `1GCHK23D06F100001` is **synthetic** (valid check digit, made up serial); its decode is NHTSA's real answer for that pattern. |
| `scans/atlas_vcds_autoscan.txt` | **Synthetic**, written in VCDS Auto-Scan layout. Replace/extend with real exports. |
| `scans/atlas_obdeleven.txt` | **Synthetic**, a guess at OBDeleven's text export. The parser is provisional until real exports land here. |
| `scans/silverado_plain.txt` | **Synthetic** pasted list (Tech2-style module headings). |
| `scans/sequoia_python_obd.json` | **Synthetic**, in the capture format documented in the README. |
| `scans/sequoia_python_obd_repr.txt` | **Synthetic** `repr()` of a python-OBD `GET_DTC` response. |
| `scans/real/silverado_carscanner_2026-12-10.txt` | **Real** Car Scanner ELM OBD2 (iOS 2.2.61) DTC report from the 2006 Silverado 2500HD LBZ via a Veepeak VP01 (ELM327-type), 2026-12-10. VIN serial masked. |
| `manual/` | **Synthetic** miniature of the CHARM manual layout. No service-manual text. |

Real exports: drop them in `scans/real/` with the VIN masked (keep the first 11 characters) and
add an expectation to `tests/test_parse_scan.py`.
