from __future__ import annotations

import ast
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from pydantic import ValidationError

from digital_pilot.ast_live import load_controller, load_mission
from digital_pilot.control.energy_inceptor import (
    PulsedEnergyInceptorConfig,
    PulsedThrottleTrimController,
    ThrottleRegime,
)
from digital_pilot.control.four_axis_spm import FourAxisPilotController
from digital_pilot.control.hess_core import HessPilotCore, HessRuntimeModulation
from digital_pilot.control.tactical_scheduler import (
    TacticalControlMode,
    TacticalModeAndAttentionScheduler,
    TacticalSchedulerConfig,
)
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]


def observation(
    i: int = 0, *, agl: float = 650.0, cross: float = 0.0, **signals: float
) -> AircraftStateSnapshot:
    runway = load_mission(ROOT).runway
    lat, lon = runway.from_runway_frame(-2500.0, cross)
    return AircraftStateSnapshot(
        aircraft_id="c172",
        source="fixture",
        sequence=i,
        simulator_time_s=i * 0.1,
        signals={
            "position.latitude_deg": lat,
            "position.longitude_deg": lon,
            "airspeed.indicated_kt": 65.0,
            "airspeed.true_kt": 65.0,
            "airframe.on_ground": False,
            "altitude.agl_ft": agl,
            "altitude.msl_ft": 1700.0,
            "vertical_speed.fpm": -320.0,
            "attitude.pitch_deg": 1.0,
            "attitude.roll_deg": 0.0,
            "navigation.heading_deg": runway.magnetic_heading_deg - 4.0,
            "aero.sideslip_deg": 0.5,
            "rates.roll_deg_s": 0.0,
            "rates.yaw_deg_s": 0.0,
            "engine.throttle_ratio": 0.45,
            **signals,
        },
    )


def approach(phase: MissionPhaseState = MissionPhaseState.APPROACH) -> MissionGuidance:
    return MissionGuidance(
        phase=phase,
        target_heading_deg=load_mission(ROOT).runway.magnetic_heading_deg,
        target_airspeed_kt=65.0,
        target_altitude_ft=1700.0,
        target_pitch_deg=2.0,
        target_roll_deg=3.0,
        target_throttle=0.45,
        source_rule_id="phase2_fixture",
    )


def test_hess_identity_matches_legacy_at_the_binary_float_level() -> None:
    parameters = load_controller(ROOT).pitch_parameters
    legacy, explicit, implicit = (HessPilotCore(parameters) for _ in range(3))
    for i in range(100):
        error = 4.0 * math.sin(i * 0.25) - 0.002 * i
        expected = legacy.step(error, 0.02).model_dump_json()
        assert explicit.step_modulated(error, 0.02, HessRuntimeModulation()).model_dump_json() == (
            expected
        )
        assert implicit.step_modulated(error, 0.02).model_dump_json() == expected


def test_hess_modulation_recomputes_zoh_and_preserves_both_plant_states() -> None:
    parameters = load_controller(ROOT).pitch_parameters
    nominal, core = (HessPilotCore(parameters) for _ in range(2))
    for i in range(65):
        for instance in (nominal, core):
            instance.step(3.0 + math.sin(i * 0.23), 0.02)
    old_state = core.neuromuscular.state.copy()
    old_transition = core.neuromuscular.a
    nominal_result = nominal.step(3.5, 0.02)
    changed = HessRuntimeModulation(
        ke_multiplier=1.4,
        sigma_threshold_multiplier=0.5,
        neuromuscular_freq_multiplier=1.2,
        remnant_multiplier=2.0,
    )
    result = core.step_modulated(3.5, 0.02, changed)
    plant = core.neuromuscular
    assert plant.a is not old_transition
    np.testing.assert_array_equal(
        plant.state, plant.a @ old_state + plant.b[:, 0] * result.neuromuscular_input
    )
    assert result.error_control == pytest.approx(nominal_result.error_control * 1.4)
    assert result.sigma >= nominal_result.sigma
    assert result.pilot_remnant_n == nominal_result.pilot_remnant_n * 2.0
    cached = plant.a
    close_frequency = changed.model_copy(update={"neuromuscular_freq_multiplier": 1.2001})
    core.step_modulated(3.5, 0.02, close_frequency)
    assert plant.a is cached
    old_state = plant.state.copy()
    unmodulated = core.step(3.5, 0.02)
    np.testing.assert_array_equal(plant.a, nominal.neuromuscular.a)
    np.testing.assert_array_equal(
        plant.state, plant.a @ old_state + plant.b[:, 0] * unmodulated.neuromuscular_input
    )


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), 0.0, -1.0])
def test_contracts_reject_invalid_numeric_inputs(value: float) -> None:
    with pytest.raises(ValidationError):
        HessRuntimeModulation(ke_multiplier=value)
    with pytest.raises(ValidationError):
        TacticalSchedulerConfig(tau_u_s=value)


def test_energy_recovery_requires_a_continuous_exit_hold() -> None:
    cfg = TacticalSchedulerConfig.skilled()
    scheduler = TacticalModeAndAttentionScheduler(cfg, load_mission(ROOT).runway)
    guidance = approach()
    target = scheduler.step(
        guidance,
        observation(cross=-120.0, **{"altitude.msl_ft": 1820.0, "airspeed.indicated_kt": 77.0}),
        0.1,
    )
    recovery = TacticalControlMode.ENERGY_RECOVERY_INTERCEPT
    assert target.mode is recovery
    assert target.mode_changed and target.specific_energy_error_ft < -120.0
    assert target.energy_distribution_error_ft > target.specific_energy_error_ft
    assert target.cross_track_error_m == pytest.approx(-120.0)
    assert target.throttle_regime == "STEPPED_ENERGY"
    assert target.resolved_pitch_reference_deg >= guidance.target_pitch_deg

    for i in range(1, 15):
        assert scheduler.step(guidance, observation(i), 0.1).mode is recovery
    disturbed = observation(15, cross=cfg.intercept_offset_exit_m + 1)
    assert scheduler.step(guidance, disturbed, 0.1).mode is recovery
    for i in range(16, 30):
        assert scheduler.step(guidance, observation(i), 0.1).mode is recovery
    exit_directive = scheduler.step(guidance, observation(30), 0.1)
    assert exit_directive.mode is TacticalControlMode.APPROACH_PATH_TRACK
    assert exit_directive.mode_changed


@pytest.mark.parametrize(
    "instability",
    ["cross_track", "vertical_speed.fpm", "attitude.roll_deg", "airspeed.indicated_kt"],
)
def test_low_approach_go_around_confirms_then_latches(instability: str) -> None:
    scheduler = TacticalModeAndAttentionScheduler(
        TacticalSchedulerConfig.skilled(), load_mission(ROOT).runway
    )
    bad = (
        observation(agl=230.0, cross=61.0)
        if instability == "cross_track"
        else observation(
            agl=230.0,
            **{
                instability: {
                    "vertical_speed.fpm": -801.0,
                    "attitude.roll_deg": 21.0,
                    "airspeed.indicated_kt": 54.0,
                }[instability]
            },
        )
    )
    with patch("digital_pilot.behavior.point") as point:
        guidance = approach()
        for _ in range(9):
            assert not scheduler.step(guidance, bad, 0.1).go_around_triggered
        assert not scheduler.step(guidance, observation(agl=230), 0.1).go_around_triggered
        for _ in range(9):
            assert not scheduler.step(guidance, bad, 0.1).go_around_triggered
        entered = scheduler.step(guidance, bad, 0.1)
        assert entered.mode is TacticalControlMode.PROACTIVE_GO_AROUND
        assert entered.go_around_triggered and entered.mode_changed
        assert entered.throttle_regime == "GO_AROUND_FULL_POWER"
        assert entered.resolved_pitch_reference_deg > 0
        assert entered.recommended_flap_ratio == pytest.approx(0.333)
        final = scheduler.step(approach(MissionPhaseState.CLIMB), observation(), 0.1)
        assert final.mode is entered.mode and not final.mode_changed
        assert not final.go_around_triggered
        assert (
            sum(
                call.args[:2] == ("tactical", "go_around_triggered")
                for call in point.call_args_list
            )
            == 1
        )
        assert any(call.args[:2] == ("tactical", "mode_changed") for call in point.call_args_list)
    scheduler.reset()
    assert (
        scheduler.step(approach(), observation(), 0.1).mode
        is TacticalControlMode.APPROACH_PATH_TRACK
    )


def test_novice_scan_narrows_under_the_same_urgency() -> None:
    runway = load_mission(ROOT).runway
    skilled_cfg, novice_cfg = TacticalSchedulerConfig.skilled(), TacticalSchedulerConfig.novice()
    skilled = TacticalModeAndAttentionScheduler(skilled_cfg, runway)
    novice = TacticalModeAndAttentionScheduler(novice_cfg, runway)
    guidance = approach()
    sample = observation(cross=170.0, **{"attitude.roll_deg": 28.0, "aero.sideslip_deg": 9.0})
    uncertainties = {"pitch": 0.05, "roll": 2.5, "yaw": 0.15, "airspeed": 0.05}
    for _ in range(25):
        a = skilled.step(guidance, sample, 0.1, channel_uncertainties=uncertainties)
        b = novice.step(guidance, sample, 0.1, channel_uncertainties=uncertainties)
    assert 0.7 < a.urgency == b.urgency <= 1.0
    assert b.modulation.ke_multiplier > a.modulation.ke_multiplier
    assert b.scan_intervals_s["pitch"] > a.scan_intervals_s["pitch"] * 1.25
    assert b.scan_intervals_s["airspeed"] > a.scan_intervals_s["airspeed"] * 1.25
    assert (
        b.scan_intervals_s["airspeed"] / b.scan_intervals_s["roll"]
        > 1.25 * a.scan_intervals_s["airspeed"] / a.scan_intervals_s["roll"]
    )
    for directive, cfg in ((a, skilled_cfg), (b, novice_cfg)):
        assert all(
            cfg.min_scan_s <= interval <= cfg.max_scan_s
            for interval in directive.scan_intervals_s.values()
        )


def test_alternating_unstable_metrics_do_not_accumulate_confirmation() -> None:
    scheduler = TacticalModeAndAttentionScheduler(
        TacticalSchedulerConfig.skilled(), load_mission(ROOT).runway
    )
    guidance = approach()
    bad_cross = observation(agl=200.0, cross=65.0)
    bad_sink = observation(agl=200.0, **{"vertical_speed.fpm": -810.0})
    for _ in range(12):
        for sample in (bad_cross, bad_sink):
            directive = scheduler.step(guidance, sample, 0.1)
            assert directive.mode is TacticalControlMode.APPROACH_PATH_TRACK


@pytest.mark.parametrize(
    ("phase", "ground", "ias", "expected"),
    [
        (MissionPhaseState.TAKEOFF_ROLL, True, 35.0, TacticalControlMode.GROUND_ROLL_ALIGNMENT),
        (MissionPhaseState.TAKEOFF_ROLL, True, 55.0, TacticalControlMode.ROTATION_TRANSITION),
        (MissionPhaseState.INITIAL_CLIMB, False, 70.0, TacticalControlMode.CLIMB_SPEED_PRIORITY),
        (MissionPhaseState.CRUISE, False, 85.0, TacticalControlMode.CRUISE_PATH_BALANCE),
    ],
)
def test_scheduler_nominal_modes(
    phase: MissionPhaseState, ground: bool, ias: float, expected: TacticalControlMode
) -> None:
    scheduler = TacticalModeAndAttentionScheduler(TacticalSchedulerConfig.skilled())
    snapshot = observation(**{"airspeed.indicated_kt": ias, "airframe.on_ground": ground})
    directive = scheduler.step(approach(phase), snapshot, 0.1, crosswind_from_right_kt=9.0)
    assert directive.mode is expected
    if expected is TacticalControlMode.GROUND_ROLL_ALIGNMENT:
        assert directive.resolved_bank_reference_deg == 5.0
        assert directive.crosswind_from_right_kt == 9.0


def test_closed_loop_applies_tactical_scan_and_modulation_to_all_axes() -> None:
    controller = FourAxisPilotController(load_controller(ROOT))
    scheduler = TacticalModeAndAttentionScheduler(
        TacticalSchedulerConfig.skilled(), load_mission(ROOT).runway
    )
    guidance = approach()
    commands = []
    for index in range(30):
        sample = observation(
            index, cross=-120.0, **{"airspeed.indicated_kt": 77.0, "altitude.msl_ft": 1820.0}
        )
        directive = scheduler.step(guidance, sample, 0.1)
        commands.append(controller.step(guidance, sample, 0.1, schedule=directive))
    output = commands[-1]
    trace = output.metadata["dm_4axis_spm"]
    assert trace["tactical_mode"] == directive.mode.value
    assert trace["urgency"] == directive.urgency
    assert trace["modulation"] == directive.modulation.model_dump()
    assert trace["scan_intervals_s"] == directive.scan_intervals_s
    assert trace["energy"]["regime"] == "STEPPED_ENERGY"
    assert commands[0].metadata["dm_4axis_spm"]["energy"]["throttle_step_delta"] < 0
    assert any(
        row.metadata["dm_4axis_spm"]["energy"]["throttle_step_delta"] < 0 for row in commands
    )
    assert all(
        math.isfinite(getattr(output, axis)) and getattr(output, axis) != 0
        for axis in ("pitch", "roll", "yaw", "throttle")
    )


def test_external_flare_reference_is_the_total_pitch_even_in_a_bank() -> None:
    controller = FourAxisPilotController(load_controller(ROOT))
    scheduler = TacticalModeAndAttentionScheduler(
        TacticalSchedulerConfig.skilled(), load_mission(ROOT).runway
    )
    guidance = approach()
    sample = observation(agl=4.0, **{"vertical_speed.fpm": -510.0, "attitude.roll_deg": 7.0})
    directive = scheduler.step(guidance, sample, 0.1)
    output = controller.step(guidance, sample, 0.1, schedule=directive)
    trace = output.metadata["dm_4axis_spm"]
    assert directive.mode is TacticalControlMode.FLARE_DECRAB_PREVIEW
    assert trace["pitch"]["flare_preview_deg"] == 0
    assert trace["pitch"]["reference_deg"] == directive.resolved_pitch_reference_deg
    assert trace["pitch"]["reference_deg"] == 9.5
    assert trace["yaw"]["decrab_active"]
    assert trace["energy"]["regime"] == "FLARE_IDLE"


def test_flare_preview_does_not_push_nose_down_as_the_reference_eases() -> None:
    controller = FourAxisPilotController(load_controller(ROOT))
    scheduler = TacticalModeAndAttentionScheduler(TacticalSchedulerConfig.skilled())
    guidance = approach()
    traces = []
    for index, (height, vsi) in enumerate(((29.0, -335.0), (27.5, -335.0), (23.0, -140.0))):
        sample = observation(index, agl=height, **{"vertical_speed.fpm": vsi})
        directive = scheduler.step(guidance, sample, 0.1)
        output = controller.step(guidance, sample, 0.1, schedule=directive)
        traces.append(output.metadata["dm_4axis_spm"]["pitch"])
    assert traces[1]["reference_deg"] > traces[0]["reference_deg"]
    assert traces[1]["rate_feedforward"] > 0.0
    assert traces[2]["reference_deg"] < traces[1]["reference_deg"]
    assert traces[2]["rate_feedforward"] == 0.0
    assert traces[2]["flare_preview_deg"] == 0.0


@pytest.mark.parametrize(
    ("regime", "approach_active"),
    [("APPROACH", False), ("ENERGY_RECOVERY", False), ("STEPPED_ENERGY", True)],
)
def test_approach_underspeed_stops_a_pending_reduction_despite_perception_lag(
    regime: ThrottleRegime, approach_active: bool
) -> None:
    model = PulsedThrottleTrimController(PulsedEnergyInceptorConfig(refractory_s=0.1))
    common = dict(
        target_airspeed_kt=65.0,
        target_altitude_ft=1500.0,
        pitch_force_n=0.0,
        regime=regime,
        approach_active=approach_active,
    )
    fast = observation(**{"airspeed.indicated_kt": 73.0})
    slow = observation(**{"airspeed.indicated_kt": 57.9})
    first = model.step(fast, 0.1, **common)
    next_result = model.step(slow, 0.1, perceived_airspeed_error_kt=-4.0, **common)
    assert first.throttle_step_delta < 0
    assert next_result.throttle_step_delta == 0
    assert next_result.throttle == first.throttle


def test_approach_power_floor_does_not_change_procedural_idle() -> None:
    cfg = PulsedEnergyInceptorConfig(refractory_s=0.1, approach_minimum_throttle=0.25)
    model = PulsedThrottleTrimController(cfg)
    common = dict(target_airspeed_kt=65.0, target_altitude_ft=1500.0, pitch_force_n=0.0)
    fast = observation(**{"airspeed.indicated_kt": 73.0})
    rows = [model.step(fast, 0.1, regime="APPROACH", **common) for _ in range(15)]
    assert min(row.throttle for row in rows) == pytest.approx(0.25)
    rows = [model.step(fast, 0.1, regime="FLARE_IDLE", **common) for _ in range(6)]
    assert rows[-1].throttle == 0.0


def test_flare_enters_at_28_ft_and_clamps_to_the_new_pitch_range() -> None:
    scheduler = TacticalModeAndAttentionScheduler(TacticalSchedulerConfig.skilled())
    before = scheduler.step(approach(), observation(agl=28.1), 0.1)
    assert before.mode is TacticalControlMode.APPROACH_PATH_TRACK
    at_gate = scheduler.step(
        approach(), observation(agl=28.0, **{"vertical_speed.fpm": 100.0}), 0.1
    )
    assert at_gate.mode is TacticalControlMode.FLARE_DECRAB_PREVIEW
    assert at_gate.resolved_pitch_reference_deg == 2.5


def test_flare_deceleration_preserves_the_eight_knot_instability_gate() -> None:
    scheduler = TacticalModeAndAttentionScheduler(
        TacticalSchedulerConfig(max_approach_speed_error_kt=8.0)
    )
    planned_decay = observation(
        agl=11.0, **{"airspeed.indicated_kt": 55.4, "vertical_speed.fpm": -350.0}
    )
    for _ in range(12):
        directive = scheduler.step(approach(), planned_decay, 0.1)
        assert directive.mode is TacticalControlMode.FLARE_DECRAB_PREVIEW
        assert directive.resolved_target_airspeed_kt == pytest.approx(58.9285714286)
    actual_underspeed = observation(
        agl=11.0, **{"airspeed.indicated_kt": 50.0, "vertical_speed.fpm": -350.0}
    )
    for _ in range(9):
        assert not scheduler.step(approach(), actual_underspeed, 0.1).go_around_triggered
    directive = scheduler.step(approach(), actual_underspeed, 0.1)
    assert directive.go_around_triggered and directive.reason == "airspeed"


def test_control_import_boundary() -> None:
    for path in (ROOT / "src/digital_pilot/control").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            modules = [item.name for item in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                modules.append(node.module or "")
                modules.extend(f"{node.module}.{item.name}" for item in node.names)
            assert not any(
                name.split(".")[0] == "socket"
                or name.startswith(("digital_pilot.simulator", "digital_pilot.flight_control"))
                for name in modules
            ), path


@pytest.mark.parametrize("airspeed,agl", [(48.0, 9.0), (49.27, 9.24), (50.0, 12.0)])
def test_established_flare_can_slow_before_contact(airspeed, agl):
    from digital_pilot.ast_presim import build_benchmark_controller

    scheduler = build_benchmark_controller(ROOT, "M3_DM_4Axis_Skilled").scheduler
    guidance = approach()
    scheduler.step(guidance, observation(agl=25.0), 0.1)
    state = observation(
        agl=agl, **{"airspeed.indicated_kt": airspeed, "vertical_speed.fpm": -200.0}
    )
    for _ in range(30):
        assert scheduler.step(guidance, state, 0.1).mode is TacticalControlMode.FLARE_DECRAB_PREVIEW


@pytest.mark.parametrize(
    "agl,ias,vsi,reason",
    [
        (22, 49, -200, "airspeed"),
        (100, 49, -200, "airspeed"),
        (10, 43, -200, "airspeed"),
        (10, 74, -200, "airspeed"),
        (10, 49, -650, "sink_rate"),
        (10, 49, 100, "airspeed"),
    ],
)
def test_flare_instability_protections(agl, ias, vsi, reason):
    from digital_pilot.ast_presim import build_benchmark_controller

    scheduler = build_benchmark_controller(ROOT, "M3_DM_4Axis_Skilled").scheduler
    guidance = approach()
    scheduler.step(guidance, observation(agl=25.0), 0.1)
    state = observation(agl=agl, **{"airspeed.indicated_kt": ias, "vertical_speed.fpm": vsi})
    for _ in range(30):
        directive = scheduler.step(guidance, state, 0.1)
    assert directive.mode is TacticalControlMode.PROACTIVE_GO_AROUND
    assert reason in directive.reason


@pytest.mark.parametrize("case", ["2A", "2B_LANDING"])
def test_pid_approach_commands_fit_approved_envelope(case):
    from digital_pilot.ast_approach import SCENARIOS
    from digital_pilot.ast_live import approved_envelope
    from digital_pilot.ast_presim import AXES, build_benchmark_controller

    scenario = SCENARIOS[case]
    controller = build_benchmark_controller(ROOT, "M0_PID")
    bands = approved_envelope(load_controller(ROOT)).output_bands
    previous = dict.fromkeys(AXES, 0.0)
    previous["throttle"] = scenario.initial_throttle
    for i in range(60):
        dt = (0.02, 0.09, 0.11)[i % 3]
        sign = 1 if i < 30 else -1
        phase = MissionPhaseState.APPROACH if i < 40 else MissionPhaseState.FLARE
        guidance = approach(phase).model_copy(
            update={
                "target_roll_deg": sign * 16,
                "target_pitch_deg": sign * 8,
                "target_throttle": scenario.initial_throttle if i < 40 else 0.0,
            }
        )
        state = observation(
            i,
            cross=scenario.initial_cross_m,
            **{
                "engine.throttle_ratio": previous["throttle"],
                "airspeed.indicated_kt": scenario.initial_ias_kt,
                "navigation.heading_deg": 205.0,
            },
        )
        schedule = controller.schedule(guidance, state, dt, 0)
        output = controller.step(guidance, state, dt, schedule=schedule)
        for axis, band in bands.items():
            actual = getattr(output, axis)
            assert band.minimum <= actual <= band.maximum
            assert abs(actual - previous[axis]) <= band.max_rate_per_s * dt
            previous[axis] = actual


def test_table_vi_variants_change_one_mechanism():
    from digital_pilot.ast_presim import build_benchmark_controller
    from digital_pilot.control.perceptual_gate import CHANNELS, AsynchronousPerceptualGate

    skilled, fixed, hold = [
        build_benchmark_controller(ROOT, model)
        for model in ("M3_DM_4Axis_Skilled", "M3_Fixed_DeltaT", "M3_Hold_Only")
    ]
    assert skilled.pilot.config == fixed.pilot.config
    assert skilled.scheduler.config == hold.scheduler.config
    assert fixed.scheduler.config.model_copy(update={"dynamic_scan_intervals": True}) == (
        skilled.scheduler.config
    )
    assert (
        hold.pilot.config.model_copy(
            update={
                "perceptual_gate": skilled.pilot.config.perceptual_gate,
            }
        )
        == skilled.pilot.config
    )
    for channel in CHANNELS:
        orig = skilled.pilot.config.perceptual_gate.channels[channel]
        assert hold.pilot.config.perceptual_gate.channels[channel] == orig.model_copy(
            update={"extrapolation_weight": 0.0}
        )
    guidance, state = approach(), observation(cross=120)
    nominal, fixed_scan, hold_scan = [
        c.schedule(guidance, state, 0.1, 0) for c in (skilled, fixed, hold)
    ]
    assert nominal == hold_scan
    assert fixed_scan.mode == nominal.mode is TacticalControlMode.ENERGY_RECOVERY_INTERCEPT
    assert fixed_scan.modulation == nominal.modulation != HessRuntimeModulation()
    assert set(fixed_scan.scan_intervals_s.values()) == {fixed.scheduler.config.base_scan_s}
    assert fixed_scan.scan_intervals_s != nominal.scan_intervals_s
    for c in (skilled, fixed, hold):
        gate = AsynchronousPerceptualGate(c.pilot.config.perceptual_gate)
        first = gate.step(dict.fromkeys(CHANNELS, 3), dict.fromkeys(CHANNELS, 0), 0.01)
        blind = gate.step(dict.fromkeys(CHANNELS, 6), dict.fromkeys(CHANNELS, 1), 0.01)
        assert not blind["pitch"].refreshed
        assert (blind["pitch"].perceived_error == first["pitch"].perceived_error) == (c is hold)
