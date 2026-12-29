from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_restart_blueprints_omit_max_exceeded() -> None:
    offenders = []
    for path in sorted(ROOT.glob("*.yaml")):
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        if document.get("mode") == "restart" and "max_exceeded" in document:
            offenders.append(path.name)
    assert not offenders, offenders
