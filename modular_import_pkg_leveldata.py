import bpy
import os
import sys
import json
import math
import shutil
import struct
from mathutils import Matrix

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import import_pkg
import pkg_geometry
import pkg_materials
import pkg_skinning
import pkg_import_terrain

PKG_FILE = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"
EXPORT_ROOT = r"D:\Download\Golden_Axe_BR\model\MOD_WORKSPACE"

EXPORT_TERRAIN = True
EXPORT_CHARACTERS = True
EXPORT_PROPS = True
EXPORT_GAMEPLAY_AND_GRASS = True

YUP_TO_ZUP = Matrix.Rotation(math.radians(90.0), 4, "X")
BE = chr(62)

def _clean_scene():
    if bpy.context.active_object and bpy.context.active_object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in tuple(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in tuple(bpy.data.collections):
        bpy.data.collections.remove(col)
    for mesh in tuple(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)
    for arm in tuple(bpy.data.armatures):
        bpy.data.armatures.remove(arm)
    for mat in tuple(bpy.data.materials):
        bpy.data.materials.remove(mat)
    for img in tuple(bpy.data.images):
        bpy.data.images.remove(img)
    bpy.context.view_layer.update()

def _localize_textures_and_save(blend_path, target_tex_dir):
    os.makedirs(os.path.dirname(blend_path), exist_ok=True)
    os.makedirs(target_tex_dir, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    for img in bpy.data.images:
        if not img.filepath:
            continue
        src_path = bpy.path.abspath(img.filepath)
        if os.path.exists(src_path):
            fname = os.path.basename(src_path)
            dst_path = os.path.join(target_tex_dir, fname)
            if os.path.normpath(src_path) != os.path.normpath(dst_path):
                shutil.copy2(src_path, dst_path)
            img.filepath = f"//textures/{fname}"
            img.reload()
    bpy.ops.wm.save_mainfile()
    b1_path = blend_path + "1"
    if os.path.exists(b1_path):
        os.remove(b1_path)

def _sanitize_name(name):
    return "".join(c if (c.isalnum() or c in ("_", "-")) else "_" for c in name).strip("_")

def _build_exact_model_graph(pkg, deps_map):
    model_to_meshes = {}
    mesh_to_model = {}
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x00080010:
            sids = deps_map.get(i, ())
            syms = tuple(pkg.sym_map.get(s, "") for s in sids if s in pkg.sym_map)
            meshes = tuple(s for s in syms if s.endswith("_mesh"))
            if not meshes:
                continue
            model_keys = set()
            for s in syms:
                if not s.endswith("_mesh") and "_Surface" not in s:
                    base_k = s.split(chr(91))[0]
                    if base_k and "Default_Material" not in base_k and "Default_Weighted" not in base_k:
                        model_keys.add(base_k)
            if not model_keys:
                model_keys.add(meshes[0].replace("_mesh", ""))
            primary_key = sorted(model_keys, key=len)[0]
            for mn in meshes:
                mesh_to_model[mn] = primary_key
            for k in model_keys:
                lst = model_to_meshes.setdefault(k, list())
                for mn in meshes:
                    if mn not in lst:
                        lst.append(mn)
    return model_to_meshes, mesh_to_model

def _extract_prefab_groups_0x37(pkg, deps_map, model_to_meshes):
    prefab_to_meshes = {}
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x00370010:
            sids = deps_map.get(i, ())
            syms = tuple(pkg.sym_map.get(s, "") for s in sids if s in pkg.sym_map)
            p_name = next((s for s in syms if s.startswith("OBJ_") or s.endswith("GRP")), "")
            if not p_name and syms:
                p_name = syms[0]
            collected = list()
            for s in syms:
                if s.endswith("_mesh") and s not in collected:
                    collected.append(s)
                elif s in model_to_meshes:
                    for mn in model_to_meshes.get(s, ()):
                        if mn not in collected:
                            collected.append(mn)
            if p_name and collected:
                prefab_to_meshes[p_name] = collected
    return prefab_to_meshes


def _export_single_model(valid_nodes, safe_model, out_folder, mesh_tex_maps, pkg):
    _clean_scene()
    col = bpy.data.collections.new(safe_model)
    bpy.context.scene.collection.children.link(col)

    for sub_i, node in enumerate(valid_nodes):
        vb_hdr, vb_info, ib_info = node.get("vb_hdr"), node.get("vb_blob"), node.get("ib_blob")
        if not vb_hdr or not vb_info or not ib_info:
            continue
        geom_data = pkg_geometry.parse_submesh_geometry(
            vb_info.get("buf"), ib_info.get("abs_offset"), ib_info.get("size"),
            vb_info.get("abs_offset"), vb_info.get("size"), vb_hdr, pkg.be
        )
        if not geom_data or not geom_data.get("faces"):
            continue
        part_name = node.get("mesh_name")
        obj_name = safe_model if len(valid_nodes) == 1 else f"{safe_model}_p{sub_i}"
        obj = pkg_geometry.create_blender_mesh(obj_name, geom_data, col)
        obj.data.transform(YUP_TO_ZUP)
        obj.data.update()
        pkg_materials.apply_blender_material(obj, mesh_tex_maps.get(part_name, {}))

    blend_file = os.path.join(out_folder, f"{safe_model}.blend")
    _localize_textures_and_save(blend_file, os.path.join(out_folder, "textures"))

def _extract_deco_models_from_terrain(pkg, submesh_nodes, deps_map):
    deco_by_sym = {}
    for n in submesh_nodes:
        hdr = n.get("vb_hdr")
        if hdr and hdr.get("fmt_flags") == 0x400B:
            mn = n.get("mesh_name", "")
            stem = mn.replace("_mesh", "").rstrip("0123456789")
            if stem:
                deco_by_sym[stem.lower()] = _sanitize_name(stem)

    ordered = list()
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x000F0010:
            for sid in deps_map.get(i, ()):
                sym = pkg.sym_map.get(sid, "")
                key = sym.rstrip("0123456789").lower()
                if key in deco_by_sym and deco_by_sym.get(key) not in ordered:
                    ordered.append(deco_by_sym.get(key))
    for _, val in sorted(deco_by_sym.items()):
        if val not in ordered:
            ordered.append(val)
    return tuple(ordered)

def _export_all_characters(pkg, pkg_out_dir, submesh_nodes, skeletons, mesh_to_skel, mesh_tex_maps):
    if not skeletons:
        return
    chars_dir = os.path.join(pkg_out_dir, "characters")
    nodes_by_skel = {}
    for node in submesh_nodes:
        sk = mesh_to_skel.get(node.get("mesh_name"))
        if sk and node.get("palette"):
            nodes_by_skel.setdefault(sk.get("meta_idx"), list()).append(node)

    for s_idx, skel in enumerate(skeletons):
        sm = skel.get("meta_idx")
        char_nodes = nodes_by_skel.get(sm, ())
        if not char_nodes:
            continue
        _clean_scene()
        first_mesh = char_nodes[0].get("mesh_name")
        raw_lbl = first_mesh.replace("_mesh", "").rstrip("0123456789") or f"Character_{s_idx}"
        safe_char = _sanitize_name(raw_lbl)
        char_folder = os.path.join(chars_dir, safe_char)

        col = bpy.data.collections.new(safe_char)
        bpy.context.scene.collection.children.link(col)
        arm_obj = pkg_skinning.build_blender_armature(safe_char, skel, col)

        for node in char_nodes:
            vb_hdr, vb_info, ib_info = node.get("vb_hdr"), node.get("vb_blob"), node.get("ib_blob")
            if not vb_hdr or not vb_info or not ib_info:
                continue
            geom_data = pkg_geometry.parse_submesh_geometry(
                vb_info.get("buf"), ib_info.get("abs_offset"), ib_info.get("size"),
                vb_info.get("abs_offset"), vb_info.get("size"), vb_hdr, pkg.be
            )
            if not geom_data or not geom_data.get("faces"):
                continue
            part_name = node.get("mesh_name")
            obj = pkg_geometry.create_blender_mesh(part_name, geom_data, col)
            pkg_materials.apply_blender_material(obj, mesh_tex_maps.get(part_name, {}))
            pal = node.get("palette")
            if geom_data.get("weights") and max(pal) in range(len(skel.get("bones"))):
                pkg_skinning.apply_skin_weights(obj, geom_data, pal, skel.get("bones"), arm_obj)

        arm_obj.rotation_mode = "XYZ"
        arm_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
        _localize_textures_and_save(os.path.join(char_folder, f"{safe_char}.blend"), os.path.join(char_folder, "textures"))
        print(f"Salvat character: {safe_char}.blend")


def export_modular_pkg(pkg_path):
    if not os.path.exists(pkg_path):
        print(f"Nu gasesc fisierul: {pkg_path}")
        return

    base_pkg_name = os.path.splitext(os.path.basename(pkg_path))[0]
    pkg_out_dir = os.path.join(EXPORT_ROOT, base_pkg_name)
    os.makedirs(pkg_out_dir, exist_ok=True)

    pkg = import_pkg.PkgArchive(pkg_path)
    pkg.parse()
    meta_buf = pkg.meta_data if pkg.meta_data else pkg.data

    # 1. EXTRAGEM INTAI ABSOLUT TOATE TEXTURILE IN _tex_cache
    tex_cache_dir = os.path.join(pkg_out_dir, "_tex_cache")
    extracted_tex = pkg_materials.extract_all_textures(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.tex_data_entries, tex_cache_dir, pkg.be
    )
    mesh_tex_maps = pkg_materials.resolve_mesh_materials(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.geom_entries, extracted_tex, pkg.be
    )

    # 2. TEREN (salvat direct in _tex_cache/terrain si terrain/terrain.blend)
    has_terrain = False
    if EXPORT_TERRAIN:
        _clean_scene()
        pkg_import_terrain.import_terrain_complete(
            pkg_path, assemble_terrain=False, assemble_textures=False, assemble_splat=False,
            tex_dir=os.path.join(tex_cache_dir, "terrain"),
        )
        t_col = bpy.data.collections.get("TERRAIN_EXPORT")
        if t_col and len(t_col.all_objects) > 0:
            terrain_dir = os.path.join(pkg_out_dir, "terrain")
            _localize_textures_and_save(os.path.join(terrain_dir, "terrain.blend"), os.path.join(terrain_dir, "textures"))
            has_terrain = True
            print("Salvat: terrain.blend")

    submesh_nodes, skeletons, mesh_to_skel = import_pkg.build_maya_scene_graph(pkg)
    deps_map = pkg_materials._parse_meta_dependencies(meta_buf, pkg.meta_entries, pkg.sym_map, pkg.be)
    model_to_meshes, mesh_to_model = _build_exact_model_graph(pkg, deps_map)
    prefab_to_meshes = _extract_prefab_groups_0x37(pkg, deps_map, model_to_meshes)
    level_instances = import_pkg.extract_level_instances(pkg)
    node_by_mesh = {n.get("mesh_name"): n for n in submesh_nodes}

    exported_props = set()
    exported_extra = set()
    handled_meshes = {mn for mn, sk in mesh_to_skel.items() if sk}

    # 3A. PROPS INSTANTIATE IN 0x00160010
    if EXPORT_PROPS:
        props_dir = os.path.join(pkg_out_dir, "props")
        for model_name in sorted({inst.get("model_name") for inst in level_instances}):
            m_names = prefab_to_meshes.get(model_name) or model_to_meshes.get(model_name) or ()
            valid_nodes = tuple(node_by_mesh.get(mn) for mn in m_names if mn in node_by_mesh)
            if valid_nodes:
                safe_m = _sanitize_name(model_name)
                _export_single_model(valid_nodes, safe_m, os.path.join(props_dir, safe_m), mesh_tex_maps, pkg)
                exported_props.add(safe_m)
                handled_meshes.update(m_names)

    # 3B. PREFAB-URI 0x00370010, SKYBOX 0x00350010 SI RESTUL MODELELOR (VEGETATIE, ARME, ETC.)
    if EXPORT_GAMEPLAY_AND_GRASS:
        extra_dir = os.path.join(pkg_out_dir, "extra_models")
        for p_name, m_names in sorted(prefab_to_meshes.items()):
            rem = tuple(mn for mn in m_names if mn in node_by_mesh and mn not in handled_meshes)
            if rem:
                safe_p = _sanitize_name(p_name)
                _export_single_model(tuple(node_by_mesh.get(mn) for mn in rem), safe_p, os.path.join(extra_dir, safe_p), mesh_tex_maps, pkg)
                exported_extra.add(safe_p)
                handled_meshes.update(rem)

        for model_name, m_names in sorted(model_to_meshes.items()):
            rem = tuple(mn for mn in m_names if mn in node_by_mesh and mn not in handled_meshes)
            if rem:
                safe_g = _sanitize_name(model_name)
                _export_single_model(tuple(node_by_mesh.get(mn) for mn in rem), safe_g, os.path.join(extra_dir, safe_g), mesh_tex_maps, pkg)
                exported_extra.add(safe_g)
                handled_meshes.update(rem)

        for mn, node in sorted(node_by_mesh.items()):
            if mn not in handled_meshes:
                safe_g = _sanitize_name(mn.replace("_mesh", "").rstrip("0123456789"))
                _export_single_model((node,), safe_g, os.path.join(extra_dir, safe_g), mesh_tex_maps, pkg)
                exported_extra.add(safe_g)

    # 4. PERSONAJE RIGGED
    if EXPORT_CHARACTERS:
        _export_all_characters(pkg, pkg_out_dir, submesh_nodes, skeletons, mesh_to_skel, mesh_tex_maps)

    # 5. LEVEL DATA JSON (TOATE INSTANTELE + SKYBOX)
    grouped_props = {}
    for inst in level_instances:
        mname = _sanitize_name(inst.get("model_name"))
        if mname not in exported_props and mname not in exported_extra:
            continue
        world_m = YUP_TO_ZUP @ inst.get("matrix") @ YUP_TO_ZUP.inverted()
        loc, rot_q, sca = world_m.decompose()
        rot_e = rot_q.to_euler("XYZ")
        grouped_props.setdefault(mname, list()).append({
            "instance_name": inst.get("name"),
            "folder": "props" if mname in exported_props else "extra_models",
            "position": (round(loc.x, 5), round(loc.y, 5), round(loc.z, 5)),
            "rotation_deg": (round(math.degrees(rot_e.x), 4), round(math.degrees(rot_e.y), 4), round(math.degrees(rot_e.z), 4)),
            "scale": (round(sca.x, 5), round(sca.y, 5), round(sca.z, 5)),
            "lightmap": inst.get("lightmap"),
        })

    for sky_cand in ("DefaultSkyBoxMesh", "Act1_Level1_Sky_Mesh", "sky_death_SphereMesh"):
        safe_sky = _sanitize_name(sky_cand)
        if safe_sky in exported_extra and safe_sky not in grouped_props:
            grouped_props[safe_sky] = ({"instance_name": safe_sky, "folder": "extra_models", "position": (0.0, 0.0, 0.0), "rotation_deg": (0.0, 0.0, 0.0), "scale": (1.0, 1.0, 1.0), "lightmap": ""},)

    json_path = os.path.join(pkg_out_dir, f"{base_pkg_name}_level_data.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({
            "level_name": base_pkg_name,
            "terrain_blend": "terrain/terrain.blend" if has_terrain else "",
            "props_dir": "props",
            "extra_dir": "extra_models",
            "deco_models": _extract_deco_models_from_terrain(pkg, submesh_nodes, deps_map),
            "props": grouped_props,
        }, f, indent=2)
    print(f"Salvat JSON complet in: {json_path}")

if __name__ == "__main__":
    export_modular_pkg(PKG_FILE)
