import json
from pathlib import Path
import tomllib

from mediadock import __version__
from mediadock.core.bt_network import HOST_VERSION, PROTOCOL
from mediadock.version import APP_VERSION, PACKAGE_VERSION, RELEASE_LABEL, WINDOWS_VERSION
from test_bt_component import component


def test_release_version_sources_are_consistent():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__ == PACKAGE_VERSION == "0.3.0b2"
    assert APP_VERSION == HOST_VERSION == "0.3.0-beta2"
    assert RELEASE_LABEL == "v0.3.0-beta2"
    assert WINDOWS_VERSION == "0.3.0.0" and PROTOCOL == 4


def test_inventory_compatibility_does_not_require_marketing_version_equality(tmp_path):
    from mediadock.core.bt_component import verify_component
    root = tmp_path / "component"
    value = component(root)
    value["host_version"] = "0.3.0-beta2"
    (root / "inventory.json").write_text(json.dumps(value), encoding="utf-8")
    assert verify_component(root)["host_version"] == "0.3.0-beta2"


def test_cli_displays_user_version(capsys):
    from mediadock.main import main
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == "MediaDock 0.3.0-beta2\n"


def test_staging_records_release_label(tmp_path):
    from test_release_staging import _make_release_inputs
    from mediadock.release_staging import stage_release
    exe, tools, manifest = _make_release_inputs(tmp_path)
    result = stage_release(executable=exe, tool_root=tools, source_manifest=manifest, release_dir=tmp_path / "release")
    application = json.loads((result / "tools/manifest.json").read_text())["application"]
    assert application == {"version": APP_VERSION, "package_version": PACKAGE_VERSION,
                           "release_label": RELEASE_LABEL, "file_version": WINDOWS_VERSION}
