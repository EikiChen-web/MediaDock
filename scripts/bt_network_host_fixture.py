"""Test-only native host wrapper. Never packaged or imported by MediaDock.

Only changes local DHT routing validation/bootstrap and a child-local TLS trust
file. Production network settings are otherwise passed through unchanged.
"""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--fixture-config", required=True)
    args, remainder = parser.parse_known_args()
    allowed = (ROOT / ".cache/bt2b").resolve()
    path = Path(args.fixture_config).resolve()
    if not path.is_relative_to(allowed) or path.stat().st_size > 4096:
        raise ValueError("Isolated local fixture config required")
    config = json.loads(path.read_text(encoding="utf-8"))
    if set(config) - {"dht_port", "ca_file"}:
        raise ValueError("Unsupported fixture config")
    port = config.get("dht_port", 0)
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Invalid DHT fixture port")
    if config.get("ca_file"):
        ca = Path(config["ca_file"]).resolve()
        if not ca.is_relative_to(path.parent) or not ca.is_file():
            raise ValueError("CA must belong to this fixture")
        os.environ["SSL_CERT_FILE"] = str(ca)
    from mediadock import bt_host
    original = bt_host.session_settings
    def settings(profile):
        value = original(profile)
        if value["enable_dht"]:
            if not port:
                raise ValueError("Public bootstrap prohibited in this fixture")
            value.update(dht_bootstrap_nodes="127.0.0.4:" + str(port),
                listen_interfaces="127.0.0.1:0", outgoing_interfaces="127.0.0.1",
                dht_restrict_routing_ips=False, dht_restrict_search_ips=False, dht_enforce_node_id=False)
        return value
    bt_host.session_settings = settings
    sys.argv = [sys.argv[0], *remainder]
    bt_host.main()


if __name__ == "__main__":
    main()
