"""MediaDock command-line entry point."""

from __future__ import annotations

import multiprocessing
import sys
from typing import Sequence

from mediadock.version import APP_VERSION
from mediadock.app import run_application


def main(argv: Sequence[str] | None = None) -> int:
    multiprocessing.freeze_support()
    args = list(argv if argv is not None else sys.argv)
    if "--version" in args:
        print(f"MediaDock {APP_VERSION}")
        return 0
    smoke_test = "--smoke-test" in args
    screenshot_path = ""
    if "--screenshot" in args:
        index = args.index("--screenshot")
        if index + 1 >= len(args):
            print("--screenshot requires an output path", file=sys.stderr)
            return 2
        screenshot_path = args[index + 1]
        del args[index : index + 2]
    args = [argument for argument in args if argument != "--smoke-test"]
    return run_application(args, smoke_test=smoke_test, screenshot_path=screenshot_path)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
