from __future__ import annotations

import ast
import csv
import json
import math
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from digital_pilot import behavior
from digital_pilot.behavior_export import export_behavior
from digital_pilot.control.energy_inceptor import (
    PulsedEnergyInceptorConfig,
    PulsedThrottleTrimController,
)
from digital_pilot.control.four_axis_spm import (
    FourAxisPilotController,
    FourAxisScheduleOverride,
    FourAxisSPMConfig,
)
from digital_pilot.control.hess_config import HessPitchMapping
from digital_pilot.control.hess_yaw import HessYawConfig, HessYawControlModel, HessYawMapping
from digital_pilot.control.models import CascadedPidControlModel
from digital_pilot.control.perceptual_gate import (
    AsynchronousPerceptualGate,
    ChannelPerceptualSample,
    PerceptualChannelConfig,
    PerceptualGateConfig,
)
from digital_pilot.control.roll_config import HessRollManifest, HessRollMapping, LateralIntent
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    MissionGuidance,
    MissionPhaseState,
)
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

CHANNELS = ("pitch", "roll", "yaw", "airspeed")
MODEL = "dm_4axis_spm"
ROOT = Path(__file__).resolve().parents[1]


def gate_config(enabled=True, offsets=(0, 0, 0, 0), **values):
    return PerceptualGateConfig(
        enabled=enabled,
        channels={
            key: PerceptualChannelConfig(initial_phase_offset_s=offset, **values)
            for key, offset in zip(CHANNELS, offsets, strict=True)
        },
    )


def snapshot(i=0, **signals):
    return AircraftStateSnapshot(
        aircraft_id="c172",
        source="fixture",
        sequence=i,
        simulator_time_s=i * 0.1,
        signals={
            "attitude.pitch_deg": 0.0,
            "attitude.roll_deg": 0.0,
            "airspeed.indicated_kt": 80.0,
            "airspeed.true_kt": 80.0,
            "altitude.agl_ft": 750.0,
            "altitude.msl_ft": 2000.0,
            "navigation.heading_deg": 359.0,
            "aero.sideslip_deg": 3.0,
            "rates.roll_deg_s": 0.0,
            "rates.yaw_deg_s": 0.0,
            "airframe.on_ground": False,
            "engine.throttle_ratio": 0.5,
            **signals,
        },
    )


@pytest.fixture
def config():
    roll = HessRollManifest.load(ROOT / "configs/control_models/hess_roll/manifest.yaml")
    params = roll.parameters.model_copy(update={"perceptual_error_deadband_deg": 0.8})
    roll = roll.model_copy(
        update={"parameters": params, "mapping": HessRollMapping(gain_ratio_per_n=0.1, sign=1)}
    )
    return FourAxisSPMConfig(
        pitch_parameters=params,
        pitch_mapping=HessPitchMapping(pitch_gain_ratio_per_n=0.1, pitch_sign=1),
        roll_manifest=roll,
        yaw_config=HessYawConfig(
            parameters=params, mapping=HessYawMapping(gain_ratio_per_n=0.1, sign=1)
        ),
        energy_config=PulsedEnergyInceptorConfig(),
        perceptual_gate=gate_config(deadband=0.25),
    )


def mission(phase="CRUISE", **targets):
    values = dict(
        target_pitch_deg=3.0,
        target_roll_deg=0.0,
        target_heading_deg=10.0,
        target_airspeed_kt=90.0,
        target_altitude_ft=2000.0,
        target_throttle=0.0,
    )
    return MissionGuidance(
        phase=MissionPhaseState(phase), source_rule_id="test", **(values | targets)
    )


def test_gate_refresh_boundaries_anchored_prediction_and_uncertainty():
    gate = AsynchronousPerceptualGate(
        gate_config(
            deadband=1, internal_model_scale=2, extrapolation_weight=0.5, extrapolation_decay_s=1
        )
    )
    errors, models = dict.fromkeys(CHANNELS, 4.0), dict.fromkeys(CHANNELS, 1.0)
    first = gate.step(errors, models, 0.05)["pitch"]
    assert first.refreshed and first.age_s == 0 and first.perceived_error == 3
    errors["pitch"], models["pitch"] = -10, 3
    ages = [gate.step(errors, models, dt)["pitch"] for dt in (0.05, 0.10, 0.05)]
    for sample, age in zip(ages[:2], (0.05, 0.15), strict=True):
        assert not sample.refreshed and sample.age_s == pytest.approx(age)
        assert sample.perceived_error == pytest.approx(3 - 2 * math.exp(-age))
        assert sample.uncertainty == pytest.approx(0.05 + age * 0.5)
    assert first.uncertainty < ages[0].uncertainty < ages[1].uncertainty
    assert ages[2].refreshed and ages[2].perceived_error == -9 and ages[2].age_s == 0
    assert ages[2].uncertainty == first.uncertainty


def test_first_scans_are_staggered_and_channel_override_is_local():
    gate = AsynchronousPerceptualGate(gate_config(offsets=(0, 0.06, 0.12, 0.18)))
    raw, internal = dict.fromkeys(CHANNELS, 4.0), dict.fromkeys(CHANNELS, 0.0)
    for tick, expected in enumerate(("pitch", "roll", "yaw", "airspeed")):
        samples = gate.step(raw, internal, 0.06)
        assert [k for k, v in samples.items() if v.refreshed] == [expected]
        if tick == 0:
            assert samples["roll"].perceived_error == 0
    samples = gate.step(raw, internal, 0.02, scan_interval_overrides_s={"pitch": 0.4, "yaw": 0.08})
    assert [k for k, v in samples.items() if v.refreshed] == ["yaw"]
    gate.reset()
    assert gate.step(raw, internal, 0.06)["pitch"].refreshed


def test_disabled_gate_delivers_instantaneous_signed_deadband_even_with_offsets():
    gate = AsynchronousPerceptualGate(gate_config(False, (0.1,) * 4, deadband=1))
    for raw, perceived in [(4, 3), (-4, -3), (0.5, 0), (-1, 0)]:
        samples = gate.step(dict.fromkeys(CHANNELS, raw), dict.fromkeys(CHANNELS, 50), 0.02)
        assert all(s.age_s == 0 and s.perceived_error == perceived for s in samples.values())


@pytest.mark.parametrize("bad", [True, math.nan, math.inf, -math.inf])
def test_strict_finite_contracts_and_gate_inputs(config, bad):
    for cls, data in [
        (PerceptualChannelConfig, {"deadband": bad}),
        (
            ChannelPerceptualSample,
            dict(
                channel="roll",
                raw_error=bad,
                perceived_error=0,
                age_s=0,
                uncertainty=0,
                refreshed=True,
            ),
        ),
        (HessYawMapping, {"gain_ratio_per_n": bad, "sign": 1}),
        (PulsedEnergyInceptorConfig, {"trim_threshold_n": bad}),
        (FourAxisScheduleOverride, {"scan_intervals_s": {"yaw": bad}}),
    ]:
        with pytest.raises(ValidationError):
            cls.model_validate(data)
    data = config.model_dump()
    data["roll_manifest"]["parameters"]["remnant_seed"] = bad
    with pytest.raises(ValidationError):
        FourAxisSPMConfig.model_validate(data)
    gate = AsynchronousPerceptualGate(config.perceptual_gate)
    with pytest.raises(ValueError):
        gate.step(dict.fromkeys(CHANNELS, bad), dict.fromkeys(CHANNELS, 0), 0.1)


def test_invalid_mapping_missing_channels_and_extra_keys_are_rejected():
    with pytest.raises(ValidationError):
        HessYawMapping(sign=True, gain_ratio_per_n=0.3)
    with pytest.raises(ValidationError):
        PerceptualGateConfig(channels={"pitch": PerceptualChannelConfig()})
    with pytest.raises(ValidationError):
        FourAxisScheduleOverride.model_validate({"urgenccy": 1})


def test_ground_rudder_feedforward_scales_through_rotation_and_clamps(config):
    yaw = HessYawControlModel(config.yaw_config)
    for i, (speed, expected) in enumerate([(0, 0.38), (20, 0.28545454545), (55, 0.12), (80, 0.12)]):
        state = snapshot(i, **{"airframe.on_ground": True, "airspeed.indicated_kt": speed})
        assert yaw.raw_tracking_error(state, target_heading_deg=2) == 3
        output, trace = yaw.step(0, state, 0.1, throttle_command=1)
        assert trace["feedforward"] == pytest.approx(expected)
        assert 0 < output <= config.yaw_config.output_limit
    low = snapshot(4, **{"altitude.agl_ft": 10})
    assert yaw.raw_tracking_error(low, target_heading_deg=1) == 2


@pytest.mark.parametrize("sign", [-1, 1])
def test_airborne_beta_and_ari_command_coordinating_rudder(config, sign):
    yaw = HessYawControlModel(config.yaw_config)
    for i in range(25):
        state = snapshot(i, **{"aero.sideslip_deg": 3 * sign})
        error = yaw.raw_tracking_error(state, target_heading_deg=80)
        assert error == 3 * sign
        output, _ = yaw.step(error, state, 0.1)
    assert output * sign > 0.01
    yaw.reset()
    output, trace = yaw.step(0, snapshot(), 0.1, roll_command=0.25 * sign)
    assert trace["feedforward"] == pytest.approx(0.045 * sign)
    assert output * sign > 0
    assert yaw.raw_tracking_error(
        snapshot(), target_heading_deg=355, decrab_active=True
    ) == pytest.approx(-1.55)


def test_yaw_limits_apply_to_actual_command_through_saturation_and_reversal(config):
    cfg = config.yaw_config.model_copy(update={"ari_gain": 1.0, "output_limit": 0.2})
    yaw = HessYawControlModel(cfg)
    previous = rate = 0
    outputs = []
    for i, target in enumerate([1] * 35 + [-1] * 40):
        output, _ = yaw.step(0, snapshot(i), 0.1, roll_command=target)
        next_rate = (output - previous) / 0.1
        assert abs(output) <= 0.2
        assert abs(next_rate) <= cfg.output_rate_per_s + 1e-10
        assert abs(next_rate - rate) <= cfg.output_acceleration_per_s2 * 0.1 + 1e-10
        previous, rate = output, next_rate
        outputs.append(output)
    assert max(outputs) == pytest.approx(0.2) and min(outputs) == pytest.approx(-0.2)


@pytest.mark.parametrize(
    "bad,dt",
    [
        (snapshot(1, **{"aero.sideslip_deg": -16}), 0.1),
        (snapshot(1, **{"rates.yaw_deg_s": 46}), 0.1),
        (snapshot(0), 0.1),
        (snapshot(1), 0.31),
        (snapshot(1).model_copy(update={"simulator_time_s": 1.0}), 0.1),
        (snapshot(1).model_copy(update={"simulator_time_s": None}), 0.1),
        (snapshot(1).model_copy(update={"aircraft_identity_token": "different"}), 0.1),
    ],
)
def test_yaw_faults_discard_all_history(config, bad, dt):
    yaw = HessYawControlModel(config.yaw_config)
    first = yaw.step(3, snapshot(), 0.1)
    with pytest.raises(ValueError):
        yaw.step(3, bad, dt)
    assert yaw.step(3, snapshot(), 0.1) == first


def energy_step(model, i=0, *, regime="CRUISE", speed=80, altitude=2000, force=0, **signals):
    return model.step(
        snapshot(i, **signals),
        0.1,
        target_airspeed_kt=speed,
        target_altitude_ft=altitude,
        pitch_force_n=force,
        regime=regime,
    )


def test_total_and_distribution_errors_use_equivalent_feet_and_optional_altitude():
    model = PulsedThrottleTrimController(PulsedEnergyInceptorConfig())
    # 80 -> 90 kt is 75.259183 equivalent feet of kinetic energy.
    kinetic = 75.259183
    for i, (altitude, dh) in enumerate([(2100, 100), (None, 0)]):
        result = energy_step(model, i, speed=90, altitude=altitude)
        assert result.total_energy_error_ft == pytest.approx(dh + kinetic)
        assert result.distribution_error_ft == pytest.approx(dh - kinetic)


@pytest.mark.parametrize(
    "regime,end",
    [("TAKEOFF_FULL_POWER", 1), ("GO_AROUND_FULL_POWER", 1), ("FLARE_IDLE", 0), ("GROUND_IDLE", 0)],
)
def test_power_procedures_slew_from_readback_to_endpoint(regime, end):
    model = PulsedThrottleTrimController(PulsedEnergyInceptorConfig(lever_slewing_rate_per_s=0.8))
    outputs = [energy_step(model, i, regime=regime).throttle for i in range(10)]
    sign = 1 if end else -1
    assert outputs[:6] == pytest.approx([0.5 + sign * 0.08 * i for i in range(1, 7)])
    assert outputs[6:] == [end] * 4


def test_leaving_procedural_power_holds_the_actual_lever_until_a_new_pulse():
    model = PulsedThrottleTrimController(PulsedEnergyInceptorConfig())
    last = energy_step(model, regime="TAKEOFF_FULL_POWER").throttle
    assert last == pytest.approx(0.58)
    assert all(energy_step(model, i).throttle == last for i in range(1, 15))


@pytest.mark.parametrize("regime", ["CRUISE", "APPROACH", "DESCENT", "ENERGY_RECOVERY"])
def test_quantized_throttle_pulses_have_refractory_and_exact_plateaus(regime):
    cfg = PulsedEnergyInceptorConfig(
        refractory_s=1, maximum_step=0.08, minimum_quantum=0.02, lever_slewing_rate_per_s=0.4
    )
    model = PulsedThrottleTrimController(cfg)
    samples = [energy_step(model, i, regime=regime, altitude=3000) for i in range(45)]
    pulses = [i for i, s in enumerate(samples) if s.throttle_step_delta]
    assert len(pulses) >= 3
    for start, end in zip(pulses, pulses[1:], strict=False):
        assert end - start >= 10
        assert samples[start].throttle_step_delta == pytest.approx(0.08)
        assert samples[start].throttle < samples[start + 1].throttle
        assert len({s.throttle for s in samples[start + 1 : end]}) == 1


@pytest.mark.parametrize(
    "speed,altitude,expected_sign",
    [
        (80, 2002, 0),
        (80, 2100, 1),
        (70, 2066, -1),
    ],
)
def test_either_threshold_can_trigger_independently(speed, altitude, expected_sign):
    cfg = PulsedEnergyInceptorConfig(
        energy_trigger_ft=40, airspeed_trigger_kt=5, airspeed_gain_per_kt=0.01
    )
    model = PulsedThrottleTrimController(cfg)
    steps = [
        energy_step(model, i, speed=speed, altitude=altitude).throttle_step_delta for i in range(50)
    ]
    assert any(x > 0 for x in steps) == (expected_sign == 1)
    assert any(x < 0 for x in steps) == (expected_sign == -1)


@pytest.mark.parametrize("force", [-4, 4])
def test_trim_requires_uninterrupted_eligible_force_and_unloads_in_its_direction(force):
    cfg = PulsedEnergyInceptorConfig(minimum_trim_agl_ft=300, trim_hold_s=0.5, trim_threshold_n=1)
    model = PulsedThrottleTrimController(cfg)
    for i in range(40):
        signals = {"altitude.agl_ft": 299 if i < 20 else 310, "airframe.on_ground": i >= 20}
        assert energy_step(model, i, force=force, **signals).recommended_trim_delta_ratio == 0
    samples = [energy_step(model, i, force=force) for i in range(40, 55)]
    assert all(x.recommended_trim_delta_ratio == 0 for x in samples[:4])
    assert any(x.recommended_trim_delta_ratio * force > 0 for x in samples)
    assert samples[-1].trim_relief_deg * force > 0


def test_trim_timer_counts_only_time_above_the_filtered_force_threshold():
    cfg = PulsedEnergyInceptorConfig(trim_hold_s=0.5, trim_threshold_n=1)
    model = PulsedThrottleTrimController(cfg)
    # Fbar = 4(1-exp(-t)) reaches 1 N at 0.288 s. First eligible delivery is 0.8 s.
    pulses = [energy_step(model, i, force=4).recommended_trim_delta_ratio for i in range(8)]
    assert pulses[:7] == [0] * 7
    assert pulses[7] == cfg.trim_step_ratio


@pytest.mark.parametrize("enabled", [False, True])
def test_each_hess_core_receives_exactly_one_deadband(config, enabled):
    cfg = config.model_copy(update={"perceptual_gate": gate_config(enabled, deadband=0.25)})
    model = FourAxisPilotController(cfg)
    output = model.step(
        mission(),
        snapshot(**{"attitude.roll_deg": -3}),
        0.1,
        lateral_intent=LateralIntent(mode="wings_level"),
    )
    trace = output.metadata[MODEL]
    for axis in ("pitch", "roll", "yaw"):
        raw = trace["perception"][axis]["raw_error"]
        assert raw > 0.25
        expected = raw - 0.25
        assert trace[axis]["state"]["perceived_error_deg"] == pytest.approx(expected)
    assert config.pitch_parameters.perceptual_error_deadband_deg == 0.8
    assert trace["yaw"]["state"]["perceived_error_deg"] == 2.75


def test_direct_axis_ownership_replay_and_causal_event_trace(config):
    snapshots = [snapshot(i) for i in range(55)]
    guidance = mission(target_altitude_ft=3000)
    controller = FourAxisPilotController(config)

    def replay():
        return [controller.step(guidance, s, 0.1) for s in snapshots]

    with (
        patch.object(CascadedPidControlModel, "compute", side_effect=AssertionError),
        patch.object(ClosedLoopMissionController, "compute", side_effect=AssertionError),
        patch.object(behavior, "point", wraps=behavior.point) as events,
    ):
        outputs = replay()
        controller.reset()
        assert [x.model_dump_json().encode() for x in outputs] == [
            x.model_dump_json().encode() for x in replay()
        ]
    assert {"perceptual_refresh", "throttle_step"} <= {
        call.args[1] for call in events.call_args_list
    }
    trace = outputs[-1].metadata[MODEL]
    assert isinstance(outputs[-1], ControlOutput) and outputs[-1].control_model_id == MODEL
    assert trace["axis_ownership"] == dict.fromkeys(("pitch", "roll", "yaw", "throttle"), MODEL)
    assert trace["configuration_hash"] == config.configuration_hash
    assert trace["calibration_status"] == "candidate_offline_only"
    for axis in ("pitch", "roll", "yaw"):
        assert trace[axis]["core_steps"] == 5
        assert getattr(outputs[-1], axis) > 0.0
    assert outputs[-1].throttle > 0.5


def test_turn_lift_exponential_flare_and_external_schedule(config):
    pilot = FourAxisPilotController(config)
    schedule = FourAxisScheduleOverride(
        resolved_pitch_reference_deg=2,
        decrab_active=True,
        throttle_regime="FLARE_IDLE",
        urgency=0.7,
        scan_intervals_s={"pitch": 0.05},
    )
    bank = LateralIntent(mode="bank_hold", bank_deg=10)
    previews = []
    for i, agl in enumerate([20, 15, 10, 5, 0]):
        state = snapshot(i, **{"attitude.roll_deg": 10, "altitude.agl_ft": agl})
        out = pilot.step(mission("APPROACH"), state, 0.1, lateral_intent=bank, schedule=schedule)
        trace = out.metadata[MODEL]
        assert trace["pitch"]["turn_lift_deg"] == pytest.approx(0.082457, abs=1e-5)
        assert trace["pitch"]["base_reference_deg"] == 2
        assert trace["perception"]["pitch"]["refreshed"]
        assert trace["yaw"]["decrab_active"] and trace["urgency"] == 0.7
        assert out.throttle < 0.5
        previews.append(trace["pitch"]["flare_preview_deg"])
    assert previews[0] == 0 and previews[-1] == pytest.approx(config.flare_preview_pitch_deg)
    assert all(b > a for a, b in zip(previews, previews[1:], strict=False))
    assert previews[2] > 0.5 * previews[-1]


def test_rotation_preview_and_dynamic_pressure_option(config):
    pilot = FourAxisPilotController(config.model_copy(update={"dynamic_pressure_reference_kt": 55}))
    for i, (speed, pitch, scale) in enumerate([(20, 0, 2), (49.5, 1, 1 / 0.9**2), (55, 2, 1)]):
        state = snapshot(i, **{"airframe.on_ground": True, "airspeed.indicated_kt": speed})
        trace = pilot.step(mission("TAKEOFF_ROLL"), state, 0.1).metadata[MODEL]
        assert trace["pitch"]["rotation_preview_deg"] == pytest.approx(pitch)
        assert trace["pitch"]["dynamic_pressure_scale"] == pytest.approx(scale)
        assert trace["energy"]["regime"] == "TAKEOFF_FULL_POWER"


def test_behavior_export_retains_refresh_and_pulse_causes(config, tmp_path):
    cfg = config.model_copy(
        update={
            "energy_config": PulsedEnergyInceptorConfig(
                refractory_s=0.3, trim_threshold_n=0.1, trim_hold_s=0.2
            )
        }
    )
    pilot = FourAxisPilotController(cfg)
    outputs = []
    with behavior.capture(tmp_path, "phase1", "offline") as recorder:
        for i in range(30):
            outputs.append(pilot.step(mission(target_altitude_ft=3000), snapshot(i), 0.1))
    assert recorder is not None
    assert not export_behavior(recorder.directory)["issues"]
    with (recorder.directory / "cognition.csv").open(encoding="utf-8-sig") as stream:
        gazes = list(csv.DictReader(stream))
    with (recorder.directory / "discrete_actions.csv").open(encoding="utf-8-sig") as stream:
        pulses = list(csv.DictReader(stream))
    assert len(gazes) == sum(
        s["refreshed"] for out in outputs for s in out.metadata[MODEL]["perception"].values()
    )
    for row in gazes:
        sample = json.loads(row["data"])
        delivered = outputs[int(row["start_sample_sequence"])].metadata[MODEL]["perception"]
        assert delivered[sample["channel"]]["perceived_error"] == sample["perceived_error"]
    assert {p["name"] for p in pulses} == {"throttle_step", "trim_step"}
    for row in pulses:
        cause = json.loads(row["data"])
        assert outputs[cause["sequence"]].metadata[MODEL]["energy"]["regime"] == cause["regime"]


def test_hash_survives_json_roundtrip_and_changes_with_schedule_calibration(config):
    copy = FourAxisSPMConfig.model_validate_json(config.model_dump_json())
    assert copy.configuration_hash == config.configuration_hash
    assert len(bytes.fromhex(copy.configuration_hash)) == 32
    assert copy.model_copy(update={"perceptual_gate": gate_config(False)}).configuration_hash != (
        config.configuration_hash
    )


def test_fractional_substeps_and_four_axis_restart_after_discontinuity(config):
    ctrl = FourAxisPilotController(config)
    data = [snapshot(i).model_copy(update={"simulator_time_s": i * 0.015}) for i in range(4)]

    def run():
        return [ctrl.step(mission(), s, 0.015) for s in data]

    first = run()
    for axis in ("pitch", "roll", "yaw"):
        assert [x.metadata[MODEL][axis]["core_steps"] for x in first] == [0, 1, 1, 1]
    with pytest.raises(ValueError):
        ctrl.step(mission(), data[-1], 0.015)
    assert run() == first


def test_blind_airspeed_channel_cannot_leak_live_ias_into_throttle(config):
    gate = gate_config(deadband=0, base_scan_interval_s=5)
    cfg = config.model_copy(
        update={
            "perceptual_gate": gate,
            "energy_config": PulsedEnergyInceptorConfig(refractory_s=0.5),
        }
    )
    pilot = FourAxisPilotController(cfg)
    for i in range(30):
        s = snapshot(i, **{"airspeed.indicated_kt": 80 if i == 0 else 50})
        out = pilot.step(mission(target_airspeed_kt=80), s, 0.1)
        assert out.throttle == 0.5


def test_phase1_control_modules_have_no_simulator_or_write_gateway_imports():
    forbidden = {
        "socket",
        "xpc",
        "simulator",
        "ground_control",
        "flight_control",
        "mission_execution",
    }
    for module in ("perceptual_gate", "hess_yaw", "energy_inceptor", "four_axis_spm"):
        path = ROOT / "src/digital_pilot/control" / f"{module}.py"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names]
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module or "")
                assert not any(forbidden.intersection(name.split(".")) for name in names), path


def test_rotation_preview_survives_liftoff_then_releases_without_rearming(config):
    controller = FourAxisPilotController(config)
    lateral_intent = LateralIntent(mode="wings_level")

    def step(index, phase, height, ground):
        output = controller.step(
            mission(phase, target_pitch_deg=7.5),
            snapshot(
                index,
                **{
                    "airframe.on_ground": ground,
                    "altitude.agl_ft": height,
                    "airspeed.indicated_kt": 61.0,
                },
            ),
            0.1,
            lateral_intent=lateral_intent,
        )
        return output.metadata[MODEL]["pitch"]

    rotation = step(0, "ROTATE", 0.35, True)
    liftoff = step(1, "INITIAL_CLIMB", 0.59, False)
    assert rotation["reference_deg"] == pytest.approx(9.5)
    assert liftoff["reference_deg"] == pytest.approx(rotation["reference_deg"])
    assert liftoff["rate_feedforward"] == pytest.approx(0.0)
    assert step(2, "INITIAL_CLIMB", 25.0, False)["rotation_preview_deg"] == pytest.approx(2.0)
    assert step(3, "INITIAL_CLIMB", 62.5, False)["rotation_preview_deg"] == pytest.approx(1.0)
    assert step(4, "INITIAL_CLIMB", 55.0, False)["rotation_preview_deg"] == pytest.approx(1.0)
    assert step(5, "INITIAL_CLIMB", 100.0, False)["rotation_preview_deg"] == pytest.approx(0.0)
    controller.reset()
    assert step(0, "INITIAL_CLIMB", 0.59, False)["rotation_preview_deg"] == pytest.approx(0.0)


def test_ground_crosswind_angle_does_not_replace_airborne_sideslip_limit(config):
    controller = FourAxisPilotController(config)
    ground = {
        "airframe.on_ground": True,
        "airspeed.indicated_kt": 0.0,
        "altitude.agl_ft": 0.3,
        "aero.sideslip_deg": -89.7,
    }
    output = controller.step(mission("TAKEOFF_ROLL"), snapshot(0, **ground), 0.1)
    assert output.yaw > 0
    with pytest.raises(ValueError, match="sideslip"):
        controller.step(
            mission("INITIAL_CLIMB"), snapshot(1, **{**ground, "airframe.on_ground": False}), 0.1
        )
    with pytest.raises(ValueError, match="Yaw sideslip or rate"):
        controller.step(
            mission("TAKEOFF_ROLL"), snapshot(2, **{**ground, "rates.yaw_deg_s": 46.0}), 0.1
        )


def test_verified_right_crosswind_reduces_calm_runway_pedal_bias(config):
    yaw = HessYawControlModel(config.yaw_config)
    state = snapshot(
        0,
        **{
            "airframe.on_ground": True,
            "airspeed.indicated_kt": 0.0,
            "ground.speed_mps": 0.0,
        },
    )
    _, calm = yaw.step(0, state, 0.1, throttle_command=1.0)
    yaw.reset()
    _, crosswind = yaw.step(0, state, 0.1, throttle_command=1.0, crosswind_from_right_kt=4.6)
    assert calm["feedforward"] == pytest.approx(0.38)
    assert crosswind["feedforward"] == pytest.approx(0.38 - 0.085 * 4.6)
