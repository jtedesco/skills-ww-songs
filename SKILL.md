---
name: ww-band-songs
description: Master list of 50 cover band songs cross-referenced with genres, set opener/closer suitability, transitions, vocal roles, and gig substitution rules.
---

# Master Song List & Properties

This skill provides access to the master song database of **Wannabe Weekenders cover songs** (51+ and growing).

The full structured dataset containing song titles, artists, opener/closer roles, transition sequences, key/BPM details, vocal arrangements, playtimes, cleaned intro notes, song ordering rules (segue groupings), genre classifications (Yacht Rock / Classic Rock), gig readiness, arrangements (Acoustic / Full / Either), vocalist constraints, date added, archive status, and substitution rules is stored in `songs_metadata.csv`.

## Instrumentation Columns (Who Plays What)

To catch cases where a mid-song instrument switch would collide with a performer's next cue (e.g. someone still swapping guitars when they're supposed to be starting the next song), `songs_metadata.csv` has one column per stage part: `electric_guitar`, `acoustic_guitar` (both semicolon-separated — more than one person can be on the same part), `keys_1`, `keys_2`, `drums`, `bass`, `percussion`, `harmonica`, `accordion`, `sax`. A blank cell means nobody's on that part for that song — either it's unused, or that performer isn't active on the song (e.g. the acoustic/either-arrangement break songs, which only use a small subset of the band).

Fixed, never-switching assignments: Jon is always `keys_1` + vocals, Alex is always `drums`, Debo is always `bass`, JJ is always `electric_guitar`, Lauren is always vocals-only (no instrument column). None of these needs cross-checking against a song's notes — they're constant whenever that person is active on the song.

Martin switches between `electric_guitar` (his default) and `acoustic_guitar` on a fixed per-song list — currently: *Take It Easy*, *Me and Bobby McGee*, *Brown Eyed Girl*, *Baby Blue*, *Crazy Little Thing Called Love*, *The Chain*, *Colors* — plus every Acoustic/Either-arrangement break song where he's active (those are inherently acoustic performances). Check this list (or the per-song `intro_notes`/`substitution_notes`, which sometimes call out "Martin acoustic" explicitly) before adding a new song or changing Martin's part on an existing one — don't just default him to electric.

`keys_2`, `percussion`, `harmonica`, and `accordion` are David's remaining parts (he also covers `electric_guitar`/`acoustic_guitar` and vocals per-song), left blank for now and to be backfilled per-song rather than guessed. `sax` is Jon's (he's also on `keys_1`); so far the column is only filled in for *Maneater*.

## Floor Sheet Title Column

`songs_metadata.csv` has a `floor_sheet_title` column: an optional short form used **only** on the setlist's large-type FLOOR SHEET page, where a title too long for the column wraps to a second line and costs a slot. Blank (the normal case) means print the real `title`.

It is deliberately scoped to that one page — the set tables, the YouTube playlists, the first-page stats and the request list all keep the full title, so an abbreviation can't leak into a surface where nobody would recognise it. `render_floor_sheet_lines()` in `build_setlist.py` reads it directly for CSV-sourced songs; `apply_substitution.py` passes its own resolver, because its song dicts are parsed back out of the printed `.md` table and don't carry the column.

See the FLOOR SHEET bullet under "Setlist Output Format" for when to set one and how to measure which titles actually wrap.

## Danceable Column

`songs_metadata.csv` has a `danceable` column (`Yes`/`No`) marking whether a song holds a dance floor. It's stored as `Yes`/`No` to match every other boolean column in the database. It no longer prints: the setlist table's **Dance** column was replaced on request by **Rec**, a `YT` link to the song's `youtube_url`.

Most of the repertoire is danceable; the exceptions are tracked in the CSV, not here (same anti-drift rule as the substitution lists).

Two setlist-programming ideas came out of this and are **not yet implemented** in the solver — prefer danceable songs toward the second half of the show, and never strand a single non-danceable song in the middle of a run of danceable ones. The second rule needs a definition of how long a non-danceable run has to be before it counts as a deliberate mellow pocket rather than a momentum kill (a lone song is clearly one, an adjacent pair is arguably the other), so don't implement either as a hard constraint until that's settled with the band.

## Genre and Subgenre

Two values describe what a song *is*. They print **merged into one `Genre` cell** — `Yacht Rock / Jazz Rock` — in the set tables, via `genre_subgenre_display_string()`. When the two read the same, or either is blank, the cell prints just one (`Alternative Rock`, not `Alternative Rock / Alternative Rock`).

| Column | Stored? | Source | Example |
| :--- | :--- | :--- | :--- |
| **Genre** | yes, `genre` | hand-curated | `Yacht Rock`, `Classic Rock`, `Motown`, `Disco` |
| **Subgenre** | no — derived | `musicbrainz_genre` | `Soft Rock`, `Jazz Rock`, `Synth-Pop` |

**`genre` is free text.** Whatever the column holds is what prints, via `genre_display_string()`. It was a closed vocabulary (`Yacht Rock` / `Classic Rock`, everything else blank) while its only job was separating the yacht pool from the rest — it is not one now that every song carries a genre. **Don't reintroduce a whitelist**: a genre the band types would silently print as an empty cell.

**A song outside the yacht pool takes its Genre from its Subgenre**, so the two often read the same — which is why the merged cell collapses a duplicate. That is expected, not a bug — Genre is stored and editable, Subgenre tracks MusicBrainz and will change under you when `enrich_metadata.py` runs.

**The yacht pool is a separate decision from the genre list.** `--gig-type yacht` draws from `YACHT_POOL_VALUES`, which names `Yacht Rock` and `Classic Rock` explicitly. Deriving it from the column's contents would book a Synth-Pop or Motown song into a yacht gig the moment it was tagged. Adding a genre and making it yacht-eligible are two decisions; only the second one touches that set.

**Two legacy spellings still map.** The column was once `yacht_adjacent`, holding `Yes` and `Adjacent`. `GENRE_LEGACY_SPELLINGS` in `build_setlist.py` still maps both, because the CSV lives in a shared Drive folder where a hand-edited cell or a row pasted from an older copy can reintroduce one. Don't "clean up" those two entries. A wholesale restore of a pre-rename CSV is a different, louder problem: the column itself would be back to `yacht_adjacent`, which `test_database_integrity()`'s required-fields check fails on immediately — deliberately, so don't add a fallback that quietly accepts the old column name.

## Seasonal Column

`songs_metadata.csv` has a `seasonal` column naming the season a song belongs to. Blank — the normal case — means any time of year. A song with a season is **only scheduled for a gig dated inside it**: *Thriller* is `Halloween`, which the band only plays in October.

- **The seasons and their months live in `SEASON_MONTHS` in `build_setlist.py`** (currently just `Halloween: {10}`). Add a season there before using its name in the CSV: an unknown name keeps the song out of every setlist, with a warning, rather than letting it play all year. `test_seasonal()` fails if the CSV holds a season the table doesn't know.
- **`build_setlist.py` reads the gig date from `--date`.** With no date, a seasonal song stays out — there's nothing to place it in a season.
- **`apply_substitution.py` refuses one too.** It reads the date off the setlist's title line (`# YYYY-MM-DD - Location`) and errors if any row, swapped-in or existing, is out of season.

## Decade Column

**Decade** prints as `1970s` / `2010s`, derived by `decade_display_string()` from `release_year` and blank when that is empty. Like Subgenre it is **derived at render time, not stored** — a `decade` column would be a second copy of `release_year`, free to drift from it, and placing a song in its decade is exactly what `release_year` already exists for. To correct a Decade, edit the year; to correct a Subgenre, edit that song's `musicbrainz_genre`.

**`subgenre_display_string()` filters the tag list.** MusicBrainz tags are a community free-for-all, and `musicbrainz_genre` stores the raw top three. Dropped before picking the first survivor: anything with a four-digit year or a decade in it (`2008 Universal Fire Victim`, `Late 60'S Early 70'S`), a short list of non-subgenre community tags, and **`Rock`** — which is `enrich_metadata.py`'s literal fallback string when a lookup finds nothing usable, so a stored `Rock` always means "no data" and a blank cell says so honestly.

**Watch `enrich_metadata.py`'s `stop_words`.** It drops a tag before it ever reaches the CSV, and the list includes real styles — `disco`, `funk`, `reggae`, `new wave`. That is why *Funkytown* sat at the `Rock` fallback while MusicBrainz had `disco`/`funk` for it all along (its row is now corrected by hand). A new song in one of those styles will hit the same fallback.

`SUBGENRE_FIXUPS` also normalises MusicBrainz's print spellings, including the two it ships for the same thing (`Singer/Songwriter` → `Singer-Songwriter`).

## Energy Arc Columns

`songs_metadata.csv` has `start_energy` and `end_energy` columns (`Low` / `Medium` / `High`) capturing how a song feels at its first and last bar — for building the set's energy arc (e.g. start and end each set high, use a Low→High "build" song to come out of an acoustic break or recover after a mellow mid-set stretch). Most songs hold one energy level throughout (`start_energy` == `end_energy`); only songs that noticeably build or wind down have different start/end values (e.g. *Me and Bobby McGee*: Low→High). This data isn't wired into `build_setlist.py`'s pacing logic yet (which currently paces by BPM only via `make_v_shape()`) — that's a natural next step if arc-aware set-building is wanted.

## Substitution Policy
When a member is out, `build_setlist.py` applies these band-wide rules automatically:
* **Martin is out**: David covers Martin's lead and backup vocals; rhythm guitar parts are dropped.
* **David is out**: Lauren covers David's lead vocals; keyboard/marimba parts are covered by Jon (piano) or omitted.

Per-song specifics — which songs must be **cut** vs. **survive** without a given member, and who covers lead vocals on which title — live entirely in `songs_metadata.csv`'s `substitution_notes` column. **Do not duplicate per-song lists here**; a hardcoded copy in this file will drift out of sync with the database as songs get added, archived, or re-arranged (this section previously listed a since-archived song as "Martin-out safe").

**Marking covered leads in the Lead Vocal column**: whenever a song's lead vocal is reassigned because the original singer is out (per the rules above), the Lead Vocal cell must say so explicitly — `Lauren (for David)` — not just show the covering singer's name with no indication a substitution happened. This applies everywhere a lead vocalist is printed: the main-set/encore table's `Lead Vocal` column and the acoustic break bullets' `Lead: ...` field. If the song also has its own backup vocalists, the `(for X)` marker comes right after the covering singer's name, before the backups parenthetical, e.g. `Lauren (for David) (J)`. `build_setlist.py` (`vocal_display_string`, driven by the `covering_for` field set alongside the `martin_out`/`david_out` reassignment logic) and `apply_substitution.py` (`parse_vocal_cell` / `build_new_song`, which round-trip the marker on existing rows and apply it to freshly-added songs) both implement this — don't hand-write a Lead Vocal cell without the marker when the printed name differs from the song's default `lead_vocals` in the database.

## Automated Setlist Builder & Tests
The skill includes an automated setlist building script: `build_setlist.py`.
You can execute it using:
```bash
python3 scripts/build_setlist.py --gig-type bar --duration 3 --breaks acoustic
```
Refer to the script's help menu (`--help`) for all options.

* **Transition buffer**: every duration figure the skill prints — per-set totals, the grand total, and the solver's own packing decisions — budgets `TRANSITION_BUFFER_SECONDS` (currently **60s**) of wall clock between each pair of adjacent songs, for the count-in, tuning, a word to the crowd, a guitar swap. The constant lives in `build_setlist.py` and is imported by `apply_substitution.py`; the printed `Transition Buffers (Ns/song)` label is derived from it too. Change it in that one place — never re-hardcode the number, or the solver's packing and the printed totals drift apart silently.
  - It was **30s** through the 2026-08-28 Empire gig, where every set ran ~5 minutes long. Those sets carried 11–12 transitions, so the shortfall was ~26s per song change: 30s covers a clean segue but not a normal stop-and-restart. If sets start running *early* by a similar margin, this is the dial to turn back down.

* **Number of sets**: `--sets N` forces the set count; breaks are always `N - 1`. Without it the count is inferred from `--duration` (≤2h → 1 set, otherwise `ceil(hours)`), and that heuristic **can never produce 2** — it jumps from 1 straight to 3. A two-set night (the common "two 70-minute sets with a break" club booking) therefore *requires* `--sets 2`:
  ```bash
  # Two 70-minute sets with a 10-minute acoustic break = 150 min total
  python3 scripts/build_setlist.py --duration 2.5 --sets 2 --breaks acoustic
  ```
  `--duration` stays the *total* gig length including breaks, so the per-set target is `(duration - breaks) / sets`.
* **Genre, Era & Mood Filtering**: You can filter the setlist by genre, era, or mood:
  ```bash
  # Generate a setlist containing only rock songs
  python3 scripts/build_setlist.py --genre rock
  
  # Generate a setlist containing only 70s songs
  python3 scripts/build_setlist.py --era 70s

  # Generate a setlist containing only upbeat songs
  python3 scripts/build_setlist.py --mood upbeat
  ```

* **Vocalist Lead Limits**: You can specify minimum and/or maximum lead vocals constraints for each singer (Lauren, Jon, David, Martin) using the following parameters:
  - `--min-david <count>`, `--max-david <count>`
  - `--min-martin <count>`, `--max-martin <count>`
  - `--min-lauren <count>`, `--max-lauren <count>`
  - `--min-jon <count>`, `--max-jon <count>`
  
  Example:
  ```bash
  # Generate a 1.25hr setlist limiting David to <= 2 leads, Martin to <= 1 lead
  python3 scripts/build_setlist.py --duration 1.25 --skip-country-grunge --max-david 2 --max-martin 1
  ```

* **File Output**:
  - The script creates the gig's folder under `setlists/` and writes the gig's one setlist into it:
    - `setlists/<YYYY-MM-DD Location>/<YYYY-MM-DD Location>.md` — the full Rich Metadata Table report.
    - `….pdf` — a styled PDF rendering of the `.md` report, generated automatically (see below). If PDF rendering fails (e.g. no Chromium-based browser installed), the script prints a warning and continues — the `.md` file is still written.
  - Pass `--date` and `--location` to control the folder and filenames, e.g. `--date 2026-07-18 --location "Local Bar & Grill"`.
  - If `--date`/`--location` are omitted the output goes to `setlists/setlist_<timestamp>/`, which is gitignored as test noise.

* **Local Setlist File Storage**: every setlist lives in its own per-gig folder under `setlists/`, as a single canonical `.md`/`.pdf` pair named for the folder:

  ```
  setlists/
  └── 2026-08-22 The Can Bar/
      ├── 2026-08-22 The Can Bar.md     ← source (edited in place by apply_substitution.py)
      ├── 2026-08-22 The Can Bar.pdf    ← output (rendered from the .md)
      └── playlist.json                 ← written by build_playlist.py, once published
  ```

  - Folder name is `YYYY-MM-DD Location`, matching the file stem, so folder and filenames always agree. If no venue is known, use just the date.
  - **Two files per gig, and only two**: the `.md` source and the `.pdf` output. Revisions rewrite that same pair — see "One Canonical Setlist Per Gig" below.
  - **PDF is the only output format.** The `.rtf` and `.txt` exports were removed — don't reintroduce them. The `.md` is *not* an output; it's the editable source of record that `apply_substitution.py` parses and re-renders, and that git diffs meaningfully between revisions.
  - Ad-hoc runs with no `--date`/`--location` land in `setlists/setlist_<timestamp>/` and are gitignored — they're test noise, not gig records.

### One Canonical Setlist Per Gig

Each gig has exactly **one** setlist file in the repo, named for its folder — `setlists/2026-08-22 The Can Bar/2026-08-22 The Can Bar.md` and the `.pdf` beside it. Revisions rewrite that pair in place. **Git is the version history**: `git log -p` on the file shows every revision, and the band always prints whatever is at the top of the branch, so nobody has to work out which `vN` is current.

- **No numbered files.** Don't write `<stem> v2.md`, don't keep an old copy "just in case," and don't add a `- **Version:**` bullet or a `(vN)` title suffix — the commit message is where a revision explains itself. (The repo used to number every revision; those files were collapsed into one canonical pair per gig, and their history is in git.)
- **Title line**: `# YYYY-MM-DD - Location`, matching the filename.
- **Write a real commit message.** It replaces the Version bullet as the record of what changed and why, so name the songs and the reasoning — the same content the bullet used to carry.
- This applies to *every* kind of revision — a one-song swap via `apply_substitution.py`, a hand-edit, or a structural rebuild. `apply_substitution.py` edits its input file in place, which is now exactly what's wanted: run it against the canonical `.md`, and it re-renders the PDF and re-syncs to Drive itself.
- **Commit before revising a setlist the band already has**, so the copy they're holding is recoverable from git if a change needs backing out.

### Revising an Existing Setlist (Band Feedback)
When the band gives feedback on a setlist that's **already been generated and shared** — "swap X for Y", "drop Z", "add W" — do **not** re-run `build_setlist.py`. It's a from-scratch randomized solver: every run re-optimizes the *entire* setlist, so even a two-song request can silently reshuffle unrelated songs, drop others, and change the emergency-cut pick. The band asked for specific changes, not a new setlist — only make the changes they named.

Use `scripts/apply_substitution.py` instead. It edits the existing `.md` in place — only the named songs change, everything else (order, unrelated songs, breaks) stays byte-identical — then re-renders the `.pdf` and re-syncs to Drive, same as `build_setlist.py`:
```bash
python3 scripts/apply_substitution.py "setlists/2026-07-25 Bear Cave Lake/2026-07-25 Bear Cave Lake.md" \
    --swap "Rock This Town" "Valerie" \
    --swap "Brown Eyed Girl" "Reeling in the Years" \
    --remove "Ooh La La"
```
- `--swap "Old" "New"` replaces a song in place (same slot in the running order); `--remove "Title"` drops a song with no replacement. Both are repeatable and can target a song in any set or the encore.
- It still enforces the same constraints `build_setlist.py` does, even though it isn't re-solving the whole setlist:
  - **EMERGENCY CUT marker**: selection is independent of reordering — a plain `--swap`/`--remove`/`--add` that doesn't touch the currently-marked song (per set; each set carries its own candidate) leaves the mark exactly where it is, including a hand-picked override made directly in the `.md` (e.g. the band wants a specific song as the cut candidate that `tag_emergency_cuts()` wouldn't have picked itself — this happens routinely for any song whose `closer: Yes` flag excludes it from the automatic picker's first pass even when it isn't actually closing that set). Only recomputed (same selection logic as `build_setlist.py`'s `tag_emergency_cuts`) when the previously-marked song is no longer present in that set post-edit — swapped out, removed, or the file never had a mark for that set — so the setlist is never left without a cut candidate. To hand-pick one directly: edit the 🛑 **[EMERGENCY CUT]** marker text onto the desired row (and remove it from wherever it was) in the `.md`, then re-render with `scripts/render_pdf.py`. To have **no** emergency cut for a gig, pass `--no-emergency-cut`: it drops every mark and writes `- **Emergency Cut:** None for this gig` into the header, and every later run sees that bullet and skips picking one. Just deleting the marks by hand doesn't stick — the next run finds a set with no cut and recomputes one. Remove the bullet to go back to normal.
  - **Lineup substitutions**: reads the `Missing:` line already in the file's header, so a brand-new song added via `--swap` gets the same Martin/David-out vocal reassignment already baked into the rest of the setlist — and refuses to add a song that requires a missing member per the database (`substitution_notes` says to cut it).
  - **No duplicates**: refuses to introduce a song that's already scheduled elsewhere in the setlist.
  - **Durations**: per-section and grand-total stats are recomputed from the new song list.
  - **Stats and request list**: the first-page stats and the trailing REQUEST LIST are always fully regenerated from the final scheduled songs, so a swap correctly moves songs between the set table and the request list. **Intro cues already printed for the gig are kept on both**, including when a song moves from the request list into a set, so a note like "Keys straight in (marimba omitted)" survives. A song coming out of a set gets the database's cue, unless that names someone who's out. Only `--refresh-intro-notes` replaces them all.
- `--set-length "Title" "M:SS"` overrides a song's *performed* length for that gig only. It also doubles as the way to force a full re-render of the regenerated tail (floor sheet, gig summary) onto a setlist written before one of those sections existed: re-set a song to the length it already has, and the document rebuilds with no content change. `--refresh-intro-notes` is **not** the way to do this — it overwrites every printed Intro cell from the database, silently dropping gig-specific staging ("last song of Set 1") and re-introducing notes for absent members.
- If the requested substitutions leave a real ambiguity the tool can't resolve on its own — e.g. the band's feedback doesn't specify which of several plausible songs to cut, or conflicts with an existing constraint in a way that has more than one reasonable fix — ask the band/user rather than guessing.
- The **Set Vocal Balance** row (each set's lead counts) is recomputed on every run, like Pacing Flow. Other constraints not mentioned above (vocalist streaks, acoustic vocalist coverage) are **not** re-validated by this script, since they depend on the whole setlist, not just the edited slots — eyeball the result for anything glaring, but don't run the full solver just to re-check them.

### PDF Export
`build_setlist.py` automatically renders the `.md` report to a styled `.pdf` in the same call — no manual conversion needed. It shells out to a local headless Chromium-based browser (Google Chrome / Chromium / Edge, whichever is found first) to print styled HTML to PDF, so no paid API or internet-dependent service is involved.

**The detailed sets stay out of the PDF by default**: it prints the first page, the floor sheet and the request list. The `## SET N` / `## ENCORES` sections stay in the `.md`, because `apply_substitution.py` and `check_setlist.py` read them, and `wrap_set_blocks()` drops them at render time. To print them for one gig, run `render_pdf.py <md> --detailed-sets`. The next revision renders without them again.

**One printable page per set, when printed**: each `## SET N` (and `## ENCORES`) heading starts a fresh page, with that section's table, duration line, and following acoustic break all kept together on it — so a printed copy never has one set's tail bleeding onto the page that starts the next set. A set with enough songs to overflow a single page (e.g. an 18-song set with no intermission) still spans multiple pages as needed; the browser repeats the table header row on the continuation page. This relies on a `prevent_setext_headings()` preprocessing step in `render_pdf.py`: CommonMark treats a line of `----` immediately following non-blank text (no blank line between) as *Setext heading* syntax, which was silently turning the `**Set N Music Duration**...` line into its own `<h2>` and confusing the per-set pagination — the same trap would also make that line render as a giant heading on GitHub or any other CommonMark viewer, so it's worth knowing about beyond just the PDF path.

**`REQUEST LIST` is the last page, in two columns**: `render_pdf.py`'s `wrap_set_blocks()` forces the same page break for `## REQUEST LIST` as `SET N`/`ENCORES` and adds a `.request-list` class that sets it in two columns at 11.5pt, since it's read on stage. Trailing sections on older setlists (`## GIG SUMMARY`, `## SONGS IN PROGRESS`, or the separate `## SONGS NOT SELECTED` / `## ARCHIVED SONGS` format) are left as they are until those setlists are next revised. Don't widen the forced-break match back to "every h2" — that was the original (bugged) behavior.

To (re-)render a PDF for an existing setlist `.md` file without regenerating the setlist itself:
```bash
python3 scripts/render_pdf.py "setlists/2026-07-25 Bear Cave Lake/2026-07-25 Bear Cave Lake.md"

# Re-render every .md under setlists/ (recursive)
python3 scripts/render_pdf.py --all
```
Requires the `markdown` Python package (`pip3 install --user markdown`) and a Chromium-based browser installed locally. `find_chrome()` resolves the browser in this order: `$CHROME_PATH` (explicit override), the Mac app bundle paths, a Chrome/Chromium/Edge binary on `PATH`, then a Playwright browser directory — so the same command works on a Mac, a Linux box, or a cloud session.

### Syncing PDFs to Shared Google Drive
After rendering, `build_setlist.py` and `apply_substitution.py` both publish the `.pdf` (best-effort — failures just print a warning) to the local Google Drive Desktop mount for the band's shared drive, via `sync_pdf_to_drive()` in `build_setlist.py`:
```
~/Google Drive/Shared Drives/Wannabe Weekenders/Setlists/
```

**Layout — one canonical copy per gig at the root.** The band prints from the root of that folder, so a sync overwrites `<stem>.pdf` in place:

```
Setlists/
├── 2026-08-22 The Can Bar.pdf          <- canonical: what the band prints
└── 2026-08-22 The Can Bar/             <- frozen archive of the old numbered PDFs
    ├── 2026-08-22 The Can Bar v1.pdf
    ├── …
    └── 2026-08-22 The Can Bar v14.pdf
```

- Repo filenames carry no version suffix, so every sync now takes the **unversioned** path: a straight copy to `<stem>.pdf` at the root. Git holds the history the archive folder used to.
- The per-gig archive subfolders are what the numbered era left behind. `sync_pdf_to_drive()` still handles a `<stem> vN.pdf` argument (archive the copy, guard the canonical against a stale overwrite with `↩️ Canonical left at vN`) so those old files can still be re-published, but nothing writes new ones. Don't reintroduce the suffix to get a Drive archive — that's what git is for.

This is a plain filesystem copy (`shutil.copy2`) into the folder synced by the Google Drive Desktop app — **never use the Google Drive MCP connector for this, for any file type, even small ones.** This was tried and explicitly ruled out by the user ("forget the MCP approach altogether"), for good reason: the connector has no chunked/resumable upload, so pushing even a moderate-size binary (like a PDF) through it means base64-encoding the whole thing into a single tool call, which blows past any single-call token budget (a ~300KB PDF is ~400K base64 characters ≈ ~400K tokens). The local-copy approach sidesteps all of this. (The connector *is* used for one thing: setting "anyone with the link" sharing on the already-synced file — see below.)

### Shareable Permalink (always send it)

The band shares setlists by link, so after every setlist build or revision the final message must include a public permalink to the canonical Drive PDF:

1. Find the file's Drive ID with the Drive connector's `search_files`: `title contains '<YYYY-MM-DD Location>' and mimeType = 'application/pdf'`, and pick the one at the `Setlists/` root (not an archive subfolder). A freshly synced file can take a few seconds to show up — retry once.
2. Call `share_file` with `permissionId: "anyoneWithLink"`, `role: "reader"`. This is the user's standing instruction for setlist PDFs, so don't ask first — but share only that file, never the folder or the Shared Drive.
3. Put the returned `https://drive.google.com/file/d/<id>/view` link in the final message, ready to paste to the band.

Revisions overwrite `<stem>.pdf` in place, so Drive keeps the file ID and the link the band already has stays current — another reason never to delete-and-recreate or reintroduce `vN` names.

### Venue Addresses

When anything needs a venue's street address (a setlist header, a gig summary, travel notes), look it up with a web search (`<Venue> <city> IL address`) instead of asking the user, take the address multiple listings agree on, and present it for confirmation with its source. If sources disagree or the venue has several locations, show the candidates and ask which one.

### Publishing from a cloud session (no mounted Drive)

`sync_pdf_to_drive()` picks its backend automatically:

1. **rclone** — used when `WW_DRIVE_REMOTE` is set (e.g. `wwdrive:Setlists`) and `rclone` is on `PATH`. Works headless, so a cloud run publishes unattended.
2. **Local mount** — the Google Drive Desktop folder, the default on a Mac. Override the location with `WW_SETLISTS_DIR`.
3. **Neither** — prints `⚠️ NOT PUBLISHED` and returns `False`. It does *not* fail silently: a cloud run without a target used to look like it had published.

Both backends produce the identical layout (canonical copy at the root, and the same handling of a legacy `vN` filename), so a file published from the cloud is indistinguishable from one published on the Mac.

**Why rclone rather than the Drive MCP connector**: the connector only accepts `base64Content`, and a setlist PDF is ~500KB — about **225K tokens** as base64, more than a whole context window per file. Ghostscript at maximum compression only gets it to ~323KB (~144K tokens), so it isn't a fixable problem. Markdown is a different story: the `.md` files are ~8–10KB and go through as `textContent` for ~3–4K tokens, so pushing a *text* copy via the connector is perfectly reasonable — just never the PDF.

**One-time setup** (authorize on a machine with a browser, then carry the token):

```bash
brew install rclone            # macOS; on Linux: curl https://rclone.org/install.sh | sudo bash
rclone config                  # n) new remote → name it, type "drive", accept the built-in
                               # client ID, choose a scope, and pick the Shared Drive when asked
rclone lsd wwdrive:            # verify it can see the Shared Drive
```

Then export the configured remote for the cloud session. rclone can be configured entirely from environment variables — no config file needs to ship:

```bash
RCLONE_CONFIG_WWDRIVE_TYPE=drive
RCLONE_CONFIG_WWDRIVE_SCOPE=drive
RCLONE_CONFIG_WWDRIVE_TOKEN={"access_token":"…","refresh_token":"…","expiry":"…"}
RCLONE_CONFIG_WWDRIVE_TEAM_DRIVE=<shared drive id>
WW_DRIVE_REMOTE=wwdrive:Setlists
```

Copy those values out of `rclone config show wwdrive` and store them as **secrets** in the cloud environment — the token grants write access to the Shared Drive, so it never belongs in this repo. The refresh token is long-lived; rclone renews the access token itself.

To manually re-publish an existing file, call the helper rather than `cp` — it handles both filename shapes and the canonical guard:
```bash
python3 -c "import sys; sys.path.insert(0,'scripts'); from build_setlist import sync_pdf_to_drive; \
    sync_pdf_to_drive('setlists/2026-08-22 The Can Bar/2026-08-22 The Can Bar.pdf')"
```

### YouTube Music Playlists
Each gig's setlist can be published as an **unlisted** YouTube Music playlist so the band can
learn the material in running order. Two scripts, with a deliberate split:

**1. `resolve_youtube_urls.py` — one-time, per song.** Fills the `youtube_url` column in
`songs_metadata.csv` with the canonical *original studio* recording. Search runs
**unauthenticated** (ytmusicapi only needs credentials to write), so anyone can run it:
```bash
python3 scripts/resolve_youtube_urls.py                      # fill empty cells only
python3 scripts/resolve_youtube_urls.py --only "Valerie" --force --verbose
```
The band plays covers, so a match must land on the *original artist's studio* cut. Candidates are
scored, never taken top-hit-first — YouTube Music's first result is routinely a live take, a
re-recording, or a different act entirely. The scorer weighs title (order-insensitive, so
`Jenny (867-5309)` matches `867-5309 / Jenny`), artist, and album, and penalises live/karaoke/
re-recorded versions, live *albums* whose track titles hide it, and extra credited acts. Two
distinctions it makes that matter:
- **Backing band vs. collaboration.** `Tom Petty And The Heartbreakers` is Tom Petty;
  `Badfinger & Matthew Sweet` is a latter-day re-recording and is rejected.
- **Featured credit.** `Mark Ronson (feat. Amy Winehouse)` *is* the canonical *Valerie*, even
  though the database files it under Amy Winehouse.

**Ties are settled on play count.** Scoring often can't separate the same recording pressed on
two different releases — identical title, identical artist. When candidates finish within a few
points of each other, the one with the most plays wins, which is what "the studio version" means
in practice: *Paint It Black* resolved to a 2.8M-play mono pressing over the 206M-play one, and
*Take It Easy* to a remaster with a fifth of the plays of the standard cut. This matters most
where the database's own `original_album` is thin or wrong — *Ventura Highway* is filed under a
2002 compilation, so the album-match bonus actively steered it to an obscure reissue.

**The CSV is the source of truth.** Anything below the confidence threshold is written but
flagged for review; to correct it, paste the right URL into the cell by hand. `--force`
re-resolves from scratch and **will overwrite hand-picked URLs** — it reports every replacement
it makes, so check that list (and `git diff songs_metadata.csv`) after running it.

Some songs can't be fixed by scoring alone because the *database attribution itself* differs from
the canonical recording — the library credits **Landslide** to Stevie Nicks, who never released a
studio version of it; the recording everyone knows is Fleetwood Mac's. Those are set by hand.

**2. `sync_playlists.py` — the three canonical playlists.** The band keeps **three** playlists,
mirroring the library's state rather than any one gig:

| Playlist | Contents |
| :--- | :--- |
| `Wannabe Weekenders — Active Songs` | `gig_ready: Yes` and not archived — the current repertoire |
| `Wannabe Weekenders — In Progress` | not yet gig-ready |
| `Wannabe Weekenders — Archived` | `archived: Yes` — retired from the set |

```bash
python3 scripts/sync_playlists.py --dry-run    # show the diff, no credentials needed
python3 scripts/sync_playlists.py              # apply
python3 scripts/sync_playlists.py --only active
```
- **Archived wins over gig-ready.** Every archived song is still flagged `gig_ready: Yes`, so
  without that precedence all four would appear in two playlists at once.
- **Diffed, not rebuilt.** After creation each run adds and removes only what changed, so an
  unchanged playlist reports "already in sync" and the links the band holds keep working.
  Contents are sorted by title — these are reference lists, not a running order.
- **Ids live in `playlists.json` at the repo root — commit it.** Without it the next sync
  creates a second set of playlists. The id is written the moment a playlist is created,
  *before* its tracks are added, so a failure partway through can't orphan one.
- **Adds are batched (20 at a time, halving on conflict).** YouTube rejects a large add with
  `HTTP 409: Conflict` — 46 tracks at once fails where 20 succeeds. The API is also eventually
  consistent: a freshly-added track can read back as absent for a few seconds.
- The account needs a **YouTube channel**. Without one, YouTube answers a create request with a
  channel-creation form instead of a playlist id; the script detects exactly that and says so.

`build_playlist.py` still builds a single playlist for one gig's setlist in running order
(`python3 scripts/build_playlist.py "setlists/<gig>"`), and `sync_playlists.py` imports its auth
plumbing — but the three canonical playlists above are the band's actual workflow.

**Auth (writing only).** `--dry-run` needs no credentials, so the whole track list can be
verified before any account is involved. To publish, use **browser auth**:

```bash
python3 scripts/ytmusic_browser_login.py      # paste headers, then Ctrl-D
```
Use that script rather than `ytmusicapi browser`, which writes a file that fails to load.
`setup_browser()` validates only `cookie` and `x-goog-authuser`, but `YTMusic()` decides a file
is browser auth **solely** by an `authorization` header containing `SAPISIDHASH` — so a file
without one is misread as an OAuth token and raises *"oauth JSON provided … but
oauth_credentials not provided"*. That header doesn't have to come from the browser at all:
ytmusicapi recomputes it from the cookie on every request, so the script derives it. It also
sets mode 600 and verifies against the account before declaring success. `--repair` fixes an
existing file (raw headers, or a missing `authorization`).

`build_playlist.py` picks up `~/.config/ww-songs/ytmusic_browser.json` automatically; set
`WW_YTMUSIC_AUTH` only to override.
It asks you to paste the request headers of any `/youtubei/v1/` POST from music.youtube.com
(DevTools → Network → right-click the request → Copy → Copy request headers). The headers must
include **`cookie`** and **`x-goog-authuser`** — those two, not `authorization`, are what
`setup_browser()` validates. Open DevTools *before* reloading the page: YouTube Music is a
single-page app that fires its API calls on load, so a panel opened afterwards shows nothing.
Filter on `browse` to find one. Credentials live in `~/.config/ww-songs/`, **never in the
repo** — this repo sits inside a Google Drive folder, so a secret saved beside the code gets
uploaded to Drive; `.gitignore` stops git but does nothing about Drive sync.

Browser auth is session-cookie based: it lasts months but dies on sign-out or a password change.
Re-run the same command to refresh it.

> [!IMPORTANT]
> **Do not use OAuth, even though the CLI marks browser auth "deprecated".** OAuth tokens mint
> and refresh correctly, then every single endpoint returns `HTTP 400: Request contains an
> invalid argument` — including `search`, which works fine *unauthenticated*. This is a
> server-side YouTube change ([ytmusicapi#676](https://github.com/sigma67/ytmusicapi/issues/676)),
> not a configuration mistake: no client id, scope, or client context (`TVHTML5`,
> `ANDROID_MUSIC`, `IOS_MUSIC`) avoids it. `build_playlist.py` detects this exact failure and
> says so. Two further dead ends already walked, for anyone tempted to retry the OAuth path:
> - Publishing the consent screen to **In production** hard-blocks sign-in with *"has not
>   completed the Google verification process"*, because the YouTube scope is "sensitive" and
>   the app is unverified. Testing mode is the only usable state, and it expires refresh tokens
>   after 7 days.
> - `ytmusicapi oauth` itself crashes with `TypeError: ... unexpected keyword argument
>   'refresh_token_expires_in'` on ytmusicapi 1.10.3 (the latest release).
>   `scripts/ytmusic_login.py` works around that crash and is kept for if upstream restores
>   OAuth — but its tokens still hit the 400 above, so it is not a usable path today.

The `ytmusicapi` CLI installs to a user bin directory that is often not on `PATH`
(`~/Library/Python/3.9/bin` on this Mac); call it by full path if the bare name doesn't resolve.
`python3 -m ytmusicapi` does **not** work — the package ships no `__main__`.

**3. `review_youtube_urls.py` — auditing the matches.** Scoring can be confidently wrong, so this
fetches what each stored URL *actually* points at and compares it back against the database:
```bash
python3 scripts/review_youtube_urls.py --html youtube_review.html
```
It flags `artist` / `version` / `title` mismatches, plus `obscure` — a play count far below the
rest, which is the tell for a re-recording or soundalike that every other check passes. The HTML
page lists flagged songs first with a Listen link each, for the final check by ear.

### Adding a New Song
To add a new song to the repertoire, run the onboarding script:
```bash
python3 scripts/add_song.py "Song Title" "Artist Name"
```
This script will automatically:
1. **Check for duplicates** — exits early if the song already exists.
2. **Fetch MusicBrainz metadata** — release year, original album, genre tags, and mood tags.
3. **Prompt for manual fields** — key, BPM, length, lead vocalist, backup vocals, arrangement, gig readiness, opener/closer, intro notes, substitution notes, instrumentation (electric/acoustic guitar, keys, drums, bass, percussion, harmonica, accordion, sax — defaults are pre-filled per the Instrumentation Columns rules above, e.g. Jon always on `keys_1`, Martin defaulting to acoustic on the fixed song list), and `start_energy`/`end_energy`, etc.
4. **Append the new row** to `songs_metadata.csv` with `date_added` set to the current month.
5. **Audit the full repertoire** and print a summary of: missing critical fields, not-gig-ready songs, and archived songs.

**One field the script can't decide for you**: lead vocalist is a real editorial call, not something to infer from genre/style — ask the band/user rather than guessing.

#### NEVER guess a key or BPM

`key` and `bpm` are **musical facts the band plays to**, not placeholder metadata. A wrong value doesn't fail loudly — it silently propagates into printed setlists, the BPM-driven `make_v_shape()` pacing, and whatever the band reads off the stand at the gig.

This applies to **any** write of `key`/`bpm` into `songs_metadata.csv` — `add_song.py` prompts, a hand-edit, a bulk fix, a correction to an existing row. No exceptions:

1. **Never invent, infer, or approximate.** Not from genre, not from a similar song, not from "sounds about right," not from a half-remembered recording. Recalling a plausible number *is* guessing — the failure mode is a confident-looking value nobody flagged.
2. **Look it up explicitly** against a real source, and note which one.
3. **Confirm every looked-up value with the band/user before writing it to the CSV** — including values that came from a lookup, since sources disagree (live vs. studio cuts, capo/transposed keys, half-time vs. double-time BPM readings) and the band may play it in a different key or tempo than any recording anyway.
4. **If you can't look it up and get confirmation, leave it unset and say so.** An obviously-blank field the band can fill in beats a plausible wrong number that never gets questioned. Never backfill a blank key/bpm just to make a row look complete or to satisfy a test.

The same care applies to `length` when it feeds duration math, though it's lower-stakes and self-correcting once the band plays the set.

**Test suite maintenance — do this every time, not just when it's convenient**: `test_setlist.py`'s `test_database_integrity()` has two hardcoded whitelists that don't derive from the CSV automatically and silently start failing if you forget them:
- New song is **Acoustic/Either** and marked `gig_ready: Yes` → add its title to `gig_ready_acoustic`.
- New song is **Full Band** and marked `gig_ready: No` (the script's own default!) → add its title to `not_ready_full_band`, or the integrity check will fail expecting every full-band song to be ready.
- Song is (or becomes) **archived** → add its title to the archive-check whitelist in `test_database_integrity()` (currently `["Paint It Black", "Crazy Little Thing Called Love", "Them Changes", "Maybe I'm Amazed"]`), or the integrity check will fail expecting every other song to be un-archived. `add_song.py` always writes `archived: No` for a brand-new song — flipping it to `Yes` (e.g. adding a song directly as archived/retired) is a manual CSV edit, so it's easy to forget this whitelist update at the same time.
- Song's `genre` is in **`YACHT_POOL_VALUES`** (`Yacht Rock` / `Classic Rock`) **and** it is gig-ready → add its title to the `yacht_songs` set in `test_yacht_scenario()`, or Scenario 1 fails the moment the solver puts it in a yacht setlist. This one bites on a *readiness flip*, not just a new song: making an already-classified song gig-ready is what makes it eligible for the yacht pool.
- Not-yet-gig-ready songs legitimately have a **blank `key`/`bpm`** (see "NEVER guess a key or BPM" above) and `date_added: None`. All three loaders (`build_setlist.py`, `apply_substitution.py`, `test_setlist.py`) parse a blank `bpm` to `None` rather than failing — don't "fix" that by backfilling a number.

Run `python3 scripts/test_setlist.py` after adding a song and before considering it done — this is the mechanical "did I miss a step" check.

### Release Years Are Confirmed Data, Not Scraped Data

`release_year` exists to place a song in an **era**, so the bar it has to clear is the *decade*, not the exact year. It is checked and signed off, not taken from a lookup — `enrich_metadata.py` therefore only ever fills a *blank* cell and never overwrites an existing one. To deliberately re-resolve a song, clear its cell first.

**First release vs. when it got popular is a tie-breaker, not a rule.** The two often differ by a year (album in the autumn, single charting the following spring). Where both land in the same decade — *Baby Blue* 1971/1972, *Free Ride* 1972/1973, *Gold on the Ceiling* 2011/2012, *Keep Your Hands to Yourself* 1985/1986 — either value is fine and re-litigating it is churn. Only when the two straddle a decade boundary does the choice matter, and then **the year it became popular wins**, because that's the era a listener places it in:

| Song | First release | Became popular | Stored |
| :--- | :--- | :--- | :--- |
| *Funkytown* | Nov 1979 album | 1980 single | **1980** |
| *Hey Jealousy* | 1989 indie debut *Dusted* | 1992 *New Miserable Experience* | **1992** |
| *Colors* | 2019 debut album | broke 2020–21 | **2019** (see below) |

*Colors* is the case that shows the seam: it is stored as **2019**, its real release, because writing a year the database knows is wrong is exactly the failure this whole column recovered from — but the band groups it under the 2020s on the song-list page. A display-only decade override was considered and deliberately rejected as not worth a column for one song; the grouping decision lives with the page, not the data.

This is not caution for its own sake. The column was once almost entirely wrong: *Brown Eyed Girl* read 2000, *Don't Stop* 2018, *All Right Now* 1999, *Wish You Were Here* 2013 — 14 of 16 spot-checked values were off, most by decades. Two separate causes, both worth knowing before trusting any MusicBrainz year:

1. **Searching release-groups by song title finds the wrong thing.** It ranks by match score, so a compilation *named after the song* beats the original — that is how *Respect* resolved to a 2009 reissue single. And a song that was only ever an album track (*Roll with the Changes*, *Blackbird*, *Vienna*, *Ventura Highway*) has no release-group of its own, so the search returns nothing at all.
2. **Searching recordings and taking the earliest release is also unsafe.** It handles album tracks, but the releases attached to a recording include remasters and re-recordings, and the API returns only a subset — which yielded *Take It Easy* 2026, *American Girl* 2021, and *The Chain* 2001 (a Rumours remaster).

Running **both** and keeping only what agrees is the useful technique: the two methods agreed on the decade for 28 of 47 songs, which isolated the ~19 genuinely needing a human. Some of those are editorial rather than factual and can only be settled by the band — *Hey Jealousy* exists on both a 1989 indie debut and the 1992 hit album (different decades); *Funkytown*'s album is Nov 1979 but its single is 1980; *Landslide* is credited to Stevie Nicks, who never recorded it.

### Database Enrichment (MusicBrainz API)
To update or enrich the song database metadata with the latest details (original release year, album, genre, and mood) from the MusicBrainz API, run the enrichment script:
```bash
python3 scripts/enrich_metadata.py
```

### Verification and Evaluation
An evaluation definition is configured in `eval.json`.
A comprehensive automated validation suite is provided in `scripts/test_setlist.py`. To run the test suite and verify database constraints and setlist generation logic:
```bash
python3 scripts/test_setlist.py
```

### Playlist Links in the Header
Every setlist carries a `- **Playlists:**` bullet in its header block, linking the three
canonical YouTube Music playlists:

```
- **Playlists:** [Active](…) · [In Progress](…) · [Archived](…)
```
- The URLs are read from `playlists.json` at build time, never hardcoded, so they can't drift
  from what `sync_playlists.py` actually created. If that file is missing (playlists never
  synced) the line is simply omitted — a setlist build never fails over it.
- `build_setlist.py` writes it into new setlists; `apply_substitution.py` upserts it on every
  revision, so a setlist written before the playlists existed gains the links the next time it
  is revised, and stale ids get refreshed rather than duplicated.
- It renders as clickable links in the PDF. A gig's setlist is **not** rewritten just to add the
  line — it picks it up on its next revision.

## Setlist Output Format

### Rich Metadata Table

A full structured report including all song metadata, energy arc, and constraint satisfaction.

**Title**: `# YYYY-MM-DD - Location` — matches the file naming convention exactly (date, then venue). If venue or date is unknown, use whichever is known; fall back to `# Setlist` if neither is known.

**Two shows.** A `--gig-type yacht` setlist is for the band's yacht rock tribute show, **Brandy and
the Fine Guys** (a Wannabe Weekenders show), so its Gig Type line says so; a calendar gig titled
`Brandy and the Fine Guys @ <Venue>` is a yacht gig. A `bar` setlist is plain Wannabe Weekenders and
still mixes in the yacht songs, since every Wannabe Weekenders show blends upbeat classic rock and
yacht rock (the Sep–Nov 2026 bar setlists each carried 6 of the 7 Yacht Rock songs). Don't drop
them from bar gigs.

**Header block** (bullet list directly under the title, no table — keeps it compact/token-light):
```
- **Gig Type:** Bar / Yacht (Brandy and the Fine Guys)
- **Duration:** {N} min  — or —  {N} sets (~{M} min each), {H} hrs total
- **Missing:** None / Martin / David
- **Filters:** Genre: X, Era: Y, No Grunge, No Country  (omit this line entirely if no filters)
- **Breaks:** None / Acoustic ({N} × 10 min)
```
All "who's missing" and event-detail info lives here — do not restate it in the title or duplicate a full member roster elsewhere in the document.

<a id="first-page-is-one-page"></a>
**The first page is ONE page, and that budget is what killed the substitution callouts.** Title + header bullets + the constraints table have to fit a single printed sheet; measured on the 2026-09-12 Ballydoyle gig the content came to 1148px against a 960px page (1.20 pages) and spilled. Two `[!WARNING]` callouts under the header — a "Source" note and a "Substitutions" note spelling out who covers which vocal part and which songs got cut — were 186px of that, and a "No Duplicate Songs" row explaining a fix made during drafting was most of the rest. All three are gone, and `build_setlist.py` no longer emits substitution callouts at all:

- **Who's out is stated once, in the `Absent-Member Note Check` row** — `✅ Satisfied (David out)`, or `(full band)`. That row already existed to catch stale intro cues, so carrying the roster costs no new line. This is the *only* place absences are explained; the header's `Missing:` bullet names them, and nothing else restates it.
- **Per-song substitution effects are already visible without prose.** A covered vocal prints in the Lead Vocal column as `Lauren (for David)`, and a song cut for an absent member simply isn't in the table (it shows up on the last page's request list). The callout was re-describing what the table already showed.
- **Don't reintroduce a routine banner here.** The `INSUFFICIENT MUSIC FOR TARGET DURATION` callout is deliberately kept, because it only fires on a real failure and a setlist that silently came up short is worse than a spilled page. Anything that would print on a normal gig belongs in a constraints row or nowhere.
- After any change to this area — a new constraint row, a longer note — re-measure rather than assuming. A row whose note wraps to three lines can spill the page on its own.

- **Constraints satisfaction table**: One row per constraint (✅/❌), with pass/fail
- **Song table** (in the `.md`; only in the PDF with `--detailed-sets`, so by default its `YT` links and the Lead Vocal column don't print) with columns: `#`, `Title`, `Artist`, `Genre`, `Decade`, `Key`, `BPM`, `Length`, `Lead Vocal`, `Energy`, `Rec`, `Intro` (`Genre` is the merged Genre / Subgenre cell — see "Genre and Subgenre" above; `Rec` is a `YT` link to the song's `youtube_url`, blank when there's none). The layout is defined once, as `TABLE_COLUMNS` in `build_setlist.py` — `apply_substitution.py` regenerates its tables from the same constant, so don't restate the column order anywhere else.
  - **The PDF uses fixed column widths.** `render_pdf.py` sets `table-layout: fixed` on `.song-table` with a percentage for every column, summing to 100%. Under auto layout the columns sized to their content and Intro — the one column meant to wrap — got whatever was left, a one-word strip. The rules are positional `nth-child()` selectors (`#` is 1, `Genre` 4, `Rec` 11, `Intro` 12); adding or reordering a column means re-dividing all twelve shares, not just moving one.
  - **A Genre cell breaks only at its ` / `**, and Energy only after its arrow (`Medium→` / `High`) — `keep_genre_parts_together()` in `render_pdf.py`. Letting `Yacht Rock / Jazz Rock` break anywhere stacked it three lines tall and cost rows per page; holding it to one line crowded Intro. A one-part genre (`Alternative Rock`) is left free to wrap, and so is a hyphenated part (`Singer-Songwriter`), which has no space to break at and otherwise overruns into Decade.
  - **A set's closing divider is hidden** (`.set-block > hr:last-child`). The next section always starts a fresh page, so it separated nothing, and on a full page it was the one thing that spilled, leaving a blank page behind (Danny's again, after a revision).
  - **A set page's heading has no top margin** (`.set-block > h2:first-child`) — it always sits at the top of a fresh sheet, so the margin was dead space. That line let Danny's Set 2 keep its emergency cut on *Rock This Town* instead of moving the cut to save room, which the rules don't allow.
  - **Table rows use a 1.3 line height**, tighter than the body's 1.45. Most rows wrap to two or three lines, so line height multiplies down the table: at 1.45, the 17-song second set of the 2026-10-24 Danny's gig spilled its closer onto a page of its own.
- **Duration summary**: Music time, transitions, breaks, grand total
- **Stats, at the foot of the first page**: two lines under the constraints table, from `render_stats_lines()` in `build_setlist.py`:
  ```
  **Totals:** 33 songs · 134:27 music · 31:00 transitions (60s/song) · 10:00 break · **175:27 total** (Target: 180:00)
  **Lead vocals:** Lauren 17 (52%) · Jon 11 (33%) · Martin 3 (9%) · David 2 (6%)
  ```
  - **They live in the header block, so they're found by their labels.** `apply_substitution.py` preserves the header verbatim, which would leave stale numbers after every swap; instead `render_md()` drops any line starting `**Totals:**` or `**Lead vocals:**` (`is_stats_line()`) and writes fresh ones at the header's foot. Keep those two labels as they are.
  - **`(Target: M:SS)` is load-bearing.** `parse_md()` reads the gig's target back out of it on the next revision.
  - **`build_setlist.py` writes a placeholder** (`STATS_PLACEHOLDER`) where the stats go, since the header is written before the sets are counted, and swaps it in at the end. Its stdout is the finished document, printed once, so the placeholder never reaches it.
  - **They count against the first-page budget** ([first page is one page](#first-page-is-one-page)). On the 13-row Danny's constraints table they fit with room to spare; re-check after adding constraint rows.
- **Request list, the last page**: `## REQUEST LIST`, from `render_request_list_lines()` — one flat table of every song the band could play on request: gig-ready, not archived, not on tonight's setlist, in season for the gig date, and playable with tonight's lineup (`cut_without()`). Alphabetical, numbered 1…N in the `#` column.
  - **Columns** (`REQUEST_TABLE_COLUMNS`): `#`, `Title`, `Artist`, `Key`, `BPM`, `Intro` — just what it takes to start a song on the spot. Genre, decade, vocals, energy, dance, length and the `Rec` column of `YT` links were dropped from this page on request; all but the links are on the set tables, and `youtube_url` still feeds the playlists. A "The" band is written the way it's said (`The Black Pumas`, not the database's `Black Pumas, The`).
  - **Compact by design**: `render_pdf.py` classes it `request-table` (not `song-table` — `tag_song_tables()` tells them apart by the `Lead Vocal` header, which only set tables have) and sets it at 9pt with fixed widths, so ~20 songs fit on one page with room to spare.
  - It replaced the GIG SUMMARY page, whose stats moved to the first page and whose repertoire table (with its In Progress and Archived groups) was dropped.

  Every `apply_substitution.py` run fully regenerates the stats and the request list from the final scheduled songs, so they're never stale after a swap/remove/add, unlike the acoustic breaks (which that script leaves untouched).
- **Floor Sheet**: a single large-type page, `## FLOOR SHEET`, built by `render_floor_sheet_lines()` in `build_setlist.py` and placed after the last set (and after `## ENCORES`, if any) but before `## REQUEST LIST`. It's the page the band tears off and tapes to the stage floor, so it's designed for one thing — being read at a glance from standing height:
  - **Only what's needed mid-song-change**: number, title, key, BPM, the intro cue, an optional form line (below), and an `[X]` on each set's emergency cut (with a one-line legend at the top, printed only when something is marked — the page gets read on its own, away from the set tables that spell out the 🛑 convention). No lead/backup vocals, no energy or dance marks, no emoji. Every extra field costs font size, and font size is the whole point of the page. Don't add columns to it "for completeness" — that information is already in the set tables two pages earlier.
  - **Every intro cue reads as an intro.** `floor_intro_cue()` puts `intro` after the cue's lead phrase, so a bare `Guitar` prints as `Guitar intro` and can't be mistaken for some other instruction. It goes before any staging or detail that follows (`Bass intro — stage banter, thank yous`, `Drums intro (4 on the floor)`), and it's skipped when the cue already says how the song starts: `Keys intro`, `SEGUE Piano`, `Jon starts`, `Alex counts us in`, `TBD`. Floor sheet only; the set tables print the cue under a column headed `Intro`. It lengthens about half the cues by six characters; checked on the 37-song Empire sheet, which stays on one page.
  - **Three text tiers, driven by markup, styled by CSS**: `**bold**` is the number + title (largest, 15.5pt, on its own line), plain text is key/BPM, `*italic*` is the intro cue (smallest, on the line below). `render_pdf.py`'s `.floor-sheet` rules key off exactly that markup, so don't "tidy" the emphasis out of the generated markdown.
  - **An intro note may carry its own markup** — e.g. a bold `**[Vamp]**` tag prefixed onto the printed Intro cell for one gig. Two things make that safe, and both matter if you change this area:
    - The cue is wrapped in a literal `<em>`, not `*...*`. A note that is *only* a bold tag would otherwise collapse to `***[Vamp]***`, which CommonMark parses as a **top-level** `<strong>` — and would then inherit the title tier's `display: block` at 15.5pt, printing the tag as a full-size line of its own.
    - The title rule is `.floor-sheet p > strong` (direct child), so a nested tag keeps the small tier's size; `.floor-sheet p em strong` re-asserts `display: inline`.
    - Anywhere a printed note gets quoted inside other prose — currently only the constraints table's Absent-Member Note Check row — run it through `_plain()` first, or the tag renders bold mid-sentence and pulls the eye away from what the constraint is reporting.
  - **A per-gig tag belongs in the setlist `.md`, not `songs_metadata.csv`.** The Intro cells in the set tables are preserved verbatim across revisions (that's why `--refresh-intro-notes` is opt-in), and the floor sheet re-reads them from those cells — so tagging the table is enough, and it stays scoped to that one gig. Putting it in the database would push it onto every setlist on the next regeneration.
  - **The title's own line comes from CSS (`display: block` on the `strong`), not a `<br>` in the markdown.** Markdown line breaks mean trailing double-spaces — invisible in a diff and easily stripped by an editor — so the generated `.md` deliberately has none.
  - **A title that wraps wants an abbreviation — set it in the database, not in the setlist.** `songs_metadata.csv` has a **`floor_sheet_title`** column holding the short form to print on this page only (e.g. *Everybody Wants to Rule the World* → `EWTRW`). Blank means "print the real title", which is the case for all but a handful. It affects the floor sheet **and nothing else** — set tables, playlists, the gig summary and every other surface keep the full title, so shortening one can't leak into the rest of the document.
    - Don't hand-edit the abbreviation into a setlist `.md`: the floor sheet is regenerated on every revision, so the edit would be silently discarded. Set the column and re-render.
    - `add_song.py` doesn't prompt for it — new songs get a blank, which is the right default. Add one only when a title actually wraps.
    - **Abbreviating is a band-recognition call.** A short form that nobody parses at a glance is worse than a wrapped line. Ask before shortening a printed title.

  <a id="form-notes"></a>
  - **Form notes — an optional fourth tier.** `songs_metadata.csv`'s `form_notes` column holds a song's structure in shorthand, printed on the floor sheet only, as a small grey line with a thin left rule under the intro cue. It stays blank for most songs. Current entries: *Don't Stop*, *Hook*, *Keep Your Hands to Yourself*, *Rock This Town* and *Roll with the Changes*.
    - **Shorthand**: `V` / `C` for verse and chorus, a solo tagged with who plays it (`Gtr solo (M)`, `Sax (J)`, `Gtr solo (JJ)`), `·` between sections, and plain words for the one-off moments (`C (stop)`, `Oohs ×3`, `Last line slows`). Keep it to about two lines of a half-page column; it's a reminder of the road map, not a chart.
    - **Song-level, so it lives in the CSV, not the setlist `.md`.** A song's form doesn't change gig to gig — unlike a `[Vamp]` intro tag — so it's entered once and prints wherever the song is scheduled. `render_floor_sheet_lines()` reads it through a `form_notes` resolver, same as `display_title`; `apply_substitution.py` passes one that reads the database, because its rows are parsed from the printed table.
    - **It can never cost the page.** `render_pdf.py`'s `fit_floor_sheet_forms()` prints the floor sheet on its own, with and without its form lines; if the lines are what push it past one page, they're stripped from the PDF and a warning is printed. The `.md` keeps them, so they come back the moment the gig has room. Verified on the 37-song Empire sheet with a form line on every song: the lines drop and the PDF stays at 6 pages. The check only runs when a form line exists, so a gig without one pays nothing.
    - **The line goes before the shade marker**, which must stay last on the line (see Shaded blocks). The text is HTML-escaped, since it's free text going into raw HTML. `add_song.py` doesn't prompt for it; add form notes by hand when the band writes one down.

  - **Who starts the song — a small `[Name]` before the number.** `songs_metadata.csv`'s `starts` column holds it, e.g. `Jon`, `JJ + Jon`, `Guitars`, or `David or Jon` (the first of them who's at the gig), and it prints on the floor sheet only. Song-level, so it lives in the CSV, read through a `starts` resolver like `form_notes`. Blank prints no prefix, so leave it blank rather than guess: most songs list both JJ and Martin on electric, so a guitar intro doesn't say who plays it. A song naming only someone in the gig's `Missing:` line also drops its prefix, unless they have a sub (see **Subs** below), whose name prints instead. `Count` means the band is counted in rather than started by one player's solo intro; `Alex` alone is kept for the songs he really does start on his own (*Ride Like the Wind*, *I Hate Myself for Loving You*).
  <a id="subs"></a>
  - **Subs: record them once, in the header's `Missing:` line**, as `<member> (<sub> subbing on <part>)`: `- **Missing:** David, JJ (Paul subbing on guitar)`. Every label takes the name from there: the `[Name]` prefix (`[Paul]`, and `[Paul + Alex]` for a shared start), any intro cue that names the member (`JJ starts` → `Paul starts`), form lines (`Gtr solo (JJ)` → `Gtr solo (Paul)`) and the request list. For `David or Jon`, a member who's at the gig is preferred over a sub.
    - To add, change or remove a sub on an existing setlist, edit the `Missing:` line and run any `apply_substitution.py` edit (re-setting a song's length to what it already is will do). **Don't type the sub's name into the Intro cells** or change `starts` in the CSV: the prefix already says who starts, and the CSV is for the regular lineup. Changing or removing a sub does need any cue already printed with the old sub's name put back by hand (or `--refresh-intro-notes`), since the Intro cells are kept between revisions.
    - **Building a new setlist with a sub: `--sub MEMBER NAME`**, repeatable, e.g. `build_setlist.py --david-out --sub JJ Paul`. It marks the member out and writes the `Missing:` line. Works for Martin, David, JJ, Debo and Alex (`SUB_PARTS`), not Lauren or Jon. `--jj-out` is JJ out with nobody covering; `--debo-out --bass-sub Paul` still works and means `--sub Debo Paul`.
    - A sub plays but doesn't sing, so Martin's and David's vocals are still covered by the band. A song whose `substitution_notes` says to cut it without that member is cut even with a sub (*Ventura Highway* without JJ).
    - One-letter initials in form lines (`(M)` for Martin) aren't translated.
    - `test_sub_labels()` in `test_setlist.py` and Scenario 13 in `eval.json` cover this.
  - **Vampable intros — an asterisk after the title.** `songs_metadata.csv`'s `vampable` column (`Yes`, or blank) marks songs whose intro can be vamped — looped while someone talks or the band waits — and the floor sheet prints `Title*` for them, with `\* = vampable intro.` added to the legend line (which only prints when something on the sheet is marked). Song-level, so it lives in the CSV, unlike the old per-gig `**[Vamp]**` intro tag on the Empire setlist. Read through a `vampable` resolver like `starts`.

  <a id="measuring-floor-sheet-titles"></a>
  **Measuring which titles wrap** (repeat this after adding a long-titled song, or after any change to the floor-sheet type size — eyeballing a thumbnail is not reliable):

  ```bash
  # 1. Rebuild the floor sheet's HTML at the exact printed content width
  #    (8.5in page - 2 x 0.5in @page margin = 7.5in), using the real stylesheet.
  # 2. Count line boxes per title with Range.getClientRects(); >1 means it wrapped.
  # 3. Read the answer back out of the DOM with headless Chrome's --dump-dom.
  ```
  Measure the `<strong>` inside each `.floor-sheet p`, since that is the title tier. A title at or above ~90% of column width has effectively no slack left and is worth watching even though it still fits on one line. Current state (2026-08-28 Empire, 15.5pt): *Everybody Wants to Rule the World* was the only one over at 105% and now prints as `EWTRW`; *Rikki Don't Lose That Number* is the next closest at 90% and is **not** abbreviated.
  - **Paragraphs, not a table, in two CSS columns.** A table can't flow across a column break; paragraphs can. Two columns is what lets ~37 songs sit on one page at that type size.
  - **One page is a hard requirement, and it's tight.** Current settings (15.5pt title, 2px inter-entry margin) fit a **37-song, 3-set gig** on one page with very little to spare. This is a real content ceiling, not a formatting bug: the 2026-07-18 Local Bar & Grill gig (39 songs across 3 sets *and* 2 acoustic breaks, so 5 block headings) needs two pages, and still does at 14.5pt — shrinking the type far enough to fit it would cost every other gig legibility for the sake of one. Leave it at two pages rather than degrading the common case.
  - **Anything that adds a line can tip it over** (form notes are the exception: they drop themselves when they would). Adding the `[X]` legend alone pushed a 37-song sheet to two pages until the inter-entry margin came down from 3px to 2px. After any change here — new marker, new field, type-size bump — re-render and check the page count; don't assume. Folding key/BPM into the bold tier reads better in isolation but costs ~2pt of title size to still fit, which is why it isn't done that way.
  - **Breaks are interleaved in performance order**, not lumped at the end — an acoustic break renders as its own `### BREAK N (Acoustic)` block between the sets it falls between. A silent break contributes no songs and is skipped entirely.
  - **Regenerated on every revision, never hand-edited.** `FLOOR_SHEET_HEADING` is in `apply_substitution.py`'s `TRAILING_HEADINGS`, so `parse_md()` truncates the document there and rebuilds the page from the final song list — exactly like the request list. A hand-edit to this section is silently discarded by the next swap; edit the set tables and let it regenerate.
<a id="shaded-blocks"></a>
- **Shaded blocks**: a run of consecutive songs the band reads as one unit — a themed stretch, a medley, a dance run — rendered with a warm wash and a gold left rule **in both the set table and the floor sheet**. Applied with `--shade FIRST LAST LABEL` (inclusive, repeatable) on either `build_setlist.py` or `apply_substitution.py`; `apply_substitution.py --unshade LABEL` removes one. Both endpoints must be in the same set.
  ```bash
  python3 scripts/apply_substitution.py "setlists/<gig>/<gig>.md" \
      --shade "Brandy" "Brown Eyed Girl" "Girls' Names"
  ```
  - **Carried as an invisible `<!--shade:LABEL-->` comment on every song in the run**, not as a start/end pair. Membership therefore rides along with the song through a reorder, and one marker serves both surfaces so `render_pdf.py` needs a single rule for the table row and the floor-sheet paragraph. `apply_shading()` recomputes `shaded-start` / `shaded-end` from adjacency at render time, so the block's top and bottom rules can't end up stranded mid-block after an edit.
  - **The marker goes at the END of a floor-sheet line, never the start.** python-markdown hoists a *leading* HTML comment out of the paragraph into its own block, which silently loses the shading — the `<p>` renders unshaded and the marker is dropped downstream, with no error anywhere. A trailing comment stays inside the `<p>`.
  - **The block's name prints once**, on the first row of the run (`🎨 *[Girls' Names]*`), and never on the floor sheet — that page is one-page-or-bust. With the detailed sets out of the PDF by default, the name only prints with `--detailed-sets`; the shading still prints. `format_md_row(..., shade_start=...)` decides this; callers get the set of starts from `shade_starts()`.
  - **Shading must out-specify the `tr:nth-child(even)` zebra striping**, which it does on class count. If you restyle rows, check a shaded row that happens to be even still reads as shaded.
  - **Per-gig editorial, so it lives in the setlist `.md`, never `songs_metadata.csv`** — same rule as the `[Vamp]` intro tag. A block that made sense for one night would otherwise reappear on every setlist generated thereafter.
  - **Re-check the floor sheet's page count after adding one.** The shaded entries carry 1px of vertical padding each, deliberately minimal; a block on an already-tight sheet can tip it to two pages.
- **Title tags**: a per-gig suffix after one song's title, printed bold on the set table and inside the bold title on the floor sheet, the way `[X]` marks the emergency cut — e.g. `Valerie [Band Intros]` for where the band gets introduced. `apply_substitution.py --tag "Valerie" "Band Intros"` adds one (repeatable; replaces any tag the song already has), `--untag "Valerie"` removes it. Carried as a `<!--tag:LABEL-->` marker in the `.md` title cell, so it rides along with the song through reorders and later revisions. Per-gig, like shading: it lives in the setlist `.md`, never `songs_metadata.csv`. It widens the floor-sheet title, so keep it short and re-check that page still fits on one sheet.

> **Note**: Vocalist target percentages are used internally by the solver but are **not** published in the report.

---

### Segue Handling

Segue groups (songs performed with no gap between them) are defined by the `order_rules` column in `songs_metadata.csv` and enforced by `get_segue_groups()` / `tag_emergency_cuts()` in `build_setlist.py` (e.g. keeping segue-linked songs together, never picking one as the emergency cut). This matters when reading or editing a song's `intro_notes`, not just when generating a setlist:

- **Segue song order is canonical**: songs within a segue group MUST appear in the order defined by `order_rules`. This applies in sets, encores, and breaks.
- ⚠️ **Critical**: A song whose `intro_notes` begins with `SEGUE` is always the **destination** (it comes *second*). The source song has a plain intro note and appears *first*. Never invert this.
- Full canonical segue order reference (all groups):

  | Source → Destination | Source intro | Destination intro |
  |---|---|---|
  | **Superstition** → **Valerie** *(either/or)* | `drums` | `Bass and drums` |
  | **Maneater** → **Valerie** *(either/or)* | `Bass intro` (bass outro leads into Valerie) | `Bass and drums` |
  | **Brown Eyed Girl** → **Hey Jealousy** | `Jon starts` | `SEGUE Jon piano, Martin to electric` |
  | **Peg** → **Second Chance** | `Alex counts us in` | `SEGUE (Cmaj7 to Cm) Jon` |
  | **Funkytown** → **Miss You** → **Reeling in the Years** → **Don't Stop** | `Jon starts` | `SEGUE Jon` → `SEGUE (E7 Resolve) JJ starts` → `SEGUE Piano` |
- **Alternative lead-ins**: an `order_rules` cell can hold several chains separated by `|`. *Valerie* carries `Superstition -> SEGUE Valerie | Maneater -> SEGUE Valerie`: it follows one or the other, never both. `pick_segue_groups()` picks one at random per build from those whose songs are all available, and the other source plays as a standalone song. *Valerie* is never in a yacht show (it isn't yacht or classic rock), so there *Maneater* plays on its own. Don't add it to the yacht pool for the segue's sake; that was tried and the band took it out.
- **Segues are a soft requirement**: the rule check warns about a broken one and never errors. When a chain is missing a song (*Funkytown* isn't in the yacht pool), keeping the rest together is optional; the builder does so about half the time.
- **Never invent or infer segue transitions** — only use what is explicitly in `intro_notes`.

## Setlist Rules (check_setlist.py)

Every finished setlist must satisfy these rules. The solver applies most of them while it builds, but setlists are then edited by hand and by `apply_substitution.py`, and before this check existed nothing re-verified the result — which is how Danny's ended up with both emergency cuts at #4 (one from a hand re-order, one moved to save page space). `scripts/check_setlist.py` reads the printed `.md` plus `songs_metadata.csv` and reports every break:

```bash
python3 scripts/check_setlist.py "setlists/<gig>/<gig>.md"
```

`build_setlist.py` and `apply_substitution.py` run it on every setlist they write and print the result (`✅ Rule check: no issues`, or the list). It never blocks a write — the band can knowingly override a rule, and the printout is how they find out they have. **Fix every ERROR before a setlist goes to the band; a WARNING is a deliberate override or nothing.**

| Rule | Severity | What it checks |
| :--- | :--- | :--- |
| `emergency-cut` | ERROR | Each main set has at least one cut (unless the header says `- **Emergency Cut:** None for this gig`); every cut is in the **back half of its set and never the closer** (`cut_window()`), and not a segue-chain song. A second cut is fine — Robert's had two. |
| `segue-order` | WARNING | Chain members in the same set appear in `order_rules` order. |
| `segue-cue` | WARNING | A song printing a `SEGUE…` cue has its chain predecessor directly before it. When the predecessor is cut, de-segue the cue (`Jon starts (no segue)`). |
| `duplicate` / `unknown-song` | ERROR | Every scheduled title is in the database, once. |
| `archived` | ERROR | Nothing archived is scheduled. |
| `seasonal` | ERROR | Seasonal songs only in season for the gig date (see Seasonal Column). |
| `absent-member` | ERROR | Nothing whose `substitution_notes` names a missing member and says "Cut song" (`cut_without()` in `build_setlist.py` — the builder, `apply_substitution.py`, the request list and this check all use it). It used to match only notes starting "If Martin is out:", which missed *Ventura Highway*'s "Requires Martin, David AND JJ … Cut song if any of them is out". |
| `coverage` | ERROR | **The setlist and the request list together are exactly the active repertoire** — every gig-ready, non-archived, in-season song playable with tonight's lineup is on one or the other, none is on both, and nothing inactive is on the request list. Only checked on setlists with a REQUEST LIST page. |
| `vocal-run` | WARNING | No lead vocalist more than 3 in a row (overridable: a present vocalist's only lead outranks the streak rule). |
| `vocal-health` | WARNING | At least 2 songs between two of Lauren's taxing songs. |
| `gig-ready` | WARNING | A scheduled song that isn't gig-ready (allowed with `--include-not-ready`). |

- **The cut window is the back half, not the closer.** `tag_emergency_cuts()` searches a narrower window for its own pick (it also skips the second-to-last song, so the cut usually lands a little earlier), then tries the second-to-last song before ever falling back to a segue-chain song. The band hand-picks second-to-last cuts routinely (*Respect* at Can Bar and Empire), so the rule allows it. The picker can only choose from the order it's given, so the solver also prefers any running order with a non-chain song in every set's window (`has_cut_slot()`), however the vocals score. A chain-song cut is now only possible when no candidate at that relaxation level avoids it, and the rule check flags it.
- **Moving a cut to fix a page break is not allowed.** Find the space another way.
- **`test_setlist.py`'s `test_rules()`** runs the check on fresh solver output, on every committed setlist in the current format (one with a REQUEST LIST; gigs already played skip `coverage` and `archived`, since the repertoire has moved on), and on broken copies to prove each main rule is actually caught. Setlists from before the check existed are history: three of them break rules (Local Bar & Grill scheduled *Ventura Highway* with Martin out; Bear Cave Lake printed *Hey Jealousy*'s SEGUE cue without *Brown Eyed Girl*), and they're left as played.
- **Writing the check turned up two solver bugs**, both fixed: the automatic encore filler could pick a lone segue-chain song (*Reeling in the Years* in the encores, still cued `SEGUE`), and the cut picker fell back to a chain song when the second-to-last song was a valid pick.

## Setlist Programming Strategies

When generating setlists, consider the following programming strategies to optimize the gig's energy flow and crowd response:

### 1. The Energy Bell Curve (BPM V-Shape)
* **Goal**: Maximize impact at key moments of the set.
* **Approach**: 
  - Start the set with a high-energy, recognizable opener (e.g. *Working for the Weekend*).
  - Transition into mid-tempo songs in the middle of the set to allow the crowd (and singers) to breathe.
  - Ramp energy back up for a dramatic finish, ending on the highest-energy, crowd-pleasing show closers (e.g. *Roll with the Changes*).
* **Implementation**: The `build_setlist.py` script applies a V-shape pacing order automatically to the middle items of a set using BPM.

### 2. The Dance Peak (Late-Set Momentum)
* **Goal**: Build a sustained dance floor during the second half of the set.
* **Approach**:
  - Group dancing-friendly songs back-to-back (e.g., *Valerie*, *Superstition*, *Funkytown*, *Pink Pony Club*) towards the end of the set (just before the closer).
  - Minimize transitions (keep the transition buffer tight or segue them where possible) to maintain momentum.

### 3. Vocalist Vibe & Health Rotations
* **Goal**: Keep the band's stage presence dynamic while protecting vocal cords.
* **Approach**:
  - **Every vocalist present at the gig must have at least one lead song. This rule supersedes the 3-in-a-row rotation rule** — if giving a vocalist their required lead creates a streak, the streak is acceptable. Absent vocalists (e.g. "No David") are exempt.
  - Rotate lead vocalists (Lauren, Jon, Martin, David) to prevent any one singer from leading more than 3 songs in a row (secondary to the rule above).
  - Separate vocally taxing/gravelly songs (such as *Zombie* or *Respect* for Lauren) by at least 2 non-taxing songs to allow recovery.
  - **Split the leads evenly within each set, not just across the gig.** The solver scores each candidate by how close the whole gig's lead split is to the targets, plus half that weight (`SET_BALANCE_WEIGHT`) for how close each set's own split is — so the gig-wide split comes first and the per-set split is the lower-priority term. Added after Pub 78 (2026-11-13) had Lauren on 11 of Set 1's 18 leads but only 7 of Set 2's. The report's **Set Vocal Balance** row prints each set's counts and turns ⚠️ when anyone's share of a set is more than 10 points off target (`SET_BALANCE_TOLERANCE`).

### 4. Acoustic Breaks (Mid-Gig Downtime)
* **Goal**: Give the full band a musical breather between main sets, with vocal variety.
* **Approach**:
  - Schedule 10-minute "Acoustic Sets" between main sets, filled with acoustic/either-arrangement songs.
  - **Acoustic Vocalist Coverage**: `select_acoustic_pool_songs()` in `build_setlist.py` tries to have every present vocalist (with at least one eligible acoustic-pool song) lead at least one acoustic-break song, picking their first eligible option, then filling any remaining slots from whatever's left. This is a best-effort goal, not a hard constraint — reported in the report's constraints table as "Acoustic Vocalist Coverage" (✅ full coverage / ⚠️ partial, naming who missed out / ❌ no acoustic songs available at all, silent breaks used instead).
  - Songs that require Martin's acoustic guitar (*Landslide*, *Blackbird*) are cut from the acoustic break pool when Martin is out. Songs with a Martin-out substitution (*Wish You Were Here*, *Ventura Highway*, *Ooh La La*) remain in the pool.
