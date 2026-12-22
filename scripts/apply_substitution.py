#!/usr/bin/env python3
"""Apply targeted song swaps/removals to an already-generated setlist.

Unlike build_setlist.py (a from-scratch randomized solver that re-optimizes
the entire setlist on every run), this script edits an existing .md
setlist in place: only the named songs change, everything else — song
order, unrelated songs, which acoustic songs fill the breaks — is preserved
exactly. Duration stats and the EMERGENCY CUT marker are recomputed for the
sections that changed, using the same logic build_setlist.py uses, so a
substitution can't silently leave the setlist without a cut candidate or
wrong totals. The trailing "Repertoire Not Scheduled" table is always fully
regenerated from the final scheduled songs, so it never goes stale.

Usage:
    python3 scripts/apply_substitution.py "setlists/2026-07-25 Bear Cave Lake.md" \\
        --swap "Rock This Town" "Valerie" \\
        --swap "Brown Eyed Girl" "Reeling in the Years" \\
        --swap "Lights" "Don't Stop Believing" \\
        --remove "Ooh La La"

--add "Title" "Before Title" inserts a brand-new song immediately before an
existing one (e.g. building out a medley); --set-length "Title" "M:SS"
overrides a song's performed length for this instance only, without
touching songs_metadata.csv (e.g. a trimmed intro when segued into a medley).

Re-renders the .md in place, then the .pdf, and syncs the .pdf to the shared
Drive folder (same as build_setlist.py).
"""
import csv
import os
import re
import sys
import argparse
import unicodedata

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from build_setlist import (
    parse_length, format_length, get_segue_groups, tag_emergency_cuts,
    format_md_row, clean_backups, parse_covering_vocalist,
    SUMMARY_PAGE_HEADING, REQUEST_LIST_HEADING, render_request_list_lines,
    render_stats_lines, is_stats_line,
    render_floor_sheet_lines, FLOOR_SHEET_HEADING,
    check_absent_member_notes, format_absent_member_status,
    check_energy_flow, format_pacing_flow_status,
    TABLE_HEADER, TABLE_DIVIDER, sync_pdf_to_drive,
    playlist_links_bullet, PLAYLIST_BULLET_PREFIX,
    TRANSITION_BUFFER_SECONDS,
    parse_shade_label, assign_shade_block, shade_starts, strip_shade_markers,
    parse_tag_label, parse_subs, apply_subs,
    in_season, cut_without,
    vocal_targets, format_set_vocal_balance, SET_VOCAL_BALANCE_ROW,
)

# Any of these starting a line marks the beginning of the always-regenerated
# tail. Current files have FLOOR SHEET then REQUEST LIST. The others only
# appear on older files: GIG SUMMARY held the stats and repertoire table until
# the stats moved to the first page; SONGS NOT SELECTED / ARCHIVED SONGS
# predate the combined summary page; SONGS IN PROGRESS predates the
# in-progress songs moving into the summary's repertoire table.
TRAILING_HEADINGS = {"## SONGS NOT SELECTED", "## ARCHIVED SONGS", FLOOR_SHEET_HEADING,
                     SUMMARY_PAGE_HEADING, REQUEST_LIST_HEADING, "## SONGS IN PROGRESS"}
GIG_STATS_HEADING = "### 📊 GIG SUMMARY STATS"
BREAK_BULLET_RE = re.compile(r"^-\s*\*\*(.+?)\*\*\s*\(")
BREAK_HEADING_RE = re.compile(r"^###\s*\S*\s*BREAK\s+(\d+)", re.I)
BREAK_LEAD_RE = re.compile(r"Lead:\s*(\w+)")


def normalize_title(t):
    t = unicodedata.normalize("NFKC", t)
    t = t.replace("’", "'").replace("‘", "'")
    return t.strip().lower()


def load_song_db(csv_path):
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        by_title = {}
        all_songs = []
        for row in reader:
            song = dict(row)
            # Blank bpm is a legitimate state (see "NEVER guess a key or BPM"
            # in SKILL.md) — keep it as None instead of failing to parse.
            song["bpm"] = int(song["bpm"]) if song["bpm"].strip() else None
            song["backup_vocals"] = [v for v in song["backup_vocals"].split(";") if v]
            all_songs.append(song)
            by_title[normalize_title(song["title"])] = song
    return by_title, all_songs


def _cell(cells, col, name, default=""):
    """Read one table cell by column header name, tolerating a missing
    column (older setlist written before that column existed)."""
    i = col.get(name)
    return cells[i] if i is not None and i < len(cells) else default


def strip_row_title(cell):
    """'**Lights** 🛑 **[EMERGENCY CUT]**' -> 'Lights'

    The shaded-block marker and its visible label sit after the title's own
    '**...**' pair, so they fall outside the slice below — but strip the
    marker first anyway, so a label that happens to contain '**' can't move
    where the closing delimiter is found."""
    cell = strip_shade_markers(cell)
    start = cell.find("**")
    end = cell.find("**", start + 2)
    if start == -1 or end == -1:
        return cell.strip()
    return cell[start + 2:end].strip()


def parse_bpm_cell(cell):
    """A printed BPM cell back to an int, or None when it's blank. A
    not-yet-gig-ready song can legitimately have no BPM; older setlists
    printed that as the literal 'None', so accept that spelling too."""
    cell = cell.strip()
    return int(cell) if cell and cell != "None" else None


def parse_energy_cell(cell):
    """'Low' -> ('Low', 'Low'); 'Low→High' -> ('Low', 'High')."""
    cell = cell.strip()
    if "→" in cell:
        start, end = cell.split("→", 1)
        return start.strip(), end.strip()
    return cell, cell


VOCAL_CELL_RE = re.compile(r"^([A-Za-z]+)(?:\s*\(for\s+([A-Za-z]+)\))?(?:\s*\(([^)]*)\))?$")


def parse_vocal_cell(cell):
    """'Jon (L, D)' -> ('Jon', None, ['L', 'D']); 'Lauren' -> ('Lauren', None, []);
    'Lauren (for David) (J)' -> ('Lauren', 'David', ['J']) — the '(for X)'
    marker (see vocal_display_string in build_setlist.py) records that this
    row's lead was reassigned away from an absent member."""
    m = VOCAL_CELL_RE.match(cell.strip())
    if not m:
        return cell.strip(), None, []
    backups = [b.strip() for b in m.group(3).split(",")] if m.group(3) else []
    return m.group(1), m.group(2), backups


def parse_missing(header_lines):
    """Read the '- **Missing:** Martin, Debo' header line so a brand-new
    song introduced via --swap gets the same lineup substitution already
    baked into every other song already in the setlist."""
    names = parse_missing_names(header_lines)
    return "Martin" in names, "David" in names


def parse_missing_names(header_lines):
    """Read the '- **Missing:** David, Debo (Paul subbing on bass)' header
    line into a clean name list (['David', 'Debo']) — same source as
    parse_missing() but keeps every absent name (not just Martin/David) and
    strips trailing '(...)' asides, for the absent-member note check."""
    for l in header_lines:
        s = l.strip()
        if s.startswith("- **Missing:**"):
            raw = s.split("**Missing:**", 1)[1].strip()
            if raw == "None":
                return []
            return [part.split("(")[0].strip() for part in raw.split(",") if part.split("(")[0].strip()]
    return []


def parse_header_subs(header_lines):
    """{'JJ': 'Paul'} from '- **Missing:** David, JJ (Paul subbing on guitar)'.
    The header is where a sub is recorded; the floor sheet's [Name] prefixes,
    the intro cues and the request list all take the name from here."""
    for l in header_lines:
        if l.strip().startswith("- **Missing:**"):
            return parse_subs(l.split("**Missing:**", 1)[1])
    return {}


BREAKS_BULLET_RE = re.compile(
    r"^-\s*\*\*Breaks:\*\*\s*(?P<kind>\w+)\s*\(\s*(?P<count>\d+)\s*[x×]\s*~?\s*(?P<mins>\d+)\s*min",
    re.I,
)


def parse_declared_break_seconds(header_lines):
    """Break time as stated in the header, e.g. '- **Breaks:** Silent (2 × 10
    min)' -> 1200. Used when a setlist's breaks carry no song bullets to
    measure (silent breaks), so the grand total still includes them.
    Returns 0 for 'None' or an unrecognised shape."""
    for l in header_lines:
        m = BREAKS_BULLET_RE.match(l.strip())
        if m:
            return int(m.group("count")) * int(m.group("mins")) * 60
    return 0


CONSTRAINT_ROW_RE = re.compile(r"^\|\s*(.+?)\s*\|.*\|$")


def upsert_constraint_rows(header_lines, updates):
    """Replace (or, for older-format files that predate a given check,
    append) rows in the CONSTRAINTS SATISFACTION SUMMARY table by
    constraint name, in the same '| Name | Status |' shape build_setlist.py
    writes. `updates` is {constraint_name: status_text}."""
    heading_idx = next((i for i, l in enumerate(header_lines)
                         if l.strip() == "### 📋 CONSTRAINTS SATISFACTION SUMMARY"), None)
    if heading_idx is None:
        return header_lines
    rows_start = heading_idx + 3  # heading, "| Constraint | Status | Notes |", "|:---|...|"
    rows_end = rows_start
    while rows_end < len(header_lines) and header_lines[rows_end].startswith("|"):
        rows_end += 1

    remaining = dict(updates)
    for i in range(rows_start, rows_end):
        m = CONSTRAINT_ROW_RE.match(header_lines[i])
        if m and m.group(1) in remaining:
            header_lines[i] = f"| {m.group(1)} | {remaining.pop(m.group(1))} |"

    insert_at = rows_end
    for name, status in remaining.items():
        header_lines.insert(insert_at, f"| {name} | {status} |")
        insert_at += 1
    return header_lines


def parse_md(md_path):
    """Split an existing setlist .md into a header block plus an ordered
    list of sections. Each section keeps its table rows (parsed back into
    song dicts using the *already-printed* data — preserving whatever
    lineup substitutions were already applied) and everything after the
    table (the duration line, the '----' separator, and any BREAK block)
    as opaque trailing lines to be re-attached untouched after regeneration.
    """
    with open(md_path, "r", encoding="utf-8") as f:
        lines = f.read().split("\n")

    # Capture the original target duration (e.g. "180:00") before truncating
    # anything, so the regenerated stats block can keep it.
    target_duration = None
    for l in lines:
        m = re.search(r"\(Target:\s*([\d:]+)\)", l)
        if m:
            target_duration = m.group(1)
            break

    # The whole tail (gig stats, vocalist breakdown, not-selected, archived,
    # in-progress) depends on the final scheduled songs, not just the edited
    # slots, so it's always fully regenerated — drop whatever's there so it
    # isn't parsed as a normal SET/ENCORES section or duplicated. Older
    # documents nested the gig-stats block inside the last section instead
    # of giving it its own heading, so also cut at that line if a real
    # trailing heading isn't found first.
    cut_idx = next(
        (i for i, l in enumerate(lines) if l.strip() in TRAILING_HEADINGS or l.strip() == GIG_STATS_HEADING),
        None,
    )
    if cut_idx is not None:
        lines = lines[:cut_idx]

    heading_idxs = [i for i, l in enumerate(lines) if l.startswith("## ")]
    if not heading_idxs:
        print(f"Error: no '## SET N' / '## ENCORES' sections found in {md_path}", file=sys.stderr)
        sys.exit(1)

    header_lines = lines[:heading_idxs[0]]
    sections = []
    for k, h_idx in enumerate(heading_idxs):
        end_idx = heading_idxs[k + 1] if k + 1 < len(heading_idxs) else len(lines)
        heading = lines[h_idx][3:].strip()
        block = lines[h_idx + 1:end_idx]

        rows = []
        table_end = len(block)
        in_table = False
        col = {}
        for j, l in enumerate(block):
            if l.startswith("| #"):
                in_table = True
                # Index cells by header NAME, not fixed position: setlists
                # written before the Dance column existed have 9 columns and
                # current ones have 10, so a positional read would silently
                # pull Intro text out of the Dance slot on older files.
                col = {name.strip(): i for i, name in enumerate(l.split("|")[1:-1])}
                continue
            if l.startswith("|---"):
                continue
            if in_table:
                if l.startswith("|"):
                    cells = [c.strip() for c in l.split("|")[1:-1]]
                    title_cell = _cell(cells, col, "Title")
                    lead, covering_for, backups = parse_vocal_cell(_cell(cells, col, "Lead Vocal"))
                    start_energy, end_energy = parse_energy_cell(_cell(cells, col, "Energy"))
                    rows.append({
                        "title": strip_row_title(title_cell),
                        "artist": _cell(cells, col, "Artist"),
                        "key": _cell(cells, col, "Key"),
                        "bpm": parse_bpm_cell(_cell(cells, col, "BPM")),
                        "length": _cell(cells, col, "Length"),
                        "lead_vocals": lead, "backup_vocals": backups,
                        "covering_for": covering_for,
                        "start_energy": start_energy, "end_energy": end_energy,
                        "intro_notes": _cell(cells, col, "Intro"),
                        "emergency_cut": "EMERGENCY CUT" in title_cell,
                        "shade": parse_shade_label(title_cell),
                        "tag": parse_tag_label(title_cell),
                    })
                else:
                    table_end = j
                    break

        trailing = block[table_end:]
        sep_idx = next((j for j, l in enumerate(trailing) if l.startswith("----")), None)
        extra_after = trailing[sep_idx + 1:] if sep_idx is not None else []

        sections.append({"heading": heading, "rows": rows, "extra_after": extra_after})

    return header_lines, sections, target_duration


def build_new_song(by_title, title, martin_out, david_out, missing=()):
    """Look up a brand-new song (introduced via --swap) from the database
    and apply the same Martin/David-out substitution rules build_setlist.py
    applies, so it matches the lineup already baked into the rest of the
    setlist. Errors out if the song can't be played with this lineup."""
    key = normalize_title(title)
    if key not in by_title:
        print(f"Error: song not found in database: {title!r}", file=sys.stderr)
        sys.exit(1)
    song = dict(by_title[key])
    notes = song.get("substitution_notes", "")
    out = (["Martin"] if martin_out else []) + (["David"] if david_out else [])
    for name in out + [m for m in missing if m not in out]:
        if cut_without(song, missing=[name]):
            print(f"Error: {title!r} requires {name} per the database and can't be added — {name} is out for this gig.", file=sys.stderr)
            sys.exit(1)
    if martin_out and song["lead_vocals"] == "Martin":
        song["lead_vocals"] = parse_covering_vocalist(notes, "David")
        song["covering_for"] = "Martin"
    if david_out and song["lead_vocals"] == "David":
        song["lead_vocals"] = parse_covering_vocalist(notes, "Lauren")
        song["covering_for"] = "David"
    if martin_out:
        song["backup_vocals"] = [b for b in song.get("backup_vocals", []) if b != "M"]
    if david_out:
        song["backup_vocals"] = [b for b in song.get("backup_vocals", []) if b != "D"]
    song["backup_vocals"] = clean_backups(song["lead_vocals"], song.get("backup_vocals", []))
    return song


def apply_ops(sections, swaps, removes, adds, by_title, martin_out, david_out, missing=()):
    """Mutate each section's row list in place per --swap/--remove/--add.
    Existing (untouched) rows keep whatever lead/backup vocals are already
    printed (already lineup-correct); a --swap's replacement and a --add
    are looked up fresh from the database and lineup-substituted. Errors
    out if a requested title isn't found anywhere in the setlist."""
    # Removes run before swaps so "move a song" (--remove it from its old
    # slot, --swap it into a new one) works in a single invocation instead
    # of the swap's fresh lookup colliding with the song's still-present
    # original occurrence and tripping the duplicate check.
    for title in removes:
        found = False
        for sec in sections:
            for i, row in enumerate(sec["rows"]):
                if normalize_title(row["title"]) == normalize_title(title):
                    del sec["rows"][i]
                    found = True
                    break
            if found:
                break
        if not found:
            print(f"Error: --remove song not found in setlist: {title!r}", file=sys.stderr)
            sys.exit(1)

    for old, new in swaps:
        found = False
        for sec in sections:
            for i, row in enumerate(sec["rows"]):
                if normalize_title(row["title"]) == normalize_title(old):
                    sec["rows"][i] = build_new_song(by_title, new, martin_out, david_out, missing)
                    found = True
                    break
            if found:
                break
        if not found:
            print(f"Error: --swap song not found in setlist: {old!r}", file=sys.stderr)
            sys.exit(1)

    for title, before in adds:
        found = False
        for sec in sections:
            for i, row in enumerate(sec["rows"]):
                if normalize_title(row["title"]) == normalize_title(before):
                    sec["rows"].insert(i, build_new_song(by_title, title, martin_out, david_out, missing))
                    found = True
                    break
            if found:
                break
        if not found:
            print(f"Error: --add anchor song not found in setlist: {before!r}", file=sys.stderr)
            sys.exit(1)


def apply_length_overrides(sections, overrides):
    """Override a song's *performed* length for this instance only (e.g. a
    medley where a song is trimmed to a shorter segue-in). Doesn't touch
    songs_metadata.csv — this is specific to how this gig plays the song."""
    for title, length in overrides:
        if not re.match(r"^\d{1,2}:\d{2}$", length.strip()):
            print(f"Error: --set-length value {length!r} isn't M:SS / MM:SS format", file=sys.stderr)
            sys.exit(1)
        found = False
        for sec in sections:
            for row in sec["rows"]:
                if normalize_title(row["title"]) == normalize_title(title):
                    row["length"] = length
                    found = True
                    break
            if found:
                break
        if not found:
            print(f"Error: --set-length song not found in setlist: {title!r}", file=sys.stderr)
            sys.exit(1)


def refresh_intro_notes(sections, by_title):
    """Overwrite each printed Intro cell with the current songs_metadata.csv
    value. Deliberately opt-in (--refresh-intro-notes), because a printed
    note can carry gig-specific staging the database has no place for —
    'last song of first set', 'stage banter thank yous' — and a blanket
    refresh would silently drop it. Every overwrite is printed so those
    cases are visible and can be re-added by hand. A blank CSV value is
    skipped rather than wiping a printed note."""
    changed = 0
    for sec in sections:
        for row in sec["rows"]:
            csv_row = by_title.get(normalize_title(row["title"]))
            if not csv_row:
                continue
            new = (csv_row.get("intro_notes") or "").strip()
            if new and new != row["intro_notes"]:
                print(f"   {row['title']}: {row['intro_notes']!r} -> {new!r}", file=sys.stderr)
                row["intro_notes"] = new
                changed += 1
    print(f"✅ Refreshed {changed} intro note(s) from songs_metadata.csv", file=sys.stderr)


def parse_request_cues(md_path):
    """{normalized title: intro cue} as printed on the REQUEST LIST, which
    parse_md() drops because the page is rebuilt. Blank cues are left out."""
    cues, col = {}, None
    with open(md_path, "r", encoding="utf-8") as f:
        _, _, page = f.read().partition(f"\n{REQUEST_LIST_HEADING}\n")
    for l in page.split("\n"):
        if l.startswith("## "):
            break
        if l.startswith("| #"):
            col = {name.strip(): i for i, name in enumerate(l.split("|")[1:-1])}
        elif col and l.startswith("|") and not l.startswith("|--"):
            cells = [c.strip() for c in l.split("|")[1:-1]]
            cue = _cell(cells, col, "Intro")
            if cue:
                cues[normalize_title(strip_row_title(_cell(cells, col, "Title")))] = cue
    return cues


def gig_cue(song, request_cues, set_cues, missing, subs):
    """The intro cue to print for a song that is on the request list, or that
    just moved between there and a set. A cue printed on the request list is
    kept, like the ones in the sets: it can be a note for this gig ('Keys
    straight in' with David out). A song coming out of a set goes back to the
    database's cue, since its printed one can be staging for that slot ('last
    song of Set 1') — unless the database's names someone who's out."""
    key = normalize_title(song["title"])
    cue = song.get("intro_notes") or ""
    if key in request_cues:
        return request_cues[key]
    after_subs = {"title": song["title"], "intro_notes": apply_subs(cue, subs)}
    if set_cues.get(key) and check_absent_member_notes([after_subs], missing):
        return set_cues[key]
    return cue


def parse_gig_date(header_lines):
    """The gig date off the title line, '# YYYY-MM-DD - Location', or None."""
    m = re.match(r"#\s*(\d{4}-\d{2}-\d{2})", header_lines[0] if header_lines else "")
    return m.group(1) if m else None


def check_seasons(sections, by_title, header_lines):
    """Refuse a setlist holding a seasonal song outside its season — the same
    rule build_setlist.py applies to its pool (see SEASON_MONTHS)."""
    gig_date = parse_gig_date(header_lines)
    for sec in sections:
        for row in sec["rows"]:
            db = by_title.get(normalize_title(row["title"])) or {}
            if not in_season(db, gig_date):
                print(f"Error: {row['title']!r} is a {db.get('seasonal')} song and this gig "
                      f"({gig_date or 'no date'}) is out of season.", file=sys.stderr)
                sys.exit(1)


def check_no_duplicates(sections):
    """Error out if any title now appears more than once across the setlist
    — most likely a --swap target that was already scheduled elsewhere."""
    seen = {}
    for sec in sections:
        for row in sec["rows"]:
            key = normalize_title(row["title"])
            seen.setdefault(key, []).append(row["title"])
    dupes = [titles[0] for titles in seen.values() if len(titles) > 1]
    if dupes:
        print(f"Error: song(s) now scheduled more than once: {dupes}. "
              f"Pick a different replacement or remove the existing occurrence too.", file=sys.stderr)
        sys.exit(1)


def enrich_static_fields(sections, by_title):
    """Merge in the lineup-independent fields (opener/closer/preferred_emergency_cut,
    start_energy/end_energy, youtube_url, genre, and the musicbrainz_genre /
    release_year that Subgenre and Decade derive from) that tag_emergency_cuts()
    and the row/tag formatters need — without touching lead_vocals/backup_vocals,
    which must stay whatever they already are (existing rows keep their already-applied lineup
    substitution; new rows already got it via build_new_song). Unlike vocals,
    energy is always refreshed from the database rather than preserved from
    the printed cell, since it's a static per-song fact, not a per-instance
    lineup customization. `genre` is refreshed for the same reason — and
    refreshing rather than preserving is what lets a setlist written before
    the Genre column existed pick one up on its next revision instead of
    regenerating with the cell blank."""
    for sec in sections:
        for row in sec["rows"]:
            key = normalize_title(row["title"])
            if key not in by_title:
                print(f"Error: song not found in database: {row['title']!r}", file=sys.stderr)
                sys.exit(1)
            csv_row = by_title[key]
            row["opener"] = csv_row["opener"]
            row["closer"] = csv_row["closer"]
            row["preferred_emergency_cut"] = csv_row.get("preferred_emergency_cut")
            row["start_energy"] = csv_row.get("start_energy", "")
            row["end_energy"] = csv_row.get("end_energy", "")
            row["youtube_url"] = csv_row.get("youtube_url", "")
            row["genre"] = csv_row.get("genre", "")
            # Source columns for the derived Subgenre and Decade cells. Without
            # these a revision re-renders every preserved row with both
            # columns blank, since a row parsed back out of the .md carries
            # only what the table printed.
            row["musicbrainz_genre"] = csv_row.get("musicbrainz_genre", "")
            row["release_year"] = csv_row.get("release_year", "")


def extract_break_songs(sections):
    """Break-pair songs live in each section's preserved extra_after text as
    '- **Title** (Artist) - Lead: X' bullets (breaks aren't touched by this
    script, so this just reads back what's already there) — used to keep
    the summary stats/vocalist-breakdown/repertoire table
    accurate. Matched on the bold-title-then-open-paren shape, which GIG
    SUMMARY STATS bullets ('- **Label**: value') don't have, since
    extra_after for the final section can also pick up trailing content
    with no heading following it. Returns [{"title":..., "lead_vocals":...}]."""
    songs = []
    for sec in sections:
        for line in sec["extra_after"]:
            m = BREAK_BULLET_RE.match(line.strip())
            if m:
                lead_m = BREAK_LEAD_RE.search(line)
                songs.append({"title": m.group(1).strip(), "lead_vocals": lead_m.group(1) if lead_m else ""})
    return songs


def render_md(header_lines, sections, songs_by_section, all_songs, by_title, break_songs=None, target_duration=None):
    break_songs = break_songs or []
    # The stats sit at the foot of the header (the first page). Drop whatever
    # copy is there and mark where the fresh one goes, just before the blank
    # lines that close the header — they're filled in once the totals exist.
    header = [l for l in header_lines if not is_stats_line(l)]
    while header and not header[-1].strip():
        header.pop()
    out = header + ["", "<<STATS>>", ""]
    for sec, songs in zip(sections, songs_by_section):
        out.append(f"## {sec['heading']}")
        out.append(TABLE_HEADER)
        out.append(TABLE_DIVIDER)

        is_main_set = sec["heading"].upper().startswith("SET")
        sec_shade_starts = shade_starts(songs)
        for idx, song in enumerate(songs):
            marker = ""
            if is_main_set:
                if song.get("emergency_cut", False):
                    marker = " 🛑 **[EMERGENCY CUT]**"
                elif song["opener"] == "Yes" and idx == 0:
                    marker = " 🟢 *[Opener]*"
                elif song["closer"] == "Yes" and idx == len(songs) - 1:
                    marker = " 🔴 *[Closer]*"
            out.append(format_md_row(song, idx, marker, shade_start=idx in sec_shade_starts))

        dur = sum(parse_length(s["length"]) for s in songs)
        trans = (len(songs) - 1) * TRANSITION_BUFFER_SECONDS if len(songs) > 1 else 0
        label = "Set" if is_main_set else "Encore"
        set_num = "".join(c for c in sec["heading"] if c.isdigit())
        label_str = f"Set {set_num}" if is_main_set else "Encore"
        out.append("")
        out.append(f"**{label_str} Music Duration**: {format_length(dur)} | **Transitions**: {format_length(trans)} | **Total**: {format_length(dur + trans)}")
        out.append("-" * 40)
        out.extend(sec["extra_after"])

    # Gig-wide stats + the combined summary page are always fully
    # regenerated (not patched in place) — total_music/total_trans cover the
    # main sets/encores (songs_by_section); break duration is looked up
    # fresh from the database via each break song's title, since breaks
    # aren't structured data here, just preserved bullet text.
    total_music = sum(parse_length(sg["length"]) for songs in songs_by_section for sg in songs)
    total_trans = sum(
        (len(songs) - 1) * TRANSITION_BUFFER_SECONDS if len(songs) > 1 else 0
        for songs in songs_by_section
    )

    break_seconds = 0
    for bs in break_songs:
        key = normalize_title(bs["title"])
        if key in by_title:
            break_seconds += parse_length(by_title[key]["length"])
    if len(break_songs) > 1:
        break_seconds += (len(break_songs) - 1) * TRANSITION_BUFFER_SECONDS

    # An acoustic break is measured by its songs (above), but a SILENT break
    # has no song bullets at all — so deriving break time purely from bullets
    # silently scored a "Silent (2 x 10 min)" gig as 0:00 of break and
    # under-reported the grand total by the full 20 minutes. Fall back to the
    # break count/length declared in the header's 'Breaks:' bullet.
    if break_seconds == 0:
        break_seconds = parse_declared_break_seconds(header_lines)

    total_songs = sum(len(s) for s in songs_by_section) + len(break_songs)
    target_str = f" (Target: {target_duration})" if target_duration else ""


    scheduled_titles = {s["title"] for songs in songs_by_section for s in songs}
    scheduled_titles |= {bs["title"] for bs in break_songs}
    all_scheduled = [s for songs in songs_by_section for s in songs] + break_songs

    # The final section's preserved extra_after ends with whatever blank
    # lines trailed the last '----' separator. Without trimming them first,
    # the append below stacks one more on every run and the gap before GIG
    # SUMMARY grows without bound (observed at 10 blank lines after repeated
    # edits). Normalize to exactly one.
    while out and not out[-1].strip():
        out.pop()

    # Floor sheet, rebuilt from the post-edit song list. Breaks are read back
    # out of each section's preserved extra_after so they stay interleaved in
    # performance order; a silent break contributes no bullets and is skipped.
    floor_blocks = []
    for sec, songs in zip(sections, songs_by_section):
        floor_blocks.append((sec["heading"], songs))
        brk = []
        brk_label = None
        for line in sec["extra_after"]:
            hm = BREAK_HEADING_RE.match(line.strip())
            if hm:
                brk_label = f"BREAK {hm.group(1)} (Acoustic)"
            bm = BREAK_BULLET_RE.match(line.strip())
            if bm:
                db = by_title.get(normalize_title(bm.group(1).strip()))
                if db:
                    brk.append({"title": bm.group(1).strip(), "key": db.get("key", ""),
                                "bpm": db.get("bpm"), "intro_notes": db.get("intro_notes", "")})
        if brk:
            floor_blocks.append((brk_label or "BREAK (Acoustic)", brk))

    # Song dicts here were parsed out of the printed table, which has no
    # floor_sheet_title, form_notes, starts or vampable column — resolve them from the database.
    def floor_title(song):
        db = by_title.get(normalize_title(song["title"])) or {}
        return (db.get("floor_sheet_title") or "").strip() or song["title"]

    def floor_form(song):
        db = by_title.get(normalize_title(song["title"])) or {}
        return (db.get("form_notes") or "").strip()

    def floor_starts(song):
        db = by_title.get(normalize_title(song["title"])) or {}
        return (db.get("starts") or "").strip()

    def floor_vampable(song):
        db = by_title.get(normalize_title(song["title"])) or {}
        return (db.get("vampable") or "").strip().lower() == "yes"

    out.append("")
    out.extend(render_floor_sheet_lines(floor_blocks, display_title=floor_title,
                                        form_notes=floor_form, starts=floor_starts,
                                        vampable=floor_vampable,
                                        missing=parse_missing_names(header_lines),
                                        subs=parse_header_subs(header_lines)))

    out.append("")
    martin_out, david_out = parse_missing(header_lines)
    out.extend(render_request_list_lines(all_songs, scheduled_titles, parse_gig_date(header_lines),
                                         martin_out, david_out, subs=parse_header_subs(header_lines),
                                         missing=parse_missing_names(header_lines)))

    stats = render_stats_lines(total_songs, total_music, total_trans, break_seconds, target_str, all_scheduled)
    i = out.index("<<STATS>>")
    out[i:i + 1] = stats

    return "\n".join(out).rstrip("\n") + "\n"


# A per-gig "no emergency cut" choice, recorded in the header so it survives
# every later revision. Without it, a set with no marked cut gets one
# recomputed on the next run (see sets_needing_recompute in main()), which
# would quietly undo the choice.
NO_CUT_BULLET = "- **Emergency Cut:** None for this gig"


def has_no_cut_bullet(header_lines):
    return any(l.strip() == NO_CUT_BULLET for l in header_lines)


def add_no_cut_bullet(header_lines):
    """Insert NO_CUT_BULLET after the Breaks bullet (or the last header
    bullet), once."""
    if has_no_cut_bullet(header_lines):
        return header_lines
    after = next((i for i, l in enumerate(header_lines) if l.startswith("- **Breaks:**")), None)
    if after is None:
        after = max((i for i, l in enumerate(header_lines) if l.startswith("- **")), default=None)
    if after is None:
        return header_lines
    header_lines.insert(after + 1, NO_CUT_BULLET)
    return header_lines


def upsert_playlist_bullet(header_lines):
    """Keep the '- **Playlists:**' header bullet current on a revised setlist.
    Replaces an existing line (ids change if the playlists are ever recreated)
    or inserts one after the Breaks bullet, so setlists written before the
    playlists existed gain the links on their next version. No playlists.json
    means no line, and an untouched header."""
    bullet = playlist_links_bullet()
    if not bullet:
        return header_lines
    for i, line in enumerate(header_lines):
        if line.startswith(PLAYLIST_BULLET_PREFIX):
            header_lines[i] = bullet
            return header_lines
    after = next((i for i, l in enumerate(header_lines)
                  if l.startswith("- **Breaks:**")), None)
    if after is None:  # no Breaks bullet: fall back to the last header bullet
        after = max((i for i, l in enumerate(header_lines) if l.startswith("- **")),
                    default=None)
    if after is None:
        return header_lines
    header_lines.insert(after + 1, bullet)
    return header_lines


def main():
    parser = argparse.ArgumentParser(description="Apply targeted song swaps/removals to an existing setlist")
    parser.add_argument("md_path", help="Path to the existing setlist .md file")
    parser.add_argument("--swap", nargs=2, action="append", default=[], metavar=("OLD", "NEW"),
                         help="Replace OLD with NEW in place (repeatable)")
    parser.add_argument("--remove", action="append", default=[],
                         help="Remove a song with no replacement (repeatable)")
    parser.add_argument("--add", nargs=2, action="append", default=[], metavar=("TITLE", "BEFORE"),
                         help="Insert TITLE immediately before an existing song BEFORE (repeatable)")
    parser.add_argument("--set-length", nargs=2, action="append", default=[], metavar=("TITLE", "LENGTH"),
                         help="Override a song's performed length (M:SS) for this instance only, e.g. a trimmed medley segue-in (repeatable)")
    parser.add_argument("--shade", nargs=3, action="append", default=[],
                        metavar=("FIRST", "LAST", "LABEL"),
                        help="Shade the run of songs from FIRST to LAST (inclusive) as one named block, in both the set table and the floor sheet (repeatable). Both endpoints must be in the same set.")
    parser.add_argument("--unshade", action="append", default=[], metavar="LABEL",
                        help="Remove a shaded block by its label (repeatable).")
    parser.add_argument("--tag", nargs=2, action="append", default=[], metavar=("TITLE", "LABEL"),
                        help="Print [LABEL] after TITLE on the set table and the floor sheet, e.g. "
                             "--tag Valerie 'Band Intros'. Per-gig; replaces any tag the song already has (repeatable).")
    parser.add_argument("--untag", action="append", default=[], metavar="TITLE",
                        help="Remove a song's title tag (repeatable).")
    parser.add_argument("--no-emergency-cut", action="store_true",
                        help="Drop every EMERGENCY CUT mark and stop picking one for this gig. "
                             "Recorded in the header, so later revisions keep it.")
    parser.add_argument("--refresh-intro-notes", action="store_true",
                         help="Overwrite every printed Intro cell, request list included, with the current songs_metadata.csv value. "
                              "Off by default: printed notes can carry gig-specific staging the database lacks "
                              "(e.g. 'last song of first set'), so each overwrite is printed for review.")
    args = parser.parse_args()

    # --set-length counts as an operation too: it's a real edit, and it's also
    # the only no-op-shaped way to force a full re-render of the regenerated
    # tail (floor sheet, gig summary) onto a setlist written before that
    # section existed — re-setting a song to the length it already has.
    if not (args.swap or args.remove or args.add or args.set_length or args.refresh_intro_notes
            or args.shade or args.unshade or args.tag or args.untag or args.no_emergency_cut):
        print("Error: nothing to do — pass at least one --swap, --remove, --add, --set-length, --shade, --unshade, --tag, --untag, --no-emergency-cut, or --refresh-intro-notes", file=sys.stderr)
        sys.exit(1)

    md_path = args.md_path
    csv_path = os.path.join(SCRIPT_DIR, "..", "songs_metadata.csv")

    by_title, all_songs = load_song_db(csv_path)
    header_lines, sections, target_duration = parse_md(md_path)
    martin_out, david_out = parse_missing(header_lines)

    # Cues already printed for this gig, read before anything moves.
    # --refresh-intro-notes means "use the database's", so it keeps none.
    old_rows = [row for sec in sections for row in sec["rows"]]
    keep = not args.refresh_intro_notes
    request_cues = parse_request_cues(md_path) if keep else {}
    set_cues = {normalize_title(r["title"]): r["intro_notes"] for r in old_rows} if keep else {}

    def cue_for(song):
        return gig_cue(song, request_cues, set_cues, parse_missing_names(header_lines),
                       parse_header_subs(header_lines))

    apply_ops(sections, [tuple(s) for s in args.swap], args.remove, [tuple(a) for a in args.add],
              by_title, martin_out, david_out, parse_missing_names(header_lines))
    for sec in sections:
        for row in sec["rows"]:
            if not any(row is old for old in old_rows):
                row["intro_notes"] = cue_for(row)
    check_no_duplicates(sections)
    check_seasons(sections, by_title, header_lines)
    enrich_static_fields(sections, by_title)
    if args.refresh_intro_notes:
        refresh_intro_notes(sections, by_title)
    # After any swap or refresh, so a cue fresh from the database ("JJ starts")
    # names the sub too, and before the absent-member check reads the cues.
    subs = parse_header_subs(header_lines)
    for sec in sections:
        for row in sec["rows"]:
            row["intro_notes"] = apply_subs(row["intro_notes"], subs)
    apply_length_overrides(sections, [tuple(s) for s in args.set_length])

    # Shading runs last, against the post-edit running order: a --shade range
    # given alongside a reorder means the order the band will actually read.
    for label in args.unshade:
        hits = 0
        for sec in sections:
            for song in sec["rows"]:
                if (song.get("shade") or "").strip().lower() == label.strip().lower():
                    song["shade"] = None
                    hits += 1
        if not hits:
            print(f"Error: --unshade label not found in setlist: {label!r}", file=sys.stderr)
            sys.exit(1)
    for first_t, last_t, label in args.shade:
        for sec in sections:
            try:
                assign_shade_block(sec["rows"], first_t, last_t, label)
                break
            except ValueError as e:
                if "reversed" in str(e):
                    print(f"Error: {e}", file=sys.stderr)
                    sys.exit(1)
        else:
            print(f"Error: --shade endpoints {first_t!r}/{last_t!r} are not both in one section",
                  file=sys.stderr)
            sys.exit(1)

    for title, label in [(t, l) for t, l in args.tag] + [(t, None) for t in args.untag]:
        row = next((r for sec in sections for r in sec["rows"]
                    if normalize_title(r["title"]) == normalize_title(title)), None)
        if row is None:
            flag = "--tag" if label else "--untag"
            print(f"Error: {flag} song not found in setlist: {title!r}", file=sys.stderr)
            sys.exit(1)
        row["tag"] = label.strip().strip("[]").strip() if label else None

    songs_by_section = [sec["rows"] for sec in sections]

    # EMERGENCY CUT selection is independent of reordering: a --swap/--remove/
    # --add that doesn't touch the currently-marked song (including a plain
    # reorder via --remove + --add of some other title) must leave the mark
    # exactly where it is — including a hand-picked override in the source
    # .md that doesn't match what tag_emergency_cuts() would have picked.
    # Only recompute (same selection logic build_setlist.py uses, over the
    # whole non-archived song database's segue chains) when the previously
    # marked song is no longer present post-edit — swapped out, removed, or
    # this is an older file that never had a mark — so the setlist is never
    # left without a cut candidate. Checked per SET, not globally: each set
    # carries its own independent cut candidate, so one set losing its mark
    # must not force a recompute (and thus overwrite a hand-picked override)
    # in an unrelated set that still has one.
    main_set_indices = [i for i, sec in enumerate(sections) if sec["heading"].upper().startswith("SET")]
    main_sets_songs = [songs_by_section[i] for i in main_set_indices]
    if args.no_emergency_cut:
        header_lines = add_no_cut_bullet(header_lines)
    no_cut = has_no_cut_bullet(header_lines)
    if no_cut:
        for songs in main_sets_songs:
            for song in songs:
                song["emergency_cut"] = False
    sets_needing_recompute = [] if no_cut else [
        local_idx for local_idx, songs in enumerate(main_sets_songs)
        if not any(song.get("emergency_cut", False) for song in songs)
    ]
    if sets_needing_recompute:
        non_archived = [s for s in all_songs if s.get("archived", "No") != "Yes"]
        segue_groups = get_segue_groups(non_archived)
        tagged = tag_emergency_cuts(main_sets_songs, segue_groups)
        for local_idx in sets_needing_recompute:
            songs_by_section[main_set_indices[local_idx]] = tagged[local_idx]

    missing_names = parse_missing_names(header_lines)
    labeled_sections = [(sections[i]["heading"], songs_by_section[i]) for i in range(len(sections))]
    energy_drops = check_energy_flow(labeled_sections)
    absent_flags = check_absent_member_notes(
        [s for songs in songs_by_section for s in songs], missing_names)
    header_lines = upsert_playlist_bullet(header_lines)
    row_updates = {
        "Pacing Flow": format_pacing_flow_status(energy_drops),
        "Absent-Member Note Check": format_absent_member_status(absent_flags, missing_names),
    }
    if len(main_set_indices) > 1:
        row_updates[SET_VOCAL_BALANCE_ROW] = format_set_vocal_balance(
            [songs_by_section[i] for i in main_set_indices], vocal_targets(martin_out, david_out))
    header_lines = upsert_constraint_rows(header_lines, row_updates)

    break_songs = extract_break_songs(sections)
    request_songs = [{**s, "intro_notes": cue_for(s)} for s in all_songs]
    md_content = render_md(header_lines, sections, songs_by_section, request_songs, by_title, break_songs, target_duration)

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"✅ Saved markdown  → {os.path.abspath(md_path)}", file=sys.stderr)

    # Check the finished setlist against the band's rules (check_setlist.py)
    # and say what's wrong. Never blocks the write: the band can knowingly
    # override a rule, and the output is how they find out they have.
    # Imported here, not at the top: check_setlist imports this module.
    import check_setlist
    check_setlist.report(md_path)

    pdf_path = None
    try:
        import render_pdf
        pdf_path = render_pdf.render(md_path)
        print(f"✅ Saved PDF       → {pdf_path}", file=sys.stderr)
    except Exception as e:
        print(f"⚠️  PDF generation skipped ({e})", file=sys.stderr)

    if pdf_path:
        sync_pdf_to_drive(pdf_path)


if __name__ == "__main__":
    main()
