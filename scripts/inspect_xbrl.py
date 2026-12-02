"""Print every revenue fact in one filing's XBRL instance with its full context.

Used to check whether an odd segment value comes from the filer's tagging or
from our parser. Runs in GitHub Actions (diagnostics.yml) because SEC needs
the SEC_USER_AGENT secret.

    python scripts/inspect_xbrl.py 2488 0000002488-24-000163
"""
from __future__ import annotations

import io
import sys

from lxml import etree

from gmm.core import Http
from gmm.sources.edgar_segments import FILE, INDEX, REVENUE_CONCEPTS, XBRLDI, XBRLI, pick_instance


def main(cik: str, accn: str) -> None:
    http = Http()
    folder = accn.replace("-", "")
    idx = http.get(INDEX.format(cik=int(cik), accn=folder)).json()
    name = pick_instance(idx)
    print(f"instance: {name}")
    print("files:", [i["name"] for i in idx["directory"]["item"]])
    raw = http.get(FILE.format(cik=int(cik), accn=folder, name=name)).content
    root = etree.parse(io.BytesIO(raw), etree.XMLParser(huge_tree=True, recover=True)).getroot()
    ctx = {}
    for c in root.iter(f"{{{XBRLI}}}context"):
        p = c.find(f"{{{XBRLI}}}period")
        dims = [f"{m.get('dimension')}={(m.text or '').strip()}" for m in c.iter(f"{{{XBRLDI}}}explicitMember")]
        ctx[c.get("id")] = (p.findtext(f"{{{XBRLI}}}startDate"), p.findtext(f"{{{XBRLI}}}endDate"), dims)
    for el in root.iter():
        if not isinstance(el.tag, str) or "}" not in el.tag:
            continue
        local = el.tag.split("}", 1)[1]
        if local in REVENUE_CONCEPTS and el.get("contextRef") in ctx:
            s, e, dims = ctx[el.get("contextRef")]
            if dims:
                print(f"{local} {s}..{e} {el.text} ctx={el.get('contextRef')} {' | '.join(dims)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
