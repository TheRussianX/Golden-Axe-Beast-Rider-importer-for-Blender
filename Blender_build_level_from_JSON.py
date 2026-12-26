import bpy
import os
import json
import math
from mathutils import Euler, Vector
import sys

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

LEVEL_JSON_PATH = r"D:\Download\Golden_Axe_BR\model\MOD_WORKSPACE\DVD_Act1_Level1\DVD_Act1_Level1_level_data.json"
CLEAR_SCENE_BEFORE_BUILD = True
LOAD_TERRAIN = True
LOAD_GRASS = True
# Do not enable both LOAD_GRASS and IMPORT_VERTEXCLOUD_GRASS at the same time
IMPORT_VERTEXCLOUD_GRASS = True

def _append_terrain(terrain_blend_path, root_col):
    if not os.path.exists(terrain_blend_path):
        print(f"Nu gasesc fisierul de teren: {terrain_blend_path}")
        return

    with bpy.data.libraries.load(terrain_blend_path, link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)

    t_col = bpy.data.collections.new("TERRAIN_EXPORT")
    root_col.children.link(t_col)

    count = 0
    for obj in data_to.objects:
        if obj is not None:
            t_col.objects.link(obj)
            count += 1

    # Re-verificam ca texturile diffuse/ao/mask din teren sa ramana pe EXTEND
    for mat in bpy.data.materials:
        if mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image:
                    nm = node.image.name.lower()
                    if "diffuse" in nm or "ao" in nm or "mask" in nm:
                        node.extension = "EXTEND"

    print(f"Teren incarcat: {count} chunks.")


def _get_socket(sockets, *names, fallback_idx=0):
    for nm in names:
        s = sockets.get(nm)
        if s is not None and s.enabled:
            return s
    for s in sockets:
        if s.enabled and s.type != "CUSTOM":
            return s
    return sockets[fallback_idx]


def _create_grass_geonodes_modifier(mod_name, channel_idx, prefab_obj, density=1.8):
    ng = bpy.data.node_groups.get(mod_name)
    if ng:
        return ng

    ng = bpy.data.node_groups.new(mod_name, "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    n_in = ng.nodes.new("NodeGroupInput")
    n_in.location = (-800, 0)
    n_out = ng.nodes.new("NodeGroupOutput")
    n_out.location = (800, 0)

    # Citim atributul TerrainWeights (RGBA) de pe vertecsii terenului
    n_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_attr.data_type = "FLOAT_COLOR"
    _get_socket(n_attr.inputs, "Name").default_value = "TerrainWeights"
    n_attr.location = (-800, -250)

    n_sep = ng.nodes.new("FunctionNodeSeparateColor")
    n_sep.location = (-580, -250)
    ng.links.new(_get_socket(n_attr.outputs, "Attribute"), _get_socket(n_sep.inputs, "Color"))

    # Selectam canalul (0=Red, 1=Green, 2=Blue, 3=Alpha)
    ch_names = ("Red", "Green", "Blue", "Alpha")
    ch_out = _get_socket(n_sep.outputs, ch_names[channel_idx % 4], fallback_idx=channel_idx % 4)

    # Inmultim greutatea din teren cu densitatea dorita
    n_mul = ng.nodes.new("ShaderNodeMath")
    n_mul.operation = "MULTIPLY"
    n_mul.inputs[1].default_value = density
    n_mul.location = (-360, -250)
    ng.links.new(ch_out, n_mul.inputs[0])

    # Distribuim puncte pe suprafata chunk-ului de teren
    n_dist = ng.nodes.new("GeometryNodeDistributePointsOnFaces")
    
    n_dist.distribute_method = "RANDOM"
    _get_socket(n_dist.inputs, "Seed").default_value = 100 + channel_idx * 37
    n_dist.location = (-120, -100)
    ng.links.new(_get_socket(n_in.outputs, "Geometry"), _get_socket(n_dist.inputs, "Mesh", "Geometry"))
    ng.links.new(_get_socket(n_mul.outputs, "Value"), _get_socket(n_dist.inputs, "Density"))

    # Aducem prefab-ul de iarba/floare in spatiul lui local (ORIGINAL)
    n_obj = ng.nodes.new("GeometryNodeObjectInfo")
    
    _get_socket(n_obj.inputs, "Object").default_value = prefab_obj
    as_inst = _get_socket(n_obj.inputs, "As Instance")
    if as_inst is not None:
        as_inst.default_value = True
    n_obj.transform_space = "ORIGINAL"
    n_obj.location = (-120, -380)

    # Instantiem iarba pe punctele generate
    n_inst = ng.nodes.new("GeometryNodeInstanceOnPoints")
    n_inst.location = (180, -150)
    ng.links.new(_get_socket(n_dist.outputs, "Points"), _get_socket(n_inst.inputs, "Points"))
    ng.links.new(_get_socket(n_obj.outputs, "Geometry"), _get_socket(n_inst.inputs, "Instance"))
    ng.links.new(_get_socket(n_dist.outputs, "Rotation"), _get_socket(n_inst.inputs, "Rotation"))

    # Rotatie aleatorie pe axa Z
    n_rand_rot = ng.nodes.new("FunctionNodeRandomValue")
    n_rand_rot.data_type = "FLOAT_VECTOR"
    _get_socket(n_rand_rot.inputs, "Min").default_value = (0.0, 0.0, 0.0)
    _get_socket(n_rand_rot.inputs, "Max").default_value = (0.0, 0.0, math.tau)
    n_rand_rot.location = (-120, -600)

    n_rot = ng.nodes.new("GeometryNodeRotateInstances")
    n_rot.location = (380, -150)
    local_sp = _get_socket(n_rot.inputs, "Local Space")
    if local_sp is not None:
        local_sp.default_value = True
    ng.links.new(_get_socket(n_inst.outputs, "Instances"), _get_socket(n_rot.inputs, "Instances"))
    ng.links.new(_get_socket(n_rand_rot.outputs, "Value"), _get_socket(n_rot.inputs, "Rotation"))


    # Unim terenul original cu instantele de iarba generate
    n_join = ng.nodes.new("GeometryNodeJoinGeometry")
    n_join.location = (600, 0)
    ng.links.new(_get_socket(n_in.outputs, "Geometry"), _get_socket(n_join.inputs, "Geometry"))
    ng.links.new(_get_socket(n_rot.outputs, "Instances"), _get_socket(n_join.inputs, "Geometry"))
    ng.links.new(_get_socket(n_join.outputs, "Geometry"), _get_socket(n_out.inputs, "Geometry"))

    return ng



def _setup_terrain_grass_scatter(base_dir, root_col, deco_models, extra_dir_name="extra_models"):
    t_col = bpy.data.collections.get("TERRAIN_EXPORT")
    if not t_col or not deco_models:
        return

    extra_root = os.path.join(base_dir, extra_dir_name)
    if not os.path.isdir(extra_root):
        return

    prefab_col = bpy.data.collections.new("GRASS_PREFABS")
    root_col.children.link(prefab_col)
    prefab_col.hide_viewport = True
    prefab_col.hide_render = True

    loaded_prefabs = {}
    for ch_idx, g_name in enumerate(deco_models):
        b_path = os.path.join(extra_root, g_name, f"{g_name}.blend")
        if not os.path.exists(b_path):
            continue
        with bpy.data.libraries.load(b_path, link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        for obj in data_to.objects:
            if obj is not None and obj.type == "MESH":
                prefab_col.objects.link(obj)
                loaded_prefabs[ch_idx] = obj
                break

    if not loaded_prefabs:
        return

    node_groups = {}
    for ch_idx, p_obj in loaded_prefabs.items():
        dens = 0.6 if "lupin" in p_obj.name.lower() or "flower" in p_obj.name.lower() else 2.2
        ng = _create_grass_geonodes_modifier(f"GN_Deco_{p_obj.name}", ch_idx, p_obj, density=dens)
        node_groups[ch_idx] = ng

    applied = 0
    for chunk in t_col.all_objects:
        if chunk.type != "MESH" or "TerrainWeights" not in chunk.data.color_attributes:
            continue
        for ch_idx, ng in node_groups.items():
            mod = chunk.modifiers.new(name=ng.name, type="NODES")
            mod.node_group = ng
        applied += 1

    print(f"Distribuita vegetatia ({len(loaded_prefabs)} tipuri) pe {applied} chunks de teren!")

def _find_deco_blend(extra_root, g_name):
    direct = os.path.join(extra_root, g_name, f"{g_name}.blend")
    if os.path.exists(direct):
        return direct
    g_low = g_name.lower()
    if os.path.isdir(extra_root):
        for folder in os.listdir(extra_root):
            if g_low in folder.lower() or folder.lower() in g_low:
                cand = os.path.join(extra_root, folder, f"{folder}.blend")
                if os.path.exists(cand):
                    return cand
    return None


def _build_vertexcloud_object(p_name, points_data, prefab_obj, target_col):
    ng_name = f"GN_VertexCloud_{p_name}"
    ng = bpy.data.node_groups.get(ng_name)
    if not ng:
        ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
        ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

        n_in = ng.nodes.new("NodeGroupInput")
        n_in.location = (-700, 0)
        n_out = ng.nodes.new("NodeGroupOutput")
        n_out.location = (600, 0)

        n_rot_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
        n_rot_attr.data_type = "FLOAT_VECTOR"
        _get_socket(n_rot_attr.inputs, "Name").default_value = "rot"
        n_rot_attr.location = (-700, -220)

        n_sca_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
        n_sca_attr.data_type = "FLOAT_VECTOR"
        _get_socket(n_sca_attr.inputs, "Name").default_value = "scale"
        n_sca_attr.location = (-700, -440)

        n_sca_len = ng.nodes.new("ShaderNodeVectorMath")
        n_sca_len.operation = "LENGTH"
        n_sca_len.location = (-460, -440)
        ng.links.new(_get_socket(n_sca_attr.outputs, "Attribute"), n_sca_len.inputs[0])

        n_is_valid_sca = ng.nodes.new("FunctionNodeCompare")
        n_is_valid_sca.data_type = "FLOAT"
        n_is_valid_sca.operation = "GREATER_THAN"
        n_is_valid_sca.inputs[1].default_value = 0.001
        n_is_valid_sca.location = (-260, -440)
        ng.links.new(_get_socket(n_sca_len.outputs, "Value"), n_is_valid_sca.inputs[0])

        n_switch_sca = ng.nodes.new("GeometryNodeSwitch")
        n_switch_sca.input_type = "VECTOR"
        _get_socket(n_switch_sca.inputs, "False").default_value = (1.0, 1.0, 1.0)
        n_switch_sca.location = (-40, -440)
        ng.links.new(_get_socket(n_is_valid_sca.outputs, "Result"), _get_socket(n_switch_sca.inputs, "Switch"))
        ng.links.new(_get_socket(n_sca_attr.outputs, "Attribute"), _get_socket(n_switch_sca.inputs, "True"))

        n_obj = ng.nodes.new("GeometryNodeObjectInfo")
        _get_socket(n_obj.inputs, "Object").default_value = prefab_obj
        as_inst = _get_socket(n_obj.inputs, "As Instance")
        if as_inst is not None:
            as_inst.default_value = True
        n_obj.transform_space = "ORIGINAL"
        n_obj.location = (-350, 220)

        n_inst = ng.nodes.new("GeometryNodeInstanceOnPoints")
        n_inst.location = (260, 0)
        ng.links.new(_get_socket(n_in.outputs, "Geometry"), _get_socket(n_inst.inputs, "Points"))
        ng.links.new(_get_socket(n_obj.outputs, "Geometry"), _get_socket(n_inst.inputs, "Instance"))
        ng.links.new(_get_socket(n_rot_attr.outputs, "Attribute"), _get_socket(n_inst.inputs, "Rotation"))
        ng.links.new(_get_socket(n_switch_sca.outputs, "Output"), _get_socket(n_inst.inputs, "Scale"))
        ng.links.new(_get_socket(n_inst.outputs, "Instances"), _get_socket(n_out.inputs, "Geometry"))

    coords = [(p[0], p[1], p[2]) for p in points_data]
    mesh = bpy.data.meshes.new(f"VertexCloud_{p_name}_Mesh")
    mesh.from_pydata(coords, (), ())

    attr_rot = mesh.attributes.new(name="rot", type="FLOAT_VECTOR", domain="POINT")
    attr_sca = mesh.attributes.new(name="scale", type="FLOAT_VECTOR", domain="POINT")

    flat_rot = [c for p in points_data for c in (p[3], p[4], p[5])]
    flat_sca = [c for p in points_data for c in (p[6], p[7], p[8])]
    if flat_rot:
        attr_rot.data.foreach_set("vector", flat_rot)
        attr_sca.data.foreach_set("vector", flat_sca)

    mesh.update()

    obj = bpy.data.objects.new(f"VertexCloud_{p_name}", mesh)
    obj["ga_grass_type"] = p_name
    target_col.objects.link(obj)

    mod = obj.modifiers.new(name=ng.name, type="NODES")
    mod.node_group = ng
    
    mod.show_in_editmode = True
    mod.show_on_cage = False  #daca nu intentionezi sa editezi iarba poate ramane False
    return obj






def build_level(json_path):
    if not os.path.exists(json_path):
        print(f"Nu gasesc JSON-ul: {json_path}")
        return

    with open(json_path, "r", encoding="utf-8") as f:
        level_data = json.load(f)

    if CLEAR_SCENE_BEFORE_BUILD:
        for obj in tuple(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        for col in tuple(bpy.data.collections):
            bpy.data.collections.remove(col)
        for mesh in tuple(bpy.data.meshes):
            bpy.data.meshes.remove(mesh)
        for mat in tuple(bpy.data.materials):
            bpy.data.materials.remove(mat)
        for img in tuple(bpy.data.images):
            bpy.data.images.remove(img)

    base_dir = os.path.dirname(json_path)
    props_root = os.path.join(base_dir, level_data.get("props_dir", "props"))
    level_name = level_data.get("level_name", "Level_Rebuilt")

    root_col = bpy.data.collections.new(level_name)
    bpy.context.scene.collection.children.link(root_col)

    # Pastram deco_models ca proprietate pe colectia radacina pentru re-export
    deco_models = level_data.get("deco_models", ())
    if deco_models:
        root_col["deco_models"] = tuple(deco_models)

    # 1. Incarcam terenul (chunks)
    terrain_rel = level_data.get("terrain_blend", "")
    if LOAD_TERRAIN and terrain_rel:
        terrain_abs = os.path.normpath(os.path.join(base_dir, terrain_rel))
        _append_terrain(terrain_abs, root_col)

    # 2. Incarcam si instantiem props-urile
    props_dict = level_data.get("props", {})

    total_placed = 0
    extra_dir_name = level_data.get("extra_dir", "extra_models")
    extra_root = os.path.join(base_dir, extra_dir_name)

    for prop_name, instances in props_dict.items():
        blend_path = os.path.join(props_root, prop_name, f"{prop_name}.blend")
        if not os.path.exists(blend_path):
            blend_path = os.path.join(extra_root, prop_name, f"{prop_name}.blend")
        if not os.path.exists(blend_path):
            print(f"Lipseste .blend pentru prop-ul: {prop_name}")
            continue


        with bpy.data.libraries.load(blend_path, link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)

        template_objs = tuple(obj for obj in data_to.objects if obj is not None and obj.type == "MESH")
        if not template_objs:
            continue

        prop_col = bpy.data.collections.new(prop_name)
        root_col.children.link(prop_col)

        for inst in instances:
            inst_name = inst.get("instance_name", prop_name)
            pos = Vector(inst.get("position", (0.0, 0.0, 0.0)))
            rot_deg = inst.get("rotation_deg", (0.0, 0.0, 0.0))
            sca = Vector(inst.get("scale", (1.0, 1.0, 1.0)))
            lm = inst.get("lightmap", "")

            rot_rad = Euler((
                math.radians(rot_deg[0]),
                math.radians(rot_deg[1]),
                math.radians(rot_deg[2]),
            ), "XYZ")

            for sub_i, tpl in enumerate(template_objs):
                obj_name = inst_name if len(template_objs) == 1 else f"{inst_name}_p{sub_i}"
                new_obj = bpy.data.objects.new(obj_name, tpl.data)
                new_obj.location = pos
                new_obj.rotation_mode = "XYZ"
                new_obj.rotation_euler = rot_rad
                new_obj.scale = sca

                new_obj["ga_prop_model"] = prop_name
                new_obj["ga_instance_name"] = inst_name
                if lm:
                    new_obj["lightmap"] = lm

                prop_col.objects.link(new_obj)
                total_placed += 1

        for tpl in template_objs:
            bpy.data.objects.remove(tpl, do_unlink=True)

    # 3. Distribuim automat iarba si florile pe teren folosind TerrainWeights
    extra_dir_name = level_data.get("extra_dir", "extra_models")
    
    vc_grass_data = level_data.get("vertexcloud_grass", {})
    if IMPORT_VERTEXCLOUD_GRASS and vc_grass_data:
        prefab_col = bpy.data.collections.get("GRASS_PREFABS") or bpy.data.collections.new("GRASS_PREFABS")
        if prefab_col.name not in root_col.children:
            root_col.children.link(prefab_col)
        prefab_col.hide_viewport = True
        prefab_col.hide_render = True

        vc_col = bpy.data.collections.new("VERTEXCLOUD_GRASS")
        root_col.children.link(vc_col)

        for g_type, pts_data in vc_grass_data.items():
            b_path = _find_deco_blend(extra_root, g_type)
            if not b_path:
                print(f"[VC GRASS] Lipseste prefab-ul pentru: {g_type}")
                continue
            with bpy.data.libraries.load(b_path, link=False) as (data_from, data_to):
                data_to.objects = list(data_from.objects)
            prefab_obj = next((o for o in data_to.objects if o is not None and o.type == "MESH"), None)
            if prefab_obj:
                prefab_obj.location = (0.0, 0.0, 0.0)
                prefab_col.objects.link(prefab_obj)
                _build_vertexcloud_object(g_type, pts_data, prefab_obj, vc_col)
                print(f"[VC GRASS] Incarcat {g_type}: {len(pts_data)} vertecsi.")
    elif LOAD_TERRAIN and LOAD_GRASS and deco_models:
        _setup_terrain_grass_scatter(base_dir, root_col, deco_models, extra_dir_name)

    print(f"Nivel reconstruit! Total obiecte props plasate: {total_placed}")

if __name__ == "__main__":
    build_level(LEVEL_JSON_PATH)

