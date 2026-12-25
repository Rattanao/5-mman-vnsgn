---
name: mman-vn
description: "MMAN VN" for a Thailand import MMAN EDI manifest (fixed-width MMAN_*.txt). In one step it (1) keeps the PSKV header line, keeps only the B/L range the user names, "เริ่มต้นเก็บ B/L … ถึง B/L …" (e.g. HASLS21260801066 to HASLS21260801762, with the last B/L's sub-B/Ls; no end B/L = to the last line), cutting everything before and after, then (2) applies Change status from a B/L list (.xls/.xlsx/.csv with B/L No., Status, POL): POL + port of discharge (the port most B/Ls have; THLKR and other original ports stay), consignee/notify names taken from the notify name+address field (col 1764) except TRANSIT/TRANSHIPMENT B/Ls, shed by original port (BMT 0110, SCT 0302, LKR 0332, UCT 0113, THLCH DG 2826, THBKK to LAOS 0124; the rest the given SHED NO. for B/Ls with / without a Status: THLCH 2813, THBKK 0145 / 0122), consignee names with single spaces only, POL country code in place of TH, new container status (e.g. 8  N -> 9  N), PG -> PX. Writes output/MMAN_<POD>.txt (MMAN_LCH / MMAN_BKK / MMAN_UCT). Without a B/L range it does Change status only (replaces the old change-status skill / Change-status-mman site). Use whenever the user says "mman vn", "ตัดและ change status", "ตัด MMAN ตั้งแต่ BL ...", "ทำ mman_vn", "Change status", "เปลี่ยน status mman", "แก้ MMAN", or points to a folder with input/ holding an MMAN_*.txt plus a status list.
---

# MMAN (ตัด + Change status → output/MMAN_<POD>.txt)

Rattana's confirmed format. Run the bundled script; don't edit the file by hand. The file is
fixed-width, latin-1 and CRLF. Never change line lengths or line endings (sed in Git Bash once
broke CRLF).

## Input

- A folder with `input/` (or `Input/`) containing **1** `MMAN_*.txt` + **1** list file (`.xls`, `.xlsx`, `.csv`)
- The **first B/L to keep** ("เริ่มต้นเก็บ B/L", e.g. `HASLS21260801066`) and optionally the
  **last B/L to keep** ("ถึง B/L", e.g. `HASLS21260801762`). No end B/L = keep through the last line.
  If the user asks for "Change status" only (no cut), pass `""` as the first B/L. Otherwise, if no
  B/L was given, ask. Don't guess.
- List file: columns are found **by header name** (B/L No., POL, Status in any order and any
  column, A-C searched first; e.g. `SUR.xls` = POL, Status, B/L No.). **The Status column is
  optional** (user rule 2026-12-11): no Status column = do everything as usual and keep every
  status as in the file. Status blank = keep the original status.
  **Status heading missing or misspelled** (e.g. `SATAUS`): column B is read when it holds statuses (user rule
  2026-12-25). Any other problem in the list is printed as WARNING / ERROR: tell the user.
  A suffix `-A` / `-C` is ignored: `7 N-A`, `7 N-C` = `7  N` (user rule 2026-12-24, one form shared with other menus).
- If the list is a **PDF**, extract columns A-C into a CSV with the header `B/L No.,Status,POL`
  (keep the spacing in Status, e.g. `9  N`) and put that CSV in `input/` instead.

## What the script does

1. **Cut**: keep line 1 (`PSKV…`) plus the lines from the first B/L through the last B/L,
   including the last B/L's sub-B/Ls (`…762A`, `…762B`) and their container lines. Everything
   before and after is removed. Bytes are copied as-is.
2. **Change status** on the remaining B/Ls (0-based columns on each `HASL…` line):

| # | Position | Value |
|---|---|---|
| 1 | col 35-39 | POL (from the list) |
| 2 | col 40-44 | port of discharge = the port most B/Ls have in col 45-49 (e.g. THBKK, THLCH) |
| 3 | col 45-49 | port from the original (THLCH, THLKR, …), never changed |
| POD | col 40-49 | `--pod THUCT` (job going to THUCT; the file arrives as THBKK): every B/L becomes `THUCTTHUCT`, shed `0113`. THLCH / THBKK = rows 2-3 unchanged (locked). Ask the user which POD when the list file name or the user mentions UCT |
| 4 | col 50-53 | shed by the original port in col 45-49: THBMT `0110`, THSCT `0302`, THLKR `0332`, THUCT `0113`; THLCH DG `2826` (DG = the list's DG column is filled, or the B/L line has UN xxxx / IMO / IMDG / CLASS n); THBKK going to LAOS `0124`; everything else the SHED NO. given: `--shed-yes` for B/Ls with a Status, `--shed-no` for the others (`=` = same), `--shed X` = one code for all. Defaults by POD: THLCH 2813 / 2813, THBKK 0145 / 0122. Ask the user if a job needs other codes |
| 5 | col 843-844 | first 2 letters of POL (e.g. `VN`), replacing `TH` |
| 6 | container line col 17 | Status from the list (`8  N` → `9  N`) |
| – | package unit | `PG` → `PX` on every B/L |
| 7 | col 880 (70), 973 (696), 1764 (696); the tax ID + branch after each 70-char name (col 950-972, 1741-1763) is never touched | consignee name (880), consignee name+address (973) and notify name+address (1764) = **always the notify name at col 1671 (after "TH")**, single spaces only, every B/L. 973 and 1764 hold the name ONLY: any address or leftover after it is blanked (user rule 2026-12-04). TRANSIT/TRANSHIPMENT B/Ls keep their names (user rule 2026-10-21) |
| 8 | col 1669-1670 | TRANSIT/TRANSHIPMENT B/L (also "INTRANSIT"): the notify country `TH` becomes the destination country: LA (LAO/LAOS/VIENTIANE), MM (MYANMAR/YANGON), KH (CAMBODIA/PHNOM PENH), CN (CHINA), PG (PAPUA NEW GUINEA), MY (MALAYSIA); last mention in the consignee name+address (col 973), else first mention in the description. None found = TH kept + WARNING |
| 9 | col 3803 | the code before the description: B/L with Status `9  N` (not TRANSIT/TRANSHIPMENT) `O` -> `5` (user rule 2026-10-30), other B/Ls keep `O`; TRANSHIPMENT `3`; TRANSIT `7`; TRANSIT to LAOS = the `CARGO MOVEMENT = L` / `7` written in the B/L (none = `7`) |
| 10 | col 1741-1753, 1415-1668, 2206-2459 | every B/L except TRANSIT/TRANSHIPMENT: blank the notify tax ID, the consignee address and the notify address. The consignee tax ID (950-962) and both branch codes stay |

**Leave the letter `O` before the description (col 3803) unchanged on every other B/L.**

## Steps

1. Run:
   ```bash
   PYTHONIOENCODING=utf-8 python "<skill dir>/scripts/mman_vn.py" <first B/L> "<folder containing input>" [--to <last B/L>] [--pod THLCH|THBKK|THUCT] [--shed-yes X --shed-no Y]
   ```
   (If `python` is only the Microsoft Store alias, use `py` instead.)
   The result is `output/MMAN_<POD>.txt` in that folder: MMAN_LCH.txt (no --pod or THLCH), MMAN_BKK.txt, MMAN_UCT.txt (`-o name` to rename). The input
   files are never modified. Requires `pandas`, `xlrd` (.xls) and `openpyxl` (.xlsx).
2. Report to the user in Thai: lines removed and the B/L range kept, how many B/Ls remain,
   the shed codes used (and DG B/Ls), how many status lines changed and to what, which B/Ls went PG→PX, file size.
3. If the script prints `ERROR` (B/L not found, no B/L matches the list = list of another vessel, more than one MMAN/list file) or `WARNING`
   (B/L not in the list, B/L without POL, unexpected layout), tell the user and ask. Don't guess.
