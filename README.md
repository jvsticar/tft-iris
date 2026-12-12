# TFT IRIS

**IRIS** (Intelligent Review & Insight System) is a Teamfight Tactics coach for high-elo players:
a chat assistant backed by a meta engine built from Master+ ranked games.

| Part | Status |
|---|---|
| Meta engine: tier list, comp guides, item stats from Riot match data | built ([backend](backend/README.md)) |
| IRIS chat assistant (local web UI, Claude) | built ([backend](backend/README.md)) |
| Comp browser and editor, team planner | planned |
| In-game overlay (comp planner, augment info) | planned |
| Game recorder and post-game coach | planned |

## Quick start (Windows)

```powershell
git clone https://github.com/jvsticar/tft-iris
cd tft-iris\backend
pip install -e .

# Game data and meta (needs a Riot API key from developer.riotgames.com)
$env:RIOT_API_KEY = "RGAPI-..."
$env:TFT_PLATFORM = "euw1"      # your server: na1, euw1, kr, oc1, ...
python -m meta_engine update

# IRIS
ant auth login                  # or set ANTHROPIC_API_KEY
python -m iris
```

## Riot rules

Riot doesn't allow third-party tools to give live, personalized instructions during a game, or to
show augment win rates or placements in-game. IRIS's in-game mode answers as a reference guide
only. Personalized advice belongs in the post-game review.
