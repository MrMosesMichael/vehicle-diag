"""Pretty-printers for demo.sh. Reads script JSON on stdin."""

import json
import sys

mode = sys.argv[1]
d = json.load(sys.stdin)
if mode == "scan":
    for f in d["faults"]:
        print(f"  {f['module']:4} {f['code']} {f['status']}")
    print("  warnings:", d["warnings"])
elif mode == "id":
    print(d["id"])
elif mode == "vin":
    v = d["vehicle"]
    print(f"  {v['ModelYear']} {v['Make']} {v['Model']} {v['Series']} engine={v['EngineModel']}")
    for w in d["warnings"]:
        print("  WARNING:", w)
elif mode == "recalls":
    print(f"  recalls: {d['count']} (NHTSA model used: {d['query']['nhtsa_model_used']})")
    for r in d["recalls"]:
        print("   ", r["campaign"], r["component"])
    for w in d["warnings"]:
        print("  NOTE:", w[:110])
elif mode == "complaints":
    print(
        f"  complaints: {d['total_complaints']} (sampled fixture), {d['matched']} with the same "
        f"VIN config {d['filters']['same_config_vds']}"
    )
    print("  by product model:", d["by_product_model"])
elif mode == "hits":
    for h in d["hits"]:
        if "status" in h:  # bulletin
            sup = f" -> superseded by {h['superseded_by']}" if h.get("superseded_by") else ""
            print(
                f"  - TSB {h['bulletin']} ({h['status']}{sup}) {h['date']}: {h['title']}"
                f"  [{h['copies']} copies, title_only={h['title_only']}]"
            )
        else:
            print("  -", h["cite"]["breadcrumb"])
    for t in d.get("tsbs", []):
        print(f"  - related TSB {t['bulletin']} ({t['status']}): {t['title']}")
elif mode == "event":
    print("  ", d["event"])
elif mode == "md":
    print(d["markdown"])
