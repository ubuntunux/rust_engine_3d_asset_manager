import json
import math
from pathlib import Path

import bpy
import blf
from bpy.props import StringProperty
from bpy.types import Operator, Panel, UIList
from mathutils import Euler, Vector

from . import scenario_export, scenario_properties

PREVIEW_COLLECTION_NAME = "_scenario_preview_runtime"
ENGINE_VERTICAL_FOV_DEG = 60.0
HUD_DRAW_HANDLER = None


def _engine_to_blender_pos(v):
    return Vector((float(v[0]), float(v[2]), float(v[1])))


def _obj_world_pos(obj):
    loc = obj.matrix_world.to_translation()
    if obj.parent is None and loc.length < 1e-6 < obj.location.length:
        return obj.location.copy()
    return loc.copy()


def _configure_preview_camera(cam_data):
    cam_data.sensor_fit = "VERTICAL"
    cam_data.lens_unit = "FOV"
    cam_data.angle = math.radians(ENGINE_VERTICAL_FOV_DEG)
    cam_data.clip_start = 0.1
    cam_data.clip_end = 1000.0


def _iter_action_fcurves(action):
    if action is None:
        return
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None:
        for fc in fcurves:
            yield fc
        return
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            for bag in getattr(strip, "channelbags", []):
                for fc in getattr(bag, "fcurves", []):
                    yield fc


def _set_keyframe_interpolation(obj, data_path, frame, interp="LINEAR"):
    anim = getattr(obj, "animation_data", None)
    action = anim.action if anim else None
    if action is None:
        return
    for fc in _iter_action_fcurves(action):
        if fc.data_path == data_path:
            for kp in fc.keyframe_points:
                if abs(kp.co[0] - frame) < 0.01:
                    kp.interpolation = interp


def _keyframe_location(obj, frame, pos, interp="LINEAR"):
    obj.location = pos
    obj.keyframe_insert(data_path="location", frame=frame)
    _set_keyframe_interpolation(obj, "location", frame, interp)


def _keyframe_rotation(obj, frame, rot_euler, interp="LINEAR"):
    obj.rotation_euler = rot_euler
    obj.keyframe_insert(data_path="rotation_euler", frame=frame)
    _set_keyframe_interpolation(obj, "rotation_euler", frame, interp)


def _eval_ease(ease_name, t):
    u = max(0.0, min(1.0, float(t)))
    if ease_name == "Linear":
        return u
    if ease_name == "Smoothstep":
        return u * u * (3.0 - 2.0 * u)
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def _eval_curve_world_point(curve_obj, u):
    if curve_obj is None or curve_obj.type != "CURVE" or not curve_obj.data.splines:
        return None
    spline = curve_obj.data.splines[0]
    mat = curve_obj.matrix_world
    t = max(0.0, min(1.0, float(u)))
    if spline.type == "BEZIER" and len(spline.bezier_points) >= 2:
        pts = spline.bezier_points
        seg_count = len(pts) - 1
        scaled = t * seg_count
        seg_idx = min(seg_count - 1, int(math.floor(scaled)))
        local_t = max(0.0, min(1.0, scaled - seg_idx))
        p0 = mat @ pts[seg_idx].co
        p1 = mat @ pts[seg_idx].handle_right
        p2 = mat @ pts[seg_idx + 1].handle_left
        p3 = mat @ pts[seg_idx + 1].co
        inv = 1.0 - local_t
        return (
            p0 * (inv * inv * inv)
            + p1 * (3.0 * inv * inv * local_t)
            + p2 * (3.0 * inv * local_t * local_t)
            + p3 * (local_t * local_t * local_t)
        )
    if len(spline.points) >= 1:
        pts = [mat @ Vector(p.co[:3]) for p in spline.points]
        if len(pts) == 1:
            return pts[0]
        seg_count = len(pts) - 1
        scaled = t * seg_count
        seg_idx = min(seg_count - 1, int(math.floor(scaled)))
        local_t = max(0.0, min(1.0, scaled - seg_idx))
        return pts[seg_idx].lerp(pts[seg_idx + 1], local_t)
    return None


def _yaw_toward_blender_delta(dx, dy):
    return math.atan2(dx, -dy)


def _split_csv(val):
    return [tok.strip() for tok in (val or "").split(",") if tok.strip()]


def _load_stage_props(stage_name, resource_root, cache):
    if not stage_name or resource_root is None:
        return {}
    if stage_name in cache:
        return cache[stage_name]
    props_map = {}
    stage_path = Path(resource_root) / "game_data" / f"{stage_name}.data"
    if stage_path.is_file():
        try:
            data = json.loads(stage_path.read_text(encoding="utf-8"))
            for pname, pinfo in data.get("_props", {}).items():
                pos = pinfo.get("_position")
                if pos and len(pos) >= 3:
                    props_map[pname] = _engine_to_blender_pos(pos)
        except Exception:
            pass
    cache[stage_name] = props_map
    return props_map


def _load_character_info(char_data_name, resource_root):
    info = {"walk_speed": 4.0, "run_speed": 6.0, "is_flying": False}
    if not char_data_name or resource_root is None:
        return info
    char_path = Path(resource_root) / "game_data" / f"{char_data_name}.data"
    if char_path.is_file():
        try:
            data = json.loads(char_path.read_text(encoding="utf-8"))
            stats = data.get("_character_stat_data", {})
            if "_walk_speed" in stats:
                info["walk_speed"] = max(0.1, float(stats["_walk_speed"]))
            if "_run_speed" in stats:
                info["run_speed"] = max(0.1, float(stats["_run_speed"]))
            info["is_flying"] = data.get("_character_type") == "Ufo"
        except Exception:
            pass
    return info


def _resolve_char_data_name(obj, resource_root):
    ic = getattr(obj, "instance_collection", None)
    if ic is None or ic.library is None or resource_root is None:
        return None
    try:
        lib_path = Path(bpy.path.abspath(ic.library.filepath)).resolve()
        chars_root = (Path(resource_root) / "externals" / "game_data" / "characters").resolve()
        rel = lib_path.relative_to(chars_root).with_suffix("").as_posix()
        return f"characters/{rel}"
    except Exception:
        return None


def _link_external_asset_collection(blend_path, expected_name=None):
    target_path = Path(blend_path).resolve()
    if not target_path.is_file():
        return None
    candidates = []
    for col in bpy.data.collections:
        if col.library is not None and col.asset_data is not None:
            try:
                lib_path = Path(bpy.path.abspath(col.library.filepath)).resolve()
            except Exception:
                continue
            if lib_path == target_path:
                candidates.append(col)
    if candidates:
        if expected_name:
            for c in candidates:
                if c.name == expected_name:
                    return c
        return candidates[0]

    with bpy.data.libraries.load(str(target_path), link=True) as (data_from, data_to):
        names = list(data_from.collections)
        if expected_name and expected_name in names:
            data_to.collections = [expected_name]
        elif names:
            data_to.collections = [names[0]]

    fallback = None
    for col in bpy.data.collections:
        if col.library is not None and col.asset_data is not None:
            try:
                lib_path = Path(bpy.path.abspath(col.library.filepath)).resolve()
            except Exception:
                continue
            if lib_path == target_path:
                if expected_name and col.name == expected_name:
                    return col
                if fallback is None:
                    fallback = col
    return fallback


def _resolve_prop_blender_pos(prop_name, stage_name, root_col, stage_props_cache, resource_root):
    if not prop_name:
        return None
    props_col = next((c for c in root_col.children if c.name == "_props"), None)
    if props_col:
        pobj = props_col.objects.get(prop_name)
        if pobj:
            return _obj_world_pos(pobj)
    stage_props = _load_stage_props(stage_name, resource_root, stage_props_cache)
    if prop_name in stage_props:
        return stage_props[prop_name].copy()
    for st_props in stage_props_cache.values():
        if prop_name in st_props:
            return st_props[prop_name].copy()
    return None


def _resolve_target_blender_pos(
    mode,
    marker_obj,
    prop_name,
    actor_name,
    fixed_pos,
    stage_name,
    actor_states,
    root_col,
    stage_props_cache,
    resource_root,
):
    if mode == "Marker" and marker_obj is not None:
        so = getattr(marker_obj, "scenario_object", None)
        offset_bl = _engine_to_blender_pos(so.marker_offset) if so else Vector((0.0, 0.0, 0.0))
        if so and so.marker_prop_ref.strip():
            ppos = _resolve_prop_blender_pos(
                so.marker_prop_ref.strip(), stage_name, root_col, stage_props_cache, resource_root
            )
            if ppos is not None:
                return ppos + offset_bl
            return _obj_world_pos(marker_obj)
        return _obj_world_pos(marker_obj) + offset_bl
    if mode == "Prop":
        return _resolve_prop_blender_pos(prop_name, stage_name, root_col, stage_props_cache, resource_root)
    if mode == "ActorInitialPos":
        st = actor_states.get(actor_name)
        if st:
            return st["initial_pos"].copy()
        obj = _find_actor_object(root_col, actor_name)
        return _obj_world_pos(obj) if obj else None
    if mode == "Actor":
        st = actor_states.get(actor_name)
        if st:
            return st["pos"].copy()
        obj = _find_actor_object(root_col, actor_name)
        return _obj_world_pos(obj) if obj else None
    return _engine_to_blender_pos(fixed_pos)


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
    # Clear old preview collection (actor/stage/camera/FX proxies)
    old_col = bpy.data.collections.get(PREVIEW_COLLECTION_NAME)
    if old_col:
        for obj in list(old_col.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old_col)

    # Purge orphan PRV_* datablocks so re-syncing stays clean
    for act in list(bpy.data.actions):
        if act.users == 0 and act.name.startswith("PRV_"):
            bpy.data.actions.remove(act)
    for cam in list(bpy.data.cameras):
        if cam.users == 0 and cam.name.startswith("PRV_"):
            bpy.data.cameras.remove(cam)
    for msh in list(bpy.data.meshes):
        if msh.users == 0 and msh.name.startswith("PRV_"):
            bpy.data.meshes.remove(msh)

    # Restore any source objects previously hidden or animated by preview
    if root_col:
        for sub_name in ("_characters", "_player", "_props", "_game_scenes", "_fx"):
            sub_col = next((c for c in root_col.children if c.name == sub_name), None)
            if not sub_col:
                continue
            for obj in sub_col.objects:
                if "_scenario_preview_hidden" in obj:
                    del obj["_scenario_preview_hidden"]
                if "_scenario_preview_stage_anim" in obj:
                    del obj["_scenario_preview_stage_anim"]
                obj.hide_viewport = False
                obj.hide_render = False
                if sub_name == "_game_scenes" and obj.animation_data:
                    act = obj.animation_data.action
                    obj.animation_data_clear()
                    if act and act.users == 0:
                        bpy.data.actions.remove(act)
                if sub_name in ("_characters", "_player") and obj.animation_data:
                    act = obj.animation_data.action
                    if act and act.name.startswith(f"{obj.name}Action"):
                        obj.animation_data_clear()
                        if act.users == 0:
                            bpy.data.actions.remove(act)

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
    _set_keyframe_interpolation(obj, "hide_viewport", frame, "CONSTANT")
    _set_keyframe_interpolation(obj, "hide_render", frame, "CONSTANT")


def _create_fx_preview_proxy(
    preview_col,
    name,
    fx_obj,
    start_f,
    end_f,
    fps,
    actor_states=None,
    stage_name="",
    root_col=None,
    stage_props_cache=None,
    resource_root=None,
):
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
        proxy.location = _obj_world_pos(fx_obj)
        proxy.show_name = True
        preview_col.objects.link(proxy)
        life_end = end_f if meta["duration"] < 0.0 else min(end_f, start_f + max(2, int(round(meta["duration"] * fps))))
        _keyframe_visibility(proxy, max(1, start_f - 1), False)
        _keyframe_visibility(proxy, start_f, True)
        _keyframe_visibility(proxy, life_end, False)
    elif so.fx_kind in ("TeleportBeam", "EvolutionBeam"):
        base_pos = _obj_world_pos(fx_obj)
        height = float(so.beam_height)
        if so.fx_kind == "TeleportBeam" and actor_states:
            tgt_actor = so.beam_target_actor.strip()
            if tgt_actor and tgt_actor in actor_states:
                base_pos = actor_states[tgt_actor]["initial_pos"].copy()
            top_actor = so.beam_height_to_actor.strip()
            if top_actor and top_actor in actor_states:
                height = max(1.0, actor_states[top_actor]["pos"].z - base_pos.z)
        elif so.fx_kind == "EvolutionBeam" and so.beam_prop_ref.strip() and root_col is not None:
            ppos = _resolve_prop_blender_pos(
                so.beam_prop_ref.strip(),
                stage_name,
                root_col,
                stage_props_cache or {},
                resource_root,
            )
            if ppos is not None:
                base_pos = ppos

        bpy.ops.mesh.primitive_cylinder_add(
            vertices=16,
            radius=float(so.beam_radius),
            depth=height,
            location=base_pos + Vector((0.0, 0.0, height * 0.5)),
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
        start_pos = _obj_world_pos(so.meteor_start_marker) if so.meteor_start_marker else _obj_world_pos(fx_obj)
        impact_pos = _obj_world_pos(so.meteor_impact_marker) if so.meteor_impact_marker else _obj_world_pos(fx_obj)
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
        _keyframe_location(proxy, launch_f, start_pos, "LINEAR")
        _keyframe_location(proxy, impact_f, impact_pos, "CONSTANT")
        _keyframe_visibility(proxy, impact_f + int(round(0.8 * fps)), False)


def sync_timeline_preview(context, root_col):
    """Builds non-destructive live Blender Timeline preview matching ScenarioDirector runtime."""
    scene = context.scene
    director = root_col.scenario_director
    if not director.enabled:
        return

    if getattr(context, "view_layer", None):
        context.view_layer.update()

    resource_root = scenario_properties.resolve_resource_root(context)
    scenario_properties.refresh_resource_catalog_cache(force=False)
    _clear_preview_artifacts(scene, root_col)

    if getattr(context, "view_layer", None):
        context.view_layer.update()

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
    game_scenes_col = next((c for c in root_col.children if c.name == "_game_scenes"), None)
    stage_props_cache = {}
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

    # Build non-destructive actor proxies inside _scenario_preview_runtime
    actor_states = {}
    for sub_name in ("_characters", "_player"):
        sub_col = next((c for c in root_col.children if c.name == sub_name), None)
        if not sub_col:
            continue
        for src_obj in sub_col.objects:
            init_pos = _obj_world_pos(src_obj)
            init_rot = src_obj.rotation_euler.copy()
            init_scale = src_obj.scale.copy()
            so = getattr(src_obj, "scenario_object", None)
            char_data_name = _resolve_char_data_name(src_obj, resource_root)
            char_info = _load_character_info(char_data_name, resource_root)
            is_flying = bool(char_info["is_flying"] or (so and so.flying))
            is_by_event = bool(so and so.spawn_mode == "BY_EVENT")
            desired_visible = bool(so.initial_visible) if is_by_event else True
            init_visible = False if is_by_event else True
            cleanup_policy = so.cleanup_policy if so else "OnScenarioEnd"

            proxy = bpy.data.objects.new(f"PRV_ACTOR_{src_obj.name}", None)
            if src_obj.instance_collection is not None:
                proxy.instance_type = "COLLECTION"
                proxy.instance_collection = src_obj.instance_collection
            else:
                proxy.empty_display_type = "ARROWS"
            proxy.location = init_pos
            proxy.rotation_euler = init_rot
            proxy.scale = init_scale
            proxy.show_name = True
            preview_col.objects.link(proxy)

            src_obj.hide_viewport = True
            src_obj.hide_render = True

            actor_states[src_obj.name] = {
                "initial_pos": init_pos.copy(),
                "pos": init_pos.copy(),
                "rot": init_rot.copy(),
                "visible": init_visible,
                "initial_visible": desired_visible,
                "spawned": not is_by_event,
                "cleanup": cleanup_policy,
                "flying": is_flying,
                "walk_speed": char_info["walk_speed"],
                "run_speed": char_info["run_speed"],
                "proxy": proxy,
            }
            _keyframe_location(proxy, 1, init_pos, "CONSTANT")
            _keyframe_rotation(proxy, 1, init_rot, "CONSTANT")
            _keyframe_visibility(proxy, 1, init_visible)
            if sub_name == "_player" and len(sub_col.objects) == 1 and "player" not in actor_states:
                actor_states["player"] = actor_states[src_obj.name]

    # Create a virtual "player" proxy if phases reference "player" and no explicit _player object exists
    player_referenced = any(
        (tr.kind in ("ActorMove", "ActorPath") and tr.target_actor == "player")
        or (tr.kind == "Camera" and ((tr.pos_mode == "ActorOffset" and tr.pos_actor == "player") or (tr.rot_mode == "LookAtActor" and tr.look_actor == "player")))
        for ph in director.phases
        for tr in ph.tracks
    ) or any(
        "player" in _split_csv(ev.targets_csv)
        for ph in director.phases
        for ev in ph.events
    )
    if player_referenced and "player" not in actor_states:
        player_init_pos = Vector((0.0, 0.0, 0.0))
        first_stage = next((ph.stage for ph in director.phases if ph.stage), "")
        for ph in director.phases:
            st_name = ph.stage or first_stage
            found_tp = False
            for ev in sorted(ph.events, key=lambda e: e.at_sec):
                if ev.op == "TeleportActor" and "player" in _split_csv(ev.targets_csv):
                    tp = _resolve_target_blender_pos(
                        ev.dest_mode,
                        ev.marker_obj,
                        ev.dest_actor,
                        ev.dest_actor,
                        ev.dest_position,
                        st_name,
                        actor_states,
                        root_col,
                        stage_props_cache,
                        resource_root,
                    )
                    if tp is not None:
                        player_init_pos = tp
                    found_tp = True
                    break
            if found_tp:
                break

        player_col = None
        if resource_root is not None:
            prefer_monkey = any("monkey" in name for name in actor_states)
            candidates = (
                ["characters/family/monkey_aru.blend", "characters/family/aru.blend"]
                if prefer_monkey
                else ["characters/family/aru.blend", "characters/family/monkey_aru.blend"]
            )
            for rel_blend in candidates:
                player_col = _link_external_asset_collection(
                    Path(resource_root) / "externals" / "game_data" / rel_blend
                )
                if player_col is not None:
                    break

        p_proxy = bpy.data.objects.new("PRV_ACTOR_player", None)
        if player_col is not None:
            p_proxy.instance_type = "COLLECTION"
            p_proxy.instance_collection = player_col
        else:
            p_proxy.empty_display_type = "ARROWS"
        p_proxy.location = player_init_pos
        p_proxy.show_name = True
        preview_col.objects.link(p_proxy)

        p_info = _load_character_info("characters/family/aru", resource_root)
        actor_states["player"] = {
            "initial_pos": player_init_pos.copy(),
            "pos": player_init_pos.copy(),
            "rot": Euler((0.0, 0.0, 0.0), "XYZ"),
            "visible": True,
            "initial_visible": True,
            "spawned": True,
            "cleanup": "KeepInWorld",
            "flying": False,
            "walk_speed": p_info["walk_speed"],
            "run_speed": p_info["run_speed"],
            "proxy": p_proxy,
        }
        _keyframe_location(p_proxy, 1, player_init_pos, "CONSTANT")
        _keyframe_rotation(p_proxy, 1, Euler((0.0, 0.0, 0.0), "XYZ"), "CONSTANT")
        _keyframe_visibility(p_proxy, 1, True)

    # Multi-stage background setup (keeps extra stages strictly inside preview_col)
    unique_stages = []
    for ph in director.phases:
        if ph.stage and ph.stage not in unique_stages:
            unique_stages.append(ph.stage)
    default_stage = unique_stages[0] if unique_stages else ""

    stage_objects = {}
    if len(unique_stages) > 1:
        for st_name in unique_stages:
            stem = Path(st_name).stem
            existing = game_scenes_col.objects.get(stem) if game_scenes_col else None
            if existing is not None:
                stage_objects[st_name] = existing
            elif resource_root is not None:
                st_col = _link_external_asset_collection(
                    Path(resource_root) / "externals" / "game_data" / f"{st_name}.blend",
                    expected_name=stem,
                )
                if st_col is not None:
                    st_obj = bpy.data.objects.new(f"PRV_STAGE_{stem}", None)
                    st_obj.instance_type = "COLLECTION"
                    st_obj.instance_collection = st_col
                    preview_col.objects.link(st_obj)
                    stage_objects[st_name] = st_obj

    def _apply_event(ev, ev_frame, stage_name, phase_end_f):
        nonlocal audio_channel_cursor
        if ev.op == "TeleportActor":
            dest = _resolve_target_blender_pos(
                ev.dest_mode,
                ev.marker_obj,
                ev.dest_actor,
                ev.dest_actor,
                ev.dest_position,
                stage_name,
                actor_states,
                root_col,
                stage_props_cache,
                resource_root,
            )
            if dest is not None:
                for tgt in _split_csv(ev.targets_csv):
                    st = actor_states.get(tgt)
                    if not st:
                        continue
                    if ev_frame > 1:
                        _keyframe_location(st["proxy"], max(1, ev_frame - 1), st["pos"], "CONSTANT")
                    st["pos"] = dest.copy()
                    if ev.tri_flying != "KEEP":
                        st["flying"] = ev.tri_flying == "TRUE"
                    _keyframe_location(st["proxy"], ev_frame, st["pos"], "CONSTANT")
        elif ev.op == "SetVisible":
            vis = bool(ev.bool_value)
            for tgt in _split_csv(ev.targets_csv):
                st = actor_states.get(tgt)
                if st:
                    st["visible"] = vis
                    _keyframe_visibility(st["proxy"], ev_frame, vis)
        elif ev.op == "SetPlayerActive":
            st = actor_states.get("player")
            if st:
                vis = bool(ev.bool_value)
                st["visible"] = vis
                _keyframe_visibility(st["proxy"], ev_frame, vis)
        elif ev.op == "SpawnActor":
            st = actor_states.get(ev.template_name)
            if st:
                if ev.marker_obj is not None:
                    dest = _obj_world_pos(ev.marker_obj)
                    if ev_frame > 1:
                        _keyframe_location(st["proxy"], max(1, ev_frame - 1), st["pos"], "CONSTANT")
                    st["pos"] = dest.copy()
                    _keyframe_location(st["proxy"], ev_frame, st["pos"], "CONSTANT")
                if not st["spawned"]:
                    st["spawned"] = True
                    st["visible"] = st["initial_visible"]
                    _keyframe_visibility(st["proxy"], ev_frame, st["visible"])
        elif ev.op == "DespawnActor":
            tgt = ev.template_name or ev.targets_csv.strip()
            st = actor_states.get(tgt)
            if st:
                st["spawned"] = False
                st["visible"] = False
                _keyframe_visibility(st["proxy"], ev_frame, False)
        elif ev.op == "LookAt":
            look_pos = _resolve_target_blender_pos(
                ev.dest_mode,
                ev.marker_obj,
                ev.dest_actor,
                ev.dest_actor,
                ev.dest_position,
                stage_name,
                actor_states,
                root_col,
                stage_props_cache,
                resource_root,
            )
            if look_pos is not None:
                for tgt in _split_csv(ev.targets_csv):
                    st = actor_states.get(tgt)
                    if not st:
                        continue
                    dx = look_pos.x - st["pos"].x
                    dy = look_pos.y - st["pos"].y
                    if dx * dx + dy * dy > 1e-5:
                        if ev_frame > 1:
                            _keyframe_rotation(st["proxy"], max(1, ev_frame - 1), st["rot"], "CONSTANT")
                        new_rot = st["rot"].copy()
                        new_rot.z = _yaw_toward_blender_delta(dx, dy)
                        st["rot"] = new_rot
                        _keyframe_rotation(st["proxy"], ev_frame, new_rot, "CONSTANT")
        elif ev.op == "PlayAudio":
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
                    loop_end_frame=phase_end_f if ev.audio_loop else None,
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
                        loop_end_frame=phase_end_f if sp_obj.scenario_object.audio_loop else None,
                    )
                    audio_channel_cursor = min(30, audio_channel_cursor + 1)
        elif ev.op in ("SpawnFx", "SpawnLight") and fx_col:
            fx_obj = fx_col.objects.get(ev.template_name)
            if fx_obj:
                _create_fx_preview_proxy(
                    preview_col,
                    f"P{idx + 1}_E{ev_idx}_{ev.template_name}",
                    fx_obj,
                    ev_frame,
                    phase_end_f,
                    fps,
                    actor_states=actor_states,
                    stage_name=stage_name,
                    root_col=root_col,
                    stage_props_cache=stage_props_cache,
                    resource_root=resource_root,
                )

    prev_stage_name = default_stage
    prev_active_actor_spawns = set()
    for idx, phase, start_f, end_f, dur in ranges:
        stage_name = phase.stage or default_stage
        marker = scene.timeline_markers.new(name=f"[P{idx + 1}] {phase.phase_id}", frame=start_f)

        # Clean up OnPhaseExit and OnStageClose actors matching ScenarioDirector lifecycle
        cur_active_actor_spawns = {sp.template_name for sp in phase.active_spawns if sp.kind == "Actor"}
        stage_changed = idx > 0 and stage_name != prev_stage_name
        for aname, st in actor_states.items():
            if not st["spawned"]:
                continue
            if stage_changed and st["cleanup"] in ("OnStageClose", "OnPhaseExit"):
                st["spawned"] = False
                st["visible"] = False
                _keyframe_visibility(st["proxy"], start_f, False)
            elif (
                aname in prev_active_actor_spawns
                and aname not in cur_active_actor_spawns
                and st["cleanup"] == "OnPhaseExit"
            ):
                st["spawned"] = False
                st["visible"] = False
                _keyframe_visibility(st["proxy"], start_f, False)
        prev_stage_name = stage_name
        prev_active_actor_spawns = cur_active_actor_spawns

        # Switch multi-stage backgrounds cleanly per phase
        if len(stage_objects) > 1:
            for st_key, st_obj in stage_objects.items():
                _keyframe_visibility(st_obj, start_f, st_key == stage_name)

        # Phase player visibility override
        if phase.hide_player_mode in ("HIDE", "SHOW") and "player" in actor_states:
            p_vis = phase.hide_player_mode == "SHOW"
            actor_states["player"]["visible"] = p_vis
            _keyframe_visibility(actor_states["player"]["proxy"], start_f, p_vis)

        # Active spawns: actors & audio immediately; FX deferred after t=0 teleports
        deferred_fx_spawns = []
        for sp in phase.active_spawns:
            if sp.kind == "Actor":
                st = actor_states.get(sp.template_name)
                if st and not st["spawned"]:
                    st["spawned"] = True
                    st["visible"] = st["initial_visible"]
                    _keyframe_visibility(st["proxy"], start_f, st["visible"])
            elif sp.kind == "AudioLoop":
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
                    deferred_fx_spawns.append((sp, fx_obj))

        # 1. Fire at_sec == 0.0 events first (matches ScenarioDirector::enter_phase / update_active_phase)
        sorted_events = sorted(enumerate(phase.events), key=lambda pair: pair[1].at_sec)
        for ev_idx, ev in sorted_events:
            if ev.at_sec <= 1e-5:
                _apply_event(ev, start_f, stage_name, end_f)

        # 2. Create FX/Light proxies after initial teleports are applied
        for sp, fx_obj in deferred_fx_spawns:
            _create_fx_preview_proxy(
                preview_col,
                f"P{idx + 1}_{sp.template_name}",
                fx_obj,
                start_f,
                end_f,
                fps,
                actor_states=actor_states,
                stage_name=stage_name,
                root_col=root_col,
                stage_props_cache=stage_props_cache,
                resource_root=resource_root,
            )

        # 3. Tracks (Camera, ActorMove, ActorAction, ActorPath, ActorBlinkSwap)
        bound_cam = None
        phase_completed_clips = {}
        for tr in phase.tracks:
            t_start = start_f + int(round(float(tr.start_sec) * fps))
            t_end = start_f + int(round(float(tr.end_sec) * fps)) if (tr.use_end_sec and tr.end_sec > tr.start_sec) else end_f
            t_end = max(t_start + 1, t_end)

            if tr.kind == "Camera":
                if tr.camera_object and tr.camera_object.type == "CAMERA":
                    _configure_preview_camera(tr.camera_object.data)
                    bound_cam = tr.camera_object
                else:
                    cam_data = bpy.data.cameras.new(f"PRV_CAM_{phase.phase_id}")
                    _configure_preview_camera(cam_data)
                    cam_obj = bpy.data.objects.new(f"PRV_CAM_{phase.phase_id}", cam_data)
                    preview_col.objects.link(cam_obj)

                    if tr.pos_mode == "Fixed":
                        cam_obj.location = _engine_to_blender_pos(tr.pos_fixed)
                    elif tr.pos_mode == "Marker" and tr.pos_marker:
                        cam_obj.location = _obj_world_pos(tr.pos_marker)
                    elif tr.pos_mode == "Lerp":
                        p0 = _obj_world_pos(tr.pos_marker) if tr.pos_marker else _engine_to_blender_pos(tr.pos_fixed)
                        p1 = _obj_world_pos(tr.pos_to_marker) if tr.pos_to_marker else _engine_to_blender_pos(tr.pos_to_fixed)
                        span = max(1, t_end - t_start)
                        sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                        for f in sample_frames:
                            u = _eval_ease(tr.ease, (f - t_start) / span)
                            _keyframe_location(cam_obj, f, p0.lerp(p1, u), "LINEAR")
                    elif tr.pos_mode == "Path" and tr.pos_path:
                        span = max(1, t_end - t_start)
                        sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                        for f in sample_frames:
                            u = _eval_ease(tr.ease, (f - t_start) / span)
                            pt = _eval_curve_world_point(tr.pos_path, u)
                            if pt is not None:
                                _keyframe_location(cam_obj, f, pt, "LINEAR")
                    elif tr.pos_mode == "ActorOffset":
                        cam_obj.location = _engine_to_blender_pos(tr.pos_offset)
                        st = actor_states.get(tr.pos_actor)
                        if st:
                            con = cam_obj.constraints.new("COPY_LOCATION")
                            con.target = st["proxy"]
                            con.use_offset = True

                    if tr.rot_mode == "FixedEuler":
                        cam_obj.rotation_euler = (
                            math.radians(90.0) - float(tr.rot_fixed[0]),
                            -float(tr.rot_fixed[2]),
                            -float(tr.rot_fixed[1]),
                        )
                    elif tr.rot_mode in ("LookAtFixed", "LookAtLerp", "LookAtActor", "LookAtPath"):
                        look_empty = bpy.data.objects.new(f"PRV_LOOK_{phase.phase_id}", None)
                        preview_col.objects.link(look_empty)
                        if tr.rot_mode == "LookAtFixed":
                            look_empty.location = (
                                _obj_world_pos(tr.look_target_obj)
                                if tr.look_target_obj
                                else _engine_to_blender_pos(tr.look_fixed)
                            )
                        elif tr.rot_mode == "LookAtLerp":
                            l0 = _obj_world_pos(tr.look_target_obj) if tr.look_target_obj else _engine_to_blender_pos(tr.look_fixed)
                            l1 = _obj_world_pos(tr.look_target_to_obj) if tr.look_target_to_obj else _engine_to_blender_pos(tr.look_to_fixed)
                            span = max(1, t_end - t_start)
                            sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                            for f in sample_frames:
                                u = _eval_ease(tr.ease, (f - t_start) / span)
                                _keyframe_location(look_empty, f, l0.lerp(l1, u), "LINEAR")
                        elif tr.rot_mode == "LookAtActor":
                            look_empty.location = _engine_to_blender_pos(tr.look_offset)
                            st = actor_states.get(tr.look_actor)
                            if st:
                                con_loc = look_empty.constraints.new("COPY_LOCATION")
                                con_loc.target = st["proxy"]
                                con_loc.use_offset = True
                        elif tr.rot_mode == "LookAtPath" and tr.look_path:
                            span = max(1, t_end - t_start)
                            sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                            for f in sample_frames:
                                u = _eval_ease(tr.ease, (f - t_start) / span)
                                pt = _eval_curve_world_point(tr.look_path, u)
                                if pt is not None:
                                    _keyframe_location(look_empty, f, pt, "LINEAR")

                        con = cam_obj.constraints.new("TRACK_TO")
                        con.target = look_empty
                        con.track_axis = "TRACK_NEGATIVE_Z"
                        con.up_axis = "UP_Y"
                    bound_cam = cam_obj

            elif tr.kind == "ActorMove" and tr.target_actor:
                st = actor_states.get(tr.target_actor)
                if st:
                    dest_loc = _resolve_target_blender_pos(
                        tr.move_target_mode,
                        tr.dest_marker,
                        tr.dest_prop_name,
                        tr.dest_actor_name,
                        tr.dest_position,
                        stage_name,
                        actor_states,
                        root_col,
                        stage_props_cache,
                        resource_root,
                    )
                    if dest_loc is not None:
                        cur_pos = st["pos"].copy()
                        if tr.move_style in ("EngineMoveToTarget", "FlatGroundStep") and st["flying"]:
                            dest_loc.z = cur_pos.z

                        eff_speed = (
                            (st["run_speed"] if tr.move_run else st["walk_speed"])
                            if tr.move_style == "EngineMoveToTarget"
                            else float(tr.move_speed)
                        )
                        if tr.move_style in ("EngineMoveToTarget", "FlatGroundStep") and st["flying"]:
                            dist = (Vector((dest_loc.x, dest_loc.y, 0.0)) - Vector((cur_pos.x, cur_pos.y, 0.0))).length
                        else:
                            dist = (dest_loc - cur_pos).length

                        max_end_sec = float(tr.end_sec) if (tr.use_end_sec and tr.end_sec > tr.start_sec) else dur
                        window_sec = max(0.05, max_end_sec - float(tr.start_sec))
                        travel_sec = max(0.05, max(0.0, dist - float(tr.arrival_radius)) / max(0.1, eff_speed))
                        if travel_sec <= window_sec:
                            actual_dest = dest_loc
                            actual_dur = travel_sec
                            arrived = True
                        else:
                            frac = window_sec / travel_sec
                            actual_dest = cur_pos.lerp(dest_loc, frac)
                            actual_dur = window_sec
                            arrived = False

                        t_arrive = max(t_start + 1, t_start + int(round(actual_dur * fps)))
                        _keyframe_location(st["proxy"], t_start, cur_pos, "LINEAR")
                        _keyframe_location(st["proxy"], t_arrive, actual_dest, "CONSTANT")

                        dx = actual_dest.x - cur_pos.x
                        dy = actual_dest.y - cur_pos.y
                        if dx * dx + dy * dy > 0.0025:
                            if t_start > 1:
                                _keyframe_rotation(st["proxy"], max(1, t_start - 1), st["rot"], "CONSTANT")
                            new_rot = st["rot"].copy()
                            new_rot.z = _yaw_toward_blender_delta(dx, dy)
                            st["rot"] = new_rot
                            _keyframe_rotation(st["proxy"], t_start, new_rot, "CONSTANT")

                        st["pos"] = actual_dest.copy()
                        if arrived:
                            if tr.clear_flying_on_arrive:
                                st["flying"] = False
                            if tr.hide_on_arrive or tr.despawn_on_arrive:
                                st["visible"] = False
                                if tr.despawn_on_arrive:
                                    st["spawned"] = False
                                _keyframe_visibility(st["proxy"], t_arrive, False)

            elif tr.kind == "ActorAction" and tr.target_actor:
                st = actor_states.get(tr.target_actor)
                if st:
                    clip_start_sec = float(tr.start_sec)
                    if tr.after_clip_id.strip() and tr.after_clip_id.strip() in phase_completed_clips:
                        clip_start_sec = max(
                            clip_start_sec,
                            phase_completed_clips[tr.after_clip_id.strip()] + float(tr.after_delay),
                        )
                    c_start_f = start_f + int(round(clip_start_sec * fps))

                    start_bank = (tr.start_audio_custom or "").strip() or tr.start_audio_bank
                    if start_bank:
                        snd_path = scenario_properties.get_sound_bank_filepath(start_bank)
                        if snd_path:
                            _add_vse_sound_strip(
                                scene,
                                f"P{idx + 1}_ACT_{tr.clip_id or tr.target_actor}_S",
                                snd_path,
                                c_start_f,
                                tr.start_audio_volume,
                                audio_channel_cursor,
                            )
                            audio_channel_cursor = min(30, audio_channel_cursor + 1)

                    if tr.start_look_mode != "None":
                        look_pos = _resolve_target_blender_pos(
                            tr.start_look_mode,
                            tr.start_look_marker,
                            tr.start_look_actor,
                            tr.start_look_actor,
                            [0.0, 0.0, 0.0],
                            stage_name,
                            actor_states,
                            root_col,
                            stage_props_cache,
                            resource_root,
                        )
                        if look_pos is not None:
                            dx = look_pos.x - st["pos"].x
                            dy = look_pos.y - st["pos"].y
                            if dx * dx + dy * dy > 1e-5:
                                if c_start_f > 1:
                                    _keyframe_rotation(st["proxy"], max(1, c_start_f - 1), st["rot"], "CONSTANT")
                                new_rot = st["rot"].copy()
                                new_rot.z = _yaw_toward_blender_delta(dx, dy)
                                st["rot"] = new_rot
                                _keyframe_rotation(st["proxy"], c_start_f, new_rot, "CONSTANT")

                    clip_end_sec = clip_start_sec
                    if tr.action_has_move:
                        dest_loc = _resolve_target_blender_pos(
                            tr.move_target_mode,
                            tr.dest_marker,
                            tr.dest_prop_name,
                            tr.dest_actor_name,
                            tr.dest_position,
                            stage_name,
                            actor_states,
                            root_col,
                            stage_props_cache,
                            resource_root,
                        )
                        if dest_loc is not None:
                            cur_pos = st["pos"].copy()
                            if tr.move_style in ("EngineMoveToTarget", "FlatGroundStep") and st["flying"]:
                                dest_loc.z = cur_pos.z
                            eff_speed = (
                                (st["run_speed"] if tr.move_run else st["walk_speed"])
                                if tr.move_style == "EngineMoveToTarget"
                                else float(tr.move_speed)
                            )
                            dist = (dest_loc - cur_pos).length
                            max_end_sec = float(tr.end_sec) if (tr.use_end_sec and tr.end_sec > clip_start_sec) else dur
                            if tr.use_duration_sec and tr.duration_sec > 0.0:
                                max_end_sec = min(max_end_sec, clip_start_sec + float(tr.duration_sec))
                            window_sec = max(0.05, max_end_sec - clip_start_sec)
                            travel_sec = max(0.05, max(0.0, dist - float(tr.arrival_radius)) / max(0.1, eff_speed))
                            if travel_sec <= window_sec:
                                actual_dest = dest_loc
                                actual_dur = travel_sec
                                arrived = True
                            else:
                                frac = window_sec / travel_sec
                                actual_dest = cur_pos.lerp(dest_loc, frac)
                                actual_dur = window_sec
                                arrived = False

                            clip_end_sec = clip_start_sec + actual_dur
                            c_arrive_f = max(c_start_f + 1, start_f + int(round(clip_end_sec * fps)))
                            _keyframe_location(st["proxy"], c_start_f, cur_pos, "LINEAR")
                            _keyframe_location(st["proxy"], c_arrive_f, actual_dest, "CONSTANT")

                            dx = actual_dest.x - cur_pos.x
                            dy = actual_dest.y - cur_pos.y
                            if dx * dx + dy * dy > 0.0025:
                                if c_start_f > 1:
                                    _keyframe_rotation(st["proxy"], max(1, c_start_f - 1), st["rot"], "CONSTANT")
                                new_rot = st["rot"].copy()
                                new_rot.z = _yaw_toward_blender_delta(dx, dy)
                                st["rot"] = new_rot
                                _keyframe_rotation(st["proxy"], c_start_f, new_rot, "CONSTANT")

                            st["pos"] = actual_dest.copy()
                            if arrived:
                                if tr.align_on_arrive == "PropSleepDirection":
                                    new_rot = st["rot"].copy()
                                    new_rot.z = _yaw_toward_blender_delta(0.0, -1.0)
                                    st["rot"] = new_rot
                                    _keyframe_rotation(st["proxy"], c_arrive_f, new_rot, "CONSTANT")
                                if tr.arrive_look_mode != "None":
                                    alook = _resolve_target_blender_pos(
                                        tr.arrive_look_mode,
                                        tr.arrive_look_marker,
                                        tr.arrive_look_actor,
                                        tr.arrive_look_actor,
                                        [0.0, 0.0, 0.0],
                                        stage_name,
                                        actor_states,
                                        root_col,
                                        stage_props_cache,
                                        resource_root,
                                    )
                                    if alook is not None:
                                        adx = alook.x - st["pos"].x
                                        ady = alook.y - st["pos"].y
                                        if adx * adx + ady * ady > 1e-5:
                                            new_rot = st["rot"].copy()
                                            new_rot.z = _yaw_toward_blender_delta(adx, ady)
                                            st["rot"] = new_rot
                                            _keyframe_rotation(st["proxy"], c_arrive_f, new_rot, "CONSTANT")
                                arrive_bank = (tr.arrive_audio_custom or "").strip() or tr.arrive_audio_bank
                                if arrive_bank:
                                    snd_path = scenario_properties.get_sound_bank_filepath(arrive_bank)
                                    if snd_path:
                                        _add_vse_sound_strip(
                                            scene,
                                            f"P{idx + 1}_ACT_{tr.clip_id or tr.target_actor}_A",
                                            snd_path,
                                            c_arrive_f,
                                            tr.arrive_audio_volume,
                                            audio_channel_cursor,
                                        )
                                        audio_channel_cursor = min(30, audio_channel_cursor + 1)
                                if tr.clear_flying_on_arrive:
                                    st["flying"] = False
                                if tr.hide_on_arrive or tr.despawn_on_arrive:
                                    st["visible"] = False
                                    if tr.despawn_on_arrive:
                                        st["spawned"] = False
                                    _keyframe_visibility(st["proxy"], c_arrive_f, False)
                    else:
                        if tr.use_duration_sec and tr.duration_sec > 0.0:
                            clip_end_sec = clip_start_sec + float(tr.duration_sec)
                        elif tr.use_end_sec and tr.end_sec > clip_start_sec:
                            clip_end_sec = float(tr.end_sec)
                        elif tr.wait_action_done:
                            clip_end_sec = clip_start_sec + 0.75

                    if tr.clip_id.strip():
                        phase_completed_clips[tr.clip_id.strip()] = clip_end_sec

            elif tr.kind == "ActorPath" and tr.target_actor and tr.pos_path:
                st = actor_states.get(tr.target_actor)
                if st:
                    span = max(1, t_end - t_start)
                    sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                    last_pos = st["pos"].copy()
                    last_rot = st["rot"].copy()
                    for idx_f, f in enumerate(sample_frames):
                        ratio = (f - t_start) / span
                        local_sec = (f - start_f) / fps
                        u = _eval_ease(tr.ease, ratio)
                        base_pos = _eval_curve_world_point(tr.pos_path, u)
                        if base_pos is None:
                            continue
                        hover_z = math.sin(local_sec * tr.hover_freq) * tr.hover_amp if tr.hover_amp > 0.0 else 0.0
                        pos = base_pos + Vector((0.0, 0.0, hover_z))
                        interp = "CONSTANT" if idx_f == len(sample_frames) - 1 else "LINEAR"
                        _keyframe_location(st["proxy"], f, pos, interp)
                        last_pos = pos
                        if tr.spin_yaw_speed != 0.0 or tr.pitch_amp != 0.0:
                            pitch = math.sin(local_sec * tr.pitch_freq) * tr.pitch_amp if tr.pitch_amp != 0.0 else 0.0
                            yaw = local_sec * tr.spin_yaw_speed
                            rot = Euler((-pitch, 0.0, -yaw), "XYZ")
                            _keyframe_rotation(st["proxy"], f, rot, interp)
                            last_rot = rot
                    st["pos"] = last_pos
                    st["rot"] = last_rot

            elif tr.kind == "ActorBlinkSwap":
                from_st = actor_states.get(tr.blink_from_actor)
                to_st = actor_states.get(tr.blink_to_actor)
                if from_st or to_st:
                    span = max(1, t_end - t_start)
                    sample_frames = list(range(t_start, t_end, 2)) + [t_end]
                    for f in sample_frames:
                        ratio = (f - t_start) / span
                        show_to = ratio >= tr.blink_end_ratio or (math.sin(ratio * tr.blink_freq) >= 0.0)
                        if from_st:
                            from_st["visible"] = not show_to
                            _keyframe_visibility(from_st["proxy"], f, not show_to)
                        if to_st:
                            to_st["visible"] = show_to
                            _keyframe_visibility(to_st["proxy"], f, show_to)

            elif tr.kind == "CustomTrack":
                handler = tr.custom_handler
                span = max(1, t_end - t_start)
                if handler in ("rev_lift_off", "rev_hover", "rev_return_to_bed"):
                    fam_names = ["player", "monkey_ewa", "monkey_koa", "aru", "ewa", "koa"]
                    sample_frames = list(range(t_start, t_end, 3)) + [t_end]
                    for name in fam_names:
                        st = actor_states.get(name)
                        if not st:
                            continue
                        base_pos = st["initial_pos"]
                        for idx_f, f in enumerate(sample_frames):
                            u = (f - t_start) / span
                            interp = "CONSTANT" if idx_f == len(sample_frames) - 1 else "LINEAR"
                            if handler == "rev_lift_off":
                                s = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
                                pos = base_pos + Vector((0.0, 0.0, 1.85 * s))
                                rot = Euler((-math.pi * 0.5 * s, 0.0, 0.0), "XYZ")
                            elif handler == "rev_hover":
                                bob = math.sin(u * math.pi * 4.0) * 0.16
                                pos = base_pos + Vector((0.0, 0.0, 1.85 + bob))
                                rot = Euler((-math.pi * 0.5, 0.0, 0.0), "XYZ")
                            else:
                                s = 1.0 - (u * u * u * (u * (u * 6.0 - 15.0) + 10.0))
                                pos = base_pos + Vector((0.0, 0.0, 1.85 * s))
                                rot = Euler((-math.pi * 0.5 * s, 0.0, 0.0), "XYZ")
                            _keyframe_location(st["proxy"], f, pos, interp)
                            _keyframe_rotation(st["proxy"], f, rot, interp)
                            st["pos"] = pos
                            st["rot"] = rot
                elif handler == "day1_abduct_aliens":
                    ufo_st = actor_states.get("ufo")
                    target_z = ufo_st["pos"].z if ufo_st else 15.0
                    for aname in ("alien_alpha", "alien_beta"):
                        st = actor_states.get(aname)
                        if st:
                            start_pos = st["pos"].copy()
                            end_pos = Vector((start_pos.x, start_pos.y, target_z))
                            _keyframe_location(st["proxy"], t_start, start_pos, "LINEAR")
                            _keyframe_location(st["proxy"], t_end, end_pos, "CONSTANT")
                            _keyframe_visibility(st["proxy"], t_end, False)
                            st["pos"] = end_pos
                            st["visible"] = False
                elif handler in ("day1_gather_around", "intro_gather_hunger"):
                    fam = [n for n in ("player", "ewa", "koa", "monkey_ewa", "monkey_koa") if n in actor_states]
                    if fam:
                        center = sum((actor_states[n]["pos"] for n in fam), Vector((0.0, 0.0, 0.0))) / len(fam)
                        for n in fam:
                            st = actor_states[n]
                            delta = center - st["pos"]
                            delta.z = 0.0
                            if delta.length > 1.0:
                                dest = st["pos"] + delta.normalized() * (delta.length - 1.0)
                            else:
                                dest = st["pos"].copy()
                            _keyframe_location(st["proxy"], t_start, st["pos"], "LINEAR")
                            _keyframe_location(st["proxy"], t_end, dest, "CONSTANT")
                            st["pos"] = dest

        # 4. Fire remaining timed events (at_sec > 0)
        for ev_idx, ev in sorted_events:
            if ev.at_sec > 1e-5:
                ev_frame = start_f + int(round(float(ev.at_sec) * fps))
                _apply_event(ev, ev_frame, stage_name, end_f)

        if bound_cam:
            marker.camera = bound_cam
            if idx == 0:
                scene.camera = bound_cam

    scene.frame_set(1)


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


class SCENARIO_OT_clear_preview(Operator):
    bl_idname = "scenario_director.clear_preview"
    bl_label = "Clear Preview"
    bl_description = "Remove preview proxies, timeline markers, and VSE strips, restoring source objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        col = scenario_properties.find_scenario_collection(context)
        _clear_preview_artifacts(context.scene, col)
        self.report({"INFO"}, "Cleared scenario timeline preview")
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
        if item.kind in ("ActorMove", "ActorPath"):
            detail = item.target_actor
        elif item.kind == "ActorAction":
            detail = f"{item.target_actor} ({item.clip_id})" if item.clip_id else item.target_actor
        elif item.kind == "CustomTrack":
            detail = item.custom_handler
        else:
            detail = item.pos_mode
        layout.label(text=f"[{item.kind}] {detail}", icon="ANIM")


class SCENARIO_UL_events(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        if item.op == "CallHook":
            target = item.hook_name
        elif item.op == "CameraShake":
            target = f"{item.shake_duration:.2f}s"
        else:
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
        act.operator("scenario_director.clear_preview", text="", icon="X")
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
        box_cfg.prop(d, "keep_fade_out_on_end")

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
            elif tr.kind == "ActorAction":
                tbox.prop(tr, "clip_id")
                tbox.prop(tr, "target_actor")
                tbox.prop(tr, "start_sec")
                tbox.prop(tr, "after_clip_id")
                if tr.after_clip_id.strip():
                    tbox.prop(tr, "after_delay")
                tbox.prop(tr, "use_duration_sec")
                if tr.use_duration_sec:
                    tbox.prop(tr, "duration_sec")
                tbox.prop(tr, "use_end_sec")
                if tr.use_end_sec:
                    tbox.prop(tr, "end_sec")
                tbox.prop(tr, "wait_action_done")
                tbox.prop(tr, "action_has_move")
                if tr.action_has_move:
                    mbox = tbox.box()
                    mbox.label(text="Movement")
                    mbox.prop(tr, "move_target_mode")
                    if tr.move_target_mode == "Marker":
                        mbox.prop(tr, "dest_marker")
                    elif tr.move_target_mode == "Prop":
                        mbox.prop(tr, "dest_prop_name")
                    elif tr.move_target_mode in ("Actor", "ActorInitialPos"):
                        mbox.prop(tr, "dest_actor_name")
                    else:
                        mbox.prop(tr, "dest_position")
                    mbox.prop(tr, "move_style")
                    mbox.prop(tr, "move_speed")
                    mbox.prop(tr, "move_run")
                    mbox.prop(tr, "arrival_radius")
                    mbox.prop(tr, "snap_on_arrive")
                    mbox.prop(tr, "align_on_arrive")
                    mbox.prop(tr, "hide_on_arrive")
                    mbox.prop(tr, "min_gap_actor")
                    if tr.min_gap_actor.strip():
                        mbox.prop(tr, "min_gap_distance")
                sbox = tbox.box()
                sbox.label(text="On Start (Anim + 3D Audio)")
                sbox.prop(tr, "start_action")
                sbox.prop(tr, "start_jump")
                sbox.prop(tr, "start_audio_bank")
                sbox.prop(tr, "start_audio_custom")
                sbox.prop(tr, "start_look_mode")
                if tr.start_look_mode in ("Actor", "Prop"):
                    sbox.prop(tr, "start_look_actor")
                elif tr.start_look_mode == "Marker":
                    sbox.prop(tr, "start_look_marker")
                sbox.prop(tr, "start_face")
                sbox.prop(tr, "start_emoji_1")
                sbox.prop(tr, "start_emoji_2")
                if tr.action_has_move:
                    abox = tbox.box()
                    abox.label(text="On Arrive (Anim + 3D Audio)")
                    abox.prop(tr, "arrive_action")
                    abox.prop(tr, "arrive_jump")
                    abox.prop(tr, "arrive_audio_bank")
                    abox.prop(tr, "arrive_audio_custom")
                    abox.prop(tr, "arrive_look_mode")
                    if tr.arrive_look_mode in ("Actor", "Prop"):
                        abox.prop(tr, "arrive_look_actor")
                    elif tr.arrive_look_mode == "Marker":
                        abox.prop(tr, "arrive_look_marker")
                    abox.prop(tr, "arrive_face")
                    abox.prop(tr, "arrive_emoji_1")
                    abox.prop(tr, "arrive_emoji_2")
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
            elif tr.kind == "CustomTrack":
                tbox.prop(tr, "custom_handler")
                tbox.prop(tr, "start_sec")
                tbox.prop(tr, "use_end_sec")
                if tr.use_end_sec:
                    tbox.prop(tr, "end_sec")
                tbox.prop(tr, "custom_params_json")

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
            elif ev.op == "CallHook":
                ebox.prop(ev, "hook_name")
                ebox.prop(ev, "hook_params_json")
            elif ev.op == "CameraShake":
                ebox.prop(ev, "shake_duration")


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
    SCENARIO_OT_clear_preview,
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
