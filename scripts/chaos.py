#!/usr/bin/env python3
"""Control fault injection in the demo app.

python scripts/chaos.py set --error-rate 0.4 --latency-ms 800
python scripts/chaos.py show
python scripts/chaos.py reset
"""

import argparse
import json

import stacklib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    setter = sub.add_parser("set")
    setter.add_argument(
        "--error-rate", type=float, default=0.0, help="extra failure probability 0-1"
    )
    setter.add_argument("--latency-ms", type=int, default=0, help="extra latency per /api request")
    sub.add_parser("reset")
    sub.add_parser("show")
    args = parser.parse_args()

    if args.cmd == "set":
        state = stacklib.set_chaos(args.error_rate, args.latency_ms)
    elif args.cmd == "reset":
        state = stacklib.reset_chaos()
    else:
        state = stacklib.get_json(f"{stacklib.URLS['app']}/chaos")
    print(json.dumps(state))


if __name__ == "__main__":
    main()
