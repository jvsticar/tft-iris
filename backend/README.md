# TFT coach backend

Two parts that share one data folder:

- **IRIS** (Intelligent Review & Insight System): the TFT coach you chat with.
- **meta engine**: builds the tier list, comp guides and item stats IRIS answers from.

## IRIS

```powershell
pip install -e .
ant auth login            # or set ANTHROPIC_API_KEY
python -m iris            # opens http://127.0.0.1:8765 in your browser
```

She runs on Claude Opus 5.5 (`IRIS_MODEL` / `IRIS_EFFORT` env vars to change). Her tools are
lookups over the meta engine's data: tier list, comp search (including "what can I play with an
X emblem"), comp guides, champion/trait/item/augment lookup, and the item explorer. The
**In game** switch applies Riot's rules: reference answers only, no live calls, no augment stats.
It will flip automatically once game detection exists. The server only listens on 127.0.0.1.

## Meta engine

Builds an up-to-date comp tier list, comp guides and item stats from real high-elo ranked games.
This is step 1 of the TFT coach app; the desktop app reads the `meta.json` it writes.

Pure Python 3.10+, standard library only. Runs on Windows, macOS and Linux.

## Setup

1. Get a Riot API key at <https://developer.riotgames.com>. A development key works for testing
   but expires every 24 hours; apply for a free **personal** key for daily use.
2. Set it, plus your server:

   ```powershell
   # Windows PowerShell
   $env:RIOT_API_KEY = "RGAPI-..."
   $env:TFT_PLATFORM = "euw1"     # na1, euw1, eun1, kr, jp1, oc1, br1, la1, la2, tr1, me1, sg2, ...
   ```

## Use

```bash
python -m meta_engine update            # static data + crawl + build: run this daily
python -m meta_engine tierlist          # print the tier list
python -m meta_engine items jinx guinsoo glove   # item explorer
```

Or step by step: `static` (Community Dragon data), `crawl` (`--max-players 50` for a quick
first run), `build` (`--patch 16.24`, `--min-games 50`).

A first crawl of the whole Challenger/GM/Master ladder takes a few hours on a development or
personal key (100 requests per 2 minutes). Later runs only fetch new games.

## Output: `data/meta.json`

- `comps`: every comp with enough games, best first. Each has its tier, avg placement, top-4 /
  win / play rate, carries and item holders (with their best items and full builds), core and
  flex units, a suggested final board, active traits, final level, a leveling plan (a heuristic,
  marked `"source": "heuristic"`), and commonly taken augments.
- `unit_items`: per champion, the best items and full builds across all comps.

## How it works

- **Comps:** each final board is keyed by its main carry (the unit holding the most items) and
  that carry's strongest active trait. Keys with enough games become comps. Rare variants merge
  into the most similar comp by unit overlap. Near-duplicate comps merge together.
- **Score and tiers:** average placement shrunk toward 4.5 with 30 games' weight, so comps with
  a small sample don't rank high by luck. S < 4.05, A < 4.3, B < 4.5, C < 4.7, else D.
- **Patch:** uses the newest patch, adding the previous one if the newest has under 300 games.
- **Set:** the game files can contain an unreleased set; `update` checks which set ranked games
  are actually on and uses that.

## Riot policy notes

- Augment placement stats are only in `augments_out_of_game_only`. The app must not show them
  in-game (Riot / Overwolf rules). `common_augments` (no stats) is fine in-game.
- The item explorer answers questions you type in. It is not fed from the live game.
- Riot's match data has final boards only, so the leveling plan is a heuristic, not measured.

## Tests

```bash
pip install pytest && python -m pytest
```
