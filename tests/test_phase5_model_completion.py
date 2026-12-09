from __future__ import annotations

import ast
import json
import runpy
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from digital_pilot.ast_presim import (
    ABLATION_MODELS,
    AXES,
    SEEDS,
    load_benchmark_scenarios,
    run_trial,
)
from digital_pilot.control.energy_inceptor import PulsedEnergyInceptorConfig
from digital_pilot.control.stability_analysis import load_stability_cases

ROOT = Path(__file__).resolve().parents[1]


def test_fine_quantum_guards_and_legacy_path():
    from digital_pilot.control.energy_inceptor import PulsedThrottleTrimController

    def moves(config, regime, error):
        controller = PulsedThrottleTrimController(config)
        controller._throttle = controller._held = 0.5
        return [
            controller._move_target(
                regime, 20, error, dt, False, approach_active=False, measured_speed_error_kt=error
            )
            for dt in (2.0, 0.1, 1.9)
        ]

    default = PulsedEnergyInceptorConfig()
    fine = PulsedEnergyInceptorConfig(approach_fine_step_size=0.01)
    from digital_pilot.ast_live import load_controller

    assert load_controller(ROOT).configuration_hash == (
        "bcc8ea8bd63768634c3f84103004ef7740088fa6dde8a40b9ecc2c25eca4542a"
    )
    assert default.approach_fine_step_size is None
    assert moves(default, "APPROACH", 2) == moves(fine, "CRUISE", 2)
    assert moves(default, "APPROACH", 8) == moves(fine, "APPROACH", 8)
    assert moves(fine, "APPROACH", 2) == pytest.approx([0.01, 0, 0.01])
    for invalid in (True, float("nan"), float("inf"), 0, 0.26):
        with pytest.raises(ValidationError):
            PulsedEnergyInceptorConfig(approach_fine_step_size=invalid)


def test_yaw_and_scan_alpha_boundaries():
    from digital_pilot.control.stability_analysis import alpha_scan_grid_sweep

    cases = load_stability_cases(ROOT)
    yaw = cases["yaw"][0].plant.response(np.array([0.0, 1.0, 50.0]))
    assert np.isfinite(yaw).all() and yaw[0].real > abs(yaw[-1]) > 0
    grid = alpha_scan_grid_sweep(*cases["pitch"])
    assert len(grid.points) == 13 * 10
    for alpha in (0.6, 1.05):
        margins = [p.skilled.phase_margin_deg for p in grid.points if p.alpha_m == alpha]
        assert margins[0] > margins[len(margins) // 2] > margins[-1]
    assert grid.boundaries
    assert all(
        0.1 <= p.scan_interval_s <= 0.70 and 0.6 <= p.alpha_m <= 1.05 for p in grid.boundaries
    )


def test_trial_texture_and_2a_accuracy():
    trial = run_trial(ROOT, load_benchmark_scenarios(ROOT)[2], "M3_DM_4Axis_Skilled", seed=10)
    m = trial.metrics
    assert m.outcome == "approach_reacquired"
    assert abs(m.final_airspeed_error_kt) < 2.5
    assert 0 < m.throttle_discrete_step_count < 30
    for axis in AXES:
        assert 0 <= m.psd_high_freq_ratio[axis] <= 1
        assert m.dwell_median_s[axis] >= 0 and m.control_zero_crossing_rate_hz[axis] >= 0
    assert -1 <= m.ari_cross_correlation <= 1 and np.isfinite(m.ari_lag_s)
    assert m.max_abs_sideslip_deg >= m.sideslip_rms_deg >= 0
    assert m.trim_step_count == sum(bool(s.trim_step) for s in trial.samples)
    assert m.mean_abs_pitch_force_n >= 0


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("dt_s", (0.02, 0.10), ids=("50Hz", "10Hz"))
@pytest.mark.parametrize("staggered", (False, True), ids=("nominal", "staggered"))
def test_recoverable_2b_flare_touchdown_margin(dt_s, seed, staggered, monkeypatch):
    from digital_pilot import ast_presim

    nominal_config = ast_presim._pilot_config

    def staggered_config(*args):
        config = nominal_config(*args)
        gate = config.perceptual_gate
        channels = {
            name: channel.model_copy(update={"initial_phase_offset_s": offset})
            for (name, channel), offset in zip(
                gate.channels.items(), (0.00, 0.06, 0.12, 0.18), strict=True
            )
        }
        return config.model_copy(
            update={"perceptual_gate": gate.model_copy(update={"channels": channels})}
        )

    if staggered:
        monkeypatch.setattr(ast_presim, "_pilot_config", staggered_config)
    scenario = next(s for s in load_benchmark_scenarios(ROOT) if s.condition == "2B/recoverable")
    trial = run_trial(ROOT, scenario, "M3_DM_4Axis_Skilled", seed=seed, dt_s=dt_s)
    assert "FLARE_DECRAB_PREVIEW" in trial.metrics.tactical_modes
    assert trial.metrics.outcome == "landed"
    assert trial.terminal_state.on_ground
    assert trial.metrics.touchdown_sink_fpm is not None
    # Keep 50 ft/min of regression headroom below the operational acceptance threshold.
    assert 0 < trial.metrics.touchdown_sink_fpm < 350


def test_wind_cli_small_grid(tmp_path):
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/run_ast_wind_envelope.py"),
            "--seeds",
            "1",
            "--crosswind",
            "16",
            "--gust",
            "0",
            "--models",
            "M0_PID",
            "--output-dir",
            str(tmp_path),
        ],
        check=True,
    )
    rows = json.loads((tmp_path / "wind_envelope_summary.json").read_text())["cells"]
    assert len(rows) == 2
    assert all(r["crosswind_kt"] == 16 and 0 <= r["success_rate"] <= 1 for r in rows)
    assert (tmp_path / "wind_envelope_table.md").exists()


def test_live_cli_and_factory():
    module = runpy.run_path(str(ROOT / "scripts/run_ast_xplane_live.py"))
    parser = module["build_parser"]()
    assert parser.parse_args(["--execute-1a"]).model == "M3_DM_4Axis_Skilled"
    from digital_pilot.ast_presim import build_benchmark_controller

    fingerprints = set()
    for model in ABLATION_MODELS:
        assert parser.parse_args(["--execute-1a", "--model", model]).model == model
        controller = build_benchmark_controller(ROOT, model)
        fingerprints.add(controller.configuration_hash)
        assert (controller.pilot is None) == (model == "M0_PID")
        assert (controller.scheduler is not None) == model.startswith(("M3", "M4"))
    assert len(fingerprints) == len(ABLATION_MODELS) == 7


def test_optional_figure_dependency(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "matplotlib", None)
    path = ROOT / "scripts/export_ast_paper_figures.py"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(path),
            "--output-dir",
            str(tmp_path),
            "--wind-dir",
            ".",
            "--ablation-dir",
            ".",
            "--stability-dir",
            ".",
        ],
    )
    runpy.run_path(str(path), run_name="__main__")
    assert json.loads(capsys.readouterr().out)["plots_generated"] is False


def test_phase5_offline_import_boundary():
    src = ROOT / "src/digital_pilot"
    modules = [
        *src.joinpath("control").rglob("*.py"),
        src / "ast_presim.py",
        src / "hitl_protocol.py",
        src / "ast_wind_envelope.py",
        src / "ast_flight_metrics.py",
        ROOT / "scripts/export_ast_paper_figures.py",
    ]
    for module in modules:
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                names = [n.name for n in node.names]
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module or "")
                assert not any(
                    k in name.lower()
                    for k in ("socket", "xpc", "flight_control", "ast_live", "ast_approach")
                    for name in names
                ), module


def test_desktop_replay_matches_uniform_surrogate_metrics(tmp_path):
    from digital_pilot.ast_flight_metrics import read_flight_metrics
    from digital_pilot.ast_presim import ControlSample, control_texture_metrics

    rows, samples = [], []
    for i in range(100):
        roll = float(np.sin(2 * np.pi * i / 5))
        yaw = float(np.sin(2 * np.pi * (i - 1) / 5)) if i else 0.0
        command = [0.0, roll, yaw, 0.5]
        trim = 0.02 if i in (5, 9) else 0
        samples.append(
            ControlSample(
                time_s=i / 10,
                pitch=0.0,
                roll=roll,
                yaw=yaw,
                throttle=0.5,
                sideslip_deg=0.3,
                on_ground=False,
                trim_step=trim,
                filtered_pitch_force_n=2.0,
            )
        )
        signals = {
            "simulator.time_s": 200 + i / 10,
            "aero.sideslip_deg": 0.3,
            "airframe.on_ground": False,
        }
        base = {"phase": "APPROACH", "command": command, "snapshot_sequence": i}
        rows.extend(
            [
                {"event": "observation", "snapshot": {"sequence": i, "signals": signals}},
                {
                    **base,
                    "event": "write_intent",
                    "trace": {
                        "dm_4axis_spm": {
                            "energy": {
                                "recommended_trim_delta_ratio": trim,
                                "filtered_pitch_force_n": 2.0,
                            }
                        }
                    },
                },
                {**base, "event": "write_sent", "model_id": "M3_DM_4Axis_Skilled"},
            ]
        )
    path = tmp_path / "flight.jsonl"
    # A rejected, unsent intent at the tail contributes no control samples.
    path.write_text("\n".join(json.dumps(row) for row in [*rows, rows[-2]]), encoding="utf-8")
    report = read_flight_metrics(path)
    assert report.metrics == control_texture_metrics(samples, 0.1)
    assert report.metrics.psd_high_freq_ratio["roll"] == pytest.approx(1)
    assert report.metrics.psd_high_freq_ratio["pitch"] == 0
    assert report.metrics.ari_lag_s == pytest.approx(0.1)
    assert report.metrics.trim_step_count == 2 and report.sample_count == 100
    assert report.metrics.mean_abs_pitch_force_n == 2.0
    constant = [samples[0].model_copy(update={"yaw": 0.4, "throttle": 0.4})] * 997
    fixed = control_texture_metrics(constant, 0.1)
    assert fixed.psd_high_freq_ratio["throttle"] == 0.0
    assert fixed.ari_cross_correlation == fixed.ari_lag_s == 0.0


def test_paper_psd_frequency_and_units():
    welch = runpy.run_path(str(ROOT / "scripts/export_ast_paper_figures.py"))["welch_density"]
    t = np.arange(1024) / 16
    hz, density = welch(np.sin(2 * np.pi * 3 * t), 1 / 16)
    assert hz[np.argmax(density)] == pytest.approx(3)
    assert density.sum() * (hz[1] - hz[0]) == pytest.approx(0.5, rel=1e-4)


def test_table_vi_measured_approach_metrics_and_terminal_gate(tmp_path):
    import hashlib

    from digital_pilot.ast_flight_metrics import read_flight_metrics
    from digital_pilot.ast_presim import CYKF_26

    path = tmp_path / "flight.jsonl"
    rows = [
        {"event": "started", "operation": "2B_LANDING", "run_id": "a"},
        {"event": "write_sent", "phase": "APPROACH_ARMING"},
    ]
    for i, (cross, speed, q) in enumerate([(3, 62, -2), (0, 65, 0), (-4, 69, 3)]):
        lat, lon = CYKF_26.from_runway_frame(i * 10, cross)
        rows.append(
            {
                "event": "observation",
                "snapshot": {
                    "sequence": i,
                    "signals": {
                        "rates.pitch_deg_s": q,
                        "position.latitude_deg": lat,
                        "position.longitude_deg": lon,
                        "airspeed.indicated_kt": speed,
                        "simulator.time_s": i / 10,
                        "airframe.on_ground": i == 2,
                        "aero.sideslip_deg": 0,
                        "vertical_speed.fpm": -200,
                    },
                },
            }
        )
        if i < 2:
            cmd = dict(phase="APPROACH", snapshot_sequence=i, command=[0.1 * i, 0, 0, 0.4])
            rows.extend([dict(event="write_intent", **cmd), dict(event="write_sent", **cmd)])
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
    report = {
        "status": "PASS",
        "run_id": "a",
        "measurements": {"touchdown_sink_fpm": 200},
        "audit_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf8")
    metrics = read_flight_metrics(path)
    assert metrics.observation_count == 3 and metrics.sample_count == 2
    assert metrics.pitch_rate_rms_deg_s == pytest.approx((13 / 3) ** 0.5)
    assert metrics.cross_track_rmse_m == pytest.approx((25 / 3) ** 0.5)
    assert metrics.ias_rmse_kt == pytest.approx((25 / 3) ** 0.5)
    assert metrics.pitch_high_freq_ratio == 1
    assert metrics.high_freq_ratio_by_axis == dict(pitch=1, roll=0, yaw=0, throttle=0)
    assert metrics.touchdown_sink_fpm == 200 and metrics.terminal_gate == "PASS"
    report.update(status="FAIL", error="outside landing corridor", measurements={})
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf8")
    failed = read_flight_metrics(path)
    assert failed.terminal_gate == "FAIL" and failed.terminal_reason == report["error"]
    assert failed.touchdown_sink_fpm == 200
    report["audit_sha256"] = "0" * 64
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf8")
    with pytest.raises(ValueError, match="does not match"):
        read_flight_metrics(path)
