import os
from pathlib import Path

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup


# Append-only enums (Blender stores EnumProperty by index in .blend files).
SPAWN_VOLUME_ITEMS = [
    ("Box", "Box", "Box spawn volume (info = width, height, depth, unused)"),
    ("Sphere", "Sphere", "Spherical shell spawn volume (info = inner_d, outer_d, unused, unused)"),
    ("Cone", "Cone", "Cone spawn volume (info = top_d, bottom_d, height, unused)"),
    ("Cylinder", "Cylinder", "Cylinder spawn volume (info = inner_d, outer_d, height, unused)"),
]

ALIGN_MODE_ITEMS = [
    ("None", "None", "No camera/velocity alignment; use initial rotation"),
    ("Billboard", "Billboard", "Face active camera"),
    ("VelocityAlign", "Velocity Align", "Align particle Y (Blender Z) along velocity with stretch"),
]

BLEND_MODE_ITEMS = [
    ("AlphaBlend", "Alpha Blend", "Standard translucent alpha blending"),
    ("Additive", "Additive", "Additive glowing blend"),
    ("Opaque", "Opaque", "Alpha-tested opaque particle"),
]

GEOMETRY_TYPE_ITEMS = [
    ("Mesh", "Mesh", "3D instanced mesh particle"),
    ("Decal", "Decal", "Projected decal particle"),
    ("Ribbon", "Ribbon", "Trail ribbon particle"),
    ("Beam", "Beam", "Beam particle"),
    ("Capsule", "Capsule", "Capsule particle"),
]

MESH_SOURCE_ITEMS = [
    ("PRIMITIVE", "Engine Primitive", "Use a built-in RustEngine3D primitive mesh (quad, cube, sphere, shard)"),
    ("MESH_ASSET", "Mesh Asset / Object", "Use a custom or linked mesh object / asset collection"),
]

PRIMITIVE_MESH_ITEMS = [
    ("quad", "Quad", "Built-in 2x2 vertical quad primitive"),
    ("cube", "Cube", "Built-in 1x1x1 cube primitive"),
    ("sphere", "Sphere", "Built-in low-poly UV sphere primitive (radius 0.5)"),
    ("shard", "Shard", "Built-in faceted diamond shard primitive (height 1.0)"),
]


def resolve_resource_root(context=None):
    """Resolves the StoneAge `resources/` directory from asset library preferences or current filepath."""
    ctx = context or bpy.context
    try:
        lib_name = getattr(ctx.scene, "asset_library_name", "")
        libs = ctx.preferences.filepaths.asset_libraries
        lib = libs.get(lib_name) if lib_name else (libs[0] if len(libs) > 0 else None)
        if lib and lib.path:
            ext_path = Path(os.path.normpath(lib.path))
            if ext_path.name == "externals" and ext_path.parent.exists():
                return ext_path.parent
    except Exception:
        pass

    fp = getattr(bpy.data, "filepath", "")
    if fp:
        p = Path(fp).resolve()
        for parent in p.parents:
            if parent.name == "externals" and parent.parent.exists():
                return parent.parent
            if (parent / "resources" / "externals").is_dir():
                return parent / "resources"
    return None


def find_effect_root_collection(context=None):
    """Finds the local Effect Asset Collection in the current `.blend` file."""
    ctx = context or bpy.context
    # Prefer active collection if it is an asset collection
    active_col = getattr(ctx, "collection", None)
    if active_col is not None and active_col.library is None and active_col.asset_data is not None:
        return active_col

    # Check scene root children for local asset-marked collections
    scene = getattr(ctx, "scene", None)
    if scene is not None:
        for child in scene.collection.children:
            if child.library is None and child.asset_data is not None:
                return child

    # Fallback to any local asset collection containing an effect emitter
    for col in bpy.data.collections:
        if col.library is None and col.asset_data is not None:
            for obj in col.objects:
                ee = getattr(obj, "effect_emitter", None)
                if ee is not None and ee.is_effect_emitter:
                    return col
    return None


def _on_emitter_prop_update(self, context):
    """Pushes updated emitter properties directly into the live Geometry Nodes preview modifier."""
    from . import effect_preview

    obj = getattr(self, "id_data", None)
    if isinstance(obj, bpy.types.Object) and self.is_effect_emitter:
        try:
            effect_preview.sync_emitter_preview(obj, rebuild_tree=False)
        except Exception:
            pass


def _poll_mesh_object(self, obj):
    return obj is not None and obj.type == "MESH" and not obj.name.startswith("_re3d_prim_")


class EffectEmitterProps(PropertyGroup):
    is_effect_emitter: BoolProperty(
        name="Is Effect Emitter",
        description="Marks this object as a RustEngine3D particle emitter",
        default=False,
    )
    enable: BoolProperty(
        name="Enable",
        description="Whether this emitter is active at runtime (_enable)",
        default=True,
        update=_on_emitter_prop_update,
    )
    emitter_data_name: StringProperty(
        name="Emitter Name",
        description="Engine emitter name (_emitter_data_name); defaults to object name if blank",
        default="",
    )
    emitter_lifetime: FloatProperty(
        name="Emitter Lifetime",
        description="Duration in seconds (< 0 = infinite loop, 0 = instant burst, > 0 = timed)",
        default=-1.0,
        min=-100.0,
        soft_max=60.0,
        update=_on_emitter_prop_update,
    )

    # Spawn Volume (Engine Y-up values)
    spawn_volume_type: EnumProperty(
        name="Volume Type",
        items=SPAWN_VOLUME_ITEMS,
        default="Sphere",
        update=_on_emitter_prop_update,
    )
    spawn_volume_info: FloatVectorProperty(
        name="Volume Info",
        description="Box:(W,H,D,_), Sphere:(innerD,outerD,_,_), Cone:(topD,botD,H,_), Cylinder:(innerD,outerD,H,_)",
        size=4,
        default=(0.0, 1.0, 1.0, 1.0),
        update=_on_emitter_prop_update,
    )
    spawn_volume_position: FloatVectorProperty(
        name="Volume Pos (Engine XYZ)",
        description="Spawn volume local offset in Engine Y-up coordinates",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )
    spawn_volume_rotation: FloatVectorProperty(
        name="Volume Rot (Engine XYZ)",
        description="Spawn volume local Euler rotation in radians (Engine Y-up)",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )
    spawn_volume_scale: FloatVectorProperty(
        name="Volume Scale (Engine XYZ)",
        description="Spawn volume local scale in Engine Y-up coordinates",
        size=3,
        default=(1.0, 1.0, 1.0),
        update=_on_emitter_prop_update,
    )

    # Emission Timing & Counts
    max_particle_count: IntProperty(
        name="Max Particles",
        description="Maximum simultaneous particles (_max_particle_count)",
        default=32,
        min=1,
        max=65536,
        update=_on_emitter_prop_update,
    )
    spawn_count: IntProperty(
        name="Spawn Count",
        description="Number of particles spawned per burst/interval (_spawn_count)",
        default=1,
        min=1,
        max=65536,
        update=_on_emitter_prop_update,
    )
    spawn_term: FloatProperty(
        name="Spawn Term",
        description="Seconds between spawns (0 = burst all at once) (_spawn_term)",
        default=0.1,
        min=0.0,
        soft_max=10.0,
        update=_on_emitter_prop_update,
    )
    delay: FloatProperty(
        name="Delay",
        description="Initial delay before emission starts in seconds (_delay)",
        default=0.0,
        min=0.0,
        soft_max=30.0,
        update=_on_emitter_prop_update,
    )
    particle_lifetime_min: FloatProperty(
        name="Life Min",
        description="Minimum particle lifetime in seconds (_particle_lifetime_min)",
        default=1.0,
        min=0.01,
        soft_max=30.0,
        update=_on_emitter_prop_update,
    )
    particle_lifetime_max: FloatProperty(
        name="Life Max",
        description="Maximum particle lifetime in seconds (_particle_lifetime_max)",
        default=1.5,
        min=0.01,
        soft_max=30.0,
        update=_on_emitter_prop_update,
    )

    # Rendering & Alignment
    align_mode: EnumProperty(
        name="Align Mode",
        items=ALIGN_MODE_ITEMS,
        default="VelocityAlign",
        update=_on_emitter_prop_update,
    )
    velocity_stretch: FloatProperty(
        name="Velocity Stretch",
        description="Stretch factor along velocity in VelocityAlign mode (_velocity_stretch)",
        default=1.0,
        min=0.0,
        soft_max=10.0,
        update=_on_emitter_prop_update,
    )
    blend_mode: EnumProperty(
        name="Blend Mode",
        items=BLEND_MODE_ITEMS,
        default="AlphaBlend",
        update=_on_emitter_prop_update,
    )
    geometry_type: EnumProperty(
        name="Geometry Type",
        items=GEOMETRY_TYPE_ITEMS,
        default="Mesh",
        update=_on_emitter_prop_update,
    )

    # Mesh Selection
    mesh_source: EnumProperty(
        name="Mesh Source",
        items=MESH_SOURCE_ITEMS,
        default="PRIMITIVE",
        update=_on_emitter_prop_update,
    )
    primitive_mesh: EnumProperty(
        name="Primitive Mesh",
        items=PRIMITIVE_MESH_ITEMS,
        default="shard",
        update=_on_emitter_prop_update,
    )
    mesh_object: PointerProperty(
        name="Mesh Object",
        description="Custom or linked Mesh object used for particle instancing",
        type=bpy.types.Object,
        poll=_poll_mesh_object,
        update=_on_emitter_prop_update,
    )
    mesh_collection: PointerProperty(
        name="Mesh Asset Collection",
        description="Linked Mesh Asset Collection from StoneAge/meshes/ (takes priority over Mesh Object for export path)",
        type=bpy.types.Collection,
        update=_on_emitter_prop_update,
    )
    custom_mesh_name: StringProperty(
        name="Mesh Path Override",
        description="Optional explicit engine _mesh_name override (e.g. effects/stylized_campfire_flame)",
        default="",
    )

    # Material Instance Selection
    material_instance: PointerProperty(
        name="Material Instance",
        description="Blender Material representing the engine .matinst (linked or local)",
        type=bpy.types.Material,
        update=_on_emitter_prop_update,
    )
    custom_material_instance_name: StringProperty(
        name="Material Instance Override",
        description="Optional explicit engine _material_instance_name override (e.g. effects/default)",
        default="",
    )

    # Initial Particle Ranges (Engine Y-up)
    rotation_min: FloatVectorProperty(
        name="Rotation Min (Engine rad)",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )
    rotation_max: FloatVectorProperty(
        name="Rotation Max (Engine rad)",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )
    scale_min: FloatVectorProperty(
        name="Scale Min (Engine XYZ)",
        size=3,
        default=(0.1, 0.1, 0.1),
        update=_on_emitter_prop_update,
    )
    scale_max: FloatVectorProperty(
        name="Scale Max (Engine XYZ)",
        size=3,
        default=(0.2, 0.2, 0.2),
        update=_on_emitter_prop_update,
    )
    velocity_min: FloatVectorProperty(
        name="Velocity Min (Engine XYZ)",
        size=3,
        default=(0.0, 1.0, 0.0),
        update=_on_emitter_prop_update,
    )
    velocity_max: FloatVectorProperty(
        name="Velocity Max (Engine XYZ)",
        size=3,
        default=(0.0, 2.0, 0.0),
        update=_on_emitter_prop_update,
    )
    force_min: FloatVectorProperty(
        name="Force Min (Engine XYZ)",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )
    force_max: FloatVectorProperty(
        name="Force Max (Engine XYZ)",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_emitter_prop_update,
    )

    # Collision & Shading
    elasticity: FloatProperty(
        name="Elasticity",
        default=0.0,
        min=0.0,
        max=2.0,
        update=_on_emitter_prop_update,
    )
    friction: FloatProperty(
        name="Friction",
        default=0.0,
        min=0.0,
        max=1.0,
        update=_on_emitter_prop_update,
    )
    death_on_collide: BoolProperty(
        name="Death on Collide",
        default=False,
        update=_on_emitter_prop_update,
    )
    allow_indoor_spawn: BoolProperty(
        name="Allow Indoor Spawn",
        default=True,
    )
    sub_uv_columns: IntProperty(
        name="Sub-UV Columns",
        default=1,
        min=1,
        max=255,
        update=_on_emitter_prop_update,
    )
    sub_uv_rows: IntProperty(
        name="Sub-UV Rows",
        default=1,
        min=1,
        max=255,
        update=_on_emitter_prop_update,
    )
    fade_alpha: BoolProperty(
        name="Fade Alpha",
        description="Smoothly fade particle alpha in (0..15%) and out (65..100%) over lifetime",
        default=True,
        update=_on_emitter_prop_update,
    )

    # Viewport Preview Helpers (not exported)
    preview_seed: IntProperty(
        name="Preview Seed",
        default=1,
        min=0,
        max=100000,
        update=_on_emitter_prop_update,
    )
    preview_max_particles: IntProperty(
        name="Preview Cap",
        description="Viewport particle cap for heavy emitters (0 = use full Max Particles)",
        default=500,
        min=0,
        max=65536,
        update=_on_emitter_prop_update,
    )
    show_spawn_volume: BoolProperty(
        name="Show Spawn Volume",
        description="Display wireframe gizmo of the spawn volume in viewport preview",
        default=True,
        update=_on_emitter_prop_update,
    )


def register_properties():
    bpy.utils.register_class(EffectEmitterProps)
    bpy.types.Object.effect_emitter = PointerProperty(type=EffectEmitterProps)
    bpy.types.Material.engine_base_material = PointerProperty(
        name="Engine Base Material",
        description="Base shader Material asset (e.g. effect/render_particle) used when exporting standalone/effect .matinst",
        type=bpy.types.Material,
    )


def unregister_properties():
    if hasattr(bpy.types.Material, "engine_base_material"):
        del bpy.types.Material.engine_base_material
    if hasattr(bpy.types.Object, "effect_emitter"):
        del bpy.types.Object.effect_emitter
    bpy.utils.unregister_class(EffectEmitterProps)
