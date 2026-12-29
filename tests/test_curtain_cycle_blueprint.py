from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined


BLUEPRINT = Path(__file__).resolve().parents[1] / "无线窗帘电动窗单键循环控制.yaml"


def test_device_events_and_mqtt_topics_use_the_configured_button() -> None:
    doc = yaml.load(BLUEPRINT.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    inputs = doc["blueprint"]["input"]
    assert inputs["z2m_device"]["default"] == ""
    assert doc["variables"]["z2m_dev"] == "z2m_device"
    triggers = {item["id"]: item for item in doc["trigger"]}
    legacy = triggers["z2m_legacy"]
    assert set(legacy["event_type"]) == {"zha_event", "deconz_event", "mqtt"}
    assert legacy["event_data"] == {"device_id": "z2m_device"}
    mqtt = triggers["z2m_mqtt"]
    assert mqtt["topic"] == "z2m_action_topic"
    assert mqtt["payload"] == "z2m_action"

    gate = Environment(undefined=StrictUndefined).from_string(doc["condition"][0]["value_template"])

    def matches(trigger, device=""):
        result = gate.render(trigger=trigger, z2m_dev=device, z2m_cmd="arrow_left_click")
        return yaml.safe_load(result)

    for field in ("command", "event", "payload"):
        data = {"device_id": "remote", field: "arrow_left_click"}
        event = {"id": "z2m_legacy", "event": {"data": data}}
        assert matches(event, "remote") is True
        assert matches(event) is False
        data[field] = "arrow_right_click"
        assert matches(event, "remote") is False

    for action, expected in (("arrow_left_click", True), ("arrow_right_click", False)):
        assert matches({"id": "z2m_mqtt", "payload_json": {"action": action}}) is expected
