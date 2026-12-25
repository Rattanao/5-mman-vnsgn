"""MMAN VN: cut + Change status in one step.

    python mman_vn.py <first B/L to keep> [folder] [--to <last B/L to keep>] [-o name] [--pod THLCH|THBKK|THUCT] [--shed-yes X] [--shed-no Y] [--shed X]

Keeps the PSKV header line plus the lines from the first B/L through the last B/L
(with its sub-B/Ls and container lines; no --to = through the last line), drops
everything else, then applies Change status (change_status.py, next to
this file) with the list file in <folder>/input.
Result: <folder>/output/MMAN_<POD>.txt (MMAN_LCH / MMAN_BKK / MMAN_UCT; no --pod = MMAN_LCH). The source files are never modified.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from change_status import add_shed_args, change_status, default_sheds, resolve_sheds  # noqa: E402

RESULTS = {"mman_lch.txt", "mman_vn.txt", "mman_edi.txt"}


def find_one(folder: Path, patterns, what) -> Path:
    hits = sorted({h for p in patterns for h in folder.glob(p) if h.name.lower() not in RESULTS})
    if len(hits) != 1:
        sys.exit(f"ERROR: need exactly 1 {what} in {folder}, found {len(hits)}: {[h.name for h in hits]}")
    return hits[0]


def cut(raw: bytes, first_bl: str, last_bl: str = ""):
    """PSKV line + the lines from B/L `first_bl` through B/L `last_bl` (with its sub-B/Ls …A, …B
    and their container lines). Blank first = from the first B/L, blank last = to the end.
    Bytes are kept as-is (CRLF safe). Returns (data, lines removed, total lines)."""
    lines = raw.splitlines(keepends=True)
    if not lines or not lines[0].startswith(b"PSKV"):
        sys.exit("ERROR: first line is not the PSKV header")

    def bl_at(i):
        return lines[i][:35].strip().decode("latin-1") if lines[i].startswith(b"HASL") else None

    def in_group(bl, key):
        return bl == key or (len(bl) == len(key) + 1 and bl.startswith(key) and bl[-1].isalpha())

    first_bl, last_bl = first_bl.strip().upper(), last_bl.strip().upper()
    start = 1
    if first_bl:
        start = next((i for i in range(1, len(lines)) if bl_at(i) == first_bl), None)
        if start is None:
            sys.exit(f"ERROR: start B/L {first_bl} not found in the MMAN file")
    stop = len(lines)
    if last_bl:
        hits = [i for i in range(start, len(lines)) if bl_at(i) and in_group(bl_at(i), last_bl)]
        if not hits:
            sys.exit(f"ERROR: end B/L {last_bl} not found in the MMAN file"
                     + (f" after start B/L {first_bl}" if first_bl else ""))
        stop = hits[-1] + 1
        while stop < len(lines) and not bl_at(stop):
            stop += 1
    kept = [lines[0]] + lines[start:stop]
    return b"".join(kept), len(lines) - len(kept), len(lines)


def ask(a):
    """Questions for run-mman.bat; Enter keeps the default."""
    def q(prompt, default=""):
        try:
            v = input(prompt).strip()
        except EOFError:
            v = ""
        return v or default
    a.bl = q("เริ่มต้นเก็บ B/L [Enter = ตั้งแต่ B/L แรก]: ", a.bl)
    a.to = q("ถึง B/L [Enter = ถึงบรรทัดสุดท้าย]: ", a.to)
    while True:
        pod = q("POD THLCH / THBKK / THUCT [Enter = THLCH]: ", a.pod or "THLCH").upper()
        if pod in ("THLCH", "THBKK", "THUCT"):
            a.pod = pod
            break
        print("  พิมพ์ THLCH, THBKK หรือ THUCT")
    if a.pod != "THUCT":
        dy, dn = default_sheds(a.pod)
        a.shed_yes = q(f"SHED NO. B/L ที่มี Status [Enter = {dy}]: ", a.shed_yes or dy)
        a.shed_no = q(f"SHED NO. B/L อื่น [Enter = {dn} / พิมพ์ = ใช้ค่าเดียวกับข้างบน]: ", a.shed_no or dn)
    print()


def main():
    ap = argparse.ArgumentParser(description="Cut + Change status -> output/MMAN_<POD>.txt")
    ap.add_argument("bl", nargs="?", default="", help="first B/L to keep, e.g. HASLS21260801066 ('' = from the first B/L)")
    ap.add_argument("--to", default="", help="last B/L to keep (with its sub-B/Ls); default: to the last line")
    ap.add_argument("folder", nargs="?", default=".", help="folder holding input/ (default: current folder)")
    ap.add_argument("-o", default="", help="output name (default MMAN_<POD>.txt, e.g. MMAN_UCT.txt; no --pod = MMAN_LCH.txt)")
    ap.add_argument("--ask", action="store_true", help="ask for the B/L range, POD and SHED NO. on screen (run-mman.bat)")
    add_shed_args(ap)
    a = ap.parse_args()
    if a.ask:
        ask(a)
    shed_yes, shed_no = resolve_sheds(a)

    folder = Path(a.folder).resolve()
    inp = next((d for d in (folder / "input", folder / "Input") if d.is_dir()), folder)
    mman = find_one(inp, ["MMAN_*.txt"], "MMAN_*.txt")
    lst = find_one(inp, ["*.xls", "*.xlsx", "*.csv"], "list file (.xls/.xlsx/.csv)")
    out = folder / "output" / (a.o or f"MMAN_{(a.pod or 'THLCH')[2:]}.txt")
    out.parent.mkdir(exist_ok=True)

    data, removed, total = cut(mman.read_bytes(), a.bl, a.to)
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        rep = change_status(Path(tmp), lst, out, shed_yes, a.pod, shed_no)
    finally:
        os.remove(tmp)

    if rep["bl_lines"] == 0:
        sys.exit("ERROR: no B/L in the MMAN file matches the list - check that the list belongs to this vessel")
    print(f"MMAN : {mman}\nLIST : {lst}\nOUT  : {out}")
    for n in rep["list_notes"]:
        print(n)
    print(f"Cut              : removed {removed} lines ({total} -> {total - removed}), kept B/L {a.bl.upper() or 'first B/L'} to {a.to.upper() or 'last line'}")
    print(f"B/L lines edited : {rep['bl_lines']}  (with Status: {len(rep['with_status'])})")
    print(f"SHED NO. given   : B/L with Status {shed_yes}, other B/L {shed_no}")
    print("Shed             : " + ", ".join(f"{k} x{v}" for k, v in rep["sheds"].items()))
    print(f"DG B/L           : {rep['dg'] or 'none'}")
    print("Status set       : " + (", ".join(f"{k!r} x{v}" for k, v in rep["status_lines"].items()) or "none"))
    print(f"PG -> PX         : {rep['pg_to_px'] or 'none'}")
    print(f"Port (col 41-45) : {rep['port']}  " + ("(POD THUCT: col 41-50 = THUCTTHUCT on every B/L)" if a.pod == "THUCT"
                                                     else "(port of most B/Ls; col 46-50 kept as in the file)"))
    print(f"Names from 1764  : changed {rep['names']['changed'] or 'none'}, already same {len(rep['names']['same'])}")
    print(f"Tax ID / address : cleared on {rep['cleared'] or 'none'}")
    if rep["names"]["transit"]:
        print(f"Names kept (TRANSIT/TRANSHIPMENT): {rep['names']['transit']}  country: {rep['transit_ctry']}")
    if rep["transit_no_ctry"]:
        print(f"WARNING TRANSIT without a known destination country (TH kept): {rep['transit_no_ctry']}")
    print(f"Size / changed   : {rep['size']} bytes, {rep['bytes_changed']} bytes changed")
    if rep["names"]["differ"]:
        print(f"WARNING names kept, consignee is not the notify name: {rep['names']['differ']}")
    for key, label in (("not_in_list", "B/L NOT in list (untouched)"), ("no_pol", "B/L without POL"),
                       ("layout_warn", "Layout warning (check columns)")):
        if rep[key]:
            print(f"WARNING {label}: {rep[key]}")


if __name__ == "__main__":
    main()
