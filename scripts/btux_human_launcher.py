"""Human-owned foreground coordinator; package bytes checked before each GUI start."""
import argparse
from uuid import uuid4

from btux_demo import ROOT, package, run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binding", required=True)
    parser.add_argument("--binding-sha256", required=True)
    args = parser.parse_args()
    candidate = package(args.binding, args.binding_sha256)
    stage = "rc3" if "-RC3-" in candidate.name else "rc2"
    args.id = stage + uuid4().hex[:10]
    args.source = False
    work = ROOT / ".cache/btux" / ("demo" + args.id)
    print("Demo ID: " + args.id, flush=True)
    print("Test data: " + str(work / "HUMAN-SANITY.txt"), flush=True)
    print("Reopen the same GUI/database: " + str(work / "REOPEN-GUI.cmd"), flush=True)
    print("Close the GUI normally; Ctrl+C here stops the owned fixture. Maximum lifetime: 30 minutes.", flush=True)
    run(args, work)


if __name__ == "__main__":
    main()
