#fixed Normals
import bpy
import struct
import math

def _half_to_float(h):
    s = (h >> 15) & 0x0001
    e = (h >> 10) & 0x001F
    m = h & 0x03FF
    if e == 0:
        return (-1.0 if s else 1.0) * (2.0 ** -14) * (m / 1024.0) if m != 0 else (-0.0 if s else 0.0)
    elif e == 31:
        return float("-inf") if (m == 0 and s) else (float("inf") if m == 0 else float("nan"))
    return (-1.0 if s else 1.0) * (2.0 ** (e - 15)) * (1.0 + m / 1024.0)

def _unpack_dec3n(val):
    x = val & 0x3FF
    y = (val >> 10) & 0x3FF
    z = (val >> 20) & 0x3FF
    if x & 0x200: x -= 0x400
    if y & 0x200: y -= 0x400
    if z & 0x200: z -= 0x400
    nx, ny, nz = x / 511.0, y / 511.0, z / 511.0
    l = math.sqrt(nx * nx + ny * ny + nz * nz)
    return (nx / l, ny / l, nz / l) if l > 1e-6 else (0.0, 0.0, 1.0)



def _unpack_byte4n_normal(raw_4bytes, be):
    _, b1, b2, b3 = struct.unpack(be + "4b", raw_4bytes)
    fx, fy, fz = -b3 / 127.0, -b2 / 127.0, -b1 / 127.0
    l = math.sqrt(fx * fx + fy * fy + fz * fz)
    return (fx / l, fy / l, fz / l) if l > 1e-6 else (0.0, 0.0, 1.0)


def parse_submesh_geometry(geom_buf, ib_off, ib_sz, vb_off, vb_sz, vb_hdr, be):
    if not geom_buf or ib_off + ib_sz > len(geom_buf) or vb_off + vb_sz > len(geom_buf):
        return None
    if not vb_hdr or vb_hdr.get("num_verts", 0) == 0:
        return None

    num_verts = vb_hdr.get("num_verts")
    s0_stride = vb_hdr.get("s0_stride")
    s1_stride = vb_hdr.get("s1_stride")
    s1_offset = vb_hdr.get("s1_offset")

    if s0_stride == 0 or vb_off + num_verts * s0_stride > len(geom_buf):
        return None

    verts, normals, uvs, uvs2, weights, bone_ids = list(), list(), list(), list(), list(), list()
    has_s1 = (s1_stride > 0 and s1_offset > 0 and (vb_off + s1_offset + num_verts * s1_stride) <= len(geom_buf))
    is_wind_foliage = (vb_hdr.get("fmt_flags") == 0x9 and s0_stride == 16 and has_s1 and s1_stride in (12, 16))


    for v in range(num_verts):
        p0 = vb_off + v * s0_stride
        vx, vy, vz = struct.unpack(be + "3f", geom_buf[p0 : p0 + 12])
        verts.append((vx, vy, vz))

        is_deco_24 = (vb_hdr.get("fmt_flags") == 0x400B and s0_stride == 24 and not has_s1)

        if s0_stride == 20:
            weights.append(list(b / 255.0 for b in geom_buf[p0 + 12 : p0 + 16]))
            bone_ids.append(list(geom_buf[p0 + 16 : p0 + 20]))
        elif s0_stride == 24 and not is_deco_24:
            weights.append(list(b / 255.0 for b in geom_buf[p0 + 16 : p0 + 20]))
            bone_ids.append(list(geom_buf[p0 + 20 : p0 + 24]))
        else:
            weights.append(None)
            bone_ids.append(None)

        if is_deco_24:
            normals.append(_unpack_byte4n_normal(geom_buf[p0 + 12 : p0 + 16], be))
            u_h, v_h = struct.unpack(be + "2e", geom_buf[p0 + 16 : p0 + 20])
            bad = (math.isnan(u_h) or math.isinf(u_h) or math.isnan(v_h) or math.isinf(v_h))
            uvs.append((0.0, 0.0) if bad else (u_h, 1.0 - v_h))
        elif has_s1 and s1_stride >= 4:
            p1 = vb_off + s1_offset + v * s1_stride
            normals.append(_unpack_byte4n_normal(geom_buf[p1 : p1 + 4], be))


        if is_wind_foliage:
            u_h, v_h = struct.unpack(be + "2e", geom_buf[p0 + 12 : p0 + 16])
            bad = (math.isnan(u_h) or math.isinf(u_h) or math.isnan(v_h) or math.isinf(v_h))
            uvs.append((0.0, 0.0) if bad else (u_h, 1.0 - v_h))
            
        elif s0_stride in (16, 24) and not is_deco_24:
            u, tv = struct.unpack(be + "2e", geom_buf[p0 + 12 : p0 + 16])
            bad = (math.isnan(u) or math.isinf(u) or math.isnan(tv) or math.isinf(tv))
            uvs.append((0.0, 0.0) if bad else (u - math.floor(u), 1.0 - tv))
        elif has_s1 and s1_stride >= 8:
            p1 = vb_off + s1_offset + v * s1_stride
            u_h, v_h = struct.unpack(be + "2e", geom_buf[p1 + 4 : p1 + 8])
            bad = (math.isnan(u_h) or math.isinf(u_h) or math.isnan(v_h) or math.isinf(v_h))
            uvs.append((0.0, 0.0) if bad else (u_h, 1.0 - v_h))
            
            if s0_stride == 12 and s1_stride >= 20:
                u2, v2 = struct.unpack(be + "2f", geom_buf[p1 + 12 : p1 + 20])
                bad2 = (math.isnan(u2) or math.isinf(u2) or math.isnan(v2) or math.isinf(v2))
                uvs2.append((0.0, 0.0) if bad2 else (u2, 1.0 - v2))

    num_idx = ib_sz // 2
    raw_idx = struct.unpack(be + f"{num_idx}H", geom_buf[ib_off : ib_off + num_idx * 2])

    faces = list()
    if is_deco_24:
        # Mesh-urile de tip Deco / Iarba (fmt_flags == 0x400B) folosesc Triangle List (3 indici per triunghi)
        for t in range(0, num_idx - 2, 3):
            a, b, c = raw_idx[t], raw_idx[t + 1], raw_idx[t + 2]
            if a != b and b != c and a != c and a in range(num_verts) and b in range(num_verts) and c in range(num_verts):
                faces.append((a, b, c))
    else:
        # Restul mesh-urilor din joc folosesc Triangle Strip cu separator 0xFFFF
        strip = list()
        for idx_val in raw_idx:
            if idx_val == 0xFFFF:
                for t in range(len(strip) - 2):
                    a, b, c = (strip[t], strip[t + 1], strip[t + 2]) if (t % 2 == 0) else (strip[t], strip[t + 2], strip[t + 1])
                    if a != b and b != c and a != c and a in range(num_verts) and b in range(num_verts) and c in range(num_verts):
                        faces.append((a, b, c))
                strip = list()
            else:
                strip.append(idx_val)

        if len(strip) >= 3:
            for t in range(len(strip) - 2):
                a, b, c = (strip[t], strip[t + 1], strip[t + 2]) if (t % 2 == 0) else (strip[t], strip[t + 2], strip[t + 1])
                if a != b and b != c and a != c and a in range(num_verts) and b in range(num_verts) and c in range(num_verts):
                    faces.append((a, b, c))



    return {
        "vertices": verts,
        "faces": faces,
        "normals": normals if len(normals) == num_verts else None,
        "uvs": uvs if len(uvs) == num_verts else None,
        "uvs2": uvs2 if len(uvs2) == num_verts else None,
        "weights": weights if any(weights) else None,
        "bone_ids": bone_ids if any(bone_ids) else None,
        "num_verts": num_verts,
        "num_indices": num_idx,
    }


def create_blender_mesh(name, geom_data, collection):
    mesh = bpy.data.meshes.new(name + "_Mesh")
    verts = geom_data.get("vertices")
    faces = geom_data.get("faces")
    mesh.from_pydata(verts, (), faces)

    if faces:
        mesh.polygons.foreach_set("use_smooth", list(True for _ in faces))

    uvs = geom_data.get("uvs")
    if uvs and len(uvs) == len(verts) and faces:
        uv_layer = mesh.uv_layers.new(name="UVMap")
        loop_v = list(0 for _ in mesh.loops)
        mesh.loops.foreach_get("vertex_index", loop_v)
        flat_uv = list(float(c) for vi in loop_v for c in uvs[vi])
        uv_layer.data.foreach_set("uv", flat_uv)

    uvs2 = geom_data.get("uvs2")
    if uvs2 and len(uvs2) == len(verts) and faces:
        uv_lm = mesh.uv_layers.new(name="UVMap_LM")
        loop_v = list(0 for _ in mesh.loops)
        mesh.loops.foreach_get("vertex_index", loop_v)
        flat_uv2 = list(float(c) for vi in loop_v for c in uvs2[vi])
        uv_lm.data.foreach_set("uv", flat_uv2)

    mesh.update()

    normals = geom_data.get("normals")
    if normals and len(normals) == len(verts) and faces:
        if hasattr(mesh, "use_auto_smooth"):
            mesh.use_auto_smooth = True
        mesh.normals_split_custom_set_from_vertices(normals)

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj

