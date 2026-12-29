# rust_engine_3d_asset_manager

Blender 4.x / 5.3 Asset Browser import/export add-on for `RustEngine3D` and `StoneAge`.

## Repository Layout
- `rust_engine_3d_asset_manager/`: Installable Blender add-on package:
  - `__init__.py` — add-on registration (`bl_info`) and panels/operators
  - `export_game_data.py`, `import_game_data.py` — asset export/import pipelines
  - `effect_editor.py`, `effect_export.py`, `effect_preview.py`, `effect_properties.py` — particle/effect authoring & export
  - `scenario_editor.py`, `scenario_export.py`, `scenario_properties.py` — scenario director & timeline export
  - `asset_descriptor.py`, `unity_asset_parser.py`, `yaml_parser.py`, `utilities.py` — metadata & parsing helpers
- `rust_engine_3d_asset_manager.zip`: Distributable add-on archive (must stay synced with `rust_engine_3d_asset_manager/*.py`).
- Standalone Blender helper scripts:
  - `animation_layer.py` — animation layer utilities
  - `create_collision.py` — collision mesh helpers
  - `copy_custom_properties.py` — custom property copy utility
  - `convert_raw_heightmap_to_png.py` — RAW heightmap to PNG converter

## Export Pipeline Order & Outputs
Incremental exports run in dependency order:

`Material / Mesh -> Model -> AnimationLayer -> Scene -> GameData -> GameScene -> Scenario`

Output formats written into the game's `resources/` tree: `.gltf` + `.bin`, `.matinst`, `.model`, `.layer`, `.scene`, `.effect`, and `.data`.

## Development Notes
- Copy only modified `.py` files into `~/.config/blender/<ver>/scripts/addons/rust_engine_3d_asset_manager/` (do **not** symlink — runtime `.log/` and `config.ini` pollute git).
- After editing add-on `.py` files, regenerate `rust_engine_3d_asset_manager.zip` so it matches the package directory byte-for-byte.
