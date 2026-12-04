"""Pull FPDS awards (incl. OTAs and SBIR phases) for every company in
fpds_ueis.json and write one Contracts-field line per tracker doc.

Usage:  python fpds_refresh.py [out.json]
Output: {doc_id: {"name": ..., "line": "FPDS since ... (auto, ...): ...", "truncated": bool}}
"""
import concurrent.futures as cf
import json
import logging
import os
import sys

from fpds import fetch_uei, summarize

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("fpds_refresh")
HERE = os.path.dirname(os.path.abspath(__file__))


def refresh_company(doc, entry):
    records, truncated = [], False
    for uei in entry["ueis"]:
        try:
            recs, trunc = fetch_uei(uei)
        except Exception as exc:  # one bad UEI shouldn't sink the company
            log.error("%s UEI %s failed: %s", entry["name"], uei, exc)
            continue
        records += recs
        truncated |= trunc
    line = summarize(records)
    if truncated:
        line += " (Partial: FPDS page cap reached; very large contractor.)"
    log.info("%s: %d actions", entry["name"], len(records))
    return doc, {"name": entry["name"], "line": line, "actions": len(records), "truncated": truncated}


def main(out_path):
    with open(os.path.join(HERE, "fpds_ueis.json"), encoding="utf-8") as f:
        companies = json.load(f)
    todo = {d: e for d, e in companies.items() if e["ueis"]}
    out = {d: {"name": e["name"], "line": summarize([]), "actions": 0, "truncated": False}
           for d, e in companies.items() if not e["ueis"]}
    with cf.ThreadPoolExecutor(4) as ex:
        for doc, res in ex.map(lambda kv: refresh_company(*kv), todo.items()):
            out[doc] = res
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    log.info("wrote %d companies to %s", len(out), out_path)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "fpds_results.json"))
