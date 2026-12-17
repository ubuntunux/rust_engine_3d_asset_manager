import json
import math
import os
from collections import OrderedDict
from pathlib import Path

import bpy

from . import effect_preview, effect_properties


def _r(val):
    v = round(float(val), 6)
    return 0.0 if abs(v) < 1e-7 else v


def _rvec3(v):
    return [_r(v[0]), _r(v[1]), _r(v[2])]


def _rvec4(v):
    return [_r(v[0]), _r(v[1]), _r(v[2]), _r(v[3])]


def _convert_axis(vec):
    return [_r(vec[0]), _r(vec[2]), _r(vec[1])]


def _convert_rotation(obj):
    euler = list(obj.rotation_euler)
    euler[0] = -euler[0]
    euler[1] = -euler[1]
    euler[2] = -euler[2]
    return _convert_axis(euler)


def _collect_objects(col, out_list):
    out_list.extend(list(col.objects))
    for child in col.children:
        _collect_objects(child, out_list)


def _resolve_mesh_name(ee, asset_info_cls):
    override = (ee.custom_mesh_name or "").strip()
    if override:
        return override
    if ee.mesh_source == "PRIMITIVE":
        return ee.primitive_mesh or "shard"
    if ee.mesh_collection is not None and ee.mesh_collection.asset_data is not None:
        return asset_info_cls(ee.mesh_collection).asset_namepath
    if ee.mesh_object is not None:
        for col in ee.mesh_object.users_collection:
            if col.asset_data is not None:
                try:
                    info = asset_info_cls(col)
                    if info.asset_type_name == "meshes":
                        return info.asset_namepath
                except Exception:
                    pass
        if ee.mesh_object.asset_data is not None:
            try:
                return asset_info_cls(ee.mesh_object).asset_namepath
            except Exception:
                pass
        return ee.mesh_object.name
    return ee.primitive_mesh or "shard"


def _resolve_material_instance_name(ee, asset_info_cls):
    override = (ee.custom_material_instance_name or "").strip()
    if override:
        return override
    mat = ee.material_instance
    if mat is not None:
        if mat.asset_data is not None:
            try:
                return asset_info_cls(mat).asset_namepath
            except Exception:
                pass
        return f"effects/{mat.name}"
    return "effects/default"


def extract_material_instance_dict(mat, resource_path, asset_info_cls, fallback_base_material="effect/render_particle"):
    """Extracts engine `.matinst` JSON dict from a Blender Material's labeled shader nodes."""
    base_mat_name = fallback_base_material
    base_mat = getattr(mat, "engine_base_material", None)
    if base_mat is not None and base_mat.asset_data is not None:
        try:
            base_mat_name = asset_info_cls(base_mat).asset_namepath
        except Exception:
            pass

    texture_dirpath = os.path.join(resource_path, "textures")
    material_parameters = OrderedDict()

    if mat.node_tree is not None:
        for node in sorted(mat.node_tree.nodes, key=lambda n: n.label or n.name):
            if not node.label:
                continue
            if node.type == "TEX_IMAGE":
                if node.image is None:
                    continue
                image_filepath = bpy.path.abspath(node.image.filepath).replace("\\", "/")
                if not image_filepath:
                    image_filepath = node.image.filepath.replace("\\", "/")
                tokens = [t for t in image_filepath.split("/") if t]
                if "textures" not in tokens:
                    continue
                # Use the last 'textures' segment so engine_resources/externals/textures/... works too
                textures_index = len(tokens) - 1 - tokens[::-1].index("textures")
                image_relative_filepath = os.path.join(*tokens[textures_index:])
                resolved_path = os.path.abspath(os.path.join(resource_path, image_relative_filepath))
                image_namepath = os.path.splitext(os.path.relpath(resolved_path, texture_dirpath))[0].replace("\\", "/")
                material_parameters[node.label] = image_namepath
            elif node.type == "RGB":
                material_parameters[node.label] = [_r(c) for c in list(node.outputs[0].default_value)]
            elif node.type == "VALUE":
                material_parameters[node.label] = _r(node.outputs[0].default_value)

    return OrderedDict(
        {
            "material_name": base_mat_name,
            "material_parameters": material_parameters,
        }
    )


def export_standalone_material_instance(export_mgr, mat, asset_info_cls, fallback_base_material="effect/render_particle"):
    """Exports a single asset-marked MATERIAL_INSTANCE material to `resources/material_instances/.../*.matinst`."""
    if mat is None or mat.asset_data is None:
        return None
    mat_info = asset_info_cls(mat)
    if mat_info.asset_type_name != "material_instances":
        return None
    matinst_dict = extract_material_instance_dict(
        mat,
        export_mgr.resource_path,
        asset_info_cls,
        fallback_base_material=fallback_base_material,
    )
    export_filepath = mat_info.get_asset_filepath(export_mgr.resource_path, ".matinst")
    export_mgr.write_to_file("export effect material_instance", matinst_dict, export_filepath)
    register_in_resources_txt(export_mgr.resource_path, export_filepath)
    return export_filepath


def build_effect_data_dict(asset_collection, asset_info_cls):
    """Builds the exact RustEngine3D `EffectDataCreateInfo` JSON dict from an Effect collection."""
    objects = []
    _collect_objects(asset_collection, objects)

    emitters_out = []
    for obj in objects:
        ee = getattr(obj, "effect_emitter", None)
        if ee is None or not ee.is_effect_emitter:
            continue

        emitter_name = (ee.emitter_data_name or "").strip() or obj.name
        emitter_dict = OrderedDict(
            {
                "_enable": bool(ee.enable),
                "_emitter_data_name": emitter_name,
                "_emitter_position": _convert_axis(obj.location),
                "_emitter_rotation": _convert_rotation(obj),
                "_emitter_scale": _convert_axis(obj.scale),
                "_emitter_lifetime": _r(ee.emitter_lifetime),
                "_spawn_volume_type": str(ee.spawn_volume_type),
                "_spawn_volume_info": _rvec4(ee.spawn_volume_info),
                "_spawn_volume_position": _rvec3(ee.spawn_volume_position),
                "_spawn_volume_rotation": _rvec3(ee.spawn_volume_rotation),
                "_spawn_volume_scale": _rvec3(ee.spawn_volume_scale),
                "_max_particle_count": int(ee.max_particle_count),
                "_spawn_count": int(ee.spawn_count),
                "_spawn_term": _r(ee.spawn_term),
                "_delay": _r(ee.delay),
                "_particle_lifetime_min": _r(ee.particle_lifetime_min),
                "_particle_lifetime_max": _r(ee.particle_lifetime_max),
                "_align_mode": str(ee.align_mode),
                "_velocity_stretch": _r(ee.velocity_stretch),
                "_blend_mode": str(ee.blend_mode),
                "_geometry_type": str(ee.geometry_type),
                "_material_instance_name": _resolve_material_instance_name(ee, asset_info_cls),
                "_mesh_name": _resolve_mesh_name(ee, asset_info_cls),
                "_rotation_min": _rvec3(ee.rotation_min),
                "_rotation_max": _rvec3(ee.rotation_max),
                "_scale_min": _rvec3(ee.scale_min),
                "_scale_max": _rvec3(ee.scale_max),
                "_velocity_min": _rvec3(ee.velocity_min),
                "_velocity_max": _rvec3(ee.velocity_max),
                "_force_min": _rvec3(ee.force_min),
                "_force_max": _rvec3(ee.force_max),
                "_elasticity": _r(ee.elasticity),
                "_friction": _r(ee.friction),
                "_death_on_collide": bool(ee.death_on_collide),
                "_allow_indoor_spawn": bool(ee.allow_indoor_spawn),
                "_sub_uv_columns": max(1, min(255, int(ee.sub_uv_columns))),
                "_sub_uv_rows": max(1, min(255, int(ee.sub_uv_rows))),
                "_fade_alpha": bool(ee.fade_alpha),
            }
        )
        emitters_out.append(emitter_dict)

    return OrderedDict({"_emitter_data_create_infos": emitters_out})


def export_effect_collection(export_mgr, asset_collection, asset_info, asset_info_cls, export_materials=True):
    """Exports an Effect collection to `resources/effects/<name>.effect` and exports local/effect `.matinst`s."""
    effect_dict = build_effect_data_dict(asset_collection, asset_info_cls)
    export_filepath = asset_info.get_asset_filepath(export_mgr.resource_path, ".effect")
    export_mgr.write_to_file("export effect", effect_dict, export_filepath)
    register_in_resources_txt(export_mgr.resource_path, export_filepath)

    exported_mats = []
    if export_materials:
        objects = []
        _collect_objects(asset_collection, objects)
        seen = set()
        for obj in objects:
            ee = getattr(obj, "effect_emitter", None)
            if ee is None or not ee.is_effect_emitter:
                continue
            mat = ee.material_instance
            if mat is None or mat.name in seen or mat.asset_data is None:
                continue
            seen.add(mat.name)
            # Export if local material or explicitly marked with engine_base_material
            if mat.library is None or getattr(mat, "engine_base_material", None) is not None:
                p = export_standalone_material_instance(export_mgr, mat, asset_info_cls)
                if p:
                    exported_mats.append(p)

    return export_filepath, exported_mats


def register_in_resources_txt(resource_root, export_filepath):
    """Ensures a newly exported `.effect` or `.matinst` file is registered in `resources/resources.txt`."""
    manifest_path = Path(resource_root) / "resources.txt"
    if not manifest_path.is_file():
        return
    try:
        rel_path = Path(export_filepath).resolve().relative_to(Path(resource_root).resolve()).as_posix()
        entry = f"resources/{rel_path}"
        lines = manifest_path.read_text(encoding="utf-8").splitlines()
        if entry not in lines:
            lines.append(entry)
            lines.sort()
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass


class _LightweightCatalogLookup:
    """Reads `blender_assets.cats.txt` directly without scanning/linking open `.blend` files."""

    def __init__(self, external_path):
        self._id_to_path = {}
        cats_file = Path(external_path) / "blender_assets.cats.txt"
        if cats_file.is_file():
            for raw in cats_file.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("VERSION"):
                    continue
                parts = line.split(":")
                if len(parts) >= 2:
                    self._id_to_path[parts[0].strip()] = parts[1].strip()

    def get_asset_catalog_name_by_id(self, catalog_id):
        return self._id_to_path.get(catalog_id, "StoneAge/effects")

    def get_catalog_id_by_name(self, catalog_name):
        for cid, cname in self._id_to_path.items():
            if cname == catalog_name:
                return cid
        return None


def quick_export_effect_collection(asset_collection, context=None, export_materials=True):
    """Exports ONLY `asset_collection` to `resources/effects/.../<name>.effect` without clearing the scene."""
    from . import export_game_data, utilities

    resource_root = effect_properties.resolve_resource_root(context)
    if resource_root is None:
        raise RuntimeError("Could not resolve StoneAge resources/ directory.")

    lib_name = getattr(bpy.context.scene, "asset_library_name", "")
    if not lib_name and len(bpy.context.preferences.filepaths.asset_libraries) > 0:
        lib_name = bpy.context.preferences.filepaths.asset_libraries[0].name

    logger = utilities.create_logger(
        logger_name="effect_quick_export",
        log_dirname=Path(os.path.split(__file__)[0], ".log").as_posix(),
        level="INFO",
    )
    catalog_lookup = _LightweightCatalogLookup(Path(resource_root) / "externals")
    export_mgr = export_game_data.AssetExportManager(logger, lib_name, catalog_lookup)

    asset_info = export_game_data.AssetInfo(asset_collection)
    return export_effect_collection(
        export_mgr,
        asset_collection,
        asset_info,
        export_game_data.AssetInfo,
        export_materials=export_materials,
    )


def link_effect_material_instance(mat_namepath, resource_root):
    """Links a particle `.matinst` Material from `externals/material_instances/effects/effect_materials.blend`."""
    mat_short = mat_namepath.split("/")[-1]
    existing = bpy.data.materials.get(mat_short)
    if existing is not None:
        return existing

    lib_blend = Path(resource_root) / "externals" / "material_instances" / "effects" / "effect_materials.blend"
    if not lib_blend.is_file():
        return None

    with bpy.data.libraries.load(lib_blend.as_posix(), link=True, assets_only=True) as (data_from, data_to):
        if mat_short in data_from.materials:
            data_to.materials = [mat_short]

    for m in bpy.data.materials:
        if m.name == mat_short and m.library is not None:
            return m
    return bpy.data.materials.get(mat_short)


def import_effect_json_into_collection(effect_json_path, target_collection, resource_root=None):
    """Imports emitters from a `resources/effects/*.effect` JSON file into `target_collection`."""
    if resource_root is None:
        resource_root = effect_properties.resolve_resource_root()

    data = json.loads(Path(effect_json_path).read_text(encoding="utf-8"))
    emitters = data.get("_emitter_data_create_infos", [])
    created = []

    def _resolve_mat(mat_namepath):
        if resource_root is None:
            return None
        return link_effect_material_instance(mat_namepath, resource_root)

    for idx, em_data in enumerate(emitters):
        name = em_data.get("_emitter_data_name") or f"emitter_{idx}"
        obj = effect_preview.create_emitter_object(name, target_collection)
        effect_preview.apply_emitter_dict_to_object(obj, em_data, material_resolver=_resolve_mat)
        obj.effect_emitter.preview_seed = idx + 1
        effect_preview.sync_emitter_preview(obj, rebuild_tree=False)
        created.append(obj)

    return created
