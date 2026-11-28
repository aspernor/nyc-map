"""Layer 3 FiveM / GTA V (Gen9 Enhanced & Gen8 Legacy) binary RAGE map compiler."""
from __future__ import annotations

from .asset_audit import STREAM_EXTENSIONS, audit_fivem_resources
from .compile_fivem import (
    DEFAULT_PROP_MAP_PATH,
    DEFAULT_TEXCONV_PATH,
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    compile_slice_to_fivem,
    gltf_yup_to_gta_zup,
    heading_deg_to_ymap_quat,
)

__all__ = [
    "DEFAULT_PROP_MAP_PATH",
    "DEFAULT_TEXCONV_PATH",
    "MAX_YDR_BYTES",
    "MAX_YTD_BYTES",
    "STREAM_EXTENSIONS",
    "audit_fivem_resources",
    "compile_slice_to_fivem",
    "gltf_yup_to_gta_zup",
    "heading_deg_to_ymap_quat",
]
