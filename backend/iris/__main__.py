"""Start IRIS:  python -m iris  [--port 8765] [--no-browser] [--data-dir data]"""

import argparse
from pathlib import Path

from meta_engine.config import Settings

from .assistant import Iris
from .knowledge import Knowledge
from .server import serve


def main() -> None:
    p = argparse.ArgumentParser(prog="iris")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--data-dir", help="meta engine data folder (default: ./data)")
    args = p.parse_args()

    settings = Settings()
    if args.data_dir:
        settings.data_dir = Path(args.data_dir)
    kb = Knowledge(settings)
    status = kb.status()
    if not status["has_static"]:
        print("warning: no game data. Run `python -m meta_engine static` first.")
    elif not status["has_meta"]:
        print("note: no comp data yet; IRIS can look things up but has no tier list until "
              "`python -m meta_engine update` runs.")

    server = serve(Iris(kb), args.port, open_browser=not args.no_browser)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nIRIS signing off.")


if __name__ == "__main__":
    main()
