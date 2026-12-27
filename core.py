"""EcuFlash definition generator core.

Generates a definition XML for an unknown Evo X ROM by porting table
addresses from a known reference ROM+XML pair.

Method:
  1. Read ECU ID from the ROM (0x50020 pattern).
  2. Build a piecewise offset map between reference and target ROM using
     24-byte anchor matching.
  3. For every table/axis address in the reference XML, predict the target
     address from the offset map, then verify/refine by searching the
     neighbourhood for the best byte-sequence match.
  4. Emit XML + a per-table confidence report. Low-confidence tables are
     flagged, never silently trusted.
"""
from __future__ import annotations

import csv
import io
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

ANCHOR_LEN = 24
ANCHOR_STEP = 0x40
ANCHOR_WINDOW = 0x4000
SEARCH_WINDOW = 0x2000
MATCH_LEN = 64


def read_ecu_id(rom: bytes) -> str | None:
    """Evo X ROM ID: bytes at 0x50020.. repeat first 4 digits (BCD),
    last 4 digits at 0x5002a..0x5002b (00 xx)."""
    if len(rom) < 0x5002E:
        return None
    b = rom[0x5002A:0x5002E]  # BCD, e.g. 52 36 00 22
    if any((x >> 4) > 9 or (x & 0xF) > 9 for x in b):
        return None
    return "".join(f"{x:02x}" for x in b)


@dataclass
class OffsetMap:
    points: list[tuple[int, int]] = field(default_factory=list)  # (ref_pos, offset)

    def offset_at(self, pos: int) -> int:
        if not self.points:
            return 0
        # nearest anchor point (points sorted by pos)
        import bisect
        idx = bisect.bisect_left([p for p, _ in self.points], pos)
        cands = []
        if idx < len(self.points):
            cands.append(self.points[idx])
        if idx > 0:
            cands.append(self.points[idx - 1])
        return min(cands, key=lambda c: abs(c[0] - pos))[1]


def build_offset_map(ref: bytes, tgt: bytes) -> OffsetMap:
    raw: list[tuple[int, int]] = []
    for pos in range(0, min(len(ref), len(tgt)) - ANCHOR_LEN, ANCHOR_STEP):
        anchor = ref[pos:pos + ANCHOR_LEN]
        if len(set(anchor)) < 5:
            continue
        start = max(0, pos - ANCHOR_WINDOW)
        end = pos + ANCHOR_WINDOW
        i = tgt.find(anchor, start)
        best = None
        while 0 <= i <= end:
            if best is None or abs(i - pos) < abs(best - pos):
                best = i
            i = tgt.find(anchor, i + 1)
        if best is not None:
            raw.append((pos, best - pos))
    # median-filter: drop points whose offset disagrees with neighbours
    pts: list[tuple[int, int]] = []
    for i, (pos, off) in enumerate(raw):
        neigh = [o for _, o in raw[max(0, i - 4):i + 5]]
        med = sorted(neigh)[len(neigh) // 2]
        if abs(off - med) <= 0x40:
            pts.append((pos, off))
    return OffsetMap(pts)


def match_ratio(ref: bytes, ref_pos: int, tgt: bytes, tgt_pos: int, length: int = MATCH_LEN) -> float:
    a = ref[ref_pos:ref_pos + length]
    b = tgt[tgt_pos:tgt_pos + length]
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    return sum(1 for x, y in zip(a[:n], b[:n]) if x == y) / n


def exact_run(ref: bytes, ref_pos: int, tgt: bytes, tgt_pos: int, cap: int = 256) -> int:
    n = 0
    while n < cap and ref_pos + n < len(ref) and tgt_pos + n < len(tgt) \
            and ref[ref_pos + n] == tgt[tgt_pos + n]:
        n += 1
    return n


@dataclass
class TableResult:
    name: str
    ref_addr: int
    new_addr: int
    predicted_addr: int
    match: float
    run: int
    confidence: str  # high / medium / low
    note: str = ""


def locate_table(ref: bytes, tgt: bytes, addr: int, omap: OffsetMap) -> tuple[int, float, int]:
    predicted = addr + omap.offset_at(addr)
    best_pos, best_score = predicted, -1.0
    # also try the common offsets of nearby anchors (guards against a
    # single spurious anchor, e.g. repeated map data)
    from collections import Counter as _Counter
    near = _Counter(off for pos, off in omap.points if abs(pos - addr) <= 0x2000)
    extra_cands = {addr + off for off, _ in near.most_common(5)}
    # candidate positions: exact anchor hits near prediction + prediction itself
    anchor = ref[addr:addr + 16]
    cands = {predicted} | extra_cands
    if len(set(anchor)) >= 4:
        start = max(0, predicted - SEARCH_WINDOW)
        i = tgt.find(anchor, start)
        while 0 <= i <= predicted + SEARCH_WINDOW:
            cands.add(i)
            i = tgt.find(anchor, i + 1)
    pred_ratio = match_ratio(ref, addr, tgt, predicted) if 0 <= predicted < len(tgt) else 0.0
    for c in cands:
        if c < 0 or c >= len(tgt):
            continue
        score = match_ratio(ref, addr, tgt, c)
        # only move away from the offset-map prediction on a clear win
        if c != predicted and score < pred_ratio + 0.15:
            continue
        score -= abs(c - predicted) / (SEARCH_WINDOW * 100)
        if score > best_score:
            best_pos, best_score = c, score
    ratio = match_ratio(ref, addr, tgt, best_pos)
    run = exact_run(ref, addr, tgt, best_pos)
    return best_pos, ratio, run


def confidence_of(ratio: float, run: int) -> str:
    if run >= 32 or ratio >= 0.95:
        return "high"
    if run >= 12 or ratio >= 0.75:
        return "medium"
    return "low"


@dataclass
class ReferencePair:
    ecu_id: str
    rom_path: str
    xml_path: str


def scan_reference_dir(path: str) -> list[ReferencePair]:
    """Reference layout: <path>/rom/*.hex|bin and <path>/xml/*.xml
    (flat layout with both in <path> also works)."""
    rom_dir = os.path.join(path, "rom") if os.path.isdir(os.path.join(path, "rom")) else path
    xml_dir = os.path.join(path, "xml") if os.path.isdir(os.path.join(path, "xml")) else path
    xmls = {}
    for f in os.listdir(xml_dir):
        if f.lower().endswith(".xml") and f[:8].isdigit():
            xmls[f[:8]] = os.path.join(xml_dir, f)
    pairs = []
    for f in os.listdir(rom_dir):
        if f[:8].isdigit() and f.lower().endswith((".hex", ".bin")) and f[:8] in xmls:
            pairs.append(ReferencePair(f[:8], os.path.join(rom_dir, f), xmls[f[:8]]))
    return sorted(pairs, key=lambda p: p.ecu_id)


def similarity(a: bytes, b: bytes) -> float:
    n = min(len(a), len(b))
    step = 16
    same = sum(1 for i in range(0, n, step) if a[i] == b[i])
    return same / (n // step)


def choose_reference(target: bytes, pairs: list[ReferencePair]) -> tuple[ReferencePair, float]:
    best, best_sim = None, -1.0
    for p in pairs:
        with open(p.rom_path, "rb") as fh:
            sim = similarity(target, fh.read())
        if sim > best_sim:
            best, best_sim = p, sim
    return best, best_sim


def generate(target_rom: bytes, ref: ReferencePair,
             target_id: str | None = None,
             meta: dict | None = None, progress=None) -> tuple[str, list[TableResult], OffsetMap]:
    """Return (xml_text, results, offset_map)."""
    with open(ref.rom_path, "rb") as fh:
        ref_rom = fh.read()
    with open(ref.xml_path, "r", encoding="utf-8", errors="replace") as fh:
        xml_text = fh.read()

    target_id = target_id or read_ecu_id(target_rom) or "00000000"
    omap = build_offset_map(ref_rom, target_rom)

    total_tables = [0]
    done_tables = [0]
    tree = ET.fromstring(xml_text)
    # resolve include-only definitions (e.g. 54070007 includes 54070006)
    seen = set()
    while tree.find(".//table[@address]") is None:
        inc = tree.findtext("include")
        if not inc or inc in seen or inc == "evo10base":
            break
        seen.add(inc)
        xml_dir = os.path.dirname(ref.xml_path)
        cand = [f for f in os.listdir(xml_dir)
                if f.startswith(inc) and f.lower().endswith(".xml")]
        if not cand:
            break
        with open(os.path.join(xml_dir, cand[0]), encoding="utf-8", errors="replace") as fh:
            inc_tree = ET.fromstring(fh.read())
        # keep original romid, take tables/includes from included file
        romid = tree.find("romid")
        tree = inc_tree
        if romid is not None:
            old = tree.find("romid")
            if old is not None:
                tree.remove(old)
            tree.insert(0, romid)
    results: list[TableResult] = []
    addr_cache: dict[int, tuple[int, float, int]] = {}

    def process(elem: ET.Element, parent_name: str = ""):
        for child in elem:
            if child.tag == "table" and "address" in child.attrib:
                name = child.attrib.get("name", "?")
                full = f"{parent_name} > {name}" if parent_name else name
                try:
                    addr = int(child.attrib["address"], 16)
                except ValueError:
                    process(child, full)
                    continue
                if addr not in addr_cache:
                    addr_cache[addr] = locate_table(ref_rom, target_rom, addr, omap)
                new_addr, ratio, run = addr_cache[addr]
                predicted = addr + omap.offset_at(addr)
                child.attrib["address"] = format(new_addr, "x")
                done_tables[0] += 1
                if progress and total_tables[0]:
                    progress(done_tables[0] / total_tables[0])
                results.append(TableResult(
                    name=full, ref_addr=addr, new_addr=new_addr,
                    predicted_addr=predicted, match=ratio, run=run,
                    confidence=confidence_of(ratio, run)))
                process(child, full)
            else:
                process(child, parent_name)

    total_tables[0] = sum(1 for _ in tree.iter("table"))
    process(tree)

    # romid rewrite
    romid = tree.find("romid")
    if romid is not None:
        for tag, val in [("xmlid", target_id), ("internalidhex", target_id)]:
            el = romid.find(tag)
            if el is not None:
                el.text = val
        if meta:
            for tag, val in meta.items():
                el = romid.find(tag)
                if el is not None and val:
                    el.text = val
    notes = tree.find("notes")
    note_text = (f"\nGenerated by ecu-def-generator from reference {ref.ecu_id}. "
                 f"Table addresses were ported automatically; "
                 f"low-confidence tables must be verified before use. "
                 f"No in-car verification has been done.\n")
    if notes is not None:
        notes.text = (notes.text or "") + note_text
    else:
        n = ET.SubElement(tree, "notes")
        n.text = note_text

    ET.indent(tree, space="\t")
    out = ET.tostring(tree, encoding="unicode", xml_declaration=False)
    return out, results, omap


def report_csv(results: list[TableResult]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["table", "ref_address", "new_address", "predicted_address",
                "match_ratio", "exact_run", "confidence"])
    for r in results:
        w.writerow([r.name, format(r.ref_addr, "x"), format(r.new_addr, "x"),
                    format(r.predicted_addr, "x"), f"{r.match:.3f}", r.run, r.confidence])
    return buf.getvalue()


def summary(results: list[TableResult]) -> Counter:
    return Counter(r.confidence for r in results)


def rank_references(target: bytes, pairs: list[ReferencePair]) -> list[tuple[ReferencePair, float]]:
    scored = []
    for p in pairs:
        with open(p.rom_path, "rb") as fh:
            scored.append((p, similarity(target, fh.read())))
    return sorted(scored, key=lambda x: -x[1])


_CONF_W = {"high": 1.0, "medium": 0.7, "low": 0.3}


def generate_multi(target_rom: bytes, pairs: list[ReferencePair], top_n: int = 3,
                   target_id: str | None = None, meta: dict | None = None, progress=None):
    """Generate using the nearest reference as base, with address voting
    across the top_n nearest references."""
    ranked = rank_references(target_rom, pairs)
    base_ref, base_sim = ranked[0]
    n_refs = min(top_n, len(ranked))
    def _prog(i):
        return (lambda f: progress((i + f) / n_refs)) if progress else None
    xml_text, results, omap = generate(target_rom, base_ref, target_id, meta, progress=_prog(0))
    if top_n <= 1 or len(ranked) == 1:
        return xml_text, results, omap, ranked

    votes: dict[str, Counter] = {}
    for r in results:
        votes[r.name] = Counter({r.new_addr: base_sim ** 6 * _CONF_W[r.confidence] * max(r.match, 0.1)})
    for i, (ref, sim) in enumerate(ranked[1:top_n], start=1):
        _, res2, _ = generate(target_rom, ref, target_id, meta, progress=_prog(i))
        for r in res2:
            if r.name in votes:
                votes[r.name][r.new_addr] += sim ** 6 * _CONF_W[r.confidence] * max(r.match, 0.1)

    tree = ET.fromstring(xml_text)
    # resolve include-only definitions (e.g. 54070007 includes 54070006)
    seen = set()
    while tree.find(".//table[@address]") is None:
        inc = tree.findtext("include")
        if not inc or inc in seen or inc == "evo10base":
            break
        seen.add(inc)
        xml_dir = os.path.dirname(ref.xml_path)
        cand = [f for f in os.listdir(xml_dir)
                if f.startswith(inc) and f.lower().endswith(".xml")]
        if not cand:
            break
        with open(os.path.join(xml_dir, cand[0]), encoding="utf-8", errors="replace") as fh:
            inc_tree = ET.fromstring(fh.read())
        # keep original romid, take tables/includes from included file
        romid = tree.find("romid")
        tree = inc_tree
        if romid is not None:
            old = tree.find("romid")
            if old is not None:
                tree.remove(old)
            tree.insert(0, romid)
    by_name = {r.name: r for r in results}

    def apply(elem: ET.Element, parent: str = ""):
        for child in elem:
            if child.tag == "table" and "address" in child.attrib:
                name = child.attrib.get("name", "?")
                full = f"{parent} > {name}" if parent else name
                if full in votes:
                    best_addr, best_w = votes[full].most_common(1)[0]
                    total_w = sum(votes[full].values())
                    r = by_name[full]
                    if best_addr != r.new_addr and r.confidence != "high":
                        r.note = f"voting changed {format(r.new_addr,'x')}->{format(best_addr,'x')}"
                        r.new_addr = best_addr
                        child.attrib["address"] = format(best_addr, "x")
                    share = best_w / total_w if total_w else 0
                    if share >= 0.8 and r.confidence == "medium":
                        r.confidence = "high"
                    elif share < 0.5 and r.confidence == "high":
                        r.confidence = "medium"
                apply(child, full)
            else:
                apply(child, parent)

    apply(tree)
    ET.indent(tree, space="\t")
    return ET.tostring(tree, encoding="unicode"), results, omap, ranked
