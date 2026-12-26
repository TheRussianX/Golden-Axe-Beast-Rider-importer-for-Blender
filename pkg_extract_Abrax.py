import bpy
import os
import sys
import math

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import import_pkg
import pkg_geometry
import pkg_materials
import pkg_skinning
import modular_import_pkg_leveldata as mod_exp

PKG_FILE = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"
EXPORT_ROOT = r"D:\Download\Golden_Axe_BR\model\MOD_WORKSPACE"

def export_single_character(pkg_path, target_keyword="BeastAbrax"):
    base_pkg_name = os.path.splitext(os.path.basename(pkg_path))[0]
    pkg_out_dir = os.path.join(EXPORT_ROOT, base_pkg_name)
    global_tex_cache = os.path.join(pkg_out_dir, "_tex_cache")
    chars_dir = os.path.join(pkg_out_dir, "characters")

    pkg = import_pkg.PkgArchive(pkg_path)
    pkg.parse()
    meta_buf = pkg.meta_data if pkg.meta_data else pkg.data

    # Refoloseste instant texturile din _tex_cache
    extracted_tex = pkg_materials.extract_all_textures(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.tex_data_entries, global_tex_cache, pkg.be
    )
    mesh_tex_maps = pkg_materials.resolve_mesh_materials(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.geom_entries, extracted_tex, pkg.be
    )

    submesh_nodes, skeletons, mesh_to_skel = import_pkg.build_maya_scene_graph(pkg)
    nodes_by_skel = {}
    for node in submesh_nodes:
        sk = mesh_to_skel.get(node.get("mesh_name"))
        if sk and node.get("palette"):
            nodes_by_skel.setdefault(sk.get("meta_idx"), list()).append(node)

    for s_idx, skel in enumerate(skeletons):
        char_nodes = nodes_by_skel.get(skel.get("meta_idx"), ())
        if not char_nodes:
            continue
        first_mesh = char_nodes[0].get("mesh_name")
        if target_keyword.lower() not in first_mesh.lower():
            continue

        mod_exp._clean_scene()
        raw_lbl = first_mesh.replace("_mesh", "").rstrip("0123456789") or f"Character_{s_idx}"
        safe_char = mod_exp._sanitize_name(raw_lbl)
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

        blend_file = os.path.join(char_folder, f"{safe_char}.blend")
        mod_exp._localize_textures_and_save(blend_file, os.path.join(char_folder, "textures"))
        print(f"Exportat rapid: {blend_file}")

if __name__ == "__main__":
    export_single_character(PKG_FILE, "BeastAbrax")
