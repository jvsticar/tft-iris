# TFT IRIS

**IRIS** (Intelligent Review & Insight System) is a Teamfight Tactics stats explorer and post-game
coach for high-elo players, built from high-rank ranked games (Platinum+ by default, Master+ fetched first).

| Part | Status |
|---|---|
| Data engine: unit, item, augment and trait stats from Riot match data | built ([backend](backend/README.md)) |
| Stats tab: tactics.tools-style tables, best-in-slot items per unit, augments by pick stage | built |
| Post-game review: augments, line and economy graded, written up by IRIS | built |
| IRIS chat assistant and Windows app (installer, settings, auto data updates) | built |
| Game detection and recorder (automatic In-game mode) | built |
| In-game overlay (item recipes, augment text) | built |
| In-app updates | built |
| Voice: IRIS reads replies aloud | built (speech input: planned) |
| League of Legends (Summoner's Rift) post-game review | built |

## What's in the app

- **Stats**: units, items, augments and traits with average placement, top 4, win and play rates.
  Click a unit for its best 3-item builds, best single items and star levels; an item for its best
  holders; an augment for how it does at each pick stage (2-1, 3-2, 4-2) and the lines it's best in.
- **Review**: after every game IRIS downloads it from Riot and reviews three things, each graded:
  **augment selections** (strength at the stage you took them, fit with your line), **line
  selection** (strength, contest, whether another line suited your augments, carry items vs
  best-in-slot) and **economy** (level for the stage, gold left, the level/gold timeline if
  recorded). With screen reading on, it also judges each augment pick against the other cards you
were offered, and your gold round by round (interest, level timings, roll-downs, HP lost while
sitting on gold). IRIS writes it up automatically (needs Claude API credits), plus trends across games.
- **Chat**: ask IRIS about stats, items or your games. She looks things up instead of guessing.
- **Overlay**: a small always-on-top window with the item recipe grid and an augment text lookup
  (no augment stats in-game). It opens and closes with your games (Borderless or Windowed mode).
- **Game detection**: IRIS sees when a TFT game starts and ends through the League client's local
  API and Riot's Live Client Data API (on your PC only, with the game process as a last resort),
  switches In-game mode for you, and reviews the game after it ends.
- **Screen reading** (on by default, Borderless/Windowed mode): about once a second IRIS reads the
  round, your gold (it finds the gold coin on the shop bar and reads the number next to it), your
  level and the augment cards when they're up, using Windows' built-in text recognition. Settings
  shows how many reads worked; **Save a test capture** saves what it sees to
  `%LOCALAPPDATA%\IRIS\captures` if something looks off.
- **League of Legends review** (Review tab, **Summoner's Rift** switch): IRIS notices your Summoner's
  Rift games too. While you play she quietly records your gold, level, deaths and items every five
  seconds (nothing on screen). After the game she downloads the match and its timeline from Riot
  and reviews five things, each graded: **deaths** (where, who killed you, allies near, gold you
  were holding, what your team lost while you were dead, all on a minimap), **laning** (gold, CS
  and XP against your lane opponent at 10 and 15, with a gold-difference chart), **map and
  objectives** (kill participation, where you were for each dragon and Baron, where you spent
  each phase), **vision** and **economy and build** (completed items, gold left unspent). She also
  writes it up and tracks patterns across games (how you die, what keeps happening). Ranked and
  normal Summoner's Rift games only; ARAM and other modes are skipped. There is no video recording.

## Install (Windows)

1. Open the [latest release](https://github.com/jvsticar/tft-iris/releases/latest) and download
   **IRIS-Setup-x.y.z.exe**.
2. Run it. The app isn't code-signed, so Windows may say "Windows protected your PC": click
   **More info → Run anyway**. No admin rights needed.
3. Open **IRIS** from the Start menu. On first launch, Settings opens: paste your
   [Claude API key](https://platform.claude.com/keys/api-keys), your
   [Riot API key](https://developer.riotgames.com) and pick your server.

IRIS then downloads game data and builds the stats in the background (Settings → Data shows
progress). Keys are stored only on your PC, in `%LOCALAPPDATA%\IRIS\settings.json`.

Every push to `main` builds the app on GitHub Actions and publishes it as a new release. IRIS
checks for new releases and offers **Install & restart**; your settings and games are kept.

For post-game reviews, add your Riot ID (Name#TAG) in Settings, or just play a game with IRIS
open and it fills itself in.

## Run from source

```powershell
cd backend
pip install -e ".[app]"
python -m iris.app            # desktop window
python -m meta_engine update  # data refresh from the command line (RIOT_API_KEY, TFT_PLATFORM)
```

## Riot rules

Riot doesn't allow third-party tools to give live, personalized instructions during a game, or to
show augment win rates or placements in-game. IRIS's in-game mode answers as a reference guide
only, the overlay shows only reference info (item recipes, augment text), and augment
stats are hidden everywhere while a game is running. Personalized advice belongs in the post-game
review. IRIS never reads game memory or touches game files; game detection uses the League client's local API
and Riot's Live Client Data API. The optional screen reader (Settings) reads your gold, the round
and the augment cards you're offered from your own screen while you play, shows nothing during the
game, keeps no images, and only uses what it read in the post-game review.

For League of Legends IRIS gives no in-game help at all: no timers, no enemy cooldown or
summoner-spell tracking, no "go here" calls. During a League game it only records your own
stats from the Live Client Data API; everything else waits for the post-game review.
