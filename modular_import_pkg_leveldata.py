import bpy
import os
import sys
import json
import math
import shutil
import re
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

def _resolve_fallback_tex_map(part_name, mesh_tex_maps, extracted_tex, deps_map, meta_entries, sym_map):
    tmap = dict(mesh_tex_maps.get(part_name, {}))
        
    base_v = part_name.replace("_mesh", "") + "_vb"
    # 1. Cautam in dependentele blocului 0x00020010 -> 0x00040010
    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00020010:
            sids = deps_map.get(i, ())
            syms = [sym_map.get(s, "") for s in sids]
            if base_v in syms:
                shd = next((s for s in syms if "[" in s and s.endswith("]")), "")
                if shd:
                    for j, m2 in enumerate(meta_entries):
                        if m2.get("tag") == 0x00040010:
                            s2 = [sym_map.get(x, "") for x in deps_map.get(j, ())]
                            if shd in s2:
                                for cand in s2:
                                    clean = cand.replace("_SurfaceResident", "").replace("_SurfaceBase", "").replace("_SurfaceStreamed", "")
                                    if clean in extracted_tex:
                                        info = extracted_tex[clean]
                                        if "iridescent" in clean.lower():
                                            tmap["iridescent"] = info.get("path")
                                        elif info.get("kind") not in ("mask", "ignore") and not tmap.get(info.get("kind")):
                                            tmap[info.get("kind")] = info.get("path")
                break

    if tmap.get("diffuse"):
        return tmap


    # 2. Fallback dupa numele mesh-ului (ex: AX_grass -> DECO_AX_grass_NS_diffuse, DECO_Lupin -> DECO_Lupin_diffuse)
    
    if not tmap.get("diffuse") and tmap.get("normal"):
        norm_stem = os.path.splitext(os.path.basename(tmap["normal"]))[0]
        diff_cand = re.sub(r"(_normal|_nrm)$", "_diffuse", norm_stem, flags=re.IGNORECASE)
        for tname, info in extracted_tex.items():
            if info.get("kind") == "diffuse" and tname.lower() == diff_cand.lower():
                tmap["diffuse"] = info.get("path")
                break

    if not tmap.get("diffuse"):
        
        stem = part_name.replace("_mesh", "").rstrip("0123456789").lower()
        for tname, info in extracted_tex.items():
            if info.get("kind") == "diffuse":
                tlow = tname.lower()
                if stem in tlow or ("grass" in stem and "grass" in tlow):
                    tmap["diffuse"] = info.get("path")
                    break
                if ("armgrp" in stem or "headgrp" in stem) and ("gore" in tlow or "blood" in tlow or "flesh" in tlow):
                    tmap["diffuse"] = info.get("path")

    return tmap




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


def _extract_deco_models_dynamic(pkg, submesh_nodes, deps_map):
    # Toate mesh-urile din MayaSceneGraph care au flag-ul binar de vegetatie/deco (0x400B)
    deco_by_stem = {}
    for n in submesh_nodes:
        hdr = n.get("vb_hdr")
        if hdr and hdr.get("fmt_flags") == 0x400B:
            mn = n.get("mesh_name", "")
            stem = mn.replace("_mesh", "").rstrip("0123456789")
            if stem:
                deco_by_stem[stem.lower()] = _sanitize_name(stem)

    ordered_deco = list()
    # 1. Luam ordinea exacta din dependentele blocului de teren (Tag 0x000F0010)
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x000F0010:
            for sid in deps_map.get(i, ()):
                sym = pkg.sym_map.get(sid, "")
                clean_s = sym.rstrip("0123456789").lower()
                if clean_s in deco_by_stem:
                    val = deco_by_stem.get(clean_s)
                    if val not in ordered_deco:
                        ordered_deco.append(val)

    # 2. Fallback: orice alt mesh cu fmt_flags == 0x400B ramas
    for _, val in sorted(deco_by_stem.items()):
        if val not in ordered_deco:
            ordered_deco.append(val)

    return tuple(ordered_deco)




def export_modular_pkg(pkg_path):
    if not os.path.exists(pkg_path):
        print(f"Nu gasesc fisierul: {pkg_path}")
        return

    base_pkg_name = os.path.splitext(os.path.basename(pkg_path))[0]
    pkg_out_dir = os.path.join(EXPORT_ROOT, base_pkg_name)
    os.makedirs(pkg_out_dir, exist_ok=True)

    has_terrain = False
    if EXPORT_TERRAIN:
        _clean_scene()
        pkg_import_terrain.import_terrain_complete(
            pkg_path,
            assemble_terrain=False,
            assemble_textures=False,
            assemble_splat=False,
        )
        t_col = bpy.data.collections.get("TERRAIN_EXPORT")
        if t_col and len(t_col.all_objects) > 0:
            for mat in bpy.data.materials:
                if mat.use_nodes and mat.node_tree:
                    for node in mat.node_tree.nodes:
                        if node.type == "TEX_IMAGE" and node.image:
                            nm = node.image.name.lower()
                            if "diffuse" in nm or "ao" in nm or "mask" in nm:
                                node.extension = "EXTEND"

            terrain_dir = os.path.join(pkg_out_dir, "terrain")
            _localize_textures_and_save(os.path.join(terrain_dir, "terrain.blend"), os.path.join(terrain_dir, "textures"))
            has_terrain = True
            print("Salvat: terrain.blend")

    pkg = import_pkg.PkgArchive(pkg_path)
    pkg.parse()
    meta_buf = pkg.meta_data if pkg.meta_data else pkg.data
    global_tex_cache = os.path.join(pkg_out_dir, "_tex_cache")

    extracted_tex = pkg_materials.extract_all_textures(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.tex_data_entries, global_tex_cache, pkg.be
    )
    mesh_tex_maps = pkg_materials.resolve_mesh_materials(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.geom_entries, extracted_tex, pkg.be
    )

    submesh_nodes, skeletons, mesh_to_skel = import_pkg.build_maya_scene_graph(pkg)
    deps_map = pkg_materials._parse_meta_dependencies(meta_buf, pkg.meta_entries, pkg.sym_map, pkg.be)
    model_to_meshes = import_pkg._build_model_groups(pkg, deps_map)
    level_instances = import_pkg.extract_level_instances(pkg)
    node_by_mesh = {n.get("mesh_name"): n for n in submesh_nodes}

    # 2. EXPORT PROPS (128 modele din 0x00160010)
    if EXPORT_PROPS:
        props_dir = os.path.join(pkg_out_dir, "props")
        used_models = sorted({inst.get("model_name") for inst in level_instances})
        for model_name in used_models:
            m_names = model_to_meshes.get(model_name, ())
            valid_nodes = tuple(node_by_mesh.get(mn) for mn in m_names if mn in node_by_mesh)
            if valid_nodes:
                safe_model = _sanitize_name(model_name)
                
                prop_tex_maps = {
                    n.get("mesh_name"): _resolve_fallback_tex_map(
                        n.get("mesh_name"), mesh_tex_maps, extracted_tex, deps_map, pkg.meta_entries, pkg.sym_map
                    )
                    for n in valid_nodes
                }
                _export_single_model(valid_nodes, safe_model, os.path.join(props_dir, safe_model), prop_tex_maps, pkg)
                print(f"Salvat prop: {safe_model}.blend")


    # 2B. EXPORT AUTOMAT PENTRU RESTUL MODELELOR (iarba, destructibles grupate, sky, arme)
    if EXPORT_GAMEPLAY_AND_GRASS:
        extra_dir = os.path.join(pkg_out_dir, "extra_models")
        handled_meshes = set()

        for inst in level_instances:
            for mn in model_to_meshes.get(inst.get("model_name"), ()):
                handled_meshes.add(mn)
        for mn, sk in mesh_to_skel.items():
            if sk:
                handled_meshes.add(mn)

        grouped_extra = {}
        # 1. Grupam mai intai toate piesele OBJ_* sub obiectul lor parinte (ex: OBJ_AX_Gate_Beast)
        for mn, node in sorted(node_by_mesh.items()):
            if mn in handled_meshes:
                continue
            if mn.startswith("OBJ_"):
                # Extragem prefixul comun (ex: OBJ_AX_Gate_Beast, OBJ_GLB_Container_Health)
                m_obj = re.match(r"^(OBJ_[A-Za-z0-9]+_[A-Za-z0-9]+_[A-Za-z0-9]+)", mn)
                parent_key = m_obj.group(1) if m_obj else mn.split("_model")[0]
                grouped_extra.setdefault(parent_key, list()).append(node)
                handled_meshes.add(mn)

        # 2. Grupam restul din 0x00080010 (inclusiv grupurile de dezmembrare _HeadGRP / _LTArmGRP)
        for model_name, m_names in sorted(model_to_meshes.items()):
            remaining = tuple(mn for mn in m_names if mn in node_by_mesh and mn not in handled_meshes)
            if not remaining:
                continue
            handled_meshes.update(remaining)
            safe_key = _sanitize_name(model_name)
            grouped_extra.setdefault(safe_key, list()).extend(node_by_mesh.get(mn) for mn in remaining)

        # 3. Orice mesh ramas (ex: AX_grass_short0_mesh, DECO_Lupin0_mesh)
        for mn, node in sorted(node_by_mesh.items()):
            if mn not in handled_meshes:
                safe_key = _sanitize_name(mn.replace("_mesh", "").rstrip("0123456789"))
                grouped_extra.setdefault(safe_key, list()).append(node)

        # Exportam fiecare grup intr-un singur .blend cu toate submesh-urile lui
        for g_name, g_nodes in sorted(grouped_extra.items()):
            safe_g = _sanitize_name(g_name)
            # Imbogatim harta de texturi cu fallback pentru iarba si dezmembrari
            enriched_tex_maps = {
                n.get("mesh_name"): _resolve_fallback_tex_map(
                    n.get("mesh_name"), mesh_tex_maps, extracted_tex, deps_map, pkg.meta_entries, pkg.sym_map
                )
                for n in g_nodes
            }
            _export_single_model(g_nodes, safe_g, os.path.join(extra_dir, safe_g), enriched_tex_maps, pkg)
            print(f"Salvat extra model ({len(g_nodes)} piese): {safe_g}.blend")



    # 3. EXPORT CHARACTERS (in origine, in picioare prin rotatia obiectului Armature)
    if EXPORT_CHARACTERS and skeletons:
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

            # Construim armatura in spatiul nativ Havok (pentru compatibilitate 100% cu pkg_animations)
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
                
                char_tmap = _resolve_fallback_tex_map(
                    part_name, mesh_tex_maps, extracted_tex, deps_map, pkg.meta_entries, pkg.sym_map
                )
                pkg_materials.apply_blender_material(obj, char_tmap)


                pal = node.get("palette")
                if geom_data.get("weights") and max(pal) in range(len(skel.get("bones"))):
                    pkg_skinning.apply_skin_weights(obj, geom_data, pal, skel.get("bones"), arm_obj)

            # Rotim doar obiectul Armature cu +90 deg pe X (mesh-urile fiind parentate, se ridica odata cu el)
            arm_obj.rotation_mode = "XYZ"
            arm_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)

            blend_file = os.path.join(char_folder, f"{safe_char}.blend")
            _localize_textures_and_save(blend_file, os.path.join(char_folder, "textures"))
            print(f"Salvat character (animation-ready): {safe_char}.blend")




    # 4. EXPORT LEVEL DATA JSON
    grouped_props = {}
    for inst in level_instances:
        mname = _sanitize_name(inst.get("model_name"))
        world_m = YUP_TO_ZUP @ inst.get("matrix") @ YUP_TO_ZUP.inverted()
        loc, rot_q, sca = world_m.decompose()
        rot_e = rot_q.to_euler("XYZ")

        entry = {
            "instance_name": inst.get("name"),
            "position": (round(loc.x, 5), round(loc.y, 5), round(loc.z, 5)),
            "rotation_deg": (
                round(math.degrees(rot_e.x), 4),
                round(math.degrees(rot_e.y), 4),
                round(math.degrees(rot_e.z), 4),
            ),
            "scale": (round(sca.x, 5), round(sca.y, 5), round(sca.z, 5)),
            "lightmap": inst.get("lightmap"),
        }
        grouped_props.setdefault(mname, list()).append(entry)

    deco_models = _extract_deco_models_dynamic(pkg, submesh_nodes, deps_map)

    json_data = {
        "level_name": base_pkg_name,
        "terrain_blend": "terrain/terrain.blend" if has_terrain else "",
        "props_dir": "props",
        "extra_dir": "extra_models",
        "deco_models": deco_models,
        "props": grouped_props,
    }
    json_path = os.path.join(pkg_out_dir, f"{base_pkg_name}_level_data.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(json_data, f, indent=2)
    print(f"Salvat level data JSON in: {json_path}")



if __name__ == "__main__":
    export_modular_pkg(PKG_FILE)

