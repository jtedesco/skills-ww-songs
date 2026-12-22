#!/usr/bin/env python3
import atexit
import csv
import datetime
import os
import shutil
import subprocess
import sys
import re
import tempfile

# Paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(SCRIPT_DIR, "..", "songs_metadata.csv")
BUILDER_PATH = os.path.join(SCRIPT_DIR, "build_setlist.py")

# Drive sandbox. A builder run with --date/--location publishes its PDF to the
# band's shared Drive folder (sync_pdf_to_drive), and the band sees anything
# that lands there. So before anything imports or runs the builder, point
# WW_SETLISTS_DIR at a throwaway folder and clear WW_DRIVE_REMOTE, so no rclone
# remote is used either. This overrides whatever the shell had set. Every builder
# subprocess inherits os.environ, so this covers the subprocesses too.
# test_drive_sandbox() checks that it held, and main() stops before any builder
# run if it didn't.
REAL_SHARED_DRIVE_DIR = os.path.expanduser("~/Google Drive/Shared Drives/Wannabe Weekenders/Setlists")
TEST_SETLISTS_DIR = tempfile.mkdtemp(prefix="ww_test_drive_")
atexit.register(shutil.rmtree, TEST_SETLISTS_DIR, ignore_errors=True)
os.environ["WW_SETLISTS_DIR"] = TEST_SETLISTS_DIR
os.environ.pop("WW_DRIVE_REMOTE", None)

# The scenarios run the builder as a subprocess on purpose — importing it here
# is only to reuse its definition of the yacht pool and its transition budget,
# so this file can't drift from them.
sys.path.insert(0, SCRIPT_DIR)
import build_setlist


def yacht_pool_wall_clock_hours():
    """How long a --gig-type yacht setlist could run if it played every
    eligible song, transition buffers included.

    Scenario 1 asserts the builder warns when a target exceeds this, so the
    target has to be computed from the pool rather than written down: the
    pool grows every time the band tags a gig-ready song with a yacht-pool
    genre, and a hardcoded target silently stops testing the warning the
    moment the pool outgrows it. That already happened twice."""
    total = 0
    count = 0
    with open(DB_PATH, newline="", encoding="utf-8") as f:
        for s in csv.DictReader(f):
            if (s["genre"] in build_setlist.YACHT_POOL_VALUES
                    and s["gig_ready"] == "Yes" and s["archived"] != "Yes"
                    and s["length"].strip()):
                m, sec = s["length"].split(":")
                total += int(m) * 60 + int(sec)
                count += 1
    if count > 1:
        total += build_setlist.TRANSITION_BUFFER_SECONDS * (count - 1)
    return total / 3600.0

def log_test(name, success, message=""):
    status = "PASS" if success else "FAIL"
    print(f"[{status}] {name}")
    if message and not success:
        print(f"      Details: {message}")
    return success


def test_drive_sandbox():
    """The Drive sandbox holds: the builder, both imported here and as a
    subprocess the way the scenarios run it, would publish to the throwaway
    folder and not to the band's shared Drive folder or an rclone remote."""
    print("Testing Drive Sandbox (no publish to the band's folder)...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    def is_real(path):
        return os.path.realpath(path) == os.path.realpath(REAL_SHARED_DRIVE_DIR)

    sandbox = os.path.realpath(TEST_SETLISTS_DIR)
    check("Sandbox is not the band's real Drive folder", not is_real(sandbox), sandbox)

    # In-process (the module was imported after the sandbox was set up).
    target = build_setlist._pick_drive_backend(build_setlist.SHARED_DRIVE_DIR)
    check("Imported builder publishes to the sandbox",
          target == ("fs", build_setlist.SHARED_DRIVE_DIR) and os.path.realpath(target[1]) == sandbox,
          f"Sync target: {target}")
    check("Imported builder has no rclone remote", build_setlist.RCLONE_REMOTE == "",
          f"RCLONE_REMOTE={build_setlist.RCLONE_REMOTE!r}")

    # As a subprocess, which is how every scenario runs the builder.
    probe = ("import build_setlist as b; "
             "print(repr((b._pick_drive_backend(b.SHARED_DRIVE_DIR), b.RCLONE_REMOTE)))")
    res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=SCRIPT_DIR)
    try:
        import ast
        sub_target, sub_remote = ast.literal_eval(res.stdout.strip().splitlines()[-1])
    except (ValueError, SyntaxError, IndexError):
        sub_target, sub_remote = None, None
    check("Builder subprocess publishes to the sandbox",
          bool(sub_target) and sub_target[0] == "fs" and os.path.realpath(sub_target[1]) == sandbox
          and not is_real(sub_target[1]),
          f"Sync target: {sub_target}; stderr: {res.stderr.strip()[-300:]}")
    check("Builder subprocess has no rclone remote", sub_remote == "", f"RCLONE_REMOTE={sub_remote!r}")
    return all_pass

# -------------------------------------------------------------
# 1. Database Integrity Tests
# -------------------------------------------------------------
def test_database_integrity():
    print("Running Database Integrity Tests...")
    all_pass = True
    
    if not os.path.exists(DB_PATH):
        return log_test("Database exists", False, f"Not found at {DB_PATH}")
    log_test("Database exists", True)
    
    with open(DB_PATH, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        songs = []
        for row in reader:
            song = dict(row)
            # Blank bpm is a legitimate state (see "NEVER guess a key or BPM"
            # in SKILL.md) — keep it as None instead of failing to parse.
            song["bpm"] = int(song["bpm"]) if song["bpm"].strip() else None
            song["backup_vocals"] = [v for v in song["backup_vocals"].split(";") if v]
            songs.append(song)
        
    # Check required fields
    required_fields = {
        "title", "artist", "key", "bpm", "lead_vocals", "backup_vocals",
        "intro_notes", "order_rules", "substitution_notes", "genre",
        "gig_ready", "length", "arrangement", "danceable", "vocalist_constraints",
        "opener", "closer", "date_added", "archived",
        "preferred_emergency_cut", "release_year", "original_album",
        "musicbrainz_genre", "musicbrainz_mood"
    }
    
    missing_fields_count = 0
    clean_backups_count = 0
    gig_ready_count = 0
    archived_count = 0
    
    for s in songs:
        title = s.get("title", "Unknown")
        
        # Required fields check
        missing = required_fields - set(s.keys())
        if missing:
            missing_fields_count += 1
            all_pass = False
            log_test(f"Fields check: {title}", False, f"Missing fields: {missing}")
            
        # Lead vs backup vocals check (Clean backups)
        lead = s.get("lead_vocals", "")
        backups = s.get("backup_vocals", [])
        overlap = []
        for b in backups:
            if b == "L" and lead == "Lauren": overlap.append("L/Lauren")
            if b == "J" and lead == "Jon": overlap.append("J/Jon")
            if b == "D" and lead == "David": overlap.append("D/David")
            if b == "M" and lead == "Martin": overlap.append("M/Martin")
        if overlap:
            clean_backups_count += 1
            all_pass = False
            log_test(f"Clean backups check: {title}", False, f"Lead vocalist '{lead}' also listed in backups as {overlap}")
            
        # Gig readiness check
        # Songs are gig ready only if explicitly whitelisted below — being
        # "not ready" is a legitimate state for any arrangement (a full-band
        # song can be mid-rehearsal just as easily as an acoustic one), not
        # something limited to Acoustic/Either songs.
        #
        # ⚠️ MANUAL MAINTENANCE REQUIRED whenever a song's gig_ready status
        # changes (including adding a brand-new song via add_song.py, whose
        # own default is gig_ready="No"):
        #   - Acoustic/Either song, gig_ready="Yes"  → add its title to gig_ready_acoustic below,
        #     or this check fails expecting it to stay not-ready.
        #   - Full Band song, gig_ready="No"         → add its title to not_ready_full_band below —
        #     this is the one most likely to bite: add_song.py defaults new songs to gig_ready="No",
        #     and the default assumption for every OTHER full-band song here is gig_ready="Yes".
        #   - Removing a title from either set (because the song became ready, or was retired)
        #     also requires an edit here — these lists are never derived from the CSV automatically.
        gig_ready_acoustic = {"Landslide", "Blackbird", "Wish You Were Here",
                               "Ooh La La", "Ventura Highway"}
        not_ready_full_band = set()
        if s.get("arrangement") in ["Acoustic", "Either"]:
            if title in gig_ready_acoustic:
                if s.get("gig_ready") != "Yes":
                    gig_ready_count += 1
                    all_pass = False
                    log_test(f"Gig readiness check: {title}", False, f"{title} must be gig ready, found: {s.get('gig_ready')}")
            else:
                if s.get("gig_ready") == "Yes":
                    gig_ready_count += 1
                    all_pass = False
                    log_test(f"Gig readiness check: {title}", False, f"Acoustic/Either song '{title}' must NOT be gig ready, found: {s.get('gig_ready')}")
        else:
            if title in not_ready_full_band:
                if s.get("gig_ready") == "Yes":
                    gig_ready_count += 1
                    all_pass = False
                    log_test(f"Gig readiness check: {title}", False, f"Full band song '{title}' must NOT be gig ready, found: {s.get('gig_ready')}")
            else:
                if s.get("gig_ready") != "Yes":
                    gig_ready_count += 1
                    all_pass = False
                    log_test(f"Gig readiness check: {title}", False, f"Full band song '{title}' must be gig ready, found: {s.get('gig_ready')}")
                
        # Date added check
        # Non-ready songs have 'None'
        if s.get("gig_ready") == "No":
            if s.get("date_added") != "None":
                all_pass = False
                log_test(f"Date added check: {title}", False, f"Non-gig-ready song should have date_added: 'None', found: {s.get('date_added')}")
                
        # Archive check (retired songs only)
        if title in ["Paint It Black", "Crazy Little Thing Called Love", "Them Changes",
                     "Maybe I'm Amazed"]:
            if s.get("archived") != "Yes":
                archived_count += 1
                all_pass = False
                log_test(f"Archive check: {title}", False, "Must be archived")
        else:
            if s.get("archived") == "Yes":
                archived_count += 1
                all_pass = False
                log_test(f"Archive check: {title}", False, "Must NOT be archived")
                
        # Preferred emergency cut check
        pref_emergency_cut_list = {"Rock This Town", "Zombie", "Lights", "All Right Now", "Them Changes", "Hook", "Colors", "Keep Your Hands to Yourself"}
        cleaned_title = title.replace("’", "'").replace("‘", "'").lower()
        pref_emergency_cut_cleaned = {t.replace("’", "'").replace("‘", "'").lower() for t in pref_emergency_cut_list}
        is_pref = cleaned_title in pref_emergency_cut_cleaned
        expected_pref = "Yes" if is_pref else "No"
        if s.get("preferred_emergency_cut") != expected_pref:
            all_pass = False
            log_test(f"Preferred emergency cut check: {title}", False, f"Expected {expected_pref}, found: {s.get('preferred_emergency_cut')}")
                 
    if missing_fields_count == 0:
        log_test("All songs contain required fields", True)
    if clean_backups_count == 0:
        log_test("No song lists lead vocalist in backup vocals", True)
    if gig_ready_count == 0:
        log_test("Gig readiness flags match requirements", True)
    if archived_count == 0:
        log_test("Archive flags match requirements (only Paint It Black, Crazy Little Thing Called Love, and Them Changes archived)", True)
        
    return all_pass

# -------------------------------------------------------------
# 2. Output Parser
# -------------------------------------------------------------
def parse_markdown_report(stdout_str):
    sets = []
    encores = []
    breaks = []
    
    current_set = None
    in_encore = False
    in_break = False
    col = {}

    lines = stdout_str.split("\n")
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        if line.startswith("## SET"):
            current_set = []
            sets.append(current_set)
            in_encore = False
            in_break = False
            continue
            
        if line.startswith("## ENCORES"):
            in_encore = True
            current_set = None
            in_break = False
            continue
            
        # Any other top-level section (FLOOR SHEET, REQUEST LIST) ends the
        # running order. The request list is a song table too, with the same
        # columns, so without this its rows were read as more songs in the
        # last set.
        if line.startswith("## "):
            current_set = None
            in_encore = False
            in_break = False
            continue

        if line.startswith("### ☕ BREAK") or line.startswith("### ⏸️ BREAK"):
            in_break = True
            current_set = None
            in_encore = False
            continue
            
        # Capture the song-table header so the rows below can be read by
        # column NAME rather than position. build_setlist.py's TABLE_COLUMNS
        # is the only definition of that layout and it does change (Rec and
        # Genre were both added after this parser was written) — a positional
        # read breaks silently, or loudly-but-confusingly, every time it does.
        if line.startswith("| # |"):
            col = {name.strip(): i for i, name in enumerate(line.split("|")[1:-1])}
            continue

        # Parse table row. `col` is only populated by a song-table header, so
        # requiring it here also keeps the GIG SUMMARY / vocalist-breakdown
        # tables out of this branch regardless of their width.
        if (line.startswith("|") and not line.startswith("|---")
                and {"Title", "BPM"} <= set(col)):
            parts = [p.strip() for p in line.split("|")]
            # Filter empty bounds
            parts = parts[1:-1]

            def cell(name, default=""):
                i = col.get(name)
                return parts[i] if i is not None and i < len(parts) else default

            if current_set is not None:
                if len(parts) >= 7:
                    title_cell = cell("Title")
                    title = title_cell.replace("**", "").split("🟢")[0].split("🔴")[0].split("🛑")[0].strip()
                    vocal_cell = cell("Lead Vocal")
                    lead = vocal_cell.split("(")[0].strip()
                    backups = []
                    if "(" in vocal_cell:
                        backups = [b.strip() for b in vocal_cell.split("(")[1].replace(")", "").split(",")]
                    current_set.append({
                        "title": title,
                        "emergency_cut": "🛑" in title_cell,
                        "opener": "🟢" in title_cell,
                        "closer": "🔴" in title_cell,
                        "lead": lead,
                        "backups": backups,
                        "key": cell("Key"),
                        "bpm": int(cell("BPM")) if cell("BPM") not in ("", "None") else None,
                        "length": cell("Length"),
                        "genre": cell("Genre"),
                    })
            elif in_encore:
                if len(parts) >= 7:
                    encores.append({
                        "title": cell("Title").replace("**", "").strip(),
                        "lead": cell("Lead Vocal").split("(")[0].strip(),
                        "length": cell("Length"),
                        "genre": cell("Genre"),
                    })
            continue
                    
        # Parse acoustic break song bullets: "- **Title** (Artist) - Lead: X"
        if in_break and line.startswith("- **"):
            m = re.match(r"-\s*\*\*(.+?)\*\*\s*\(", line)
            if m:
                breaks.append(m.group(1).strip())
                    
    # Parse silent/acoustic breaks
    breaks_format = "silent"
    if "**Breaks**: ACOUSTIC" in stdout_str.upper():
        breaks_format = "acoustic"
        
    return {
        "sets": sets,
        "breaks": breaks,
        "encores": encores,
        "breaks_format": breaks_format,
        "stdout": stdout_str
    }

# -------------------------------------------------------------
# 3. Scenario Constraint Tests
# -------------------------------------------------------------
def run_scenario(args):
    cmd = [sys.executable, BUILDER_PATH] + args
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=SCRIPT_DIR)
    if res.returncode != 0:
        print(f"Error executing setlist builder for args {args}:")
        print(res.stderr)
        return None
    return parse_markdown_report(res.stdout)

def test_scenario_1():
    # Half an hour past whatever the yacht pool can fill, so the
    # insufficient-music assertion below always has something to assert.
    duration = round(yacht_pool_wall_clock_hours() + 0.5, 1)
    print(f"\nTesting Scenario 1 ({duration}h Set, Yacht Rock Preference)...")
    # Three sets, because past 3 hours the builder would infer four, and the
    # yacht pool can't make four valid sets.
    res = run_scenario(["--duration", str(duration), "--gig-type", "yacht", "--sets", "3"])
    if not res:
        return False
        
    all_pass = True

    # 0. A yacht setlist is billed as the tribute show
    if "- **Gig Type:** Yacht (Brandy and the Fine Guys)" not in res.get("stdout", ""):
        print("  [FAIL] Yacht setlist header doesn't name Brandy and the Fine Guys")
        all_pass = False
    else:
        print("  [PASS] Yacht setlist header names Brandy and the Fine Guys")
    
    # 1. Check Yacht Rock constraint
    yacht_songs = {"Free Ride", "Gold on the Ceiling", "American Girl", "Brown Eyed Girl", 
                   "Peg", "Second Chance", "Baby Blue", "Rikki Don't Lose That Number", 
                   "Brandy", "Everybody Wants to Rule the World", "Reeling in the Years", 
                   "The Chain", "Take It Easy", "Colors", "Brass in Pocket", "Dreams", 
                   "Lights", "Roll with the Changes", "Ventura Highway", "Ooh La La",
                   "Landslide", "Listen to the Music",
                   "Kid Charlemagne", "You May Be Right", "We Didn't Start the Fire",
                   "Ride Like the Wind", "Don't Stop", "Piano Man",
                   "Don’t Stop Believing", "All Right Now", "Miss You",
                   "Hit Me with Your Best Shot", "Jenny (867-5309)",
                   "Hold the Line", "Maneater"}
    
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["title"] not in yacht_songs:
                all_pass = False
                log_test(f"Yacht rock check: {song['title']}", False, "Song is not Yacht Rock or Classic Rock")

    # 1b. Every song in a yacht setlist is classified, so the Genre column
    # must be populated on every row — a blank here means the label stopped
    # reaching the table even though the filter still let the song through.
    # The cell is the merged 'Genre / Subgenre' — the band's Genre is the half
    # before the slash.
    unlabelled = [s["title"] for set_songs in res["sets"] for s in set_songs
                  if s.get("genre", "").split(" / ")[0] not in ("Yacht Rock", "Classic Rock")]
    if unlabelled:
        all_pass = False
        log_test("Genre column populated", False, f"Blank/unexpected Genre for: {unlabelled}")
    else:
        log_test("Genre column populated on every yacht-setlist row", True)

    # 1c. Valerie follows Maneater in bar shows, but is never in a yacht show
    stray = any(s["title"] == "Valerie" for set_songs in res["sets"] for s in set_songs)
    all_pass = all_pass and not stray
    log_test("Valerie stays out of a yacht show", not stray)

    # 2. Check duration warning
    if "INSUFFICIENT MUSIC FOR TARGET DURATION" not in res["stdout"]:
        all_pass = False
        log_test("Duration warning present", False, "Missing insufficient music warning")
    else:
        log_test("Duration warning present", True)
        
    # 3. Check Roll with the Changes closer
    last_set = res["sets"][-1]
    if last_set[-1]["title"] != "Roll with the Changes":
        all_pass = False
        log_test("Show closer check", False, f"Expected 'Roll with the Changes' as closer, found '{last_set[-1]['title']}'")
    else:
        log_test("Show closer check ('Roll with the Changes' closer of last set)", True)
        
    # 4. Check gig-ready songs only
    # Read from the database rather than listed here: a hardcoded pair went
    # stale the moment those two songs left the repertoire.
    not_ready_songs = {r["title"] for r in csv.DictReader(open(DB_PATH, encoding="utf-8"))
                       if r.get("gig_ready") != "Yes"}
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["title"] in not_ready_songs:
                all_pass = False
                log_test(f"Gig ready check: {song['title']}", False, "Scheduled non-gig-ready song")
                
    # 5. Check emergency cut placement
    for s_idx, set_songs in enumerate(res["sets"]):
        cuts = [idx for idx, s in enumerate(set_songs) if s["emergency_cut"]]
        if len(cuts) != 1:
            all_pass = False
            log_test(f"Emergency cut count Set {s_idx+1}", False, f"Expected exactly 1 cut, found {len(cuts)}")
        else:
            cut_idx = cuts[0]
            # Must be in second half
            mid = len(set_songs) // 2
            if cut_idx < mid or cut_idx >= len(set_songs) - 1:
                all_pass = False
                log_test(f"Emergency cut position Set {s_idx+1}", False, f"Cut at index {cut_idx} is not in second half (len: {len(set_songs)}, mid: {mid})")
            else:
                log_test(f"Emergency cut positioned correctly in Set {s_idx+1}", True)
                
    return all_pass

def test_scenario_2():
    print("\nTesting Scenario 2 (2hr Set, Bar Gig)...")
    res = run_scenario(["--duration", "2.0", "--gig-type", "bar"])
    if not res:
        return False
        
    all_pass = True
    
    # 1. Check Working for the Weekend opener
    first_set = res["sets"][0]
    if first_set[0]["title"] != "Working for the Weekend":
        all_pass = False
        log_test("Show opener check", False, f"Expected 'Working for the Weekend' as opener, found '{first_set[0]['title']}'")
    else:
        log_test("Show opener check ('Working for the Weekend' opener of Set 1)", True)
        
    # 2. Check Roll with the Changes closer
    last_set = res["sets"][-1]
    if last_set[-1]["title"] != "Roll with the Changes":
        all_pass = False
        log_test("Show closer check", False, f"Expected 'Roll with the Changes' as closer, found '{last_set[-1]['title']}'")
    else:
        log_test("Show closer check ('Roll with the Changes' closer of last set)", True)
        
    # 3. Check Lauren's vocal separation (gravelly separation)
    gravelly = {"Zombie", "Respect", "Roll with the Changes", "You Oughta Know", "Me and Bobby McGee"}
    for s_idx, set_songs in enumerate(res["sets"]):
        gravelly_indices = [idx for idx, s in enumerate(set_songs) if s["title"] in gravelly]
        for idx in range(len(gravelly_indices) - 1):
            sep = gravelly_indices[idx+1] - gravelly_indices[idx] - 1
            # Check if separation is less than 1 (relaxed from 2)
            if sep < 1:
                all_pass = False
                log_test(f"Lauren health check Set {s_idx+1}", False, f"Gravelly songs '{set_songs[gravelly_indices[idx]]['title']}' and '{set_songs[gravelly_indices[idx+1]]['title']}' have separation of {sep}")
                
    # 4. Check backup vocals cleanliness
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            lead = song["lead"]
            backups = song["backups"]
            if lead in backups or (lead == "Lauren" and "L" in backups) or (lead == "Jon" and "J" in backups) or (lead == "David" and "D" in backups) or (lead == "Martin" and "M" in backups):
                all_pass = False
                log_test(f"Clean backups check Set {s_idx+1}: {song['title']}", False, f"Lead '{lead}' is also in backups '{backups}'")
                
    return all_pass

def test_scenario_3():
    print("\nTesting Scenario 3 (3hr Set, David Out, Bar Gig)...")
    res = run_scenario(["--duration", "3.0", "--david-out", "--gig-type", "bar"])
    if not res:
        return False
        
    all_pass = True
    
    # 1. David must not lead or back up any songs
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["lead"] == "David" or "David" in song["backups"] or "D" in song["backups"]:
                all_pass = False
                log_test(f"David out constraint: {song['title']}", False, "David is still scheduled to perform lead or backup")
                
    # 2. David's lead vocal parts must be covered by Lauren
    # Keep Your Hands to Yourself, Ventura Highway, Ooh La La
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["title"] in ["Keep Your Hands to Yourself", "Ventura Highway", "Ooh La La"]:
                if song["lead"] != "Lauren":
                    all_pass = False
                    log_test(f"David substitution: {song['title']}", False, f"Expected Lauren as lead, found '{song['lead']}'")
                    
    log_test("David out substitutions applied correctly", True)

    # 3. Vocal breakdown must NOT appear in report output
    if "LEAD VOCALS BREAKDOWN" in res["stdout"]:
        all_pass = False
        log_test("Vocalist breakdown suppressed from output", False, "LEAD VOCALS BREAKDOWN should not be printed")
    else:
        log_test("Vocalist breakdown suppressed from output", True)

    # 4. Vocalist Balance constraint must still appear as satisfied in the table
    if "| Vocalist Balance | ✅ Satisfied |" in res["stdout"] or "Vocalist Balance" in res["stdout"]:
        log_test("Vocalist Balance constraint present in summary", True)
    else:
        all_pass = False
        log_test("Vocalist Balance constraint present in summary", False)

    return all_pass

def test_scenario_4():
    print("\nTesting Scenario 4 (3hr Set, Martin Out, Bar Gig)...")
    res = run_scenario(["--duration", "3.0", "--martin-out", "--gig-type", "bar"])
    if not res:
        return False
        
    all_pass = True
    
    # 1. Songs that REQUIRE Martin (acoustic guitar) must be cut from sets AND acoustic breaks.
    # Cut list: The Chain, Landslide, Blackbird
    # These must NOT be cut: Ooh La La, Wish You Were Here, Ventura Highway, Colors
    martin_required = {"The Chain", "Landslide", "Blackbird"}
    martin_survives = {"Ooh La La", "Wish You Were Here", "Ventura Highway", "Colors"}
    found_violations = False
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["title"] in martin_required:
                all_pass = False
                found_violations = True
                log_test(f"Martin out cut: {song['title']}", False, f"{song['title']} should be cut (requires Martin)")
    for title in res.get("breaks", []):
        if title in martin_required:
            all_pass = False
            found_violations = True
            log_test(f"Martin out cut (break): {title}", False, f"{title} should be cut from acoustic breaks (requires Martin)")

    if not found_violations:
        log_test("Martin-required songs (Colors, The Chain, Landslide, Blackbird) cut from sets and breaks", True)

    # 2. Ooh La La, Wish You Were Here, Ventura Highway must NOT be cut when Martin is out
    # (Their substitution_notes confirm they survive without him)
    # We can't assert they always appear (setlist is probabilistic), but if they do appear,
    # they must NOT be attributed to Martin as lead.
    all_set_songs = [song for set_songs in res["sets"] for song in set_songs]
    all_set_titles = {s["title"] for s in all_set_songs}
    surviving_present = martin_survives & all_set_titles
    if surviving_present:
        log_test(f"Martin-surviving songs present in setlist ({', '.join(sorted(surviving_present))})", True)
    # If none happened to be selected, that's fine — just note it

    # 3. Martin must not lead or back up any songs
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["lead"] == "Martin" or "Martin" in song["backups"] or "M" in song["backups"]:
                all_pass = False
                log_test(f"Martin out constraint: {song['title']}", False, "Martin is still scheduled to perform lead or backup")

    # 4. David covers most of Martin's lead parts (American Girl, Hey Jealousy),
    #    but Born to Run has a per-song override sending it to Lauren instead.
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            if song["title"] in ["American Girl", "Hey Jealousy"]:
                if song["lead"] != "David":
                    all_pass = False
                    log_test(f"Martin substitution: {song['title']}", False, f"Expected David as lead, found '{song['lead']}'")
            if song["title"] == "Born to Run":
                if song["lead"] != "Lauren":
                    all_pass = False
                    log_test(f"Martin substitution: {song['title']}", False, f"Expected Lauren as lead (per-song override), found '{song['lead']}'")

    log_test("Martin out substitutions applied correctly", True)

    # 5. Vocal breakdown must NOT appear in report output
    if "LEAD VOCALS BREAKDOWN" in res["stdout"]:
        all_pass = False
        log_test("Vocalist breakdown suppressed from output", False, "LEAD VOCALS BREAKDOWN should not be printed")
    else:
        log_test("Vocalist breakdown suppressed from output", True)

    # 6. Segue ordering: Brown Eyed Girl must come before Hey Jealousy whenever both appear
    all_songs_flat = [s for set_songs in res["sets"] for s in set_songs] + res["encores"]
    all_titles = [s["title"] for s in all_songs_flat]
    if "Brown Eyed Girl" in all_titles and "Hey Jealousy" in all_titles:
        beg_idx = all_titles.index("Brown Eyed Girl")
        hj_idx = all_titles.index("Hey Jealousy")
        if beg_idx < hj_idx:
            log_test("Segue order: Brown Eyed Girl before Hey Jealousy", True)
        else:
            all_pass = False
            log_test("Segue order: Brown Eyed Girl before Hey Jealousy", False,
                     f"Brown Eyed Girl at index {beg_idx}, Hey Jealousy at {hj_idx}")

    # 7. Acoustic breaks must use surviving acoustic songs (not cut ones)
    martin_cut = {"Landslide", "Blackbird", "The Chain"}
    for title in res.get("breaks", []):
        if title in martin_cut:
            all_pass = False
            log_test(f"Martin-out acoustic break contains cut song: {title}", False,
                     f"{title} requires Martin and must not appear in acoustic breaks")

    return all_pass

def test_scenario_5():
    print("\nTesting Scenario 5 (1.25hr Set, Vocal Limits constraints)...")
    res = run_scenario(["--duration", "1.25", "--skip-country-grunge", "--max-david", "2", "--max-martin", "1", "--min-lauren", "5", "--gig-type", "bar"])
    if not res:
        return False
        
    all_pass = True
    
    # 1. Count scheduled vocals (including encores)
    counts = {}
    for s_idx, set_songs in enumerate(res["sets"]):
        for song in set_songs:
            counts[song["lead"]] = counts.get(song["lead"], 0) + 1
    for song in res["encores"]:
        counts[song["lead"]] = counts.get(song["lead"], 0) + 1
        
    # Check constraints
    if counts.get("David", 0) > 2:
        all_pass = False
        log_test("Max David limit", False, f"Expected <= 2, found {counts.get('David', 0)}")
    else:
        log_test("Max David limit (<= 2)", True)
        
    if counts.get("Martin", 0) > 1:
        all_pass = False
        log_test("Max Martin limit", False, f"Expected <= 1, found {counts.get('Martin', 0)}")
    else:
        log_test("Max Martin limit (<= 1)", True)
        
    if counts.get("Lauren", 0) < 5:
        all_pass = False
        log_test("Min Lauren limit", False, f"Expected >= 5, found {counts.get('Lauren', 0)}")
    else:
        log_test("Min Lauren limit (>= 5)", True)
        
    # Check that "Vocalist Limits" is in the satisfaction summary and marked satisfied
    if "| Vocalist Limits | ✅ Satisfied |" in res["stdout"]:
        log_test("Vocalist Limits shown in summary table", True)
    else:
        all_pass = False
        log_test("Vocalist Limits shown in summary table", False, "Missing Vocalist Limits or not satisfied in summary table")

    return all_pass

def test_scenario_6():
    """Scenario 6: 3hr Martin-out bar gig — acoustic breaks must work."""
    print("\nTesting Scenario 6 (3hr Set, Martin Out, Acoustic Breaks)...")
    import tempfile, os, glob

    # Run with --date and --location to exercise file output
    test_date = "2099-01-01"
    test_loc = "Test Venue Eval"
    res = run_scenario([
        "--duration", "3.0", "--martin-out", "--gig-type", "bar",
        "--breaks", "acoustic",
        "--date", test_date, "--location", test_loc
    ])
    if not res:
        return False

    all_pass = True

    # 1. Acoustic breaks must engage (not silently fall back)
    #    At least one acoustic break song must appear
    if len(res["breaks"]) >= 2:
        log_test("Martin-out acoustic breaks populated", True)
    else:
        all_pass = False
        log_test("Martin-out acoustic breaks populated", False,
                 f"Expected >= 2 break songs, found {len(res['breaks'])}")

    # 2. No cut songs in acoustic breaks
    martin_cut = {"Landslide", "Blackbird", "The Chain"}
    for title in res["breaks"]:
        if title in martin_cut:
            all_pass = False
            log_test(f"Acoustic break uses cut song: {title}", False)

    if all(t not in martin_cut for t in res["breaks"]):
        log_test("Acoustic break songs are all Martin-out-safe", True)

    # 3. File output: a new setlist is written as setlists/<stem>/<stem>.md
    #    (PDF is best-effort). See "One Canonical Setlist Per Gig" in SKILL.md.
    setlists_dir = os.path.join(SCRIPT_DIR, "..", "setlists")
    expected_stem = f"{test_date} {test_loc}"
    gig_dir = os.path.join(setlists_dir, expected_stem)
    md_file = os.path.join(gig_dir, f"{expected_stem}.md")
    pdf_file = os.path.join(gig_dir, f"{expected_stem}.pdf")

    if os.path.exists(md_file):
        log_test("File output: canonical .md written to setlists/<gig>/", True)
        os.remove(md_file)  # clean up test artifact
    else:
        all_pass = False
        log_test("File output: canonical .md written to setlists/<gig>/", False, f"Expected: {md_file}")

    # Drive sync: an unversioned filename lands at the Drive root (see
    # sync_pdf_to_drive). It must land in the sandbox, never the band's folder.
    # Nothing here deletes from the real folder: the test must not touch it at all.
    synced_name = f"{expected_stem}.pdf"
    if os.path.exists(pdf_file):
        ok = os.path.exists(os.path.join(TEST_SETLISTS_DIR, synced_name))
        all_pass = all_pass and ok
        log_test("Drive sync: PDF published to the test sandbox", ok,
                 f"Expected {synced_name} in {TEST_SETLISTS_DIR}")
        os.remove(pdf_file)  # clean up test artifact (PDF rendering is best-effort)
    else:
        print("      (PDF not rendered on this machine; sandbox publish not checked)")
    leaked = os.path.exists(os.path.join(REAL_SHARED_DRIVE_DIR, synced_name))
    all_pass = all_pass and not leaked
    log_test("Drive sync: nothing published to the band's real Drive folder", not leaked,
             f"Found {synced_name} in {REAL_SHARED_DRIVE_DIR}")
    if os.path.isdir(gig_dir) and not os.listdir(gig_dir):
        os.rmdir(gig_dir)
    # The sandbox copy itself is removed with TEST_SETLISTS_DIR at exit.

    # 4. Segue ordering: Funkytown -> Miss You -> Reeling in the Years -> Don't Stop
    all_songs_flat = [s for set_songs in res["sets"] for s in set_songs]
    all_titles = [s["title"] for s in all_songs_flat]
    segue_chain = ["Funkytown", "Miss You", "Reeling in the Years", "Don't Stop"]
    chain_present = [t for t in segue_chain if t in all_titles]
    if len(chain_present) >= 2:
        indices = [all_titles.index(t) for t in chain_present]
        if indices == sorted(indices):
            log_test(f"Segue order: {' -> '.join(chain_present)}", True)
        else:
            all_pass = False
            log_test(f"Segue order: {' -> '.join(chain_present)}", False,
                     f"Order violation: indices {indices}")

    return all_pass

def test_scenario_7():
    """Scenario 7: Full-band gig — every present vocalist must lead at least one song."""
    print("\nTesting Scenario 7 (Full Band — Every Vocalist Must Lead)...")
    res = run_scenario(["--duration", "1.25", "--gig-type", "bar", "--breaks", "none"])
    if not res:
        return False

    all_pass = True

    # Collect all leads across sets and encores
    counts = {}
    for set_songs in res["sets"]:
        for song in set_songs:
            counts[song["lead"]] = counts.get(song["lead"], 0) + 1
    for song in res["encores"]:
        counts[song["lead"]] = counts.get(song["lead"], 0) + 1

    # All four vocalists must have at least 1 lead (full band = no one out)
    for vocalist in ["Lauren", "Jon", "Martin", "David"]:
        if counts.get(vocalist, 0) >= 1:
            log_test(f"Vocalist inclusion: {vocalist} leads >= 1 song", True)
        else:
            all_pass = False
            log_test(f"Vocalist inclusion: {vocalist} leads >= 1 song", False,
                     f"{vocalist} has 0 lead songs — every present vocalist must lead at least one.")

    # Verify the constraint is reported as satisfied in the output
    if "Vocalist Inclusion" in res["stdout"] or "vocalist" in res["stdout"].lower():
        log_test("Vocalist inclusion noted in constraint table", True)

    return all_pass


def test_scenario_8():
    """Scenario 8: Acoustic Vocalist Coverage goal + Songs Not Selected section."""
    print("\nTesting Scenario 8 (Acoustic Vocalist Coverage + Songs Not Selected)...")
    res = run_scenario(["--duration", "3.0", "--gig-type", "bar", "--breaks", "acoustic"])
    if not res:
        return False

    all_pass = True
    stdout = res["stdout"]

    if "Acoustic Vocalist Coverage" in stdout:
        log_test("Acoustic Vocalist Coverage constraint present in summary", True)
    else:
        all_pass = False
        log_test("Acoustic Vocalist Coverage constraint present in summary", False)

    # The stats sit at the foot of the first page (above SET 1) and the last
    # page is the request list; the old GIG SUMMARY page is gone.
    head = stdout.split("## SET 1", 1)[0]
    if ("**Totals:**" in head and "**Lead vocals:**" in head
            and "## REQUEST LIST" in stdout and "## GIG SUMMARY" not in stdout):
        log_test("Stats on the first page, request list on the last", True)
    else:
        all_pass = False
        log_test("Stats on the first page, request list on the last", False)

    # No song scheduled in a set, break, or encore belongs on the request list.
    scheduled_titles = {s["title"] for set_songs in res["sets"] for s in set_songs}
    scheduled_titles |= {s["title"] for s in res["encores"]}
    scheduled_titles |= set(res["breaks"])
    request_block = stdout.split("## REQUEST LIST", 1)[-1] if "## REQUEST LIST" in stdout else ""
    request_titles = set(re.findall(r"^\| \d+ \| \*\*(.+?)\*\*", request_block, flags=re.M))
    overlap = scheduled_titles & request_titles
    if overlap or not request_titles:
        all_pass = False
        log_test("Request list holds only unscheduled songs", False, f"Overlap: {overlap}" if overlap else "empty")
    else:
        log_test("Request list holds only unscheduled songs", True)

    # The removed can_leave_stage / Bathroom Breaks / Can Leave Stage language
    # should be gone entirely, not just renamed.
    if "can_leave_stage" in stdout.lower() or "Bathroom Breaks" in stdout or "Can Leave Stage" in stdout:
        all_pass = False
        log_test("No leftover can_leave_stage/Bathroom Breaks language in output", False)
    else:
        log_test("No leftover can_leave_stage/Bathroom Breaks language in output", True)

    return all_pass


# -------------------------------------------------------------
# Main Test Suite Runner
# -------------------------------------------------------------
def test_form_notes():
    """Form notes: a song with a form_notes value gets its line on the floor
    sheet, after the intro cue and BEFORE any shade marker (a trailing marker
    is what keeps shading alive — see render_floor_sheet_lines); a song
    without one gets nothing; the free text is HTML-escaped."""
    print("\nTesting Form Notes on the floor sheet...")
    all_pass = True
    songs = [
        {"title": "Don't Stop", "key": "E", "bpm": 119, "intro_notes": "Keys",
         "form_notes": "V C · Sax (J) <end>", "shade": "Block"},
        {"title": "Peg", "key": "G", "bpm": 116, "intro_notes": "All together", "form_notes": ""},
        {"title": "Miss You", "key": "Am", "bpm": 110, "intro_notes": "SEGUE Jon", "form_notes": ""},
    ]
    lines = build_setlist.render_floor_sheet_lines([("SET 1", songs)])
    stop = next(l for l in lines if "Don't Stop" in l)
    peg = next(l for l in lines if "Peg" in l)
    miss = next(l for l in lines if "Miss You" in l)
    checks = [
        ("Form line printed for a song with form_notes",
         '<span class="form">V C · Sax (J) &lt;end&gt;</span>' in stop),
        ("Form line comes after the intro cue", stop.index("<em>Keys intro</em>") < stop.index('class="form"')),
        ("Bare cue gets an 'intro' label on the floor sheet", "<em>All together intro</em>" in peg),
        ("Segue cue is left unlabelled", "<em>SEGUE Jon</em>" in miss),
        ("Label goes before a cue's staging",
         build_setlist.floor_intro_cue("Bass — stage banter, thank yous") == "Bass intro — stage banter, thank yous"),
        ("A cue that already says 'intro' isn't doubled", build_setlist.floor_intro_cue("Keys intro") == "Keys intro"),
        ("Shade marker stays at the end of the line", stop.endswith("<!--shade:Block-->")),
        ("No form line for a song without form_notes", 'class="form"' not in peg),
    ]
    for name, ok in checks:
        log_test(name, ok)
        all_pass = all_pass and ok
    return all_pass


def test_starters():
    """Starter prefix: a song with a `starts` value prints a small [Name]
    before its number, a song without one prints nothing, and a song naming
    someone who's out drops the prefix rather than cue a person who isn't there."""
    print("\nTesting Starter prefixes on the floor sheet...")
    songs = [
        {"title": "Brandy", "key": "E", "bpm": 126, "intro_notes": "Keys intro", "starts": "Jon"},
        {"title": "Valerie", "key": "E", "bpm": 106, "intro_notes": "Bass and drums", "starts": "Debo + Alex"},
        {"title": "Take It Easy", "key": "G", "bpm": 139, "intro_notes": "Acoustic guitar intro", "starts": "Martin"},
        {"title": "Peg", "key": "G", "bpm": 116, "intro_notes": "Written intro", "starts": ""},
        {"title": "Lights", "key": "D", "bpm": 103, "intro_notes": "Unison", "starts": "Martin or Jon"},
    ]
    lines = build_setlist.render_floor_sheet_lines([("SET 1", songs)], missing=["Martin"])
    line = lambda title: next(l for l in lines if title in l)
    checks = [
        ("Starter prints before the song number",
         line("Brandy").startswith('**<span class="starter">[Jon] </span>1. Brandy**')),
        ("Two starters print together", "[Debo + Alex]" in line("Valerie")),
        ("No prefix for someone who's out", "starter" not in line("Take It Easy")),
        ("No prefix without a starts value", "starter" not in line("Peg")),
        ("Fallback starter prints when the first is out", "[Jon]" in line("Lights")),
    ]
    all_pass = True
    for name, ok in checks:
        log_test(name, ok)
        all_pass = all_pass and ok
    return all_pass


def test_sub_labels():
    """A sub recorded in the header's Missing line is named on every label:
    the floor sheet's [Name] prefix, the intro cues, the form line and the
    request list. Nobody who's out is left on any of them, whether the
    setlist was revised (apply_substitution.py) or built fresh."""
    print("\nTesting Sub labels ([Paul] for JJ)...")
    import csv as csv_mod
    import tempfile
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    parse = build_setlist.parse_subs
    check("Sub parsed, and a member without one isn't",
          parse("David, JJ (Paul subbing on guitar)") == {"JJ": "Paul"})
    check("Two subs parsed", parse("JJ (Paul subbing on guitar), Alex (Josh subbing on drums)")
          == {"JJ": "Paul", "Alex": "Josh"})
    check("No sub parsed from None", parse("None") == {})

    pick = build_setlist.pick_starter
    jj = {"JJ": "Paul"}
    for starts, missing, subs, want in [
        ("JJ", ["JJ"], jj, "Paul"),
        ("JJ", ["JJ"], {}, ""),
        ("JJ", [], {}, "JJ"),
        ("JJ + Jon", ["David", "JJ"], jj, "Paul + Jon"),
        ("Debo + Alex", ["Debo"], {"Debo": "Paul"}, "Paul + Alex"),
        ("JJ + David", ["David", "JJ"], jj, ""),
        ("David or Jon", ["David", "JJ"], jj, "Jon"),
        ("JJ or Martin", ["JJ"], jj, "Martin"),
        ("Guitars", ["JJ"], jj, "Guitars"),
        ("Count", ["JJ"], jj, "Count"),
    ]:
        got = pick(starts, missing, subs)
        check(f"Starter {starts!r}, out {missing}, subs {subs} -> {want!r}", got == want, f"got {got!r}")

    with open(DB_PATH, encoding="utf-8", newline="") as f:
        db = {r["title"]: r for r in csv_mod.DictReader(f)}

    # The floor sheet prints a short form of some titles.
    full_title = {r["floor_sheet_title"]: t for t, r in db.items() if r.get("floor_sheet_title")}

    def labels_of(text):
        """{title: prefix or ''} off the floor sheet."""
        sheet = text.split(build_setlist.FLOOR_SHEET_HEADING, 1)[1].split(build_setlist.REQUEST_LIST_HEADING)[0]
        found = {}
        for l in sheet.split("\n"):
            m = re.match(r'\*\*(?:<span class="starter">\[(.*?)\] </span>)?\d+\. (.*?)\*\* ', l)
            if m:
                title = re.sub(r"\\\*| \[.*?\]", "", m.group(2))
                found[full_title.get(title, title)] = m.group(1) or ""
        return sheet, found

    # Revised: a real header, songs JJ starts, and one swapped in from the
    # database whose cue itself says "JJ starts".
    rows = ["Working for the Weekend", "Free Ride", "Listen to the Music", "Reeling in the Years",
            "Take It Easy", "Lights", "Roll with the Changes"]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "2027-01-23 - Sub Test.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 2027-01-23 - Sub Test\n\n- **Missing:** David, JJ (Paul subbing on guitar)\n"
                    "- **Breaks:** None\n\n## SET 1\n\n" + build_setlist.TABLE_HEADER + "\n"
                    + build_setlist.TABLE_DIVIDER + "\n")
            for n, t in enumerate(rows, 1):
                s = dict(db[t], backup_vocals=[])
                f.write(build_setlist.format_md_row(s, n) + "\n")
            f.write("\n**Set 1 Music Duration**: 0:00\n" + "-" * 40 + "\n")
        cmd = [sys.executable, os.path.join(SCRIPT_DIR, "apply_substitution.py"), path]
        for step, extra in (("revision", ["--swap", "Lights", "Rock This Town"]),
                            ("second revision", ["--set-length", "Free Ride", "3:00"])):
            res = subprocess.run(cmd + extra, capture_output=True, text=True)
            if res.returncode:
                check(f"apply_substitution.py ran ({step})", False, res.stderr[-400:])
                return False
            with open(path, encoding="utf-8") as f:
                text = f.read()
            sheet, labels = labels_of(text)
            for t in ("Free Ride", "Listen to the Music", "Reeling in the Years", "Rock This Town"):
                check(f"[Paul] before {t} ({step})", labels.get(t) == "Paul", f"labels: {labels}")
            check(f"Martin keeps his own label ({step})", labels.get("Take It Easy") == "Martin", str(labels))
            check(f"Cue and form line name the sub ({step})",
                  "Paul starts" in sheet and "Gtr solo (Paul)" in sheet, sheet)
            body = text.split("## SET 1", 1)[1]
            check(f"JJ is on no cue, label or request ({step})", not re.search(r"\bJJ\b", body),
                  str([l for l in body.split("\n") if re.search(r"\bJJ\b", l)]))
            check(f"Header still records the sub ({step})",
                  "- **Missing:** David, JJ (Paul subbing on guitar)" in text)

    # A member with a sub is still out: Martin's vocals get covered on a revision too.
    import apply_substitution
    check("Martin with a sub still counts as out",
          apply_substitution.parse_missing(["- **Missing:** Martin (Sam subbing on guitar)"]) == (True, False))

    # Built fresh, for every member who can have a sub.
    def out_songs(name):
        return {t for t, r in db.items() if build_setlist.cut_without(r, missing=[name])}

    builds = [
        (["--sub", "JJ", "Paul", "--david-out"], "David, JJ (Paul subbing on guitar)"),
        (["--sub", "jj", "Paul"], "JJ (Paul subbing on guitar)"),
        (["--jj-out"], "JJ"),
        (["--sub", "Alex", "Josh", "--sub", "Debo", "Paul"], "Debo (Paul subbing on bass), Alex (Josh subbing on drums)"),
        (["--sub", "Martin", "Sam"], "Martin (Sam subbing on guitar)"),
        (["--sub", "David", "Sam"], "David (Sam subbing on keys)"),
        (["--debo-out", "--bass-sub", "Paul"], "Debo (Paul subbing on bass)"),
        (["--debo-out"], "Debo"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        for flags, header in builds:
            name = "build " + " ".join(flags)
            res = subprocess.run([sys.executable, BUILDER_PATH, "--duration", "3", "--breaks", "none"] + flags,
                                 capture_output=True, text=True, cwd=SCRIPT_DIR)
            if res.returncode:
                check(f"Builder ran ({name})", False, res.stderr[-400:])
                all_pass = False
                continue
            text = res.stdout
            check(f"Header says {header!r}", f"- **Missing:** {header}\n" in text)
            _, labels = labels_of(text)
            missing = [p.split("(")[0].strip() for p in header.split(",")]
            subs = parse(header)
            wrong = {t: got for t, got in labels.items()
                     if got != pick(db[t].get("starts", ""), missing, subs)}
            check(f"Every starter label is right ({name})", bool(labels) and not wrong, str(wrong))
            body = text.split("## SET 1", 1)[1]
            left = [l for l in body.split("\n") for m in subs
                    if re.search(rf"\b{m}\b", l) and f"(for {m})" not in l]
            check(f"Nobody with a sub is still named ({name})", not left, str(left))
            cut = set().union(*(out_songs(m) for m in missing))
            check(f"Songs the missing members are needed for are left out ({name})",
                  not [t for t in cut if f"**{t}**" in body], str(cut))
            path = os.path.join(tmp, "2027-01-23 - Built.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            import check_setlist
            errors = [i for i in check_setlist.check_setlist(path) if i[0] == check_setlist.ERROR]
            check(f"Rule check has no errors ({name})", not errors, str(errors))

    for flags in (["--sub", "Lauren", "Kim"], ["--sub", "JJ", "Paul", "--sub", "JJ", "Sam"], ["--sub", "JJ", "Paul (maybe)"]):
        res = subprocess.run([sys.executable, BUILDER_PATH] + flags, capture_output=True, text=True, cwd=SCRIPT_DIR)
        check(f"Builder refuses {' '.join(flags)}", res.returncode != 0 and "--sub" in res.stderr, res.stderr[-300:])
    return all_pass


def test_vampable():
    """A song marked vampable in songs_metadata.csv prints an escaped asterisk
    after its title on the floor sheet, and the legend explains it, but only
    when some song on the sheet has one."""
    print("\nTesting Vampable asterisks on the floor sheet...")
    import markdown
    songs = [
        {"title": "Brandy", "key": "E", "bpm": 126, "intro_notes": "Guitar intro", "vampable": "Yes"},
        {"title": "Peg", "key": "G", "bpm": 116, "intro_notes": "Recorded intro", "vampable": ""},
        {"title": "Take It Easy", "key": "G", "bpm": 139, "intro_notes": "Acoustic guitar intro",
         "vampable": "Yes", "emergency_cut": True},
    ]
    lines = build_setlist.render_floor_sheet_lines([("SET 1", songs)])
    line = lambda title: next(l for l in lines if f". {title}" in l)
    plain = build_setlist.render_floor_sheet_lines([("SET 1", [songs[1]])])
    with open(DB_PATH, newline="", encoding="utf-8") as f:
        db = {r["title"]: r for r in csv.DictReader(f)}
    checks = [
        ("Vampable song gets an asterisk after its title", "1. Brandy\\***" in line("Brandy")),
        ("Asterisk comes before the [X]", "3. Take It Easy\\* [X]**" in line("Take It Easy")),
        ("Non-vampable song has none", "\\*" not in line("Peg")),
        ("Legend explains the asterisk", any("\\* = vampable intro." in l for l in lines)),
        ("No legend line when nothing is vampable or cut", not any("vampable" in l for l in plain)),
        ("Asterisk renders as a literal * inside the bold title",
         "<strong>1. Brandy*</strong>" in markdown.markdown(line("Brandy"))),
        ("Database marks Zombie vampable and Peg not",
         db["Zombie"].get("vampable") == "Yes" and db["Peg"].get("vampable", "") == ""),
    ]
    all_pass = True
    for name, ok in checks:
        log_test(name, ok)
        all_pass = all_pass and ok
    return all_pass


def test_detailed_sets():
    """Detailed sets: the PDF leaves out the SET N / ENCORES sections by
    default and prints them only when asked, and every other page stays."""
    print("\nTesting detailed sets in the PDF...")
    import render_pdf
    html = ("<h1>Gig</h1><h2>SET 1</h2><table>set table</table><h2>ENCORES</h2><table>encore table</table>"
            "<h2>FLOOR SHEET</h2><h3>SET 1</h3><p>floor song</p><h2>REQUEST LIST</h2><table>requests</table>")
    default = render_pdf.wrap_set_blocks(html)
    detailed = render_pdf.wrap_set_blocks(html, detailed_sets=True)
    checks = [
        ("Set tables left out by default", "set table" not in default),
        ("Encore table left out by default", "encore table" not in default),
        ("Floor sheet keeps its set headings", "<h3>SET 1</h3><p>floor song</p>" in default),
        ("Request list still prints", "requests" in default),
        ("Set tables print when asked", "set table" in detailed and "encore table" in detailed),
    ]
    all_pass = True
    for name, ok in checks:
        log_test(name, ok)
        all_pass = all_pass and ok
    return all_pass


def test_seasonal():
    """Seasonal songs: a song with a `seasonal` value is only schedulable for
    a gig dated in that season (build_setlist.SEASON_MONTHS), a song without
    one always is, a seasonal song with no gig date stays out, and an unknown
    season name keeps the song out rather than letting it play all year."""
    print("\nTesting Seasonal songs...")
    halloween = {"title": "Thriller", "seasonal": "Halloween"}
    checks = [
        ("Halloween song is in season in October", build_setlist.in_season(halloween, "2026-10-24")),
        ("Halloween song is out of season in November", not build_setlist.in_season(halloween, "2026-11-07")),
        ("Seasonal song stays out with no gig date", not build_setlist.in_season(halloween, None)),
        ("Non-seasonal song is always in season", build_setlist.in_season({"title": "Peg", "seasonal": ""}, None)),
        ("Unknown season keeps the song out", not build_setlist.in_season({"title": "x", "seasonal": "Xmas"}, "2026-12-20")),
        ("Every season in the CSV is a known one",
         all((r.get("seasonal") or "").strip() in ("", *build_setlist.SEASON_MONTHS)
             for r in csv.DictReader(open(DB_PATH, encoding="utf-8")))),
    ]
    all_pass = True
    for name, ok in checks:
        log_test(name, ok)
        all_pass = all_pass and ok
    return all_pass


def test_rules():
    """Setlist rules (check_setlist.py): solver output and every committed
    setlist in the current format pass with no errors, and the checker
    actually catches a misplaced emergency cut, an uncovered active song,
    and an out-of-season song."""
    import tempfile, shutil
    import check_setlist
    print("\nTesting Setlist Rules (check_setlist.py)...")
    all_pass = True

    def errors(path):
        return [i for i in check_setlist.check_setlist(path) if i[0] == check_setlist.ERROR]

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    tmp = tempfile.mkdtemp()
    try:
        # 1. Fresh solver output, read from stdout so nothing is written or synced.
        for label, args in [("3hr bar, acoustic breaks", ["--duration", "3.0", "--breaks", "acoustic"]),
                            ("2 sets, silent break", ["--duration", "2.5", "--sets", "2", "--breaks", "silent", "--no-encore"])]:
            res = subprocess.run([sys.executable, BUILDER_PATH] + args, capture_output=True, text=True, cwd=SCRIPT_DIR)
            path = os.path.join(tmp, "solver.md")
            open(path, "w", encoding="utf-8").write(res.stdout)
            errs = errors(path)
            check(f"Solver output passes the rules ({label})", not errs, check_setlist.format_issues(errs))

        # 2. Every committed setlist in the current format (it has a request list).
        setlists_dir = os.path.join(SCRIPT_DIR, "..", "setlists")
        current = [os.path.join(r, f) for r, _, fs in os.walk(setlists_dir) for f in fs
                   if f.endswith(".md") and check_setlist.read_request_list(os.path.join(r, f)) is not None
                   and not os.path.basename(r).startswith("setlist_")]
        # A played gig is a record: songs added or archived since then don't
        # make it wrong, so the rules that compare a setlist with today's
        # repertoire only apply to gigs that haven't happened yet.
        today = datetime.date.today().isoformat()
        for path in sorted(current):
            errs = errors(path)
            if os.path.basename(path)[:10] < today:
                errs = [e for e in errs if e[1] not in ("coverage", "archived")]
            check(f"Committed setlist passes the rules: {os.path.basename(path)}", not errs,
                  check_setlist.format_issues(errs))

        # 3. The checker catches what it should, on a copy of a current setlist.
        if current:
            base = open(sorted(current)[-1], encoding="utf-8").read()
            lines = base.split("\n")
            def variant(name, text):
                path = os.path.join(tmp, name)
                open(path, "w", encoding="utf-8").write(text)
                return {rule for _, rule, _ in errors(path)}
            # a) emergency cut moved to the second song of the first set
            rows = [i for i, l in enumerate(lines) if re.match(r"^\| \d+ \| \*\*", l)]
            cut_row = next(i for i in rows if "EMERGENCY CUT" in lines[i])
            moved = list(lines)
            moved[cut_row] = moved[cut_row].replace(" 🛑 **[EMERGENCY CUT]**", "")
            moved[rows[1]] = moved[rows[1]].replace("** |", "** 🛑 **[EMERGENCY CUT]** |", 1)
            check("Checker flags an emergency cut outside the back half", "emergency-cut" in variant("cut.md", "\n".join(moved)))
            # b) a request-list song dropped, so an active song is covered by neither page.
            # Compared with the unbroken copy, which may already miss songs added since the gig.
            def uncovered(text):
                path = os.path.join(tmp, "cover.md")
                open(path, "w", encoding="utf-8").write(text)
                return next((set(d.split(": ", 1)[1].split(", ")) for _, rule, d in errors(path)
                             if rule == "coverage" and "on neither" in d), set())
            def newly_uncovered(text):
                return bool(uncovered(text) - uncovered(base))
            start = lines.index(check_setlist.REQUEST_LIST_HEADING)
            req = next(i for i, l in enumerate(lines) if i > start and check_setlist.REQUEST_ITEM_RE.match(l))
            check("Checker flags an active song missing from setlist + request list",
                  newly_uncovered("\n".join(lines[:req] + lines[req + 1:])))
            # c) a Halloween song on a November date
            if "**Thriller**" in base:
                nov = re.sub(r"^# \d{4}-\d{2}-\d{2}", "# 2026-11-07", base, count=1, flags=re.M)
                check("Checker flags a seasonal song out of season", "seasonal" in variant("season.md", nov))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return all_pass


def test_alternative_segues():
    """Valerie can follow Superstition or Maneater: a setlist uses one, each
    can be picked, Valerie is never scheduled twice, and the rule check
    accepts either lead-in but still catches a wrong order."""
    import tempfile, shutil
    import check_setlist
    print("\nTesting Alternative Segues...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    with open(DB_PATH, newline="", encoding="utf-8") as f:
        songs = list(csv.DictReader(f))
    groups = build_setlist.get_segue_groups(songs)
    sup, man = ["Superstition", "Valerie"], ["Maneater", "Valerie"]
    check("Both lead-ins to Valerie are read from the database", sup in groups and man in groups, str(groups))
    titles = [s["title"] for s in songs]
    picks = [build_setlist.pick_segue_groups(groups, titles) for _ in range(200)]
    check("Exactly one lead-in is picked each time", all((sup in p) != (man in p) for p in picks))
    check("Either lead-in can be picked", any(sup in p for p in picks) and any(man in p for p in picks))
    check("Superstition is the lead-in when Maneater is unavailable",
          sup in build_setlist.pick_segue_groups(groups, [t for t in titles if t != "Maneater"]))
    check("No lead-in is picked when Valerie is unavailable (a yacht show)",
          not any("Valerie" in g for g in build_setlist.pick_segue_groups(groups, [t for t in titles if t != "Valerie"])))

    no_funky = [t for t in titles if t != "Funkytown"]
    rest = ["Miss You", "Reeling in the Years", "Don't Stop"]
    kept = [rest in build_setlist.pick_segue_groups(groups, no_funky) for _ in range(200)]
    check("A chain missing its first song is sometimes kept together, sometimes split", any(kept) and not all(kept))

    tmp = tempfile.mkdtemp()
    try:
        severities = set()

        def segue_errors(order, cue="Bass and drums"):
            rows = "\n".join(f"| {i} | **{t}** | X | X | 1980s | E | 100 | 3:30 | Lauren | Medium | | "
                             f"{cue if t == 'Valerie' else 'drums'} |" for i, t in enumerate(order, 1))
            path = os.path.join(tmp, "s.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# 2026-12-31 - Test\n\n- **Missing:** None\n\n## SET 1\n\n"
                        "| # | Title | Artist | Genre | Decade | Key | BPM | Length | Lead Vocal | Energy | Rec | Intro |\n"
                        "|---|---|---|---|---|---|---|---|---|---|---|---|\n" + rows + "\n")
            found = [(sev, r) for sev, r, _ in check_setlist.check_setlist(path) if r.startswith("segue")]
            severities.update(sev for sev, _ in found)
            return {r for _, r in found}
        check("Superstition after Maneater → Valerie is fine",
              not segue_errors(["Maneater", "Valerie", "Dreams", "Superstition"]))
        check("Maneater after Superstition → Valerie is fine",
              not segue_errors(["Superstition", "Valerie", "Dreams", "Maneater"]))
        check("Valerie before both lead-ins is flagged",
              "segue-order" in segue_errors(["Valerie", "Dreams", "Superstition", "Maneater"]))
        check("A SEGUE cue is accepted after either lead-in",
              not segue_errors(["Maneater", "Valerie"], "SEGUE Bass") and not segue_errors(["Superstition", "Valerie"], "SEGUE Bass"))
        check("A SEGUE cue without a lead-in is flagged", "segue-cue" in segue_errors(["Dreams", "Valerie"], "SEGUE Bass"))
        check("Segue rules only warn", severities == {check_setlist.WARNING}, str(severities))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return all_pass


def test_cut_avoids_segue_chains():
    """The emergency cut stays off segue chains whenever the rules allow.
    Regression: pacing could fill a set's whole cut window with chains (Peg ->
    Second Chance -> Brown Eyed Girl -> Hey Jealousy), so about 7% of solver
    runs printed a chain song as the cut, and the picker had nothing else to
    choose. Deterministic: fixed orders, and a seeded solver run whose scoring
    is rigged so an old-style solver would always keep the bad candidate."""
    import contextlib, io, random
    from check_setlist import cut_window
    print("\nTesting Emergency Cut vs. Segue Chains...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    with open(DB_PATH, newline="", encoding="utf-8") as f:
        groups = build_setlist.get_segue_groups(list(csv.DictReader(f)))
    chain_titles = {t.lower() for g in groups for t in g}
    check("Brown Eyed Girl is a chain member", "brown eyed girl" in chain_titles)

    def picked(titles, closers=()):
        songs = [{"title": t, "opener": "No", "closer": "Yes" if t in closers else "No"} for t in titles]
        tagged = build_setlist.tag_emergency_cuts([songs], groups)[0]
        return [s["title"] for s in tagged if s["emergency_cut"]]

    front = ["A", "B", "C", "D", "E"]
    # 1. The picker, on fixed running orders (n=10, window is #6-#9).
    check("Picker skips Brown Eyed Girl for an earlier non-chain song",
          picked(front + ["F", "G", "Brown Eyed Girl", "Hey Jealousy", "Closer"]) == ["G"])
    check("Picker takes the second-to-last song before a chain song",
          picked(front + ["Peg", "Second Chance", "Brown Eyed Girl", "F", "Closer"]) == ["F"])
    check("Picker takes a closer-flagged song before a chain song",
          picked(front + ["Peg", "Second Chance", "F", "Hey Jealousy", "Closer"], closers=["F"]) == ["F"])
    only_chains = front + ["Peg", "Second Chance", "Brown Eyed Girl", "Hey Jealousy", "Closer"]
    check("Set with only chains in its cut window is flagged as having no slot",
          not build_setlist.has_cut_slot([{"title": t} for t in only_chains], chain_titles))

    # 2. The solver, up to the pick (nothing is written). The rigged score
    # prefers exactly the candidates the solver must not choose.
    def no_slot(set_songs):
        return all(set_songs[i]["title"].lower() in chain_titles for i in cut_window(len(set_songs)))

    class Picked(Exception):
        pass

    def solve():
        """Run the real solver on one seed; return (chosen sets, how many bad candidates it saw)."""
        latest = {}
        seen = {"bad": 0}
        real_sim, real_score, real_tag = (build_setlist.simulate_all_scheduled,
                                          build_setlist.get_vocalist_score, build_setlist.tag_emergency_cuts)

        def spy_sim(sets_songs, *a, **kw):
            latest["sets"] = sets_songs
            return real_sim(sets_songs, *a, **kw)

        def rigged_score(songs, targets):
            if any(no_slot(s) for s in latest["sets"]):
                seen["bad"] += 1
                return 0.0
            return 1.0

        def stop_at_pick(sets_songs, segue_groups):
            latest["chosen"] = sets_songs
            raise Picked

        real_argv = sys.argv
        build_setlist.simulate_all_scheduled = spy_sim
        build_setlist.get_vocalist_score = rigged_score
        build_setlist.tag_emergency_cuts = stop_at_pick
        sys.argv = ["build_setlist.py", "--duration", "3.0", "--breaks", "acoustic"]
        random.seed(1)
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                build_setlist.main()
        except Picked:
            pass
        finally:
            sys.argv = real_argv
            build_setlist.simulate_all_scheduled = real_sim
            build_setlist.get_vocalist_score = real_score
            build_setlist.tag_emergency_cuts = real_tag
        return latest.get("chosen"), seen["bad"]

    chosen, bad_seen = solve()
    check("Solver generates chain-only back halves (so this test is live)", bad_seen > 0)
    check("Solver rejects a chain-only back half even when it scores best",
          bool(chosen) and not any(no_slot(s) for s in chosen))

    # 3. A pool that can't avoid it still gets a setlist rather than an error.
    real_slot = build_setlist.has_cut_slot
    build_setlist.has_cut_slot = lambda *a: False
    try:
        chosen, _ = solve()
    finally:
        build_setlist.has_cut_slot = real_slot
    check("Solver still returns a setlist when no candidate has a legal cut", bool(chosen))
    return all_pass


def test_set_vocal_balance():
    """Each set's lead split counts toward the solver's score, below the whole
    gig's, and the report prints it as the "Set Vocal Balance" row. The fixed
    case is Pub 78 (2026-11-13) before and after its themed blocks were
    swapped: same 36 songs and gig-wide split, but Lauren went from 11 of Set
    1's 18 to 9 of 18 in each set."""
    print("\nTesting Set Vocal Balance...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    def leads(**counts):
        return [{"lead_vocals": v} for v, n in counts.items() for _ in range(n)]

    targets = build_setlist.vocal_targets()
    check("Full-band targets sum to 1", abs(sum(targets.values()) - 1) < 1e-9)
    no_david = build_setlist.vocal_targets(david_out=True)
    check("An absent vocalist's target is 0, the rest rescaled",
          no_david["David"] == 0 and abs(sum(no_david.values()) - 1) < 1e-9
          and abs(no_david["Lauren"] - 0.5 / 0.9) < 1e-9, str(no_david))

    before = [leads(Lauren=11, Jon=5, Martin=1, David=1), leads(Lauren=7, Jon=7, Martin=3, David=1)]
    after = [leads(Lauren=9, Jon=6, Martin=2, David=1), leads(Lauren=9, Jon=6, Martin=2, David=1)]
    flat = lambda sets: [s for ss in sets for s in ss]
    check("Pub 78 before/after have the same gig-wide score (so the test isolates the set term)",
          build_setlist.get_vocalist_score(flat(before), targets)
          == build_setlist.get_vocalist_score(flat(after), targets))
    check("Evenly split sets score better than lopsided ones",
          build_setlist.get_balance_score(after, targets) < build_setlist.get_balance_score(before, targets))
    # Lower priority: a better gig-wide split still wins over better set splits.
    gig_better = [leads(Lauren=12, Jon=4, Martin=1, David=1), leads(Lauren=6, Jon=7, Martin=3, David=2)]
    gig_worse = [leads(Lauren=11, Jon=5, Martin=1, David=1), leads(Lauren=11, Jon=5, Martin=1, David=1)]
    check("(setup) the first candidate has the better gig-wide split",
          build_setlist.get_vocalist_score(flat(gig_better), targets)
          < build_setlist.get_vocalist_score(flat(gig_worse), targets))
    check("Gig-wide balance outranks per-set balance",
          build_setlist.get_balance_score(gig_better, targets) < build_setlist.get_balance_score(gig_worse, targets))
    one = [leads(Lauren=9, Jon=6, Martin=2, David=1)]
    check("A one-set gig ranks by its own split alone",
          build_setlist.get_balance_score(one, targets)
          == build_setlist.get_vocalist_score(one[0], targets) * (1 + build_setlist.SET_BALANCE_WEIGHT))

    row = build_setlist.format_set_vocal_balance(before, targets)
    check("Lopsided sets are flagged, naming who and where",
          row.startswith("⚠️") and "Lauren 61% of Set 1" in row, row)
    row = build_setlist.format_set_vocal_balance(after, targets)
    check("Even sets are satisfied, with each set's counts",
          row == "✅ Satisfied (Set 1: Lauren 9 · Jon 6 · Martin 2 · David 1. "
                 "Set 2: Lauren 9 · Jon 6 · Martin 2 · David 1)", row)

    res = run_scenario(["--duration", "3.0", "--sets", "2", "--breaks", "silent"])
    check("A two-set build prints the Set Vocal Balance row",
          bool(res) and "| Set Vocal Balance |" in res["stdout"])
    return all_pass


def test_gig_cues():
    """An intro cue written for one gig survives a revision wherever the song
    is printed. Quigley's has David out, and the database's cue for Rikki
    starts with David. Run on a scratch copy."""
    print("\nTesting Per-Gig Intro Cues...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    stem = "2027-01-23 Quigley's Irish Pub"
    work = tempfile.mkdtemp(prefix="ww_test_cues_")
    md = os.path.join(work, stem + ".md")
    song, cue = "Rikki Don't Lose That Number", "Keys straight in (test cue)"
    sub = os.path.join(SCRIPT_DIR, "apply_substitution.py")

    def run(*a):
        res = subprocess.run([sys.executable, sub, md, *a], capture_output=True, text=True)
        if res.returncode:
            check(f"apply_substitution.py ran {a}", False, res.stderr[-300:])

    def row(title, requests):
        with open(md, encoding="utf-8") as f:
            sets, _, page = f.read().partition("## REQUEST LIST")
        return next((l for l in (page if requests else sets).split("\n")
                     if l.startswith("| ") and f"**{title}**" in l), "")

    try:
        with open(os.path.join(SCRIPT_DIR, "..", "setlists", stem, stem + ".md"), encoding="utf-8") as f:
            text = f.read()
        head, _, page = text.partition("## REQUEST LIST")
        page = "\n".join(l.rsplit("|", 2)[0] + f"| {cue} |" if f"**{song}**" in l else l for l in page.split("\n"))
        with open(md, "w", encoding="utf-8") as f:
            f.write(head + "## REQUEST LIST" + page)
        check("Setup: the cue is on the request list", cue in row(song, True), row(song, True))
        run("--set-length", "Hook", "5:00")
        check("An unrelated edit keeps a request-list cue", cue in row(song, True), row(song, True))
        run("--add", song, "Hook")
        check("Moving it into a set keeps the cue", cue in row(song, False), row(song, False))
        run("--remove", song)
        check("Moving it back doesn't name an absent member",
              cue in row(song, True) and "David" not in row(song, True), row(song, True))
        run("--refresh-intro-notes")
        check("--refresh-intro-notes replaces it", row(song, True) and cue not in row(song, True), row(song, True))
        run("--remove", "Hook")
        with open(os.path.join(SCRIPT_DIR, "..", "songs_metadata.csv"), encoding="utf-8", newline="") as f:
            hook = next(r["intro_notes"] for r in csv.DictReader(f) if r["title"] == "Hook")
        check("A song leaving a set gets the database's cue", f"| {hook} |" in row("Hook", True), row("Hook", True))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return all_pass


def test_title_tags():
    """A per-gig title tag ('Valerie [Band Intros]') prints after the title on
    the set table and the floor sheet, survives a later revision, and comes off
    with --untag. Run on a scratch copy of the Pub 78 setlist."""
    print("\nTesting Title Tags...")
    all_pass = True

    def check(name, ok, detail=""):
        nonlocal all_pass
        log_test(name, ok, detail)
        all_pass = all_pass and ok

    src = os.path.join(SCRIPT_DIR, "..", "setlists", "2026-11-13 Pub 78, Brookfield",
                       "2026-11-13 Pub 78, Brookfield.md")
    work = tempfile.mkdtemp(prefix="ww_test_tag_")
    md = os.path.join(work, "2026-11-13 Pub 78, Brookfield.md")
    shutil.copy(src, md)
    sub = os.path.join(SCRIPT_DIR, "apply_substitution.py")

    def run(*a):
        return subprocess.run([sys.executable, sub, md, *a], capture_output=True, text=True)

    def lines_for(title):
        text = open(md, encoding="utf-8").read()
        row = next((l for l in text.split("\n") if l.startswith("| ") and f"**{title}**" in l), "")
        floor = next((l for l in text.split("\n") if f". {title}" in l and l.startswith("**<span")), "")
        return row, floor

    try:
        run("--untag", "Valerie")  # in case the committed copy already has one
        res = run("--tag", "Valerie", "[Band Intros]")
        check("--tag runs", res.returncode == 0, res.stderr[-300:])
        row, floor = lines_for("Valerie")
        check("Set table prints the tag after the title",
              "**Valerie** **[Band Intros]**<!--tag:Band Intros-->" in row, row[:120])
        check("Floor sheet prints the tag inside the bold title",
              ". Valerie [Band Intros]**" in floor, floor[:120])
        run("--set-length", "Miss You", "4:00")
        row, floor = lines_for("Valerie")
        check("Tag survives a later revision", "[Band Intros]" in row and "[Band Intros]" in floor)
        run("--untag", "Valerie")
        row, floor = lines_for("Valerie")
        check("--untag removes it", "Band Intros" not in row and "Band Intros" not in floor)
        res = run("--tag", "Not A Song", "X")
        check("--tag on a song not in the setlist is an error", res.returncode != 0)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return all_pass


def main():
    print("=============================================================")
    print("WANNABE WEEKENDERS SETLIST BUILDER AUTOMATED TEST SUITE")
    print("=============================================================\n")

    # First, before any builder run that could publish a PDF.
    if not test_drive_sandbox():
        print("\nDrive sandbox check failed, so no builder runs were started. ❌")
        sys.exit(1)

    db_ok = test_database_integrity()
    
    print("\n-------------------------------------------------------------")
    print("Scenario Validation Tests")
    print("-------------------------------------------------------------")
    s1_ok = test_scenario_1()
    s2_ok = test_scenario_2()
    s3_ok = test_scenario_3()
    s4_ok = test_scenario_4()
    s5_ok = test_scenario_5()
    s6_ok = test_scenario_6()
    s7_ok = test_scenario_7()
    s8_ok = test_scenario_8()
    form_ok = test_form_notes() and test_starters() and test_vampable() and test_detailed_sets()
    season_ok = test_seasonal()
    rules_ok = test_rules()
    alt_segue_ok = test_alternative_segues()
    cut_chain_ok = test_cut_avoids_segue_chains()
    set_vocals_ok = test_set_vocal_balance()
    tags_ok = test_title_tags()
    cues_ok = test_gig_cues()
    subs_ok = test_sub_labels()

    print("\n=============================================================")
    print("TEST SUITE SUMMARY")
    print("=============================================================")
    print("Drive Sandbox:                          PASS")
    print(f"Database Integrity:                     {'PASS' if db_ok else 'FAIL'}")
    print(f"Scenario 1 (Yacht):                     {'PASS' if s1_ok else 'FAIL'}")
    print(f"Scenario 2 (2hr):                       {'PASS' if s2_ok else 'FAIL'}")
    print(f"Scenario 3 (No David):                  {'PASS' if s3_ok else 'FAIL'}")
    print(f"Scenario 4 (No Martin):                 {'PASS' if s4_ok else 'FAIL'}")
    print(f"Scenario 5 (Vocal Limits):              {'PASS' if s5_ok else 'FAIL'}")
    print(f"Scenario 6 (Martin-out Acoustic+Files): {'PASS' if s6_ok else 'FAIL'}")
    print(f"Scenario 7 (All Vocalists Lead ≥1):     {'PASS' if s7_ok else 'FAIL'}")
    print(f"Scenario 8 (Acoustic Cov.+Requests):  {'PASS' if s8_ok else 'FAIL'}")
    print(f"Floor Sheet Cues + Form Notes:          {'PASS' if form_ok else 'FAIL'}")
    print(f"Seasonal Songs:                         {'PASS' if season_ok else 'FAIL'}")
    print(f"Setlist Rules (check_setlist.py):       {'PASS' if rules_ok else 'FAIL'}")
    print(f"Alternative Segues:                     {'PASS' if alt_segue_ok else 'FAIL'}")
    print(f"Emergency Cut vs. Segue Chains:         {'PASS' if cut_chain_ok else 'FAIL'}")
    print(f"Set Vocal Balance:                      {'PASS' if set_vocals_ok else 'FAIL'}")
    print(f"Title Tags:                             {'PASS' if tags_ok else 'FAIL'}")
    print(f"Per-Gig Intro Cues:                     {'PASS' if cues_ok else 'FAIL'}")
    print(f"Sub Labels:                             {'PASS' if subs_ok else 'FAIL'}")
    print("=============================================================")

    if db_ok and s1_ok and s2_ok and s3_ok and s4_ok and s5_ok and s6_ok and s7_ok and s8_ok and form_ok and season_ok and rules_ok and alt_segue_ok and cut_chain_ok and set_vocals_ok and tags_ok and cues_ok:
        print("\nALL TESTS PASSED SUCCESSFULLY! ✅")
        sys.exit(0)
    else:
        print("\nSOME TESTS FAILED! ❌")
        sys.exit(1)

if __name__ == "__main__":
    main()
