import bpy
import math
from mathutils import Vector

ROOT_COLLECTION_NAME = "DVD_Act1_Level1"


def _get_socket(sockets, *names, fallback_idx=0):
    for nm in names:
        s = sockets.get(nm)
        if s is not None and s.enabled:
            return s
    for s in sockets:
        if s.enabled and s.type != "CUSTOM":
            return s
    return sockets[fallback_idx]


def create_vertexcloud_geonodes(ng_name, prefab_obj, terrain_col=None):
    ng = bpy.data.node_groups.get(ng_name)
    if ng:
        return ng

    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    n_in = ng.nodes.new("NodeGroupInput")
    n_in.location = (-700, 0)
    n_out = ng.nodes.new("NodeGroupOutput")
    n_out.location = (600, 0)

    # Citim atributul 'rot' de pe vertecsi
    n_rot_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_rot_attr.data_type = "FLOAT_VECTOR"
    _get_socket(n_rot_attr.inputs, "Name").default_value = "rot"
    n_rot_attr.location = (-700, -220)

    # Citim atributul 'scale' de pe vertecsi
    n_sca_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_sca_attr.data_type = "FLOAT_VECTOR"
    _get_socket(n_sca_attr.inputs, "Name").default_value = "scale"
    n_sca_attr.location = (-700, -440)

    # Fallback pentru vertecsii noi adaugati manual in Edit Mode (care au scale == (0,0,0))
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

    # Prefab-ul de iarba (cu As Instance = True pentru viteza maxima GPU)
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
    return ng


def build_vertexcloud_object(p_name, points_data, prefab_obj, target_col):
    """points_data: lista de tuple (x, y, z, rx, ry, rz, sx, sy, sz)."""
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

    ng = create_vertexcloud_geonodes(f"GN_VertexCloud_{p_name}", prefab_obj)
    mod = obj.modifiers.new(name=ng.name, type="NODES")
    mod.node_group = ng
    mod.show_in_editmode = True
    mod.show_on_cage = True
    return obj


def bake_grass_to_vertex_clouds():
    root_col = bpy.data.collections.get(ROOT_COLLECTION_NAME)
    t_col = bpy.data.collections.get("TERRAIN_EXPORT")
    g_col = bpy.data.collections.get("GRASS_PREFABS")

    if not root_col or not t_col or not g_col:
        print("[BAKE VC] Lipsesc colectiile DVD_Act1_Level1, TERRAIN_EXPORT sau GRASS_PREFABS!")
        return

    prefabs = {obj.name: obj for obj in g_col.objects if obj.type == "MESH"}
    if not prefabs:
        print("[BAKE VC] Nu exista prefab-uri in GRASS_PREFABS!")
        return

    points_by_type = {name: [] for name in prefabs}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    terrain_names = {obj.name for obj in t_col.all_objects if obj.type == "MESH"}

    for inst in depsgraph.object_instances:
        if not inst.is_instance or not inst.parent:
            continue
        if inst.parent.original.name not in terrain_names:
            continue
        p_name = inst.object.original.name
        if p_name in points_by_type:
            loc, rot_q, sca = inst.matrix_world.decompose()
            rot_e = rot_q.to_euler("XYZ")
            points_by_type[p_name].append((
                round(loc.x, 5), round(loc.y, 5), round(loc.z, 5),
                round(rot_e.x, 5), round(rot_e.y, 5), round(rot_e.z, 5),
                round(sca.x, 5), round(sca.y, 5), round(sca.z, 5),
            ))

    # Eliminam modificatoarele GN_Deco_* de pe cele 256 chunk-uri de teren
    for chunk in t_col.all_objects:
        if chunk.type == "MESH":
            for mod in tuple(chunk.modifiers):
                if mod.name.startswith("GN_Deco_"):
                    chunk.modifiers.remove(mod)

    vc_col = bpy.data.collections.get("VERTEXCLOUD_GRASS")
    if vc_col:
        for old_obj in tuple(vc_col.objects):
            bpy.data.objects.remove(old_obj, do_unlink=True)
    else:
        vc_col = bpy.data.collections.new("VERTEXCLOUD_GRASS")
        root_col.children.link(vc_col)

    for p_name, pts in points_by_type.items():
        build_vertexcloud_object(p_name, pts, prefabs[p_name], vc_col)
        print(f"[BAKE VC] Creat VertexCloud_{p_name}: {len(pts)} vertecsi editabili.")

    # Dezactivam generarea procedurala la exportul ulterior
    if "deco_models" in root_col:
        root_col["deco_models"] = ()


if __name__ == "__main__":
    bake_grass_to_vertex_clouds()
