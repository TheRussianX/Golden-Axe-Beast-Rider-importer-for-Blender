import bpy
import struct
import math
from mathutils import Matrix, Vector

def extract_skeletons(data, meta_entries, be):
    skeletons = list()
    for m_idx, m in enumerate(meta_entries):
        if m.get("tag") == 0x00070010 and m.get("size") >= 96:
            off, sz = m.get("abs_offset"), m.get("size")
            if off + sz > len(data):
                continue
            _, _, names_rel, bone_count = struct.unpack(be + "4I", data[off : off + 16])
            if bone_count == 0 or bone_count > 512 or 16 + bone_count * 76 > sz or off + names_rel + 12 > len(data):
                continue

            # La names_rel sunt intotdeauna 12 bytes (3 float-uri) inainte de primul nume de os
            names_blob = data[off + names_rel + 12 : off + sz]

            bones = list()
            for b in range(bone_count):
                b_off = off + 16 + b * 76
                _, parent_idx, name_off = struct.unpack(be + "IiI", data[b_off : b_off + 12])
                fl = struct.unpack(be + "16f", data[b_off + 12 : b_off + 76])
                mat = Matrix((
                    (fl[0], fl[4], fl[8], fl[12]),
                    (fl[1], fl[5], fl[9], fl[13]),
                    (fl[2], fl[6], fl[10], fl[14]),
                    (fl[3], fl[7], fl[11], fl[15]),
                ))

                b_name = f"bone_{b:03d}"
                if name_off in range(len(names_blob)):
                    end_s = names_blob.find(b"\x00", name_off)
                    if end_s != -1:
                        decoded = names_blob[name_off:end_s].decode("ascii", errors="ignore")
                        if decoded:
                            b_name = decoded

                bones.append({
                    "index": b,
                    "parent": -1 if (b == 0 and parent_idx == 0) else parent_idx,
                    "name": b_name,
                    "matrix": mat,
                })

            skeletons.append({"meta_idx": m_idx, "offset": off, "bones": bones})
    return skeletons



def extract_palette_from_dc(data, dc_meta, be):
    dc_off, dc_sz = dc_meta.get("abs_offset"), dc_meta.get("size")
    dc_count = (dc_sz & ~3) // 4
    if dc_count > 20 and dc_off + dc_count * 4 <= len(data):
        dc_u32 = struct.unpack(be + f"{dc_count}I", data[dc_off : dc_off + dc_count * 4])
        # Cautam marker-ul de final (..., pal_count, max_inf, bbox_r_float, 1)
        end_pos = dc_count
        while end_pos > 20 and dc_u32[end_pos - 1] == 0:
            end_pos -= 1
        if end_pos > 20 and dc_u32[end_pos - 1] == 1:
            pal_count = dc_u32[end_pos - 4]
            start_idx = end_pos - 4 - pal_count
            if pal_count in range(1, 256) and start_idx >= 16:
                return list(dc_u32[start_idx : end_pos - 4])
    return []


def build_blender_armature(name, skeleton, collection):
    arm_data = bpy.data.armatures.new(name + "_ArmatureData")
    arm_obj = bpy.data.objects.new(name + "_Armature", arm_data)
    collection.objects.link(arm_obj)

    aux_col = arm_data.collections.new("Aux_Nodes") if hasattr(arm_data, "collections") else None
    aux_names = {"GAME_RootOffset", "GAME_Camera", "GAME_Link", "GAME_Physics"}

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    bones_info = skeleton.get("bones")
    world_mats = []
    for b in bones_info:
        mat = b.get("matrix").copy()
        try:
            mat.invert()
        except Exception:
            pass
        world_mats.append(mat)

    edit_bones = []
    for idx, b in enumerate(bones_info):
        bname = b.get("name")
        eb = arm_data.edit_bones.new(bname)
        w_mat = world_mats[idx]
        head = w_mat.to_translation()
        if math.isnan(head.x) or math.isnan(head.y) or math.isnan(head.z) or head.length > 50.0:
            head = Vector((0.0, 0.0, 0.0))

        children = [c_idx for c_idx, cb in enumerate(bones_info) if cb.get("parent") == idx and c_idx != idx]
        tail = None
        if children:
            c_head = world_mats[children[0]].to_translation()
            if (c_head - head).length > 1e-3 and c_head.length < 50.0:
                tail = c_head
        if tail is None:
            p_idx = b.get("parent")
            if p_idx in range(len(world_mats)) and p_idx != idx:
                p_head = world_mats[p_idx].to_translation()
                seg = head - p_head
                if seg.length > 1e-3 and seg.length < 10.0:
                    tail = head + seg.normalized() * min(0.05, seg.length * 0.65)
        if tail is None:
            y_dir = Vector((w_mat[0][1], w_mat[1][1], w_mat[2][1]))
            y_dir = (y_dir.normalized() * 0.04) if y_dir.length > 1e-4 else Vector((0.0, 0.04, 0.0))
            tail = head + y_dir

        eb.head = head
        eb.tail = tail
        eb["hk_bind_world"] = tuple(v for row in w_mat for v in row)
        if aux_col and bname in aux_names:
            aux_col.assign(eb)
        edit_bones.append(eb)

    for idx, b in enumerate(bones_info):
        p_idx = b.get("parent")
        if p_idx in range(len(edit_bones)) and p_idx != idx:
            edit_bones[idx].parent = edit_bones[p_idx]

    bpy.ops.object.mode_set(mode="OBJECT")
    if aux_col:
        aux_col.is_visible = False
    return arm_obj

def apply_skin_weights(obj, geom_data, palette, skeleton_bones, arm_obj):
    weights = geom_data.get("weights")
    bone_ids = geom_data.get("bone_ids")
    if not weights or not bone_ids or not arm_obj:
        return

    num_skel_bones = len(skeleton_bones)
    vgroups = {b["index"]: obj.vertex_groups.new(name=b["name"]) for b in skeleton_bones}

    for v_idx in range(len(weights)):
        w_list = weights[v_idx]
        b_list = bone_ids[v_idx]
        for slot in range(4):
            w = w_list[slot]
            if w <= 0.001:
                continue
            local_b = b_list[slot]
            real_b = palette[local_b] if (palette and local_b in range(len(palette))) else local_b
            if real_b in range(num_skel_bones):
                vgroups[real_b].add([v_idx], w, "ADD")

    obj.parent = arm_obj
    mod = obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj

