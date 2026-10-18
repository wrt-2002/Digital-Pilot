from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import fmean
from typing import Any

from digital_pilot.control.hess_config import HessModelManifest
from digital_pilot.control.hess_core import HessPilotCore, HessStepResult

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "configs/control_models/hess/manifest.yaml"


def _tracking_errors(audit_path: Path) -> list[float]:
    errors: list[float] = []
    with audit_path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record, dict) or record.get("event_type") != "control_write":
                continue
            control = record.get("control")
            metadata = control.get("metadata") if isinstance(control, dict) else None
            value = metadata.get("tracking_error_deg") if isinstance(metadata, dict) else None
            if isinstance(value, bool) or not isinstance(value, int | float):
                continue
            numeric = float(value)
            if not math.isfinite(numeric):
                raise ValueError(f"Non-finite tracking error at audit line {line_number}")
            errors.append(numeric)
    if not errors:
        raise ValueError("Audit has no HESS tracking-error samples")
    return errors


def _longest_limit_duration(results: list[HessStepResult], period_s: float) -> float:
    longest_samples = 0
    current_samples = 0
    for result in results:
        if result.pilot_output_limit_hit:
            current_samples += 1
            longest_samples = max(longest_samples, current_samples)
        else:
            current_samples = 0
    return longest_samples * period_s


def replay_candidates(
    audit_path: Path,
    manifest_path: Path,
    *,
    gain_scales: tuple[float, ...],
    control_period_s: float,
    maximum_limit_fraction: float,
    maximum_continuous_limit_s: float,
) -> dict[str, Any]:
    if not gain_scales or any(not math.isfinite(value) or value <= 0.0 for value in gain_scales):
        raise ValueError("Gain scales must be finite and positive")
    if not math.isfinite(control_period_s) or control_period_s <= 0.0:
        raise ValueError("Control period must be finite and positive")
    if not 0.0 <= maximum_limit_fraction <= 1.0:
        raise ValueError("Maximum limit fraction must be within 0..1")
    if maximum_continuous_limit_s <= 0.0:
        raise ValueError("Maximum continuous limit duration must be positive")

    errors = _tracking_errors(audit_path)
    manifest = HessModelManifest.load(manifest_path)
    base = manifest.resolve_parameters(
        profile_id="offline-replay",
        profile_version="1.0.0",
        skill_level="experienced",
    )
    candidates: list[dict[str, float | bool]] = []
    for scale in sorted(set(gain_scales), reverse=True):
        parameters = base.model_copy(
            update={
                "ke": base.ke * scale,
                "kedot": base.kedot * scale,
            }
        )
        core = HessPilotCore(parameters)
        results = [core.step(error, control_period_s) for error in errors]
        raw = [result.unconstrained_pilot_output_n for result in results]
        limited = [result.total_pilot_output_n for result in results]
        limit_fraction = fmean(
            1.0 if result.pilot_output_limit_hit else 0.0 for result in results
        )
        longest_limit_s = _longest_limit_duration(results, control_period_s)
        accepted = (
            limit_fraction <= maximum_limit_fraction
            and longest_limit_s <= maximum_continuous_limit_s
        )
        candidates.append(
            {
                "gain_scale": scale,
                "ke": parameters.ke,
                "kedot": parameters.kedot,
                "raw_force_rms_n": math.sqrt(fmean(value * value for value in raw)),
                "raw_force_max_abs_n": max(abs(value) for value in raw),
                "limited_force_rms_n": math.sqrt(
                    fmean(value * value for value in limited)
                ),
                "force_limit_hit_fraction": limit_fraction,
                "maximum_continuous_force_limit_s": longest_limit_s,
                "accepted": accepted,
            }
        )
    recommended = next(
        (candidate for candidate in candidates if candidate["accepted"]),
        None,
    )
    return {
        "schema_version": "1.0",
        "audit_path": str(audit_path.resolve()),
        "manifest_path": str(manifest_path.resolve()),
        "manifest_version": manifest.version,
        "samples": len(errors),
        "control_period_s": control_period_s,
        "tracking_error_rmse_deg": math.sqrt(fmean(value * value for value in errors)),
        "acceptance_criteria": {
            "maximum_force_limit_hit_fraction": maximum_limit_fraction,
            "maximum_continuous_force_limit_s": maximum_continuous_limit_s,
        },
        "recommended_gain_scale": (
            recommended["gain_scale"] if recommended is not None else None
        ),
        "candidates": candidates,
        "limitations": [
            "Open-loop error replay checks force scaling and saturation only.",
            "It does not prove closed-loop tracking improvement or flight-envelope safety.",
            "The selected candidate still requires shadow and controlled A/B validation.",
        ],
    }


def _gain_scales(value: str) -> tuple[float, ...]:
    try:
        result = tuple(float(item.strip()) for item in value.split(",") if item.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("gain scales must be comma-separated numbers") from exc
    if not result:
        raise argparse.ArgumentTypeError("at least one gain scale is required")
    return result


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(
        description="Replay recorded HESS tracking errors against candidate gain scales"
    )
    value.add_argument("--audit", type=Path, required=True)
    value.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    value.add_argument(
        "--gain-scales",
        type=_gain_scales,
        default=(1.0, 0.75, 0.5, 0.35, 0.25, 0.15),
    )
    value.add_argument("--control-period-s", type=float, default=0.1)
    value.add_argument("--maximum-limit-fraction", type=float, default=0.10)
    value.add_argument("--maximum-continuous-limit-s", type=float, default=1.0)
    value.add_argument("--output", type=Path)
    return value


def main() -> int:
    args = parser().parse_args()
    report = replay_candidates(
        args.audit,
        args.manifest,
        gain_scales=args.gain_scales,
        control_period_s=args.control_period_s,
        maximum_limit_fraction=args.maximum_limit_fraction,
        maximum_continuous_limit_s=args.maximum_continuous_limit_s,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["recommended_gain_scale"] is not None else 2


if __name__ == "__main__":
    raise SystemExit(main())
