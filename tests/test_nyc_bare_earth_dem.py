from pathlib import Path

from src.gis.nyc_bare_earth_dem import dem_preflight


def test_missing_official_dem_is_explicit_not_a_terrain_fallback(tmp_path: Path):
    report = dem_preflight(tmp_path / "not-present.tif")
    assert report["ready"] is False
    assert report["reason"] == "official_1ft_bare_earth_raster_not_present"
    assert report["units"] == "feet_above_mean_sea_level"
