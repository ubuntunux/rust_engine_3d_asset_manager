import math
from pathlib import Path

import bpy
import blf
from bpy.props import StringProperty
from bpy.types import Operator, Panel, UIList
from mathutils import Vector

from . import scenario_export, scenario_properties

PREVIEW_COLLECTION_NAME = "_scenario_preview_runtime"
HUD_DRAW_HANDLER = None


def _engine_to_blender_pos(v):
    return Vector((float(v[0]), float(v[2]), float(v[1])))


def _get_or_create_subcollection(root_col, name):
    for child in root_col.children:
        if child.name == name:
            return child
    sub = bpy.data.collections.new(name)
    root_col.children.link(sub)
    return sub


def _compute_phase_frame_ranges(director_props):
    fps = max(1.0, float(director_props.fps))
    ranges = []
    cursor = 1
    for idx, phase in enumerate(director_props.phases):
        dur = float(phase.duration) if phase.has_duration and phase.duration > 0.0 else float(phase.preview_duration)
        frame_len = max(1, int(round(dur * fps)))
        start_f = cursor
        end_f = cursor + frame_len
        ranges.append((idx, phase, start_f, end_f, dur))
        cursor = end_f
    return ranges, fps


def _find_actor_object(root_col, actor_name):
    for sub_name in ("_characters", "_player", "_props", "_markers"):
        for child in root_col.children:
            if child.name == sub_name:
                for obj in child.objects:
                    if obj.name == actor_name:
                        return obj
    return bpy.data.objects.get(actor_name)


def _clear_preview_artifacts(scene, root_col):
    # Clear old preview collection (FX gizmo proxies)
    old_col = bpy.data.collections.get(PREVIEW_COLLECTION_NAME)
    if old_col:
        for obj in list(old_col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old_col)

    # Clear VSE strips tagged by Scenario Director
    if scene.sequence_editor:
        se = scene.sequence_editor
        strips = se.strips_all if hasattr(se, "strips_all") else getattr(se, "sequences_all", [])
        seq_container = se.strips if hasattr(se, "strips") else getattr(se, "sequences", None)
        if seq_container is not None:
            for s in list(strips):
                if s.name.startswith("SCEN_"):
                    try:
                        seq_container.remove(s)
                    except Exception:
                        pass

    # Clear scenario timeline markers
    for m in list(scene.timeline_markers):
        if m.name.startswith("[P"):
            scene.timeline_markers.remove(m)


def _add_vse_sound_strip(scene, name, filepath, frame_start, volume, channel, loop_end_frame=None):
    if not filepath or not Path(filepath).is_file():
        return
    if not scene.sequence_editor:
        scene.sequence_editor_create()
    se = scene.sequence_editor
    seq_container = se.strips if hasattr(se, "strips") else getattr(se, "sequences", None)
    if seq_container is None:
        return

    cur_start = int(frame_start)
    rep = 0
    while True:
        strip_name = f"SCEN_{name}_{rep}" if rep > 0 else f"SCEN_{name}"
        try:
            strip = seq_container.new_sound(name=strip_name, filepath=filepath, channel=channel, frame_start=cur_start)
        except Exception:
            break
        strip.volume = max(0.0, float(volume))
        if hasattr(strip, "show_waveform"):
            strip.show_waveform = True
        if loop_end_frame is None:
            break
        if strip.frame_final_end >= loop_end_frame:
            strip.frame_final_end = int(loop_end_frame)
            break
        cur_start = int(strip.frame_final_end)
        rep += 1
        if rep > 24 or cur_start <= int(frame_start):
            break


def _keyframe_visibility(obj, frame, visible):
    obj.hide_viewport = not visible
    obj.hide_render = not visible
    obj.keyframe_insert(data_path="hide_viewport", frame=frame)
    obj.keyframe_insert(data_path="hide_render", frame=frame)


def _create_fx_preview_proxy(preview_col, name, fx_obj, start_f, end_f, fps):
    so = getattr(fx_obj, "scenario_object", None)
    if so is None:
        return
    if fx_obj.type == "LIGHT":
        _keyframe_visibility(fx_obj, max(1, start_f - 1), False)
        _keyframe_visibility(fx_obj, start_f, True)
        _keyframe_visibility(fx_obj, end_f, False)
        return

    if so.fx_kind == "ParticleEffect":
        fx_name = (so.effect_data_custom or "").strip() or so.effect_data_name
        meta = scenario_properties.get_effect_metadata(fx_name)
        proxy = bpy.data.objects.new(f"PRV_FX_{name}", None)
        proxy.empty_display_type = "SPHERE" if meta["volume_type"] == "Sphere" else "CUBE"
        proxy.empty_display_size = float(meta["radius"])
        proxy.location = fx_obj.matrix_world.to_translation()
        proxy.show_name = True
        preview_col.objects.link(proxy)
        life_end = end_f if meta["duration"] < 0.0 else min(end_f, start_f + max(2, int(round(meta["duration"] * fps))))
        _keyframe_visibility(proxy, max(1, start_f - 1), False)
        _keyframe_visibility(proxy, start_f, True)
        _keyframe_visibility(proxy, life_end, False)
    elif so.fx_kind in ("TeleportBeam", "EvolutionBeam"):
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=16,
            radius=float(so.beam_radius),
            depth=float(so.beam_height),
            location=fx_obj.matrix_world.to_translation() + Vector((0.0, 0.0, float(so.beam_height) * 0.5)),
        )
        proxy = bpy.context.active_object
        proxy.name = f"PRV_BEAM_{name}"
        proxy.display_type = "WIRE"
        proxy.show_name = True
        for c in list(proxy.users_collection):
            c.objects.unlink(proxy)
        preview_col.objects.link(proxy)
        _keyframe_visibility(proxy, max(1, start_f - 1), False)
        _keyframe_visibility(proxy, start_f, True)
        _keyframe_visibility(proxy, end_f, False)
    elif so.fx_kind == "Meteor":
        start_pos = so.meteor_start_marker.matrix_world.to_translation() if so.meteor_start_marker else fx_obj.matrix_world.to_translation()
        impact_pos = so.meteor_impact_marker.matrix_world.to_translation() if so.meteor_impact_marker else fx_obj.matrix_world.to_translation()
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=max(0.4, float(so.meteor_payload_scale)), location=start_pos)
        proxy = bpy.context.active_object
        proxy.name = f"PRV_METEOR_{name}"
        proxy.display_type = "WIRE"
        proxy.show_name = True
        for c in list(proxy.users_collection):
            c.objects.unlink(proxy)
        preview_col.objects.link(proxy)
        launch_f = start_f + int(round(float(so.meteor_launch_delay) * fps))
        impact_f = launch_f + max(2, int(round(float(so.meteor_flight_duration) * fps)))
        _keyframe_visibility(proxy, max(1, launch_f - 1), False)
        _keyframe_visibility(proxy, launch_f, True)
        proxy.location = start_pos
        proxy.keyframe_insert(data_path="location", frame=launch_f)
        proxy.location = impact_pos
        proxy.keyframe_insert(data_path="location", frame=impact_f)
        _keyframe_visibility(proxy, impact_f + int(round(0.8 * fps)), False)


def sync_timeline_preview(context, root_col):
    """Builds live Blender Timeline preview: phase camera markers, audio VSE/speaker strips, actor/FX animation."""
    scene = context.scene
    director = root_col.scenario_director
    if not director.enabled:
        return

    scenario_properties.refresh_resource_catalog_cache(force=False)
    _clear_preview_artifacts(scene, root_col)

    ranges, fps = _compute_phase_frame_ranges(director)
    scene.render.fps = int(round(fps))
    scene.use_audio_scrub = True
    if not ranges:
        return

    scene.frame_start = 1
    scene.frame_end = ranges[-1][3]

    preview_col = bpy.data.collections.new(PREVIEW_COLLECTION_NAME)
    scene.collection.children.link(preview_col)

    fx_col = next((c for c in root_col.children if c.name == "_fx"), None)
    audio_col = next((c for c in root_col.children if c.name == "_audio"), None)
    audio_channel_cursor = 1

    # Sync 3D Speaker objects with actual .ogg/.wav files so Blender plays real 3D sound
    if audio_col:
        for obj in audio_col.objects:
            if obj.type == "SPEAKER" and getattr(obj, "scenario_object", None):
                bank = (obj.scenario_object.audio_bank_custom or "").strip() or obj.scenario_object.audio_bank
                snd_path = scenario_properties.get_sound_bank_filepath(bank)
                if snd_path:
                    try:
                        obj.data.sound = bpy.data.sounds.load(snd_path, check_existing=True)
                    except Exception:
                        pass

    for idx, phase, start_f, end_f, dur in ranges:
        marker = scene.timeline_markers.new(name=f"[P{idx + 1}] {phase.phase_id}", frame=start_f)

        # Active spawns (FX / Lights / Looping Audio)
        for sp in phase.active_spawns:
            if sp.kind == "AudioLoop":
                bank = (sp.audio_bank_custom or "").strip() or sp.audio_bank
                snd_path = scenario_properties.get_sound_bank_filepath(bank)
                if snd_path:
                    _add_vse_sound_strip(
                        scene,
                        f"P{idx + 1}_{sp.template_name}",
                        snd_path,
                        start_f,
                        sp.volume,
                        audio_channel_cursor,
                        loop_end_frame=end_f,
                    )
                    audio_channel_cursor = min(30, audio_channel_cursor + 1)
            elif sp.kind in ("Fx", "Light") and fx_col:
                fx_obj = fx_col.objects.get(sp.template_name)
                if fx_obj:
                    _create_fx_preview_proxy(preview_col, f"P{idx + 1}_{sp.template_name}", fx_obj, start_f, end_f, fps)

        # Tracks (Camera binding, ActorPath / ActorMove preview keyframes)
        bound_cam = None
        for tr in phase.tracks:
            if tr.kind == "Camera":
                if tr.camera_object and tr.camera_object.type == "CAMERA":
                    bound_cam = tr.camera_object
                else:
                    cam_data = bpy.data.cameras.new(f"PRV_CAM_{phase.phase_id}")
                    cam_obj = bpy.data.objects.new(f"PRV_CAM_{phase.phase_id}", cam_data)
                    preview_col.objects.link(cam_obj)
                    if tr.pos_mode == "Fixed":
                        cam_obj.location = _engine_to_blender_pos(tr.pos_fixed)
                    elif tr.pos_mode == "Marker" and tr.pos_marker:
                        cam_obj.location = tr.pos_marker.matrix_world.to_translation()
                    elif tr.pos_mode == "Lerp":
                        p0 = tr.pos_marker.matrix_world.to_translation() if tr.pos_marker else _engine_to_blender_pos(tr.pos_fixed)
                        p1 = tr.pos_to_marker.matrix_world.to_translation() if tr.pos_to_marker else _engine_to_blender_pos(tr.pos_to_fixed)
                        cam_obj.location = p0
                        cam_obj.keyframe_insert(data_path="location", frame=start_f)
                        cam_obj.location = p1
                        cam_obj.keyframe_insert(data_path="location", frame=end_f)
                    elif tr.pos_mode == "Path" and tr.pos_path:
                        con = cam_obj.constraints.new("FOLLOW_PATH")
                        con.target = tr.pos_path
                        con.use_fixed_location = True
                        con.offset_factor = 0.0
                        con.keyframe_insert(data_path="offset_factor", frame=start_f)
                        con.offset_factor = 1.0
                        con.keyframe_insert(data_path="offset_factor", frame=end_f)
                    if tr.rot_mode == "FixedEuler":
                        # Invert export conversion: engine (x,y,z) -> blender euler
                        cam_obj.rotation_euler = (
                            math.radians(90.0) - float(tr.rot_fixed[0]),
                            -float(tr.rot_fixed[2]),
                            -float(tr.rot_fixed[1]),
                        )
                    elif tr.rot_mode in ("LookAtFixed", "LookAtLerp"):
                        look_empty = bpy.data.objects.new(f"PRV_LOOK_{phase.phase_id}", None)
                        preview_col.objects.link(look_empty)
                        l0 = tr.look_target_obj.matrix_world.to_translation() if tr.look_target_obj else _engine_to_blender_pos(tr.look_fixed)
                        look_empty.location = l0
                        if tr.rot_mode == "LookAtLerp":
                            l1 = tr.look_target_to_obj.matrix_world.to_translation() if tr.look_target_to_obj else _engine_to_blender_pos(tr.look_to_fixed)
                            look_empty.keyframe_insert(data_path="location", frame=start_f)
                            look_empty.location = l1
                            look_empty.keyframe_insert(data_path="location", frame=end_f)
                        con = cam_obj.constraints.new("TRACK_TO")
                        con.target = look_empty
                        con.track_axis = "TRACK_NEGATIVE_Z"
                        con.up_axis = "UP_Y"
                    bound_cam = cam_obj
            elif tr.kind == "ActorMove" and tr.target_actor:
                actor_obj = _find_actor_object(root_col, tr.target_actor)
                if actor_obj:
                    t_start = start_f + int(round(float(tr.start_sec) * fps))
                    t_end = start_f + int(round(float(tr.end_sec) * fps)) if tr.use_end_sec else end_f
                    dest_loc = None
                    if tr.move_target_mode == "Marker" and tr.dest_marker:
                        dest_loc = tr.dest_marker.matrix_world.to_translation()
                    elif tr.move_target_mode == "Position":
                        dest_loc = _engine_to_blender_pos(tr.dest_position)
                    elif tr.move_target_mode == "Actor" and tr.dest_actor_name:
                        other = _find_actor_object(root_col, tr.dest_actor_name)
                        if other:
                            dest_loc = other.matrix_world.to_translation()
                    if dest_loc is not None:
                        actor_obj.keyframe_insert(data_path="location", frame=t_start)
                        actor_obj.location = dest_loc
                        actor_obj.keyframe_insert(data_path="location", frame=max(t_start + 1, t_end))

        if bound_cam:
            marker.camera = bound_cam
            if idx == 0:
                scene.camera = bound_cam

        # Timed Events (Audio VSE strips, FX proxies, visibility)
        for ev_idx, ev in enumerate(phase.events):
            ev_frame = start_f + int(round(float(ev.at_sec) * fps))
            if ev.op == "PlayAudio":
                bank = (ev.audio_bank_custom or "").strip() or ev.audio_bank
                snd_path = scenario_properties.get_sound_bank_filepath(bank)
                if snd_path:
                    _add_vse_sound_strip(
                        scene,
                        f"P{idx + 1}_E{ev_idx}_{bank.replace('/', '_')}",
                        snd_path,
                        ev_frame,
                        ev.audio_volume,
                        audio_channel_cursor,
                        loop_end_frame=end_f if ev.audio_loop else None,
                    )
                    audio_channel_cursor = min(30, audio_channel_cursor + 1)
            elif ev.op == "PlayAudio3D" and audio_col:
                sp_obj = audio_col.objects.get(ev.template_name)
                if sp_obj and getattr(sp_obj, "scenario_object", None):
                    bank = (sp_obj.scenario_object.audio_bank_custom or "").strip() or sp_obj.scenario_object.audio_bank
                    snd_path = scenario_properties.get_sound_bank_filepath(bank)
                    if snd_path:
                        _add_vse_sound_strip(
                            scene,
                            f"P{idx + 1}_3D_{ev.template_name}",
                            snd_path,
                            ev_frame,
                            sp_obj.scenario_object.audio_volume,
                            audio_channel_cursor,
                            loop_end_frame=end_f if sp_obj.scenario_object.audio_loop else None,
                        )
                        audio_channel_cursor = min(30, audio_channel_cursor + 1)
            elif ev.op in ("SpawnFx", "SpawnLight") and fx_col:
                fx_obj = fx_col.objects.get(ev.template_name)
                if fx_obj:
                    _create_fx_preview_proxy(preview_col, f"P{idx + 1}_E{ev_idx}_{ev.template_name}", fx_obj, ev_frame, end_f, fps)


def _draw_scenario_hud():
    col = scenario_properties.find_scenario_collection(bpy.context)
    if col is None or not col.scenario_director.enabled:
        return
    director = col.scenario_director
    ranges, fps = _compute_phase_frame_ranges(director)
    frame = bpy.context.scene.frame_current
    active = None
    for entry in ranges:
        if entry[2] <= frame < entry[3]:
            active = entry
            break
    if active is None and ranges:
        active = ranges[-1]
    if active is None:
        return

    idx, phase, start_f, end_f, dur = active
    local_sec = max(0.0, (frame - start_f) / fps)
    font_id = 0
    blf.size(font_id, 16)
    blf.color(font_id, 1.0, 0.92, 0.55, 1.0)
    blf.position(font_id, 24, 52, 0)
    blf.draw(font_id, f"Scenario [{col.name}] | Phase {idx + 1}: {phase.phase_id} | t={local_sec:.2f}s / {dur:.2f}s")

    # Show active acting / bubble cues within +/- 1.8s
    cues = []
    for ev in phase.events:
        if ev.at_sec <= local_sec <= ev.at_sec + max(1.0, ev.duration_sec):
            if ev.op == "ShowBubble":
                icons = "+".join(i.split("/")[-1] for i in (ev.emoji_1, ev.emoji_2, ev.emoji_3) if i)
                cues.append(f"[{ev.targets_csv}] Bubble({icons})")
            elif ev.op == "SetAction":
                cues.append(f"[{ev.targets_csv}] Action:{ev.action_state}")
            elif ev.op == "SetFace":
                cues.append(f"[{ev.targets_csv}] Face:{ev.face_expression}")
            elif ev.op in ("PlayAudio", "PlayAudio3D"):
                b = ev.audio_bank_custom or ev.audio_bank or ev.template_name
                cues.append(f"Audio:{b}")
    if cues:
        blf.size(font_id, 14)
        blf.color(font_id, 0.78, 0.95, 1.0, 1.0)
        blf.position(font_id, 24, 30, 0)
        blf.draw(font_id, " | ".join(cues[:4]))


# --- Operators ---


class SCENARIO_OT_init_new(Operator):
    bl_idname = "scenario_director.init_new"
    bl_label = "Initialize New Scenario"
    bl_description = "Create a Scenario Asset Collection with standard sub-collections and catalog UUID"
    bl_options = {"REGISTER", "UNDO"}

    scenario_name: StringProperty(name="Scenario Name", default="new_scenario")

    def invoke(self, context, event):
        if bpy.data.filepath:
            self.scenario_name = Path(bpy.data.filepath).stem
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        name = self.scenario_name.strip() or "new_scenario"
        col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
        if col.name not in context.scene.collection.children:
            context.scene.collection.children.link(col)
        col.asset_mark()
        col.asset_data.catalog_id = scenario_properties.SCENARIO_CATALOG_UUID
        for sub_name in ("_game_scenes", "_characters", "_props", "_items", "_player", "_scene", "_markers", "_paths", "_cameras", "_fx", "_audio"):
            _get_or_create_subcollection(col, sub_name)
        col.scenario_director.enabled = True
        if len(col.scenario_director.phases) == 0:
            p = col.scenario_director.phases.add()
            p.phase_id = "Phase_01"
            p.duration = 4.0
        self.report({"INFO"}, f"Initialized Scenario Asset Collection '{name}'")
        return {"FINISHED"}


class SCENARIO_OT_refresh_catalog(Operator):
    bl_idname = "scenario_director.refresh_catalog"
    bl_label = "Refresh Resources"
    bl_description = "Re-scan resources/sound_banks, resources/effects, and game_scenes"

    def execute(self, context):
        root = scenario_properties.refresh_resource_catalog_cache(force=True)
        self.report({"INFO"}, f"Refreshed resource catalog from {root}")
        return {"FINISHED"}


class SCENARIO_OT_sync_preview(Operator):
    bl_idname = "scenario_director.sync_preview"
    bl_label = "Sync Timeline Preview"
    bl_description = "Build Blender Timeline markers, camera cuts, audio strips, FX proxies, and actor blocking"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        if col is None:
            self.report({"ERROR"}, "No Scenario Asset Collection found.")
            return {"CANCELLED"}
        sync_timeline_preview(context, col)
        self.report({"INFO"}, f"Synced timeline preview for '{col.name}'")
        return {"FINISHED"}


class SCENARIO_OT_toggle_hud(Operator):
    bl_idname = "scenario_director.toggle_hud"
    bl_label = "Toggle Viewport HUD"
    bl_description = "Toggle 3D Viewport overlay showing active scenario phase and acting cues"

    def execute(self, context):
        global HUD_DRAW_HANDLER
        if HUD_DRAW_HANDLER is None:
            HUD_DRAW_HANDLER = bpy.types.SpaceView3D.draw_handler_add(_draw_scenario_hud, (), "WINDOW", "POST_PIXEL")
            self.report({"INFO"}, "Scenario Viewport HUD enabled")
        else:
            bpy.types.SpaceView3D.draw_handler_remove(HUD_DRAW_HANDLER, "WINDOW")
            HUD_DRAW_HANDLER = None
            self.report({"INFO"}, "Scenario Viewport HUD disabled")
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
        return {"FINISHED"}


class SCENARIO_OT_quick_export(Operator):
    bl_idname = "scenario_director.quick_export"
    bl_label = "Quick Export (.data)"
    bl_description = "Export active Scenario Asset Collection directly to resources/game_data/scenario/*.data"

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        if col is None:
            self.report({"ERROR"}, "No Scenario Asset Collection found.")
            return {"CANCELLED"}
        try:
            out_path = scenario_export.quick_export_scenario_collection(col, context)
            self.report({"INFO"}, f"Exported scenario data: {out_path}")
        except Exception as exc:
            self.report({"ERROR"}, f"Scenario export failed: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


class SCENARIO_OT_add_helper_object(Operator):
    bl_idname = "scenario_director.add_helper_object"
    bl_label = "Add Helper Object"
    bl_options = {"REGISTER", "UNDO"}

    helper_type: StringProperty(default="MARKER")

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        if col is None:
            self.report({"ERROR"}, "Initialize or open a Scenario Collection first.")
            return {"CANCELLED"}
        cursor = context.scene.cursor.location.copy()
        if self.helper_type == "MARKER":
            sub = _get_or_create_subcollection(col, "_markers")
            obj = bpy.data.objects.new("marker_01", None)
            obj.empty_display_type = "ARROWS"
            obj.location = cursor
            sub.objects.link(obj)
        elif self.helper_type == "PATH":
            sub = _get_or_create_subcollection(col, "_paths")
            curve_data = bpy.data.curves.new("path_01", type="CURVE")
            curve_data.dimensions = "3D"
            spline = curve_data.splines.new("BEZIER")
            spline.bezier_points.add(1)
            spline.bezier_points[0].co = (0.0, 0.0, 0.0)
            spline.bezier_points[1].co = (0.0, 5.0, 0.0)
            for p in spline.bezier_points:
                p.handle_left_type = "AUTO"
                p.handle_right_type = "AUTO"
            obj = bpy.data.objects.new("path_01", curve_data)
            obj.location = cursor
            sub.objects.link(obj)
        elif self.helper_type == "FX":
            sub = _get_or_create_subcollection(col, "_fx")
            obj = bpy.data.objects.new("fx_01", None)
            obj.empty_display_type = "SPHERE"
            obj.location = cursor
            obj.scenario_object.fx_kind = "ParticleEffect"
            sub.objects.link(obj)
        elif self.helper_type == "LIGHT":
            sub = _get_or_create_subcollection(col, "_fx")
            ldata = bpy.data.lights.new("light_01", type="POINT")
            ldata.shadow_soft_size = 8.0
            ldata.energy = 3.0
            obj = bpy.data.objects.new("light_01", ldata)
            obj.location = cursor
            sub.objects.link(obj)
        elif self.helper_type == "SPEAKER":
            sub = _get_or_create_subcollection(col, "_audio")
            sdata = bpy.data.speakers.new("audio_3d_01")
            sdata.distance_reference = 4.0
            sdata.distance_max = 45.0
            obj = bpy.data.objects.new("audio_3d_01", sdata)
            obj.location = cursor
            sub.objects.link(obj)
        else:
            return {"CANCELLED"}
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {"FINISHED"}


class SCENARIO_OT_phase_action(Operator):
    bl_idname = "scenario_director.phase_action"
    bl_label = "Phase Action"
    bl_options = {"REGISTER", "UNDO"}
    action: StringProperty(default="ADD")

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        if col is None:
            return {"CANCELLED"}
        d = col.scenario_director
        idx = d.active_phase_index
        if self.action == "ADD":
            p = d.phases.add()
            p.phase_id = f"Phase_{len(d.phases):02d}"
            d.active_phase_index = len(d.phases) - 1
        elif self.action == "REMOVE" and 0 <= idx < len(d.phases):
            d.phases.remove(idx)
            d.active_phase_index = max(0, idx - 1)
        elif self.action == "UP" and idx > 0:
            d.phases.move(idx, idx - 1)
            d.active_phase_index = idx - 1
        elif self.action == "DOWN" and idx + 1 < len(d.phases):
            d.phases.move(idx, idx + 1)
            d.active_phase_index = idx + 1
        return {"FINISHED"}


class SCENARIO_OT_subitem_action(Operator):
    bl_idname = "scenario_director.subitem_action"
    bl_label = "Track/Event/Spawn Action"
    bl_options = {"REGISTER", "UNDO"}
    list_kind: StringProperty(default="EVENT")
    action: StringProperty(default="ADD")

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        if col is None:
            return {"CANCELLED"}
        d = col.scenario_director
        if not (0 <= d.active_phase_index < len(d.phases)):
            return {"CANCELLED"}
        phase = d.phases[d.active_phase_index]
        if self.list_kind == "SPAWN":
            coll, idx_attr = phase.active_spawns, "active_spawn_index"
        elif self.list_kind == "TRACK":
            coll, idx_attr = phase.tracks, "active_track_index"
        else:
            coll, idx_attr = phase.events, "active_event_index"

        idx = getattr(phase, idx_attr)
        if self.action == "ADD":
            coll.add()
            setattr(phase, idx_attr, len(coll) - 1)
        elif self.action == "REMOVE" and 0 <= idx < len(coll):
            coll.remove(idx)
            setattr(phase, idx_attr, max(0, idx - 1))
        elif self.action == "USE_FRAME" and self.list_kind == "EVENT" and 0 <= idx < len(coll):
            ranges, fps = _compute_phase_frame_ranges(d)
            if d.active_phase_index < len(ranges):
                start_f = ranges[d.active_phase_index][2]
                coll[idx].at_sec = max(0.0, (context.scene.frame_current - start_f) / fps)
        return {"FINISHED"}


# --- UILists & Panels ---


class SCENARIO_UL_phases(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        dur_txt = f"{item.duration:.1f}s" if item.has_duration else item.end_condition
        layout.label(text=f"{item.phase_id}  ({dur_txt})", icon="TIME")


class SCENARIO_UL_tracks(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        detail = item.target_actor if item.kind in ("ActorMove", "ActorPath") else item.pos_mode
        layout.label(text=f"[{item.kind}] {detail}", icon="ANIM")


class SCENARIO_UL_events(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        target = item.audio_bank_custom or item.audio_bank or item.template_name or item.targets_csv
        layout.label(text=f"{item.at_sec:.2f}s | {item.op} {target}", icon="KEYFRAME")


class SCENARIO_PT_director(Panel):
    bl_label = "Scenario Director"
    bl_idname = "SCENARIO_PT_director"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Scenario"

    def draw(self, context):
        layout = self.layout
        col = scenario_properties.find_scenario_collection(context)

        top = layout.row(align=True)
        top.operator("scenario_director.init_new", text="New Scenario", icon="ADD")
        top.operator("scenario_director.refresh_catalog", text="", icon="FILE_REFRESH")

        if col is None:
            layout.label(text="No Scenario Collection found.", icon="INFO")
            return

        d = col.scenario_director
        layout.label(text=f"Active Collection: {col.name}", icon="OUTLINER_COLLECTION")
        layout.prop(d, "enabled")
        if not d.enabled:
            return

        act = layout.row(align=True)
        act.operator("scenario_director.quick_export", text="Quick Export (.data)", icon="EXPORT")
        act.operator("scenario_director.sync_preview", text="Sync Timeline", icon="PLAY")
        layout.operator("scenario_director.toggle_hud", text="Toggle Viewport HUD", icon="INFO")

        # Quick add 3D helper objects
        box_add = layout.box()
        box_add.label(text="Add 3D Scenario Objects")
        r1 = box_add.row(align=True)
        r1.operator("scenario_director.add_helper_object", text="+ Marker").helper_type = "MARKER"
        r1.operator("scenario_director.add_helper_object", text="+ Curve").helper_type = "PATH"
        r1.operator("scenario_director.add_helper_object", text="+ FX").helper_type = "FX"
        r2 = box_add.row(align=True)
        r2.operator("scenario_director.add_helper_object", text="+ Light").helper_type = "LIGHT"
        r2.operator("scenario_director.add_helper_object", text="+ 3D Audio").helper_type = "SPEAKER"

        # Settings
        box_cfg = layout.box()
        box_cfg.prop(d, "play_scenario_mode")
        box_cfg.prop(d, "fps")
        box_cfg.prop(d, "next_scenario_on_end")
        box_cfg.prop(d, "restore_player_on_end")

        # Phases
        layout.label(text="Phases")
        row = layout.row()
        row.template_list("SCENARIO_UL_phases", "", d, "phases", d, "active_phase_index", rows=4)
        col_btn = row.column(align=True)
        col_btn.operator("scenario_director.phase_action", text="", icon="ADD").action = "ADD"
        col_btn.operator("scenario_director.phase_action", text="", icon="REMOVE").action = "REMOVE"
        col_btn.operator("scenario_director.phase_action", text="", icon="TRIA_UP").action = "UP"
        col_btn.operator("scenario_director.phase_action", text="", icon="TRIA_DOWN").action = "DOWN"

        if not (0 <= d.active_phase_index < len(d.phases)):
            return

        phase = d.phases[d.active_phase_index]
        pbox = layout.box()
        pbox.prop(phase, "phase_id")
        pbox.prop(phase, "stage")
        pbox.prop(phase, "end_condition")
        pbox.prop(phase, "has_duration")
        if phase.has_duration:
            pbox.prop(phase, "duration")
        else:
            pbox.prop(phase, "preview_duration")
        pbox.prop(phase, "next_phase")
        pbox.prop(phase, "fade_in_auto")
        pbox.prop(phase, "hide_player_mode")

        # Tracks
        tbox = layout.box()
        tbox.label(text="Tracks (Camera / Move / Path / TOD / Beam)")
        trow = tbox.row()
        trow.template_list("SCENARIO_UL_tracks", "", phase, "tracks", phase, "active_track_index", rows=3)
        tbtn = trow.column(align=True)
        op_add = tbtn.operator("scenario_director.subitem_action", text="", icon="ADD")
        op_add.list_kind, op_add.action = "TRACK", "ADD"
        op_rem = tbtn.operator("scenario_director.subitem_action", text="", icon="REMOVE")
        op_rem.list_kind, op_rem.action = "TRACK", "REMOVE"

        if 0 <= phase.active_track_index < len(phase.tracks):
            tr = phase.tracks[phase.active_track_index]
            tbox.prop(tr, "kind")
            if tr.kind == "Camera":
                tbox.prop(tr, "camera_object")
                tbox.prop(tr, "pos_mode")
                if tr.pos_mode == "Path":
                    tbox.prop(tr, "pos_path")
                elif tr.pos_mode in ("Marker", "Lerp"):
                    tbox.prop(tr, "pos_marker")
                    if tr.pos_mode == "Lerp":
                        tbox.prop(tr, "pos_to_marker")
                else:
                    tbox.prop(tr, "pos_fixed")
                tbox.prop(tr, "rot_mode")
                if tr.rot_mode == "FixedEuler":
                    tbox.prop(tr, "rot_fixed")
                elif tr.rot_mode in ("LookAtFixed", "LookAtLerp"):
                    tbox.prop(tr, "look_target_obj")
                    if tr.rot_mode == "LookAtLerp":
                        tbox.prop(tr, "look_target_to_obj")
                elif tr.rot_mode == "LookAtActor":
                    tbox.prop(tr, "look_actor")
                tbox.prop(tr, "ease")
            elif tr.kind == "ActorMove":
                tbox.prop(tr, "target_actor")
                tbox.prop(tr, "move_target_mode")
                if tr.move_target_mode == "Marker":
                    tbox.prop(tr, "dest_marker")
                elif tr.move_target_mode == "Prop":
                    tbox.prop(tr, "dest_prop_name")
                elif tr.move_target_mode in ("Actor", "ActorInitialPos"):
                    tbox.prop(tr, "dest_actor_name")
                else:
                    tbox.prop(tr, "dest_position")
                tbox.prop(tr, "move_style")
                tbox.prop(tr, "move_speed")
                tbox.prop(tr, "move_run")
                tbox.prop(tr, "arrival_radius")
                tbox.prop(tr, "start_sec")
                tbox.prop(tr, "clear_flying_on_arrive")
                tbox.prop(tr, "hide_on_arrive")
                tbox.prop(tr, "despawn_on_arrive")
            elif tr.kind == "ActorPath":
                tbox.prop(tr, "target_actor")
                tbox.prop(tr, "pos_path")
                tbox.prop(tr, "ease")
                tbox.prop(tr, "hover_amp")
                tbox.prop(tr, "spin_yaw_speed")
            elif tr.kind == "TimeOfDay":
                tbox.prop(tr, "tod_from")
                tbox.prop(tr, "tod_to")
                tbox.prop(tr, "tod_wrap_midnight")
            elif tr.kind == "BeamEnvelope":
                tbox.prop(tr, "beam_templates_csv")
                tbox.prop(tr, "beam_fade_out")
            elif tr.kind == "ActorBlinkSwap":
                tbox.prop(tr, "blink_from_actor")
                tbox.prop(tr, "blink_to_actor")

        # Timed Events
        ebox = layout.box()
        ebox.label(text="Timed Events (Spawn / FX / Audio / Acting)")
        erow = ebox.row()
        erow.template_list("SCENARIO_UL_events", "", phase, "events", phase, "active_event_index", rows=4)
        ebtn = erow.column(align=True)
        op_add = ebtn.operator("scenario_director.subitem_action", text="", icon="ADD")
        op_add.list_kind, op_add.action = "EVENT", "ADD"
        op_rem = ebtn.operator("scenario_director.subitem_action", text="", icon="REMOVE")
        op_rem.list_kind, op_rem.action = "EVENT", "REMOVE"

        if 0 <= phase.active_event_index < len(phase.events):
            ev = phase.events[phase.active_event_index]
            t_row = ebox.row(align=True)
            t_row.prop(ev, "at_sec")
            op_f = t_row.operator("scenario_director.subitem_action", text="Use Frame", icon="TIME")
            op_f.list_kind, op_f.action = "EVENT", "USE_FRAME"
            ebox.prop(ev, "op")
            if ev.op in ("PlayAudio",):
                ebox.prop(ev, "audio_bank")
                ebox.prop(ev, "audio_bank_custom")
                ebox.prop(ev, "audio_channel_id")
                ebox.prop(ev, "audio_loop")
                ebox.prop(ev, "audio_volume")
            elif ev.op in ("PlayAudio3D", "StopAudio"):
                if ev.op == "PlayAudio3D":
                    ebox.prop(ev, "template_name")
                ebox.prop(ev, "audio_channel_id")
            elif ev.op in ("SpawnActor", "DespawnActor", "SpawnProp", "DespawnProp", "SpawnItem", "SpawnFx", "StopFx", "SpawnLight", "RemoveLight"):
                ebox.prop(ev, "template_name")
                if ev.op == "SpawnActor":
                    ebox.prop(ev, "marker_obj")
            elif ev.op == "ShowBubble":
                ebox.prop(ev, "targets_csv", text="Target Actor")
                ebox.prop(ev, "emoji_1")
                ebox.prop(ev, "emoji_2")
                ebox.prop(ev, "emoji_3")
                ebox.prop(ev, "duration_sec")
            elif ev.op == "SetAction":
                ebox.prop(ev, "targets_csv")
                ebox.prop(ev, "action_state")
                ebox.prop(ev, "stop_move")
            elif ev.op == "SetFace":
                ebox.prop(ev, "targets_csv")
                ebox.prop(ev, "face_expression")
                ebox.prop(ev, "duration_sec")
            elif ev.op in ("SetVisible", "SetPlayerActive"):
                if ev.op == "SetVisible":
                    ebox.prop(ev, "targets_csv")
                ebox.prop(ev, "bool_value")
            elif ev.op == "SetTimeOfDay":
                ebox.prop(ev, "hour")
            elif ev.op == "RequestStage":
                ebox.prop(ev, "stage_name")


class SCENARIO_PT_object_inspector(Panel):
    bl_label = "Scenario Object"
    bl_idname = "SCENARIO_PT_object_inspector"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Scenario"
    bl_parent_id = "SCENARIO_PT_director"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        if obj is None or not hasattr(obj, "scenario_object"):
            layout.label(text="Select an object to edit spawn/FX/audio settings.")
            return
        so = obj.scenario_object
        col_names = {c.name for c in obj.users_collection}

        layout.label(text=f"Object: {obj.name} ({obj.type})")
        if "_fx" in col_names:
            if obj.type == "LIGHT":
                layout.label(text="Dynamic PointLight Template", icon="LIGHT_POINT")
                layout.prop(obj.data, "color")
                layout.prop(obj.data, "energy")
                layout.prop(obj.data, "shadow_soft_size", text="Radius")
            else:
                layout.prop(so, "fx_kind")
                if so.fx_kind == "ParticleEffect":
                    layout.prop(so, "effect_data_name")
                    layout.prop(so, "effect_data_custom")
                    layout.prop(so, "snap_ground")
                elif so.fx_kind == "TeleportBeam":
                    layout.prop(so, "beam_direction")
                    layout.prop(so, "beam_target_actor")
                    layout.prop(so, "beam_height_to_actor")
                    layout.prop(so, "beam_radius")
                    layout.prop(so, "beam_height")
                    layout.prop(so, "beam_phase_offset")
                elif so.fx_kind == "EvolutionBeam":
                    layout.prop(so, "beam_prop_ref")
                    layout.prop(so, "beam_radius")
                    layout.prop(so, "beam_height")
                    layout.prop(so, "beam_phase_offset")
                elif so.fx_kind == "Meteor":
                    layout.prop(so, "meteor_kind")
                    layout.prop(so, "meteor_start_marker")
                    layout.prop(so, "meteor_impact_marker")
                    layout.prop(so, "meteor_launch_delay")
                    layout.prop(so, "meteor_flight_duration")
                    layout.prop(so, "meteor_spawn_prop_template")
                    layout.prop(so, "meteor_impact_audio_bank")
        elif "_audio" in col_names or obj.type == "SPEAKER":
            layout.prop(so, "audio_bank")
            layout.prop(so, "audio_bank_custom")
            layout.prop(so, "audio_actor_ref")
            layout.prop(so, "audio_loop")
            if obj.type == "SPEAKER":
                layout.prop(obj.data, "volume")
                layout.prop(obj.data, "distance_reference", text="Min Dist")
                layout.prop(obj.data, "distance_max", text="Max Dist")
            else:
                layout.prop(so, "audio_volume")
                layout.prop(so, "audio_min_distance")
                layout.prop(so, "audio_max_distance")
        elif "_markers" in col_names:
            layout.prop(so, "snap_ground")
            layout.prop(so, "marker_prop_ref")
            layout.prop(so, "marker_offset")
        else:
            layout.prop(so, "spawn_mode")
            if so.spawn_mode == "BY_EVENT":
                layout.prop(so, "snap_ground")
                layout.prop(so, "invincible")
                layout.prop(so, "flying")
                layout.prop(so, "ai_isolated")
                layout.prop(so, "initial_visible")
                layout.prop(so, "cleanup_policy")


EDITOR_CLASSES = (
    SCENARIO_OT_init_new,
    SCENARIO_OT_refresh_catalog,
    SCENARIO_OT_sync_preview,
    SCENARIO_OT_toggle_hud,
    SCENARIO_OT_quick_export,
    SCENARIO_OT_add_helper_object,
    SCENARIO_OT_phase_action,
    SCENARIO_OT_subitem_action,
    SCENARIO_UL_phases,
    SCENARIO_UL_tracks,
    SCENARIO_UL_events,
    SCENARIO_PT_director,
    SCENARIO_PT_object_inspector,
)


def register_editor():
    for cls in EDITOR_CLASSES:
        bpy.utils.register_class(cls)


def unregister_editor():
    global HUD_DRAW_HANDLER
    if HUD_DRAW_HANDLER is not None:
        bpy.types.SpaceView3D.draw_handler_remove(HUD_DRAW_HANDLER, "WINDOW")
        HUD_DRAW_HANDLER = None
    for cls in reversed(EDITOR_CLASSES):
        bpy.utils.unregister_class(cls)
