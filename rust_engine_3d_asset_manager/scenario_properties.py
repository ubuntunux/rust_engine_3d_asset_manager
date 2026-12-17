import json
import os
from pathlib import Path
import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

# Engine-synced ActionAnimationState enum items (src/game_module/actors/character/data.rs)
ACTION_ANIMATION_ITEMS = [
    ("None", "None", "Clear action animation"),
    ("Attack", "Attack", "Attack"),
    ("Dance", "Dance", "Dance"),
    ("Dead", "Dead", "Dead"),
    ("PassedOut", "PassedOut", "Passed out"),
    ("Eating", "Eating", "Eating"),
    ("Hit", "Hit", "Hit"),
    ("Hungry", "Hungry", "Hungry"),
    ("Kick", "Kick", "Kick"),
    ("LayingDown", "LayingDown", "Laying down"),
    ("Pickup", "Pickup", "Pickup"),
    ("PowerAttack", "PowerAttack", "Power attack"),
    ("Sleep", "Sleep", "Sleep"),
    ("SleepNoSnoring", "SleepNoSnoring", "Sleep (no snoring)"),
    ("WakeUp", "WakeUp", "Wake up"),
    ("SkyGaze", "SkyGaze", "Sky gaze"),
    ("Worried", "Worried", "Worried"),
    ("Shiver", "Shiver", "Shiver"),
    ("InviteWave", "InviteWave", "Invite wave"),
    ("Hug", "Hug", "Hug"),
    ("Kiss", "Kiss", "Kiss"),
    ("StretchYawn", "StretchYawn", "Stretch yawn"),
    ("SweepClean", "SweepClean", "Sweep clean"),
    ("GroundDoodle", "GroundDoodle", "Ground doodle"),
    ("ChatGesture", "ChatGesture", "Chat gesture"),
    ("Victory", "Victory", "Victory"),
    ("Despair", "Despair", "Despair"),
    ("Threat", "Threat", "Threat"),
]

ACTION_OPT_ITEMS = [("", "(No Change)", "Do not trigger an action animation")] + ACTION_ANIMATION_ITEMS

FACE_EXPRESSION_ITEMS = [
    ("Normal", "Normal", "Normal face expression"),
    ("Blink", "Blink", "Blink"),
    ("Angry", "Angry", "Angry"),
    ("Pain", "Pain", "Pain"),
]

FACE_OPT_ITEMS = [("", "(No Change)", "Do not override face expression")] + FACE_EXPRESSION_ITEMS

ACTION_ALIGN_ITEMS = [
    ("None", "None", "Keep current facing direction"),
    ("PropSleepDirection", "Prop Sleep Direction", "Align to bed/prop local -Z sleep axis"),
    ("PropForward", "Prop Forward", "Align to prop local +Z forward axis"),
    ("MarkerRotation", "Marker Rotation", "Align to destination marker yaw"),
]

BEAT_LOOK_MODE_ITEMS = [
    ("None", "None", "No look-at change"),
    ("Actor", "Actor", "Look at another actor"),
    ("Marker", "Marker", "Look at a marker Empty"),
    ("Prop", "Prop", "Look at a prop by name"),
]

EMOJI_MATERIAL_ITEMS = [
    ("", "(None)", "No emoji icon"),
    ("ui/emoji/hungry", "Hungry", "Hungry emoji"),
    ("ui/emoji/surprise", "Surprise", "Surprise emoji"),
    ("ui/emoji/shiver", "Shiver", "Shiver emoji"),
    ("ui/emoji/exclamation", "Exclamation", "Exclamation emoji"),
    ("ui/emoji/question", "Question", "Question emoji"),
    ("ui/emoji/question_exclamation", "Question+Exclamation", "Question exclamation emoji"),
    ("ui/emoji/love", "Love", "Love emoji"),
    ("ui/emoji/good", "Good", "Good emoji"),
    ("ui/emoji/bad", "Bad", "Bad emoji"),
    ("ui/emoji/giggle", "Giggle", "Giggle emoji"),
    ("ui/emoji/sleep", "Sleep", "Sleep emoji"),
    ("ui/emoji/yawn", "Yawn", "Yawn emoji"),
    ("ui/emoji/evolution", "Evolution", "Evolution emoji"),
    ("ui/emoji/human", "Human", "Human emoji"),
    ("ui/emoji/monkey", "Monkey", "Monkey emoji"),
    ("ui/emoji/koa", "Koa", "Koa emoji"),
    ("ui/emoji/hug", "Hug", "Hug emoji"),
    ("ui/emoji/kiss", "Kiss", "Kiss emoji"),
    ("ui/emoji/dance", "Dance", "Dance emoji"),
    ("ui/emoji/shooting_star", "Shooting Star", "Shooting star emoji"),
    ("ui/emoji/sick_fever", "Sick Fever", "Sick fever emoji"),
    ("text:?", "Text '?'", "Styled '?' text"),
]

HOOK_ITEMS = [
    ("rev_init_beds", "Rev: Init Beds", "Place sleeping family on beds and isolate aliens"),
    ("rev_spawn_beams", "Rev: Spawn Beams", "Spawn evolution beams on family beds"),
    ("rev_clear_beams", "Rev: Clear Beams", "Clear evolution beams"),
    ("rev_settle_on_beds", "Rev: Settle On Beds", "Settle evolved family on beds"),
    ("rev_finish_evolution_and_restore", "Rev: Finish & Restore", "Swap player to human Aru and clean up transient actors"),
    ("day1_prepare_forest", "Day1: Prepare Forest", "Prepare forest ore veins, alien start, and hidden monolith/items"),
    ("day1_spawn_abduct_beams", "Day1: Spawn Abduct Beams", "Position UFO above aliens and spawn abduction beams"),
    ("day1_clear_teleport_beams", "Day1: Clear Teleport Beams", "Clear active teleport beams"),
    ("day1_spawn_berserk_raptor", "Day1: Spawn Berserk Raptor", "Spawn velociraptor and red power surge FX near stone vein"),
    ("day1_clear_berserk_and_meteors", "Day1: Clear Berserk & Meteors", "Ensure forest veins exist and clean up berserk raptor/lights"),
    ("day1_setup_home_wakeup", "Day1: Setup Home WakeUp", "Place human family on cave beds and trigger WakeUp"),
    ("day1_look_family_at_each_other", "Day1: Look At Each Other", "Face Aru, Ewa, and Koa toward each other"),
    ("day1_restore_family_and_next_scenario", "Day1: Restore Family", "Stop dance audio and release Ewa/Koa AI control"),
    ("intro_init_morning", "Intro: Init Morning", "Isolate family on beds in Sleep animation"),
    ("intro_finish_opening", "Intro: Finish Opening", "Face family together and trigger Hungry state"),
]

CUSTOM_TRACK_ITEMS = [
    ("rev_lift_off", "Rev: Lift Off", "Smoothly rotate and float family upward from beds"),
    ("rev_hover", "Rev: Hover & Evolution UI", "Hover family with bob/sway and drive evolution progress UI"),
    ("rev_return_to_bed", "Rev: Return To Bed", "Float family back down onto beds"),
    ("day1_abduct_aliens", "Day1: Abduct Aliens", "Raise aliens into UFO inside sustain teleport beams"),
    ("day1_drop_monolith", "Day1: Drop Monolith & Items", "Move UFO over drop site and lower monolith + stones + wood"),
    ("day1_ufo_ascent_fx", "Day1: UFO Ascent Light FX", "Pulse skyward ascent light tracking UFO"),
    ("day1_berserk_fx", "Day1: Berserk Surge Light FX", "Pulse crimson light between power stone and raptor"),
    ("day1_gather_around", "Day1: Gather Around", "Walk family toward shared center within 1.0m stop distance"),
    ("intro_tod_ramp", "Intro: WakeUp TOD Ramp", "Smoothly advance dawn toward early morning"),
    ("intro_gather_hunger", "Intro: Gather & Hunger Bubble", "Assemble monkey family and show hungry bubbles on arrival"),
]

EASE_ITEMS = [
    ("Smootherstep", "Smootherstep", "Quintic smoothstep easing"),
    ("Smoothstep", "Smoothstep", "Cubic smoothstep easing"),
    ("Linear", "Linear", "Linear interpolation"),
]

SCENARIO_CATALOG_UUID = "6dd421cf-af88-45ad-8f7b-9ea1d38d76cf"

_CACHE = {
    "resource_root": None,
    "sound_banks": [],
    "sound_bank_files": {},
    "effects": [],
    "effect_meta": {},
    "stages": [],
}


def resolve_resource_root(context=None):
    """Resolves the StoneAge `resources/` root path from the active Asset Library or blend filepath."""
    try:
        prefs = bpy.context.preferences.filepaths.asset_libraries
        lib_name = getattr(bpy.context.scene, "asset_library_name", "") if bpy.context.scene else ""
        lib = prefs.get(lib_name) if lib_name else (prefs[0] if len(prefs) > 0 else None)
        if lib and lib.path:
            ext_path = Path(os.path.normpath(lib.path))
            if ext_path.name == "externals" and ext_path.parent.exists():
                return ext_path.parent
    except Exception:
        pass

    blend_path = Path(bpy.data.filepath) if bpy.data.filepath else None
    if blend_path and blend_path.exists():
        for parent in blend_path.parents:
            if (parent / "sound_banks").is_dir() and (parent / "game_data").is_dir():
                return parent
    return None


def refresh_resource_catalog_cache(force=False):
    root = resolve_resource_root()
    if root is None:
        return None
    if not force and _CACHE["resource_root"] == str(root) and _CACHE["sound_banks"]:
        return root

    _CACHE["resource_root"] = str(root)

    # 1. Sound banks -> resolve actual audio source file under externals/sounds/
    bank_items = [("", "(None)", "No audio bank")]
    bank_files = {}
    bank_dir = root / "sound_banks"
    sounds_dir = root / "externals" / "sounds"
    if bank_dir.is_dir():
        for bank_file in sorted(bank_dir.rglob("*.bank")):
            rel = bank_file.relative_to(bank_dir).with_suffix("").as_posix()
            resolved_sound = None
            try:
                data = json.loads(bank_file.read_text(encoding="utf-8"))
                audio_names = data.get("_audio_names", [])
                if audio_names:
                    clip_rel = audio_names[0]
                    for ext in (".ogg", ".wav", ".mp3"):
                        cand = sounds_dir / f"{clip_rel}{ext}"
                        if cand.is_file():
                            resolved_sound = str(cand)
                            break
            except Exception:
                pass
            bank_files[rel] = resolved_sound
            desc = resolved_sound if resolved_sound else "Sound bank (audio source not found)"
            bank_items.append((rel, rel, desc))
    _CACHE["sound_banks"] = bank_items
    _CACHE["sound_bank_files"] = bank_files

    # 2. Effects (*.effect JSON)
    fx_items = [("", "(None)", "No particle effect")]
    fx_meta = {}
    fx_dir = root / "effects"
    if fx_dir.is_dir():
        for fx_file in sorted(fx_dir.rglob("*.effect")):
            rel = fx_file.relative_to(fx_dir).with_suffix("").as_posix()
            meta = {"volume_type": "Sphere", "radius": 0.75, "height": 1.5, "duration": 1.5}
            try:
                data = json.loads(fx_file.read_text(encoding="utf-8"))
                emitters = data.get("_emitter_data_create_infos", [])
                if emitters:
                    em = emitters[0]
                    vtype = em.get("_spawn_volume_type", "Sphere")
                    vinfo = em.get("_spawn_volume_info", [0.75, 0.75, 0.75, 0.75])
                    em_life = float(em.get("_emitter_lifetime", -1.0))
                    p_life = float(em.get("_particle_lifetime_max", 1.0))
                    meta["volume_type"] = vtype
                    meta["radius"] = max(0.25, float(vinfo[0]) if len(vinfo) > 0 else 0.75)
                    meta["height"] = max(0.5, float(vinfo[1]) if len(vinfo) > 1 else 1.5)
                    meta["duration"] = -1.0 if em_life < 0.0 else max(0.25, em_life + p_life)
            except Exception:
                pass
            fx_meta[rel] = meta
            fx_items.append((rel, rel, f"{meta['volume_type']} effect ({rel})"))
    _CACHE["effects"] = fx_items
    _CACHE["effect_meta"] = fx_meta

    # 3. Game scenes (stages)
    stage_items = [("", "(Current Stage)", "Keep current stage")]
    scenes_dir = root / "game_data" / "game_scenes"
    if scenes_dir.is_dir():
        for scene_file in sorted(scenes_dir.rglob("*.data")):
            rel = "game_scenes/" + scene_file.relative_to(scenes_dir).with_suffix("").as_posix()
            stage_items.append((rel, rel, f"Stage {rel}"))
    _CACHE["stages"] = stage_items
    return root


def get_sound_bank_filepath(bank_name):
    refresh_resource_catalog_cache(force=False)
    return _CACHE["sound_bank_files"].get(bank_name)


def get_effect_metadata(effect_name):
    refresh_resource_catalog_cache(force=False)
    return _CACHE["effect_meta"].get(
        effect_name,
        {"volume_type": "Sphere", "radius": 0.75, "height": 1.5, "duration": 1.5},
    )


def _enum_sound_banks(self, context):
    refresh_resource_catalog_cache(force=False)
    return _CACHE["sound_banks"] or [("", "(None)", "No audio banks found")]


def _enum_effects(self, context):
    refresh_resource_catalog_cache(force=False)
    return _CACHE["effects"] or [("", "(None)", "No effects found")]


def _enum_stages(self, context):
    refresh_resource_catalog_cache(force=False)
    return _CACHE["stages"] or [("", "(Current Stage)", "No stages found")]


def find_scenario_collection(context=None):
    """Finds the local root Scenario Asset Collection in the active Blender file."""
    ctx = context or bpy.context
    if ctx and getattr(ctx, "collection", None):
        col = ctx.collection
        if col.library is None:
            if getattr(col, "scenario_director", None) and col.scenario_director.enabled:
                return col
            if col.asset_data is not None:
                return col
    local_cols = [c for c in bpy.data.collections if c.library is None]
    for col in local_cols:
        if getattr(col, "scenario_director", None) and col.scenario_director.enabled:
            return col
    for col in local_cols:
        if col.asset_data is not None and any(c.name == "_game_scenes" for c in col.children):
            return col
    for col in local_cols:
        if col.asset_data is not None:
            return col
    return None


class ScenarioObjectProperties(PropertyGroup):
    spawn_mode: EnumProperty(
        name="Spawn Mode",
        items=[
            ("ON_STAGE_OPEN", "On Stage Open", "Spawn immediately when the scenario stage opens (default)"),
            ("BY_EVENT", "By Event / Active Spawn", "Export to _director._spawn_templates and spawn via timeline"),
        ],
        default="ON_STAGE_OPEN",
    )
    snap_ground: BoolProperty(name="Snap To Ground", default=False)
    invincible: BoolProperty(name="Invincible", default=True)
    flying: BoolProperty(name="Flying Mode", default=False)
    ai_isolated: BoolProperty(name="Isolate AI", default=True)
    initial_visible: BoolProperty(name="Initial Visible", default=True)
    cleanup_policy: EnumProperty(
        name="Cleanup Policy",
        items=[
            ("OnScenarioEnd", "On Scenario End", "Remove when scenario ends"),
            ("OnStageClose", "On Stage Close", "Remove when stage closes"),
            ("OnPhaseExit", "On Phase Exit", "Remove when leaving active phase"),
            ("KeepInWorld", "Keep In World", "Persist in world after scenario ends"),
        ],
        default="OnScenarioEnd",
    )
    # Marker options
    marker_prop_ref: StringProperty(name="Prop Ref", default="")
    marker_offset: FloatVectorProperty(name="Offset (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))

    # FX Spawner options (objects inside _fx collection)
    fx_kind: EnumProperty(
        name="FX Kind",
        items=[
            ("ParticleEffect", "Particle (.effect)", "Engine GPU particle effect"),
            ("TeleportBeam", "Teleport Beam", "UFO teleport beam (mesh + light + sparks)"),
            ("EvolutionBeam", "Evolution Beam", "Evolution levitation beam (mesh + light + sparks)"),
            ("Meteor", "Meteor", "Meteor launch from start marker to impact marker"),
        ],
        default="ParticleEffect",
    )
    effect_data_name: EnumProperty(name="Effect (.effect)", items=_enum_effects)
    effect_data_custom: StringProperty(name="Custom Effect", default="")
    beam_direction: EnumProperty(
        name="Beam Direction",
        items=[("Descend", "Descend", "Beam flows downward"), ("Ascend", "Ascend", "Beam flows upward")],
        default="Descend",
    )
    beam_target_actor: StringProperty(name="Target Actor", default="")
    beam_height_to_actor: StringProperty(name="Height To Actor", default="")
    beam_radius: FloatProperty(name="Radius", default=0.95, min=0.1)
    beam_height: FloatProperty(name="Height", default=12.0, min=1.0)
    beam_phase_offset: FloatProperty(name="Phase Offset", default=0.0)
    beam_prop_ref: StringProperty(name="Prop Ref", default="")

    meteor_kind: EnumProperty(
        name="Meteor Kind",
        items=[
            ("PowerStone", "Power Stone", "Red power stone meteor"),
            ("SoulStone", "Soul Stone", "Cyan soul stone meteor"),
            ("OumuamuaMonolith", "Oumuamua Monolith", "Golden monolith meteor"),
        ],
        default="PowerStone",
    )
    meteor_start_marker: PointerProperty(name="Start Marker", type=bpy.types.Object)
    meteor_impact_marker: PointerProperty(name="Impact Marker", type=bpy.types.Object)
    meteor_launch_delay: FloatProperty(name="Launch Delay (s)", default=0.0, min=0.0)
    meteor_flight_duration: FloatProperty(name="Flight Duration (s)", default=1.45, min=0.1)
    meteor_trail_length: FloatProperty(name="Trail Length", default=10.0, min=0.5)
    meteor_trail_radius: FloatProperty(name="Trail Radius", default=0.65, min=0.05)
    meteor_payload_scale: FloatProperty(name="Payload Scale", default=1.0, min=0.05)
    meteor_light_radius: FloatProperty(name="Light Radius", default=12.0, min=0.5)
    meteor_spawn_prop_template: StringProperty(name="On Impact Spawn Prop", default="")
    meteor_impact_audio_bank: EnumProperty(name="Impact Audio Bank", items=_enum_sound_banks)

    # 3D Audio Speaker options (objects inside _audio collection)
    audio_bank: EnumProperty(name="Audio Bank", items=_enum_sound_banks)
    audio_bank_custom: StringProperty(name="Custom Bank", default="")
    audio_actor_ref: StringProperty(name="Attach Actor", default="")
    audio_marker_ref: PointerProperty(name="Marker Ref", type=bpy.types.Object)
    audio_min_distance: FloatProperty(name="Min Distance", default=4.0, min=0.1)
    audio_max_distance: FloatProperty(name="Max Distance", default=45.0, min=1.0)
    audio_volume: FloatProperty(name="Volume", default=1.0, min=0.0, max=2.0)
    audio_loop: BoolProperty(name="Loop", default=False)


class ScenarioActiveSpawnItem(PropertyGroup):
    kind: EnumProperty(
        name="Kind",
        items=[
            ("Actor", "Actor", "Spawn actor template for this phase"),
            ("Prop", "Prop", "Spawn prop template for this phase"),
            ("Fx", "FX", "Spawn FX template for this phase"),
            ("Light", "Light", "Spawn PointLight template for this phase"),
            ("AudioLoop", "Audio Loop", "Loop audio channel for this phase"),
        ],
        default="Actor",
    )
    template_name: StringProperty(name="Template / Channel ID", default="")
    audio_bank: EnumProperty(name="Audio Bank", items=_enum_sound_banks)
    audio_bank_custom: StringProperty(name="Custom Bank", default="")
    volume: FloatProperty(name="Volume", default=1.0, min=0.0, max=2.0)
    persist_on_exit: BoolProperty(name="Persist On Exit", default=False)


class ScenarioTrackItemProps(PropertyGroup):
    name: StringProperty(name="Label", default="Track")
    kind: EnumProperty(
        name="Track Type",
        items=[
            ("Camera", "Camera", "Camera position & rotation/look-at track"),
            ("ActorMove", "Actor Move", "Move actor to marker/prop/position"),
            ("ActorPath", "Actor Path", "Move actor along Bezier/Polyline curve"),
            ("TimeOfDay", "Time Of Day", "Interpolate time of day across phase"),
            ("BeamEnvelope", "Beam Envelope", "Update active teleport/evolution beam envelope"),
            ("ActorBlinkSwap", "Actor Blink Swap", "Rapid visibility swap between two actors"),
            ("CustomTrack", "Custom Track", "Delegate continuous logic to a registered Rust handler"),
            ("ActorAction", "Actor Action", "Unified move + animation + 3D audio + face/bubble clip"),
        ],
        default="Camera",
    )
    start_sec: FloatProperty(name="Start (s)", default=0.0, min=0.0)
    use_end_sec: BoolProperty(name="Use End Time", default=False)
    end_sec: FloatProperty(name="End (s)", default=0.0, min=0.0)

    # Camera fields
    camera_object: PointerProperty(name="Preview Camera", type=bpy.types.Object)
    pos_mode: EnumProperty(
        name="Position Mode",
        items=[
            ("Fixed", "Fixed / Camera Object", "Use camera object position or fixed XYZ"),
            ("Marker", "Marker", "Use marker object position"),
            ("Lerp", "Lerp", "Interpolate between two points/objects"),
            ("Path", "Curve Path", "Follow Blender Bezier/Polyline Curve object"),
            ("ActorOffset", "Actor Offset", "Follow actor position + offset"),
        ],
        default="Fixed",
    )
    pos_marker: PointerProperty(name="Pos Marker / From", type=bpy.types.Object)
    pos_to_marker: PointerProperty(name="Pos To Marker", type=bpy.types.Object)
    pos_path: PointerProperty(name="Pos Path Curve", type=bpy.types.Object)
    pos_actor: StringProperty(name="Pos Actor", default="")
    pos_offset: FloatVectorProperty(name="Offset (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    pos_fixed: FloatVectorProperty(name="Fixed Pos (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    pos_to_fixed: FloatVectorProperty(name="To Pos (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    ease: EnumProperty(name="Ease", items=EASE_ITEMS, default="Smootherstep")

    rot_mode: EnumProperty(
        name="Rotation Mode",
        items=[
            ("FixedEuler", "Fixed / Camera Rotation", "Use camera object rotation or fixed Euler"),
            ("LookAtFixed", "LookAt Target", "Look at target Empty or fixed XYZ"),
            ("LookAtLerp", "LookAt Lerp", "Interpolate look-at between two targets"),
            ("LookAtActor", "LookAt Actor", "Look at actor"),
            ("LookAtPath", "LookAt Path", "Look along a Curve path"),
        ],
        default="FixedEuler",
    )
    rot_fixed: FloatVectorProperty(name="Fixed Euler (Engine)", size=3, default=(0.0, 0.0, 0.0))
    look_target_obj: PointerProperty(name="Look Target / From", type=bpy.types.Object)
    look_target_to_obj: PointerProperty(name="Look To Target", type=bpy.types.Object)
    look_path: PointerProperty(name="Look Path Curve", type=bpy.types.Object)
    look_actor: StringProperty(name="Look Actor", default="")
    look_fixed: FloatVectorProperty(name="Look Pos (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    look_to_fixed: FloatVectorProperty(name="Look To (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    look_offset: FloatVectorProperty(name="Look Offset", size=3, default=(0.0, 0.0, 0.0))
    camera_roll: FloatProperty(name="Roll (rad)", default=0.0)

    # ActorMove & ActorPath fields
    target_actor: StringProperty(name="Target Actor", default="")
    move_target_mode: EnumProperty(
        name="Destination Mode",
        items=[
            ("Marker", "Marker", "Move to Marker Empty"),
            ("Prop", "Prop", "Move to Prop by name"),
            ("ActorInitialPos", "Actor Initial Pos", "Move to actor's initial placement position"),
            ("Actor", "Actor", "Move to another actor's live position"),
            ("Position", "Fixed Position", "Move to fixed Engine XYZ"),
        ],
        default="Marker",
    )
    dest_marker: PointerProperty(name="Dest Marker", type=bpy.types.Object)
    dest_prop_name: StringProperty(name="Prop Name", default="")
    dest_actor_name: StringProperty(name="Dest Actor", default="")
    dest_position: FloatVectorProperty(name="Dest Pos (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))
    move_style: EnumProperty(
        name="Move Style",
        items=[
            ("EngineMoveToTarget", "Engine Steering", "Use Character::move_to_target"),
            ("FlatGroundStep", "Flat Ground Step", "Explicit speed walk/run snapped to ground"),
            ("FlyingLinear", "Flying Linear 3D", "Direct 3D flight/descent"),
        ],
        default="EngineMoveToTarget",
    )
    move_speed: FloatProperty(name="Speed", default=4.0, min=0.1)
    move_run: BoolProperty(name="Run", default=False)
    arrival_radius: FloatProperty(name="Arrival Radius", default=0.25, min=0.01)
    clear_flying_on_arrive: BoolProperty(name="Clear Flying On Arrive", default=False)
    hide_on_arrive: BoolProperty(name="Hide On Arrive", default=False)
    despawn_on_arrive: BoolProperty(name="Despawn On Arrive", default=False)
    min_gap_actor: StringProperty(name="Min Gap Actor", default="")
    min_gap_distance: FloatProperty(name="Min Gap Dist", default=0.0, min=0.0)

    hover_amp: FloatProperty(name="Hover Amp", default=0.0)
    hover_freq: FloatProperty(name="Hover Freq", default=2.0)
    spin_yaw_speed: FloatProperty(name="Spin Yaw Speed", default=0.0)
    pitch_amp: FloatProperty(name="Pitch Amp", default=0.0)
    pitch_freq: FloatProperty(name="Pitch Freq", default=1.4)

    # TimeOfDay fields
    tod_from: FloatProperty(name="From Hour", default=12.0, min=0.0, max=24.0)
    tod_to: FloatProperty(name="To Hour", default=12.0, min=0.0, max=24.0)
    tod_wrap_midnight: BoolProperty(name="Wrap Midnight", default=False)

    # BeamEnvelope fields
    beam_templates_csv: StringProperty(name="Beam Templates (csv, blank=all)", default="")
    beam_fade_out: BoolProperty(name="Fade Out", default=False)

    # ActorBlinkSwap fields
    blink_from_actor: StringProperty(name="From Actor", default="")
    blink_to_actor: StringProperty(name="To Actor", default="")
    blink_end_ratio: FloatProperty(name="Blink End Ratio", default=0.9, min=0.1, max=1.0)
    blink_freq: FloatProperty(name="Blink Freq", default=100.0, min=1.0)

    # CustomTrack fields
    custom_handler: EnumProperty(name="Custom Handler", items=CUSTOM_TRACK_ITEMS)
    custom_params_json: StringProperty(name="Params JSON", default="")

    # ActorAction unified clip fields
    clip_id: StringProperty(name="Clip ID", default="")
    after_clip_id: StringProperty(name="After Clip ID", default="")
    after_delay: FloatProperty(name="After Delay (s)", default=0.0, min=0.0)
    use_duration_sec: BoolProperty(name="Use Clip Duration", default=False)
    duration_sec: FloatProperty(name="Clip Duration (s)", default=1.0, min=0.0)
    action_has_move: BoolProperty(name="Include Movement", default=True)
    snap_on_arrive: BoolProperty(name="Snap Pos On Arrive", default=False)
    align_on_arrive: EnumProperty(name="Align On Arrive", items=ACTION_ALIGN_ITEMS, default="None")
    wait_action_done: BoolProperty(name="Wait Action Done", default=False)

    # ActorAction On-Start Beat
    start_action: EnumProperty(name="Start Action", items=ACTION_OPT_ITEMS, default="")
    start_action_speed: FloatProperty(name="Start Anim Speed", default=1.0, min=0.1)
    start_jump: BoolProperty(name="Start Jump", default=False)
    start_audio_bank: EnumProperty(name="Start 3D Audio", items=_enum_sound_banks)
    start_audio_custom: StringProperty(name="Start Custom Audio", default="")
    start_audio_volume: FloatProperty(name="Start Audio Vol", default=1.0, min=0.0, max=2.0)
    start_look_mode: EnumProperty(name="Start LookAt", items=BEAT_LOOK_MODE_ITEMS, default="None")
    start_look_actor: StringProperty(name="Start Look Actor/Prop", default="")
    start_look_marker: PointerProperty(name="Start Look Marker", type=bpy.types.Object)
    start_face: EnumProperty(name="Start Face", items=FACE_OPT_ITEMS, default="")
    start_face_duration: FloatProperty(name="Start Face Dur", default=1.8, min=0.1)
    start_emoji_1: EnumProperty(name="Start Emoji 1", items=EMOJI_MATERIAL_ITEMS, default="")
    start_emoji_2: EnumProperty(name="Start Emoji 2", items=EMOJI_MATERIAL_ITEMS, default="")
    start_bubble_duration: FloatProperty(name="Start Bubble Dur", default=2.0, min=0.1)

    # ActorAction On-Arrive Beat
    arrive_action: EnumProperty(name="Arrive Action", items=ACTION_OPT_ITEMS, default="")
    arrive_action_speed: FloatProperty(name="Arrive Anim Speed", default=1.0, min=0.1)
    arrive_jump: BoolProperty(name="Arrive Jump", default=False)
    arrive_audio_bank: EnumProperty(name="Arrive 3D Audio", items=_enum_sound_banks)
    arrive_audio_custom: StringProperty(name="Arrive Custom Audio", default="")
    arrive_audio_volume: FloatProperty(name="Arrive Audio Vol", default=1.0, min=0.0, max=2.0)
    arrive_look_mode: EnumProperty(name="Arrive LookAt", items=BEAT_LOOK_MODE_ITEMS, default="None")
    arrive_look_actor: StringProperty(name="Arrive Look Actor/Prop", default="")
    arrive_look_marker: PointerProperty(name="Arrive Look Marker", type=bpy.types.Object)
    arrive_face: EnumProperty(name="Arrive Face", items=FACE_OPT_ITEMS, default="")
    arrive_face_duration: FloatProperty(name="Arrive Face Dur", default=1.8, min=0.1)
    arrive_emoji_1: EnumProperty(name="Arrive Emoji 1", items=EMOJI_MATERIAL_ITEMS, default="")
    arrive_emoji_2: EnumProperty(name="Arrive Emoji 2", items=EMOJI_MATERIAL_ITEMS, default="")
    arrive_bubble_duration: FloatProperty(name="Arrive Bubble Dur", default=2.0, min=0.1)


class ScenarioEventItemProps(PropertyGroup):
    at_sec: FloatProperty(name="Time (s)", default=0.0, min=0.0)
    op: EnumProperty(
        name="Operation",
        items=[
            ("SpawnActor", "Spawn Actor", "Spawn actor from template"),
            ("DespawnActor", "Despawn Actor", "Despawn actor"),
            ("SetVisible", "Set Visible", "Show/hide actors"),
            ("SetPlayerActive", "Set Player Active", "Enable/disable player"),
            ("TeleportActor", "Teleport Actor", "Teleport actor(s) to target"),
            ("SpawnProp", "Spawn Prop", "Spawn prop from template"),
            ("DespawnProp", "Despawn Prop", "Remove prop"),
            ("SpawnItem", "Spawn Item", "Spawn item from template"),
            ("SpawnFx", "Spawn FX", "Spawn FX template (particle/beam/meteor)"),
            ("StopFx", "Stop FX", "Stop active FX template"),
            ("SpawnLight", "Spawn Light", "Spawn dynamic PointLight template"),
            ("RemoveLight", "Remove Light", "Remove dynamic PointLight template"),
            ("PlayAudio", "Play Audio (2D)", "Play 2D sound bank"),
            ("PlayAudio3D", "Play Audio (3D Speaker)", "Play 3D audio template"),
            ("StopAudio", "Stop Audio", "Stop audio channel (or all)"),
            ("SetAction", "Set Action Anim", "Play character action animation"),
            ("SetMoveIdle", "Set Move Idle", "Stop character movement"),
            ("LookAt", "Look At", "Turn actors to face target"),
            ("Jump", "Jump", "Trigger actor jump"),
            ("SetFace", "Set Face Expr", "Override actor face expression"),
            ("ShowBubble", "Show Emoji Bubble", "Display emoji bubble over actor"),
            ("ClearBubble", "Clear Bubble", "Remove bubble over actor"),
            ("SetTimeOfDay", "Set Time Of Day", "Set stage hour immediately"),
            ("FadeInAuto", "Fade In (Auto)", "Trigger automatic screen fade-in"),
            ("FadeOutManual", "Fade Out (Manual)", "Trigger manual black fade-out"),
            ("RequestStage", "Request Stage", "Transition to another game scene"),
            ("CallHook", "Call Hook", "Execute a registered Rust scenario hook"),
            ("CameraShake", "Camera Shake", "Trigger procedural camera shake"),
        ],
        default="PlayAudio",
    )
    # Generic target / template fields
    targets_csv: StringProperty(name="Targets (csv)", default="")
    template_name: StringProperty(name="Template Name", default="")
    marker_obj: PointerProperty(name="Marker", type=bpy.types.Object)
    bool_value: BoolProperty(name="Value", default=True)
    tri_flying: EnumProperty(
        name="Flying",
        items=[("KEEP", "Unchanged", ""), ("TRUE", "True", ""), ("FALSE", "False", "")],
        default="KEEP",
    )
    tri_ai_isolated: EnumProperty(
        name="AI Isolated",
        items=[("KEEP", "Unchanged", ""), ("TRUE", "True", ""), ("FALSE", "False", "")],
        default="KEEP",
    )
    dest_mode: EnumProperty(
        name="Target Mode",
        items=[
            ("Marker", "Marker", ""),
            ("Actor", "Actor", ""),
            ("Prop", "Prop", ""),
            ("ActorInitialPos", "Actor Initial Pos", ""),
            ("Position", "Position", ""),
        ],
        default="Marker",
    )
    dest_actor: StringProperty(name="Target Actor/Prop", default="")
    dest_position: FloatVectorProperty(name="Position (Engine XYZ)", size=3, default=(0.0, 0.0, 0.0))

    # Audio fields
    audio_bank: EnumProperty(name="Audio Bank", items=_enum_sound_banks)
    audio_bank_custom: StringProperty(name="Custom Bank", default="")
    audio_channel_id: StringProperty(name="Channel ID", default="")
    audio_loop: BoolProperty(name="Loop", default=False)
    audio_volume: FloatProperty(name="Volume", default=1.0, min=0.0, max=2.0)

    # Acting / Face / Bubble fields
    action_state: EnumProperty(name="Action", items=ACTION_ANIMATION_ITEMS, default="None")
    action_speed: FloatProperty(name="Anim Speed", default=1.0, min=0.1)
    stop_move: BoolProperty(name="Stop Move", default=False)
    face_expression: EnumProperty(name="Face Expression", items=FACE_EXPRESSION_ITEMS, default="Normal")
    duration_sec: FloatProperty(name="Duration (s)", default=2.2, min=0.0)
    emoji_1: EnumProperty(name="Emoji 1", items=EMOJI_MATERIAL_ITEMS, default="")
    emoji_2: EnumProperty(name="Emoji 2", items=EMOJI_MATERIAL_ITEMS, default="")
    emoji_3: EnumProperty(name="Emoji 3", items=EMOJI_MATERIAL_ITEMS, default="")
    icon_size: FloatProperty(name="Icon Size", default=54.0, min=16.0)

    # Time / Stage fields
    hour: FloatProperty(name="Hour", default=12.0, min=0.0, max=24.0)
    stage_name: EnumProperty(name="Stage", items=_enum_stages)

    # Hook / CameraShake fields
    hook_name: EnumProperty(name="Hook", items=HOOK_ITEMS)
    hook_params_json: StringProperty(name="Hook Params JSON", default="")
    shake_duration: FloatProperty(name="Shake Duration (s)", default=0.25, min=0.0)


class ScenarioPhaseItem(PropertyGroup):
    phase_id: StringProperty(name="Phase ID", default="Phase_01")
    stage: EnumProperty(name="Stage", items=_enum_stages)
    has_duration: BoolProperty(name="Has Duration", default=True)
    duration: FloatProperty(name="Duration (s)", default=3.0, min=0.0)
    preview_duration: FloatProperty(
        name="Preview Duration (s)",
        description="Fallback duration used in Blender timeline preview when Has Duration is off",
        default=4.0,
        min=0.25,
    )
    end_condition: EnumProperty(
        name="End Condition",
        items=[
            ("Duration", "Duration", "Advance after Duration seconds"),
            ("AllMovesArrived", "All Moves Arrived", "Advance when all ActorMove tracks arrive"),
            ("AllMovesThenFadeOut", "Moves Then FadeOut", "Wait moves, then manual fade-out"),
            ("FadeOutDone", "FadeOut Done", "Trigger fade-out and advance when done"),
            ("AllActionsDone", "All Actions Done", "Wait duration + all SetAction animations completed"),
            ("AllActorsLanded", "All Actors Landed", "Wait Jump targets to land back on ground"),
            ("CustomTracksDone", "Custom Tracks Done", "Wait CustomTrack handlers to report completion"),
        ],
        default="Duration",
    )
    next_phase: StringProperty(name="Next Phase (blank=auto)", default="")
    fade_in_auto: BoolProperty(name="Auto Fade-In On Enter", default=False)
    hide_player_mode: EnumProperty(
        name="Player Visibility",
        items=[
            ("UNCHANGED", "Unchanged", "Do not modify player active state"),
            ("HIDE", "Hide Player", "Hide and pause player during this phase"),
            ("SHOW", "Show Player", "Restore player visibility and update"),
        ],
        default="UNCHANGED",
    )
    active_spawns: CollectionProperty(type=ScenarioActiveSpawnItem)
    active_spawn_index: IntProperty(default=0)
    tracks: CollectionProperty(type=ScenarioTrackItemProps)
    active_track_index: IntProperty(default=0)
    events: CollectionProperty(type=ScenarioEventItemProps)
    active_event_index: IntProperty(default=0)


class ScenarioDirectorProperties(PropertyGroup):
    enabled: BoolProperty(
        name="Enable Director Timeline",
        description="Export _director timeline, markers, paths, FX, and audio events into scenario .data",
        default=False,
    )
    play_scenario_mode: BoolProperty(name="Play Scenario Mode", default=True)
    fps: FloatProperty(name="FPS", default=30.0, min=1.0, max=120.0)
    next_scenario_on_end: StringProperty(
        name="Next Scenario On End",
        description="ScenarioType (e.g. ScenarioIntro_Revolution) or custom path (scenario/...)",
        default="",
    )
    restore_player_on_end: BoolProperty(name="Restore Player On End", default=True)
    keep_fade_out_on_end: BoolProperty(
        name="Keep Fade-Out On End",
        description="Keep black screen across scenario handover instead of auto fading back in on End",
        default=False,
    )
    phases: CollectionProperty(type=ScenarioPhaseItem)
    active_phase_index: IntProperty(default=0)


PROPERTY_CLASSES = (
    ScenarioObjectProperties,
    ScenarioActiveSpawnItem,
    ScenarioTrackItemProps,
    ScenarioEventItemProps,
    ScenarioPhaseItem,
    ScenarioDirectorProperties,
)


def register_properties():
    for cls in PROPERTY_CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.scenario_object = PointerProperty(type=ScenarioObjectProperties)
    bpy.types.Collection.scenario_director = PointerProperty(type=ScenarioDirectorProperties)


def unregister_properties():
    if hasattr(bpy.types.Collection, "scenario_director"):
        del bpy.types.Collection.scenario_director
    if hasattr(bpy.types.Object, "scenario_object"):
        del bpy.types.Object.scenario_object
    for cls in reversed(PROPERTY_CLASSES):
        bpy.utils.unregister_class(cls)
