"""Command line: python -m meta_engine <command>

  static     download the current set's champions/traits/items/augments
  crawl      fetch recent high-elo ranked games from the Riot API
  build      group boards into comps, tier them, write meta.json
  tierlist   print the tier list from meta.json
  items      item explorer, e.g.  items jinx guinsoo glove
  update     static + crawl + build in one go (what you'd schedule daily)
"""

from __future__ import annotations

import argparse
import json
import sys

from . import export, pipeline, static_data
from .analysis.items import item_options
from .config import Settings
from .riot_client import RiotAuthError
from .storage import Store


def _apply_args(s: Settings, args) -> None:
    for name, attr in (("max_players", "max_players"), ("days", "lookback_days"), ("min_games", "min_comp_games")):
        value = getattr(args, name, None)
        if value:
            setattr(s, attr, value)


def cmd_static(s: Settings, args) -> None:
    pipeline.refresh_static(s, args.set)
    print(f"  saved to {s.static_path}")


def cmd_crawl(s: Settings, args) -> None:
    _apply_args(s, args)
    if not s.api_key:
        print("note: RIOT_API_KEY is not set; requests will only work if a proxy injects the key.")
    pipeline.crawl(s)


def cmd_build(s: Settings, args) -> None:
    _apply_args(s, args)
    print_tierlist(pipeline.build(s, args.patch))


def print_tierlist(meta) -> None:
    print(f"\nTier list - {meta['set']} patch {', '.join(meta['patches'])} "
          f"({meta['sample']['matches']} matches)")
    print(f"{'tier':<5}{'comp':<40}{'avg':>6}{'top4':>7}{'win':>7}{'play':>7}{'games':>7}")
    for c in meta["comps"]:
        print(f"{c['tier']:<5}{c['name'][:39]:<40}{c['avg_placement']:>6.2f}{c['top4_rate']:>7.0%}"
              f"{c['win_rate']:>7.0%}{c['play_rate']:>7.1%}{c['games']:>7}")


def cmd_tierlist(s: Settings, args) -> None:
    print_tierlist(json.loads(s.meta_path.read_text(encoding="utf-8")))


def cmd_items(s: Settings, args) -> None:
    static = static_data.load(s.static_path)
    unit = static_data.find_champion(static, args.unit)
    if not unit:
        sys.exit(f"No champion matches '{args.unit}'")
    held = []
    for q in args.held:
        it = static_data.find_item(static, q)
        if not it:
            sys.exit(f"No item matches '{q}'")
        held.append(it)
    store = Store(s.db_path)
    patches = export.choose_patches(store, static["set"], args.patch)
    res = item_options(store.boards(patches, static["set"]), static, unit, held, s.prior_weight,
                       min_games=args.min_games)
    store.close()
    print(f"{res['unit_name']} holding {', '.join(res['held_names']) or 'nothing'}: "
          f"{res['matching_games']} games, avg {res['matching_avg_placement']:.2f} "
          f"(all {res['unit_name']}: {res['unit_games']} games, avg {res['unit_avg_placement']:.2f})")
    print("\nBest items to add:")
    for i in res["best_items"]:
        print(f"  {i['name']:<32} avg {i['avg_placement']:.2f}  ({i['vs_baseline']:+.2f})  {i['games']} games")
    for comp, options in res["component_completions"].items():
        print(f"\nWhat to build from {static['items'][comp]['name']}:")
        for i in options:
            print(f"  {i['name']:<32} avg {i['avg_placement']:.2f}  {i['games']} games")
    print("\nBest full builds:")
    for bld in res["best_builds"]:
        print(f"  {' + '.join(bld['names']):<70} avg {bld['avg_placement']:.2f}  {bld['games']} games")


def cmd_update(s: Settings, args) -> None:
    _apply_args(s, args)
    print_tierlist(pipeline.update(s, args.set, args.patch))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="meta_engine", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--platform", help="na1, euw1, kr, oc1, ... (default: $TFT_PLATFORM or na1)")
    p.add_argument("--data-dir", help="where to keep the database and output (default: the IRIS app's data folder)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("static"); sp.add_argument("--set", help="e.g. TFTSet17 (default: newest)")
    sp.set_defaults(fn=cmd_static)

    sp = sub.add_parser("crawl")
    sp.add_argument("--max-players", type=int); sp.add_argument("--days", type=int)
    sp.set_defaults(fn=cmd_crawl)

    sp = sub.add_parser("build")
    sp.add_argument("--patch"); sp.add_argument("--min-games", type=int)
    sp.set_defaults(fn=cmd_build)

    sp = sub.add_parser("tierlist"); sp.set_defaults(fn=cmd_tierlist)

    sp = sub.add_parser("items")
    sp.add_argument("unit"); sp.add_argument("held", nargs="*")
    sp.add_argument("--patch"); sp.add_argument("--min-games", type=int, default=10)
    sp.set_defaults(fn=cmd_items)

    sp = sub.add_parser("update")
    sp.add_argument("--set"); sp.add_argument("--max-players", type=int); sp.add_argument("--days", type=int)
    sp.add_argument("--patch"); sp.add_argument("--min-games", type=int)
    sp.set_defaults(fn=cmd_update)

    args = p.parse_args(argv)
    s = Settings()
    if args.platform:
        s.platform = args.platform.lower()
    if args.data_dir:
        from pathlib import Path
        s.data_dir = Path(args.data_dir)
    try:
        args.fn(s, args)
    except RiotAuthError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
