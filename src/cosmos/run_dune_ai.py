"""Standalone job runner for CoSMoS DuneAI jobs.

Copied to the job folder as run_job_2.py and called by run_job.bat / run_job.sh as
`python run_job_2.py <action>`. `simulate` runs nesting step 2 into the job folder
and then runs the model in the active CoSMoS environment.
"""

import os
import subprocess
import sys

from cht_dune_ai import DuneAI
from cht_nesting import nest2
from cht_utils.fileio.yaml import yaml2dict

ENSEMBLE_ACTIONS = ("prepare_ensemble", "merge_ensemble", "clean_up")


def prepare_single(config: dict) -> None:
    """Nesting step 2: write the wave, water level and tide boundary conditions."""
    # We're already in the job folder
    dune = DuneAI("dune_ai.inp")
    dune.name = config["model"]
    dune.type = "dune_ai"
    dune.path = "."

    if "flow_nested" in config:
        print("Nesting flow ...")
        # Correct boundary water levels. Assuming that output from overall
        # model is in MSL !!!
        zcor = (
            config["flow_nested"]["boundary_water_level_correction"]
            - config["vertical_reference_level_difference_with_msl"]
        )
        nest2(
            config["flow_nested"]["overall_type"],
            dune,
            output_path=config["flow_nested"]["overall_path"],
            boundary_water_level_correction=zcor,
            option="flow",
            bc_path=".",
        )

    if "tide_nested" in config:
        # DuneAI: the tide-only twin of the flow parent. nest2 writes the flow boundary
        # conditions to input.bzsfile, so point it at the tide file for this call.
        print("Nesting tide ...")
        zcor = (
            config["tide_nested"]["boundary_water_level_correction"]
            - config["vertical_reference_level_difference_with_msl"]
        )
        bzsfile = dune.input.bzsfile
        dune.input.bzsfile = dune.input.bztfile
        try:
            nest2(
                config["tide_nested"]["overall_type"],
                dune,
                output_path=config["tide_nested"]["overall_path"],
                boundary_water_level_correction=zcor,
                option="flow",
                bc_path=".",
            )
        finally:
            dune.input.bzsfile = bzsfile

    if "wave_nested" in config:
        print("Nesting wave ...")
        nest2(
            config["wave_nested"]["overall_type"],
            dune,
            output_path=config["wave_nested"]["overall_path"],
            option="wave",
            bc_path=".",
        )


def simulate(config: dict) -> int:
    """Nest, then run the meta-model."""
    if config.get("ensemble"):
        raise NotImplementedError("CoSMoS ensembles are not yet supported for dune_ai")
    if config.get("run_mode") == "cloud":
        raise NotImplementedError("dune_ai does not support run_mode 'cloud' yet")

    prepare_single(config)
    return subprocess.call([sys.executable, "-m", "cht_dune_ai", "dune_ai.inp"])


def main(argv: list) -> int:
    option = argv[1]
    print("Running run_job.py")
    print("Option: " + option)

    # Read config file (config.yml)
    config = yaml2dict("config.yml")

    if option == "simulate":
        return simulate(config)
    elif option == "prepare_single":
        prepare_single(config)
        return 0
    elif option in ENSEMBLE_ACTIONS:
        # DuneAI: deterministic only for now.
        raise NotImplementedError(
            f"'{option}': CoSMoS ensembles are not yet supported for dune_ai"
        )
    else:
        raise ValueError(f"unknown option {option!r}")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
