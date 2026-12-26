import bpy
import os
import re
import json
import math

OUTPUT_JSON_PATH = r"D:\Download\Golden_Axe_BR\model\MOD_WORKSPACE\DVD_Act1_Level1\DVD_Act1_Level1_level_data_MODDED.json"
ROOT_COLLECTION_NAME = "DVD_Act1_Level1"


def _is_terrain_object(obj):
    if obj.name.startswith("Terrain_Chunk_"):
        return True
    for col in obj.users_collection:
        if "TERRAIN" in col.name.upper() or "GRASS_PREFABS" in col.name.upper() or "VERTEXCLOUD_GRASS" in col.name.upper():
            return True
    return False


def _infer_prop_model(obj):
    if "ga_prop_model" in obj:
        return obj.get("ga_prop_model")

    for col in obj.users_collection:
        if col.name != ROOT_COLLECTION_NAME and not col.name.startswith("Scene"):
            return re.sub(r"\.\d+$", "", col.name)

    clean = re.sub(r"\.\d+$", "", obj.name)
    clean = re.sub(r"_p\d+$", "", clean)
    clean = re.sub(r"_\d{4}$", "", clean)
    return clean


def export_scene_to_json(out_path, root_col_name):
    root_col = bpy.data.collections.get(root_col_name)
    if not root_col:
        print(f"Nu gasesc colectia '{root_col_name}' in scena!")
        return

    grouped_props = {}
    seen_instances = set()

    for obj in root_col.all_objects:
        if obj.type != "MESH" or _is_terrain_object(obj):
            continue

        base_inst_name = obj.get("ga_instance_name", re.sub(r"_p\d+(\.\d+)?$", "", obj.name))
        unique_key = (base_inst_name, round(obj.location.x, 4), round(obj.location.y, 4), round(obj.location.z, 4))
        if unique_key in seen_instances:
            continue
        seen_instances.add(unique_key)

        prop_model = _infer_prop_model(obj)
        rot_e = obj.matrix_world.to_euler("XYZ")
        loc = obj.matrix_world.to_translation()
        sca = obj.matrix_world.to_scale()

        entry = {
            "instance_name": base_inst_name,
            "position": (round(loc.x, 5), round(loc.y, 5), round(loc.z, 5)),
            "rotation_deg": (
                round(math.degrees(rot_e.x), 4),
                round(math.degrees(rot_e.y), 4),
                round(math.degrees(rot_e.z), 4),
            ),
            "scale": (round(sca.x, 5), round(sca.y, 5), round(sca.z, 5)),
            "lightmap": obj.get("lightmap", ""),
        }
        grouped_props.setdefault(prop_model, list()).append(entry)

    has_terrain_col = any("TERRAIN" in c.name.upper() for c in root_col.children)

    vertexcloud_grass = {}
    vc_col = bpy.data.collections.get("VERTEXCLOUD_GRASS")
    if vc_col:
        for vc_obj in vc_col.objects:
            if vc_obj.type != "MESH":
                continue
            g_type = vc_obj.get("ga_grass_type", vc_obj.name.replace("VertexCloud_", ""))
            mesh = vc_obj.data
            mw = vc_obj.matrix_world
            rot_attr = mesh.attributes.get("rot")
            sca_attr = mesh.attributes.get("scale")

            pts_list = []
            for idx, v in enumerate(mesh.vertices):
                w_co = mw @ v.co
                r_vec = rot_attr.data[idx].vector if rot_attr else (0.0, 0.0, 0.0)
                s_vec = sca_attr.data[idx].vector if sca_attr else (1.0, 1.0, 1.0)
                if s_vec[0] == 0.0 and s_vec[1] == 0.0 and s_vec[2] == 0.0:
                    s_vec = (1.0, 1.0, 1.0)
                pts_list.append((
                    round(w_co.x, 5), round(w_co.y, 5), round(w_co.z, 5),
                    round(r_vec[0], 5), round(r_vec[1], 5), round(r_vec[2], 5),
                    round(s_vec[0], 5), round(s_vec[1], 5), round(s_vec[2], 5),
                ))
            vertexcloud_grass[g_type] = pts_list

    json_data = {
        "level_name": root_col_name,
        "terrain_blend": "terrain/terrain.blend" if has_terrain_col else "",
        "props_dir": "props",
        "extra_dir": "extra_models",
        "deco_models": tuple(root_col.get("deco_models", ())),
        "vertexcloud_grass": vertexcloud_grass,
        "props": grouped_props,
    }


    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:

        json.dump(json_data, f, indent=2)

    total_insts = sum(len(v) for v in grouped_props.values())
    print(f"Salvate {total_insts} instante ({len(grouped_props)} tipuri de props) in: {out_path}")


if __name__ == "__main__":
    export_scene_to_json(OUTPUT_JSON_PATH, ROOT_COLLECTION_NAME)

