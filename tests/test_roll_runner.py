import json
import subprocess
import sys

import yaml
from test_hess_roll import manifest


def test_configuration_description_needs_no_live_approval_and_makes_no_writes(tmp_path):
    path = tmp_path / "roll.yaml"
    path.write_text(yaml.safe_dump(manifest(composition="direct").model_dump(mode="json")),
                    encoding="utf-8")
    result = subprocess.run([
        sys.executable, "scripts/run_g12_g14_strict.py", "--describe-controller",
        "--run-id", "offline-configuration", "--control-model", "hess",
        "--hess-pitch-gain-ratio-per-n", "0.1", "--hess-pitch-sign", "1",
        "--hess-roll-manifest", str(path),
    ], capture_output=True, text=True, check=True)
    description = json.loads(result.stdout)
    assert len(description["controller_hash"]) == 64
    assert len(description["aircraft_package_hash"]) == 64
    assert description["network_write_packets"] == 0
    assert description["live_write_authorized"] is False
