import json
import math
import os
from collections import OrderedDict
from pathlib import Path

import bpy
from mathutils import Vector

from . import scenario_properties


def _convert_axis(vec):
    return [float(vec[0]), float(vec[2]), float(vec[1])]


def _obj_world_pos(obj):
    loc = obj.matrix_world.to_translation()
    if obj.parent is None and loc.length < 1e-6 < obj.location.length:
        return obj.location.copy()
    return loc


def _convert_location(obj):
    return _convert_axis(_obj_world_pos(obj))


def _convert_rotation(obj, rx=0.0, ry=0.0, rz=0.0):
    euler = list(obj.rotation_euler)
    euler[0] = math.radians(rx) - euler[0]
    euler[1] = math.radians(ry) - euler[1]
    euler[2] = math.radians(rz) - euler[2]
    return _convert_axis(euler)


def _convert_scale(obj):
    return _convert_axis(obj.scale)


def _convert_light_color(obj):
    energy = float(obj.data.energy)
    color = list(obj.data.color)
    return [energy * float(c) for c in color]


def _collect_objects(col, out_list):
    out_list.extend(list(col.objects))
    for child in col.children:
        _collect_objects(child, out_list)


def _get_subcollection(root_col, name):
    for child in root_col.children:
        if child.name == name:
            return child
    return None


def _is_by_event(obj):
    props = getattr(obj, "scenario_object", None)
    return props is not None and props.spawn_mode == "BY_EVENT"


def _resolve_bank_name(enum_val, custom_val):
    custom = (custom_val or "").strip()
    return custom if custom else (enum_val or "").strip()


def _split_csv(val):
    return [tok.strip() for tok in (val or "").split(",") if tok.strip()]


def _export_curve_path(curve_obj):
    if curve_obj.type != "CURVE" or not curve_obj.data.splines:
        return None
    spline = curve_obj.data.splines[0]
    mat = curve_obj.matrix_world
    if spline.type == "BEZIER" and len(spline.bezier_points) >= 2:
        pts = spline.bezier_points
        flat = []
        for idx in range(len(pts) - 1):
            p0 = mat @ pts[idx].co
            h0_r = mat @ pts[idx].handle_right
            h1_l = mat @ pts[idx + 1].handle_left
            p1 = mat @ pts[idx + 1].co
            if idx == 0:
                flat.append(_convert_axis(p0))
            flat.append(_convert_axis(h0_r))
            flat.append(_convert_axis(h1_l))
            flat.append(_convert_axis(p1))
        return OrderedDict({"_kind": "CubicBezier", "_points": flat})
    elif len(spline.points) >= 1:
        pts = [_convert_axis(mat @ Vector(p.co[:3])) for p in spline.points]
        return OrderedDict({"_kind": "Polyline", "_points": pts})
    return None


def _export_move_target(mode, marker_obj, prop_name, actor_name, fixed_pos):
    if mode == "Marker" and marker_obj is not None:
        return OrderedDict({"_target_mode": "Marker", "_marker": marker_obj.name})
    if mode == "Prop":
        return OrderedDict({"_target_mode": "Prop", "_prop_name": prop_name, "_offset": [0.0, 0.0, 0.0]})
    if mode == "ActorInitialPos":
        return OrderedDict({"_target_mode": "ActorInitialPos", "_actor": actor_name})
    if mode == "Actor":
        return OrderedDict({"_target_mode": "Actor", "_actor": actor_name})
    return OrderedDict({"_target_mode": "Position", "_position": [float(fixed_pos[0]), float(fixed_pos[1]), float(fixed_pos[2])]})


def _export_track(track):
    kind = track.kind
    if kind == "Camera":
        # Position source
        if track.pos_mode == "Fixed":
            pos_vec = _convert_location(track.camera_object) if track.camera_object else list(track.pos_fixed)
            pos_src = OrderedDict({"_pos_mode": "Fixed", "_position": [float(x) for x in pos_vec]})
        elif track.pos_mode == "Marker" and track.pos_marker:
            pos_src = OrderedDict({"_pos_mode": "Marker", "_marker": track.pos_marker.name})
        elif track.pos_mode == "Lerp":
            from_v = _convert_location(track.pos_marker) if track.pos_marker else list(track.pos_fixed)
            to_v = _convert_location(track.pos_to_marker) if track.pos_to_marker else list(track.pos_to_fixed)
            pos_src = OrderedDict({
                "_pos_mode": "Lerp",
                "_from": [float(x) for x in from_v],
                "_to": [float(x) for x in to_v],
                "_ease": track.ease,
            })
        elif track.pos_mode == "Path" and track.pos_path:
            pos_src = OrderedDict({"_pos_mode": "Path", "_path": track.pos_path.name, "_ease": track.ease})
        elif track.pos_mode == "ActorOffset":
            pos_src = OrderedDict({
                "_pos_mode": "ActorOffset",
                "_actor": track.pos_actor,
                "_offset": [float(x) for x in track.pos_offset],
            })
        else:
            pos_src = OrderedDict({"_pos_mode": "Fixed", "_position": [float(x) for x in track.pos_fixed]})

        # Rotation / LookAt source
        if track.rot_mode == "FixedEuler":
            if track.camera_object and track.camera_object.type == "CAMERA":
                rot_vec = _convert_rotation(track.camera_object, rx=90.0)
            else:
                rot_vec = list(track.rot_fixed)
            rot_src = OrderedDict({"_rot_mode": "FixedEuler", "_rotation": [float(x) for x in rot_vec]})
        elif track.rot_mode == "LookAtFixed":
            target_v = _convert_location(track.look_target_obj) if track.look_target_obj else list(track.look_fixed)
            rot_src = OrderedDict({
                "_rot_mode": "LookAtFixed",
                "_target": [float(x) for x in target_v],
                "_roll": float(track.camera_roll),
            })
        elif track.rot_mode == "LookAtLerp":
            from_v = _convert_location(track.look_target_obj) if track.look_target_obj else list(track.look_fixed)
            to_v = _convert_location(track.look_target_to_obj) if track.look_target_to_obj else list(track.look_to_fixed)
            rot_src = OrderedDict({
                "_rot_mode": "LookAtLerp",
                "_from": [float(x) for x in from_v],
                "_to": [float(x) for x in to_v],
                "_ease": track.ease,
                "_roll": float(track.camera_roll),
            })
        elif track.rot_mode == "LookAtActor":
            rot_src = OrderedDict({
                "_rot_mode": "LookAtActor",
                "_actor": track.look_actor,
                "_offset": [float(x) for x in track.look_offset],
                "_roll": float(track.camera_roll),
            })
        elif track.rot_mode == "LookAtPath" and track.look_path:
            rot_src = OrderedDict({
                "_rot_mode": "LookAtPath",
                "_path": track.look_path.name,
                "_ease": track.ease,
                "_roll": float(track.camera_roll),
            })
        else:
            rot_src = OrderedDict({"_rot_mode": "FixedEuler", "_rotation": [float(x) for x in track.rot_fixed]})

        item = OrderedDict({
            "_kind": "Camera",
            "_start": float(track.start_sec),
            "_position": pos_src,
            "_rotation": rot_src,
        })
        if track.use_end_sec:
            item["_end"] = float(track.end_sec)
        return item

    if kind == "ActorMove":
        item = OrderedDict({
            "_kind": "ActorMove",
            "_target": track.target_actor,
            "_start": float(track.start_sec),
            "_destination": _export_move_target(
                track.move_target_mode,
                track.dest_marker,
                track.dest_prop_name,
                track.dest_actor_name,
                track.dest_position,
            ),
            "_style": track.move_style,
            "_speed": float(track.move_speed),
            "_run": bool(track.move_run),
            "_arrival_radius": float(track.arrival_radius),
            "_clear_flying_on_arrive": bool(track.clear_flying_on_arrive),
            "_hide_on_arrive": bool(track.hide_on_arrive),
            "_despawn_on_arrive": bool(track.despawn_on_arrive),
        })
        if track.use_end_sec:
            item["_end"] = float(track.end_sec)
        if track.min_gap_actor.strip():
            item["_min_gap_actor"] = track.min_gap_actor.strip()
            item["_min_gap_distance"] = float(track.min_gap_distance)
        return item

    if kind == "ActorAction":
        def _export_beat(prefix):
            action_val = getattr(track, f"{prefix}_action")
            jump_val = bool(getattr(track, f"{prefix}_jump"))
            audio_val = _resolve_bank_name(
                getattr(track, f"{prefix}_audio_bank"),
                getattr(track, f"{prefix}_audio_custom"),
            )
            look_mode = getattr(track, f"{prefix}_look_mode")
            face_val = getattr(track, f"{prefix}_face")
            icons = [e for e in (getattr(track, f"{prefix}_emoji_1"), getattr(track, f"{prefix}_emoji_2")) if e]
            if not action_val and not jump_val and not audio_val and look_mode == "None" and not face_val and not icons:
                return None
            beat = OrderedDict()
            if action_val:
                beat["_action"] = action_val
                beat["_action_speed"] = float(getattr(track, f"{prefix}_action_speed"))
            if jump_val:
                beat["_jump"] = True
            if audio_val:
                beat["_audio_bank"] = audio_val
                beat["_audio_volume"] = float(getattr(track, f"{prefix}_audio_volume"))
            if look_mode != "None":
                look_actor_prop = getattr(track, f"{prefix}_look_actor")
                look_marker = getattr(track, f"{prefix}_look_marker")
                beat["_look_at"] = _export_move_target(
                    look_mode, look_marker, look_actor_prop, look_actor_prop, [0.0, 0.0, 0.0]
                )
            if face_val:
                beat["_face"] = face_val
                beat["_face_duration"] = float(getattr(track, f"{prefix}_face_duration"))
            if icons:
                beat["_bubble_icons"] = icons
                beat["_bubble_duration"] = float(getattr(track, f"{prefix}_bubble_duration"))
                beat["_bubble_icon_size"] = 74.0 if len(icons) == 1 else 64.0
            return beat

        item = OrderedDict({
            "_kind": "ActorAction",
            "_target": track.target_actor,
            "_start": float(track.start_sec),
        })
        if track.clip_id.strip():
            item["_clip_id"] = track.clip_id.strip()
        if track.use_end_sec:
            item["_end"] = float(track.end_sec)
        if track.use_duration_sec and track.duration_sec > 0.0:
            item["_duration"] = float(track.duration_sec)
        if track.after_clip_id.strip():
            item["_after_clip_id"] = track.after_clip_id.strip()
            if track.after_delay > 0.0:
                item["_after_delay"] = float(track.after_delay)
        if track.action_has_move:
            item["_destination"] = _export_move_target(
                track.move_target_mode,
                track.dest_marker,
                track.dest_prop_name,
                track.dest_actor_name,
                track.dest_position,
            )
            item["_style"] = track.move_style
            item["_speed"] = float(track.move_speed)
            item["_run"] = bool(track.move_run)
            item["_arrival_radius"] = float(track.arrival_radius)
            if track.snap_on_arrive:
                item["_snap_on_arrive"] = True
            if track.align_on_arrive != "None":
                item["_align_on_arrive"] = track.align_on_arrive
            if track.clear_flying_on_arrive:
                item["_clear_flying_on_arrive"] = True
            if track.hide_on_arrive:
                item["_hide_on_arrive"] = True
            if track.despawn_on_arrive:
                item["_despawn_on_arrive"] = True
            if track.min_gap_actor.strip():
                item["_min_gap_actor"] = track.min_gap_actor.strip()
                item["_min_gap_distance"] = float(track.min_gap_distance)
        if track.wait_action_done:
            item["_wait_action_done"] = True
        start_beat = _export_beat("start")
        if start_beat is not None:
            item["_on_start"] = start_beat
        arrive_beat = _export_beat("arrive")
        if arrive_beat is not None:
            item["_on_arrive"] = arrive_beat
        return item

    if kind == "ActorPath":
        item = OrderedDict({
            "_kind": "ActorPath",
            "_target": track.target_actor,
            "_start": float(track.start_sec),
            "_path": track.pos_path.name if track.pos_path else "",
            "_ease": track.ease,
            "_hover_amp": float(track.hover_amp),
            "_hover_freq": float(track.hover_freq),
            "_spin_yaw_speed": float(track.spin_yaw_speed),
            "_pitch_amp": float(track.pitch_amp),
            "_pitch_freq": float(track.pitch_freq),
        })
        if track.use_end_sec:
            item["_end"] = float(track.end_sec)
        return item

    if kind == "TimeOfDay":
        return OrderedDict({
            "_kind": "TimeOfDay",
            "_from": float(track.tod_from),
            "_to": float(track.tod_to),
            "_wrap_midnight": bool(track.tod_wrap_midnight),
            "_ease": track.ease,
        })

    if kind == "BeamEnvelope":
        return OrderedDict({
            "_kind": "BeamEnvelope",
            "_fx_templates": _split_csv(track.beam_templates_csv),
            "_fade_out": bool(track.beam_fade_out),
        })

    if kind == "ActorBlinkSwap":
        return OrderedDict({
            "_kind": "ActorBlinkSwap",
            "_from_actor": track.blink_from_actor,
            "_to_actor": track.blink_to_actor,
            "_blink_end_ratio": float(track.blink_end_ratio),
            "_blink_freq": float(track.blink_freq),
        })

    if kind == "CustomTrack":
        params = {}
        raw_params = (track.custom_params_json or "").strip()
        if raw_params:
            try:
                params = json.loads(raw_params)
            except Exception:
                params = {}
        return OrderedDict({
            "_kind": "CustomTrack",
            "_id": track.name,
            "_handler": track.custom_handler,
            "_start": float(track.start_sec),
            "_end": float(track.end_sec) if track.use_end_sec else 0.0,
            "_params": params,
        })

    return None


def _export_event(ev):
    op = ev.op
    payload = OrderedDict({"_op": op})
    if op == "SpawnActor":
        payload["_template"] = ev.template_name
        if ev.marker_obj:
            payload["_marker"] = ev.marker_obj.name
    elif op == "DespawnActor":
        payload["_target"] = ev.template_name or ev.targets_csv
    elif op == "SetVisible":
        payload["_targets"] = _split_csv(ev.targets_csv)
        payload["_visible"] = bool(ev.bool_value)
    elif op == "SetPlayerActive":
        payload["_active"] = bool(ev.bool_value)
    elif op == "TeleportActor":
        payload["_targets"] = _split_csv(ev.targets_csv)
        payload["_destination"] = _export_move_target(
            ev.dest_mode, ev.marker_obj, ev.dest_actor, ev.dest_actor, ev.dest_position
        )
        if ev.tri_flying != "KEEP":
            payload["_flying"] = ev.tri_flying == "TRUE"
        if ev.tri_ai_isolated != "KEEP":
            payload["_ai_isolated"] = ev.tri_ai_isolated == "TRUE"
    elif op in ("SpawnProp", "SpawnItem", "SpawnFx", "StopFx", "SpawnLight", "RemoveLight"):
        payload["_template"] = ev.template_name
    elif op == "DespawnProp":
        payload["_prop_name"] = ev.template_name
    elif op == "PlayAudio":
        payload["_bank"] = _resolve_bank_name(ev.audio_bank, ev.audio_bank_custom)
        if ev.audio_channel_id.strip():
            payload["_channel_id"] = ev.audio_channel_id.strip()
        payload["_loop"] = bool(ev.audio_loop)
        payload["_volume"] = float(ev.audio_volume)
    elif op == "PlayAudio3D":
        payload["_template"] = ev.template_name
        if ev.audio_channel_id.strip():
            payload["_channel_id"] = ev.audio_channel_id.strip()
    elif op == "StopAudio":
        if ev.audio_channel_id.strip():
            payload["_channel_id"] = ev.audio_channel_id.strip()
    elif op == "SetAction":
        payload["_targets"] = _split_csv(ev.targets_csv)
        payload["_action"] = ev.action_state
        payload["_speed"] = float(ev.action_speed)
        payload["_stop_move"] = bool(ev.stop_move)
    elif op in ("SetMoveIdle", "Jump"):
        payload["_targets"] = _split_csv(ev.targets_csv)
    elif op == "LookAt":
        payload["_targets"] = _split_csv(ev.targets_csv)
        payload["_look_target"] = _export_move_target(
            ev.dest_mode, ev.marker_obj, ev.dest_actor, ev.dest_actor, ev.dest_position
        )
    elif op == "SetFace":
        payload["_targets"] = _split_csv(ev.targets_csv)
        payload["_expression"] = ev.face_expression
        payload["_duration"] = float(ev.duration_sec)
    elif op == "ShowBubble":
        payload["_target"] = ev.targets_csv.strip()
        icons = [ic for ic in (ev.emoji_1, ev.emoji_2, ev.emoji_3) if ic]
        payload["_icons"] = icons
        payload["_duration"] = float(ev.duration_sec)
        payload["_icon_size"] = float(ev.icon_size)
    elif op == "ClearBubble":
        payload["_target"] = ev.targets_csv.strip()
    elif op == "SetTimeOfDay":
        payload["_hour"] = float(ev.hour)
    elif op == "FadeInAuto":
        pass
    elif op == "FadeOutManual":
        if ev.duration_sec > 0.0:
            payload["_duration"] = float(ev.duration_sec)
    elif op == "RequestStage":
        payload["_game_scene_data_name"] = ev.stage_name
    elif op == "CallHook":
        payload["_hook"] = ev.hook_name
        params = {}
        raw_params = (ev.hook_params_json or "").strip()
        if raw_params:
            try:
                params = json.loads(raw_params)
            except Exception:
                params = {}
        payload["_params"] = params
    elif op == "CameraShake":
        payload["_duration"] = float(ev.shake_duration)

    return OrderedDict({"_at": float(ev.at_sec), "_op": payload})


def build_scenario_director_dict(asset_collection, asset_info_cls):
    """Exports `_director` from `asset_collection.scenario_director` + `_markers/_paths/_fx/_audio`."""
    director_props = getattr(asset_collection, "scenario_director", None)
    if director_props is None or not director_props.enabled:
        return None

    try:
        if bpy.context and getattr(bpy.context, "view_layer", None):
            bpy.context.view_layer.update()
    except Exception:
        pass

    markers = OrderedDict()
    markers_col = _get_subcollection(asset_collection, "_markers")
    if markers_col:
        objs = []
        _collect_objects(markers_col, objs)
        for obj in objs:
            so = getattr(obj, "scenario_object", None)
            entry = OrderedDict({
                "_position": _convert_location(obj),
                "_rotation": _convert_rotation(obj),
                "_snap_ground": bool(so.snap_ground) if so else False,
            })
            if so and so.marker_prop_ref.strip():
                entry["_prop_ref"] = so.marker_prop_ref.strip()
            if so and any(abs(v) > 1e-6 for v in so.marker_offset):
                entry["_offset"] = [float(v) for v in so.marker_offset]
            markers[obj.name] = entry

    paths = OrderedDict()
    paths_col = _get_subcollection(asset_collection, "_paths")
    if paths_col:
        objs = []
        _collect_objects(paths_col, objs)
        for obj in objs:
            path_data = _export_curve_path(obj)
            if path_data:
                paths[obj.name] = path_data

    # Spawn templates (ByEvent characters/props/items + _fx + _audio)
    actors_tpl = OrderedDict()
    props_tpl = OrderedDict()
    items_tpl = OrderedDict()
    fx_tpl = OrderedDict()
    lights_tpl = OrderedDict()
    audio_3d_tpl = OrderedDict()

    chars_col = _get_subcollection(asset_collection, "_characters")
    if chars_col:
        objs = []
        _collect_objects(chars_col, objs)
        for obj in objs:
            if not _is_by_event(obj):
                continue
            if obj.instance_collection is None or obj.instance_collection.asset_data is None:
                continue
            so = obj.scenario_object
            info = asset_info_cls(obj.instance_collection)
            actors_tpl[obj.name] = OrderedDict({
                "_character_data_name": info.asset_namepath,
                "_position": _convert_location(obj),
                "_rotation": _convert_rotation(obj),
                "_scale": _convert_scale(obj),
                "_snap_ground": bool(so.snap_ground),
                "_invincible": bool(so.invincible),
                "_flying": bool(so.flying),
                "_ai_isolated": bool(so.ai_isolated),
                "_visible": bool(so.initial_visible),
                "_cleanup": so.cleanup_policy,
            })

    props_col = _get_subcollection(asset_collection, "_props")
    if props_col:
        objs = []
        _collect_objects(props_col, objs)
        for obj in objs:
            if not _is_by_event(obj):
                continue
            if obj.instance_collection is None or obj.instance_collection.asset_data is None:
                continue
            info = asset_info_cls(obj.instance_collection)
            props_tpl[obj.name] = OrderedDict({
                "_prop_data_name": info.asset_namepath,
                "_position": _convert_location(obj),
                "_rotation": _convert_rotation(obj),
                "_scale": _convert_scale(obj),
            })

    items_col = _get_subcollection(asset_collection, "_items")
    if items_col:
        objs = []
        _collect_objects(items_col, objs)
        for obj in objs:
            if not _is_by_event(obj):
                continue
            if obj.instance_collection is None or obj.instance_collection.asset_data is None:
                continue
            info = asset_info_cls(obj.instance_collection)
            items_tpl[obj.name] = OrderedDict({
                "_item_data_name": info.asset_namepath,
                "_position": _convert_location(obj),
                "_rotation": _convert_rotation(obj),
                "_scale": _convert_scale(obj),
            })

    fx_col = _get_subcollection(asset_collection, "_fx")
    if fx_col:
        objs = []
        _collect_objects(fx_col, objs)
        for obj in objs:
            if obj.type == "LIGHT" and obj.data.type == "POINT":
                lights_tpl[obj.name] = OrderedDict({
                    "_light_position": _convert_location(obj),
                    "_radius": float(obj.data.shadow_soft_size),
                    "_light_color": _convert_light_color(obj),
                    "_cast_shadow": False,
                })
                continue
            so = getattr(obj, "scenario_object", None)
            if so is None:
                continue
            if so.fx_kind == "ParticleEffect":
                fx_name = (so.effect_data_custom or "").strip() or so.effect_data_name
                fx_tpl[obj.name] = OrderedDict({
                    "_kind": "ParticleEffect",
                    "_effect_data_name": fx_name,
                    "_position": _convert_location(obj),
                    "_snap_ground": bool(so.snap_ground),
                })
            elif so.fx_kind == "TeleportBeam":
                entry = OrderedDict({
                    "_kind": "TeleportBeam",
                    "_direction": so.beam_direction,
                    "_position": _convert_location(obj),
                    "_radius": float(so.beam_radius),
                    "_height": float(so.beam_height),
                    "_phase_offset": float(so.beam_phase_offset),
                })
                if so.beam_target_actor.strip():
                    entry["_target_actor"] = so.beam_target_actor.strip()
                if so.beam_height_to_actor.strip():
                    entry["_height_to_actor"] = so.beam_height_to_actor.strip()
                fx_tpl[obj.name] = entry
            elif so.fx_kind == "EvolutionBeam":
                entry = OrderedDict({
                    "_kind": "EvolutionBeam",
                    "_position": _convert_location(obj),
                    "_height": float(so.beam_height),
                    "_radius": float(so.beam_radius),
                    "_phase_offset": float(so.beam_phase_offset),
                })
                if so.beam_prop_ref.strip():
                    entry["_prop_ref"] = so.beam_prop_ref.strip()
                fx_tpl[obj.name] = entry
            elif so.fx_kind == "Meteor":
                entry = OrderedDict({
                    "_kind": "Meteor",
                    "_meteor_kind": so.meteor_kind,
                    "_start_pos": _convert_location(so.meteor_start_marker) if so.meteor_start_marker else _convert_location(obj),
                    "_impact_pos": _convert_location(so.meteor_impact_marker) if so.meteor_impact_marker else _convert_location(obj),
                    "_launch_delay": float(so.meteor_launch_delay),
                    "_flight_duration": float(so.meteor_flight_duration),
                    "_trail_length": float(so.meteor_trail_length),
                    "_trail_radius": float(so.meteor_trail_radius),
                    "_payload_scale": float(so.meteor_payload_scale),
                    "_light_radius": float(so.meteor_light_radius),
                })
                if so.meteor_start_marker:
                    entry["_start_marker"] = so.meteor_start_marker.name
                if so.meteor_impact_marker:
                    entry["_impact_marker"] = so.meteor_impact_marker.name
                if so.meteor_spawn_prop_template.strip():
                    entry["_spawn_prop_template"] = so.meteor_spawn_prop_template.strip()
                if so.meteor_impact_audio_bank:
                    entry["_impact_audio_bank"] = so.meteor_impact_audio_bank
                fx_tpl[obj.name] = entry

    audio_col = _get_subcollection(asset_collection, "_audio")
    if audio_col:
        objs = []
        _collect_objects(audio_col, objs)
        for obj in objs:
            so = getattr(obj, "scenario_object", None)
            if so is None:
                continue
            bank = _resolve_bank_name(so.audio_bank, so.audio_bank_custom)
            min_dist = float(obj.data.distance_reference) if obj.type == "SPEAKER" else float(so.audio_min_distance)
            max_dist = float(obj.data.distance_max) if obj.type == "SPEAKER" else float(so.audio_max_distance)
            vol = float(obj.data.volume) if obj.type == "SPEAKER" else float(so.audio_volume)
            entry = OrderedDict({
                "_bank": bank,
                "_position": _convert_location(obj),
                "_min_distance": max(0.1, min_dist),
                "_max_distance": max(min_dist + 0.5, max_dist),
                "_volume": vol,
                "_loop": bool(so.audio_loop),
            })
            if so.audio_actor_ref.strip():
                entry["_actor_ref"] = so.audio_actor_ref.strip()
            if so.audio_marker_ref:
                entry["_marker"] = so.audio_marker_ref.name
            audio_3d_tpl[obj.name] = entry

    phases_out = []
    for phase in director_props.phases:
        active_spawns = []
        for sp in phase.active_spawns:
            sp_entry = OrderedDict({
                "_kind": sp.kind,
                "_template": sp.template_name,
                "_volume": float(sp.volume),
                "_persist_on_exit": bool(sp.persist_on_exit),
            })
            if sp.kind == "AudioLoop":
                bank = _resolve_bank_name(sp.audio_bank, sp.audio_bank_custom)
                if bank:
                    sp_entry["_audio_bank"] = bank
            active_spawns.append(sp_entry)

        tracks_out = []
        for tr in phase.tracks:
            tr_dict = _export_track(tr)
            if tr_dict is not None:
                tracks_out.append(tr_dict)

        events_out = [_export_event(ev) for ev in phase.events]
        events_out.sort(key=lambda e: e["_at"])

        phase_dict = OrderedDict({
            "_id": phase.phase_id,
            "_end_condition": phase.end_condition,
            "_fade_in_auto": bool(phase.fade_in_auto),
            "_active_spawns": active_spawns,
            "_tracks": tracks_out,
            "_events": events_out,
        })
        if phase.stage:
            phase_dict["_stage"] = phase.stage
        if phase.has_duration:
            phase_dict["_duration"] = float(phase.duration)
        if phase.next_phase.strip():
            phase_dict["_next_phase"] = phase.next_phase.strip()
        if phase.hide_player_mode == "HIDE":
            phase_dict["_hide_player"] = True
        elif phase.hide_player_mode == "SHOW":
            phase_dict["_hide_player"] = False
        phases_out.append(phase_dict)

    director_dict = OrderedDict({
        "_play_scenario_mode": bool(director_props.play_scenario_mode),
        "_fps": float(director_props.fps),
        "_restore_player_on_end": bool(director_props.restore_player_on_end),
        "_keep_fade_out_on_end": bool(director_props.keep_fade_out_on_end),
        "_markers": markers,
        "_paths": paths,
        "_spawn_templates": OrderedDict({
            "_actors": actors_tpl,
            "_props": props_tpl,
            "_items": items_tpl,
            "_fx": fx_tpl,
            "_lights": lights_tpl,
            "_audio_3d": audio_3d_tpl,
        }),
        "_phases": phases_out,
    })
    if director_props.next_scenario_on_end.strip():
        director_dict["_next_scenario_on_end"] = director_props.next_scenario_on_end.strip()
    return director_dict


def register_in_resources_txt(resource_root, export_filepath):
    """Ensures a newly exported scenario `.data` file is registered in `resources/resources.txt`."""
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
        return self._id_to_path.get(catalog_id, "StoneAge/game_data/scenario")


def quick_export_scenario_collection(asset_collection, context=None):
    """Exports ONLY `asset_collection` to `resources/game_data/scenario/.../<name>.data` without clearing the scene."""
    from . import export_game_data, utilities

    resource_root = scenario_properties.resolve_resource_root(context)
    if resource_root is None:
        raise RuntimeError("Could not resolve StoneAge resources/ directory.")

    lib_name = getattr(bpy.context.scene, "asset_library_name", "")
    if not lib_name and len(bpy.context.preferences.filepaths.asset_libraries) > 0:
        lib_name = bpy.context.preferences.filepaths.asset_libraries[0].name
    logger = utilities.create_logger(
        logger_name="scenario_quick_export",
        log_dirname=Path(os.path.split(__file__)[0], ".log").as_posix(),
        level="INFO",
    )
    catalog_lookup = _LightweightCatalogLookup(Path(resource_root) / "externals")
    export_mgr = export_game_data.AssetExportManager(logger, lib_name, catalog_lookup)

    asset_info = export_game_data.AssetInfo(asset_collection)
    game_data = export_mgr.get_game_data_scenario(asset_collection, asset_info)
    export_filepath = asset_info.get_asset_filepath(export_mgr.resource_path, ".data")
    export_mgr.write_to_file("quick export scenario", game_data, export_filepath)
    register_in_resources_txt(resource_root, export_filepath)
    return export_filepath
