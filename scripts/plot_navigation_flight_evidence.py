"""Plot archived navigation evidence; requires matplotlib, never contacts the simulator."""

import argparse
import math
from pathlib import Path

import matplotlib.pyplot as plt
from plot_roll_flight_evidence import samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evidence, rows = samples(args.evidence)
    t = [r["test_time_s"] for r in rows]
    kind = rows[0]["navigation"]["kind"]
    fig, axes = plt.subplots(3, 1, figsize=(12, 9), layout="constrained", sharex=True)
    if kind == "heading_hold":
        origin = rows[0]["navigation"]["heading_origin_deg"]
        target = [
            ((r["navigation"]["target_heading_magnetic_deg"] - origin + 180) % 360 - 180)
            for r in rows
        ]
        actual = [
            ((r["snapshot"]["signals"]["navigation.heading_deg"] - origin + 180) % 360 - 180)
            for r in rows
        ]
        axes[0].step(t, target, where="post", label="Target", color="#334155", linestyle="--")
        axes[0].plot(t, actual, label="Actual", color="#0369a1")
        axes[0].set_ylabel("Magnetic heading offset (deg)")
        axes[0].legend()
    else:
        axes[0].plot(t, [r["navigation"]["cross_track_m"] for r in rows], color="#0369a1")
        for value in (-10, 10):
            axes[0].axhline(value, color="#64748b", linestyle="--", linewidth=0.8)
        axes[0].set_ylabel("Cross-track error (m)")
    axes[1].plot(
        t,
        [r["output"]["metadata"]["hess_roll"]["reference_deg"] for r in rows],
        label="Reference",
        color="#d97706",
    )
    axes[1].plot(
        t,
        [r["snapshot"]["signals"]["attitude.roll_deg"] for r in rows],
        label="Actual",
        color="#0369a1",
    )
    axes[1].set_ylabel("Bank (deg)")
    axes[1].legend()
    axes[2].plot(
        t,
        [r["snapshot"]["signals"]["altitude.msl_ft"] - 4000 for r in rows],
        label="Altitude error",
        color="#0369a1",
    )
    axes[2].set_ylabel("Altitude error (ft)")
    axes[2].set_xlabel("Time after navigation activation (simulator seconds)")
    for ax in axes:
        ax.grid(alpha=0.2)
        for previous, current in zip(rows, rows[1:], strict=False):
            if current["navigation"]["segment_index"] != previous["navigation"]["segment_index"]:
                ax.axvline(current["test_time_s"], color="#94a3b8", linewidth=0.7)
    fig.suptitle(
        "X-Plane 11 / C172SP: "
        + evidence["report"]["run_id"]
        + "\nUnchanged Hess pitch and roll inner-loop parameters"
    )
    fig.savefig(args.output, dpi=160)
    plt.close(fig)
    if kind == "path_follow":
        points = rows[0]["navigation"]["route_points"]
        origin = points[0]

        def position(lat, lon):
            return (
                math.radians(lon - origin["longitude_deg"])
                * 6371000
                * math.cos(math.radians(origin["latitude_deg"])),
                math.radians(lat - origin["latitude_deg"]) * 6371000,
            )

        route = [position(p["latitude_deg"], p["longitude_deg"]) for p in points]
        actual = [
            position(
                r["snapshot"]["signals"]["position.latitude_deg"],
                r["snapshot"]["signals"]["position.longitude_deg"],
            )
            for r in rows
        ]
        fig, ax = plt.subplots(figsize=(5, 9), layout="constrained")
        ax.plot(*zip(*route, strict=True), "o--", label="Fixed route", color="#334155")
        ax.plot(*zip(*actual, strict=True), label="Actual ground track", color="#0369a1")
        for i, point in enumerate(route):
            ax.annotate(f"  WP{i}", point)
        ax.set(
            xlabel="East (m)",
            ylabel="North (m)",
            aspect="equal",
            title=evidence["report"]["run_id"] + "\nTrue-north route",
        )
        ax.grid(alpha=0.2)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.10))
        fig.savefig(args.output.with_name(args.output.stem + "-route.png"), dpi=160)
        plt.close(fig)


if __name__ == "__main__":
    main()
