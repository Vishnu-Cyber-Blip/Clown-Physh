"""The arithmetic behind the ParaVis view; the rest needs a SALOME session (D12)."""

from __future__ import annotations

import pytest

from moosebridge.salome_plugin import paravis_loader as pl


class TestWarpScaleFactor:
    def test_the_largest_deflection_becomes_the_stated_fraction_of_the_model(self):
        # 0.5 mm on a 2 m frame at 5 % -> raw factor 200, already a round number.
        assert pl.warp_scale_factor(0.0005, 2.0) == pytest.approx(200.0)

    @pytest.mark.parametrize(
        "raw_target,expected",
        [(370.0, 200.0), (99.0, 50.0), (1.7, 1.0), (0.3, 0.2), (5.0, 5.0)],
    )
    def test_it_rounds_down_to_one_two_or_five(self, raw_target, expected):
        # model_size = raw / fraction with max_displacement 1, so raw factor = raw_target.
        size = raw_target / pl.WARP_FRACTION
        assert pl.warp_scale_factor(1.0, size) == pytest.approx(expected)

    @pytest.mark.parametrize("disp,size", [(0.0, 1.0), (-1.0, 1.0), (1.0, 0.0)])
    def test_nothing_to_warp_gives_zero(self, disp, size):
        assert pl.warp_scale_factor(disp, size) == 0.0


class TestDiagonal:
    def test_a_box(self):
        assert pl.diagonal([0, 3, 0, 4, 0, 0]) == pytest.approx(5.0)

    def test_short_bounds_are_zero(self):
        assert pl.diagonal([0, 1]) == 0.0


class TestDisplacementSource:
    def test_paraviews_exodus_reader_offers_one_vector_named_disp_(self):
        # What ParaView 6.0 actually lists for a MOOSE solid-mechanics result: the three
        # disp_* scalars never appear, so looking only for them drew no deformation.
        arrays = ["disp_", "GlobalNodeId", "PedigreeNodeId"]
        assert pl.displacement_source(arrays) == "disp_"

    def test_three_scalars_are_assembled(self):
        assert pl.displacement_source(["disp_x", "disp_y", "disp_z", "T"]) == pl.COMPONENTS

    def test_a_ready_vector_wins_over_components(self):
        assert pl.displacement_source(["disp_x", "disp_y", "disp_z", "disp_"]) == "disp_"

    @pytest.mark.parametrize("arrays", [[], ["T"], ["disp_x", "disp_y"]])
    def test_no_displacement_means_no_warp(self, arrays):
        assert pl.displacement_source(arrays) is None


class TestVelocitySource:
    def test_the_folded_vector_is_used(self):
        assert pl.velocity_source(["vel_", "pressure", "TKE"]) == "vel_"

    def test_components_are_assembled(self):
        assert pl.velocity_source(["vel_x", "vel_y", "vel_z"]) == pl.COMPONENTS

    def test_a_2d_result_without_vel_z_has_no_3d_vector(self):
        assert pl.velocity_source(["vel_x", "vel_y", "pressure"]) is None


def test_dynamic_pressure_of_air_at_100_kmh():
    # 1.204 kg/m3 at 27.78 m/s: q = 464.6 Pa.
    assert pl.dynamic_pressure(1.204, 27.78) == pytest.approx(464.58, rel=1e-4)


class TestRakePlane:
    BODY = [-0.2, 0.2, 0.0, 1.0, -1.7, -0.5]  # x, y, z bounds; length 1.2 along z

    def test_flow_along_minus_z_puts_the_rake_ahead_of_the_high_z_end(self):
        origin, p1, p2 = pl.rake_plane(self.BODY, (0, 0, -1), margin=0.0, gap=0.1)
        assert origin[2] == p1[2] == p2[2] == pytest.approx(-0.5 + 0.12)

    def test_flow_along_plus_z_puts_it_ahead_of_the_low_end(self):
        origin, _, _ = pl.rake_plane(self.BODY, (0, 0, 1), margin=0.0, gap=0.1)
        assert origin[2] == pytest.approx(-1.7 - 0.12)

    def test_it_covers_the_frontal_extent_plus_the_margin(self):
        origin, p1, p2 = pl.rake_plane(self.BODY, (0, 0, -1), margin=0.25, gap=0.1)
        assert origin[:2] == pytest.approx([-0.3, -0.25])
        assert p1[:2] == pytest.approx([0.3, -0.25])  # along x
        assert p2[:2] == pytest.approx([-0.3, 1.25])  # along y

    def test_the_dominant_axis_decides(self):
        origin, _, _ = pl.rake_plane(self.BODY, (-1, 0.1, 0), margin=0.0, gap=0.0)
        assert origin[0] == pytest.approx(0.2)

    @pytest.mark.parametrize("bounds,direction", [([0, 1], (0, 0, 1)), ([0] * 6, (0, 0, 0))])
    def test_bad_input_raises(self, bounds, direction):
        with pytest.raises(ValueError):
            pl.rake_plane(bounds, direction)


class TestPulses:
    def test_a_quarter_metre_apart_at_100_kmh(self):
        assert pl.pulse_period(0.25, 27.78) == pytest.approx(0.008999, rel=1e-3)

    @pytest.mark.parametrize("spacing,speed", [(0.0, 1.0), (1.0, 0.0), (-1.0, 1.0)])
    def test_bad_input_raises(self, spacing, speed):
        with pytest.raises(ValueError):
            pl.pulse_period(spacing, speed)

    def test_values_step_by_the_period_up_to_the_longest_travel_time(self):
        assert pl.pulse_values(0.5, 1.0, 3.2) == pytest.approx([0.5, 1.5, 2.5])

    def test_a_phase_past_the_end_still_gives_one_value(self):
        assert pl.pulse_values(2.0, 1.0, 1.0) == pytest.approx([2.0])

    def test_zero_period_raises(self):
        with pytest.raises(ValueError):
            pl.pulse_values(0.0, 0.0, 1.0)


def test_the_module_still_imports_without_paraview():
    """Importing must not need ParaVis: the dock imports it at build time."""
    assert callable(pl.open_exodus)
