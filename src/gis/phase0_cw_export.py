"""Phase 0 bx_rpt: our own CodeWalker XML writer (no Sollumz) for the terrain + infra vertical slice.

Input: bx_rpt_export_meshes.npz/.json (triangulated mesh-frame data dumped by scripts/phase0_bx_rpt_blender.py)
and bx_rpt_scene_package.json (frames). Output, in <out>/xml/:

    bx_rpt_terrain.ydr.xml  bx_rpt_terrain.ybn.xml   terrain (planar + quadric decimated LiDAR DEM)
    bx_rpt_infra.ydr.xml    bx_rpt_infra.ybn.xml     roads, rail bed, bridge decks/piers/abutments, retaining walls
    bx_rpt_phase0.ytyp.xml  bx_rpt_phase0.ymap.xml   two archetypes, two entities at mesh_origin_layout_m

Frames: ydr vertices are entity-local (= the mesh frame); the entity sits at mesh_origin_layout_m with no rotation.
Static collision (loose ybn) is not instanced by an entity, so ybn vertices are in world (layout) coordinates.
Limits (per chunk): drawable geometry < 21 000 tris (so the 16-bit index *count* also stays < 65 535) and
< 65 535 vertices; collision child < 21 000 tris and < 32 768 vertices (15-bit polygon vertex indices).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

GEOM_MAX_TRIS = 21000
GEOM_MAX_VERTS = 65000
COLL_MAX_TRIS = 21000
COLL_MAX_VERTS = 32000
DEGENERATE_AREA_M2 = 0.005      # collision triangles smaller than this are dropped before export
DEGENERATE_HEIGHT_M = 0.01      # ... and slivers thinner than this
UV_TILE_M = 4.0
ENTITY_LOD_DIST = 1000.0
TXD = "bx_rpt_phase0"

# GTA V materials.dat indices (same table as fivefury.BoundMaterialType)
COLLISION_INDEX = {"CONCRETE": 1, "TARMAC": 4, "GRAVEL_LARGE": 32, "GRAVEL_TRAIN_TRACK": 34, "MUD_HARD": 36,
                   "GRASS": 47}
# surface -> diffuse texture name (looked up in the TXD)
SURFACE_TEXTURE = {"terrain": "bx_rpt_p0_grass", "riverbed": "bx_rpt_p0_mud", "asphalt": "bx_rpt_p0_asphalt",
                   "path": "bx_rpt_p0_paving", "railbed": "bx_rpt_p0_ballast", "concrete": "bx_rpt_p0_concrete",
                   "steel": "bx_rpt_p0_steel", "sleeper": "bx_rpt_p0_concrete"}
# surface texture source: the repo's CC0 PBR set (albedo -> diffuse, normal -> _n, ORM roughness -> _s)
PBR_DIR = Path(__file__).resolve().parents[2] / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"
SURFACE_SOURCE = {"terrain": "Ground_Grass", "riverbed": "Ground_Dirt_Mulch", "asphalt": "Ground_Asphalt",
                  "path": "Ground_YardPaving", "railbed": "Surface_Rail_Ballast", "concrete": "Ground_Concrete",
                  "steel": "Fence_Metal", "sleeper": "Ground_Concrete"}
# normal_spec.sps, parameters in the vanilla order (DiffuseSampler, depthbuffertex, BumpSampler, SpecSampler, ...)
# with the vanilla defaults measured by tools/mapstudy (fresnel 0.8, falloff 100, bumpiness 1.2); intensity is ours
SPEC_INTENSITY = {"terrain": 0.08, "riverbed": 0.25, "asphalt": 0.22, "path": 0.25, "railbed": 0.12,
                  "concrete": 0.30, "steel": 0.9, "sleeper": 0.25}
SPEC_FALLOFF = {"steel": 200.0}
BUMPINESS = 1.2
TEXCONV = Path(r"D:\nyc-map-build\tools\texconv.exe")
ARCHETYPES = {"bx_rpt_terrain": ("bx_rpt_terrain",), "bx_rpt_infra": ("bx_rpt_infra",)}  # archetype -> collections


# ------------------------------------------------------------------------------------------------ mesh helpers
def load_dump(out: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    doc = json.loads((out / "bx_rpt_export_meshes.json").read_text(encoding="utf-8"))
    z = np.load(out / "bx_rpt_export_meshes.npz")
    objs = []
    for o in doc["objects"]:
        rec = {**o, "V": z[f"{o['name']}__V"].astype(np.float64), "T": z[f"{o['name']}__T"].astype(np.int64),
               "M": z[f"{o['name']}__M"].astype(np.int64)}
        if f"{o['name']}__C" in z.files:
            rec["C"] = z[f"{o['name']}__C"].astype(np.float64)
        objs.append(rec)
    return doc, objs


def tri_areas(V: np.ndarray, T: np.ndarray) -> np.ndarray:
    return 0.5 * np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1)


def tri_min_height(V: np.ndarray, T: np.ndarray) -> np.ndarray:
    a = tri_areas(V, T)
    e = np.stack([np.linalg.norm(V[T[:, i]] - V[T[:, (i + 1) % 3]], axis=1) for i in range(3)], 1)
    return 2 * a / np.maximum(e.max(axis=1), 1e-12)


def face_normals(V: np.ndarray, T: np.ndarray) -> np.ndarray:
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def vertex_normals(V: np.ndarray, T: np.ndarray) -> np.ndarray:
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])  # area weighted
    out = np.zeros_like(V)
    for k in range(3):
        np.add.at(out, T[:, k], n)
    ln = np.linalg.norm(out, axis=1, keepdims=True)
    out = np.where(ln > 1e-12, out / np.maximum(ln, 1e-12), np.array([0.0, 0.0, 1.0]))
    return out


def weld(V: np.ndarray, T: np.ndarray, tol: float = 1e-3) -> tuple[np.ndarray, np.ndarray]:
    """Merge vertices closer than tol (grid snap) and remap triangles."""
    key = np.round(V / tol).astype(np.int64)
    _u, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return V[first], inv.reshape(-1)[T]


def split_tris(V: np.ndarray, T: np.ndarray, max_tris: int, max_verts: int) -> list[np.ndarray]:
    """Recursive median split of the triangle set (by centroid, along the longer horizontal axis) until every
    part holds <= max_tris triangles and <= max_verts distinct vertices. Returns triangle index arrays."""
    cen = V[T].mean(axis=1)
    out: list[np.ndarray] = []
    stack = [np.arange(len(T))]
    while stack:
        idx = stack.pop()
        if len(idx) == 0:
            continue
        nv = len(np.unique(T[idx]))
        if len(idx) <= max_tris and nv <= max_verts:
            out.append(idx)
            continue
        c = cen[idx]
        ext = c.max(axis=0) - c.min(axis=0)
        ax = 0 if ext[0] >= ext[1] else 1
        order = idx[np.argsort(c[:, ax], kind="stable")]
        h = len(order) // 2
        stack += [order[h:], order[:h]]
    return out


def uv_for(V: np.ndarray, N: np.ndarray) -> np.ndarray:
    """Planar UVs in metres / UV_TILE_M: top for up/down faces, side projections for walls."""
    ax = np.argmax(np.abs(N), axis=1)
    u = np.where(ax == 2, V[:, 0], np.where(ax == 0, V[:, 1], V[:, 0]))
    v = np.where(ax == 2, V[:, 1], V[:, 2])
    return np.c_[u, -v] / UV_TILE_M


def tangents_for(N: np.ndarray) -> np.ndarray:
    """Tangent (xyz, w = bitangent sign) matching uv_for: +u runs along world x (top faces and +-y walls) or
    world y (+-x walls); +v runs along -y (top) or -z (walls). Gram-Schmidt against the normal."""
    ax = np.argmax(np.abs(N), axis=1)
    T = np.where((ax == 0)[:, None], np.array([[0.0, 1.0, 0.0]]), np.array([[1.0, 0.0, 0.0]]))
    T = T - N * (T * N).sum(1, keepdims=True)
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-9)
    dv = np.where((ax == 2)[:, None], np.array([[0.0, -1.0, 0.0]]), np.array([[0.0, 0.0, -1.0]]))
    w = np.where((np.cross(N, T) * dv).sum(1) >= 0, 1.0, -1.0)
    return np.c_[T, w]


def ao_bytes(C: np.ndarray | None, n: int) -> np.ndarray:
    """Vertex AO (0..1) -> GTA Colour0 bytes: R = B = natural ambient, G = 0 artificial ambient, A = 255."""
    a = np.ones(n) if C is None else np.clip(C, 0.0, 1.0)
    r = np.round(a * 255).astype(int)
    return np.c_[r, np.zeros(n, int), r, np.full(n, 255)]

def _f(x: float) -> str:
    s = f"{x:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _vec(tag: str, v, indent: str, w: float | None = None) -> str:
    ws = f' w="{_f(w)}"' if w is not None else ""
    return f'{indent}<{tag} x="{_f(v[0])}" y="{_f(v[1])}" z="{_f(v[2])}"{ws} />'


# ------------------------------------------------------------------------------------------------ geometry prep
def drawable_parts(objs: list[dict[str, Any]], surfaces: list[str]) -> list[dict[str, Any]]:
    """Per surface (one shader each): vertex/normal/uv/index arrays, chunked to the drawable limits.
    Smooth objects (terrain) keep welded vertices with area-weighted normals; flat objects are unwelded per
    triangle so every face keeps its own normal."""
    parts = []
    for si, surf in enumerate(surfaces):
        for o in objs:
            sel = np.nonzero(o["M"] == si)[0]
            if not len(sel):
                continue
            V, T = o["V"], o["T"][sel]
            if o["smooth"]:
                Vw, Tw = weld(V, o["T"])
                Cw = None
                if "C" in o:   # AO of the welded vertex: the first source vertex that maps to it
                    Cw = np.ones(len(Vw))
                    Cw[Tw.reshape(-1)] = o["C"][o["T"].reshape(-1)]
                Tw = Tw[sel]
                Nw = vertex_normals(Vw, weld(V, o["T"])[1])
                chunks = split_tris(Vw, Tw, GEOM_MAX_TRIS, GEOM_MAX_VERTS)
                for ch in chunks:
                    used, inv = np.unique(Tw[ch], return_inverse=True)
                    pv, pn = Vw[used], Nw[used]
                    parts.append({"surface": surf, "object": o["name"], "V": pv, "N": pn, "UV": uv_for(pv, pn),
                                  "C": None if Cw is None else Cw[used], "I": inv.reshape(-1, 3)})
            else:
                fn = face_normals(V, T)
                chunks = split_tris(V, T, min(GEOM_MAX_TRIS, GEOM_MAX_VERTS // 3), GEOM_MAX_VERTS * 3)
                for ch in chunks:
                    pv = V[T[ch]].reshape(-1, 3)
                    pn = np.repeat(fn[ch], 3, axis=0)
                    parts.append({"surface": surf, "object": o["name"], "V": pv, "N": pn, "UV": uv_for(pv, pn),
                                  "C": o["C"][T[ch]].reshape(-1) if "C" in o else None,
                                  "I": np.arange(len(pv)).reshape(-1, 3)})
    return parts


def collision_parts(objs: list[dict[str, Any]], surfaces: list[str], surface_collision: dict[str, str],
                    origin_xy: tuple[float, float]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """World-space, welded, degenerate-free collision chunks with per-triangle GTA material index."""
    Vs, Ts, Ms, base = [], [], [], 0
    visual_only = 0
    for o in objs:
        keep = np.array([surface_collision.get(surfaces[m]) is not None for m in o["M"]], dtype=bool)
        visual_only += int((~keep).sum())
        Vs.append(o["V"])
        Ts.append(o["T"][keep] + base)
        Ms.append(np.array([COLLISION_INDEX[surface_collision[surfaces[m]]] for m in o["M"][keep]], dtype=np.int64))
        base += len(o["V"])
    V = np.concatenate(Vs) + np.array([origin_xy[0], origin_xy[1], 0.0])
    T, M = np.concatenate(Ts), np.concatenate(Ms)
    V, T = weld(V, T, tol=2e-3)
    dup = (T[:, 0] == T[:, 1]) | (T[:, 1] == T[:, 2]) | (T[:, 0] == T[:, 2])
    area = tri_areas(V, T)
    hmin = tri_min_height(V, T)
    bad = dup | (area < DEGENERATE_AREA_M2) | (hmin < DEGENERATE_HEIGHT_M)
    stats = {"input_tris": int(len(T)), "visual_only_tris": visual_only, "dropped_duplicate_index": int(dup.sum()),
             "dropped_small_or_sliver": int((bad & ~dup).sum())}
    T, M = T[~bad], M[~bad]
    parts = []
    for ch in split_tris(V, T, COLL_MAX_TRIS, COLL_MAX_VERTS):
        used, inv = np.unique(T[ch], return_inverse=True)
        parts.append({"V": V[used], "I": inv.reshape(-1, 3), "M": M[ch]})
    stats["output_tris"] = int(sum(len(p["I"]) for p in parts))
    stats["children"] = len(parts)
    return parts, stats


def bounds_of(Vs: list[np.ndarray]) -> dict[str, Any]:
    allv = np.concatenate(Vs)
    mn, mx = allv.min(axis=0), allv.max(axis=0)
    c = (mn + mx) / 2
    r = float(np.linalg.norm(allv - c, axis=1).max())
    return {"min": mn, "max": mx, "center": c, "radius": r}


# ------------------------------------------------------------------------------------------------ XML writers
def ydr_xml(name: str, parts: list[dict[str, Any]], surfaces_used: list[str]) -> str:
    b = bounds_of([p["V"] for p in parts])
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<Drawable>", f" <Name>{name}</Name>",
         _vec("BoundingSphereCenter", b["center"], " "), f' <BoundingSphereRadius value="{_f(b["radius"])}" />',
         _vec("BoundingBoxMin", b["min"], " "), _vec("BoundingBoxMax", b["max"], " "),
         ' <LodDistHigh value="9998" />', ' <LodDistMed value="9998" />', ' <LodDistLow value="9998" />',
         ' <LodDistVlow value="9998" />', ' <FlagsHigh value="1" />', ' <FlagsMed value="0" />',
         ' <FlagsLow value="0" />', ' <FlagsVlow value="0" />', " <ShaderGroup>", "  <Shaders>"]
    for s in surfaces_used:
        tex = SURFACE_TEXTURE[s]
        L += ["   <Item>", "    <Name>normal_spec</Name>", "    <FileName>normal_spec.sps</FileName>",
              '    <RenderBucket value="0" />', "    <Parameters>",
              '     <Item name="DiffuseSampler" type="Texture">', f"      <Name>{tex}</Name>", "     </Item>",
              '     <Item name="depthbuffertex" type="Texture" />',
              '     <Item name="BumpSampler" type="Texture">', f"      <Name>{tex}_n</Name>", "     </Item>",
              '     <Item name="SpecSampler" type="Texture">', f"      <Name>{tex}_s</Name>", "     </Item>",
              '     <Item name="specularFresnel" type="Vector" x="0.8" y="0" z="0" w="0" />',
              f'     <Item name="specularFalloffMult" type="Vector" x="{_f(SPEC_FALLOFF.get(s, 100.0))}" y="0" z="0" w="0" />',
              f'     <Item name="specularIntensityMult" type="Vector" x="{_f(SPEC_INTENSITY.get(s, 0.3))}" y="0" z="0" w="0" />',
              '     <Item name="specMapIntMask" type="Vector" x="1" y="0" z="0" w="0" />',
              f'     <Item name="bumpiness" type="Vector" x="{_f(BUMPINESS)}" y="0" z="0" w="0" />',
              '     <Item name="wetnessMultiplier" type="Vector" x="1" y="0" z="0" w="0" />',
              '     <Item name="useTessellation" type="Vector" x="0" y="0" z="0" w="0" />',
              '     <Item name="HardAlphaBlend" type="Vector" x="1" y="0" z="0" w="0" />',
              "    </Parameters>", "   </Item>"]
    L += ["  </Shaders>", " </ShaderGroup>", " <DrawableModelsHigh>", "  <Item>", '   <RenderMask value="255" />',
          '   <Flags value="0" />', '   <HasSkin value="0" />', '   <BoneIndex value="0" />', '   <Unknown1 value="0" />',
          "   <Geometries>"]
    for p in parts:
        mn, mx = p["V"].min(axis=0), p["V"].max(axis=0)
        L += ["    <Item>", f'     <ShaderIndex value="{surfaces_used.index(p["surface"])}" />',
              _vec("BoundingBoxMin", mn, "     ", w=mn[0]), _vec("BoundingBoxMax", mx, "     ", w=mx[0]),
              "     <VertexBuffer>", '      <Flags value="0" />', '      <Layout type="GTAV1">', "       <Position />",
              "       <Normal />", "       <Colour0 />", "       <TexCoord0 />", "       <Tangent />", "      </Layout>",
              "      <Data>"]
        V, N, UV = p["V"], p["N"], p["UV"]
        TG = tangents_for(N)
        C = ao_bytes(p.get("C"), len(V))
        L += [f"       {_f(V[i, 0])} {_f(V[i, 1])} {_f(V[i, 2])}   {_f(N[i, 0])} {_f(N[i, 1])} {_f(N[i, 2])}   "
              f"{C[i, 0]} {C[i, 1]} {C[i, 2]} {C[i, 3]}   {_f(UV[i, 0])} {_f(UV[i, 1])}   "
              f"{_f(TG[i, 0])} {_f(TG[i, 1])} {_f(TG[i, 2])} {_f(TG[i, 3])}" for i in range(len(V))]
        L += ["      </Data>", "     </VertexBuffer>", "     <IndexBuffer>", "      <Data>"]
        flat = p["I"].reshape(-1)
        L += ["       " + " ".join(map(str, flat[k:k + 24])) for k in range(0, len(flat), 24)]
        L += ["      </Data>", "     </IndexBuffer>", "    </Item>"]
    L += ["   </Geometries>", "  </Item>", " </DrawableModelsHigh>", " <Lights />", "</Drawable>", ""]
    return "\n".join(L)


_BOUND_COMMON = ['<Margin value="0.04" />', '<MaterialIndex value="0" />', '<MaterialColourIndex value="0" />',
                 '<ProceduralID value="0" />', '<RoomID value="0" />', '<PedDensity value="0" />',
                 '<UnkFlags value="0" />', '<PolyFlags value="0" />', '<UnkType value="1" />']
_FLAGS1 = "MAP_WEAPON, MAP_DYNAMIC, MAP_ANIMAL, MAP_COVER, MAP_VEHICLE"
_FLAGS2 = ("VEHICLE_NOT_BVH, VEHICLE_BVH, PED, RAGDOLL, ANIMAL, ANIMAL_RAGDOLL, OBJECT, PLANT, PROJECTILE, "
           "EXPLOSION, FORKLIFT_FORKS, TEST_WEAPON, TEST_CAMERA, TEST_AI, TEST_SCRIPT, TEST_VEHICLE_WHEEL, GLASS")


def _bound_head(b: dict[str, Any], ind: str) -> list[str]:
    size = b["max"] - b["min"]
    vol = float(max(size[0], 0.01) * max(size[1], 0.01) * max(size[2], 0.01))
    inertia = np.array([size[1] ** 2 + size[2] ** 2, size[0] ** 2 + size[2] ** 2, size[0] ** 2 + size[1] ** 2]) / 12
    return [_vec("BoxMin", b["min"], ind), _vec("BoxMax", b["max"], ind), _vec("BoxCenter", b["center"], ind),
            _vec("SphereCenter", b["center"], ind), f'{ind}<SphereRadius value="{_f(b["radius"])}" />',
            f'{ind}{_BOUND_COMMON[0]}', f'{ind}<Volume value="{_f(vol)}" />', _vec("Inertia", inertia, ind),
            *(ind + s for s in _BOUND_COMMON[1:])]


def ybn_xml(parts: list[dict[str, Any]]) -> str:
    root = bounds_of([p["V"] for p in parts])
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<BoundsFile>", ' <Bounds type="Composite">',
         *_bound_head(root, "  "), "  <Children>"]
    for p in parts:
        b = bounds_of([p["V"]])
        mats = sorted(set(int(m) for m in p["M"]))
        L += ['   <Item type="GeometryBVH">', *_bound_head(b, "    "), "    <CompositeTransform>",
              "     1 0 0 0", "     0 1 0 0", "     0 0 1 0", "     0 0 0 1", "    </CompositeTransform>",
              f"    <CompositeFlags1>{_FLAGS1}</CompositeFlags1>", f"    <CompositeFlags2>{_FLAGS2}</CompositeFlags2>",
              _vec("GeometryCenter", b["center"], "    "), '    <UnkFloat1 value="0" />', '    <UnkFloat2 value="0" />',
              "    <Materials>"]
        for m in mats:
            L += ["     <Item>", f'      <Type value="{m}" />', '      <ProceduralID value="0" />',
                  '      <RoomID value="0" />', '      <PedDensity value="0" />', "      <Flags>NONE</Flags>",
                  '      <MaterialColourIndex value="0" />', '      <Unk value="0" />', "     </Item>"]
        L += ["    </Materials>", "    <Vertices>"]
        rel = p["V"] - b["center"]
        L += [f"     {_f(v[0])}, {_f(v[1])}, {_f(v[2])}" for v in rel]
        L += ["    </Vertices>", "    <Polygons>"]
        mi = {m: i for i, m in enumerate(mats)}
        L += [f'     <Triangle m="{mi[int(m)]}" v1="{t[0]}" v2="{t[1]}" v3="{t[2]}" f1="0" f2="0" f3="0" />'
              for t, m in zip(p["I"], p["M"])]
        L += ["    </Polygons>", "   </Item>"]
    L += ["  </Children>", " </Bounds>", "</BoundsFile>", ""]
    return "\n".join(L)


def ytyp_xml(name: str, archs: list[dict[str, Any]]) -> str:
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<CMapTypes>", " <extensions />", " <archetypes>"]
    for a in archs:
        b = a["bounds"]
        L += ['  <Item type="CBaseArchetypeDef">', f'   <lodDist value="{_f(a["lodDist"])}" />', '   <flags value="32" />',
              '   <specialAttribute value="0" />', _vec("bbMin", b["min"], "   "), _vec("bbMax", b["max"], "   "),
              _vec("bsCentre", b["center"], "   "), f'   <bsRadius value="{_f(b["radius"])}" />',
              f'   <hdTextureDist value="{_f(a["lodDist"] / 4)}" />', f"   <name>{a['name']}</name>",
              f"   <textureDictionary>{TXD}</textureDictionary>", "   <clipDictionary />", "   <drawableDictionary />",
              "   <physicsDictionary />", "   <assetType>ASSET_TYPE_DRAWABLE</assetType>",
              f"   <assetName>{a['name']}</assetName>", "   <extensions />", "  </Item>"]
    L += [" </archetypes>", f" <name>{name}</name>", " <dependencies />", " <compositeEntityTypes itemType=\"CCompositeEntityType\" />",
          "</CMapTypes>", ""]
    return "\n".join(L)


def ymap_extents(archs: list[dict[str, Any]], origin: tuple[float, float, float]) -> dict[str, np.ndarray]:
    o = np.asarray(origin, float)
    mn = np.min([a["bounds"]["min"] + o for a in archs], axis=0)
    mx = np.max([a["bounds"]["max"] + o for a in archs], axis=0)
    lod = max(a["lodDist"] for a in archs)
    return {"ent_min": mn, "ent_max": mx, "str_min": mn - lod, "str_max": mx + lod}


def ymap_xml(name: str, archs: list[dict[str, Any]], origin: tuple[float, float, float]) -> str:
    e = ymap_extents(archs, origin)
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<CMapData>", f" <name>{name}</name>", " <parent />",
         ' <flags value="0" />', ' <contentFlags value="1" />', _vec("streamingExtentsMin", e["str_min"], " "),
         _vec("streamingExtentsMax", e["str_max"], " "), _vec("entitiesExtentsMin", e["ent_min"], " "),
         _vec("entitiesExtentsMax", e["ent_max"], " "), " <entities>"]
    for a in archs:
        L += ['  <Item type="CEntityDef">', f"   <archetypeName>{a['name']}</archetypeName>", '   <flags value="32" />',
              '   <guid value="0" />', _vec("position", origin, "   "),
              '   <rotation x="0" y="0" z="0" w="1" />', '   <scaleXY value="1" />', '   <scaleZ value="1" />',
              '   <parentIndex value="-1" />', f'   <lodDist value="{_f(a["lodDist"])}" />', '   <childLodDist value="0" />',
              "   <lodLevel>LODTYPES_DEPTH_ORPHANHD</lodLevel>", '   <numChildren value="0" />',
              "   <priorityLevel>PRI_REQUIRED</priorityLevel>", "   <extensions />",
              '   <ambientOcclusionMultiplier value="255" />', '   <artificialAmbientOcclusion value="255" />',
              '   <tintValue value="0" />', "  </Item>"]
    L += [" </entities>", ' <containerLods itemType="rage__fwContainerLodDef" />', ' <boxOccluders itemType="BoxOccluder" />',
          ' <occludeModels itemType="OccludeModel" />', " <physicsDictionaries />", " <instancedData>", "  <ImapLink />",
          '  <PropInstanceList itemType="rage__fwPropInstanceListDef" />',
          '  <GrassInstanceList itemType="rage__fwGrassInstanceListDef" />', " </instancedData>",
          ' <timeCycleModifiers itemType="CTimeCycleModifier" />', ' <carGenerators itemType="CCarGen" />',
          " <LODLightsSOA>", '  <direction itemType="FloatXYZ" />', "  <falloff />", "  <falloffExponent />",
          "  <timeAndStateFlags />", "  <hash />", "  <coneInnerAngle />", "  <coneOuterAngleOrCapExt />",
          "  <coronaIntensity />", " </LODLightsSOA>", " <DistantLODLightsSOA>", '  <position itemType="FloatXYZ" />',
          "  <RGBI />", '  <numStreetLights value="0" />', '  <category value="0" />', " </DistantLODLightsSOA>",
          " <block>", '  <version value="0" />', '  <flags value="0" />', "  <name>bx_rpt_phase0</name>",
          "  <exportedBy>nyc-map phase0_cw_export</exportedBy>", "  <owner />", "  <time />", " </block>",
          "</CMapData>", ""]
    return "\n".join(L)


def _texture_images(surf: str, size: int):
    """(diffuse, normal, spec) PIL images for a surface from the CC0 PBR set; a flat normal / mid spec when the
    set has no map. Spec: grey = (1 - roughness) from the ORM green channel (specMapIntMask reads R)."""
    from PIL import Image

    src = SURFACE_SOURCE[surf]
    rs = Image.LANCZOS
    dif = Image.open(PBR_DIR / f"{src}_albedo.png").convert("RGB").resize((size, size), rs)
    nf = PBR_DIR / f"{src}_normal.png"
    nrm = (Image.open(nf).convert("RGB").resize((size, size), rs) if nf.is_file()
           else Image.new("RGB", (size, size), (128, 128, 255)))
    of = PBR_DIR / f"{src}_orm.png"
    if of.is_file():
        g = np.asarray(Image.open(of).convert("RGB").resize((size, size), rs))[:, :, 1].astype(np.float64)
        sp = np.clip(255 - g, 0, 255).astype(np.uint8)
        spec = Image.fromarray(np.dstack([sp, sp, sp]))
    else:
        spec = Image.new("RGB", (size, size), (96, 96, 96))
    return dif, nrm, spec


def write_texture_dictionary(xml_dir: Path, surfaces_used: list[str], *, size: int = 512) -> dict[str, Any]:
    """bx_rpt_phase0.ytd.xml + BC1 (DXT1, as vanilla uses for most diffuse/normal/spec maps) DDS files with full
    mip chains: per surface texture <name>, <name>_n (normal) and <name>_s (spec)."""
    import subprocess
    import tempfile

    names, sources = [], {}
    with tempfile.TemporaryDirectory(dir=r"D:\nyc-map-build\tmp") as td:
        srcs = []
        for s_ in surfaces_used:
            tex = SURFACE_TEXTURE[s_]
            if tex in names:
                continue
            for suffix, im in zip(("", "_n", "_s"), _texture_images(s_, size)):
                fp = Path(td) / f"{tex}{suffix}.png"
                im.save(fp)
                srcs.append(str(fp))
                names.append(f"{tex}{suffix}")
            sources[tex] = SURFACE_SOURCE[s_]
        if not TEXCONV.is_file():
            raise FileNotFoundError(TEXCONV)
        subprocess.run([str(TEXCONV), "-nologo", "-y", "-dx9", "-f", "BC1_UNORM", "-m", "0", "-o", str(xml_dir), *srcs],
                       check=True, capture_output=True)
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<TextureDictionary>"]
    for n in names:
        L += [" <Item>", f"  <Name>{n}</Name>", '  <Unk32 value="128" />', "  <Usage>DEFAULT</Usage>",
              "  <UsageFlags>NOT_HALF</UsageFlags>", '  <ExtraFlags value="0" />', f'  <Width value="{size}" />',
              f'  <Height value="{size}" />', '  <MipLevels value="1" />', "  <Format>D3DFMT_DXT1</Format>",
              f"  <FileName>{n}.dds</FileName>", " </Item>"]
    L += ["</TextureDictionary>", ""]
    (xml_dir / f"{TXD}.ytd.xml").write_text("\n".join(L), encoding="utf-8")
    return {"textures": names, "size": size, "format": "BC1 (DXT1) + mips", "sources": sources}


FXMANIFEST = """fx_version 'cerulean'
game 'gta5'
this_is_a_map 'yes'

-- Phase 0 bx_rpt vertical slice: terrain + infra (no buildings). Generated by src/gis/phase0_cw_export.py.
-- Legacy binaries are in stream/; the gen9 (Enhanced) copies are in stream_enhanced/ (swap the path below,
-- as targets/fivem_gtav/compiler/compile_fivem.py does for Enhanced resources).
data_file 'DLC_ITYP_REQUEST' 'stream/bx_rpt_phase0.ytyp'
"""


# ------------------------------------------------------------------------------------------------ driver
def export_phase0(out: Path, log=print) -> dict[str, Any]:
    out = Path(out)
    xml_dir = out / "xml"
    xml_dir.mkdir(parents=True, exist_ok=True)
    pkg = json.loads((out / "bx_rpt_scene_package.json").read_text(encoding="utf-8"))
    doc, objs = load_dump(out)
    surfaces, surf_coll = doc["surfaces"], doc["surface_collision"]
    ox, oy, _oz = pkg["frames"]["mesh_origin_layout_m"]
    origin = (float(ox), float(oy), 0.0)
    summary: dict[str, Any] = {"origin_layout_m": list(origin), "archetypes": {}}
    archs = []
    for arch, colls in ARCHETYPES.items():
        sel = [o for o in objs if o["collection"] in colls]
        if not sel:
            continue
        parts = drawable_parts(sel, surfaces)
        used = [s for s in surfaces if any(p["surface"] == s for p in parts)]
        (xml_dir / f"{arch}.ydr.xml").write_text(ydr_xml(arch, parts, used), encoding="utf-8")
        cparts, cstats = collision_parts(sel, surfaces, surf_coll, (origin[0], origin[1]))
        (xml_dir / f"{arch}.ybn.xml").write_text(ybn_xml(cparts), encoding="utf-8")
        b = bounds_of([p["V"] for p in parts])
        archs.append({"name": arch, "bounds": b, "lodDist": ENTITY_LOD_DIST})
        summary["archetypes"][arch] = {
            "objects": [o["name"] for o in sel], "shaders": used, "geometries": len(parts),
            "vertices": int(sum(len(p["V"]) for p in parts)), "triangles": int(sum(len(p["I"]) for p in parts)),
            "max_geometry_vertices": int(max(len(p["V"]) for p in parts)),
            "max_geometry_triangles": int(max(len(p["I"]) for p in parts)),
            "collision": {**cstats, "max_child_vertices": int(max(len(p["V"]) for p in cparts)),
                          "max_child_tris": int(max(len(p["I"]) for p in cparts)),
                          "material_tris": {k: int(sum((p["M"] == v).sum() for p in cparts))
                                            for k, v in COLLISION_INDEX.items()
                                            if any((p["M"] == v).any() for p in cparts)}},
            "bbox_local": [np.round(b["min"], 2).tolist(), np.round(b["max"], 2).tolist()]}
        log(f"  {arch}: {len(parts)} geometries, {summary['archetypes'][arch]['triangles']} tris; collision "
            f"{cstats['children']} children, {cstats['output_tris']} tris "
            f"(dropped {cstats['dropped_duplicate_index'] + cstats['dropped_small_or_sliver']} degenerate)")
    all_used = [s_ for s_ in surfaces if any(s_ in a["shaders"] for a in summary["archetypes"].values())]
    summary["texture_dictionary"] = write_texture_dictionary(xml_dir, all_used)
    (xml_dir / "bx_rpt_phase0.ytyp.xml").write_text(ytyp_xml("bx_rpt_phase0", archs), encoding="utf-8")
    (xml_dir / "bx_rpt_phase0.ymap.xml").write_text(ymap_xml("bx_rpt_phase0", archs, origin), encoding="utf-8")
    (out / "fxmanifest.lua").write_text(FXMANIFEST, encoding="utf-8")
    e = ymap_extents(archs, origin)
    summary["ymap_extents"] = {k: np.round(v, 2).tolist() for k, v in e.items()}
    summary["xml_files"] = {p.name: p.stat().st_size for p in sorted(xml_dir.glob("*.xml"))}
    summary["dds_files"] = {p.name: p.stat().st_size for p in sorted(xml_dir.glob("*.dds"))}
    (out / "bx_rpt_xml_export_report.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


if __name__ == "__main__":
    import sys

    export_phase0(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\nyc-map-build\atlas\phase0_bx_rpt"))
