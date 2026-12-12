# TFT IRIS

**IRIS** (Intelligent Review & Insight System) is a Teamfight Tactics coach for high-elo players:
a chat assistant backed by a meta engine built from Master+ ranked games.

| Part | Status |
|---|---|
| Meta engine: tier list, comp guides, item stats from Riot match data | built ([backend](backend/README.md)) |
| IRIS chat assistant and Windows app (installer, settings, auto data updates) | built |
| Comp browser and editor, team planner | planned |
| In-game overlay (comp planner, augment info) | planned |
| Game recorder and post-game coach | planned |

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

Every push to `main` builds the app on GitHub Actions (download it from the run's artifacts);
version tags (`v0.1.0`, ...) publish a release.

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
only. Personalized advice belongs in the post-game review.
