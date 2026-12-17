import ast
import os
from pathlib import Path
import traceback

import bpy
from bpy.props import StringProperty
from bpy.types import AddonPreferences, Panel, Operator

from . import (
    asset_descriptor,
    effect_editor,
    effect_export,
    effect_preview,
    effect_properties,
    export_game_data,
    import_game_data,
    scenario_editor,
    scenario_export,
    scenario_properties,
    utilities,
)

bl_info = {
    "name": "RustEngine3D Asset Manager",
    "author": "ubuntunux",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "File > Import/Export",
    "description": "RustEngine3D Asset import/export addon.",
    "warning": "",
    "doc_url": "https://github.com/ubuntunux/rust_engine_3d_asset_manager",
    "category": "Import-Export",
}

logger = utilities.create_logger(
    logger_name='log',
    log_dirname=Path(os.path.split(__file__)[0], '.log').as_posix(),
    level='INFO'
)
config_filepath = Path(__file__).with_name('config.ini')

def import_or_export_assets(is_import):
    window = bpy.context.window
    if window is not None:
        window.cursor_set('WAIT')
    try:
        asset_descriptor_manager = None
        if is_import:
            # AssetDescriptorManager (only needed when importing external Unity packs)
            asset_descriptor_path = bpy.context.scene.asset_descriptor_path
            asset_descriptor_manager = asset_descriptor.AssetDescriptorManager(logger, asset_descriptor_path)
            if not asset_descriptor_manager.is_valid_asset_descriptor():
                asset_descriptor_filepath = asset_descriptor_manager.create_default_asset_descriptor_file()
                utilities.open_text_file_in_blender_editor(asset_descriptor_filepath, use_fake_user=False)
                logger.info(f'edit asset descriptor file: {asset_descriptor_filepath}')
                return

        # AssetImportManager
        asset_library_name = bpy.context.scene.asset_library_name
        asset_import_manager = import_game_data.AssetImportManager(logger, asset_library_name, asset_descriptor_manager)
        if is_import:
            asset_import_manager.import_assets()
        else:
            # AssetExportManager
            asset_export_manager = export_game_data.AssetExportManager(logger, asset_library_name, asset_import_manager)
            asset_export_manager.run_export_resources()
    except:
        logger.info(traceback.format_exc())
        raise
    finally:
        if window is not None:
            window.cursor_set('DEFAULT')
    logger.info('FINISHED')
    utilities.open_text_file_in_blender_editor(logger._filepath, use_fake_user=False)


class AssetImportPanel(bpy.types.Operator):
    bl_idname = "object.asset_import_panel"
    bl_label = "import assets"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        import_or_export_assets(is_import=True)
        return {'FINISHED'}


class AssetExportPanel(bpy.types.Operator):
    bl_idname = "object.asset_export_panel"
    bl_label = "export assets"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        import_or_export_assets(is_import=False)
        return {'FINISHED'}


class AssetManagerPanel(bpy.types.Panel):
    bl_label = "RustEngine3D Asset Manager"
    bl_idname = "object.asset_manager"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Tool'
    def draw(self, context):
        column = self.layout.column()
        column.label(text='Asset Library Name')
        column.prop(context.scene, "asset_library_name", text='')
        column.label(text='Import Asset Descriptor Path')
        column.prop(context.scene, "asset_descriptor_path", text='')
        column.prop(context.scene, "export_skip_mesh_for_animations")
        if context.collection is not None:
            column.prop(context.collection, "export_mesh_mode", text='Collection Mesh Export')
        column.operator("object.asset_import_panel", text='import assets')
        column.operator("object.asset_export_panel", text='export assets')

def initialize():
    # default data
    default_asset_library_name = ''
    asset_libraries = bpy.context.preferences.filepaths.asset_libraries
    if 0 < len(asset_libraries):
        default_asset_library_name = asset_libraries[0].name

    # config file
    config = {
        'asset_library_name': default_asset_library_name,
        'asset_descriptor_path': '',
        'export_skip_mesh_for_animations': True,
    }
    if config_filepath.exists():
        loaded_config = ast.literal_eval(config_filepath.read_text())
        if isinstance(loaded_config, dict):
            config.update(loaded_config)
    else:
        config_filepath.write_text(str(config))

    # register ui
    bpy.types.Scene.asset_library_name = bpy.props.StringProperty(
        name='Asset Library Name',
        default=config['asset_library_name']
    )

    bpy.types.Scene.asset_descriptor_path = bpy.props.StringProperty(
        name='Import Asset Descriptor Path',
        description="Select a asset descriptor folder path.",
        default=config['asset_descriptor_path'],
        subtype='DIR_PATH'
    )

    bpy.types.Scene.export_skip_mesh_for_animations = bpy.props.BoolProperty(
        name='Skip Mesh for Animations',
        description="In AUTO mode, export only Armature/skins/animations when exporting animated non-base mesh assets.",
        default=bool(config.get('export_skip_mesh_for_animations', True))
    )

    bpy.types.Collection.export_mesh_mode = bpy.props.EnumProperty(
        name='Export Mesh Mode',
        description="Control whether mesh geometry is included when exporting this asset collection to glTF.",
        items=[
            ('AUTO', 'Auto', 'Include mesh for static/T-pose/base/model-referenced assets; skip mesh for animation-only assets'),
            ('INCLUDE_MESH', 'Include Mesh', 'Always include mesh geometry in glTF export'),
            ('ANIM_ONLY', 'Animation Only', 'Export armature and animations only (exclude mesh geometry)'),
        ],
        default='AUTO'
    )

def close():
    config = {
        'asset_library_name': bpy.context.scene.asset_library_name,
        'asset_descriptor_path': bpy.context.scene.asset_descriptor_path,
        'export_skip_mesh_for_animations': bpy.context.scene.export_skip_mesh_for_animations,
    }
    config_filepath.write_text(str(config))

    del bpy.types.Scene.asset_library_name
    del bpy.types.Scene.asset_descriptor_path
    del bpy.types.Scene.export_skip_mesh_for_animations
    del bpy.types.Collection.export_mesh_mode

def register():
    bpy.utils.register_class(AssetImportPanel)
    bpy.utils.register_class(AssetExportPanel)
    bpy.utils.register_class(AssetManagerPanel)
    initialize()
    scenario_properties.register_properties()
    scenario_editor.register_editor()
    effect_properties.register_properties()
    effect_editor.register_editor()

def unregister():
    effect_editor.unregister_editor()
    effect_properties.unregister_properties()
    scenario_editor.unregister_editor()
    scenario_properties.unregister_properties()
    close()
    bpy.utils.unregister_class(AssetManagerPanel)
    bpy.utils.unregister_class(AssetExportPanel)
    bpy.utils.unregister_class(AssetImportPanel)

if __name__ == "__main__":
    register()