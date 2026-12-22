import os
import struct
import math
import bpy
from mathutils import Vector, Quaternion, Matrix

LE = chr(60)
BE = chr(62)

def _unpack_three_comp_40(b5):
    # Buffer-ul intern spline este Little-Endian!
    val = b5[0] | (b5[1] << 8) | (b5[2] << 16) | (b5[3] << 24) | (b5[4] << 32)
    max_idx = (val >> 36) & 0x3
    max_sign = -1.0 if ((val >> 38) & 0x1) else 1.0
    scale = 1.0 / (2047.0 * math.sqrt(2.0))

    comps = list()
    for i in range(3):
        raw12 = (val >> (i * 12)) & 0xFFF
        signed12 = raw12 - 2047
        comps.append(signed12 * scale)

    sq_sum = comps[0] * comps[0] + comps[1] * comps[1] + comps[2] * comps[2]
    w_val = max_sign * math.sqrt(max(0.0, 1.0 - sq_sum))

    q = list((0.0, 0.0, 0.0, 0.0))
    c_i = 0
    for axis in range(4):
        if axis == max_idx:
            q[axis] = w_val
        else:
            q[axis] = comps[c_i]
            c_i += 1
    return Quaternion((q[3], q[0], q[1], q[2])).normalized()

def _eval_bspline_scalar(u, degree, knots, cps):
    n = len(cps) - 1
    if n <= 0:
        return cps[0] if cps else 0.0
    if u <= knots[degree]:
        return cps[0]
    if u >= knots[n + 1]:
        return cps[n]

    span = degree
    for i in range(degree, n + 1):
        if knots[i] <= u < knots[i + 1]:
            span = i
            break

    d = list(cps[span - degree + j] for j in range(degree + 1))
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            k_left = knots[span - degree + j]
            k_right = knots[span + 1 + j - r]
            denom = float(k_right - k_left)
            alpha = (u - k_left) / denom if denom > 1e-6 else 0.0
            d[j] = (1.0 - alpha) * d[j - 1] + alpha * d[j]
    return d[degree]

def _eval_bspline_quat(u, degree, knots, quats):
    n = len(quats) - 1
    if n <= 0:
        return quats[0].copy() if quats else Quaternion((1.0, 0.0, 0.0, 0.0))
    if u <= knots[degree]:
        return quats[0].copy()
    if u >= knots[n + 1]:
        return quats[n].copy()

    span = degree
    for i in range(degree, n + 1):
        if knots[i] <= u < knots[i + 1]:
            span = i
            break

    d = list()
    for j in range(degree + 1):
        q_cur = quats[span - degree + j].copy()
        if j > 0 and q_cur.dot(d[j - 1]) < 0.0:
            q_cur.negate()
        d.append(q_cur)

    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            k_left = knots[span - degree + j]
            k_right = knots[span + 1 + j - r]
            denom = float(k_right - k_left)
            alpha = (u - k_left) / denom if denom > 1e-6 else 0.0
            d[j] = d[j - 1].slerp(d[j], alpha)
    return d[degree].normalized()

def _read_spline_axis_group(buf, pos, active_bits):
    num_cp = struct.unpack(LE + "H", buf[pos : pos + 2])[0] + 1
    degree = buf[pos + 2]
    num_knots = num_cp + degree + 1
    knots = tuple(buf[pos + 3 : pos + 3 + num_knots])
    pos += 3 + num_knots
    if pos & 1:
        pos += 1

    n_axes = len(active_bits)
    bounds = list()
    for _ in range(n_axes):
        off_v, scl_v = struct.unpack(LE + "2f", buf[pos : pos + 8])
        bounds.append((off_v, scl_v))
        pos += 8

    axis_cps = tuple(list() for _ in range(n_axes))
    for _ in range(num_cp):
        for a_i in range(n_axes):
            raw16 = struct.unpack(LE + "H", buf[pos : pos + 2])[0]
            pos += 2
            off_v, scl_v = bounds[a_i]
            axis_cps[a_i].append(off_v + (raw16 / 65535.0) * scl_v)

    return pos, degree, knots, axis_cps

def _read_spline_rot_group(buf, pos):
    num_cp = struct.unpack(LE + "H", buf[pos : pos + 2])[0] + 1
    degree = buf[pos + 2]
    num_knots = num_cp + degree + 1
    knots = tuple(buf[pos + 3 : pos + 3 + num_knots])
    pos += 3 + num_knots

    quats = list()
    for _ in range(num_cp):
        quats.append(_unpack_three_comp_40(buf[pos : pos + 5]))
        pos += 5

    return pos, degree, knots, quats
def parse_hkx_spline_animation(hkx_path):
    with open(hkx_path, "rb") as f:
        hkx = f.read()

    d_abs, d_loc, d_glob, d_virt = struct.unpack(BE + "4I", hkx[0xB4:0xC4])
    cn_abs = struct.unpack(BE + "I", hkx[0x54:0x58])[0]
    v_cnt = (struct.unpack(BE + "I", hkx[0xCC:0xD0])[0] - d_virt) // 12

    anim_off, bind_off = 0xB0, None
    for v in range(v_cnt):
        vo = d_abs + d_virt + v * 12
        d_off, _, cl_off = struct.unpack(BE + "3I", hkx[vo : vo + 12])
        if d_off != 0xFFFFFFFF:
            cname = hkx[cn_abs + cl_off : cn_abs + cl_off + 64].split(b"\x00")[0].decode("ascii", errors="ignore")
            if cname == "hkaSplineSkeletalAnimation":
                anim_off = d_off
            elif cname == "hkaAnimationBinding":
                bind_off = d_off

    hdr = struct.unpack(BE + "3If9I3f", hkx[d_abs + anim_off : d_abs + anim_off + 64])
    dur, n_tracks, n_frames, mask_sz, frame_dur = hdr[3], hdr[4], hdr[9], hdr[12], hdr[15]
    fps = round(1.0 / frame_dur) if frame_dur > 1e-6 else 30

    l_cnt = (d_glob - d_loc) // 8
    fixups = dict(struct.unpack(BE + "2I", hkx[d_abs + d_loc + lf * 8 : d_abs + d_loc + (lf + 1) * 8]) for lf in range(l_cnt))
    data_off = fixups.get(anim_off + 0x70, 0)
    buf = hkx[d_abs + data_off : d_abs + d_loc]

    track_to_bone = tuple(range(n_tracks))
    if bind_off is not None:
        b_cnt = struct.unpack(BE + "I", hkx[d_abs + bind_off + 8 : d_abs + bind_off + 12])[0]
        b_arr_off = fixups.get(bind_off + 0x0C, bind_off + 0x20)
        if b_cnt > 0 and d_abs + b_arr_off + b_cnt * 2 <= len(hkx):
            track_to_bone = struct.unpack(BE + f"{b_cnt}h", hkx[d_abs + b_arr_off : d_abs + b_arr_off + b_cnt * 2])

    pos = mask_sz
    tracks_out = dict()
    for t in range(n_tracks):
        m0, m1, m2, m3 = buf[t * 4 : (t + 1) * 4]
        if m1 == 0 and m2 == 0 and m3 == 0:
            continue

        pos_static, pos_spline, dyn_p_axes = list((0.0, 0.0, 0.0)), None, list()
        for ax in range(3):
            if m1 & (1 << ax):
                pos_static[ax] = struct.unpack(LE + "f", buf[pos : pos + 4])[0]
                pos += 4
            elif m1 & (1 << (ax + 4)):
                dyn_p_axes.append(ax)
        if dyn_p_axes:
            pos, p_deg, p_knots, p_cps = _read_spline_axis_group(buf, pos, dyn_p_axes)
            pos_spline = (dyn_p_axes, p_deg, p_knots, p_cps)

        rot_static, rot_spline = Quaternion((1.0, 0.0, 0.0, 0.0)), None
        if m2 & 0x0F:
            if pos & 1:
                pos += 1
            rot_static = _unpack_three_comp_40(buf[pos : pos + 5])
            pos += 5
        elif m2 & 0xF0:
            pos, r_deg, r_knots, r_quats = _read_spline_rot_group(buf, pos)
            rot_spline = (r_deg, r_knots, r_quats)

        scl_static, scl_spline, dyn_s_axes = list((1.0, 1.0, 1.0)), None, list()
        for ax in range(3):
            if m3 & (1 << ax):
                scl_static[ax] = struct.unpack(LE + "f", buf[pos : pos + 4])[0]
                pos += 4
            elif m3 & (1 << (ax + 4)):
                dyn_s_axes.append(ax)
        if dyn_s_axes:
            pos, s_deg, s_knots, s_cps = _read_spline_axis_group(buf, pos, dyn_s_axes)
            scl_spline = (dyn_s_axes, s_deg, s_knots, s_cps)

        pos = (pos + 3) & ~3

        bone_idx = track_to_bone[t] if t < len(track_to_bone) else t
        frames_data = list()
        for f_idx in range(n_frames):
            u = float(f_idx)
            pv = list(pos_static)
            if pos_spline:
                axes, deg, knots, cps = pos_spline
                for i_a, ax in enumerate(axes):
                    pv[ax] = _eval_bspline_scalar(u, deg, knots, cps[i_a])
            qv = _eval_bspline_quat(u, rot_spline[0], rot_spline[1], rot_spline[2]) if rot_spline else rot_static
            sv = list(scl_static)
            if scl_spline:
                axes, deg, knots, cps = scl_spline
                for i_a, ax in enumerate(axes):
                    sv[ax] = _eval_bspline_scalar(u, deg, knots, cps[i_a])
            frames_data.append((Vector(pv), qv, Vector(sv), m1 != 0))

        tracks_out[bone_idx] = frames_data

    return {"name": os.path.splitext(os.path.basename(hkx_path))[0], "fps": fps, "num_frames": n_frames, "tracks": tracks_out}

def apply_hkx_action_to_armature(arm_obj, hkx_path, skel_bones=None):
    anim = parse_hkx_spline_animation(hkx_path)
    act = bpy.data.actions.new(name=anim["name"])
    if not arm_obj.animation_data:
        arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    bpy.context.scene.render.fps = anim["fps"]
    bpy.context.scene.frame_start = 0
    bpy.context.scene.frame_end = max(0, anim["num_frames"] - 1)

    bones_list = list(arm_obj.data.bones)
    pose_bones = arm_obj.pose.bones
    is_additive = ("_add_" in anim["name"].lower())

    for pb in pose_bones:
        pb.rotation_mode = "QUATERNION"
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)

    maya_world_bind = list()
    for idx, b in enumerate(bones_list):
        raw_m = b.get("hk_bind_world")
        if raw_m and len(raw_m) == 16:
            maya_world_bind.append(Matrix((raw_m[0:4], raw_m[4:8], raw_m[8:12], raw_m[12:16])))
        elif skel_bones and idx < len(skel_bones):
            m = skel_bones[idx].get("matrix").copy()
            try:
                m.invert()
            except Exception:
                m = b.matrix_local.copy()
            maya_world_bind.append(m)
        else:
            maya_world_bind.append(b.matrix_local.copy())

    maya_local_bind = list()
    bone_offset = list()
    bone_offset_inv = list()
    for idx, b in enumerate(bones_list):
        p_idx = bones_list.index(b.parent) if b.parent else -1
        if p_idx >= 0:
            maya_local_bind.append(maya_world_bind[p_idx].inverted() @ maya_world_bind[idx])
        else:
            maya_local_bind.append(maya_world_bind[idx].copy())
        off_m = maya_world_bind[idx].inverted() @ b.matrix_local
        bone_offset.append(off_m)
        bone_offset_inv.append(off_m.inverted())

    for bone_idx, frames in anim["tracks"].items():
        if bone_idx not in range(len(bones_list)):
            continue
        b_name = bones_list[bone_idx].name
        pb = pose_bones.get(b_name)
        if not pb:
            continue

        m_bind_inv = maya_local_bind[bone_idx].inverted()
        off_m = bone_offset[bone_idx]
        off_inv = bone_offset_inv[bone_idx]

        for f_idx, (loc, rot, scl, has_pos) in enumerate(frames):
            if is_additive:
                delta_maya = Matrix.Translation(loc) @ rot.to_matrix().to_4x4()
            else:
                use_loc = loc if has_pos else maya_local_bind[bone_idx].to_translation()
                anim_maya = Matrix.Translation(use_loc) @ rot.to_matrix().to_4x4()
                delta_maya = m_bind_inv @ anim_maya

            basis = off_inv @ delta_maya @ off_m
            pb.location = basis.to_translation()
            pb.rotation_quaternion = basis.to_quaternion()
            pb.scale = scl
            pb.keyframe_insert(data_path="location", frame=f_idx)
            pb.keyframe_insert(data_path="rotation_quaternion", frame=f_idx)
            pb.keyframe_insert(data_path="scale", frame=f_idx)

    print(f"[ANIM] Importata '{anim['name']}' (additive={is_additive}, {anim['num_frames']} frames @ {anim['fps']} FPS) pe {arm_obj.name}!")
    return act
