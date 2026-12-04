"""FPDS (Federal Procurement Data System) puller for OTAs and SBIR/STTR awards.

USAspending omits Other Transaction Agreements; FPDS has them. The public ATOM
feed is queried by vendor UEI (name search only matches exact legal names) and
returns 10 actions per page with no server-side date or type filter, so all
pages are fetched and filtered here.

Known gap: OTAs awarded through a consortium list the consortium manager
(NSTXL, ATI, ...) as vendor, so the performing company never appears.
"""
import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date
from urllib.parse import quote

import requests

log = logging.getLogger("fpds")

FEED = "https://www.fpds.gov/ezsearch/FEEDS/ATOM?FEEDNAME=PUBLIC&q="
FPDS_LINE_PREFIX = "FPDS since"
KINDS = {"OtherTransactionAward": "ota", "OtherTransactionIDV": "ota_idv",
         "award": "contract", "IDV": "idv"}
PHASE = {"SR1": "I", "ST1": "I", "SR2": "II", "ST2": "II", "SR3": "III", "ST3": "III"}
_ATOM = "{http://www.w3.org/2005/Atom}"
_GENERIC_DESC = re.compile(r"^(CLOSEOUT|REPORTS?\b|ADMIN|MODIFICATION|DE-?OBLIGAT)", re.I)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _find(node, name):
    for el in node.iter():
        if _local(el.tag) == name:
            return el
    return None


def _text(node, name):
    el = _find(node, name)
    return (el.text or "").strip() if el is not None and el.text else ""


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def parse_feed(xml_text):
    """Return (records, next_page_url or None) for one ATOM page."""
    root = ET.fromstring(xml_text)
    records = []
    for entry in root.iter(f"{_ATOM}entry"):
        content = entry.find(f"{_ATOM}content")
        if content is None or not len(content):
            continue
        doc = content[0]
        kind = KINDS.get(_local(doc.tag))
        if not kind:
            continue
        agency_el = _find(doc, "contractingOfficeAgencyID")
        records.append({
            "kind": kind,
            "piid": _text(doc, "PIID"),
            "mod": _text(doc, "modNumber"),
            "signed": _text(doc, "signedDate")[:10],
            "obligated": _num(_text(doc, "obligatedAmount")),
            "ceiling": _num(_text(doc, "totalBaseAndAllOptionsValue")),
            "agreement": _text(doc, "typeOfAgreement"),
            "sbir": _text(doc, "research"),
            "agency": (agency_el.get("name", "") if agency_el is not None else "").strip(),
            "description": _text(doc, "descriptionOfContractRequirement"),
            "vendor": _text(doc, "vendorName"),
            "uei": _text(doc, "UEI"),
        })
    nxt = None
    for link in root.iter(f"{_ATOM}link"):
        if link.get("rel") == "next":
            nxt = link.get("href")
    return records, nxt


def fetch_uei(uei, max_pages=400, pause=0.2):
    """All FPDS actions for one vendor UEI. Returns (records, truncated)."""
    url = FEED + quote(f'VENDOR_UEI:"{uei}"')
    out, pages = [], 0
    while url and pages < max_pages:
        for attempt in range(3):
            try:
                r = requests.get(url, timeout=90)
                r.raise_for_status()
                break
            except requests.RequestException as exc:
                if attempt == 2:
                    raise
                log.warning("FPDS retry %s for %s: %s", attempt + 1, uei, exc)
                time.sleep(2 * (attempt + 1))
        recs, url = parse_feed(r.text)
        out.extend(recs)
        pages += 1
        time.sleep(pause)
    return out, bool(url)


def _money(v):
    if abs(v) >= 1e9:
        return f"${v / 1e9:.1f}B"
    if abs(v) >= 1e6:
        return f"${v / 1e6:.1f}M"
    if abs(v) >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:.0f}"


def _month(d):
    try:
        return date.fromisoformat(d).strftime("%b %Y")
    except ValueError:
        return d


def _nice(desc):
    words = []
    for w in desc.split():
        keep = len(w) <= 4 or any(c.isdigit() for c in w) or "-" in w or "/" in w
        words.append(w if keep else w.capitalize())
    return " ".join(words)[:70]


def _agency(name):
    name = re.sub(r"\s+", " ", name or "").strip()
    short = {"DEPT OF THE ARMY": "Army", "DEPT OF THE NAVY": "Navy", "DEPT OF THE AIR FORCE": "Air Force",
             "DEFENSE ADVANCED RESEARCH PROJECTS AGENCY (DARPA)": "DARPA",
             "U.S. SPECIAL OPERATIONS COMMAND (USSOCOM)": "SOCOM"}
    return short.get(name, name.title() if name else "")


def _group(records):
    """Collapse actions into awards keyed by PIID."""
    g = defaultdict(lambda: {"obligated_window": 0.0, "obligated_all": 0.0, "ceiling": 0.0,
                             "kind": "contract", "first": "9999", "last": "0000",
                             "desc": "", "agency": "", "agreement": "", "sbir": ""})
    for r in records:
        a = g[r["piid"]]
        a["obligated_all"] += r["obligated"]
        a["ceiling"] = max(a["ceiling"], r["ceiling"])
        if r["kind"].startswith("ota"):
            a["kind"] = "ota"
        a["first"] = min(a["first"], r["signed"] or "9999")
        a["last"] = max(a["last"], r["signed"] or "0000")
        if r["description"] and not _GENERIC_DESC.match(r["description"]) and not a["desc"]:
            a["desc"] = r["description"]
        a["agency"] = a["agency"] or r["agency"]
        a["agreement"] = a["agreement"] or r["agreement"]
        a["sbir"] = a["sbir"] or r["sbir"]
    return g


def summarize(records, since="2021-10-01", today=None):
    """One line for the tracker's Contracts field. Dollar totals cover actions
    signed on/after `since`; SBIR phase counts cover all years (history matters)."""
    d = date.fromisoformat(today or date.today().isoformat())
    stamp = f"{d.strftime('%b')} {d.day}"
    head = f"{FPDS_LINE_PREFIX} {_month(since)} (auto, {stamp}):"
    if not records:
        return f"{head} no FPDS awards found for this company's registered IDs."
    awards = _group(records)
    for r in records:
        if r["signed"] >= since:
            awards[r["piid"]]["obligated_window"] += r["obligated"]
    window = {k: a for k, a in awards.items() if a["last"] >= since}
    total = sum(a["obligated_window"] for a in window.values())
    parts = [f"{head} {_money(total)} obligated across {len(window)} award{'s' if len(window) != 1 else ''}."]

    otas = {k: a for k, a in window.items() if a["kind"] == "ota"}
    if otas:
        ota_total = sum(a["obligated_window"] for a in otas.values())
        top = max(otas.values(), key=lambda a: (a["obligated_window"], a["ceiling"]))
        bits = [b for b in (_nice(top["desc"]) if top["desc"] else "", _agency(top["agency"]),
                            _money(top["obligated_window"]), _month(top["last"]),
                            top["agreement"].lower()) if b]
        parts.append(f"OTAs: {_money(ota_total)} in {len(otas)} (largest: {', '.join(bits)}).")
    else:
        parts.append("OTAs: none under its own name.")

    phases = defaultdict(lambda: [0, 0.0])
    for a in awards.values():
        p = PHASE.get(a["sbir"])
        if p:
            phases[p][0] += 1
            phases[p][1] += a["obligated_all"]
    if phases:
        txt = ", ".join(f"Phase {p} ×{phases[p][0]}" + (f" ({_money(phases[p][1])})" if phases[p][1] >= 1e5 else "")
                        for p in ("I", "II", "III") if p in phases)
        parts.append(f"SBIR/STTR (all years): {txt}.")
    if "III" in phases:
        parts.append("Phase III = production-scale follow-on.")
    return " ".join(parts)


def merge_contracts_text(existing, fpds_line):
    """Replace a previous auto FPDS line, or append one."""
    lines = [l for l in (existing or "").split("\n") if not l.startswith(FPDS_LINE_PREFIX)]
    lines = [l for l in lines if l.strip()]
    return "\n".join(lines + [fpds_line])
