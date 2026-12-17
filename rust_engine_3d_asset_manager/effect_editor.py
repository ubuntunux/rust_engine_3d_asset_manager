from pathlib import Path

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel

from . import effect_export, effect_preview, effect_properties


def _get_emitters_in_collection(col):
    if col is None:
        return []
    out = []
    for obj in col.objects:
        ee = getattr(obj, "effect_emitter", None)
        if ee is not None and ee.is_effect_emitter:
            out.append(obj)
    return out


class RE3D_OT_effect_init_collection(Operator):
    bl_idname = "re3d.effect_init_collection"
    bl_label = "Initialize Effect Collection"
    bl_description = "Mark active collection (or create one) as a StoneAge/effects Asset Collection"
    bl_options = {"REGISTER", "UNDO"}

    effect_name: StringProperty(name="Effect Name", default="new_effect")

    def execute(self, context):
        res_root = effect_properties.resolve_resource_root(context)
        if res_root is None:
            self.report({"ERROR"}, "Could not resolve StoneAge resources/ directory.")
            return {"CANCELLED"}

        lookup = effect_export._LightweightCatalogLookup(res_root / "externals")
        cat_id = lookup.get_catalog_id_by_name("StoneAge/effects")

        col = effect_properties.find_effect_root_collection(context)
        if col is None:
            col = bpy.data.collections.new(self.effect_name)
            context.scene.collection.children.link(col)
        col.asset_mark()
        if cat_id:
            col.asset_data.catalog_id = cat_id
        self.report({"INFO"}, f"Initialized effect asset collection '{col.name}'.")
        return {"FINISHED"}


class RE3D_OT_effect_add_emitter(Operator):
    bl_idname = "re3d.effect_add_emitter"
    bl_label = "Add Emitter"
    bl_description = "Add a new RustEngine3D particle emitter with live Geometry Nodes preview"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        col = effect_properties.find_effect_root_collection(context)
        if col is None:
            col = context.scene.collection

        existing_count = len(_get_emitters_in_collection(col))
        name = f"emitter_{existing_count + 1}"
        obj = effect_preview.create_emitter_object(name, col)

        res_root = effect_properties.resolve_resource_root(context)
        if res_root is not None:
            mat = effect_export.link_effect_material_instance("effects/default", res_root)
            if mat is not None:
                obj.effect_emitter.material_instance = mat
        obj.effect_emitter.preview_seed = existing_count + 1
        effect_preview.sync_emitter_preview(obj, rebuild_tree=False)

        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({"INFO"}, f"Added emitter '{obj.name}'.")
        return {"FINISHED"}


class RE3D_OT_effect_duplicate_emitter(Operator):
    bl_idname = "re3d.effect_duplicate_emitter"
    bl_label = "Duplicate Emitter"
    bl_description = "Duplicate the active emitter with all parameters"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and getattr(obj, "effect_emitter", None) and obj.effect_emitter.is_effect_emitter

    def execute(self, context):
        src = context.active_object
        col = src.users_collection[0] if src.users_collection else context.scene.collection
        new_obj = src.copy()
        new_obj.data = src.data.copy()
        new_obj.name = f"{src.name}_copy"
        col.objects.link(new_obj)
        new_obj.effect_emitter.emitter_data_name = new_obj.name
        new_obj.effect_emitter.preview_seed = src.effect_emitter.preview_seed + 1
        effect_preview.sync_emitter_preview(new_obj, rebuild_tree=False)

        bpy.ops.object.select_all(action="DESELECT")
        new_obj.select_set(True)
        context.view_layer.objects.active = new_obj
        return {"FINISHED"}


class RE3D_OT_effect_remove_emitter(Operator):
    bl_idname = "re3d.effect_remove_emitter"
    bl_label = "Remove Emitter"
    bl_description = "Delete the active emitter object"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and getattr(obj, "effect_emitter", None) and obj.effect_emitter.is_effect_emitter

    def execute(self, context):
        obj = context.active_object
        bpy.data.objects.remove(obj, do_unlink=True)
        return {"FINISHED"}


class RE3D_OT_effect_select_emitter(Operator):
    bl_idname = "re3d.effect_select_emitter"
    bl_label = "Select Emitter"
    bl_options = {"REGISTER", "UNDO"}

    object_name: StringProperty()

    def execute(self, context):
        obj = bpy.data.objects.get(self.object_name)
        if obj is not None:
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            context.view_layer.objects.active = obj
        return {"FINISHED"}


class RE3D_OT_effect_create_local_matinst(Operator):
    bl_idname = "re3d.effect_create_local_matinst"
    bl_label = "New Local Material Instance"
    bl_description = "Create a new editable local particle .matinst material linked to effect/render_particle"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and getattr(obj, "effect_emitter", None) and obj.effect_emitter.is_effect_emitter

    def execute(self, context):
        obj = context.active_object
        ee = obj.effect_emitter
        res_root = effect_properties.resolve_resource_root(context)
        if res_root is None:
            self.report({"ERROR"}, "Could not resolve StoneAge resources/ directory.")
            return {"CANCELLED"}

        base_name = (ee.emitter_data_name or obj.name).lower()
        mat = bpy.data.materials.new(name=base_name)
        effect_preview.build_particle_material_nodes(
            mat,
            resource_root=res_root,
            tex_base="common/flat_yellow",
            tex_material="common/default_emissive",
            tex_normal="common/default_n",
            is_translucent=(ee.blend_mode != "Opaque"),
        )

        # Link base material asset effect/render_particle
        base_blend = res_root / "externals" / "materials" / "effect" / "render_particle.blend"
        if base_blend.is_file():
            with bpy.data.libraries.load(base_blend.as_posix(), link=True, assets_only=True) as (df, dt):
                if "render_particle" in df.materials:
                    dt.materials = ["render_particle"]
            base_mat = bpy.data.materials.get("render_particle")
            if base_mat is not None:
                mat.engine_base_material = base_mat

        # Mark as StoneAge/material_instances/effects asset
        mat.asset_mark()
        lookup = effect_export._LightweightCatalogLookup(res_root / "externals")
        cat_id = lookup.get_catalog_id_by_name("StoneAge/material_instances/effects")
        if cat_id:
            mat.asset_data.catalog_id = cat_id

        ee.material_instance = mat
        ee.custom_material_instance_name = ""
        effect_preview.sync_emitter_preview(obj, rebuild_tree=False)
        self.report({"INFO"}, f"Created local Material Instance '{mat.name}' (effects/{mat.name}).")
        return {"FINISHED"}


class RE3D_OT_effect_rebuild_preview(Operator):
    bl_idname = "re3d.effect_rebuild_preview"
    bl_label = "Rebuild Preview Nodes"
    bl_description = "Rebuild RE3D_ParticlePreview Geometry Nodes and re-sync all emitters"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        effect_preview.ensure_particle_preview_node_group(force_rebuild=True)
        count = 0
        for obj in bpy.data.objects:
            ee = getattr(obj, "effect_emitter", None)
            if ee is not None and ee.is_effect_emitter:
                effect_preview.sync_emitter_preview(obj, rebuild_tree=False)
                count += 1
        self.report({"INFO"}, f"Rebuilt particle preview for {count} emitter(s).")
        return {"FINISHED"}


class RE3D_OT_effect_quick_export(Operator):
    bl_idname = "re3d.effect_quick_export"
    bl_label = "Export Effect (.effect + .matinst)"
    bl_description = "Export active Effect collection to resources/effects/<name>.effect and update .matinst files"
    bl_options = {"REGISTER"}

    def execute(self, context):
        col = effect_properties.find_effect_root_collection(context)
        if col is None:
            self.report({"ERROR"}, "No Asset-marked Effect Collection found. Click 'Initialize Effect Collection' first.")
            return {"CANCELLED"}
        try:
            effect_path, mat_paths = effect_export.quick_export_effect_collection(col, context=context)
        except Exception as exc:
            self.report({"ERROR"}, f"Effect export failed: {exc}")
            return {"CANCELLED"}
        msg = f"Exported {Path(effect_path).name}"
        if mat_paths:
            msg += f" + {len(mat_paths)} .matinst"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class RE3D_OT_effect_import_json(Operator):
    bl_idname = "re3d.effect_import_json"
    bl_label = "Import .effect JSON"
    bl_description = "Import emitters from an existing resources/effects/*.effect JSON file into the active Effect collection"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.effect", options={"HIDDEN"})

    def invoke(self, context, event):
        res_root = effect_properties.resolve_resource_root(context)
        if res_root is not None:
            self.filepath = str(res_root / "effects") + "/"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        col = effect_properties.find_effect_root_collection(context)
        if col is None:
            stem = Path(self.filepath).stem
            col = bpy.data.collections.new(stem)
            context.scene.collection.children.link(col)
            col.asset_mark()
            res_root = effect_properties.resolve_resource_root(context)
            if res_root is not None:
                lookup = effect_export._LightweightCatalogLookup(res_root / "externals")
                cat_id = lookup.get_catalog_id_by_name("StoneAge/effects")
                if cat_id:
                    col.asset_data.catalog_id = cat_id

        created = effect_export.import_effect_json_into_collection(self.filepath, col)
        if created:
            bpy.ops.object.select_all(action="DESELECT")
            created[0].select_set(True)
            context.view_layer.objects.active = created[0]
        self.report({"INFO"}, f"Imported {len(created)} emitter(s) from {Path(self.filepath).name}.")
        return {"FINISHED"}


class RE3D_PT_effect_main(Panel):
    bl_label = "RustEngine3D Effect"
    bl_idname = "RE3D_PT_effect_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Effect"

    def draw(self, context):
        layout = self.layout
        col = effect_properties.find_effect_root_collection(context)

        box = layout.box()
        if col is not None:
            box.label(text=f"Effect Asset: {col.name}", icon="PARTICLES")
        else:
            box.label(text="No Effect Asset Collection", icon="ERROR")
            box.operator("re3d.effect_init_collection", icon="COLLECTION_NEW")

        row = box.row(align=True)
        row.operator("re3d.effect_quick_export", icon="EXPORT")
        row = box.row(align=True)
        row.operator("re3d.effect_rebuild_preview", icon="FILE_REFRESH")
        row.operator("re3d.effect_import_json", icon="IMPORT")

        row = box.row(align=True)
        is_playing = context.screen.is_animation_playing if context.screen else False
        row.operator(
            "screen.animation_play",
            text="Pause Preview" if is_playing else "Play Preview",
            icon="PAUSE" if is_playing else "PLAY",
        )

        # Emitters list
        em_box = layout.box()
        hdr = em_box.row(align=True)
        hdr.label(text="Emitters", icon="OUTLINER_OB_POINTCLOUD")
        hdr.operator("re3d.effect_add_emitter", text="", icon="ADD")
        hdr.operator("re3d.effect_duplicate_emitter", text="", icon="DUPLICATE")
        hdr.operator("re3d.effect_remove_emitter", text="", icon="REMOVE")

        emitters = _get_emitters_in_collection(col) if col is not None else [
            o for o in context.scene.objects if getattr(o, "effect_emitter", None) and o.effect_emitter.is_effect_emitter
        ]
        active = context.active_object
        for em in emitters:
            row = em_box.row(align=True)
            row.prop(em.effect_emitter, "enable", text="")
            op = row.operator(
                "re3d.effect_select_emitter",
                text=em.effect_emitter.emitter_data_name or em.name,
                depress=(em == active),
            )
            op.object_name = em.name


class RE3D_PT_effect_emitter_mesh_mat(Panel):
    bl_label = "Mesh & Material Instance"
    bl_idname = "RE3D_PT_effect_emitter_mesh_mat"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Effect"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and getattr(obj, "effect_emitter", None) and obj.effect_emitter.is_effect_emitter

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        ee = obj.effect_emitter

        # Mesh configuration
        box = layout.box()
        box.label(text="Particle Mesh", icon="MESH_DATA")
        box.prop(ee, "geometry_type")
        box.prop(ee, "mesh_source", expand=True)
        if ee.mesh_source == "PRIMITIVE":
            box.prop(ee, "primitive_mesh")
        else:
            box.prop(ee, "mesh_collection")
            box.prop(ee, "mesh_object")
        box.prop(ee, "custom_mesh_name", text="Path Override")

        # Material Instance configuration
        mbox = layout.box()
        mbox.label(text="Material Instance (.matinst)", icon="MATERIAL")
        mbox.prop(ee, "blend_mode")
        mbox.prop(ee, "material_instance", text="Material")
        mbox.operator("re3d.effect_create_local_matinst", icon="ADD")
        if ee.material_instance is not None:
            mat = ee.material_instance
            sub = mbox.column(align=True)
            if mat.library is not None:
                sub.label(text=f"Linked: {Path(mat.library.filepath).name}", icon="LINKED")
            else:
                sub.prop(mat, "engine_base_material", text="Base Shader")
                if mat.node_tree is not None:
                    for node in mat.node_tree.nodes:
                        if node.label and node.type == "TEX_IMAGE":
                            sub.prop(node, "image", text=node.label)
        mbox.prop(ee, "custom_material_instance_name", text="Path Override")


class RE3D_PT_effect_emitter_params(Panel):
    bl_label = "Emitter Parameters"
    bl_idname = "RE3D_PT_effect_emitter_params"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Effect"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and getattr(obj, "effect_emitter", None) and obj.effect_emitter.is_effect_emitter

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        ee = obj.effect_emitter

        # General & Timing
        box = layout.box()
        box.label(text="Timing & Counts", icon="TIME")
        box.prop(ee, "emitter_data_name")
        box.prop(ee, "enable")
        row = box.row(align=True)
        row.prop(ee, "emitter_lifetime")
        row.prop(ee, "delay")
        row = box.row(align=True)
        row.prop(ee, "max_particle_count")
        row.prop(ee, "spawn_count")
        box.prop(ee, "spawn_term")
        row = box.row(align=True)
        row.prop(ee, "particle_lifetime_min")
        row.prop(ee, "particle_lifetime_max")

        # Spawn Volume
        vbox = layout.box()
        vbox.label(text="Spawn Volume", icon="CUBE")
        vbox.prop(ee, "spawn_volume_type")
        vbox.prop(ee, "spawn_volume_info")
        vbox.prop(ee, "spawn_volume_position")
        vbox.prop(ee, "spawn_volume_rotation")
        vbox.prop(ee, "spawn_volume_scale")
        vbox.prop(ee, "show_spawn_volume")

        # Motion & Alignment
        mbox = layout.box()
        mbox.label(text="Motion & Transform (Engine Y-up)", icon="FORCE_WIND")
        mbox.prop(ee, "align_mode")
        if ee.align_mode == "VelocityAlign":
            mbox.prop(ee, "velocity_stretch")
        mbox.prop(ee, "velocity_min")
        mbox.prop(ee, "velocity_max")
        mbox.prop(ee, "force_min")
        mbox.prop(ee, "force_max")
        mbox.prop(ee, "scale_min")
        mbox.prop(ee, "scale_max")
        mbox.prop(ee, "rotation_min")
        mbox.prop(ee, "rotation_max")

        # Collision & Shading
        cbox = layout.box()
        cbox.label(text="Collision & Shading", icon="SHADING_RENDERED")
        row = cbox.row(align=True)
        row.prop(ee, "elasticity")
        row.prop(ee, "friction")
        row = cbox.row(align=True)
        row.prop(ee, "death_on_collide")
        row.prop(ee, "allow_indoor_spawn")
        row = cbox.row(align=True)
        row.prop(ee, "sub_uv_columns")
        row.prop(ee, "sub_uv_rows")
        cbox.prop(ee, "fade_alpha")

        # Preview settings
        pbox = layout.box()
        pbox.label(text="Viewport Preview", icon="HIDE_OFF")
        row = pbox.row(align=True)
        row.prop(ee, "preview_seed")
        row.prop(ee, "preview_max_particles")


_CLASSES = (
    RE3D_OT_effect_init_collection,
    RE3D_OT_effect_add_emitter,
    RE3D_OT_effect_duplicate_emitter,
    RE3D_OT_effect_remove_emitter,
    RE3D_OT_effect_select_emitter,
    RE3D_OT_effect_create_local_matinst,
    RE3D_OT_effect_rebuild_preview,
    RE3D_OT_effect_quick_export,
    RE3D_OT_effect_import_json,
    RE3D_PT_effect_main,
    RE3D_PT_effect_emitter_mesh_mat,
    RE3D_PT_effect_emitter_params,
)


def register_editor():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister_editor():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
