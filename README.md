# TFT IRIS

**IRIS** (Intelligent Review & Insight System) is a Teamfight Tactics coach for high-elo players:
a chat assistant backed by a meta engine built from high-rank ranked games (Platinum+ by default, Master+ fetched first).

| Part | Status |
|---|---|
| Meta engine: tier list, comp guides, item stats from Riot match data | built ([backend](backend/README.md)) |
| IRIS chat assistant and Windows app (installer, settings, auto data updates) | built |
| Comp browser and editor, team planner (when to buy) | built |
| In-game overlay (pinned comp plan, augment lookup, item recipes) | built |
| Game detection and recorder (automatic In-game mode) | built |
| Post-game coach (Games tab, reviews, trends, IRIS coaching) | built |
| In-app updates | built |
| Voice: IRIS reads replies aloud | built (speech input: planned) |

## What's in the app

- **Chat**: ask IRIS anything about the current meta. She looks things up in the data instead of
  guessing, and knows your saved comps and your games.
- **Comps**: the tier list with each comp's board, items, augments and a level-by-level "when to
  buy" plan. Copy & edit any comp or build your own; pin one to the overlay.
- **Games**: your recent games, each reviewed against the high-rank meta (comp contest, carry items
  and stars, level, unspent gold, augments, near-miss traits, the lobby), plus trends across games.
  Press **Coach me on this game** for IRIS's take.
- **Overlay**: a small always-on-top window over the game with your pinned comp's plan, an augment
  lookup (what it does, which comps take it) and the item recipe grid. It opens and closes with
  your games (play TFT in Borderless or Windowed mode so it can sit on top).
- **Game detection**: IRIS sees when a TFT game starts and ends through Riot's official Live
  Client Data API (on your PC only), switches In-game mode for you, records your level and gold
  over time if the game exposes them, and reviews the game a few minutes after it ends.

## Install (Windows)

1. Open the [latest release](https://github.com/jvsticar/tft-iris/releases/latest) and download
   **IRIS-Setup-x.y.z.exe**.
2. Run it. The app isn't code-signed, so Windows may say "Windows protected your PC": click
   **More info → Run anyway**. No admin rights needed.
3. Open **IRIS** from the Start menu. On first launch, Settings opens: paste your
   [Claude API key](https://platform.claude.com/keys/api-keys), your
   [Riot API key](https://developer.riotgames.com) and pick your server.

IRIS then downloads game data and builds the tier list in the background (Settings → Data shows
progress). Keys are stored only on your PC, in `%LOCALAPPDATA%\IRIS\settings.json`.

Every push to `main` builds the app on GitHub Actions and publishes it as a new release. IRIS
checks for new releases and offers **Install & restart**; your settings, comps and games are kept.

For the post-game coach, add your Riot ID (Name#TAG) in Settings, or just play a game with IRIS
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
only, the overlay shows only what you chose (your pinned comp, augment text, recipes), and augment
stats are hidden everywhere while a game is running. Personalized advice belongs in the post-game
review. IRIS never reads the screen or game memory; game detection uses Riot's Live Client Data API.
