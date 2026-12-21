#!/usr/bin/env python3
import csv
import json
import os
import sys
import random
import re
import argparse
import html
import io
import shutil
import subprocess
from datetime import datetime
from math import ceil

def parse_length(length_str):
    if not length_str:
        return 0
    clean = re.sub(r'[^\d:]', '', length_str)
    if ":" in clean:
        parts = clean.split(":")
        try:
            return int(parts[0]) * 60 + int(parts[1])
        except ValueError:
            return 0
    else:
        try:
            return int(clean) * 60
        except ValueError:
            return 0

def format_length(seconds):
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"

# Wall-clock slack budgeted between two adjacent songs: count-in, tuning, a
# word to the crowd, someone swapping a guitar. Every duration figure in this
# script and in apply_substitution.py derives from this one number, so the
# solver's packing and the printed totals can never drift apart.
#
# Raised 30s -> 60s after the 2026-08-28 Empire gig, where each set ran ~5
# minutes long against a 30s/song plan. Those sets carried 11-12 transitions,
# so the miss was ~26s per song change: 30s covered a clean segue but not a
# normal stop-and-restart. 60s reproduces the ~5:30-6:00 per set that was
# actually being spent.
TRANSITION_BUFFER_SECONDS = 60


def format_transition_buffer_label():
    """Human label for the stats bullet, e.g. '60s/song'."""
    return f"{TRANSITION_BUFFER_SECONDS}s/song"


def cut_without(song, martin_out=False, david_out=False, missing=()):
    """True if `song` can't be played with this lineup, per its
    substitution_notes. Any note that names a missing member and says "Cut
    song" counts — not only the "If David is out: Cut song" form. Ventura
    Highway's note is "Requires Martin, David AND JJ ... Cut song if any of
    them is out", which the narrower startswith() test every caller used to
    have missed, so it was scheduled at Local Bar & Grill with Martin out.

    `missing` names anyone else who is out (JJ, Debo, Alex). A sub doesn't
    rescue a "Cut song": that note means nobody can cover the part."""
    notes = song.get("substitution_notes", "") or ""
    if "cut song" not in notes.lower():
        return False
    out = set(missing) | ({"Martin"} if martin_out else set()) | ({"David"} if david_out else set())
    return any(re.search(rf"\b{re.escape(name)}\b", notes) for name in out)


def parse_covering_vocalist(notes, default):
    """Extract the per-song covering lead vocalist from substitution_notes.

    Notes like "If Martin is out: Lauren sings lead vocals." let a specific
    song override the band's default covering singer (e.g. Born to Run goes
    to Lauren instead of the usual David-covers-Martin rule) without any
    per-title logic in this script — just an edit to the CSV.
    """
    m = re.search(r"(\w+) sings lead vocals", notes)
    return m.group(1) if m else default

def get_segue_groups(songs):
    """Every segue chain in the database, as lists of titles. A cell may hold
    several chains separated by "|": Valerie can follow Superstition or
    Maneater. Those are alternatives, so chains can share a song; use
    pick_segue_groups() to settle on one per setlist."""
    groups = []
    for s in songs:
        for rule in (s.get("order_rules") or "None").split("|"):
            rule = rule.strip()
            if not rule or rule == "None":
                continue
            group = []
            for p in (p.strip() for p in rule.split("->")):
                if p.startswith("SEGUE "):
                    p = p[6:]
                group.append(p)
            if group not in groups:
                groups.append(group)
    return groups


def pick_segue_groups(groups, available_titles):
    """The chains one setlist will use: those whose songs are all available,
    with one chosen at random wherever alternatives share a song (otherwise
    the shared song would be scheduled once per chain).

    A chain missing a song is optional: what's left of it (Miss You ->
    Reeling in the Years -> Don't Stop, when Funkytown isn't in the yacht
    pool) stays together about half the time, and is otherwise split up."""
    available = {t.lower() for t in available_titles}
    whole, partial = [], []
    for g in groups:
        runs = [[]]
        for t in g:
            if t.lower() in available:
                runs[-1].append(t)
            else:
                runs.append([])
        if len(runs) == 1:
            whole.append(g)
        else:
            partial += [r for r in runs if len(r) > 1 and random.random() < 0.5]
    random.shuffle(whole)
    picked, used = [], set()
    for g in whole + partial:
        titles = {t.lower() for t in g}
        if not titles & used:
            picked.append(g)
            used |= titles
    return picked

# Seasonal songs: songs_metadata.csv's `seasonal` column names the season a
# song belongs to, and a song with one is only scheduled for a gig dated
# inside it. Blank (the normal case) means any time of year. Thriller is the
# first: the band only plays it in October.
#
# A season name that isn't in this table is treated as never in season, so a
# typo in the CSV keeps the song out of every setlist (loudly, via the
# warning) rather than letting it play all year.
SEASON_MONTHS = {
    "Halloween": {10},
}


def in_season(song, gig_date):
    """True if `song` may be scheduled for a gig on `gig_date` ('YYYY-MM-DD',
    or None when the build has no --date). A seasonal song needs a date to
    place it: with no date it stays out."""
    season = str(song.get("seasonal") or "").strip()
    if not season:
        return True
    months = SEASON_MONTHS.get(season)
    if months is None:
        print(f"⚠️  Unknown season {season!r} for {song.get('title')!r} — left out. "
              f"Known seasons: {', '.join(sorted(SEASON_MONTHS))}", file=sys.stderr)
        return False
    m = re.match(r"\d{4}-(\d{2})-\d{2}$", str(gig_date or ""))
    return bool(m) and int(m.group(1)) in months


def check_absent_member_notes(song_list, missing_names):
    """Flag songs whose printed intro_notes still name an absent band
    member (e.g. 'David starts w/ marimba' when David is out) — a stage
    cue the vocal/instrument substitution logic doesn't touch, since that
    only reassigns the lead_vocals/backup_vocals/instrument columns, not
    free-text notes. Only scans main-set/encore songs, since acoustic break
    bullets don't print intro_notes at all. Returns
    [(title, absent_name, intro_notes), ...]."""
    if not missing_names:
        return []
    name_res = [(name, re.compile(rf"\b{re.escape(name)}\b")) for name in missing_names]
    flagged = []
    for song in song_list:
        notes = song.get("intro_notes", "") or ""
        for name, rx in name_res:
            if rx.search(notes):
                flagged.append((song["title"], name, notes))
    return flagged

def _plain(text):
    """Strip inline emphasis markers so a printed note can be quoted inside
    other prose. Intro notes may legitimately carry markup — a bold
    "[Vamp]"-style tag, for instance — and re-emitting that inside a
    constraints-table sentence renders as bold mid-sentence, drawing the eye
    to the tag rather than to what the constraint is actually reporting."""
    return re.sub(r"\*{1,3}(.+?)\*{1,3}", r"\1", text or "")


def format_absent_member_status(flags, missing_names=None):
    """The constraints row that says who is not playing tonight, and whether
    any printed intro cue still refers to them.

    Absences were once spelled out in a [!WARNING] callout under the header
    (who covers which vocal part, which songs got cut). That callout is gone:
    it and the header block together pushed the first page onto a second
    sheet, and the per-song truth was already carried elsewhere anyway — the
    Lead Vocal column prints "Lauren (for David)" on a covered song, and a
    song cut for an absent member simply isn't in the table. So the roster
    half of that callout lives here, on a row that already existed."""
    who = f"{', '.join(missing_names)} out" if missing_names else "full band"
    if not flags:
        return f"✅ Satisfied ({who})"
    detail = "; ".join(f'*{title}* mentions {name} ("{_plain(notes)}")' for title, name, notes in flags)
    return f"⚠️ {who} — {len(flags)} stale reference(s): {detail}"

def check_energy_flow(labeled_song_lists):
    """labeled_song_lists: [(label, [song, ...]), ...] — one entry per
    Set/Encores section. Flags every adjacent pair within a section where a
    High-energy song is immediately followed by a Low-energy one — an
    abrupt loss of momentum the BPM-only V-shape pacing doesn't catch,
    worth extra scrutiny near a set's start or end. Returns
    [(label, position, title_a, title_b), ...] where position is 1-based,
    naming song_a (the one ending High)."""
    drops = []
    for label, songs in labeled_song_lists:
        for i in range(len(songs) - 1):
            cur, nxt = songs[i], songs[i + 1]
            if cur.get("end_energy") == "High" and nxt.get("start_energy") == "Low":
                drops.append((label, i + 1, cur["title"], nxt["title"]))
    return drops

def format_pacing_flow_status(drops):
    if not drops:
        return "✅ Satisfied (No High→Low energy drops)"
    detail = "; ".join(f"{a} → {b} (#{i}→#{i+1}, {label})" for label, i, a, b in drops)
    return f"⚠️ {len(drops)} energy drop(s): {detail}"

class Item:
    def __init__(self, songs_list):
        self.songs = songs_list
        self.titles = [s["title"] for s in songs_list]
        
        total_seconds = sum(parse_length(s["length"]) for s in songs_list)
        if len(songs_list) > 1:
            total_seconds += (len(songs_list) - 1) * TRANSITION_BUFFER_SECONDS
        self.duration_seconds = total_seconds
        
        self.vocals_sequence = [s["lead_vocals"] for s in songs_list]
        self.opener = songs_list[0]["opener"]
        self.closer = songs_list[-1]["closer"]
        # Songs with no confirmed BPM (None) are excluded from the average
        # rather than counted as 0, which would skew the pacing sort.
        known_bpms = [s["bpm"] for s in songs_list if s["bpm"] is not None]
        self.bpm = sum(known_bpms) / len(known_bpms) if known_bpms else 0
        
        prio_map = {"2026-05": 2, "2026-03": 1, "2026-01": 0}
        self.priority = max(prio_map.get(s.get("date_added", "2026-01"), 0) for s in songs_list)
        
    def __repr__(self):
        return f"Item({self.titles})"

def make_v_shape(items):
    sorted_items = sorted(items, key=lambda it: it.bpm, reverse=True)
    left = []
    right = []
    for idx, item in enumerate(sorted_items):
        if idx % 2 == 0:
            left.append(item)
        else:
            right.append(item)
    return left + list(reversed(right))

def select_acoustic_pool_songs(candidates, count, target_vocalists):
    """Pick `count` songs from the acoustic-eligible `candidates` for the
    gig's acoustic breaks.

    Goal: cover as many distinct `target_vocalists` (present vocalists with
    at least one eligible acoustic-pool lead song) as possible, so each
    singer gets a moment in the acoustic set — rather than the old
    stage-overlap-avoidance approach. Remaining slots are filled from
    whatever's left. Returns (chosen_songs, covered_vocalists).
    """
    if count <= 0 or not candidates:
        return [], set()

    chosen = []
    chosen_titles = set()
    covered = set()

    for vocalist in target_vocalists:
        if len(chosen) >= count:
            break
        options = [s for s in candidates if s["lead_vocals"] == vocalist and s["title"] not in chosen_titles]
        if not options:
            continue
        pick = options[0]
        chosen.append(pick)
        chosen_titles.add(pick["title"])
        covered.add(vocalist)

    remaining = [s for s in candidates if s["title"] not in chosen_titles]
    for s in remaining:
        if len(chosen) >= count:
            break
        chosen.append(s)
        chosen_titles.add(s["title"])

    random.shuffle(chosen)
    return chosen[:count], covered


def pair_up(songs):
    """Group a flat song list into consecutive pairs, dropping a trailing
    unpaired song (e.g. only 3 acoustic candidates were available for a
    2-break gig that needs 4) rather than crashing on it downstream."""
    return [songs[i:i + 2] for i in range(0, len(songs) - len(songs) % 2, 2)]


SUMMARY_PAGE_HEADING = "## GIG SUMMARY"
FLOOR_SHEET_HEADING = "## FLOOR SHEET"

# Local Google Drive Desktop mount. Overridable so a non-default mount (or a
# test dir) works without editing code.
SHARED_DRIVE_DIR = os.path.expanduser(
    os.environ.get("WW_SETLISTS_DIR", "~/Google Drive/Shared Drives/Wannabe Weekenders/Setlists"))

# An rclone destination like 'wwdrive:Setlists'. Set this (with rclone
# configured) to publish without a mounted Drive — the cloud path. See
# SKILL.md's "Publishing from a cloud session" section.
RCLONE_REMOTE = os.environ.get("WW_DRIVE_REMOTE", "").rstrip("/")

# Short labels for the canonical playlists, in the order they're listed on a
# setlist. Keys match playlists.json, written by scripts/sync_playlists.py.
PLAYLIST_LABELS = [("active", "Active"), ("in_progress", "In Progress"), ("archived", "Archived")]
PLAYLISTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "playlists.json")
PLAYLIST_BULLET_PREFIX = "- **Playlists:**"


def playlist_links_bullet(path=PLAYLISTS_PATH):
    """The '- **Playlists:** ...' header bullet, or None if the playlists have
    never been synced. Read from playlists.json rather than hardcoded so the
    links can't drift from what sync_playlists.py actually created; a missing
    or unreadable file just omits the line instead of failing a setlist build."""
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    links = [f"[{label}]({state[key]['url']})"
             for key, label in PLAYLIST_LABELS
             if isinstance(state.get(key), dict) and state[key].get("url")]
    if not links:
        return None
    return f"{PLAYLIST_BULLET_PREFIX} " + " · ".join(links)


# 'YYYY-MM-DD Venue v13.pdf' -> ('YYYY-MM-DD Venue', '13')
VERSIONED_PDF_RE = re.compile(r"^(?P<stem>.+) v(?P<n>\d+)\.pdf$")


def _rclone(*args):
    """Run an rclone subcommand, returning stdout. Raises on failure."""
    res = subprocess.run(["rclone", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip().splitlines()[-1] if (res.stderr or res.stdout).strip() else f"rclone exited {res.returncode}")
    return res.stdout


def _pick_drive_backend(shared_dir):
    """Choose how to publish: rclone (works headless, no mounted Drive) if
    WW_DRIVE_REMOTE is set and the binary is present, otherwise the local
    Drive Desktop mount. Returns (kind, target) or None when neither is
    usable — the caller must then say so loudly rather than pretend."""
    if RCLONE_REMOTE:
        if shutil.which("rclone"):
            return ("rclone", RCLONE_REMOTE)
        print("⚠️  WW_DRIVE_REMOTE is set but rclone is not on PATH.", file=sys.stderr)
    if os.path.isdir(shared_dir):
        return ("fs", shared_dir)
    return None


def sync_pdf_to_drive(pdf_path, shared_dir=None):
    """Publish a rendered setlist PDF to the band's shared Drive folder.

    Numbered versions are archived in a per-gig subfolder named for the gig
    ('2026-08-22 The Can Bar/'), and the newest one is *also* copied to the
    folder root under the unversioned name ('2026-08-22 The Can Bar.pdf') as
    the single canonical copy the band prints from. That way nobody has to
    work out which vN is current, but the full history stays one click away.
    An unversioned filename just lands at the root.

    Publishes over rclone when configured (so a cloud session with no mounted
    Drive can still publish) and over the local mount otherwise. Returns True
    on success. Failures warn rather than raise — but a run with no usable
    target says so explicitly instead of looking like it succeeded.
    """
    name = os.path.basename(pdf_path)
    backend = _pick_drive_backend(shared_dir or SHARED_DRIVE_DIR)
    if backend is None:
        print(f"⚠️  NOT PUBLISHED: {name} — no Google Drive target available.", file=sys.stderr)
        print("    Mount Google Drive Desktop, or set WW_DRIVE_REMOTE to an rclone remote "
              "(e.g. 'wwdrive:Setlists') with rclone configured.", file=sys.stderr)
        return False

    kind, target = backend
    m = VERSIONED_PDF_RE.match(name)
    try:
        if not m:
            if kind == "rclone":
                _rclone("copyto", pdf_path, f"{target}/{name}")
            else:
                shutil.copy2(pdf_path, os.path.join(target, name))
            print(f"✅ Synced to Drive → {name}", file=sys.stderr)
            return True

        stem, n = m.group("stem"), int(m.group("n"))
        if kind == "rclone":
            _rclone("copyto", pdf_path, f"{target}/{stem}/{name}")
            archived = _rclone("lsf", f"{target}/{stem}/").splitlines()
        else:
            version_dir = os.path.join(target, stem)
            os.makedirs(version_dir, exist_ok=True)
            shutil.copy2(pdf_path, os.path.join(version_dir, name))
            archived = os.listdir(version_dir)
        print(f"✅ Archived to Drive → {os.path.join(stem, name)}", file=sys.stderr)

        # The canonical copy must always be the newest version. Re-rendering an
        # older one (to fix a typo in a superseded file, say) archives it but
        # must not quietly demote what the band prints from.
        highest = max([n] + [int(vm.group("n")) for f in archived
                             if (vm := VERSIONED_PDF_RE.match(f.strip("/")))])
        if n == highest:
            if kind == "rclone":
                _rclone("copyto", pdf_path, f"{target}/{stem}.pdf")
            else:
                shutil.copy2(pdf_path, os.path.join(target, f"{stem}.pdf"))
            print(f"✅ Canonical copy    → {stem}.pdf (now v{n})", file=sys.stderr)
        else:
            print(f"↩️  Canonical left at v{highest} — v{n} is not the newest version", file=sys.stderr)
        return True
    except Exception as e:
        print(f"⚠️  Drive sync skipped for {name} ({e})", file=sys.stderr)
        return False


# The run-of-show numbers live at the bottom of the FIRST page, under the
# constraints table, as two lines whose bold labels are how
# apply_substitution.py finds and replaces them on every revision (the rest of
# the header block is preserved verbatim, so stale stats would otherwise stick).
STATS_TOTALS_PREFIX = "**Totals:**"
STATS_VOCALS_PREFIX = "**Lead vocals:**"
# Where build_setlist.py drops the stats while writing the header, before the
# numbers exist; swapped for render_stats_lines() once the sets are counted.
STATS_PLACEHOLDER = "<!--stats-->"
REQUEST_LIST_HEADING = "## REQUEST LIST"


def render_stats_lines(total_songs, music_s, trans_s, break_s, target_str, scheduled_songs):
    """Two lines for the foot of the first page: the run of show, and who
    sings lead how often. Consecutive lines, so they render as one compact
    paragraph (render_pdf.py's nl2br breaks them). `target_str` is ' (Target:
    M:SS)' or '' — kept in that exact form because apply_substitution.py's
    parse_md() reads the target back out of it."""
    grand = music_s + trans_s + break_s
    parts = [f"{total_songs} songs", f"{format_length(music_s)} music",
             f"{format_length(trans_s)} transitions ({format_transition_buffer_label()})"]
    if break_s:
        parts.append(f"{format_length(break_s)} break")
    totals = f"{STATS_TOTALS_PREFIX} " + " · ".join(parts) + f" · **{format_length(grand)} total**{target_str}"

    counts = {}
    for song in scheduled_songs:
        counts[song["lead_vocals"]] = counts.get(song["lead_vocals"], 0) + 1
    n = len(scheduled_songs) or 1
    vocals = f"{STATS_VOCALS_PREFIX} " + " · ".join(
        f"{v} {c} ({c / n:.0%})" for v, c in sorted(counts.items(), key=lambda kv: -kv[1]))
    return [totals, vocals]


def is_stats_line(line):
    return line.startswith(STATS_TOTALS_PREFIX) or line.startswith(STATS_VOCALS_PREFIX)


# "JJ (Paul subbing on guitar)" in the header's Missing line. The one place a
# sub is recorded; every printed name is derived from it.
_SUB_ENTRY = re.compile(r"([\w'-]+)\s*\(\s*([\w'-]+(?: [\w'-]+)*?)\s+subbing\b", re.I)


# Who can be out with a sub, in the order the Missing line lists them, and the
# part the sub plays. Lauren and Jon aren't here: nothing in the solver can
# replace a whole set of their leads.
SUB_PARTS = {"Martin": "guitar", "David": "keys", "JJ": "guitar", "Debo": "bass", "Alex": "drums"}


def format_missing_field(missing_names, subs=None):
    """The header's Missing line: 'David, JJ (Paul subbing on guitar)'.
    The inverse of parse_subs()."""
    subs = subs or {}
    return ", ".join(f"{n} ({subs[n]} subbing on {SUB_PARTS[n]})" if n in subs else n
                     for n in missing_names) or "None"


def parse_subs(missing_field):
    """{'JJ': 'Paul'} from 'David, JJ (Paul subbing on guitar)'. A member
    listed without a sub (David here) isn't in the result."""
    return {m.group(1): m.group(2) for m in _SUB_ENTRY.finditer(missing_field or "")}


def apply_subs(text, subs):
    """Print the sub's name wherever a label or cue names the member they're
    covering: 'JJ starts' -> 'Paul starts', 'Debo + Alex' -> 'Paul + Alex'.
    One pass, so one swap can't feed another."""
    if not text or not subs:
        return text
    names = "|".join(re.escape(n) for n in subs)
    return re.sub(rf"\b({names})\b", lambda m: subs[m.group(1)], text)


def pick_starter(starts, missing=(), subs=None):
    """Who the floor sheet's [Name] prefix prints. 'David or Jon' takes the
    first option whose people are all at the gig, then the first a sub makes
    playable (under the sub's name). '' when nobody named will be there."""
    subs = subs or {}
    options = [w.strip() for w in (starts or "").split(" or ") if w.strip()]
    names = lambda who, people: any(re.search(rf"\b{re.escape(p)}\b", who) for p in people)
    uncovered = [m for m in missing if m not in subs]
    for absent in (list(missing) + list(subs), uncovered):
        for who in options:
            if not names(who, absent):
                return apply_subs(who, subs)
    return ""


def render_request_list_lines(all_songs, scheduled_titles, gig_date=None, martin_out=False, david_out=False,
                              subs=None, missing=()):
    """The last page: one flat table of every song the band could play on
    request — gig-ready, not archived, not on tonight's setlist, in season
    for the gig date (SEASON_MONTHS), and playable with tonight's lineup
    (cut_without). Alphabetical, numbered 1..N.

    Columns are REQUEST_TABLE_COLUMNS: only what it takes to start a song on
    the spot (key, BPM, intro cue). render_pdf.py sets it compact.

    `subs` ({'JJ': 'Paul'}, see parse_subs) puts the sub's name in any cue
    that names the member they cover. `missing` is everyone who's out, so a
    song cut without JJ isn't offered either."""
    scheduled_lower = {t.lower() for t in scheduled_titles}
    songs = sorted(
        (s for s in all_songs
         if s.get("gig_ready") == "Yes" and s.get("archived") != "Yes"
         and s["title"].lower() not in scheduled_lower and in_season(s, gig_date)
         and not cut_without(s, martin_out, david_out, missing)),
        key=lambda s: s["title"].lower())

    # The database files "The" bands as "Black Pumas, The" so they sort by
    # name; a page read on stage wants the name the way people say it.
    def spoken(artist):
        return "The " + artist[:-5] if artist.endswith(", The") else artist

    lines = [REQUEST_LIST_HEADING, "",
             f"*Gig-ready songs not on tonight's setlist — {len(songs)} to take requests from.*", "",
             "| " + " | ".join(REQUEST_TABLE_COLUMNS) + " |",
             "|" + "|".join(["---"] * len(REQUEST_TABLE_COLUMNS)) + "|"]
    for n, song in enumerate(songs, 1):
        bpm = "" if song.get("bpm") in (None, "") else song["bpm"]
        cells = [str(n), f"**{song['title']}**", spoken(song["artist"]), song.get("key", ""), str(bpm),
                 apply_subs(song.get("intro_notes", ""), subs)]
        lines.append("| " + " | ".join(cells) + " |")
    if not songs:
        lines.append("*Everything gig-ready is already on the setlist.*")
    return lines


# Words that mean a cue already says how the song starts, so it needs no
# "intro" label: it names the intro itself, it's a segue in from the last
# song, someone starts it ("Jon starts"), or someone counts it in ("Alex
# counts us in"). Not "counted": in "3 guitars, counted off by David" the
# lead phrase is still a bare instrument that wants the label.
_CUE_NEEDS_NO_LABEL = re.compile(r"\b(intro|segue|starts?|counts?|tbd)\b", re.I)
# The cue's lead phrase ends at the first of these; what follows is staging
# ("— welcome message"), detail ("(4 on the floor)") or a second instruction.
_CUE_PHRASE_END = re.compile(r" — |, |\. | \(")


def floor_intro_cue(intro):
    """The intro cue as the floor sheet prints it: 'intro' after its lead
    phrase, so a bare 'Guitar' reads as 'Guitar intro' rather than an
    instruction nobody can place. Inserted before any staging or detail that
    follows ('Bass intro — stage banter, thank yous'), and skipped for a cue
    that already says how the song starts ('Keys intro', 'SEGUE Piano',
    'Jon starts', 'TBD'). Floor sheet only: the set tables print the cue
    under a column headed Intro, so it's already clear there."""
    if not intro or _CUE_NEEDS_NO_LABEL.search(intro):
        return intro
    m = _CUE_PHRASE_END.search(intro)
    cut = m.start() if m else len(intro)
    return intro[:cut] + " intro" + intro[cut:]


def render_floor_sheet_lines(blocks, display_title=None, form_notes=None, starts=None, missing=(),
                             vampable=None, subs=None):
    """A single large-font page of the whole running order, meant to be torn
    off and taped to the stage floor — read at a glance from standing height,
    not studied. Deliberately carries only what's useful mid-song-change:
    number, title, key, BPM, the intro cue, and an `[X]` on the set's
    emergency cut. No lead/backup vocals, no energy or dance marks, no emoji
    — everything else the main set tables carry stays there, because each
    extra field costs font size, and font size is the entire point of this
    page. The `[X]` earns its place because dropping a song is a decision
    made mid-set, looking down at this page, not back at the set tables.

    Rendered as plain paragraphs rather than a table on purpose: the PDF
    lays this section out in CSS columns (see render_pdf.py's .floor-sheet
    rules), and a table can't flow across a column break the way paragraphs
    can. The three text tiers map onto markup the renderer styles by size —
    **bold** is the title (largest), plain text is key/BPM, *italic* is the
    intro cue (smallest) — so don't "tidy" the emphasis away.

    `blocks` is an ordered [(label, songs)] list so breaks stay interleaved
    in performance order rather than being lumped at the end; a block with
    no songs (a silent break) is skipped entirely.

    `display_title` resolves the name to PRINT for a song, which is not
    always its real title: a title too long for the column wraps onto a
    second line and costs a slot, so songs_metadata.csv has a
    `floor_sheet_title` column holding a short form for those (see
    "Abbreviating a long title" in SKILL.md). It defaults to reading that
    column off the song dict, which is right when songs came from the CSV;
    apply_substitution.py passes its own resolver, because its song dicts
    were parsed back out of the printed .md table and carry only what that
    table prints.

    `form_notes` resolves a song's optional form line — its structure in
    shorthand ("V C V C · Gtr solo (M) · ..."), from songs_metadata.csv's
    `form_notes` column — printed as a fourth, smallest tier under the intro
    cue. Same resolver arrangement as `display_title`. The line is wrapped in
    <span class="form">, which is what lets render_pdf.py drop every form
    line again if they would push this page onto a second one.

    `starts` resolves who starts a song, from songs_metadata.csv's `starts`
    column, printed as a small [Name] before the song's number. Same resolver
    arrangement as `display_title`. "David or Jon" prints the first of them not
    in `missing`. A song with no value prints no prefix, and neither does one
    naming only someone in `missing` with no sub, who won't be there to start it.

    `subs` ({'JJ': 'Paul'}, see parse_subs) is who covers for whom: the
    prefix, intro cue and form line all print the sub's name instead.

    `vampable` says whether a song's intro can be vamped (looped while the
    band talks or waits), from songs_metadata.csv's `vampable` column ("Yes").
    A vampable song prints an asterisk after its title, explained in the
    legend. Same resolver arrangement as `display_title`.

    This page is REGENERATED from the final song list on every revision, the
    same as the GIG SUMMARY page — never hand-edit it in the .md, since
    apply_substitution.py truncates and rebuilds it (see TRAILING_HEADINGS).
    """
    if display_title is None:
        display_title = lambda song: (song.get("floor_sheet_title") or "").strip() or song["title"]
    if form_notes is None:
        form_notes = lambda song: (song.get("form_notes") or "").strip()
    if starts is None:
        starts = lambda song: (song.get("starts") or "").strip()
    if vampable is None:
        vampable = lambda song: (song.get("vampable") or "").strip().lower() == "yes"
    lines = [FLOOR_SHEET_HEADING, ""]
    # Legend, only when something is actually marked. This page gets torn off
    # and read on its own, away from the set tables that spell out the 🛑
    # EMERGENCY CUT convention, so [X] needs to say what it means here.
    # The asterisk gets the same treatment: one line, only when it's used.
    all_songs = [song for _, songs in blocks for song in songs]
    legend = []
    if any(song.get("emergency_cut") for song in all_songs):
        legend.append("[X] = emergency cut — drop this one first if running long.")
    if any(vampable(song) for song in all_songs):
        legend.append("\\* = vampable intro.")
    if legend:
        lines.append("*" + " ".join(legend) + "*")
        lines.append("")
    for label, songs in blocks:
        if not songs:
            continue
        lines.append(f"### {label}")
        lines.append("")
        for idx, song in enumerate(songs, 1):
            key = str(song.get("key") or "").strip() or "-"
            bpm = song.get("bpm")
            bpm_str = str(bpm).strip() if bpm not in (None, "") else "-"
            intro = apply_subs(str(song.get("intro_notes") or "").strip(), subs)
            # Key/BPM stay in the small tier. Folding them into the bold with
            # the title reads better in isolation but costs ~2pt of title size
            # to still fit one page, and the title is what actually gets read
            # from standing height — so the title keeps the budget.
            cut = " [X]" if song.get("emergency_cut") else ""
            tag = f" [{song['tag']}]" if song.get("tag") else ""
            # Escaped, or markdown would read it as emphasis inside the bold.
            vamp = "\\*" if vampable(song) else ""
            # Shaded blocks carry the same <!--shade:LABEL--> marker the set
            # tables use, so render_pdf.py shades this page off one rule. No
            # visible label here: the block name is already printed once in
            # the set table, and every character on this page costs type size.
            who = pick_starter(starts(song), missing, subs)
            # The space stays inside the span, at the prefix's size: a title-
            # sized one costs enough width to wrap a long title.
            prefix = f'<span class="starter">[{html.escape(who, quote=False)}] </span>' if who else ""
            line = f"**{prefix}{idx}. {display_title(song)}{vamp}{tag}{cut}** {key} · {bpm_str}"
            if intro:
                # Explicit <em>, not *...*: an intro note can itself carry
                # markup (a bold "[Vamp]"-style tag), and "***[Vamp]***" —
                # what a bold-only note collapses to — parses as a TOP-LEVEL
                # <strong>, which would inherit the title tier's display:block
                # and print the tag as a full-size line of its own. Wrapping
                # explicitly keeps everything after the key/BPM inside <em>,
                # so `.floor-sheet p > strong` reliably means "the title".
                line += f" — <em>{floor_intro_cue(intro)}</em>"
            # Marker goes at the END of the line, never the start: python-
            # markdown hoists a leading HTML comment out of the paragraph as
            # its own block, which silently loses the shading (the <p> renders
            # unshaded and the comment is dropped downstream). A trailing one
            # stays inside the <p>, where render_pdf.py can find it.
            form = apply_subs(form_notes(song), subs)
            if form:
                # Escaped: this is free text from the CSV going into raw HTML.
                line += f' <span class="form">{html.escape(form, quote=False)}</span>'
            if song.get("shade"):
                line += shade_marker(song["shade"])
            lines.append(line)
            lines.append("")
    return lines


def clean_backups(lead_vocals, backups_list):
    cleaned = []
    for b in backups_list:
        if b == "L" and lead_vocals == "Lauren": continue
        if b == "J" and lead_vocals == "Jon": continue
        if b == "D" and lead_vocals == "David": continue
        if b == "M" and lead_vocals == "Martin": continue
        cleaned.append(b)
    return cleaned

def vocal_display_string(song):
    """'Lead (for Absentee) (Backup, Backup)' string used in the .md table's
    Lead Vocal column. The '(for X)' marker only appears when this song's
    lead vocal was reassigned away from an absent member (X) — see
    `covering_for`, set wherever lead_vocals gets overwritten by the
    Martin-out/David-out substitution logic."""
    lead_v = song["lead_vocals"]
    song["backup_vocals"] = clean_backups(lead_v, song.get("backup_vocals", []))
    backups = ", ".join(song["backup_vocals"])
    covering_for = song.get("covering_for")
    sub_marker = f" (for {covering_for})" if covering_for else ""
    return lead_v + sub_marker + (f" ({backups})" if backups else "")

def energy_display_string(song):
    """'Low' (constant) or 'Low→High' (build/wind-down) for the table's
    Energy column, from the start_energy/end_energy CSV columns."""
    start = song.get("start_energy", "") or "-"
    end = song.get("end_energy", "") or "-"
    if start == end:
        return start
    return f"{start}→{end}"

def rec_display_string(song):
    """The Rec column in the .md table: a "YT" link to the song's
    youtube_url, blank when it has none."""
    url = str(song.get("youtube_url") or "").strip()
    return f"[YT]({url})" if url else ""

# The band's genre classification, stored in songs_metadata.csv's `genre`
# column and printed in the setlist table's Genre column.
#
# This is FREE TEXT — whatever the column holds is what prints. It was a
# closed vocabulary (Yacht Rock / Classic Rock, everything else blank) back
# when the column's only job was separating the yacht pool from the rest.
# It isn't one now: songs outside that pool carry their own genre, drawn
# from their subgenre. So don't reintroduce a whitelist here — a genre the
# band types would silently print as an empty cell.
#
# These two spellings are the exception, kept because the column was once
# called `yacht_adjacent` and spelled its values this way. The CSV lives in
# a shared Drive folder, so a hand-edited cell or a row pasted from an older
# copy can reintroduce one, and a stale value should render as the genre it
# always meant.
GENRE_LEGACY_SPELLINGS = {
    "Yes": "Yacht Rock",
    "Adjacent": "Classic Rock",
}

# Which `genre` values a --gig-type yacht setlist draws from. The two real
# ones are named here rather than derived from the column's contents: now
# that any genre can appear in that column, deriving the pool would put a
# Synth-Pop or Motown song into a yacht gig the moment it was tagged.
# Adding a genre and making it yacht-eligible are separate decisions, and
# only the second one belongs here. The legacy spellings ride along because
# they mean exactly these two genres.
YACHT_POOL_VALUES = {"Yacht Rock", "Classic Rock"} | set(GENRE_LEGACY_SPELLINGS)

# How each --gig-type prints on the header's Gig Type line. A yacht gig is
# the tribute show "Brandy and the Fine Guys" (a Wannabe Weekenders show);
# a bar gig is plain Wannabe Weekenders and needs no name.
GIG_TYPE_LABELS = {
    "bar": "Bar",
    "yacht": "Yacht (Brandy and the Fine Guys)",
}


def genre_display_string(song):
    """The Genre column: the band's broad classification for a song —
    'Yacht Rock', 'Classic Rock', or, for a song outside the yacht pool,
    its own genre ('Alternative Rock', 'Motown', 'Disco'). Blank only when
    the column is empty, same convention as the Rec column.

    Reads `genre` straight from the song dict, which is the CSV row here and
    is refreshed from the CSV by apply_substitution.py's
    enrich_static_fields() on a revision — so the label is always the
    database's current answer, never a stale one copied off an older print."""
    raw = str(song.get("genre", "") or "").strip()
    return GENRE_LEGACY_SPELLINGS.get(raw, raw)


# MusicBrainz tags are a community free-for-all: alongside real subgenres
# they carry things that aren't subgenres at all — an identity tag, a
# soundtrack marker, a decade ("Late 60'S Early 70'S"), even a
# library-disaster marker ("2008 Universal Fire Victim"). None of those
# belong in a Subgenre column on a sheet the band reads at a gig, so they're
# dropped here rather than in the CSV: `musicbrainz_genre` stays the raw
# record of what MusicBrainz said.
#
# "Rock" is dropped for a different reason — it is enrich_metadata.py's
# literal fallback when a lookup finds nothing usable (its own stop_words
# filter already removes a genuine "rock" tag), so a stored "Rock" always
# means "no data", and a blank cell says that honestly.
NON_SUBGENRE_TAGS = {"queer", "soundtrack", "film soundtrack", "aln-sh", "rock"}
YEAR_OR_DECADE_TAG = re.compile(r"\d{4}|\d0\s*'?s", re.IGNORECASE)

# MusicBrainz spellings that want fixing for print — including the two
# it ships for the same thing (Singer-Songwriter / Singer/Songwriter).
SUBGENRE_FIXUPS = {"Aor": "AOR", "Singer/Songwriter": "Singer-Songwriter"}


def subgenre_display_string(song):
    """The Subgenre column: the most-tagged MusicBrainz subgenre for this
    song — 'Soft Rock', 'Jazz Rock', 'Disco'. Finer-grained than the Genre
    column beside it, and derived from `musicbrainz_genre` rather than
    stored in a column of its own, so re-running enrich_metadata.py can
    never leave the two disagreeing.

    A song outside the yacht pool takes its Genre from this same value, so
    the two columns often read the same; Genre is stored and editable, this
    one tracks MusicBrainz.

    `musicbrainz_genre` holds up to three tags, most-tagged first; this takes
    the first one that is actually a subgenre. Blank when none of them is
    (MusicBrainz has no tags at all for a couple of songs), same convention
    as the Rec column."""
    for part in str(song.get("musicbrainz_genre", "") or "").split(";"):
        tag = part.strip()
        if not tag or tag.lower() in NON_SUBGENRE_TAGS or YEAR_OR_DECADE_TAG.search(tag):
            continue
        return SUBGENRE_FIXUPS.get(tag, tag)
    return ""


def decade_display_string(song):
    """The Decade column: '1970s', '2010s', or blank.

    Derived from `release_year` rather than stored, because placing a song in
    its decade is precisely what that column already exists for (see "Release
    Years Are Confirmed Data" in SKILL.md) — a stored decade would be a second
    copy of the same fact, free to drift from it. Written in full rather than
    as '70s so that 1970s and 2020s can't read the same way on a printed
    sheet."""
    year = str(song.get("release_year", "") or "").strip()
    if not re.fullmatch(r"\d{4}", year):
        return ""
    return f"{year[:3]}0s"

def genre_subgenre_display_string(song):
    """The merged Genre column, in the set tables and the repertoire table:
    'Yacht Rock / Jazz Rock' — the band's Genre, then the MusicBrainz
    Subgenre. A song outside the yacht pool usually takes its Genre from its
    Subgenre, so when the two read the same (or one is blank) it prints once
    ('Alternative Rock') rather than as 'Alternative Rock / Alternative Rock'."""
    genre = genre_display_string(song)
    subgenre = subgenre_display_string(song)
    if not genre or not subgenre or genre.lower() == subgenre.lower():
        return genre or subgenre
    return f"{genre} / {subgenre}"

# The one place the main song-table's column layout is defined. Both
# build_setlist.py's SET/ENCORES tables and apply_substitution.py's
# regenerated tables render from these, so the header can't drift out of
# sync with format_md_row()'s cells.
TABLE_COLUMNS = ["#", "Title", "Artist", "Genre", "Decade", "Key", "BPM", "Length", "Lead Vocal", "Energy", "Rec", "Intro"]
# The request list (last page): just what's needed to start a song on the
# spot — see render_request_list_lines().
REQUEST_TABLE_COLUMNS = ["#", "Title", "Artist", "Key", "BPM", "Intro"]
TABLE_HEADER = "| " + " | ".join(TABLE_COLUMNS) + " |"
TABLE_DIVIDER = "|" + "|".join(["---"] * len(TABLE_COLUMNS)) + "|"

# A shaded block is a run of consecutive songs the band wants to read as one
# unit — a themed stretch, a medley, a dance run. It is carried as an HTML
# comment on every song in the run rather than as visible text, for three
# reasons: the comment survives markdown rendering invisibly (so GitHub and
# the PDF both stay clean), it rides along with the song if the running order
# changes, and the SAME marker works on a table row and on a floor-sheet
# paragraph, so render_pdf.py needs only one rule for both surfaces.
#
# Like the [Vamp] intro tag, this is per-gig editorial and belongs in the
# setlist .md, never in songs_metadata.csv — a block that made sense for one
# night would otherwise reappear on every setlist thereafter.
SHADE_MARKER_RE = re.compile(r"<!--shade:(.*?)-->")


def shade_marker(label):
    return f"<!--shade:{label}-->"


def parse_shade_label(cell):
    """Read a shaded block's label back off a printed cell/line, or None."""
    m = SHADE_MARKER_RE.search(cell)
    return m.group(1).strip() if m else None


def strip_shade_markers(text):
    return SHADE_MARKER_RE.sub("", text)


# A per-gig tag printed as a suffix to a song's title — 'Valerie [Band
# Intros]' — on both the set table and the floor sheet, the way [X] marks the
# emergency cut. Per-gig like shading (one night's staging, never a property
# of the song), so it lives in the setlist .md: a <!--tag:LABEL--> marker in
# the title cell, which apply_substitution.py reads back and rewrites.
TAG_MARKER_RE = re.compile(r"<!--tag:(.*?)-->")


def tag_marker(label):
    return f"<!--tag:{label}-->"


def parse_tag_label(cell):
    """Read a song's title tag back off a printed title cell, or None."""
    m = TAG_MARKER_RE.search(cell)
    return m.group(1).strip() if m else None


def assign_shade_block(songs, first_title, last_title, label):
    """Tag songs[first..last] as one shaded block. Returns the number tagged.

    Matching is by title and the range is inclusive. Raises ValueError if
    either endpoint is missing or they're the wrong way round, because a
    silently-unshaded block looks exactly like a rendering bug."""
    def _idx(t):
        for i, s in enumerate(songs):
            if s["title"].strip().lower() == t.strip().lower():
                return i
        raise ValueError(f"--shade song not found in this set: {t!r}")
    i, j = _idx(first_title), _idx(last_title)
    if j < i:
        raise ValueError(f"--shade range is reversed: {first_title!r} comes after {last_title!r}")
    for s in songs[i:j + 1]:
        s["shade"] = label
    return j - i + 1


def format_md_row(song, idx, marker="", shade_start=False):
    """Render one .md setlist table row. `marker` is the caller-computed
    opener/closer/emergency-cut annotation (e.g. ' 🛑 **[EMERGENCY CUT]**').
    `shade_start` is True for the first song of a shaded run, which is the
    only row that prints the block's name — repeating it down every row of
    the block would just be noise next to the shading itself.
    Cell order must match TABLE_COLUMNS above."""
    v_string = vocal_display_string(song)
    energy = energy_display_string(song)
    rec = rec_display_string(song)
    shade = song.get("shade")
    shade_bits = ""
    if shade:
        shade_bits = (f" 🎨 *[{shade}]*" if shade_start else "") + shade_marker(shade)
    tag = song.get("tag")
    tag_bits = f" **[{tag}]**{tag_marker(tag)}" if tag else ""
    genre = genre_subgenre_display_string(song)
    decade = decade_display_string(song)
    # A not-yet-gig-ready song can have no BPM (see "NEVER guess a key or
    # BPM" in SKILL.md). Print the cell blank, never the literal "None" —
    # apply_substitution.py reads this table back and has to parse it.
    bpm = "" if song.get("bpm") in (None, "") else song["bpm"]
    return f"| {idx+1} | **{song['title']}**{tag_bits}{marker}{shade_bits} | {song['artist']} | {genre} | {decade} | {song['key']} | {bpm} | {song['length']} | {v_string} | {energy} | {rec} | {song['intro_notes']} |"


def shade_starts(songs):
    """Which indices begin a shaded run — a song whose block label differs
    from the previous song's (including the first song of a set)."""
    starts = set()
    prev = None
    for i, s in enumerate(songs):
        cur = s.get("shade")
        if cur and cur != prev:
            starts.add(i)
        prev = cur
    return starts

def simulate_all_scheduled(sets_songs, available_songs, num_sets, breaks_opt, num_breaks, acoustic_pool, martin_out, david_out, forced_encore_songs=None, no_encore=False):
    break_songs_sets = []
    if breaks_opt == "acoustic" and num_breaks > 0:
        used_song_titles = {s["title"] for set_songs in sets_songs for s in set_songs}
        available_acoustic = [s for s in acoustic_pool if s["title"] not in used_song_titles]
        
        if len(available_acoustic) < num_breaks * 2:
            def _cut_for_lineup(s):
                return cut_without(s, martin_out, david_out)
            available_acoustic = [
                s for s in available_songs
                if s["arrangement"] in ["Acoustic", "Either"]
                and s["title"] not in used_song_titles
                and not _cut_for_lineup(s)
            ]
            
        target_vocalists = [v for v in (["Lauren", "Jon"] + ([] if martin_out else ["Martin"]) + ([] if david_out else ["David"]))
                             if v in {s["lead_vocals"] for s in available_acoustic}]
        chosen, _ = select_acoustic_pool_songs(available_acoustic, num_breaks * 2, target_vocalists)
        break_songs_sets = pair_up(chosen)
            
    encores = list(forced_encore_songs) if forced_encore_songs else []
    used_song_titles = {s["title"] for set_songs in sets_songs for s in set_songs}
    if break_songs_sets:
        for pair in break_songs_sets:
            used_song_titles.add(pair[0]["title"])
            used_song_titles.add(pair[1]["title"])

    # Mirror main()'s encore rule exactly. If this simulation invented two
    # encore songs that --no-encore is going to drop, a vocalist whose
    # "must lead at least one song" requirement is only met by an encore
    # would validate here and then not sing at the actual gig.
    if not no_encore:
        remaining_songs = [s for s in available_songs if s["title"] not in used_song_titles]
        encore_options = ["All Right Now", "Crazy Little Thing Called Love"]
        for opt in encore_options:
            match = next((s for s in remaining_songs if s["title"].lower() == opt.lower()), None)
            if match:
                encores.append(match)
                remaining_songs.remove(match)

        # Filler skips segue-chain songs: an encore is two standalone songs,
        # and a chain member pulled in alone (Reeling in the Years without
        # Miss You) printed a SEGUE cue with nothing to segue from.
        filler = [s for s in remaining_songs if s.get("order_rules", "None") in ("", "None")]
        while len(encores) < 2 and filler:
            filler.sort(key=lambda s: s["bpm"] or 0, reverse=True)
            encores.append(filler.pop(0))

    return [s for set_s in sets_songs for s in set_s] + encores

def main():
    parser = argparse.ArgumentParser(description="Wannabe Weekenders Setlist Builder")
    parser.add_argument("--gig-type", choices=["bar", "yacht"], default="bar", help="Gig type: bar (anything) or yacht (Yacht Rock / Classic Rock only)")
    parser.add_argument("--duration", type=float, default=3.0, help="Total gig duration in hours (e.g. 1.0, 2.0, 3.0)")
    parser.add_argument("--martin-out", action="store_true", help="Martin is out (David covers lead/backups, Martin-required songs cut per database)")
    parser.add_argument("--david-out", action="store_true", help="David is out (Lauren covers David's lead parts, keys/marimba omitted/covered)")
    parser.add_argument("--debo-out", action="store_true", help="Debo is out (non-vocal role — only affects the header's Missing field and the bass-coverage note)")
    parser.add_argument("--bass-sub", type=str, default=None, help="Name of a substitute bass player covering for Debo (e.g. --bass-sub Paul). Only meaningful with --debo-out. Same as --sub Debo Paul.")
    parser.add_argument("--jj-out", action="store_true", help="JJ is out with nobody covering (use --sub JJ NAME when someone is)")
    parser.add_argument("--sub", nargs=2, action="append", default=[], metavar=("MEMBER", "NAME"),
                        help=f"MEMBER is out and NAME plays their part (repeatable, e.g. --sub JJ Paul). Marks the member out, so no --*-out flag is needed. MEMBER is one of: {', '.join(SUB_PARTS)}. The sub plays; they don't sing, so Martin's and David's vocals are still covered by the band.")
    parser.add_argument("--shade", nargs=3, action="append", default=[],
                        metavar=("FIRST", "LAST", "LABEL"),
                        help="Shade the run of songs from FIRST to LAST (inclusive) as one named block, in both the set table and the floor sheet (repeatable, e.g. --shade \"Brandy\" \"Brown Eyed Girl\" \"Girls' Names\"). Both endpoints must be in the same set.")
    parser.add_argument("--no-encore", action="store_true", help="Do not reserve or schedule an encore. On a multi-set gig the solver otherwise holds back ~8 min for 2 encore songs, which shrinks every set by that much (e.g. a 150-min two-set night yields ~63-min sets instead of 70).")
    parser.add_argument("--sets", type=int, default=None, help="Force the number of main sets, overriding the duration heuristic (e.g. --sets 2 for a 2x70min gig). Breaks = sets - 1.")
    parser.add_argument("--breaks", choices=["acoustic", "silent", "none"], default="acoustic", help="Break format: acoustic (filled with 2 acoustic songs), silent, or none")
    parser.add_argument("--include-not-ready", action="store_true", help="Include not-yet-gig-ready songs in sets and breaks")
    parser.add_argument("--skip-country-grunge", action="store_true", help="Skip country (Keep Your Hands to Yourself, Take It Easy, Me and Bobby McGee) and grunge (Zombie, You Oughta Know) songs")
    parser.add_argument("--genre", type=str, default=None, help="Filter songs by genre (case-insensitive, e.g. 'Rock', 'Pop', 'Soul')")
    parser.add_argument("--era", type=str, default=None, help="Filter songs by era / decade (e.g. '70s', '80s', '90s', '1970s', '1980s')")
    parser.add_argument("--mood", type=str, default=None, help="Filter songs by mood (case-insensitive, e.g. 'Upbeat', 'Energetic', 'Chill')")
    parser.add_argument("--max-david", type=int, default=None, help="Maximum number of lead songs for David")
    parser.add_argument("--max-martin", type=int, default=None, help="Maximum number of lead songs for Martin")
    parser.add_argument("--max-lauren", type=int, default=None, help="Maximum number of lead songs for Lauren")
    parser.add_argument("--max-jon", type=int, default=None, help="Maximum number of lead songs for Jon")
    parser.add_argument("--min-david", type=int, default=None, help="Minimum number of lead songs for David")
    parser.add_argument("--min-martin", type=int, default=None, help="Minimum number of lead songs for Martin")
    parser.add_argument("--min-lauren", type=int, default=None, help="Minimum number of lead songs for Lauren")
    parser.add_argument("--min-jon", type=int, default=None, help="Minimum number of lead songs for Jon")
    parser.add_argument("--date", type=str, default=None, help="Gig date (YYYY-MM-DD) used for output filename")
    parser.add_argument("--location", type=str, default=None, help="Venue/location name used for output filename")
    parser.add_argument("--exclude", action="append", default=[], help="Song title to exclude from the pool (repeatable, e.g. --exclude \"Born to Run\")")
    parser.add_argument("--include", action="append", default=[], help="Song title to force into a main set, bypassing the solver's normal scoring (repeatable, e.g. --include \"Valerie\")")
    parser.add_argument("--encore", action="append", default=[], help="Song title to force into the encore instead of a main set (repeatable, e.g. --encore \"Born to Run\")")

    args = parser.parse_args()

    if args.bass_sub and not args.debo_out:
        print("Error: --bass-sub only makes sense with --debo-out (there's nothing to substitute for otherwise)", file=sys.stderr)
        sys.exit(1)

    # Everyone who's out, and who covers for them. --sub marks its member out.
    subs = {"Debo": args.bass_sub} if args.bass_sub else {}
    for member, name in args.sub:
        known = {m.lower(): m for m in SUB_PARTS}.get(member.strip().lower())
        if not known:
            parser.error(f"--sub: {member!r} can't have a sub; use one of {', '.join(SUB_PARTS)}")
        if known in subs:
            parser.error(f"--sub: {known} already has a sub ({subs[known]})")
        subs[known] = name.strip()
    args.martin_out = args.martin_out or "Martin" in subs
    args.david_out = args.david_out or "David" in subs
    out_flags = {"Martin": args.martin_out, "David": args.david_out, "JJ": args.jj_out, "Debo": args.debo_out}
    missing_names = [m for m in SUB_PARTS if out_flags.get(m) or m in subs]
    missing_field = format_missing_field(missing_names, subs)
    if parse_subs(missing_field) != subs:
        # Every later revision reads the sub back out of the header.
        parser.error(f"--sub: names must be plain words, got {sorted(subs.values())}")

    script_dir = os.path.dirname(os.path.abspath(__file__))
    db_path = os.path.join(script_dir, "..", "songs_metadata.csv")
    
    if not os.path.exists(db_path):
        print(f"Error: Database file not found at {db_path}", file=sys.stderr)
        sys.exit(1)
        
    with open(db_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        all_songs = []
        for row in reader:
            song = dict(row)
            # bpm is deliberately blank on songs whose tempo hasn't been looked
            # up and confirmed yet (see "NEVER guess a key or BPM" in SKILL.md) —
            # None, not a made-up number, so pacing math can skip it.
            song["bpm"] = int(song["bpm"]) if song["bpm"].strip() else None
            song["backup_vocals"] = [v for v in song["backup_vocals"].split(";") if v]
            all_songs.append(song)
        
    # Apply substitutions and filter pool
    available_songs = []
    acoustic_pool = []
    
    # Vocally-taxing songs are flagged per-song in the database (vocalist_constraints),
    # not hardcoded here, so adding/removing one only requires an edit to the CSV.
    gravelly_songs = {
        s["title"] for s in all_songs
        if "gravelly" in s.get("vocalist_constraints", "").lower()
        or "taxing" in s.get("vocalist_constraints", "").lower()
    }
    
    for s in all_songs:
        song = dict(s)
        title = song["title"]
        
        # Archive Filter
        if song.get("archived", "No") == "Yes":
            continue
            
        # Genre Filter
        if args.genre:
            song_genres = [g.strip().lower() for g in song.get("musicbrainz_genre", "").split(";") if g.strip()]
            req_genre = args.genre.lower()
            if not any(req_genre in g for g in song_genres):
                continue
                
        # Mood Filter
        if args.mood:
            song_moods = [m.strip().lower() for m in song.get("musicbrainz_mood", "").split(";") if m.strip()]
            req_mood = args.mood.lower()
            if not any(req_mood in m for m in song_moods):
                continue
                
        # Era Filter
        if args.era:
            era_str = args.era.strip().lower()
            year_str = song.get("release_year", "")
            if not year_str:
                continue
            try:
                year = int(year_str)
                decade = None
                if era_str in ['70s', '1970s']: decade = 1970
                elif era_str in ['80s', '1980s']: decade = 1980
                elif era_str in ['90s', '1990s']: decade = 1990
                elif era_str in ['00s', '2000s', '00']: decade = 2000
                elif era_str in ['10s', '2010s']: decade = 2010
                elif era_str in ['20s', '2020s']: decade = 2020
                
                if decade is not None:
                    if not (decade <= year <= decade + 9):
                        continue
                else:
                    if year_str != era_str:
                        continue
            except ValueError:
                continue
            
        # Skip Country and Grunge if requested
        country_grunge = {
            "keep your hands to yourself", "take it easy", "me and bobby mcgee",
            "zombie", "you oughta know"
        }
        if args.skip_country_grunge and title.lower() in country_grunge:
            continue

        # Explicit per-song exclusions
        if title.lower() in {e.lower() for e in args.exclude}:
            continue

        # Seasonal songs only play in their season (see SEASON_MONTHS).
        if not in_season(song, args.date):
            continue

        # Gig readiness check
        if song["gig_ready"] != "Yes" and not args.include_not_ready:
            continue
            
        # Cut for anyone else who's out (Ventura Highway needs JJ himself).
        if cut_without(song, missing=missing_names):
            continue

        # Cues name whoever is playing tonight ("JJ starts" -> "Paul starts").
        song["intro_notes"] = apply_subs(song.get("intro_notes", ""), subs)

        # Martin Out rules: any song whose substitution_notes says it must be
        # cut without Martin (e.g. requires his acoustic guitar) is dropped
        # from the pool entirely, driven by the database rather than a
        # hardcoded title list.
        if args.martin_out:
            notes = song.get("substitution_notes", "")
            if cut_without(song, martin_out=True):
                # Dropped from the pool entirely — and so from the request
                # list too, since it can't be played tonight.
                continue
            if song["lead_vocals"] == "Martin":
                song["lead_vocals"] = parse_covering_vocalist(notes, "David")
                song["covering_for"] = "Martin"
            if "M" in song.get("backup_vocals", []):
                song["backup_vocals"] = [b for b in song["backup_vocals"] if b != "M"]

        # David Out rules
        if args.david_out:
            notes = song.get("substitution_notes", "")
            if cut_without(song, david_out=True):
                continue
            if song["lead_vocals"] == "David":
                song["lead_vocals"] = parse_covering_vocalist(notes, "Lauren")
                song["covering_for"] = "David"
            if "D" in song.get("backup_vocals", []):
                song["backup_vocals"] = [b for b in song["backup_vocals"] if b != "D"]
                
        # Clean backups to ensure lead is never backup
        song["backup_vocals"] = clean_backups(song["lead_vocals"], song.get("backup_vocals", []))
        
        # Yacht rock filter
        if args.gig_type == "yacht":
            if song["genre"] not in YACHT_POOL_VALUES:
                continue
                
        # Separate into pools
        if song["arrangement"] == "Acoustic":
            acoustic_pool.append(song)
        elif song["arrangement"] == "Either":
            acoustic_pool.append(song)
            available_songs.append(song)
        else:
            available_songs.append(song)

    # Explicitly required (--encore) songs are pulled out of the main-set /
    # acoustic-break pools entirely so the solver can never place them in a
    # main set, then force-added to the encore below.
    forced_encore_titles = {t.lower() for t in args.encore}
    forced_encore_songs = [s for s in available_songs if s["title"].lower() in forced_encore_titles]
    missing_encores = [t for t in args.encore if t.lower() not in {s["title"].lower() for s in forced_encore_songs}]
    if missing_encores:
        print(f"Error: --encore song(s) not found in filtered pool: {missing_encores}", file=sys.stderr)
        sys.exit(1)
    available_songs = [s for s in available_songs if s["title"].lower() not in forced_encore_titles]
    acoustic_pool = [s for s in acoustic_pool if s["title"].lower() not in forced_encore_titles]

    # Calculate set structures

    # Keep 2 hours or less as a single set (unless specified otherwise).
    # Note this heuristic can never yield 2: <=2h collapses to one set and
    # anything longer rounds up to at least 3. A two-set night (the common
    # "two 70-minute sets with a break" club booking) is only reachable via
    # the explicit --sets override.
    if args.sets is not None:
        if args.sets < 1:
            parser.error("--sets must be at least 1")
        num_sets = args.sets
    elif args.duration <= 2.0:
        num_sets = 1
    else:
        num_sets = max(1, int(ceil(args.duration)))
    num_breaks = num_sets - 1

    # ---------------------------------------------------------------
    # Pre-reserve acoustic break songs (before the main set solver)
    # so they can't be consumed by the main sets.
    # Priority: Acoustic-only songs first (they're never in available_songs
    # anyway), then "Either" songs as fallback (removing from available_songs
    # to ensure they are held back).
    # ---------------------------------------------------------------
    pre_reserved_break_titles = set()
    if args.breaks == "acoustic" and num_breaks > 0:
        def _is_hard_cut(s):
            return cut_without(s, args.martin_out, args.david_out)

        candidate_acoustics = [
            s for s in acoustic_pool
            if (s["gig_ready"] == "Yes" or args.include_not_ready)
            and not _is_hard_cut(s)
        ]

        pre_target_vocalists = [v for v in (["Lauren", "Jon"] + ([] if args.martin_out else ["Martin"]) + ([] if args.david_out else ["David"]))
                                 if v in {s["lead_vocals"] for s in candidate_acoustics}]
        pre_chosen, _ = select_acoustic_pool_songs(candidate_acoustics, num_breaks * 2, pre_target_vocalists)
        pre_pairs = pair_up(pre_chosen)

        if pre_pairs:
            for pair in pre_pairs:
                for s in pair:
                    pre_reserved_break_titles.add(s["title"])
            # Remove "Either" songs that are reserved from the main set pool
            available_songs = [s for s in available_songs if s["title"] not in pre_reserved_break_titles]


    total_gig_seconds = args.duration * 3600
    break_duration_seconds = 10 * 60 if num_breaks > 0 else 0
    encore_duration_seconds = 0 if args.no_encore else (8 * 60 if num_sets > 1 else 0)
    
    total_break_seconds = num_breaks * break_duration_seconds
    total_set_music_seconds = total_gig_seconds - total_break_seconds - (encore_duration_seconds if num_sets > 1 else 0)
    
    # Calculate total duration of available songs matching filters to verify if we have enough music
    total_available_seconds = sum(parse_length(s["length"]) for s in available_songs)
    if len(available_songs) > 1:
        total_available_seconds += (len(available_songs) - 1) * TRANSITION_BUFFER_SECONDS
        
    insufficient_music = False
    if total_available_seconds < total_set_music_seconds:
        insufficient_music = True
        total_set_music_seconds = total_available_seconds
        
    target_set_seconds = total_set_music_seconds / num_sets
    
    # Segue group building
    segue_raw_groups = get_segue_groups(available_songs)
    segue_titles = {title.lower() for group in segue_raw_groups for title in group}

    used_in_segue = set()
    segue_items = []
    
    by_lower_title = {s["title"].lower(): s for s in available_songs}
    for group in pick_segue_groups(segue_raw_groups, by_lower_title):
        segue_items.append(Item([by_lower_title[title.lower()] for title in group]))
        used_in_segue.update(title.lower() for title in group)
                
    single_items = []
    for s in available_songs:
        if s["title"].lower() not in used_in_segue:
            single_items.append(Item([s]))
            
    all_items = segue_items + single_items

    # Explicitly required (--include) songs are force-assigned into the sets
    # before the solver's random fill, rather than left to its scoring — the
    # solver otherwise has no way to guarantee a specific title gets picked.
    include_titles = {t.lower() for t in args.include}
    required_items = [it for it in all_items if include_titles & {t.lower() for t in it.titles}]
    found_include_titles = {t.lower() for it in required_items for t in it.titles}
    missing_includes = [t for t in args.include if t.lower() not in found_include_titles]
    if missing_includes:
        print(f"Error: --include song(s) not found in filtered pool: {missing_includes}", file=sys.stderr)
        sys.exit(1)

    remaining_vocalists = ["Lauren", "Jon"]
    if not args.martin_out: remaining_vocalists.append("Martin")
    if not args.david_out: remaining_vocalists.append("David")

    # Vocalist Inclusion only applies to present vocalists who have at least one
    # eligible lead song in the filtered pool (e.g. Martin has no Yacht Rock songs,
    # so we cannot require him to lead in a Yacht Rock set).
    eligible_leads = {s["lead_vocals"] for s in available_songs}
    inclusion_required_vocalists = [v for v in remaining_vocalists if v in eligible_leads]


    target_vocal_pcts = vocal_targets(args.martin_out, args.david_out)
            
    # Solver loop
    best_candidate = None
    best_rank = (True, float('inf'))

    max_consecutive_vocals = 3
    min_gravelly_separation = 2
    duration_tolerance = 180
    
    constraints_satisfied_summary = {
        "Show Opener (Working for the Weekend)": "❌ Not Satisfied (Not in pool/not ready)",
        "Show Closer (Roll with the Changes)": "❌ Not Satisfied (Not in pool/not ready)",
        "Set Openers & Closers": "✅ Satisfied",
        "Vocalist Balance": "✅ Satisfied",
        "Lauren Vocal Health": "✅ Satisfied",
        "Pacing Flow": "✅ Satisfied",
        "Acoustic Vocalist Coverage": "✅ Satisfied",
        "Target Duration": "✅ Satisfied",
        "Vocalist Inclusion": "✅ Satisfied"
    }
    
    for relaxation in range(5):
        if relaxation == 1:
            min_gravelly_separation = 1
            constraints_satisfied_summary["Lauren Vocal Health"] = "⚠️ Partially Satisfied (Relaxed to 1 song gap)"
        elif relaxation == 2:
            max_consecutive_vocals = 4
            constraints_satisfied_summary["Vocalist Balance"] = "⚠️ Partially Satisfied (Relaxed to max 4 consecutive)"
        elif relaxation == 3:
            duration_tolerance = 360
            constraints_satisfied_summary["Target Duration"] = "⚠️ Partially Satisfied (Set lengths relaxed to +/- 6 mins)"
        elif relaxation == 4:
            min_gravelly_separation = 0
            max_consecutive_vocals = 5
            duration_tolerance = 600
            constraints_satisfied_summary["Lauren Vocal Health"] = "❌ Not Satisfied (Gravelly back-to-back allowed)"
            constraints_satisfied_summary["Vocalist Balance"] = "❌ Not Satisfied (Relaxed to max 5 consecutive)"
            constraints_satisfied_summary["Target Duration"] = "❌ Not Satisfied (Set lengths highly relaxed)"
            
        attempts = 5000
        for attempt in range(attempts):
            high_prio = [it for it in all_items if it.priority == 2]
            med_prio = [it for it in all_items if it.priority == 1]
            low_prio = [it for it in all_items if it.priority == 0]
            
            random.shuffle(high_prio)
            random.shuffle(med_prio)
            random.shuffle(low_prio)

            prioritized_pool = [it for it in high_prio + med_prio + low_prio if it not in required_items]

            # Required items are distributed round-robin across sets and force-
            # assigned into the middle fill below, ahead of the random pool.
            required_by_set = [[] for _ in range(num_sets)]
            for i, it in enumerate(required_items):
                required_by_set[i % num_sets].append(it)
            
            sets_items = [[] for _ in range(num_sets)]
            used_item_indices = set()
            
            # 1. Assign openers
            # Set 1 opener (prefer WFTW)
            wftw_idx = next((idx for idx, it in enumerate(prioritized_pool) if "Working for the Weekend" in it.titles), None)
            if wftw_idx is not None:
                sets_items[0].append(prioritized_pool[wftw_idx])
                used_item_indices.add(wftw_idx)
                constraints_satisfied_summary["Show Opener (Working for the Weekend)"] = "✅ Satisfied"
            else:
                opener_candidates = [(idx, it) for idx, it in enumerate(prioritized_pool) if it.opener in ["Yes", "Maybe"] and idx not in used_item_indices]
                if not opener_candidates: continue
                max_prio = max(c[1].priority for c in opener_candidates)
                best = [c for c in opener_candidates if c[1].priority == max_prio]
                yes_c = [c for c in best if c[1].opener == "Yes"]
                chosen_idx, chosen_item = random.choice(yes_c if yes_c else best)
                sets_items[0].append(chosen_item)
                used_item_indices.add(chosen_idx)
                
            # Other sets openers
            openers_found = True
            for s_idx in range(1, num_sets):
                opener_candidates = [(idx, it) for idx, it in enumerate(prioritized_pool) if it.opener in ["Yes", "Maybe"] and idx not in used_item_indices]
                if not opener_candidates:
                    openers_found = False
                    break
                max_prio = max(c[1].priority for c in opener_candidates)
                best = [c for c in opener_candidates if c[1].priority == max_prio]
                yes_c = [c for c in best if c[1].opener == "Yes"]
                chosen_idx, chosen_item = random.choice(yes_c if yes_c else best)
                sets_items[s_idx].append(chosen_item)
                used_item_indices.add(chosen_idx)
                
            if not openers_found:
                continue
                
            # 2. Assign closers
            # Set N closer (prefer RWTC)
            rwtc_idx = next((idx for idx, it in enumerate(prioritized_pool) if "Roll with the Changes" in it.titles), None)
            if rwtc_idx is not None and rwtc_idx not in used_item_indices:
                sets_items[num_sets-1].append(prioritized_pool[rwtc_idx])
                used_item_indices.add(rwtc_idx)
                constraints_satisfied_summary["Show Closer (Roll with the Changes)"] = "✅ Satisfied"
            else:
                closer_candidates = [(idx, it) for idx, it in enumerate(prioritized_pool) if it.closer in ["Yes", "Maybe"] and idx not in used_item_indices]
                if not closer_candidates: continue
                max_prio = max(c[1].priority for c in closer_candidates)
                best = [c for c in closer_candidates if c[1].priority == max_prio]
                yes_c = [c for c in best if c[1].closer == "Yes"]
                chosen_idx, chosen_item = random.choice(yes_c if yes_c else best)
                sets_items[num_sets-1].append(chosen_item)
                used_item_indices.add(chosen_idx)
                
            # Other sets closers
            closers_found = True
            for s_idx in range(num_sets - 1):
                closer_candidates = [(idx, it) for idx, it in enumerate(prioritized_pool) if it.closer in ["Yes", "Maybe"] and idx not in used_item_indices]
                if not closer_candidates:
                    closers_found = False
                    break
                max_prio = max(c[1].priority for c in closer_candidates)
                best = [c for c in closer_candidates if c[1].priority == max_prio]
                yes_c = [c for c in best if c[1].closer == "Yes"]
                chosen_idx, chosen_item = random.choice(yes_c if yes_c else best)
                sets_items[s_idx].append(chosen_item)
                used_item_indices.add(chosen_idx)
                
            if not closers_found:
                continue
                
            # Fill the middle
            fill_success = True
            for s_idx in range(num_sets):
                current_opener = sets_items[s_idx][0]
                current_closer = sets_items[s_idx][1]
                
                middle_items = list(required_by_set[s_idx])
                current_dur = current_opener.duration_seconds + current_closer.duration_seconds + TRANSITION_BUFFER_SECONDS
                for it in middle_items:
                    current_dur += it.duration_seconds + TRANSITION_BUFFER_SECONDS

                remaining_candidates = [
                    (idx, it) for idx, it in enumerate(prioritized_pool)
                    if idx not in used_item_indices
                ]
                remaining_candidates.sort(key=lambda x: x[1].priority, reverse=True)
                
                high_rem = [c for c in remaining_candidates if c[1].priority == 2]
                med_rem = [c for c in remaining_candidates if c[1].priority == 1]
                low_rem = [c for c in remaining_candidates if c[1].priority == 0]
                
                random.shuffle(high_rem)
                random.shuffle(med_rem)
                random.shuffle(low_rem)
                
                sorted_rem = high_rem + med_rem + low_rem
                
                for idx, it in sorted_rem:
                    potential_dur = current_dur + it.duration_seconds + TRANSITION_BUFFER_SECONDS
                    if potential_dur <= target_set_seconds + duration_tolerance:
                        middle_items.append(it)
                        used_item_indices.add(idx)
                        current_dur = potential_dur
                        if abs(current_dur - target_set_seconds) <= duration_tolerance:
                            break
                            
                if abs(current_dur - target_set_seconds) > duration_tolerance and not insufficient_music:
                    fill_success = False
                    break
                
                paced_middle = make_v_shape(middle_items)
                sets_items[s_idx] = [current_opener] + paced_middle + [current_closer]
                
            if not fill_success:
                continue
                
            candidate_sets_songs = []
            valid_setlist = True
            all_songs_in_sets = []
            
            for s_idx in range(num_sets):
                set_songs = []
                for it in sets_items[s_idx]:
                    set_songs.extend(it.songs)
                
                consec_count = 0
                prev_vocalist = None
                for song in set_songs:
                    vocalist = song["lead_vocals"]
                    if vocalist == prev_vocalist:
                        consec_count += 1
                        if consec_count > max_consecutive_vocals:
                            valid_setlist = False
                            break
                    else:
                        consec_count = 1
                        prev_vocalist = vocalist
                        
                if not valid_setlist:
                    break
                    
                gravelly_indices = [idx for idx, song in enumerate(set_songs) if song["title"] in gravelly_songs]
                for g_idx in range(len(gravelly_indices) - 1):
                    sep = gravelly_indices[g_idx+1] - gravelly_indices[g_idx] - 1
                    if sep < min_gravelly_separation:
                        valid_setlist = False
                        break
                        
                if not valid_setlist:
                    break
                    
                candidate_sets_songs.append(set_songs)
                all_songs_in_sets.extend(set_songs)
                
            if not valid_setlist:
                continue
                
            # Simulated Scheduled Songs (including encores) for vocalist constraints validation
            sim_scheduled = simulate_all_scheduled(
                candidate_sets_songs, available_songs, num_sets,
                args.breaks, num_breaks, acoustic_pool,
                args.martin_out, args.david_out, forced_encore_songs,
                no_encore=args.no_encore
            )
            sim_counts = {}
            for s in sim_scheduled:
                sim_counts[s["lead_vocals"]] = sim_counts.get(s["lead_vocals"], 0) + 1
                
            # Validate max limits
            if args.max_david is not None and sim_counts.get("David", 0) > args.max_david:
                valid_setlist = False
            if args.max_martin is not None and sim_counts.get("Martin", 0) > args.max_martin:
                valid_setlist = False
            if args.max_lauren is not None and sim_counts.get("Lauren", 0) > args.max_lauren:
                valid_setlist = False
            if args.max_jon is not None and sim_counts.get("Jon", 0) > args.max_jon:
                valid_setlist = False
                
            # Validate min limits
            if args.min_david is not None and sim_counts.get("David", 0) < args.min_david:
                valid_setlist = False
            if args.min_martin is not None and sim_counts.get("Martin", 0) < args.min_martin:
                valid_setlist = False
            if args.min_lauren is not None and sim_counts.get("Lauren", 0) < args.min_lauren:
                valid_setlist = False
            if args.min_jon is not None and sim_counts.get("Jon", 0) < args.min_jon:
                valid_setlist = False
                
            # Validate Vocalist Inclusion (every present vocalist who has eligible songs must lead at least 1)
            for v in inclusion_required_vocalists:
                if sim_counts.get(v, 0) < 1:
                    valid_setlist = False
                    break

            if not valid_setlist:
                continue
                
            # Pacing can stack segue chains across a set's whole back half,
            # leaving tag_emergency_cuts() only chain songs to pick from. Any
            # candidate with a legal cut in every set beats one without, however
            # the vocals score; one without is kept only as a last resort, so a
            # pool that can't avoid it still gets a setlist (and a rule-check error).
            score = get_balance_score(candidate_sets_songs, target_vocal_pcts)
            rank = (not all(has_cut_slot(s, segue_titles) for s in candidate_sets_songs), score)
            if rank < best_rank:
                best_rank = rank
                best_candidate = (candidate_sets_songs, used_item_indices)
                
        if best_candidate is not None:
            break
            
    if best_candidate is None:
        print("Error: Could not generate a valid setlist satisfying the constraints.", file=sys.stderr)
        sys.exit(1)
        
    sets_songs, used_indices = best_candidate
    
    if any(x is not None for x in [args.min_david, args.min_martin, args.min_lauren, args.min_jon, args.max_david, args.max_martin, args.max_lauren, args.max_jon]):
        constraints_satisfied_summary["Vocalist Limits"] = "✅ Satisfied"
    
    # Select Acoustic Breaks
    break_songs_sets = []
    acoustic_covered_vocalists = set()

    if args.breaks == "acoustic" and num_breaks > 0:
        used_song_titles = {s["title"] for set_songs in sets_songs for s in set_songs}
        available_acoustic = [s for s in acoustic_pool if s["title"] not in used_song_titles]

        # Fallback: pull all acoustic/either songs that aren't hard-cut for this lineup.
        # A song is only hard-cut if its substitution_notes explicitly say
        # "If Martin is out: Cut song" or "If David is out: Cut song".  Songs
        # that say "Martin-out OK" or give alternative arrangements are fine.
        if len(available_acoustic) < num_breaks * 2:
            def _cut_for_lineup(s):
                return cut_without(s, args.martin_out, args.david_out)
            available_acoustic = [
                s for s in all_songs
                if s["arrangement"] in ["Acoustic", "Either"]
                and s["title"] not in used_song_titles
                and (s["gig_ready"] == "Yes" or args.include_not_ready)
                and not _cut_for_lineup(s)
            ]

        acoustic_target_vocalists = [v for v in (["Lauren", "Jon"] + ([] if args.martin_out else ["Martin"]) + ([] if args.david_out else ["David"]))
                                      if v in {s["lead_vocals"] for s in available_acoustic}]
        chosen, acoustic_covered_vocalists = select_acoustic_pool_songs(available_acoustic, num_breaks * 2, acoustic_target_vocalists)
        break_pairs = pair_up(chosen)

        if not break_pairs:
            constraints_satisfied_summary["Acoustic Vocalist Coverage"] = "❌ Not Satisfied (No acoustic songs available - silent breaks used)"
            args.breaks = "silent"
        elif acoustic_target_vocalists and acoustic_covered_vocalists < set(acoustic_target_vocalists):
            missing = ", ".join(sorted(set(acoustic_target_vocalists) - acoustic_covered_vocalists))
            constraints_satisfied_summary["Acoustic Vocalist Coverage"] = f"⚠️ Partially Satisfied ({missing} didn't get an acoustic lead)"
        else:
            constraints_satisfied_summary["Acoustic Vocalist Coverage"] = "✅ Satisfied (Every present vocalist leads an acoustic song)"

        if break_pairs:
            break_songs_sets = break_pairs
            
    # Select Encores
    encores = list(forced_encore_songs)
    used_song_titles = {s["title"] for set_songs in sets_songs for s in set_songs}
    if break_songs_sets:
        for pair in break_songs_sets:
            used_song_titles.add(pair[0]["title"])
            used_song_titles.add(pair[1]["title"])

    # --no-encore suppresses the *automatic* 2-song encore. Anything named
    # explicitly with --encore is already in `encores` and passes through
    # untouched, so combining the two flags yields exactly the named songs
    # and no filler.
    if not args.no_encore:
        remaining_songs = [s for s in available_songs if s["title"] not in used_song_titles]
        encore_options = ["All Right Now", "Crazy Little Thing Called Love"]
        for opt in encore_options:
            match = next((s for s in remaining_songs if s["title"].lower() == opt.lower()), None)
            if match:
                encores.append(match)
                remaining_songs.remove(match)

        # Filler skips segue-chain songs: an encore is two standalone songs,
        # and a chain member pulled in alone (Reeling in the Years without
        # Miss You) printed a SEGUE cue with nothing to segue from.
        filler = [s for s in remaining_songs if s.get("order_rules", "None") in ("", "None")]
        while len(encores) < 2 and filler:
            filler.sort(key=lambda s: s["bpm"] or 0, reverse=True)
            encores.append(filler.pop(0))

    sets_songs = tag_emergency_cuts(sets_songs, segue_raw_groups)

    # Re-order encores so that segue-linked songs appear in their canonical
    # order (e.g. Brown Eyed Girl must come before Hey Jealousy).
    def _restore_segue_order(song_list, groups):
        """Sort song_list so any segue group's songs appear in group order."""
        # Build a position map: title -> (group_idx, position_in_group)
        seg_pos = {}
        for g_idx, grp in enumerate(groups):
            for pos, title in enumerate(grp):
                seg_pos[title.lower()] = (g_idx, pos)

        result = list(song_list)
        # Stable insertion-sort on segue groups: for each group that appears
        # in the list, collect those songs, sort by position, and put them
        # back in-place (preserving non-segue song positions).
        groups_present = {}
        for i, s in enumerate(result):
            key = s["title"].lower()
            if key in seg_pos:
                g_idx, pos = seg_pos[key]
                groups_present.setdefault(g_idx, []).append((i, pos, s))

        for g_idx, entries in groups_present.items():
            if len(entries) < 2:
                continue
            indices = [e[0] for e in entries]
            sorted_songs = [e[2] for e in sorted(entries, key=lambda x: x[1])]
            for idx, song in zip(sorted(indices), sorted_songs):
                result[idx] = song
        return result

    encores = _restore_segue_order(encores, segue_raw_groups)
    
    if insufficient_music:
        constraints_satisfied_summary["Target Duration"] = f"⚠️ Partially Satisfied (Under target - played {format_length(total_available_seconds)})"
        
    # ---------------------------------------------------------------
    # Build output filename stem
    # ---------------------------------------------------------------
    script_dir = os.path.dirname(os.path.abspath(__file__))
    setlists_dir = os.path.join(script_dir, "..", "setlists")
    os.makedirs(setlists_dir, exist_ok=True)

    if args.date and args.location:
        file_stem = f"{args.date} {args.location}"
    elif args.date:
        file_stem = args.date
    elif args.location:
        file_stem = args.location
    else:
        file_stem = f"setlist_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    # One canonical file per gig, in the gig's own folder —
    # 'setlists/<stem>/<stem>.md'. Revisions go through apply_substitution.py,
    # which rewrites this same file in place; git carries the history
    # (see "One Canonical Setlist Per Gig" in SKILL.md).
    gig_dir = os.path.join(setlists_dir, file_stem)
    os.makedirs(gig_dir, exist_ok=True)
    md_path  = os.path.join(gig_dir, f"{file_stem}.md")

    # ---------------------------------------------------------------
    # Output report
    # ---------------------------------------------------------------
    # Capture markdown output into a buffer so we can write to file + stdout
    md_buf = io.StringIO()

    def md(*a, **kw):
        """Write to the markdown buffer. The finished document goes to stdout
        once, at the end, because the first-page stats are filled in only
        after the sets are counted (see STATS_PLACEHOLDER)."""
        print(*a, **kw, file=md_buf)

    # ---------------------------------------------------------------
    # Title (matches file naming convention) + compact header block
    # ---------------------------------------------------------------
    if args.date and args.location:
        title_str = f"{args.date} - {args.location}"
    elif args.date:
        title_str = args.date
    elif args.location:
        title_str = args.location
    else:
        title_str = "Setlist"
    md(f"# {title_str}\n")

    if num_sets == 1:
        duration_field = f"{int(args.duration * 60)} min"
    else:
        duration_field = f"{num_sets} sets (~{int(target_set_seconds / 60)} min each), {args.duration:g} hrs total"

    labeled_sections = [(f"Set {i+1}", ss) for i, ss in enumerate(sets_songs)]
    if encores:
        labeled_sections.append(("Encores", encores))
    energy_drops = check_energy_flow(labeled_sections)
    constraints_satisfied_summary["Pacing Flow"] = format_pacing_flow_status(energy_drops)

    absent_flags = check_absent_member_notes(
        [s for ss in sets_songs for s in ss] + encores, missing_names)
    constraints_satisfied_summary["Absent-Member Note Check"] = format_absent_member_status(
        absent_flags, missing_names)
    if num_sets > 1:
        constraints_satisfied_summary[SET_VOCAL_BALANCE_ROW] = format_set_vocal_balance(
            sets_songs, target_vocal_pcts)

    filter_details = []
    if args.genre: filter_details.append(f"Genre: {args.genre}")
    if args.era: filter_details.append(f"Era: {args.era}")
    if args.mood: filter_details.append(f"Mood: {args.mood}")
    if args.skip_country_grunge: filter_details.append("No Grunge, No Country")

    if num_breaks > 0:
        breaks_field = f"{args.breaks.capitalize()} ({num_breaks} × 10 min)"
    else:
        breaks_field = "None"

    # A yacht gig is billed as the band's yacht rock tribute show, so its
    # setlist says so (rebrand, Nov 2026). Kept on the Gig Type line rather
    # than a new header line, so the first page doesn't grow.
    gig_type_field = GIG_TYPE_LABELS.get(args.gig_type, args.gig_type.capitalize())
    md(f"- **Gig Type:** {gig_type_field}")
    md(f"- **Duration:** {duration_field}")
    md(f"- **Missing:** {missing_field}")
    if filter_details:
        md(f"- **Filters:** {', '.join(filter_details)}")
    md(f"- **Breaks:** {breaks_field}")
    playlists_bullet = playlist_links_bullet()
    if playlists_bullet:
        md(playlists_bullet)
    md()

    # Display Satisfaction Table
    md("### 📋 CONSTRAINTS SATISFACTION SUMMARY")
    md("| Constraint | Status | Notes |")
    md("| :--- | :--- | :--- |")
    for constraint, status in constraints_satisfied_summary.items():
        md(f"| {constraint} | {status} |")
    md()

    if insufficient_music:
        md("> [!WARNING]")
        md(f"> **INSUFFICIENT MUSIC FOR TARGET DURATION**: The total available playtime of matching songs is only **{format_length(total_available_seconds)}**, which is less than the target set playtime of **{format_length(total_set_music_seconds + total_break_seconds + encore_duration_seconds)}** (including breaks/encores). The setlist has been filled with all matching songs but is under target.\n")

    # Shaded blocks are applied after pacing/emergency-cut tagging, so the
    # range refers to the running order actually printed rather than to some
    # intermediate ordering the solver passed through.
    for first_t, last_t, label in args.shade:
        for candidate in sets_songs + ([encores] if encores else []):
            try:
                assign_shade_block(candidate, first_t, last_t, label)
                break
            except ValueError as e:
                if "reversed" in str(e):
                    print(f"Error: {e}", file=sys.stderr)
                    sys.exit(1)
        else:
            print(f"Error: --shade endpoints {first_t!r}/{last_t!r} are not both in one set",
                  file=sys.stderr)
            sys.exit(1)

    md(STATS_PLACEHOLDER)
    md()

    total_music_seconds = 0
    total_trans_seconds = 0
    
    for s_idx in range(num_sets):
        md(f"## SET {s_idx + 1}")
        md(TABLE_HEADER)
        md(TABLE_DIVIDER)
        
        set_songs = sets_songs[s_idx]
        set_shade_starts = shade_starts(set_songs)
        for idx, song in enumerate(set_songs):
            marker = ""
            if song.get("emergency_cut", False):
                marker = " 🛑 **[EMERGENCY CUT]**"
            elif song["opener"] == "Yes" and idx == 0:
                marker = " 🟢 *[Opener]*"
            elif song["closer"] == "Yes" and idx == len(set_songs) - 1:
                marker = " 🔴 *[Closer]*"
                
            md(format_md_row(song, idx, marker, shade_start=idx in set_shade_starts))

        set_dur = sum(parse_length(s["length"]) for s in set_songs)
        set_trans = (len(set_songs) - 1) * TRANSITION_BUFFER_SECONDS
        total_music_seconds += set_dur
        total_trans_seconds += set_trans
        
        md(f"\n**Set {s_idx + 1} Music Duration**: {format_length(set_dur)} | **Transitions**: {format_length(set_trans)} | **Total**: {format_length(set_dur + set_trans)}")
        md("-" * 40)
        
        if s_idx < num_sets - 1:
            if args.breaks == "acoustic" and s_idx < len(break_songs_sets):
                pair = break_songs_sets[s_idx]
                md(f"\n### ☕ BREAK {s_idx + 1} (Acoustic Set - 10 mins)")
                for song in pair:
                    covering_for = song.get("covering_for")
                    sub_marker = f" (for {covering_for})" if covering_for else ""
                    md(f"- **{song['title']}** ({song['artist']}) - Lead: {song['lead_vocals']}{sub_marker}")
                md("\n" + "-" * 40)
            else:
                md(f"\n### ⏸️ BREAK {s_idx + 1} (Silent Break - 10 mins)\n")
                md("-" * 40)
                
    if encores:
        md("## ENCORES")
        md(TABLE_HEADER)
        md(TABLE_DIVIDER)
        for idx, song in enumerate(encores):
            md(format_md_row(song, idx))

        encore_dur = sum(parse_length(s["length"]) for s in encores)
        encore_trans = (len(encores) - 1) * TRANSITION_BUFFER_SECONDS
        total_music_seconds += encore_dur
        total_trans_seconds += encore_trans
        md(f"\n**Encore Music Duration**: {format_length(encore_dur)} | **Transitions**: {format_length(encore_trans)} | **Total**: {format_length(encore_dur + encore_trans)}")
        md("-" * 40)
        
    total_breaks_sec = num_breaks * 10 * 60

    scheduled_titles = {s["title"] for set_s in sets_songs for s in set_s}
    scheduled_titles |= {s["title"] for s in encores}
    for pair in break_songs_sets:
        scheduled_titles |= {s["title"] for s in pair}

    all_scheduled = [s for set_s in sets_songs for s in set_s] + encores
    for pair in break_songs_sets:
        all_scheduled.extend(pair)

    # Floor sheet: the whole running order in performance order, breaks
    # interleaved where they actually fall rather than appended at the end.
    floor_blocks = []
    for s_idx, set_s in enumerate(sets_songs):
        floor_blocks.append((f"SET {s_idx + 1}", set_s))
        if s_idx < num_sets - 1 and args.breaks == "acoustic" and s_idx < len(break_songs_sets):
            floor_blocks.append((f"BREAK {s_idx + 1} (Acoustic)", break_songs_sets[s_idx]))
    if encores:
        floor_blocks.append(("ENCORES", encores))

    md()
    for line in render_floor_sheet_lines(floor_blocks, missing=missing_names, subs=subs):
        md(line)

    md()
    for line in render_request_list_lines(all_songs, scheduled_titles, args.date,
                                          args.martin_out, args.david_out, subs=subs,
                                          missing=missing_names):
        md(line)

    # ---------------------------------------------------------------
    # Write files
    # ---------------------------------------------------------------
    stats_lines = render_stats_lines(
        sum(len(s) for s in sets_songs) + len(encores) + len(break_songs_sets) * 2,
        total_music_seconds, total_trans_seconds, total_breaks_sec,
        f" (Target: {format_length(total_gig_seconds)})", all_scheduled)
    md_content = md_buf.getvalue().replace(STATS_PLACEHOLDER, "\n".join(stats_lines), 1)
    sys.stdout.write(md_content)

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(f"\n✅ Saved markdown  → {os.path.abspath(md_path)}", file=sys.stderr)

    # Check the finished setlist against the band's rules (check_setlist.py)
    # and say what's wrong. Never blocks the write: the band can knowingly
    # override a rule, and the output is how they find out they have.
    # Imported here, not at the top: check_setlist imports this module (via apply_substitution).
    import check_setlist
    check_setlist.report(md_path)

    pdf_path = None
    try:
        import render_pdf
        pdf_path = render_pdf.render(md_path)
        print(f"✅ Saved PDF       → {pdf_path}", file=sys.stderr)
    except Exception as e:
        print(f"⚠️  PDF generation skipped ({e})", file=sys.stderr)

    # Only sync real gigs (named via --date/--location) to the shared Drive folder —
    # ad-hoc/test runs fall back to a setlist_<timestamp> stem and shouldn't clutter it.
    if pdf_path and (args.date or args.location):
        sync_pdf_to_drive(pdf_path)

def cut_window(n):
    """0-based positions a set's emergency cut may occupy: the back half of
    the set, never its closer — the cut is "one of the last songs", dropped
    late when the night is running long. tag_emergency_cuts() searches a
    narrower window for its own pick (it also skips the second-to-last), but
    the band hand-picks the second-to-last song routinely (Respect at Can
    Bar and Empire), so that's allowed here."""
    return range(n // 2, n - 1)


def has_cut_slot(set_songs, segue_titles):
    """True if the set's cut window holds at least one song outside a segue
    chain. If it doesn't, tag_emergency_cuts() has no legal pick and no way
    to make one: only the running order can fix it."""
    return any(set_songs[i]["title"].lower() not in segue_titles for i in cut_window(len(set_songs)))


def tag_emergency_cuts(sets_songs, segue_groups):
    segue_titles = {title.lower() for group in segue_groups for title in group}
    updated_sets = []
    
    for s_idx, set_songs in enumerate(sets_songs):
        eligible_idx = None
        start_search = len(set_songs) - 3
        end_search = len(set_songs) // 2
        
        # Pass 1a: Strict constraints & preferred emergency cut
        for idx in range(start_search, end_search - 1, -1):
            if 0 < idx < len(set_songs) - 1:
                song = set_songs[idx]
                if song["title"].lower() not in segue_titles and song["opener"] == "No" and song["closer"] == "No":
                    if song.get("preferred_emergency_cut") == "Yes":
                        eligible_idx = idx
                        break
                        
        # Pass 1b: Strict constraints & any
        if eligible_idx is None:
            for idx in range(start_search, end_search - 1, -1):
                if 0 < idx < len(set_songs) - 1:
                    song = set_songs[idx]
                    if song["title"].lower() not in segue_titles and song["opener"] == "No" and song["closer"] == "No":
                        eligible_idx = idx
                        break
                        
        # Pass 2a: Relax opener/closer constraints & preferred emergency cut
        if eligible_idx is None:
            for idx in range(start_search, end_search - 1, -1):
                if 0 < idx < len(set_songs) - 1:
                    song = set_songs[idx]
                    if song["title"].lower() not in segue_titles:
                        if song.get("preferred_emergency_cut") == "Yes":
                            eligible_idx = idx
                            break
                            
        # Pass 2b: Relax opener/closer constraints & any
        if eligible_idx is None:
            for idx in range(start_search, end_search - 1, -1):
                if 0 < idx < len(set_songs) - 1:
                    song = set_songs[idx]
                    if song["title"].lower() not in segue_titles:
                        eligible_idx = idx
                        break
                        
        # Pass 2c: the second-to-last song, if it isn't in a segue chain. The
        # passes above skip it so the cut usually lands a little earlier, but
        # it's inside the cut window (cut_window) and is always
        # better than cutting into a segue chain.
        if eligible_idx is None and len(set_songs) >= 3:
            idx = len(set_songs) - 2
            if set_songs[idx]["title"].lower() not in segue_titles:
                eligible_idx = idx

        # Pass 3a: Relax segue constraint & preferred emergency cut
        if eligible_idx is None:
            for idx in range(start_search, end_search - 1, -1):
                if 0 < idx < len(set_songs) - 1:
                    song = set_songs[idx]
                    if song.get("preferred_emergency_cut") == "Yes":
                        eligible_idx = idx
                        break
                        
        # Pass 3b: Relax segue constraint & any
        if eligible_idx is None:
            for idx in range(start_search, end_search - 1, -1):
                if 0 < idx < len(set_songs) - 1:
                    eligible_idx = idx
                    break
                    
        updated_set = []
        for idx, song in enumerate(set_songs):
            song_copy = dict(song)
            song_copy["emergency_cut"] = (idx == eligible_idx)
            updated_set.append(song_copy)
        updated_sets.append(updated_set)
        
    return updated_sets

# Lead-vocal shares the solver aims for, with a full band. vocal_targets()
# rescales them over whoever is present.
BASE_VOCAL_PCTS = {"Lauren": 0.5, "Jon": 0.3, "Martin": 0.1, "David": 0.1}
# How much each set's own split counts next to the whole gig's. Below 1: the
# gig-wide split comes first, and a set that drifts (Pub 78 had Lauren on 11
# of Set 1's 18) is the tiebreaker the solver leans on after that.
SET_BALANCE_WEIGHT = 0.5
# The report flags a set where a vocalist's share is this far off target.
SET_BALANCE_TOLERANCE = 0.10
SET_VOCAL_BALANCE_ROW = "Set Vocal Balance"


def vocal_targets(martin_out=False, david_out=False):
    """{vocalist: target share of leads}; an absent vocalist's share is 0 and
    the rest are scaled up proportionally."""
    present = [v for v in BASE_VOCAL_PCTS
               if not (v == "Martin" and martin_out) and not (v == "David" and david_out)]
    total = sum(BASE_VOCAL_PCTS[v] for v in present)
    return {v: (BASE_VOCAL_PCTS[v] / total if v in present else 0.0) for v in BASE_VOCAL_PCTS}


def get_balance_score(sets_songs, targets):
    """The solver's vocals score (lower is better): how far the whole gig's
    lead split is from `targets`, plus SET_BALANCE_WEIGHT times how far each
    set's own split is, averaged over the sets. A one-set gig scores as before."""
    gig = get_vocalist_score([s for ss in sets_songs for s in ss], targets)
    per_set = [get_vocalist_score(ss, targets) for ss in sets_songs if ss]
    if not per_set:
        return gig
    return gig + SET_BALANCE_WEIGHT * sum(per_set) / len(per_set)


def format_set_vocal_balance(sets_songs, targets):
    """Status cell for the "Set Vocal Balance" row: each set's lead counts,
    and ⚠️ if anyone's share of a set is more than SET_BALANCE_TOLERANCE off
    their target. Used by build_setlist.py and apply_substitution.py."""
    parts, off = [], []
    for i, ss in enumerate(sets_songs, 1):
        counts = {}
        for s in ss:
            counts[s["lead_vocals"]] = counts.get(s["lead_vocals"], 0) + 1
        order = [v for v in targets if targets[v] > 0 or counts.get(v)]
        order += sorted(v for v in counts if v not in order)
        parts.append(f"Set {i}: " + " · ".join(f"{v} {counts.get(v, 0)}" for v in order))
        n = len(ss) or 1
        for v in order:
            share = counts.get(v, 0) / n
            if abs(share - targets.get(v, 0.0)) > SET_BALANCE_TOLERANCE:
                off.append(f"{v} {share:.0%} of Set {i}")
    detail = ". ".join(parts)
    if off:
        return f"⚠️ Uneven ({detail}. Off target: {', '.join(off)})"
    return f"✅ Satisfied ({detail})"


def get_vocalist_score(songs_list, targets):
    counts = {}
    total = len(songs_list)
    if total == 0:
        return float('inf')
    for s in songs_list:
        counts[s["lead_vocals"]] = counts.get(s["lead_vocals"], 0) + 1
    score = 0.0
    for v, target in targets.items():
        actual = counts.get(v, 0) / total
        score += (actual - target) ** 2
    return score

if __name__ == "__main__":
    main()
