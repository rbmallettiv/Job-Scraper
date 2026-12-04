"""Turn fpds_refresh.py output into ArtifactData batch writes for the
Target Companies tracker (updates only each doc's `contracts` field).

Usage:
  python fpds_tracker_writes.py RESULTS_JSON TRACKER_DIR VERSIONS_JSON OUT_DIR

  RESULTS_JSON  output of fpds_refresh.py
  TRACKER_DIR   folder of <doc_id>.json files from an ArtifactData list with out_dir
  VERSIONS_JSON {"doc_id": version, ...} copied from that list result
  OUT_DIR       where per-doc payloads and batch_N.json files are written

Prints which companies' FPDS lines changed since the last run.
"""
import json
import os
import sys

from fpds import FPDS_LINE_PREFIX, merge_contracts_text


def main(results_path, tracker_dir, versions_path, out_dir):
    results = json.load(open(results_path, encoding="utf-8"))
    versions = json.load(open(versions_path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    writes, changed, skipped = [], [], []
    for doc, r in results.items():
        path = os.path.join(tracker_dir, f"{doc}.json")
        if not os.path.exists(path) or doc not in versions:
            skipped.append(doc)
            continue
        cur = json.load(open(path, encoding="utf-8"))
        old = cur.get("contracts", "")
        old_line = next((l for l in old.split("\n") if l.startswith(FPDS_LINE_PREFIX)), "")
        new = merge_contracts_text(old, r["line"])
        # Ignore the date stamp when deciding whether the numbers moved
        strip = lambda l: l.split("):", 1)[-1].strip()
        if strip(old_line) != strip(r["line"]):
            changed.append((r["name"], strip(old_line)[:120], strip(r["line"])[:160]))
        payload = os.path.abspath(os.path.join(out_dir, f"{doc}.json")).replace("\\", "/")
        json.dump({"contracts": new}, open(payload, "w", encoding="utf-8"), ensure_ascii=False)
        writes.append({"op": "update", "collection": "data/users/me", "doc_id": doc,
                       "file_path": payload, "if_version": versions[doc]})
    for i in range(0, len(writes), 50):
        json.dump(writes[i:i + 50], open(os.path.join(out_dir, f"batch_{i // 50 + 1}.json"), "w"))
    print(f"{len(writes)} writes in {(len(writes) + 49) // 50} batch file(s); skipped (not in tracker): {skipped}")
    print(f"{len(changed)} companies with changed FPDS numbers:")
    for name, old, new in changed:
        print(f"  {name}\n    was: {old or '(none)'}\n    now: {new}")


if __name__ == "__main__":
    main(*sys.argv[1:5])
