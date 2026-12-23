"""CoSMoS wrapper for the DuneAI dune-erosion model."""

import os

import cht_utils.fileops as fo
from cht_dune_ai import DuneAI
from cht_utils.fileio.yaml import dict2yaml, yaml2dict

from .cosmos import cosmos
from .model import Model

# Fixed output names written by cht_dune_ai.
OUTPUT_FILES = (
    "dune_ai_his.nc",
    "dune_ai_erosion.csv",
    "dune_ai_points.geojson",
    "dune_ai_transects.geojson",
    "dune_ai_metadata.json",
)


class CoSMoS_DuneAI(Model):
    """Cosmos class for the DuneAI dune erosion meta-model.

    DuneAI predicts the storm dune erosion volume (DEV, m3/m) for every Dutch coastal
    transect from the wave conditions, the total water level and the tide-only water
    level at its boundary points.

    The ANN needs the storm surge (total water level minus tide), so the SFINCS model in
    `flow_nested` must have `include_tide_only = true`. CoSMoS then creates the
    `<name>_tide_only` twin, and this class nests itself in both.

    See Also
    ----------
    cosmos.beware.CoSMoS_BEWARE
    cht_dune_ai.DuneAI
    """

    def read_model_specific(self) -> None:
        """Read DuneAI specific model attributes."""
        input_file = os.path.join(self.path, "input", "dune_ai.inp")
        self.domain = DuneAI(input_file, crs=self.crs)
        self.domain.crs = self.crs
        self.domain.type = self.type
        self.domain.name = self.name
        self.domain.runid = self.runid

    def get_nested_models(self) -> None:
        """Resolve the parent models, including the tide-only twin of the flow parent.

        The generic method resolves flow_nested and wave_nested. This also registers the
        model as a nested flow model of the flow parent's tide-only twin, so the twin adds
        the same observation points and model_loop waits for it to finish.
        """
        super().get_nested_models()

        twin = getattr(self.flow_nested, "tide_only_model", None) if self.flow_nested else None
        if twin is None:
            if self.domain.input.surge_method == "tide_difference":
                cosmos.log(
                    f"Warning: model '{self.name}' needs the tide-only water level, but flow "
                    f"parent '{self.flow_nested_name}' has no tide-only twin. Set "
                    "include_tide_only = true for that model, or surge_method = "
                    "total_minus_mhw in dune_ai.inp. The run will fail without it."
                )
            return

        self.tide_only_model = twin
        if self not in twin.nested_flow_models:
            twin.nested_flow_models.append(self)

    def pre_process(self) -> None:
        """Preprocess DuneAI model.

        - Write boundary point files and the input file.
        - Copy the job runner and write config.yml to the job folder.

        The nesting itself (nest2) runs in the job, in run_dune_ai.py.
        """
        if self.ensemble:
            raise NotImplementedError(
                f"CoSMoS ensembles are not yet supported for dune_ai model '{self.name}'"
            )

        # Set path temporarily to job path
        pth = self.domain.path
        self.domain.path = self.job_path
        self.domain.input.tref = cosmos.scenario.ref_date
        self.domain.input.tstart = self.flow_start_time
        self.domain.input.tstop = self.flow_stop_time

        # Boundary conditions
        if self.flow_nested:
            # The actual nesting occurs in run_job_2.py
            self.domain.input.bzsfile = "dune_ai.bzs"
            self.domain.input.bztfile = "dune_ai.bzt"
            self.domain.input.bndfile = "dune_ai.bnd"
            self.domain.write_flow_boundary_points()

        if self.wave and self.wave_nested:
            self.domain.input.bhsfile = "dune_ai.bhs"
            self.domain.input.btpfile = "dune_ai.btp"
            self.domain.input.bwdfile = "dune_ai.bwd"
            self.domain.input.bwvfile = "dune_ai.bwv"
            self.domain.write_wave_boundary_points()

        # Now write input file (dune_ai.inp). The transect table (dune_ai.trs) was copied
        # from the model database input folder by model_loop.
        self.domain.write_input_file()
        # Set the path back to the one in the model database
        self.domain.path = pth

        # Copy the run script to run_job_2.py
        pth = os.path.dirname(__file__)
        fo.copy_file(
            os.path.join(pth, "run_dune_ai.py"),
            os.path.join(self.job_path, "run_job_2.py"),
        )

        # Write config.yml file to be used in job
        self.write_config_yml()

        if cosmos.config.run.run_mode == "cloud":
            raise NotImplementedError("dune_ai does not support run_mode 'cloud' yet")

    def write_config_yml(self) -> None:
        """Write config.yml, adding where the tide-only twin's output is.

        run_dune_ai.py reads the `tide_nested` block to nest the tide-only water
        level. The generic method writes the file; this adds the block and writes it again.
        """
        super().write_config_yml()
        twin = self.tide_only_model
        if twin is None:
            return

        file_name = os.path.join(self.job_path, "config.yml")
        config = yaml2dict(file_name)
        config["tide_nested"] = {
            "overall_model": twin.name,
            "overall_type": twin.type,
            "overall_path": twin.cycle_output_path,
            "overall_file": "sfincs_his.nc",
            # Same vertical correction as the total water level, so it cancels in the surge.
            "boundary_water_level_correction": config["flow_nested"][
                "boundary_water_level_correction"
            ],
        }
        dict2yaml(file_name, config)

    def move(self) -> None:
        """Move DuneAI model input and output files."""
        job_path = self.job_path
        output_path = self.cycle_output_path
        input_path = self.cycle_input_path
        for file_name in OUTPUT_FILES:
            fo.move_file(os.path.join(job_path, file_name), output_path)

        # Input
        fo.move_file(os.path.join(job_path, "*.*"), input_path)

    def post_process(self) -> None:
        """Copy the forecast to the post-processing folder.

        The product is one erosion volume per transect (a map layer), not a time series.
        dune_ai_erosion.csv has X, Y, the erosion volume and an integer erosionclass per
        transect for the web viewer. The class limits are set in dune_ai.inp
        (erosion_class_limits). The GeoJSON layers and metadata sidecar carry the full forecast.
        """
        fo.mkdir(self.cycle_post_path)
        for file_name in OUTPUT_FILES[1:]:
            src = os.path.join(self.cycle_output_path, file_name)
            if os.path.exists(src):
                fo.copy_file(src, self.cycle_post_path)
            else:
                cosmos.log(f"Warning: {file_name} not found for model '{self.name}'")
