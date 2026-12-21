"""Restore the two companion directories alongside a fresh MagneticNav clone.

Uses the Python standard library. Never overwrites an existing engine or scenario.
"""
from pathlib import Path
import json
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "runtime_sources"
ENGINE = ROOT.parent / "SECON_GGIPP_20261029/simulation-platform/platform/engine"
DELIVERY = ROOT.parent / "软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2"
CONFIG = Path("outputs/frontend/run_20261030_170828/scenario_snapshot.json")


def main():
    for target in (ENGINE, DELIVERY):
        if target.exists():
            raise SystemExit(f"Already present, left unchanged: {target}\n"
                             "Run only from a new checkout in a separate parent directory.")
    for asset in (ROOT / "dist/outcrop/Piz.glb", *sorted((ROOT / "dist/mission/scenery").glob("*.bin"))):
        if not asset.exists() or asset.stat().st_size < 512:
            raise SystemExit(f"Missing model data: {asset.name}. Run git lfs pull.")
    config = json.loads((SOURCES / "scenario" / CONFIG).read_bytes())
    for section, key in (("terrain", "path"), ("geology", "source")):
        relative = Path(config[section][key])
        if relative.parent != Path("导入文件") or not (SOURCES / "scenario" / relative).is_file():
            raise SystemExit(f"Invalid or missing input: {relative}")
        config[section][key] = str(DELIVERY / relative)
    shutil.copytree(SOURCES / "engine", ENGINE)
    shutil.copytree(SOURCES / "scenario", DELIVERY)
    (DELIVERY / CONFIG).write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Engine:", ENGINE)
    print("Scenario:", DELIVERY / CONFIG)
    print("Expected Windows runtime folder:", DELIVERY / "runtime")
    print("AEROMAG_FC_IPP_ROOT:", SOURCES / "sgp-tools")


if __name__ == "__main__":
    main()
