import math
import os
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

from . import effect_properties

PREVIEW_NODE_GROUP_NAME = "RE3D_ParticlePreview"
PREVIEW_MODIFIER_NAME = "RE3D_ParticlePreview"
PREVIEW_MESH_COLLECTION_NAME = "_re3d_preview_meshes"

SPAWN_VOLUME_INDEX = {
    "Box": 0,
    "Sphere": 1,
    "Cone": 2,
    "Cylinder": 3,
}

ALIGN_MODE_INDEX = {
    "None": 0,
    "Billboard": 1,
    "VelocityAlign": 2,
}


def engine_to_blender_vec(v):
    """Converts Engine Y-up (X, Y, Z) to Blender Z-up (X, Z, Y)."""
    return (float(v[0]), float(v[2]), float(v[1]))


def engine_to_blender_rot(r):
    """Inverse of export_game_data.convert_asset_rotation (rx=ry=rz=0)."""
    # export: [ -bx, -bz, -by ] -> inverse: bx = -ex, by = -ez, bz = -ey
    return (-float(r[0]), -float(r[2]), -float(r[1]))


def engine_to_blender_scale(s):
    return (float(s[0]), float(s[2]), float(s[1]))


def _get_or_create_preview_collection():
    col = bpy.data.collections.get(PREVIEW_MESH_COLLECTION_NAME)
    if col is None:
        col = bpy.data.collections.new(PREVIEW_MESH_COLLECTION_NAME)
        col.hide_viewport = True
        col.hide_render = True
        if col.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(col)
    else:
        col.hide_viewport = True
        col.hide_render = True
    return col


def _build_primitive_mesh_data(prim_name):
    """Creates exact Blender Z-up mesh data matching RustEngine3D geometry_buffer.rs primitives."""
    mesh_name = f"_re3d_prim_{prim_name}_mesh"
    mesh = bpy.data.meshes.get(mesh_name)
    if mesh is not None and len(mesh.vertices) > 0:
        return mesh
    if mesh is None:
        mesh = bpy.data.meshes.new(mesh_name)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    if prim_name == "quad":
        # Engine: (-1,1,0), (1,1,0), (1,-1,0), (-1,-1,0) -> Blender XZ plane
        v0 = bm.verts.new((-1.0, 0.0, 1.0))
        v1 = bm.verts.new((1.0, 0.0, 1.0))
        v2 = bm.verts.new((1.0, 0.0, -1.0))
        v3 = bm.verts.new((-1.0, 0.0, -1.0))
        face = bm.faces.new((v0, v3, v2, v1))
        uvs = [(0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
        for loop, uv in zip(face.loops, uvs):
            loop[uv_layer].uv = uv
    elif prim_name == "cube":
        bmesh.ops.create_cube(bm, size=1.0)
        for face in bm.faces:
            uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
            for loop, uv in zip(face.loops, uvs):
                loop[uv_layer].uv = uv
    elif prim_name == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=10, v_segments=6, radius=0.5)
        for face in bm.faces:
            face.smooth = True
            for loop in face.loops:
                co = loop.vert.co.normalized()
                u = math.atan2(co.y, co.x) / (2.0 * math.pi) + 0.5
                v = math.acos(max(-1.0, min(1.0, co.z))) / math.pi
                loop[uv_layer].uv = (u, v)
    else:
        # "shard": Engine top=(0,0.5,0), bot=(0,-0.5,0), ring=(±0.28,-0.05,0)/(0,-0.05,±0.28)
        # Blender Z-up: top=(0,0,0.5), bot=(0,0,-0.5), ring=(0.28,0,-0.05), (0,0.28,-0.05), (-0.28,0,-0.05), (0,-0.28,-0.05)
        top = bm.verts.new((0.0, 0.0, 0.5))
        bot = bm.verts.new((0.0, 0.0, -0.5))
        ring = [
            bm.verts.new((0.28, 0.0, -0.05)),
            bm.verts.new((0.0, 0.28, -0.05)),
            bm.verts.new((-0.28, 0.0, -0.05)),
            bm.verts.new((0.0, -0.28, -0.05)),
        ]
        for i in range(4):
            p0 = ring[i]
            p1 = ring[(i + 1) % 4]
            f_top = bm.faces.new((top, p0, p1))
            for loop, uv in zip(f_top.loops, [(0.5, 1.0), (0.0, 0.45), (1.0, 0.45)]):
                loop[uv_layer].uv = uv
            f_bot = bm.faces.new((bot, p1, p0))
            for loop, uv in zip(f_bot.loops, [(0.5, 0.0), (1.0, 0.45), (0.0, 0.45)]):
                loop[uv_layer].uv = uv

    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return mesh


def ensure_primitive_mesh_object(prim_name):
    """Returns a hidden helper mesh object for one of the 4 engine primitives."""
    if prim_name not in ("quad", "cube", "sphere", "shard"):
        prim_name = "shard"
    obj_name = f"_re3d_prim_{prim_name}"
    obj = bpy.data.objects.get(obj_name)
    mesh = _build_primitive_mesh_data(prim_name)
    if obj is None:
        obj = bpy.data.objects.new(obj_name, mesh)
    else:
        obj.data = mesh

    col = _get_or_create_preview_collection()
    if obj.name not in col.objects:
        col.objects.link(obj)
    obj.hide_viewport = True
    obj.hide_render = True
    return obj


def _load_image_for_texture_key(tex_key, resource_root):
    """Resolves a texture key like `common/flat_yellow` or `effects/fire` to an external PNG image."""
    if not tex_key or resource_root is None:
        return None
    candidates = [
        resource_root / "externals" / "textures" / f"{tex_key}.png",
        resource_root / "engine_resources" / "externals" / "textures" / f"{tex_key}.png",
        resource_root / "externals" / "textures" / f"{tex_key}.tga",
        resource_root / "externals" / "textures" / f"{tex_key}.jpg",
    ]
    img_path = None
    for cand in candidates:
        if cand.is_file():
            img_path = cand
            break
    if img_path is None:
        return None

    abs_str = img_path.resolve().as_posix()
    for existing in bpy.data.images:
        try:
            if Path(bpy.path.abspath(existing.filepath)).resolve().as_posix() == abs_str:
                return existing
        except Exception:
            continue

    img = bpy.data.images.load(abs_str, check_existing=True)
    if bpy.data.filepath:
        try:
            img.filepath = bpy.path.relpath(abs_str)
        except Exception:
            pass
    return img


def build_particle_material_nodes(
    mat,
    resource_root=None,
    tex_base="common/default",
    tex_material="common/default_m",
    tex_normal="common/default_n",
    is_translucent=True,
    emissive_preview_boost=2.2,
):
    """Builds a Principled BSDF shader node tree matching `render_particle.frag` and export_material_instance."""
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if is_translucent else "DITHERED"
    if hasattr(mat, "use_transparency_overlap"):
        mat.use_transparency_overlap = False
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False

    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (700, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (360, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # textureBase
    n_base = nt.nodes.new("ShaderNodeTexImage")
    n_base.name = "textureBase"
    n_base.label = "textureBase"
    n_base.location = (-560, 260)
    img_base = _load_image_for_texture_key(tex_base, resource_root)
    if img_base is not None:
        n_base.image = img_base
        img_base.colorspace_settings.name = "sRGB"

    # textureMaterial (R=roughness, G=metallic, B=emissive)
    n_mat = nt.nodes.new("ShaderNodeTexImage")
    n_mat.name = "textureMaterial"
    n_mat.label = "textureMaterial"
    n_mat.location = (-560, -20)
    img_mat = _load_image_for_texture_key(tex_material, resource_root)
    if img_mat is not None:
        n_mat.image = img_mat
        try:
            img_mat.colorspace_settings.name = "Non-Color"
        except Exception:
            pass

    # textureNormal
    n_norm = nt.nodes.new("ShaderNodeTexImage")
    n_norm.name = "textureNormal"
    n_norm.label = "textureNormal"
    n_norm.location = (-560, -320)
    img_norm = _load_image_for_texture_key(tex_normal, resource_root)
    if img_norm is not None:
        n_norm.image = img_norm
        try:
            img_norm.colorspace_settings.name = "Non-Color"
        except Exception:
            pass

    # Separate textureMaterial channels (R=roughness, G=metallic, B=emissive intensity)
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.location = (-220, -20)
    nt.links.new(n_mat.outputs["Color"], sep.inputs["Color"])

    # Normal map
    norm_map = nt.nodes.new("ShaderNodeNormalMap")
    norm_map.location = (-160, -320)
    nt.links.new(n_norm.outputs["Color"], norm_map.inputs["Color"])

    # Per-instance particle alpha fade:
    # We store `particle_fade_inv = 1.0 - alpha_fade` on instances so non-instanced previews default to 0 -> opacity 1.0!
    attr_fade = nt.nodes.new("ShaderNodeAttribute")
    attr_fade.attribute_type = "INSTANCER"
    attr_fade.attribute_name = "particle_fade_inv"
    attr_fade.location = (-560, 520)

    inv_sub = nt.nodes.new("ShaderNodeMath")
    inv_sub.operation = "SUBTRACT"
    inv_sub.use_clamp = True
    inv_sub.inputs[0].default_value = 1.0
    inv_sub.location = (-320, 520)
    nt.links.new(attr_fade.outputs["Fac"], inv_sub.inputs[1])

    alpha_mul = nt.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.use_clamp = True
    alpha_mul.location = (-80, 420)
    nt.links.new(n_base.outputs["Alpha"], alpha_mul.inputs[0])
    nt.links.new(inv_sub.outputs["Value"], alpha_mul.inputs[1])

    # Emissive strength = material.B * boost * opacity (matches render_particle.frag)
    em_boost = nt.nodes.new("ShaderNodeMath")
    em_boost.operation = "MULTIPLY"
    em_boost.inputs[1].default_value = float(emissive_preview_boost)
    em_boost.location = (-40, -140)
    nt.links.new(sep.outputs["Blue"], em_boost.inputs[0])

    em_op = nt.nodes.new("ShaderNodeMath")
    em_op.operation = "MULTIPLY"
    em_op.location = (140, -140)
    nt.links.new(em_boost.outputs["Value"], em_op.inputs[0])
    nt.links.new(alpha_mul.outputs["Value"], em_op.inputs[1])

    # Wire into Principled BSDF
    nt.links.new(n_base.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(sep.outputs["Red"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Metallic"])
    if "Emission Color" in bsdf.inputs:
        nt.links.new(n_base.outputs["Color"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        nt.links.new(em_op.outputs["Value"], bsdf.inputs["Emission Strength"])
    if "Alpha" in bsdf.inputs:
        nt.links.new(alpha_mul.outputs["Value"], bsdf.inputs["Alpha"])
    if "Normal" in bsdf.inputs:
        nt.links.new(norm_map.outputs["Normal"], bsdf.inputs["Normal"])


def build_stylized_fx_material_nodes(
    mat,
    color_primary=(1.0, 0.86, 0.24, 4.6),
    color_secondary=(1.0, 0.26, 0.03, 1.6),
    fx_params=(0.0, 5.4, 0.14, 2.4),
):
    """Builds a Principled BSDF preview shader for `render_stylized_fx` with labeled RGB vec4 parameter nodes."""
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_transparency_overlap"):
        mat.use_transparency_overlap = False
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False

    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (760, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (440, 0)
    bsdf.inputs["Roughness"].default_value = 0.25
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Labeled RGB nodes (4-float vec4 exported by export_game_data & effect_export)
    n_pri = nt.nodes.new("ShaderNodeRGB")
    n_pri.name = "_fx_color_primary"
    n_pri.label = "_fx_color_primary"
    n_pri.location = (-520, 260)
    n_pri.outputs[0].default_value = tuple(float(x) for x in color_primary)

    n_sec = nt.nodes.new("ShaderNodeRGB")
    n_sec.name = "_fx_color_secondary"
    n_sec.label = "_fx_color_secondary"
    n_sec.location = (-520, 20)
    n_sec.outputs[0].default_value = tuple(float(x) for x in color_secondary)

    n_par = nt.nodes.new("ShaderNodeRGB")
    n_par.name = "_fx_params"
    n_par.label = "_fx_params"
    n_par.location = (-520, -220)
    n_par.outputs[0].default_value = tuple(float(x) for x in fx_params)

    # Fresnel + UV.y stylized gradient preview
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.45
    lw.location = (-260, 320)

    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.location = (40, 180)
    nt.links.new(lw.outputs["Fresnel"], mix_col.inputs["Factor"])
    nt.links.new(n_pri.outputs["Color"], mix_col.inputs["A"])
    nt.links.new(n_sec.outputs["Color"], mix_col.inputs["B"])

    nt.links.new(mix_col.outputs["Result"], bsdf.inputs["Base Color"])
    if "Emission Color" in bsdf.inputs:
        nt.links.new(mix_col.outputs["Result"], bsdf.inputs["Emission Color"])
    if "Emission Strength" in bsdf.inputs:
        em_strength = max(0.35, min(6.0, float(color_primary[3]) if len(color_primary) > 3 else 2.0))
        bsdf.inputs["Emission Strength"].default_value = em_strength
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = 0.85


def _add_interface_socket(nt, name, socket_type, in_out="INPUT", default=None, min_val=None, max_val=None):
    sock = nt.interface.new_socket(name=name, in_out=in_out, socket_type=socket_type)
    if default is not None and hasattr(sock, "default_value"):
        sock.default_value = default
    if min_val is not None and hasattr(sock, "min_value"):
        sock.min_value = min_val
    if max_val is not None and hasattr(sock, "max_value"):
        sock.max_value = max_val
    return sock


def _math(nt, op, a=None, b=None, clamp=False, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = clamp
    n.location = loc
    if a is not None:
        if isinstance(a, (int, float)):
            n.inputs[0].default_value = float(a)
        else:
            nt.links.new(a, n.inputs[0])
    if b is not None:
        if isinstance(b, (int, float)):
            n.inputs[1].default_value = float(b)
        else:
            nt.links.new(b, n.inputs[1])
    return n.outputs["Value"]


def _vmath(nt, op, a=None, b=None, scale=None, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    n.location = loc
    if a is not None:
        if isinstance(a, (tuple, list)):
            n.inputs[0].default_value = tuple(a)
        else:
            nt.links.new(a, n.inputs[0])
    if b is not None:
        if isinstance(b, (tuple, list)):
            n.inputs[1].default_value = tuple(b)
        else:
            nt.links.new(b, n.inputs[1])
    if scale is not None:
        if isinstance(scale, (int, float)):
            n.inputs["Scale"].default_value = float(scale)
        else:
            nt.links.new(scale, n.inputs["Scale"])
    if op in ("LENGTH", "DISTANCE", "DOT_PRODUCT"):
        return n.outputs["Value"]
    return n.outputs["Vector"]


def _cmp(nt, op, a, b, data_type="FLOAT", loc=(0, 0)):
    n = nt.nodes.new("FunctionNodeCompare")
    n.data_type = data_type
    n.operation = op
    n.location = loc
    if isinstance(a, (int, float)):
        n.inputs["A"].default_value = a
    else:
        nt.links.new(a, n.inputs["A"])
    if isinstance(b, (int, float)):
        n.inputs["B"].default_value = b
    else:
        nt.links.new(b, n.inputs["B"])
    return n.outputs["Result"]


def _bool_op(nt, op, a, b=None, loc=(0, 0)):
    n = nt.nodes.new("FunctionNodeBooleanMath")
    n.operation = op
    n.location = loc
    nt.links.new(a, n.inputs[0])
    if b is not None:
        nt.links.new(b, n.inputs[1])
    return n.outputs["Boolean"]


def _switch(nt, data_type, cond, false_val, true_val, loc=(0, 0)):
    n = nt.nodes.new("GeometryNodeSwitch")
    n.input_type = data_type
    n.location = loc
    nt.links.new(cond, n.inputs["Switch"])
    if isinstance(false_val, (int, float, bool, tuple, list)):
        n.inputs["False"].default_value = false_val
    elif false_val is not None:
        nt.links.new(false_val, n.inputs["False"])
    if isinstance(true_val, (int, float, bool, tuple, list)):
        n.inputs["True"].default_value = true_val
    elif true_val is not None:
        nt.links.new(true_val, n.inputs["True"])
    return n.outputs["Output"]


def _index_switch(nt, data_type, idx_sock, items, loc=(0, 0)):
    n = nt.nodes.new("GeometryNodeIndexSwitch")
    n.data_type = data_type
    n.location = loc
    while len(n.index_switch_items) < len(items):
        n.index_switch_items.new()
    nt.links.new(idx_sock, n.inputs["Index"])
    for i, val in enumerate(items):
        inp = n.inputs[i + 1]
        if isinstance(val, (int, float, bool, tuple, list)):
            inp.default_value = val
        elif val is not None:
            nt.links.new(val, inp)
    return n.outputs["Output"]


def _rand_float(nt, min_v, max_v, id_sock, seed_sock, loc=(0, 0)):
    n = nt.nodes.new("FunctionNodeRandomValue")
    n.data_type = "FLOAT"
    n.location = loc
    if isinstance(min_v, (int, float)):
        n.inputs["Min"].default_value = float(min_v)
    else:
        nt.links.new(min_v, n.inputs["Min"])
    if isinstance(max_v, (int, float)):
        n.inputs["Max"].default_value = float(max_v)
    else:
        nt.links.new(max_v, n.inputs["Max"])
    nt.links.new(id_sock, n.inputs["ID"])
    if isinstance(seed_sock, int):
        n.inputs["Seed"].default_value = seed_sock
    else:
        nt.links.new(seed_sock, n.inputs["Seed"])
    return n.outputs["Value"]


def _rand_vec(nt, min_v, max_v, id_sock, seed_sock, loc=(0, 0)):
    n = nt.nodes.new("FunctionNodeRandomValue")
    n.data_type = "FLOAT_VECTOR"
    n.location = loc
    if isinstance(min_v, (tuple, list)):
        n.inputs["Min"].default_value = tuple(min_v)
    else:
        nt.links.new(min_v, n.inputs["Min"])
    if isinstance(max_v, (tuple, list)):
        n.inputs["Max"].default_value = tuple(max_v)
    else:
        nt.links.new(max_v, n.inputs["Max"])
    nt.links.new(id_sock, n.inputs["ID"])
    if isinstance(seed_sock, int):
        n.inputs["Seed"].default_value = seed_sock
    else:
        nt.links.new(seed_sock, n.inputs["Seed"])
    return n.outputs["Value"]


def _mix_float(nt, fac, a, b, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type = "FLOAT"
    n.location = loc
    if isinstance(fac, (int, float)):
        n.inputs["Factor"].default_value = float(fac)
    else:
        nt.links.new(fac, n.inputs["Factor"])
    if isinstance(a, (int, float)):
        n.inputs["A"].default_value = float(a)
    else:
        nt.links.new(a, n.inputs["A"])
    if isinstance(b, (int, float)):
        n.inputs["B"].default_value = float(b)
    else:
        nt.links.new(b, n.inputs["B"])
    return n.outputs["Result"]


def _sep_xyz(nt, vec_sock, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeSeparateXYZ")
    n.location = loc
    nt.links.new(vec_sock, n.inputs["Vector"])
    return n.outputs["X"], n.outputs["Y"], n.outputs["Z"]


def _comb_xyz(nt, x, y, z, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeCombineXYZ")
    n.location = loc
    for sock_name, val in (("X", x), ("Y", y), ("Z", z)):
        if isinstance(val, (int, float)):
            n.inputs[sock_name].default_value = float(val)
        else:
            nt.links.new(val, n.inputs[sock_name])
    return n.outputs["Vector"]


def _map_smoothstep(nt, val, fmin, fmax, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMapRange")
    n.data_type = "FLOAT"
    n.interpolation_type = "SMOOTHSTEP"
    n.clamp = True
    n.location = loc
    nt.links.new(val, n.inputs["Value"])
    n.inputs["From Min"].default_value = float(fmin)
    n.inputs["From Max"].default_value = float(fmax)
    n.inputs["To Min"].default_value = 0.0
    n.inputs["To Max"].default_value = 1.0
    return n.outputs["Result"]


def _build_spawn_volume_wireframe(nt, vol_type, info_x, info_y, info_z, vol_pos, vol_rot, vol_scale):
    """Builds a clean wireframe curve gizmo representing the emitter's spawn volume."""
    # Box: size = (info.x, info.z, info.y) in Blender Z-up
    box_node = nt.nodes.new("GeometryNodeMeshCube")
    box_size = _comb_xyz(
        nt,
        _math(nt, "MAXIMUM", info_x, 0.05),
        _math(nt, "MAXIMUM", info_z, 0.05),
        _math(nt, "MAXIMUM", info_y, 0.05),
    )
    nt.links.new(box_size, box_node.inputs["Size"])

    # Sphere: outer radius = max(info.y * 0.5, 0.04)
    sph_node = nt.nodes.new("GeometryNodeMeshUVSphere")
    sph_node.inputs["Segments"].default_value = 16
    sph_node.inputs["Rings"].default_value = 8
    sph_rad = _math(nt, "MAXIMUM", _math(nt, "MULTIPLY", info_y, 0.5), 0.04)
    nt.links.new(sph_rad, sph_node.inputs["Radius"])

    # Cone: top=info.x*0.5, bottom=info.y*0.5, depth=info.z
    cone_node = nt.nodes.new("GeometryNodeMeshCone")
    cone_node.inputs["Vertices"].default_value = 16
    nt.links.new(_math(nt, "MAXIMUM", _math(nt, "MULTIPLY", info_x, 0.5), 0.01), cone_node.inputs["Radius Top"])
    nt.links.new(_math(nt, "MAXIMUM", _math(nt, "MULTIPLY", info_y, 0.5), 0.04), cone_node.inputs["Radius Bottom"])
    nt.links.new(_math(nt, "MAXIMUM", info_z, 0.05), cone_node.inputs["Depth"])

    # Cylinder: outer radius=info.y*0.5, depth=info.z
    cyl_node = nt.nodes.new("GeometryNodeMeshCylinder")
    cyl_node.inputs["Vertices"].default_value = 20
    nt.links.new(_math(nt, "MAXIMUM", _math(nt, "MULTIPLY", info_y, 0.5), 0.04), cyl_node.inputs["Radius"])
    nt.links.new(_math(nt, "MAXIMUM", info_z, 0.05), cyl_node.inputs["Depth"])

    chosen_mesh = _index_switch(
        nt,
        "GEOMETRY",
        vol_type,
        [box_node.outputs["Mesh"], sph_node.outputs["Mesh"], cone_node.outputs["Mesh"], cyl_node.outputs["Mesh"]],
    )

    m2c = nt.nodes.new("GeometryNodeMeshToCurve")
    nt.links.new(chosen_mesh, m2c.inputs["Mesh"])

    # Avoid zero-scale collapsing gizmo invisibly if user has 0-scale point spawn
    sx, sy, sz = _sep_xyz(nt, vol_scale)
    safe_scale = _comb_xyz(
        nt,
        _math(nt, "MAXIMUM", sx, 0.02),
        _math(nt, "MAXIMUM", sy, 0.02),
        _math(nt, "MAXIMUM", sz, 0.02),
    )

    xform = nt.nodes.new("GeometryNodeTransform")
    nt.links.new(m2c.outputs["Curve"], xform.inputs["Geometry"])
    nt.links.new(vol_pos, xform.inputs["Translation"])
    nt.links.new(vol_rot, xform.inputs["Rotation"])
    nt.links.new(safe_scale, xform.inputs["Scale"])
    return xform.outputs["Geometry"]


def ensure_particle_preview_node_group(force_rebuild=False):
    """Creates or returns the shared Blender 5.3 `RE3D_ParticlePreview` Geometry Nodes tree."""
    nt = bpy.data.node_groups.get(PREVIEW_NODE_GROUP_NAME)
    if nt is not None and not force_rebuild and len(nt.nodes) > 10:
        return nt

    if nt is None:
        nt = bpy.data.node_groups.new(PREVIEW_NODE_GROUP_NAME, "GeometryNodeTree")
    else:
        nt.nodes.clear()
        nt.interface.clear()

    # Interface sockets
    _add_interface_socket(nt, "Geometry", "NodeSocketGeometry", "INPUT")
    _add_interface_socket(nt, "Geometry", "NodeSocketGeometry", "OUTPUT")

    _add_interface_socket(nt, "Enable", "NodeSocketBool", "INPUT", True)
    _add_interface_socket(nt, "Particle Object", "NodeSocketObject", "INPUT")
    _add_interface_socket(nt, "Particle Collection", "NodeSocketCollection", "INPUT")
    _add_interface_socket(nt, "Use Collection", "NodeSocketBool", "INPUT", False)
    _add_interface_socket(nt, "Material", "NodeSocketMaterial", "INPUT")

    _add_interface_socket(nt, "Max Particles", "NodeSocketInt", "INPUT", 32, min_val=1, max_val=65536)
    _add_interface_socket(nt, "Spawn Count", "NodeSocketInt", "INPUT", 1, min_val=1, max_val=65536)
    _add_interface_socket(nt, "Spawn Term", "NodeSocketFloat", "INPUT", 0.1, min_val=0.0)
    _add_interface_socket(nt, "Delay", "NodeSocketFloat", "INPUT", 0.0, min_val=0.0)
    _add_interface_socket(nt, "Emitter Lifetime", "NodeSocketFloat", "INPUT", -1.0)
    _add_interface_socket(nt, "Life Min", "NodeSocketFloat", "INPUT", 1.0, min_val=0.01)
    _add_interface_socket(nt, "Life Max", "NodeSocketFloat", "INPUT", 1.5, min_val=0.01)

    _add_interface_socket(nt, "Spawn Volume Type", "NodeSocketInt", "INPUT", 1, min_val=0, max_val=3)
    _add_interface_socket(nt, "Volume Info", "NodeSocketVector", "INPUT", (0.0, 1.0, 1.0))
    _add_interface_socket(nt, "Volume Pos", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))
    _add_interface_socket(nt, "Volume Rot", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))
    _add_interface_socket(nt, "Volume Scale", "NodeSocketVector", "INPUT", (1.0, 1.0, 1.0))

    _add_interface_socket(nt, "Align Mode", "NodeSocketInt", "INPUT", 2, min_val=0, max_val=2)
    _add_interface_socket(nt, "Velocity Stretch", "NodeSocketFloat", "INPUT", 1.0, min_val=0.0)

    _add_interface_socket(nt, "Rot Min", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))
    _add_interface_socket(nt, "Rot Max", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))
    _add_interface_socket(nt, "Scale Min", "NodeSocketVector", "INPUT", (0.1, 0.1, 0.1))
    _add_interface_socket(nt, "Scale Max", "NodeSocketVector", "INPUT", (0.2, 0.2, 0.2))
    _add_interface_socket(nt, "Vel Min", "NodeSocketVector", "INPUT", (0.0, 0.0, 1.0))
    _add_interface_socket(nt, "Vel Max", "NodeSocketVector", "INPUT", (0.0, 0.0, 2.0))
    _add_interface_socket(nt, "Force Min", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))
    _add_interface_socket(nt, "Force Max", "NodeSocketVector", "INPUT", (0.0, 0.0, 0.0))

    _add_interface_socket(nt, "Fade Alpha", "NodeSocketBool", "INPUT", True)
    _add_interface_socket(nt, "Show Spawn Volume", "NodeSocketBool", "INPUT", True)
    _add_interface_socket(nt, "Seed", "NodeSocketInt", "INPUT", 1, min_val=0)

    gi = nt.nodes.new("NodeGroupInput")
    gi.location = (-2200, 0)
    go = nt.nodes.new("NodeGroupOutput")
    go.location = (1800, 0)

    # Scene time (seconds)
    st = nt.nodes.new("GeometryNodeInputSceneTime")
    st.location = (-2000, 500)
    time_sec = st.outputs["Seconds"]

    # Base points (count = Max Particles if Enable else 0)
    pts_node = nt.nodes.new("GeometryNodePoints")
    pts_node.location = (-1600, 300)
    eff_count = _switch(nt, "INT", gi.outputs["Enable"], 0, gi.outputs["Max Particles"])
    nt.links.new(eff_count, pts_node.inputs["Count"])

    idx_node = nt.nodes.new("GeometryNodeInputIndex")
    idx_node.location = (-1800, 200)
    idx_int = idx_node.outputs["Index"]

    # --- Timing & Recycling ---
    safe_spawn_count = _math(nt, "MAXIMUM", gi.outputs["Spawn Count"], 1.0)
    batch_idx = _math(nt, "FLOOR", _math(nt, "DIVIDE", idx_int, safe_spawn_count))
    total_batches = _math(nt, "CEIL", _math(nt, "DIVIDE", gi.outputs["Max Particles"], safe_spawn_count))

    is_burst = _cmp(nt, "LESS_EQUAL", gi.outputs["Spawn Term"], 0.0001)
    is_infinite = _cmp(nt, "LESS_THAN", gi.outputs["Emitter Lifetime"], 0.0)
    is_finite_timed = _cmp(nt, "GREATER_THAN", gi.outputs["Emitter Lifetime"], 0.0)

    birth_timed = _math(nt, "ADD", gi.outputs["Delay"], _math(nt, "MULTIPLY", batch_idx, gi.outputs["Spawn Term"]))
    birth_base = _switch(nt, "FLOAT", is_burst, birth_timed, gi.outputs["Delay"])

    # Infinite emitter cycle period (pre-warmed by 1 cycle so frame 1 & thumbnails are alive!)
    inf_span = _math(nt, "MULTIPLY", total_batches, _math(nt, "MAXIMUM", gi.outputs["Spawn Term"], 0.01))
    inf_period = _math(nt, "MAXIMUM", _math(nt, "MAXIMUM", gi.outputs["Life Max"], inf_span), 0.1)
    t_inf = _math(nt, "ADD", time_sec, inf_period)
    inf_elapsed = _math(nt, "SUBTRACT", t_inf, birth_base)
    inf_cycle = _math(nt, "FLOOR", _math(nt, "DIVIDE", inf_elapsed, inf_period))
    inf_age = _math(nt, "FLOORED_MODULO", inf_elapsed, inf_period)

    # Finite / burst emitter loop period (repeats cleanly on timeline playback)
    fin_dur = _math(nt, "MAXIMUM", gi.outputs["Emitter Lifetime"], 0.0)
    fin_period = _math(
        nt,
        "MAXIMUM",
        _math(nt, "ADD", _math(nt, "ADD", gi.outputs["Delay"], fin_dur), _math(nt, "ADD", gi.outputs["Life Max"], 0.35)),
        0.5,
    )
    fin_cycle = _math(nt, "FLOOR", _math(nt, "DIVIDE", time_sec, fin_period))
    t_fin = _math(nt, "FLOORED_MODULO", time_sec, fin_period)
    fin_age = _math(nt, "SUBTRACT", t_fin, birth_base)

    age = _switch(nt, "FLOAT", is_infinite, fin_age, inf_age)
    cycle_f = _switch(nt, "FLOAT", is_infinite, fin_cycle, inf_cycle)

    # Deterministic per-particle, per-cycle random ID
    # id = idx + cycle * 4099 + seed * 7919
    rand_id_f = _math(
        nt,
        "ADD",
        idx_int,
        _math(
            nt,
            "ADD",
            _math(nt, "MULTIPLY", cycle_f, 4099.0),
            _math(nt, "MULTIPLY", gi.outputs["Seed"], 7919.0),
        ),
    )

    # Random lifetime
    life = _rand_float(nt, gi.outputs["Life Min"], gi.outputs["Life Max"], rand_id_f, 11)
    safe_life = _math(nt, "MAXIMUM", life, 0.001)

    # Alive mask
    age_ge_0 = _cmp(nt, "GREATER_EQUAL", age, 0.0)
    age_le_life = _cmp(nt, "LESS_EQUAL", age, safe_life)
    alive_basic = _bool_op(nt, "AND", age_ge_0, age_le_life)

    # Extra gate for burst (idx < spawn_count) or finite emitter lifetime (birth_base <= delay + emitter_lifetime)
    in_burst_count = _cmp(nt, "LESS_THAN", idx_int, safe_spawn_count)
    burst_ok = _switch(nt, "BOOLEAN", is_burst, True, in_burst_count)

    end_emit_time = _math(nt, "ADD", gi.outputs["Delay"], fin_dur)
    in_emit_window = _cmp(nt, "LESS_EQUAL", birth_base, end_emit_time)
    finite_window_ok = _switch(nt, "BOOLEAN", is_finite_timed, True, in_emit_window)

    alive = _bool_op(nt, "AND", alive_basic, _bool_op(nt, "AND", burst_ok, finite_window_ok))
    dead = _bool_op(nt, "NOT", alive)

    # --- Spawn Volume Sampling (matches update_gpu_particle.comp lines 290-312) ---
    info_x, info_y, info_z = _sep_xyz(nt, gi.outputs["Volume Info"])
    r_xyz = _rand_vec(nt, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), rand_id_f, 23)
    r_w = _rand_float(nt, 0.0, 1.0, rand_id_f, 37)
    rx, ry, rz = _sep_xyz(nt, r_xyz)
    r_centered = _vmath(nt, "SUBTRACT", r_xyz, (0.5, 0.5, 0.5))

    # 0: Box -> (info.x, info.z, info.y) * (r - 0.5)
    box_ext_b = _comb_xyz(nt, info_x, info_z, info_y)
    p_box = _vmath(nt, "MULTIPLY", box_ext_b, r_centered)

    # 1: Sphere -> dir * mix(info.y, info.x, rw^2) * 0.5
    sph_dir = _vmath(nt, "NORMALIZE", r_centered)
    rw_sq = _math(nt, "MULTIPLY", r_w, r_w)
    sph_rad = _math(nt, "MULTIPLY", _mix_float(nt, rw_sq, info_y, info_x), 0.5)
    p_sphere = _vmath(nt, "SCALE", sph_dir, scale=sph_rad)

    # 2: Cone -> ratio = rz^2; z = info.z * (ratio - 0.5); xy = dir2d * mix(info.y, info.x, ratio) * sqrt(rw) * 0.5
    dir2d_raw = _comb_xyz(nt, _math(nt, "SUBTRACT", rx, 0.5), _math(nt, "SUBTRACT", ry, 0.5), 0.0)
    dir2d = _vmath(nt, "NORMALIZE", dir2d_raw)
    cone_ratio = _math(nt, "MULTIPLY", rz, rz)
    cone_z = _math(nt, "MULTIPLY", info_z, _math(nt, "SUBTRACT", cone_ratio, 0.5))
    cone_rad = _math(
        nt,
        "MULTIPLY",
        _math(nt, "MULTIPLY", _mix_float(nt, cone_ratio, info_y, info_x), _math(nt, "SQRT", r_w)),
        0.5,
    )
    cone_xy = _vmath(nt, "SCALE", dir2d, scale=cone_rad)
    cx, cy, _ = _sep_xyz(nt, cone_xy)
    p_cone = _comb_xyz(nt, cx, cy, cone_z)

    # 3: Cylinder -> z = info.z * (rz - 0.5); xy = dir2d * mix(info.y, info.x, rw^2) * 0.5
    cyl_z = _math(nt, "MULTIPLY", info_z, _math(nt, "SUBTRACT", rz, 0.5))
    cyl_rad = _math(nt, "MULTIPLY", _mix_float(nt, rw_sq, info_y, info_x), 0.5)
    cyl_xy = _vmath(nt, "SCALE", dir2d, scale=cyl_rad)
    lx, ly, _ = _sep_xyz(nt, cyl_xy)
    p_cyl = _comb_xyz(nt, lx, ly, cyl_z)

    p_vol_local = _index_switch(nt, "VECTOR", gi.outputs["Spawn Volume Type"], [p_box, p_sphere, p_cone, p_cyl])

    # Apply spawn volume transform: scale -> rotate -> translate
    p_vol_scaled = _vmath(nt, "MULTIPLY", p_vol_local, gi.outputs["Volume Scale"])
    vol_rot_node = nt.nodes.new("FunctionNodeEulerToRotation")
    nt.links.new(gi.outputs["Volume Rot"], vol_rot_node.inputs["Euler"])
    rot_vec_node = nt.nodes.new("FunctionNodeRotateVector")
    nt.links.new(p_vol_scaled, rot_vec_node.inputs["Vector"])
    nt.links.new(vol_rot_node.outputs["Rotation"], rot_vec_node.inputs["Rotation"])
    p0 = _vmath(nt, "ADD", rot_vec_node.outputs["Vector"], gi.outputs["Volume Pos"])

    # --- Kinematic Integration: p(t) = p0 + v0*t + 0.5*f0*t^2 ; v(t) = v0 + f0*t ---
    v0 = _rand_vec(nt, gi.outputs["Vel Min"], gi.outputs["Vel Max"], rand_id_f, 53)
    f0 = _rand_vec(nt, gi.outputs["Force Min"], gi.outputs["Force Max"], rand_id_f, 71)

    t_sq_half = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", age, age), 0.5)
    pos_final = _vmath(
        nt,
        "ADD",
        p0,
        _vmath(nt, "ADD", _vmath(nt, "SCALE", v0, scale=age), _vmath(nt, "SCALE", f0, scale=t_sq_half)),
    )
    vel_curr = _vmath(nt, "ADD", v0, _vmath(nt, "SCALE", f0, scale=age))
    vel_len = _vmath(nt, "LENGTH", vel_curr)

    # Set point position
    set_pos = nt.nodes.new("GeometryNodeSetPosition")
    set_pos.location = (-400, 300)
    nt.links.new(pts_node.outputs["Points"], set_pos.inputs["Geometry"])
    nt.links.new(pos_final, set_pos.inputs["Position"])

    # --- Per-Particle Alpha Fade (matches render_particle.vert line 46) ---
    ratio = _math(nt, "DIVIDE", age, safe_life, clamp=True)
    fade_in = _map_smoothstep(nt, ratio, 0.0, 0.15)
    fade_out = _math(nt, "SUBTRACT", 1.0, _map_smoothstep(nt, ratio, 0.65, 1.0))
    alpha_curve = _math(nt, "MULTIPLY", fade_in, fade_out, clamp=True)
    alpha_final = _switch(nt, "FLOAT", gi.outputs["Fade Alpha"], 1.0, alpha_curve)
    fade_inv = _math(nt, "SUBTRACT", 1.0, alpha_final, clamp=True)

    store_fade = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    store_fade.data_type = "FLOAT"
    store_fade.domain = "POINT"
    store_fade.inputs["Name"].default_value = "particle_fade_inv"
    store_fade.location = (-120, 300)
    nt.links.new(set_pos.outputs["Geometry"], store_fade.inputs["Geometry"])
    nt.links.new(fade_inv, store_fade.inputs["Value"])

    # Delete dead points
    del_dead = nt.nodes.new("GeometryNodeDeleteGeometry")
    del_dead.domain = "POINT"
    del_dead.location = (120, 300)
    nt.links.new(store_fade.outputs["Geometry"], del_dead.inputs["Geometry"])
    nt.links.new(dead, del_dead.inputs["Selection"])

    # --- Alignment, Rotation & Scale ---
    rot_euler_rand = _rand_vec(nt, gi.outputs["Rot Min"], gi.outputs["Rot Max"], rand_id_f, 97)
    rot_rand_node = nt.nodes.new("FunctionNodeEulerToRotation")
    nt.links.new(rot_euler_rand, rot_rand_node.inputs["Euler"])
    rot_none = rot_rand_node.outputs["Rotation"]

    # Billboard (mode 1): align to active camera rotation
    cam_in = nt.nodes.new("GeometryNodeInputActiveCamera")
    cam_info = nt.nodes.new("GeometryNodeObjectInfo")
    cam_info.transform_space = "RELATIVE"
    nt.links.new(cam_in.outputs["Active Camera"], cam_info.inputs["Object"])
    bb_fix = nt.nodes.new("FunctionNodeEulerToRotation")
    bb_fix.inputs["Euler"].default_value = (-math.pi * 0.5, 0.0, 0.0)
    bb_rot = nt.nodes.new("FunctionNodeRotateRotation")
    bb_rot.rotation_space = "LOCAL"
    nt.links.new(cam_info.outputs["Rotation"], bb_rot.inputs["Rotation"])
    nt.links.new(bb_fix.outputs["Rotation"], bb_rot.inputs["Rotate By"])
    rot_billboard = bb_rot.outputs["Rotation"]

    # VelocityAlign (mode 2): align local +Z along vel_curr
    vel_align = nt.nodes.new("FunctionNodeAlignRotationToVector")
    vel_align.axis = "Z"
    vel_align.pivot_axis = "AUTO"
    nt.links.new(vel_curr, vel_align.inputs["Vector"])
    rot_vel = vel_align.outputs["Rotation"]

    final_rot = _index_switch(nt, "ROTATION", gi.outputs["Align Mode"], [rot_none, rot_billboard, rot_vel])

    # Scale (+ velocity stretch along Z when Align Mode == VelocityAlign)
    scale_base = _rand_vec(nt, gi.outputs["Scale Min"], gi.outputs["Scale Max"], rand_id_f, 113)
    sbx, sby, sbz = _sep_xyz(nt, scale_base)
    stretch_factor = _math(nt, "ADD", 1.0, _math(nt, "MULTIPLY", vel_len, gi.outputs["Velocity Stretch"]))
    scale_stretched = _comb_xyz(nt, sbx, sby, _math(nt, "MULTIPLY", sbz, stretch_factor))
    is_vel_align = _cmp(nt, "EQUAL", gi.outputs["Align Mode"], 2, data_type="INT")
    final_scale = _switch(nt, "VECTOR", is_vel_align, scale_base, scale_stretched)

    # --- Instance Geometry (Object or Collection) ---
    obj_info = nt.nodes.new("GeometryNodeObjectInfo")
    obj_info.transform_space = "ORIGINAL"
    obj_info.inputs["As Instance"].default_value = False
    nt.links.new(gi.outputs["Particle Object"], obj_info.inputs["Object"])

    col_info = nt.nodes.new("GeometryNodeCollectionInfo")
    col_info.transform_space = "ORIGINAL"
    col_info.inputs["Separate Children"].default_value = False
    col_info.inputs["Reset Children"].default_value = True
    nt.links.new(gi.outputs["Particle Collection"], col_info.inputs["Collection"])

    col_real = nt.nodes.new("GeometryNodeRealizeInstances")
    nt.links.new(col_info.outputs["Instances"], col_real.inputs["Geometry"])

    inst_geo = _switch(nt, "GEOMETRY", gi.outputs["Use Collection"], obj_info.outputs["Geometry"], col_real.outputs["Geometry"])

    # Apply material to instance geometry before instancing
    set_mat = nt.nodes.new("GeometryNodeSetMaterial")
    set_mat.location = (450, 100)
    nt.links.new(inst_geo, set_mat.inputs["Geometry"])
    nt.links.new(gi.outputs["Material"], set_mat.inputs["Material"])

    # Instance on Points
    iop = nt.nodes.new("GeometryNodeInstanceOnPoints")
    iop.location = (750, 300)
    nt.links.new(del_dead.outputs["Geometry"], iop.inputs["Points"])
    nt.links.new(set_mat.outputs["Geometry"], iop.inputs["Instance"])
    nt.links.new(final_rot, iop.inputs["Rotation"])
    nt.links.new(final_scale, iop.inputs["Scale"])

    # Optional Spawn Volume Wireframe Gizmo
    vol_wire = _build_spawn_volume_wireframe(
        nt,
        gi.outputs["Spawn Volume Type"],
        info_x,
        info_y,
        info_z,
        gi.outputs["Volume Pos"],
        gi.outputs["Volume Rot"],
        gi.outputs["Volume Scale"],
    )
    vol_wire_gated = _switch(nt, "GEOMETRY", gi.outputs["Show Spawn Volume"], None, vol_wire)

    join = nt.nodes.new("GeometryNodeJoinGeometry")
    join.location = (1300, 200)
    nt.links.new(iop.outputs["Instances"], join.inputs["Geometry"])
    nt.links.new(vol_wire_gated, join.inputs["Geometry"])

    nt.links.new(join.outputs["Geometry"], go.inputs["Geometry"])
    return nt


def _set_mod_input(mod, node_group, socket_name, value):
    for item in node_group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == socket_name:
            ident = item.identifier
            # Blender 5.3+ uses `mod.properties.inputs[ident]["value"]`; Blender 4.x uses `mod[ident]`
            props = getattr(mod, "properties", None)
            if props is not None and hasattr(props, "inputs") and ident in props.inputs:
                props.inputs[ident]["value"] = value
                return True
            try:
                mod[ident] = value
                return True
            except TypeError:
                return False
    return False


def sync_emitter_preview(obj, rebuild_tree=False):
    """Synchronizes an emitter object's Geometry Nodes modifier & material slot from `obj.effect_emitter`."""
    if obj is None or obj.type != "MESH":
        return
    ee = getattr(obj, "effect_emitter", None)
    if ee is None or not ee.is_effect_emitter:
        return

    nt = ensure_particle_preview_node_group(force_rebuild=rebuild_tree)
    mod = obj.modifiers.get(PREVIEW_MODIFIER_NAME)
    if mod is None or mod.type != "NODES":
        mod = obj.modifiers.new(name=PREVIEW_MODIFIER_NAME, type="NODES")
    mod.node_group = nt

    # Determine preview mesh object or collection
    use_collection = False
    preview_obj = None
    preview_col = None
    if ee.mesh_source == "MESH_ASSET":
        if ee.mesh_collection is not None:
            use_collection = True
            preview_col = ee.mesh_collection
        elif ee.mesh_object is not None:
            preview_obj = ee.mesh_object
        else:
            preview_obj = ensure_primitive_mesh_object(ee.primitive_mesh)
    else:
        preview_obj = ensure_primitive_mesh_object(ee.primitive_mesh)

    # Preview particle cap (keeps heavy emitters like rain smooth)
    max_p = max(1, int(ee.max_particle_count))
    cap = int(ee.preview_max_particles)
    preview_count = min(max_p, cap) if cap > 0 else max_p

    # Sync object material slot for quick Blender shader editor access
    if ee.material_instance is not None:
        if len(obj.data.materials) == 0:
            obj.data.materials.append(ee.material_instance)
        else:
            obj.data.materials[0] = ee.material_instance

    # Push all inputs into modifier (Engine Y-up -> Blender Z-up for vectors)
    _set_mod_input(mod, nt, "Enable", bool(ee.enable))
    _set_mod_input(mod, nt, "Particle Object", preview_obj)
    _set_mod_input(mod, nt, "Particle Collection", preview_col)
    _set_mod_input(mod, nt, "Use Collection", bool(use_collection))
    _set_mod_input(mod, nt, "Material", ee.material_instance)

    _set_mod_input(mod, nt, "Max Particles", preview_count)
    _set_mod_input(mod, nt, "Spawn Count", max(1, int(ee.spawn_count)))
    _set_mod_input(mod, nt, "Spawn Term", float(ee.spawn_term))
    _set_mod_input(mod, nt, "Delay", float(ee.delay))
    _set_mod_input(mod, nt, "Emitter Lifetime", float(ee.emitter_lifetime))
    _set_mod_input(mod, nt, "Life Min", max(0.01, float(ee.particle_lifetime_min)))
    _set_mod_input(mod, nt, "Life Max", max(0.01, float(ee.particle_lifetime_max)))

    _set_mod_input(mod, nt, "Spawn Volume Type", SPAWN_VOLUME_INDEX.get(ee.spawn_volume_type, 1))
    _set_mod_input(mod, nt, "Volume Info", (float(ee.spawn_volume_info[0]), float(ee.spawn_volume_info[1]), float(ee.spawn_volume_info[2])))
    _set_mod_input(mod, nt, "Volume Pos", engine_to_blender_vec(ee.spawn_volume_position))
    _set_mod_input(mod, nt, "Volume Rot", engine_to_blender_rot(ee.spawn_volume_rotation))
    _set_mod_input(mod, nt, "Volume Scale", engine_to_blender_scale(ee.spawn_volume_scale))

    _set_mod_input(mod, nt, "Align Mode", ALIGN_MODE_INDEX.get(ee.align_mode, 2))
    _set_mod_input(mod, nt, "Velocity Stretch", float(ee.velocity_stretch))

    _set_mod_input(mod, nt, "Rot Min", engine_to_blender_vec(ee.rotation_min))
    _set_mod_input(mod, nt, "Rot Max", engine_to_blender_vec(ee.rotation_max))
    _set_mod_input(mod, nt, "Scale Min", engine_to_blender_scale(ee.scale_min))
    _set_mod_input(mod, nt, "Scale Max", engine_to_blender_scale(ee.scale_max))
    _set_mod_input(mod, nt, "Vel Min", engine_to_blender_vec(ee.velocity_min))
    _set_mod_input(mod, nt, "Vel Max", engine_to_blender_vec(ee.velocity_max))
    _set_mod_input(mod, nt, "Force Min", engine_to_blender_vec(ee.force_min))
    _set_mod_input(mod, nt, "Force Max", engine_to_blender_vec(ee.force_max))

    _set_mod_input(mod, nt, "Fade Alpha", bool(ee.fade_alpha))
    _set_mod_input(mod, nt, "Show Spawn Volume", bool(ee.show_spawn_volume))
    _set_mod_input(mod, nt, "Seed", int(ee.preview_seed))

    obj.update_tag()
    if bpy.context.view_layer is not None:
        bpy.context.view_layer.update()


def create_emitter_object(name, target_collection, props_dict=None):
    """Creates a new Effect Emitter object inside `target_collection` with live Geometry Nodes preview."""
    mesh = bpy.data.meshes.new(f"{name}_emitter_mesh")
    obj = bpy.data.objects.new(name, mesh)
    target_collection.objects.link(obj)

    ee = obj.effect_emitter
    ee.is_effect_emitter = True
    ee.emitter_data_name = name

    if props_dict:
        apply_emitter_dict_to_object(obj, props_dict)

    sync_emitter_preview(obj, rebuild_tree=False)
    return obj


def apply_emitter_dict_to_object(obj, data, material_resolver=None):
    """Applies an Engine `EmitterDataCreateInfo` dict onto a Blender emitter object."""
    ee = obj.effect_emitter
    ee.is_effect_emitter = True

    ee.enable = bool(data.get("_enable", True))
    ee.emitter_data_name = str(data.get("_emitter_data_name", obj.name))

    pos = data.get("_emitter_position", [0.0, 0.0, 0.0])
    rot = data.get("_emitter_rotation", [0.0, 0.0, 0.0])
    scl = data.get("_emitter_scale", [1.0, 1.0, 1.0])
    obj.location = engine_to_blender_vec(pos)
    obj.rotation_euler = engine_to_blender_rot(rot)
    obj.scale = engine_to_blender_scale(scl)

    ee.emitter_lifetime = float(data.get("_emitter_lifetime", -1.0))
    ee.spawn_volume_type = str(data.get("_spawn_volume_type", "Sphere"))
    sv_info = data.get("_spawn_volume_info", [0.0, 1.0, 1.0, 1.0])
    ee.spawn_volume_info = tuple(float(sv_info[i]) if i < len(sv_info) else 0.0 for i in range(4))
    ee.spawn_volume_position = tuple(float(x) for x in data.get("_spawn_volume_position", [0.0, 0.0, 0.0]))
    ee.spawn_volume_rotation = tuple(float(x) for x in data.get("_spawn_volume_rotation", [0.0, 0.0, 0.0]))
    ee.spawn_volume_scale = tuple(float(x) for x in data.get("_spawn_volume_scale", [1.0, 1.0, 1.0]))

    ee.max_particle_count = int(data.get("_max_particle_count", 100))
    ee.spawn_count = int(data.get("_spawn_count", 1))
    ee.spawn_term = float(data.get("_spawn_term", 0.1))
    ee.delay = float(data.get("_delay", 0.0))
    ee.particle_lifetime_min = float(data.get("_particle_lifetime_min", 1.0))
    ee.particle_lifetime_max = float(data.get("_particle_lifetime_max", 1.0))

    ee.align_mode = str(data.get("_align_mode", "Billboard"))
    ee.velocity_stretch = float(data.get("_velocity_stretch", 1.0))
    ee.blend_mode = str(data.get("_blend_mode", "AlphaBlend"))
    ee.geometry_type = str(data.get("_geometry_type", "Mesh"))

    mesh_name = str(data.get("_mesh_name", "quad"))
    if mesh_name in ("quad", "cube", "sphere", "shard"):
        ee.mesh_source = "PRIMITIVE"
        ee.primitive_mesh = mesh_name
        ee.custom_mesh_name = ""
    else:
        ee.mesh_source = "MESH_ASSET"
        ee.custom_mesh_name = mesh_name

    mat_name = str(data.get("_material_instance_name", "effects/default"))
    mat = material_resolver(mat_name) if material_resolver is not None else None
    if mat is not None:
        ee.material_instance = mat
        ee.custom_material_instance_name = ""
    else:
        ee.custom_material_instance_name = mat_name

    ee.rotation_min = tuple(float(x) for x in data.get("_rotation_min", [0.0, 0.0, 0.0]))
    ee.rotation_max = tuple(float(x) for x in data.get("_rotation_max", [0.0, 0.0, 0.0]))
    ee.scale_min = tuple(float(x) for x in data.get("_scale_min", [0.0, 0.0, 0.0]))
    ee.scale_max = tuple(float(x) for x in data.get("_scale_max", [0.0, 0.0, 0.0]))
    ee.velocity_min = tuple(float(x) for x in data.get("_velocity_min", [0.0, 0.0, 0.0]))
    ee.velocity_max = tuple(float(x) for x in data.get("_velocity_max", [0.0, 0.0, 0.0]))
    ee.force_min = tuple(float(x) for x in data.get("_force_min", [0.0, 0.0, 0.0]))
    ee.force_max = tuple(float(x) for x in data.get("_force_max", [0.0, 0.0, 0.0]))

    ee.elasticity = float(data.get("_elasticity", 0.0))
    ee.friction = float(data.get("_friction", 0.0))
    ee.death_on_collide = bool(data.get("_death_on_collide", False))
    ee.allow_indoor_spawn = bool(data.get("_allow_indoor_spawn", True))
    ee.sub_uv_columns = int(data.get("_sub_uv_columns", 1))
    ee.sub_uv_rows = int(data.get("_sub_uv_rows", 1))
    ee.fade_alpha = bool(data.get("_fade_alpha", False))

    # Reasonable default preview cap (e.g. 500 for rain's 4000, full for smaller emitters)
    ee.preview_max_particles = 600 if ee.max_particle_count > 600 else 0
