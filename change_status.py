"""Change status: edit a fixed-width MMAN EDI .txt from a B/L / Status / POL list.

Usage:
    python change_status.py <folder>                      # folder holding Input/ (MMAN_*.txt + .xls/.xlsx/.csv)
    python change_status.py <mman.txt> <list.xls|xlsx|csv> [-o OUTPUT]
Options:
    --pod THLCH|THBKK|THUCT   THUCT = every B/L THUCTTHUCT, shed 0113
    --shed-yes X      SHED NO. for B/Ls that have a Status in column B
    --shed-no  Y      SHED NO. for the other B/Ls ("" = same as --shed-yes)
    --shed X          one SHED NO. for every B/L
    default: POD THBKK 0145 / 0122, otherwise 2813 for every B/L (port-locked sheds always win)

The list file: only columns A-C are read -> A=B/L No., B=Status ("9  N", "7  N", blank), C=POL (KRPUS...).
Output is always MMAN_EDI.txt (in output/ next to input/ in folder mode). Input files are never modified.
"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

ENC = "latin-1"          # byte-for-byte safe; the file is fixed-width, never change its length
COL_POL = 35             # 1. POL (5 chars)
COL_COPY = 40            # 2. port of discharge = the port most B/Ls have in col 45-49 (THBKK, THLCH)
COL_PORT = 45            # 3. original port (THBKK, THLCH, THLKR...) - unchanged
COL_SHED = 50            # 4. shed code (4 chars)
COL_CTRY = 843           # 5. first 2 letters of POL (replaces TH)
COL_STATUS = 17          # 6. status on container lines ("8  N" -> "9  N")
# 7. names: master = the notify name at col 1671 (after "TH"), single spaces only; written to the consignee
#    name (880) and the name part of the consignee (973) and notify (1764) name+address fields
COL_C_NAME, COL_C_FULL, COL_N_NAME, COL_N_FULL = 880, 973, 1671, 1764
W_NAME, W_FULL = 70, 696   # name = 70 chars (880-949); 950-972 holds tax ID + branch, never touched
BL_RE = re.compile(r"^HASL")
CNTR_RE = re.compile(r"^[A-Z]{4}\d{7} ")
UNIT_RE = re.compile(r"(\d{11}KGM\d{8})PG(\d{11}MTQ)")
# 4. shed by the original port (col 45-49); THLCH DG (UN/CLASS) gets SHED_LCH_DG, the rest the SHED NO. given
PORT_SHED = {"THBMT": "0110", "THSCT": "0302", "THLKR": "0332", "THUCT": "0113"}
SHED_LCH_DG = "2826"
SHED_BKK_LAOS = "0124"   # THBKK B/L going to LAOS (destination country LA) - every time
DG_RE = re.compile(r"\bUN\s?(?:NO\.?\s?)?\d{4}\b|\bIMO\b|\bIMDG\b|\bCLASS\s?\d", re.I)
TRANSIT_RE = re.compile(r"TRANSIT\b|\bTRANS[\s-]?S?HIP", re.I)   # also "INTRANSIT"
# 8. TRANSIT/TRANSHIPMENT: notify country (col 1669, "TH") = destination country, found in the
#    consignee name+address (col 973), else in the description ("... TO LAOS ...")
COL_N_CTRY = 1669
# 10. every B/L except TRANSIT/TRANSHIPMENT: blank the notify tax ID and the address fields of the
#     consignee and the notify party (the consignee tax ID at 950 and both branch codes stay)
CLEAR = [(1741, 13), (1415, 254), (2206, 254)]   # notify tax ID, consignee address, notify address
# 9. TRANSIT/TRANSHIPMENT: the code before the description (col 3803, normally "O"):
#    TRANSHIPMENT = 3, TRANSIT = 7, TRANSIT to LAOS = the "CARGO MOVEMENT = L / 7" written in the B/L (7 if none)
COL_MOVE = 3803
STATUS_O5 = "9  N"  # B/Ls with this Status get O -> 5 at COL_MOVE (not TRANSIT/TRANSHIPMENT)
TRANSHIP_RE = re.compile(r"\bTRANS[\s-]?S?HIP", re.I)
MOVEMENT_RE = re.compile(r"MOVEMENT\s*[=:]?\s*([L7])\b", re.I)
DEST_CTRY = [("LA", r"\bLAOS?\b|\bLAO\s*P\.?\s*D\.?\s*R|\bVIENTIANE\b"), ("MM", r"\bMYANMAR\b|\bBURMA\b|\bYANGON\b"),
             ("KH", r"\bCAMBODIA\b|\bPHNOM\s*PENH\b"), ("CN", r"\bCHINA\b"), ("PG", r"\bPAPUA\s+NEW\s+GUINEA\b"),
             ("MY", r"\bMALAYSIA\b")]


def dest_country(line: str):
    """Country code of the transit destination, or None."""
    def hits(text):
        return sorted((m.start(), code) for code, pat in DEST_CTRY for m in re.finditer(pat, text, re.I))
    addr, desc = hits(line[COL_C_FULL:COL_C_FULL + W_FULL]), hits(line[3302:])
    if addr:
        return addr[-1][1]   # the country closes the address
    return desc[0][1] if desc else None


def transit_move(line: str, dest):
    """Code for col 3803 of a TRANSIT/TRANSHIPMENT B/L."""
    if TRANSHIP_RE.search(line):
        return "3"
    if dest == "LA":
        m = MOVEMENT_RE.search(line[3302:])
        return m.group(1).upper() if m else "7"
    return "7"


def fix_names(line: str):
    """Master name = the notify name at col 1671 (after "TH"), single spaces only. It is written to the
    consignee name (880), the name part of the consignee name+address (973) and the name part of the
    notify name+address (1764). Returns (line, result): 'changed', 'same', 'transit' (TRANSIT/TRANSHIPMENT
    B/L, names kept) or 'differ' (no notify name and no name at 1764, kept)."""
    if TRANSIT_RE.search(line):
        code = dest_country(line)
        line = set_at(line, COL_MOVE, transit_move(line, code))
        return (set_at(line, COL_N_CTRY, code) if code else line), "transit"
    old_c = line[COL_C_NAME:COL_C_NAME + W_NAME].rstrip()
    old_n = line[COL_N_NAME:COL_N_NAME + W_NAME].rstrip()
    n_full = line[COL_N_FULL:COL_N_FULL + W_FULL]

    def prefix(full, target):
        """The start of `full` whose words are `target` (the name before an address), or None."""
        if not target:
            return None
        for m in re.finditer(r"\S+", full):
            words = " ".join(full[:m.end()].split())
            if words == target:
                return full[:m.end()]
            if len(words) >= len(target):
                return None
        return None

    new = " ".join(old_n.split())
    if not new:  # no notify name: fall back to the name written at 1764
        new = " ".join((prefix(n_full, " ".join(old_c.split())) or "").split())
    if not new:
        return line, "differ"
    new = new[:W_NAME]
    out = set_at(line, COL_C_NAME, new.ljust(W_NAME))
    out = set_at(out, COL_N_NAME, new.ljust(W_NAME))
    # consignee name+address (973) and notify name+address (1764) = the name only; anything after it
    # (address, leftovers) is blanked (user rule 2026-12-04)
    out = set_at(out, COL_C_FULL, new.ljust(W_FULL))
    out = set_at(out, COL_N_FULL, new.ljust(W_FULL))
    return out, "changed" if out != line else "same"


def find_columns(headers: list) -> dict:
    """{'bl', 'status', 'pol'} -> column index, found by header name (any order, any column;
    columns A-C are searched first, an exact name before a name that only starts with it).
    Status is optional: -1 = the list has no Status column (statuses stay as in the file).
    No recognisable B/L + POL headers: A=B/L, B=Status, C=POL (old default)."""
    keys = [re.sub(r"[^a-z]", "", str(h).lower()) for h in headers]

    def find(p):
        for rng in (range(min(3, len(keys))), range(len(keys))):
            for test in (lambda k: k == p or k == p + "no", lambda k: k.startswith(p)):
                for i in rng:
                    if test(keys[i]):
                        return i
        return -1
    ci = {"bl": find("bl"), "status": find("status"), "pol": find("pol")}
    if ci["bl"] < 0 or ci["pol"] < 0:
        return {"bl": 0, "status": 1, "pol": 2}
    return ci


STATUS_LIKE = re.compile(r"^\d\s*[A-Za-z](\s*-\s*[A-Za-z])?$")


def norm_status(st: str) -> str:
    """'7 N' / '7N' / '7   N' -> '7  N' (code at col 17, flag at col 20, as in the file).
    A suffix after the flag is ignored ('7 N-A', '7 N-C' -> '7  N'): the same form is used by other menus."""
    t = re.sub(r"\s*-\s*[A-Za-z]\s*$", "", st).split()
    if len(t) == 1 and len(t[0]) == 2:
        t = [t[0][0], t[0][1]]
    if len(t) == 2 and len(t[0]) == 1 and len(t[1]) == 1:
        return f"{t[0]}  {t[1]}".upper()
    raise SystemExit(f"ERROR: unrecognised Status {st!r} (expected like '9  N')")


def read_list(path: Path, notes: list = None) -> dict:
    """{base B/L: (status, POL, DG)}; DG = the list has a non-blank "DG" column for that B/L.
    The Status column is optional (no column / blank = keep the status in the file).
    Heading missing or misspelled (e.g. SATAUS): column B is used when it holds statuses (user rule 2026-12-25).
    Problems found in the list are added to `notes`."""
    notes = [] if notes is None else notes
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path, header=0, dtype=str)
    else:
        df = pd.read_excel(path, header=0, dtype=str)
    dg_col = next((c for c in df.columns if re.sub(r"[^a-z]", "", str(c).lower()) == "dg"), None)
    ci = find_columns(list(df.columns))

    def cell(v):
        return v.strip() if isinstance(v, str) else ""
    data = df[[bool(cell(v)) for v in df.iloc[:, ci["bl"]]]]

    def vals(c):
        return [cell(v) for v in data.iloc[:, c] if cell(v)] if 0 <= c < df.shape[1] else []

    def has_status(c):
        return any(STATUS_LIKE.match(v) for v in vals(c))
    if not has_status(ci["status"]) and 1 not in (ci["bl"], ci["pol"]):
        head_b = str(df.columns[1]) if df.shape[1] > 1 else ""
        if has_status(1):
            ci["status"] = 1
        elif ci["status"] < 0 and vals(1):
            notes.append(f"WARNING column B (heading {head_b!r}) has data that is not a Status: not used, statuses kept")
    if not has_status(ci["status"]):  # statuses sit in a column that is neither headed Status nor column B
        c = next((c for c in range(df.shape[1]) if c not in (ci["bl"], ci["pol"]) and vals(c)
                  and all(STATUS_LIKE.match(v) for v in vals(c))), None)
        if c is not None:
            notes.append(f"WARNING column {c + 1} (heading {str(df.columns[c])!r}) looks like Status but is not used: "
                         "name its heading Status and run again")
    if ci["status"] == 1 and has_status(1) and not re.sub(r"[^a-z]", "", str(df.columns[1]).lower()).startswith("status"):
        notes.append(f"Status read from column B (heading {str(df.columns[1])!r})")
    cfg, dup, bad_pol = {}, [], []
    for _, r in data.iterrows():
        bl = r.iloc[ci["bl"]]
        if not isinstance(bl, str) or not bl.strip():
            continue
        st = r.iloc[ci["status"]] if ci["status"] >= 0 else None
        try:
            st = norm_status(st) if isinstance(st, str) and st.strip() else None
        except SystemExit as e:
            raise SystemExit(f"{e} at B/L {bl.strip()}") from None
        pol = r.iloc[ci["pol"]]
        pol = pol.strip().upper() if isinstance(pol, str) else ""
        dg = dg_col is not None and isinstance(r[dg_col], str) and r[dg_col].strip() != ""
        bl = bl.strip()
        if pol and not re.match(r"^[A-Z]{2}[A-Z0-9]{3}$", pol):
            bad_pol.append(f"{bl}={pol}")
        if bl in cfg and cfg[bl][:2] != (st, pol):
            dup.append(bl)
        cfg[bl] = (st, pol, dg)
    if bad_pol:
        notes.append(f"WARNING POL is not a 5-letter port code: {bad_pol}")
    if dup:
        notes.append(f"WARNING B/L more than once in the list with different data (last row used): {dup}")
    return cfg


def set_at(s: str, pos: int, txt: str) -> str:
    return s[:pos] + txt + s[pos + len(txt):]


# SHED NO. used when no port-locked shed applies: (B/L with Status, other B/Ls)
DEFAULT_SHEDS = {"THBKK": ("0145", "0122")}   # every other POD: 2813 for every B/L


def default_sheds(pod: str = ""):
    return DEFAULT_SHEDS.get((pod or "").upper(), ("2813", "2813"))


def shed_for(line: str, dg: bool, shed: str) -> str:
    port = line[COL_PORT:COL_PORT + 5]
    if port == "THBKK" and dest_country(line) == "LA":
        return SHED_BKK_LAOS
    if port in PORT_SHED:
        return PORT_SHED[port]
    if port == "THLCH" and dg:
        return SHED_LCH_DG
    return shed


# POD for the whole job: THLCH / THBKK = automatic as above (locked); THUCT = col 40-49 become THUCTTHUCT
# on every B/L (the file arrives as THBKK), so the shed is THUCT's 0113
POD_FORCE = {"THUCT"}


def change_status(mman: Path, lst: Path, out: Path, shed: str, pod: str = "", shed_no: str = "") -> dict:
    """shed = SHED NO. for B/Ls with a Status, shed_no = for the other B/Ls (blank = shed)."""
    shed_no = (shed_no or "").strip() or shed
    list_notes = []
    cfg = read_list(lst, list_notes)
    raw = mman.read_bytes()
    parts = [p.decode(ENC) for p in re.split(rb"(\r\n|\n)", raw)]  # keep original line endings

    rep = {"list_notes": list_notes, "bl_lines": 0, "sheds": Counter(), "dg": [], "with_status": [], "status_lines": Counter(),
           "pg_to_px": [], "not_in_list": [], "no_pol": [], "layout_warn": [],
           "names": {"changed": [], "same": [], "transit": [], "differ": []}, "transit_ctry": [], "transit_no_ctry": [], "cleared": [], "o_to_5": []}
    ports = Counter(p[COL_PORT:COL_PORT + 5] for p in parts if BL_RE.match(p) and p[COL_PORT:COL_PORT + 5].strip())
    rep["port"] = port = ports.most_common(1)[0][0] if ports else ""
    force = pod.upper() if pod.upper() in POD_FORCE else ""
    if force:
        rep["port"] = force
    cur = None
    for i, line in enumerate(parts):
        if BL_RE.match(line):
            bl = line[:20].strip()
            base = bl[:16]
            if base not in cfg:
                rep["not_in_list"].append(bl)
                cur = None
                continue
            st, pol, dg = cfg[base]
            dg = dg or bool(DG_RE.search(line[3302:]))
            cur = st
            if line[COL_PORT:COL_PORT + 5].strip() == "" or line[COL_POL:COL_COPY].strip():
                rep["layout_warn"].append(bl)
            if pol:
                line = set_at(line, COL_POL, pol.ljust(5)[:5])
                line = set_at(line, COL_CTRY, pol[:2])
            else:
                rep["no_pol"].append(bl)
            if force:
                line = set_at(line, COL_PORT, force)
                line = set_at(line, COL_COPY, force)
            else:
                line = set_at(line, COL_COPY, port or line[COL_PORT:COL_PORT + 5])
            sh = shed_for(line, dg, shed if st else shed_no)
            line = set_at(line, COL_SHED, sh)
            rep["sheds"][sh] += 1
            if dg:
                rep["dg"].append(bl)
            m = UNIT_RE.search(line)
            if m:
                line = line[:m.start()] + m.group(1) + "PX" + m.group(2) + line[m.end():]
                rep["pg_to_px"].append(bl)
            if len(line) >= COL_N_FULL + W_FULL:
                line, res = fix_names(line)
                rep["names"][res].append(bl)
                if res != "transit":
                    cleared = line
                    for pos, width in CLEAR:
                        line = set_at(line, pos, " " * width)
                    if line != cleared:
                        rep["cleared"].append(bl)
                    if st == STATUS_O5 and line[COL_MOVE] == "O":
                        line = set_at(line, COL_MOVE, "5")  # Status 9 N: letter O before the description -> 5
                        rep["o_to_5"].append(bl)
                if res == "transit":
                    code = line[COL_N_CTRY:COL_N_CTRY + 2]
                    if code != "TH":
                        rep["transit_ctry"].append(f"{bl}={code} move {line[COL_MOVE]}")
                    else:
                        rep["transit_no_ctry"].append(bl)
            if st:
                rep["with_status"].append(bl)
            rep["bl_lines"] += 1
            parts[i] = line
        elif cur and CNTR_RE.match(line):
            parts[i] = set_at(line, COL_STATUS, cur)
            rep["status_lines"][cur] += 1

    data = "".join(parts).encode(ENC)
    if len(data) != len(raw):
        raise SystemExit(f"ERROR: size changed {len(raw)} -> {len(data)}; output not written")
    out.write_bytes(data)
    rep["bytes_changed"] = sum(a != b for a, b in zip(raw, data))
    rep["size"] = len(data)
    return rep


def find_inputs(folder: Path):
    inp = next((d for d in (folder / "input", folder / "Input") if d.is_dir()), folder)
    txts = [t for t in sorted(inp.glob("*.txt")) if not t.name.upper().startswith("MMAN_EDI")]
    txts = [t for t in txts if t.name.upper().startswith("MMAN")] or txts
    lists = sorted([*inp.glob("*.xls"), *inp.glob("*.xlsx"), *inp.glob("*.csv")])
    if len(txts) != 1 or len(lists) != 1:
        raise SystemExit(f"ERROR: need exactly 1 MMAN .txt and 1 list file in {inp}; "
                         f"found txt={[t.name for t in txts]} list={[l.name for l in lists]}")
    out_dir = folder / "output"   # result goes to output/, next to input/
    out_dir.mkdir(exist_ok=True)
    return txts[0], lists[0], out_dir / "MMAN_EDI.txt"


def add_shed_args(ap):
    ap.add_argument("--pod", default="", choices=["", "THLCH", "THBKK", "THUCT"],
                    help="POD of the job: THLCH / THBKK automatic (default); THUCT = every B/L THUCTTHUCT, shed 0113")
    ap.add_argument("--shed", help="one SHED NO. for every B/L (same as --shed-yes X --shed-no X)")
    ap.add_argument("--shed-yes", help="SHED NO. for B/Ls with a Status (default: POD THBKK 0145, others 2813)")
    ap.add_argument("--shed-no", help="SHED NO. for the other B/Ls (default: POD THBKK 0122, others 2813; '' or '=' = same as --shed-yes)")


def resolve_sheds(a):
    """(SHED for B/Ls with a Status, SHED for the others) from --shed / --shed-yes / --shed-no / the POD default.
    BMT 0110, SCT 0302, LKR 0332, UCT 0113, THLCH DG 2826 and THBKK->LAOS 0124 always win."""
    yes, no = default_sheds(a.pod)
    if a.shed:
        yes = no = a.shed
    if a.shed_yes:
        yes = a.shed_yes
    if a.shed_no is not None:
        no = a.shed_no.strip().strip("=") or yes   # '' or '=' = same as --shed-yes
    return yes.strip().ljust(4)[:4], no.strip().ljust(4)[:4]


def main():
    ap = argparse.ArgumentParser(description="Change status -> MMAN_EDI.txt")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("-o", "--output")
    add_shed_args(ap)
    a = ap.parse_args()
    shed_yes, shed_no = resolve_sheds(a)
    if len(a.paths) == 1:
        mman, lst, out = find_inputs(Path(a.paths[0]))
    else:
        mman, lst = Path(a.paths[0]), Path(a.paths[1])
        out = mman.parent / "MMAN_EDI.txt"
    if a.output:
        out = Path(a.output)
    rep = change_status(mman, lst, out, shed_yes, a.pod, shed_no)
    if rep["bl_lines"] == 0:
        print("ERROR: no B/L in the MMAN file matches the list - check that the list belongs to this vessel")
        return 1

    print(f"MMAN : {mman}\nLIST : {lst}\nOUT  : {out}")
    for n in rep["list_notes"]:
        print(n)
    print(f"B/L lines edited : {rep['bl_lines']}  (shed " + ", ".join(f"{k} x{v}" for k, v in rep["sheds"].items()) + ")")
    print(f"DG B/L           : {rep['dg'] or 'none'}")
    print("Status set       : " + (", ".join(f"{k.strip()!r} x{v}" for k, v in rep["status_lines"].items()) or "none"))
    print(f"PG -> PX         : {rep['pg_to_px'] or 'none'}")
    print(f"Port (col 41-45) : {rep['port']}")
    print(f"Names (col 1672) : changed {len(rep['names']['changed'])}, already same {len(rep['names']['same'])}")
    if rep["names"]["transit"]:
        print(f"Names kept (TRANSIT/TRANSHIPMENT): {rep['names']['transit']}  country: {rep['transit_ctry']}")
    if rep["transit_no_ctry"]:
        print(f"WARNING TRANSIT without a known destination country (TH kept): {rep['transit_no_ctry']}")
    print(f"O -> 5 (9 N)     : {rep['o_to_5'] or 'none'}")
    print(f"Size / changed   : {rep['size']} bytes, {rep['bytes_changed']} bytes changed")
    if rep["names"]["differ"]:
        print(f"WARNING names kept, no notify name at col 1672: {rep['names']['differ']}")
    for key, label in (("not_in_list", "B/L NOT in list (untouched)"), ("no_pol", "B/L without POL"),
                       ("layout_warn", "Layout warning (check columns)")):
        if rep[key]:
            print(f"WARNING {label}: {rep[key]}")


if __name__ == "__main__":
    sys.exit(main())
