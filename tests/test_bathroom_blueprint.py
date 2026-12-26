from __future__ import annotations

from datetime import datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT_PATH = ROOT / "卫生间智能控制.yaml"
TZ = ZoneInfo("Asia/Shanghai")


class BlueprintLoader(yaml.SafeLoader):
    pass


def _input(loader: BlueprintLoader, node: yaml.Node) -> dict[str, str]:
    return {"__input__": loader.construct_scalar(node)}


BlueprintLoader.add_constructor("!input", _input)


class FakeState:
    def __init__(self, state: str) -> None:
        self.state = state


def load_blueprint() -> dict:
    return yaml.load(BLUEPRINT_PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)


def window_close_template() -> str:
    document = load_blueprint()
    return next(
        trigger["value_template"]
        for trigger in document["trigger"]
        if trigger.get("id") == "trigger_window_close"
    )


def render_window_close_trigger(
    *,
    probe: datetime,
    window_close_time: str = "22:00:00",
    window_close_end_time: str = "06:00:00",
    window_auto_close: bool = True,
    window_state: str = "open",
    active_state: str = "off",
    post_state: str = "off",
    template: str | None = None,
) -> bool:
    if template is None:
        template = window_close_template()

    def parse_clock(value: str) -> time:
        hour, minute, second = (int(part) for part in value.split(":"))
        return time(hour, minute, second)

    def today_at(value: str) -> datetime:
        return datetime.combine(probe.date(), parse_clock(value), tzinfo=TZ)

    def states(entity_id: str) -> str:
        return window_state if entity_id == "cover.window" else "off"

    def expand(entity_ids) -> list[FakeState]:
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
        return [FakeState(active_state if "active" in item else post_state) for item in entity_ids]

    environment = Environment()
    environment.globals.update(now=lambda: probe, today_at=today_at, states=states, expand=expand)
    rendered = environment.from_string(template).render(
        tv_window_auto_close=window_auto_close,
        tv_window_close_time=window_close_time,
        tv_window_close_end_time=window_close_end_time,
        tv_input_bool_active="input_boolean.active",
        tv_input_bool_post="input_boolean.post",
        tv_cover_window="cover.window",
    )
    return bool(yaml.safe_load(rendered))


def test_window_close_ignores_morning_openings_after_close_period_ends() -> None:
    for hour, minute in ((6, 0), (6, 33), (8, 35), (8, 59), (9, 0), (12, 0)):
        assert (
            render_window_close_trigger(probe=datetime(2026, 9, 16, hour, minute, tzinfo=TZ))
            is False
        ), (hour, minute)


def test_window_close_still_fires_during_the_night_period() -> None:
    assert render_window_close_trigger(probe=datetime(2026, 9, 15, 22, 0, tzinfo=TZ)) is True
    assert render_window_close_trigger(probe=datetime(2026, 9, 15, 23, 30, tzinfo=TZ)) is True
    assert render_window_close_trigger(probe=datetime(2026, 9, 16, 3, 0, tzinfo=TZ)) is True
    assert render_window_close_trigger(probe=datetime(2026, 9, 16, 5, 59, tzinfo=TZ)) is True


def test_window_close_period_boundaries_are_half_open() -> None:
    assert render_window_close_trigger(probe=datetime(2026, 9, 16, 21, 59, 59, tzinfo=TZ)) is False
    assert render_window_close_trigger(probe=datetime(2026, 9, 16, 22, 0, 0, tzinfo=TZ)) is True
    assert render_window_close_trigger(probe=datetime(2026, 9, 17, 5, 59, 59, tzinfo=TZ)) is True
    assert render_window_close_trigger(probe=datetime(2026, 9, 17, 6, 0, 0, tzinfo=TZ)) is False


def test_window_close_period_follows_configured_end_time() -> None:
    early = datetime(2026, 9, 16, 4, 30, tzinfo=TZ)
    assert render_window_close_trigger(probe=early, window_close_end_time="06:00:00") is True
    assert render_window_close_trigger(probe=early, window_close_end_time="04:00:00") is False
    assert render_window_close_trigger(probe=early, window_close_end_time="08:00:00") is True


def test_window_close_supports_same_day_period() -> None:
    template = window_close_template()
    assert (
        render_window_close_trigger(
            probe=datetime(2026, 9, 16, 7, 0, tzinfo=TZ),
            window_close_time="06:00:00",
            window_close_end_time="22:00:00",
            template=template,
        )
        is True
    )
    assert (
        render_window_close_trigger(
            probe=datetime(2026, 9, 16, 23, 0, tzinfo=TZ),
            window_close_time="06:00:00",
            window_close_end_time="22:00:00",
            template=template,
        )
        is False
    )


def test_window_close_keeps_existing_guards() -> None:
    night = datetime(2026, 9, 16, 23, 30, tzinfo=TZ)
    assert render_window_close_trigger(probe=night, window_state="closed") is False
    assert render_window_close_trigger(probe=night, active_state="on") is False
    assert render_window_close_trigger(probe=night, post_state="on") is False
    assert render_window_close_trigger(probe=night, window_auto_close=False) is False


def test_window_close_period_is_disabled_when_times_are_equal() -> None:
    for hour in (0, 6, 12, 22):
        assert (
            render_window_close_trigger(
                probe=datetime(2026, 9, 16, hour, 30, tzinfo=TZ),
                window_close_time="22:00:00",
                window_close_end_time="22:00:00",
            )
            is False
        ), hour


def test_window_close_ignores_blind_open_time() -> None:
    document = load_blueprint()
    template = window_close_template()

    assert "tv_blind_open_time" not in template
    assert "tv_blind_open_time" not in document["trigger_variables"]


def test_window_close_input_and_trigger_are_wired() -> None:
    document = load_blueprint()
    inputs = document["blueprint"]["input"]["section_env"]["input"]
    triggers = {trigger.get("id"): trigger for trigger in document["trigger"]}

    assert inputs["setting_window_close_end_time"]["default"] == "06:00:00"
    assert "time" in inputs["setting_window_close_end_time"]["selector"]
    assert inputs["setting_window_close_time"]["default"] == "22:00:00"

    assert triggers["trigger_window_close"]["platform"] == "template"
    assert document["trigger_variables"]["tv_window_close_end_time"] == {
        "__input__": "setting_window_close_end_time"
    }
    assert document["trigger_variables"]["tv_window_close_time"] == {
        "__input__": "setting_window_close_time"
    }


# --- 离开逻辑守卫：洗澡中 / 水在流时不得关灯 -------------------------------------
#
# 事故复盘（2026-09-27 外卫淋浴）：
#   21:12:21 淋浴区人体存在瞬时 off -> 四个传感器全部 off，命中 leave_check；
#   21:12:52（+30s 无人关灯延时）HA 关掉外卫全部灯（壁灯 / 射灯28 / 灯带56）。
#   此时水浸传感器仍为 on（21:02:34 起持续有水），人也在淋浴房里。
#   注意：input_bool_active 早在 21:02:09 就已被掉线引发的 leave_check 清掉，
#   所以「只守标志位」挡不住这次事故 —— 水浸传感器才是可靠信号。

MAIN_SENSOR = "binary_sensor.main"
SHOWER_SENSOR = "binary_sensor.shower"
ZONE_A_SENSOR = "binary_sensor.zone_a"
WATER_SENSOR = "binary_sensor.water"
ACTIVE_FLAG = "input_boolean.active"


def choose_branches() -> list[dict]:
    return load_blueprint()["action"][0]["choose"]


def pump_script() -> dict:
    path = ROOT / "scripts" / "circulation_pump_preheat.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_shared_pump_preserves_direct_start_and_shutoff_rules() -> None:
    doc = load_blueprint()
    inputs = doc["blueprint"]["input"]["section_env"]["input"]
    assert inputs["pump_min_start_interval"]["default"] == 0
    assert inputs["pump_preheat_script"]["default"] == []
    for key in ("pump_min_start_interval", "pump_preheat_script"):
        assert doc["variables"]["var_inputs"][key] == {"__input__": key}
    entry = next(b for b in choose_branches() if b["conditions"][0]["condition"] == "or")
    assert {c["id"] for c in entry["conditions"][0]["conditions"]} == {
        "entry_main", "entry_shower", "entry_zone_a", "entry_zone_b",
    }
    preheat = entry["sequence"][0]
    assert preheat["if"] == [{
        "condition": "numeric_state",
        "entity_id": {"__input__": "weather_temp_sensor"},
        "below": {"__input__": "setting_pump_temp_threshold"},
    }]
    choice = preheat["then"][0]
    direct, shared = choice["choose"]
    env = Environment(undefined=StrictUndefined)
    direct_guard = env.from_string(direct["conditions"][0]["value_template"])
    for minutes in (0, 10, 15):
        assert yaml.safe_load(direct_guard.render(
            var_inputs={"pump_min_start_interval": minutes}
        )) is (minutes == 0)
    assert direct["sequence"][-1]["action"] == "switch.turn_on"
    check_script = env.from_string(shared["conditions"][0]["value_template"])
    for script, status, valid in [([], None, False), ("script.p", "unavailable", False),
                                  ("script.p", "off", True), ("script.p", "on", True)]:
        assert yaml.safe_load(check_script.render(
            var_inputs={"pump_preheat_script": script}, states=lambda _: status
        )) is valid
    assert choice["default"][0]["action"] == "system_log.write"
    call, = shared["sequence"]
    assert call["action"] == "script.turn_on" and call["continue_on_error"]
    assert call["target"]["entity_id"] == {"__input__": "pump_preheat_script"}
    assert call["data"]["variables"] == {
        "pump": {"__input__": "switch_pump"},
        "interval_minutes": {"__input__": "pump_min_start_interval"},
    }
    timeout = next(t for t in doc["trigger"] if t["id"] == "pump_timeout")
    assert timeout["for"] == {"minutes": {"__input__": "pump_max_runtime"}}
    assert inputs["pump_max_runtime"]["default"] == 1
    for trigger in ("pump_timeout", "leave_check"):
        assert contains_action(branch_for(trigger), "switch.turn_off")


@pytest.mark.parametrize("minutes", [1, 10, 15])
def test_pump_interval_starts_at_confirmation_and_survives_early_off(minutes) -> None:
    script = pump_script()
    assert script["mode"] == "single"  # 主卫、外卫并发时，第二个请求不排队
    seq = script["sequence"]
    gate = next(s["value_template"] for s in seq if s.get("condition") == "template")
    env = Environment(undefined=StrictUndefined)
    idle = env.from_string(gate)
    timer = seq[0]["variables"]["interval_timer"]
    pump = "switch.pump"

    def allowed(timer_state, pump_state):
        states = {timer: timer_state, pump: pump_state}
        return yaml.safe_load(idle.render(
            interval_timer=timer, pump=pump, is_state=lambda key, state: states[key] == state
        ))

    assert not allowed("idle", "on")  # 手动已开，既不重发也不启动计时
    assert allowed("idle", "off")
    start = next(s for s in seq if s.get("action") == "timer.start")
    duration = env.from_string(start["data"]["duration"]["seconds"])
    # 设备已开，服务晚 2 秒才返回。HA Timer 从当前整秒计时。
    returned = START + timedelta(seconds=2)
    seconds = float(duration.render(
        pump=pump, states={pump: SimpleNamespace(last_changed=START)},
        now=lambda: returned, as_timestamp=datetime.timestamp, interval_minutes=minutes,
    ))
    deadline = returned.replace(microsecond=0) + timedelta(seconds=seconds)
    assert deadline == START + timedelta(minutes=minutes)
    for elapsed in (15, minutes * 60 - 1, minutes * 60):
        restored = "active" if START + timedelta(seconds=elapsed) < deadline else "idle"
        assert allowed(restored, "off") is (elapsed == minutes * 60)
    assert [s["action"] for s in seq if "action" in s] == ["switch.turn_on", "timer.start"]


def test_pump_preheat_rejects_failed_timer_and_unconfirmed_start() -> None:
    seq = pump_script()["sequence"]
    env = Environment(undefined=StrictUndefined)
    on = next(i for i, s in enumerate(seq) if s.get("action") == "switch.turn_on")
    timer = next(i for i, s in enumerate(seq) if s.get("action") == "timer.start")
    check = next(s for s in seq[:on] if "restore" in s.get("if", ""))
    assert check["then"][0]["action"] == "system_log.write"
    assert check["then"][-1]["error"]
    for status, restore, error in [("idle", False, True), ("unavailable", True, True),
                                    ("paused", True, True), ("active", True, False),
                                    ("idle", True, False)]:
        assert yaml.safe_load(env.from_string(check["if"]).render(
            interval_timer="timer.p", states=lambda _: status, state_attr=lambda *_: restore,
        )) is error
    wait, timeout = seq[on + 1:timer]
    assert wait["timeout"] and wait["continue_on_timeout"]
    for success in (False, True):
        assert yaml.safe_load(env.from_string(wait["wait_template"]).render(
            pump="switch.p", is_state=lambda key, state: success and state == "on",
        )) is success
        assert yaml.safe_load(env.from_string(timeout["if"]).render(
            wait={"completed": success},
        )) is not success
    assert timeout["then"][0]["action"] == "system_log.write"
    assert timeout["then"][-1]["error"]


def branch_for(trigger_id: str) -> dict:
    for branch in choose_branches():
        for condition in branch.get("conditions", []):
            if condition.get("condition") == "trigger" and condition.get("id") == trigger_id:
                return branch
    raise AssertionError(f"no choose branch for trigger id {trigger_id!r}")


def template_conditions(branch: dict) -> list[str]:
    return [
        condition["value_template"]
        for condition in branch.get("conditions", [])
        if condition.get("condition") == "template"
    ]


def water_guard_template() -> str:
    """The running-water guard among the leave_check branch conditions."""
    for template in template_conditions(branch_for("leave_check")):
        if "water_leak_sensor" in template and "presence_sensor" not in template:
            return template
    raise AssertionError("leave_check branch has no running-water guard")


def aio_template_probe(
    template: str,
    *,
    water: str = "off",
    active: str = "off",
    sensor_states: dict[str, str] | None = None,
) -> bool:
    """Render a blueprint template with HA-like `is_state` global + test."""
    states = {
        MAIN_SENSOR: "off",
        SHOWER_SENSOR: "off",
        ZONE_A_SENSOR: "off",
        WATER_SENSOR: water,
    }
    states.update(sensor_states or {})

    def is_state(entity_id: str, expected: str) -> bool:
        if entity_id == ACTIVE_FLAG:
            return active == expected
        return states.get(entity_id, "off") == expected

    environment = Environment()
    environment.globals.update(is_state=is_state, expand=lambda value: [], states=lambda value: "off")
    environment.tests["is_state"] = is_state
    rendered = environment.from_string(template).render(
        var_inputs={
            "main_presence_sensor": MAIN_SENSOR,
            "shower_presence_sensor": SHOWER_SENSOR,
            "zone_a_presence_sensor": ZONE_A_SENSOR,
            "zone_b_presence_sensor": [],
            "water_leak_sensor": WATER_SENSOR,
            "input_bool_active": ACTIVE_FLAG,
        }
    )
    return bool(yaml.safe_load(rendered))


def render_water_guard(*, water: str = "off", template: str | None = None) -> bool:
    """是否允许进入离开流程（True = 水已停）。"""
    if template is None:
        template = water_guard_template()
    return aio_template_probe(template, water=water)


def sensor_refresh_template(
    *,
    water: str = "off",
    active: str = "off",
    sensor_states: dict[str, str] | None = None,
    template: str | None = None,
) -> bool:
    """The post-delay re-check that must gate the actual light switch-off."""
    if template is None:
        template = light_off_recheck_template()
    return aio_template_probe(
        template, water=water, active=active, sensor_states=sensor_states
    )


def leave_light_sequence() -> list[dict]:
    branch = branch_for("leave_check")
    parallel = next(step["parallel"] for step in branch["sequence"] if "parallel" in step)
    return parallel[0]["sequence"]


def contains_action(step: dict, action: str) -> bool:
    """True if the step performs `action`, descending into nested branches."""
    if step.get("action") == action:
        return True
    if "sequence" in step:
        return any(contains_action(child, action) for child in step["sequence"])
    if "parallel" in step:
        return any(contains_action(child, action) for child in step["parallel"])
    if "then" in step:
        return any(contains_action(child, action) for child in step["then"])
    if "else" in step:
        return any(contains_action(child, action) for child in step["else"])
    return False


def step_templates(step: dict) -> list[str]:
    """Template conditions attached to a step (directly or via a nested `if`)."""
    templates = []
    if step.get("condition") == "template":
        templates.append(step["value_template"])
    if step.get("condition") == "and":
        templates += [
            condition["value_template"]
            for condition in step["conditions"]
            if condition.get("condition") == "template"
        ]
    for key in ("if", "conditions"):
        for condition in step.get(key, []) or []:
            if condition.get("condition") == "template":
                templates.append(condition["value_template"])
    return templates


def light_off_recheck_template() -> str:
    """The template guarding the delayed light switch-off."""
    sequence = leave_light_sequence()
    delay_index = next(index for index, step in enumerate(sequence) if "delay" in step)
    for step in sequence[delay_index + 1 :]:
        if not contains_action(step, "light.turn_off"):
            continue
        for template in step_templates(step):
            if "presence_sensor" in template or "water_leak_sensor" in template:
                return template
    raise AssertionError("no re-check guarding light.turn_off after the delay")


def test_leave_branch_ignores_shower_while_water_is_running() -> None:
    # 事故现场：水一直在流 -> 绝不能执行离开关灯流程。
    assert render_water_guard(water="on") is False


def test_leave_branch_still_runs_after_water_stops() -> None:
    # 水停后才允许走离开流程（否则标志位/循环泵/除湿收尾会永远清不掉）。
    assert render_water_guard(water="off") is True


def test_leave_light_off_rechecks_emptiness_and_water() -> None:
    """关灯延时不只用于等待；延时结束后必须重新确认仍然无人且水已停。"""
    assert sensor_refresh_template(water="on", active="off") is False
    assert sensor_refresh_template(water="off", active="off") is True
    assert (
        sensor_refresh_template(
            water="off", active="off", sensor_states={SHOWER_SENSOR: "on"}
        )
        is False
    )


def test_leave_branch_delay_precedes_light_off() -> None:
    """延时必须在关灯之前，确保「持续无人」而不是瞬时无人。"""
    sequence = leave_light_sequence()
    delay_index = next(index for index, step in enumerate(sequence) if "delay" in step)
    turn_off_index = next(
        index for index, step in enumerate(sequence) if contains_action(step, "light.turn_off")
    )
    assert delay_index < turn_off_index


def state_triggers() -> list[tuple[str, str, str]]:
    """(entity_id, to, id) for every state trigger in the blueprint."""
    document = load_blueprint()
    rows = []
    for trigger in document["trigger"]:
        if trigger.get("platform") != "state":
            continue
        entity_id = trigger["entity_id"]
        if isinstance(entity_id, dict):
            entity_id = entity_id["__input__"]
        rows.append((entity_id, trigger.get("to"), trigger.get("id")))
    return rows


def test_reentry_restarts_pending_light_off() -> None:
    """mode: restart + 进人触发 = 延时期间重新进人会取消本次关灯。

    这是「持续无人」的第一道保障：延时还没走完就有人进来，
    自动化被 restart，关灯动作根本不会执行。
    """
    document = load_blueprint()
    assert document["mode"] == "restart"

    triggers = state_triggers()
    for sensor in ("main_presence_sensor", "shower_presence_sensor"):
        assert (sensor, "on") in {(entity, to) for entity, to, _ in triggers}, sensor


def test_running_water_restarts_pending_light_off() -> None:
    """延时期间水龙头/花洒再次出水，也应取消本次关灯。"""
    triggers = state_triggers()
    assert ("water_leak_sensor", "on") in {(entity, to) for entity, to, _ in triggers}


def test_water_stop_rechecks_the_leave_flow() -> None:
    """守卫拦下后，水停时必须能重新触发收尾，否则标志位/灯永远清不掉。"""
    triggers = state_triggers()
    assert ("water_leak_sensor", "off", "leave_check") in triggers


def test_safety_stop_is_not_gated_by_running_water() -> None:
    """熔断分支不能依赖水停，否则水浸传感器卡住就永远无法收尾。"""
    templates = template_conditions(branch_for("force_safety_stop"))
    assert not any("water_leak_sensor" in template for template in templates)


# --- 补光分支：不得再依赖「主灯已开」 -------------------------------------------


def entry_light_if(trigger_id: str) -> dict:
    """The per-zone light `if` block inside the shared entry branch."""
    for branch in choose_branches():
        for condition in branch.get("conditions", []):
            if condition.get("condition") != "or":
                continue
            ids = {item.get("id") for item in condition.get("conditions", [])}
            if trigger_id not in ids:
                continue
            for step in branch["sequence"]:
                if "if" not in step:
                    continue
                for inner in step["if"]:
                    if inner.get("condition") == "trigger" and inner.get("id") == trigger_id:
                        return step
    raise AssertionError(f"no entry light block for trigger id {trigger_id!r}")


def entry_light_templates(trigger_id: str) -> list[str]:
    return [
        condition["value_template"]
        for condition in entry_light_if(trigger_id)["if"]
        if condition.get("condition") == "template"
    ]


def entry_light_or_block(trigger_id: str) -> dict:
    """The `or` block gating a follow-zone light (main-light-on OR dark)."""
    for condition in entry_light_if(trigger_id)["if"]:
        if condition.get("condition") == "or":
            return condition
    raise AssertionError(f"{trigger_id} has no or-block gating its light")


def test_follow_branches_can_light_up_on_their_own() -> None:
    """主灯被关掉后，淋浴区/扩展区在黑暗中再次进人时仍应能自己开灯。

    事故：21:12:52 主灯被离开逻辑关掉，21:22:19 淋浴区再次进人却无法开灯
    （当时照度 4.0 lx，远低于阈值 30 lx）。
    """
    for trigger_id in ("entry_shower", "entry_zone_a", "entry_zone_b"):
        or_block = entry_light_or_block(trigger_id)
        conditions = or_block["conditions"]

        templates = [c["value_template"] for c in conditions if c.get("condition") == "template"]
        numerics = [c for c in conditions if c.get("condition") == "numeric_state"]

        # 一条「跟随已有照明」，一条「黑暗中自主判断」，任一成立即可。
        assert len(conditions) == 2, (trigger_id, conditions)
        assert any("light_sink_area" in template for template in templates), trigger_id
        assert len(numerics) == 1, trigger_id
        assert numerics[0]["below"] == {"__input__": "illuminance_threshold"}, trigger_id
        assert numerics[0]["entity_id"] == {"__input__": "illuminance_sensor"}, trigger_id


def test_follow_branches_do_not_require_main_light() -> None:
    """主灯依赖必须是 or 的一个分支，不能是独立的 AND 条件（否则永远开不了灯）。"""
    for trigger_id in ("entry_shower", "entry_zone_a", "entry_zone_b"):
        for condition in entry_light_if(trigger_id)["if"]:
            if condition.get("condition") != "template":
                continue
            assert "light_sink_area" not in condition["value_template"], (
                f"{trigger_id} still hard-requires the main light being on"
            )


def test_follow_branches_keep_night_suppression() -> None:
    """去掉主灯依赖的同时，起床模式抑制必须保留。"""
    for trigger_id in ("entry_shower", "entry_zone_a", "entry_zone_b"):
        templates = entry_light_templates(trigger_id)
        assert any("input_get_up_mode" in template for template in templates), trigger_id


def test_follow_branches_still_turn_on_lights() -> None:
    for trigger_id in ("entry_shower", "entry_zone_a", "entry_zone_b"):
        actions = [step.get("action") for step in entry_light_if(trigger_id)["then"]]
        assert "light.turn_on" in actions, trigger_id


# 暖风续开：用真实蓝图中的判定模板回放插座功率变化。
START = datetime(2026, 12, 20, 21, 0, 14, 323000, tzinfo=TZ)
HEATING = f"heating:{START.timestamp()}"
POWER = "sensor.heater_power"
CYCLE = "input_text.heat_cycle"


@lru_cache
def heat_transition_template():
    return Environment(undefined=StrictUndefined).from_string(
        load_blueprint()["variables"]["heater_transition"]
    )


def heat_transition(
    seconds, old, new, *, cycle=HEATING, active="on", session_start=-1, unit="W",
    trigger_id="heater_power", helper=CYCLE,
):
    def reading(value):
        return SimpleNamespace(
            state=str(value), last_changed=START + timedelta(seconds=seconds),
            attributes={"unit_of_measurement": unit},
        )

    entities = {
        ACTIVE_FLAG: SimpleNamespace(state=active, last_changed=START + timedelta(seconds=session_start)),
        CYCLE: SimpleNamespace(state=cycle),
    }
    return heat_transition_template().render(
        trigger=SimpleNamespace(id=trigger_id, from_state=reading(old), to_state=reading(new)),
        var_inputs={
            "input_bool_active": ACTIVE_FLAG,
            "heater_power_sensor": POWER,
            "heater_heat_cycle": helper,
        },
        states=lambda entity: entities[entity].state,
        is_state=lambda entity, state: entities[entity].state == state,
        expand=lambda entity: [entities[entity]],
        as_timestamp=lambda instant: instant.timestamp(),
    ).strip()


@pytest.mark.parametrize("seconds", [900, 900.614, 903.409, 908.713, 930])
def test_first_heat_drop_in_inclusive_window(seconds) -> None:
    assert heat_transition(seconds, 2202, 22) == "cooling"
    assert heat_transition(seconds, 2202, 1) == "renew"


@pytest.mark.parametrize("seconds", [589, 899.999, 930.001, 1200])
def test_early_or_late_drop_consumes_eligibility(seconds) -> None:
    assert heat_transition(seconds, 2000, 22) == "done"
    assert heat_transition(seconds, 2000, 0) == "done"
    assert heat_transition(910, 22, 0, cycle="done") == "ignore"


def test_fan_cooldown_is_not_part_of_heating_duration() -> None:
    # 12/19 停热在 15:08.713，完全待机已经是 15:30.335。
    assert heat_transition(908.713, 2013, 19) == "cooling"
    cooling = f"cooling:{START.timestamp() + 908.713}"
    assert heat_transition(930.335, 19, 0, cycle=cooling) == "renew"
    assert heat_transition(932, 0, 1, cycle="done") == "ignore"
    assert heat_transition(1830, 2200, 20, cycle="done") == "ignore"


def test_multiple_fan_readings_do_not_move_the_window() -> None:
    # 12/18 的插座先报 49 W，然后 20 W，最后 1 W。
    assert heat_transition(900.614, 2050, 49) == "cooling"
    cooling = f"cooling:{START.timestamp() + 900.614}"
    assert heat_transition(911.369, 49, 20, cycle=cooling) == "ignore"
    assert heat_transition(921.814, 20, 1, cycle=cooling) == "renew"
    assert heat_transition(990, 20, 1, cycle=cooling) == "done"
    assert heat_transition(920, 20, 2100, cycle=cooling) == "done"


def test_heat_tracking_rejects_invalid_or_unrelated_events() -> None:
    assert heat_transition(905, 2200, 0, active="off") == "ignore"
    assert heat_transition(905, 2200, 0, helper=[]) == "ignore"
    assert heat_transition(905, 2200, 0, session_start=500) == "ignore"
    assert heat_transition(905, 2200, 0, cycle="unknown") == "ignore"
    assert heat_transition(905, 2000, "unavailable") == "done"
    assert heat_transition(905, "unknown", 0) == "done"
    assert heat_transition(905, 2200, 0, unit="kW") == "done"
    assert heat_transition(905, 2100, 1800) == "ignore"
    assert heat_transition(905, 21, 0) == "ignore"
    assert heat_transition(905, 2100, 1, trigger_id="leave_check") != "ignore"


def test_reheat_is_opt_in_and_does_not_restart_unrelated_actions() -> None:
    doc = load_blueprint()
    inputs = doc["blueprint"]["input"]["section_heater"]["input"]
    for key in ("heater_power_sensor", "heater_heat_cycle"):
        assert inputs[key]["default"] == []
        assert doc["variables"]["var_inputs"][key] == {"__input__": key}
    power = next(t for t in doc["trigger"] if t["id"] == "heater_power")
    assert power["entity_id"] == {"__input__": "heater_power_sensor"}
    guard = Environment().from_string(doc["condition"][0]["value_template"])
    for value in ("ignore", "done", "cooling", "renew", "normal"):
        assert yaml.safe_load(guard.render(heater_transition=value)) is (value != "ignore")
    assert heat_transition_template().render().strip() == "normal"


def test_heating_timestamp_is_saved_alongside_initial_command_only() -> None:
    modes = next(step for step in branch_for("shower_start")["sequence"] if "choose" in step)
    heat = modes["choose"][0]["sequence"]
    env = Environment(undefined=StrictUndefined)
    stamp = env.from_string(heat[-2]["variables"]["heat_started"]).render(now=lambda: START)
    start, record = heat[-1]["parallel"]
    assert start["sequence"][0]["data"]["hvac_mode"] == "heat"
    assert start["sequence"][1]["action"] == "cover.close_cover"
    enabled = env.from_string(record["if"][0]["value_template"])
    for sensor, helper, expected in [(POWER, CYCLE, True), ([], CYCLE, False), (POWER, [], False)]:
        inputs = {"heater_power_sensor": sensor, "heater_heat_cycle": helper}
        assert yaml.safe_load(enabled.render(var_inputs=inputs)) is expected
    save = record["then"][0]
    assert save["action"] == "input_text.set_value"
    assert save["target"]["entity_id"] == {"__input__": "heater_heat_cycle"}
    assert env.from_string(save["data"]["value"]).render(heat_started=stamp) == HEATING
    assert all(step.get("action") != "input_text.set_value" for step in modes["default"])


def test_safety_stop_disarms_reheat_before_power_drops() -> None:
    seq = branch_for("force_safety_stop")["sequence"]
    disarm = next(i for i, s in enumerate(seq) if s.get("action") == "input_boolean.turn_off"
                  and s["target"]["entity_id"] == {"__input__": "input_bool_active"})
    off = next(i for i, s in enumerate(seq) if s.get("data", {}).get("hvac_mode") == "off")
    assert disarm < off


def test_repeated_water_on_and_ventilation_do_not_override_shower() -> None:
    def guard(name):
        return {"condition": "state", "entity_id": {"__input__": "input_bool_active"}, "state": name}

    assert guard("off") in branch_for("shower_start")["conditions"]
    assert guard("off") in branch_for("toilet_seat_on")["conditions"]
    entry = next(b for b in choose_branches() if b["conditions"][0]["condition"] == "or")
    ventilation = next(s for s in entry["sequence"] if any(
        a.get("data", {}).get("hvac_mode") == "fan_only" for a in s.get("then", [])
    ))
    assert guard("off") in ventilation["if"]


def test_renew_consumes_cycle_before_rechecking_water_and_standby() -> None:
    seq = branch_for("heater_power")["sequence"]
    save = next(i for i, s in enumerate(seq) if s.get("action") == "input_text.set_value")
    state = Environment(undefined=StrictUndefined).from_string(seq[save]["data"]["value"])
    assert state.render(heater_transition="renew").strip() == "done"
    assert state.render(heater_transition="done").strip() == "done"
    trigger = SimpleNamespace(to_state=SimpleNamespace(last_changed=START))
    assert state.render(heater_transition="cooling", trigger=trigger,
                        as_timestamp=lambda t: t.timestamp()).strip() == f"cooling:{START.timestamp()}"
    assert seq[-1]["action"] == "climate.set_hvac_mode"
    assert seq[-1]["data"]["hvac_mode"] == "heat"
    checks = seq[save + 1:-1]
    renew = Environment().from_string(next(s["value_template"] for s in checks if "renew" in s.get("value_template", "")))
    for value in ("done", "cooling", "renew"):
        assert yaml.safe_load(renew.render(heater_transition=value)) is (value == "renew")
    wait = next(s for s in checks if "wait_template" in s)
    assert wait["continue_on_timeout"] is False
    for name, value in (("input_bool_active", "on"), ("water_leak_sensor", "on"), ("heater_climate", "off")):
        assert {"condition": "state", "entity_id": {"__input__": name}, "state": value} in checks
    power = Environment().from_string(next(s["value_template"] for s in checks
                                          if "heater_power_sensor" in s.get("value_template", "")))
    for watts, expected in [(0, True), (2, True), (22, False), ("unavailable", False)]:
        result = power.render(var_inputs={"heater_power_sensor": POWER}, states={POWER: watts}.get)
        assert yaml.safe_load(result) is expected
