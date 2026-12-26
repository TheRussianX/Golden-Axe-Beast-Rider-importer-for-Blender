import os
import struct
import sys
import zlib
import bpy

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import import_pkg
import pkg_materials

PKG_PATH = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"

# ==============================================================================
# OPTIUNI PRINCIPALE (Blender / Export Unity Streaming)
# ==============================================================================
ASSEMBLE_TERRAIN = False    # True = 1 mesh continuu | False = chunks individuale (64x64)
ASSEMBLE_TEXTURES = False   # True = Diffuse/AO globale | False = tile-uri per stream
ASSEMBLE_SPLAT = False      # True = Masti globale (2048x2048) | False = Masti per stream (256x256)

LE = chr(60)
BE = chr(62)

def extract_terrain_uv_scales(pkg, world_size, num_layers):
    meta_buf = getattr(pkg, "meta_data", b"")
    if not meta_buf:
        return tuple(1.0 / 6.0 for _ in range(num_layers))

    for m_ent in pkg.meta_entries:
        if m_ent.get("tag") == 0x000F0010:
            off = m_ent.get("abs_offset", 0)
            sz = m_ent.get("size", 0)
            if sz >= 0x44 + num_layers * 68 and off + sz <= len(meta_buf):
                scales = list()
                for idx in range(num_layers):
                    base = off + 0x44 + idx * 68
                    fls = struct.unpack(BE + "16f", meta_buf[base : base + 64])
                    uv_sc = abs(fls[2]) if abs(fls[2]) > 1e-6 else abs(fls[10])
                    scales.append(uv_sc if uv_sc > 1e-6 else 1.0 / 6.0)
                return tuple(scales)

    return tuple(1.0 / 6.0 for _ in range(num_layers))


def _calc_grid_normal(h_grid, verts_n, gx, gz):
    xm = gx - 1 if gx > 0 else 0
    xp = gx + 1 if gx < verts_n - 1 else verts_n - 1
    zm = gz - 1 if gz > 0 else 0
    zp = gz + 1 if gz < verts_n - 1 else verts_n - 1

    dx = float(xp - xm) if xp != xm else 1.0
    dz = float(zp - zm) if zp != zm else 1.0
    dh_dx = (h_grid.get(gz * verts_n + xp, 0.0) - h_grid.get(gz * verts_n + xm, 0.0)) / dx
    dh_dz = (h_grid.get(zp * verts_n + gx, 0.0) - h_grid.get(zm * verts_n + gx, 0.0)) / dz

    nx, ny, nz = -dh_dx, dh_dz, 1.0
    l = (nx * nx + ny * ny + nz * nz) ** 0.5
    return (nx / l, ny / l, nz / l) if l > 1e-6 else (0.0, 0.0, 1.0)




def at(seq, idx):
    return next(val for i, val in enumerate(seq) if i == idx)

def swap16(b):
    sz = len(b) & ~1
    out = bytearray(sz)
    out[0::2], out[1::2] = b[1:sz:2], b[0:sz:2]
    return bytes(out)

def collect_zlib_streams(buf, start_off, end_off):
    pos, out_list = start_off, list()
    while pos < end_off - 16:
        if buf[pos] == 0x78 and buf[pos + 1] in (0x01, 0x5E, 0x9C, 0xDA):
            try:
                d = zlib.decompressobj()
                s_end = min(end_off, pos + 2097152)
                out = d.decompress(buf[pos:s_end])
                used = s_end - pos - len(d.unused_data)
                out_list.append(out)
                pos = max(pos + 0x800, (pos + used + 0x7FF) & ~0x7FF)
                continue
            except Exception:
                pass
        pos += 0x800
    return out_list

def stitch_grid_rect(tiles_list, grid_n, tile_w, tile_h, block_bytes):
    bw, bh = tile_w // 4, tile_h // 4
    r_bytes = bw * block_bytes
    full_r = grid_n * r_bytes
    out = bytearray(grid_n * bh * full_r)
    for tz in range(grid_n):
        for tx in range(grid_n):
            td = tiles_list[tz * grid_n + tx]
            for br in range(bh):
                s = br * r_bytes
                d = (tz * bh + br) * full_r + tx * r_bytes
                out[d : d + r_bytes] = td[s : s + r_bytes]
    return bytes(out)

def write_dds(path, w, h, fourcc, raw_dxt):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hdr = pkg_materials.build_dds_header(w, h, fourcc, len(raw_dxt))
    with open(path, "wb") as f:
        f.write(hdr + raw_dxt)

def save_tga_gray(path, w, h, gray_bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hdr = struct.pack(LE + "BBBHHBHHHHBB", 0, 0, 3, 0, 0, 0, 0, 0, w, h, 8, 0x20)
    with open(path, "wb") as f:
        f.write(hdr + gray_bytes)

def export_detail_normal_maps(pkg, tex_dir):
    norm_dir = os.path.join(tex_dir, "detail_normals")
    os.makedirs(norm_dir, exist_ok=True)

    meta_buf = getattr(pkg, "_meta_buf", None) or getattr(pkg, "meta_data", b"")
    layer_specs = list()
    seen_names = set()
    prev_end = 0

    for m_ent in pkg.meta_entries:
        off = m_ent.get("abs_offset")
        if off is None:
            off = m_ent.get("offset", 0)
        sz = m_ent.get("size", 0)
        tg = m_ent.get("tag", 0)
        gap = meta_buf[prev_end:off] if off > prev_end else b""
        prev_end = off + sz
        if tg == 0x00090010 and sz >= 40 and len(gap) >= 4:
            u_hdr = struct.unpack(BE + "10I", meta_buf[off : off + 40])
            w, h, data_sz = u_hdr[3], u_hdr[4], u_hdr[8]
            if u_hdr[2] == 0x16 and w == h and w in (256, 512, 1024):
                gu = struct.unpack(BE + f"{len(gap)//4}I", gap[: (len(gap)//4)*4])
                sym = next((pkg.sym_map.get(x) for x in reversed(gu) if x in pkg.sym_map and "terrainlayer" in pkg.sym_map.get(x, "").lower()), None)
                if sym:
                    clean_nm = sym.replace("_SurfaceResident", "")
                    if clean_nm not in seen_names:
                        seen_names.add(clean_nm)
                        layer_specs.append((clean_nm, w, h, data_sz))

    target_sizes = set(spec[3] for spec in layer_specs)
    all_blobs = list(t for t in pkg.tex_data_entries if t.get("tag") == 0x000A1000 and t.get("size") in target_sizes)
    res_blobs = all_blobs[: len(layer_specs)] if layer_specs else all_blobs

    out_paths = list()
    for idx, blob in enumerate(res_blobs):
        if idx < len(layer_specs):
            nm, w, h, _ = layer_specs[idx]
        else:
            nm, w, h = f"TerrainLayer_{idx}", 512, 512
        raw = blob.get("buf")[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
        untiled_rgba = pkg_materials.untile_xbox360_dxt(raw[: w * h * 2], w, h, texel_pitch=2)
        p_norm = os.path.join(norm_dir, nm + ".dds")
        write_dds(p_norm, w, h, "RGBA", untiled_rgba)
        out_paths.append(p_norm)
    return out_paths


    
def decode_stream_bgr_masks(s_bytes, num_layers):
    s_masks = tuple(bytearray(256 * 256) for _ in range(num_layers))
    unpack_blk = struct.Struct(BE + "4H").unpack_from
    unpack_qt = struct.Struct(BE + "128H").unpack_from
    mv = memoryview(s_bytes)

    for by in range(64):
        dxt_off = 0x90000 + by * 768
        q_row0 = unpack_qt(mv, 0x9D000 + (by * 2) * 512)
        q_row1 = unpack_qt(mv, 0x9D000 + (by * 2 + 1) * 512)
        for bx in range(64):
            c0, c1, w2, w3 = unpack_blk(mv, dxt_off + bx * 8)
            bits = (w3 << 16) | w2
            r0, g0, b0 = ((c0 >> 11) & 0x1F) * 255 // 31, ((c0 >> 5) & 0x3F) * 255 // 63, (c0 & 0x1F) * 255 // 31
            r1, g1, b1 = ((c1 >> 11) & 0x1F) * 255 // 31, ((c1 >> 5) & 0x3F) * 255 // 63, (c1 & 0x1F) * 255 // 31
            if c0 > c1:
                pal = ((r0, g0, b0), (r1, g1, b1), ((2*r0+r1)//3, (2*g0+g1)//3, (2*b0+b1)//3), ((r0+2*r1)//3, (g0+2*g1)//3, (b0+2*b1)//3))
            else:
                pal = ((r0, g0, b0), (r1, g1, b1), ((r0+r1)//2, (g0+g1)//2, (b0+b1)//2), (0, 0, 0))
            q_s0 = tuple(q_row0[bx * 2 : bx * 2 + 2])
            q_s1 = tuple(q_row1[bx * 2 : bx * 2 + 2])
            for py, qr in enumerate((q_s0, q_s0, q_s1, q_s1)):
                row_idx = (by * 4 + py) * 256 + bx * 4
                b_shift = py * 8
                for px in range(4):
                    code = qr[0] if px < 2 else qr[1]
                    w = pal[(bits >> (b_shift + px * 2)) & 0x3]
                    gp = row_idx + px
                    for ch, lid in enumerate(((code >> 10) & 0x1F, (code >> 5) & 0x1F, code & 0x1F)):
                        val = w[ch]
                        if lid < num_layers and val:
                            mb = s_masks[lid]
                            nv = mb[gp] + val
                            mb[gp] = 255 if nv > 255 else nv
    return s_masks

def export_bgr_layer_masks(s1_list, tex_dir, num_layers, assemble_splat=True):
    grid_n = int(len(s1_list) ** 0.5)
    if assemble_splat:
        full_w = grid_n * 256
        g_masks = tuple(bytearray(full_w * full_w) for _ in range(num_layers))
        for sz in range(grid_n):
            for sx in range(grid_n):
                s_masks = decode_stream_bgr_masks(s1_list[sz * grid_n + sx], num_layers)
                for lid in range(num_layers):
                    src_m, dst_m = s_masks[lid], g_masks[lid]
                    for y in range(256):
                        s_off = y * 256
                        d_off = (sz * 256 + y) * full_w + sx * 256
                        dst_m[d_off : d_off + 256] = src_m[s_off : s_off + 256]
        out_paths = list()
        for lid in range(num_layers):
            p_out = os.path.join(tex_dir, f"Terrain_Mask_Layer{lid}_{full_w}x{full_w}.tga")
            save_tga_gray(p_out, full_w, full_w, g_masks[lid])
            out_paths.append(p_out)
        return tuple(out_paths)
    else:
        tiles_dir = os.path.join(tex_dir, "tiles_streaming")
        per_stream = dict()
        for sz in range(grid_n):
            for sx in range(grid_n):
                s_masks = decode_stream_bgr_masks(s1_list[sz * grid_n + sx], num_layers)
                s_paths = list()
                for lid in range(num_layers):
                    p_out = os.path.join(tiles_dir, f"SplatMask_S{sz}_{sx}_Layer{lid}_256x256.tga")
                    save_tga_gray(p_out, 256, 256, s_masks[lid])
                    s_paths.append(p_out)
                per_stream[(sz, sx)] = tuple(s_paths)
        return per_stream

def build_terrain_blender_material(mat_name, diff_path, ao_path, mask_paths, normal_paths, tile_scales=(136.53, 170.67, 56.89, 170.67, 170.67), mask_uv_scale=(1.0, 1.0), mask_uv_off=(0.0, 0.0)):
    mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-1650, 200)

    map_mask = nt.nodes.new("ShaderNodeMapping")
    map_mask.inputs.get("Location").default_value = (mask_uv_off[0], mask_uv_off[1], 0.0)
    map_mask.inputs.get("Scale").default_value = (mask_uv_scale[0], mask_uv_scale[1], 1.0)
    map_mask.location = (-1380, -350)
    nt.links.new(tex_coord.outputs.get("UV"), map_mask.inputs.get("Vector"))

    img_diff = bpy.data.images.load(diff_path, check_existing=True)
    img_diff.alpha_mode = "NONE"
    img_diff.colorspace_settings.name = "sRGB"
    n_diff = nt.nodes.new("ShaderNodeTexImage")
    n_diff.image = img_diff
    n_diff.extension = "EXTEND"
    n_diff.location = (-1050, 520)
    nt.links.new(tex_coord.outputs.get("UV"), n_diff.inputs.get("Vector"))

    img_ao = bpy.data.images.load(ao_path, check_existing=True)
    img_ao.alpha_mode = "NONE"
    img_ao.colorspace_settings.name = "Non-Color"
    n_ao = nt.nodes.new("ShaderNodeTexImage")
    n_ao.image = img_ao
    n_ao.extension = "EXTEND"
    n_ao.location = (-1050, 220)
    nt.links.new(tex_coord.outputs.get("UV"), n_ao.inputs.get("Vector"))

    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs.get("Factor").default_value = 0.85
    mix_ao.location = (-650, 380)
    nt.links.new(n_diff.outputs.get("Color"), at(mix_ao.inputs, 6))
    nt.links.new(n_ao.outputs.get("Color"), at(mix_ao.inputs, 7))


    cur_norm = None
    for idx in range(len(normal_paths)):
        mp = nt.nodes.new("ShaderNodeMapping")
        sc = tile_scales[idx] if idx < len(tile_scales) else (1.0 / 6.0)
        mp.inputs.get("Scale").default_value = (sc, sc, 1.0)
        mp.location = (-1380, -680 - idx * 260)
        nt.links.new(tex_coord.outputs.get("Object"), mp.inputs.get("Vector"))

        img_n = bpy.data.images.load(normal_paths[idx], check_existing=True)
        img_n.colorspace_settings.name = "Non-Color"
        n_tex = nt.nodes.new("ShaderNodeTexImage")
        n_tex.image = img_n
        n_tex.location = (-820, -680 - idx * 260)
        nt.links.new(mp.outputs.get("Vector"), n_tex.inputs.get("Vector"))

        if idx == 0:
            cur_norm = n_tex.outputs.get("Color")
        elif mask_paths and idx < len(mask_paths):
            img_m = bpy.data.images.load(mask_paths[idx], check_existing=True)
            img_m.colorspace_settings.name = "Non-Color"
            n_mask = nt.nodes.new("ShaderNodeTexImage")
            n_mask.image = img_m
            n_mask.extension = "EXTEND"
            n_mask.location = (-1100, -680 - idx * 260)
            nt.links.new(map_mask.outputs.get("Vector"), n_mask.inputs.get("Vector"))

            mix_n = nt.nodes.new("ShaderNodeMix")
            mix_n.data_type = "RGBA"
            mix_n.location = (-420 + idx * 140, -680 - idx * 220)
            nt.links.new(n_mask.outputs.get("Color"), mix_n.inputs.get("Factor"))
            nt.links.new(cur_norm, at(mix_n.inputs, 6))
            nt.links.new(n_tex.outputs.get("Color"), at(mix_n.inputs, 7))
            cur_norm = at(mix_n.outputs, 2)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs.get("Roughness").default_value = 0.88
    bsdf.location = (480, 200)
    nt.links.new(at(mix_ao.outputs, 2), bsdf.inputs.get("Base Color"))

    if cur_norm is not None:
        norm_map = nt.nodes.new("ShaderNodeNormalMap")
        norm_map.inputs.get("Strength").default_value = 0.85
        norm_map.location = (200, -250)
        nt.links.new(cur_norm, norm_map.inputs.get("Color"))
        nt.links.new(norm_map.outputs.get("Normal"), bsdf.inputs.get("Normal"))

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (780, 200)
    nt.links.new(bsdf.outputs.get("BSDF"), out.inputs.get("Surface"))
    return mat
    
def export_terrain_textures(pkg, t1_buf, subs, tex_dir, assemble_tex, assemble_splat):
    sub1 = at(subs, 1)
    s1_list = collect_zlib_streams(t1_buf, sub1.get("abs_offset"), sub1.get("abs_offset") + sub1.get("size"))
    grid_n = int(len(s1_list) ** 0.5)

    norm_paths = export_detail_normal_maps(pkg, tex_dir)
    num_layers = len(norm_paths)
    if num_layers == 0:
        meta_buf = getattr(pkg, "meta_data", b"")
        for m_ent in pkg.meta_entries:
            if m_ent.get("tag") == 0x000F0010 and m_ent.get("size", 0) >= 0x38:
                off = m_ent.get("abs_offset", 0)
                num_layers = struct.unpack(BE + "I", meta_buf[off + 0x34 : off + 0x38])[0]
                break

    masks_data = export_bgr_layer_masks(s1_list[: grid_n * grid_n], tex_dir, num_layers, assemble_splat=assemble_splat)

    paths = dict()
    paths["normals"] = norm_paths
    paths["masks"] = masks_data
    paths["grid_n"] = grid_n

    hi_diff = list(swap16(s[0x00000 : 0x90000]) for s in s1_list[: grid_n * grid_n])
    hi_ao = list(swap16(s[0xAE000 : 0xCE000]) for s in s1_list[: grid_n * grid_n])

    if assemble_tex:
        p_diff = os.path.join(tex_dir, f"Terrain_High_Diffuse_{grid_n*768}x{grid_n*768}_DXT5.dds")
        p_ao = os.path.join(tex_dir, f"Terrain_High_AO_{grid_n*512}x{grid_n*512}_DXT1.dds")
        write_dds(p_diff, grid_n * 768, grid_n * 768, "DXT5", stitch_grid_rect(hi_diff, grid_n, 768, 768, 16))
        write_dds(p_ao, grid_n * 512, grid_n * 512, "DXT1", stitch_grid_rect(hi_ao, grid_n, 512, 512, 8))
        paths["global"] = (p_diff, p_ao)
    else:
        tiles_dir = os.path.join(tex_dir, "tiles_streaming")
        for sz in range(grid_n):
            for sx in range(grid_n):
                idx = sz * grid_n + sx
                pd = os.path.join(tiles_dir, f"High_Diffuse_S{sz}_{sx}_768x768.dds")
                pa = os.path.join(tiles_dir, f"High_AO_S{sz}_{sx}_512x512.dds")
                write_dds(pd, 768, 768, "DXT5", hi_diff[idx])
                write_dds(pa, 512, 512, "DXT1", hi_ao[idx])
                paths[(sz, sx)] = (pd, pa)
    return paths



def import_terrain_complete(pkg_path, assemble_terrain=True, assemble_textures=True, assemble_splat=True):
    pkg = import_pkg.PkgArchive(pkg_path)
    pkg.parse()
    t1_idx = next((e.get("index") for e in pkg.toc_entries if e.get("type") == 0x00040000), None)
    if t1_idx is None:
        return

    t1_buf = pkg._get_section_data(t1_idx)
    desc = pkg._find_descriptor(t1_idx)
    subs = pkg._parse_suballoc(desc.get("offset"), t1_buf) if desc else ()
    sub0 = at(subs, 0)
    base0 = sub0.get("abs_offset", 0x8000)

    tex_dir = os.path.join(os.path.dirname(pkg_path), "textures", "terrain_dump")
    tex_paths = export_terrain_textures(pkg, t1_buf, subs, tex_dir, assemble_textures, assemble_splat)
    norm_paths = tex_paths.get("normals", ())
    mask_paths = tex_paths.get("masks", ())
    grid_n = tex_paths.get("grid_n", 8)
    chunks_n = grid_n * 2
    verts_n = chunks_n * 64

    h_grid, w_grid = dict(), dict()
    unpack_h = struct.Struct(BE + "H").unpack_from
    for tz in range(chunks_n):
        for tx in range(chunks_n):
            b_off = base0 + (tz * chunks_n + tx) * 4096 * 16
            for lz in range(64):
                gz = tz * 64 + lz
                row_off = gz * verts_n + tx * 64
                for lx in range(64):
                    p = b_off + (lz * 64 + lx) * 16
                    idx = row_off + lx
                    h_grid[idx] = next(iter(unpack_h(t1_buf, p))) / 32.0
                    w0, w1, w2, w3 = t1_buf[p + 12 : p + 16]
                    w_grid[idx] = (w0 / 255.0, w1 / 255.0, w2 / 255.0, w3 / 255.0)

    col_name = "TERRAIN_EXPORT"
    old_col = bpy.data.collections.get(col_name)
    if old_col:
        for obj in list(old_col.all_objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old_col)
    col = bpy.data.collections.new(col_name)
    bpy.context.scene.collection.children.link(col)

    world_size = float(verts_n)
    global_scales = extract_terrain_uv_scales(pkg, world_size, len(norm_paths))

    global_mat = None
    if assemble_textures and assemble_splat:
        p_diff, p_ao = tex_paths.get("global")
        global_mat = build_terrain_blender_material("Terrain_Global_Layers", p_diff, p_ao, mask_paths, norm_paths, tile_scales=global_scales)

    if assemble_terrain:
        verts = list((float(x), float(-z), h_grid.get(z * verts_n + x)) for z in range(verts_n) for x in range(verts_n))
        faces = list((z * verts_n + x, (z + 1) * verts_n + x, (z + 1) * verts_n + x + 1, z * verts_n + x + 1) for z in range(verts_n - 1) for x in range(verts_n - 1))
        mesh = bpy.data.meshes.new("Terrain_Assembled_Mesh")
        mesh.from_pydata(verts, (), faces)
        mesh.polygons.foreach_set("use_smooth", list(True for _ in faces))

        uv_l = mesh.uv_layers.new(name="UVMap")
        lv = list(0 for _ in mesh.loops)
        mesh.loops.foreach_get("vertex_index", lv)

        if assemble_textures and assemble_splat:
            u_lut = dict((z * verts_n + x, x / float(verts_n - 1)) for z in range(verts_n) for x in range(verts_n))
            v_lut = dict((z * verts_n + x, 1.0 - z / float(verts_n - 1)) for z in range(verts_n) for x in range(verts_n))
            uv_l.data.foreach_set("uv", list(c for vi in lv for c in (u_lut.get(vi), v_lut.get(vi))))
            if global_mat:
                mesh.materials.append(global_mat)
        else:
            verts_per_stream = verts_n // grid_n
            inv_vps = 1.0 / float(verts_per_stream)

            for sz in range(grid_n):
                for sx in range(grid_n):
                    pd, pa = tex_paths.get((sz, sx))
                    if assemble_splat:
                        c_masks = mask_paths
                        inv_g = 1.0 / grid_n
                        m_scale, m_off = (inv_g, inv_g), (sx * inv_g, (grid_n - 1 - sz) * inv_g)
                    else:
                        c_masks = mask_paths.get((sz, sx))
                        m_scale, m_off = (1.0, 1.0), (0.0, 0.0)
                    s_mat = build_terrain_blender_material(f"Mat_Terrain_S{sz}_{sx}", pd, pa, c_masks, norm_paths, tile_scales=global_scales, mask_uv_scale=m_scale, mask_uv_off=m_off)
                    mesh.materials.append(s_mat)

            mat_ids = list(((z // verts_per_stream) * grid_n + (x // verts_per_stream)) for z in range(verts_n - 1) for x in range(verts_n - 1))
            mesh.polygons.foreach_set("material_index", mat_ids)

            loop_uvs = list()
            for z in range(verts_n - 1):
                sz_off = (z // verts_per_stream) * verts_per_stream
                for x in range(verts_n - 1):
                    sx_off = (x // verts_per_stream) * verts_per_stream
                    for vx, vz in ((x, z), (x, z + 1), (x + 1, z + 1), (x + 1, z)):
                        loop_uvs.append((vx - sx_off) * inv_vps)
                        loop_uvs.append(1.0 - (vz - sz_off) * inv_vps)
            uv_l.data.foreach_set("uv", loop_uvs)

        mesh.update()
        col.objects.link(bpy.data.objects.new("Terrain_Assembled", mesh))
    else:
        for tz in range(chunks_n):
            for tx in range(chunks_n):
                x0, z0 = tx * 64, tz * 64
                x1, z1 = min(verts_n - 1, x0 + 64), min(verts_n - 1, z0 + 64)
                nx, nz = (x1 - x0 + 1), (z1 - z0 + 1)
                c_verts = list((float(x0 + lx), float(-(z0 + lz)), h_grid.get((z0 + lz) * verts_n + (x0 + lx))) for lz in range(nz) for lx in range(nx))
                c_normals = list(_calc_grid_normal(h_grid, verts_n, x0 + lx, z0 + lz) for lz in range(nz) for lx in range(nx))
                c_faces = list((lz * nx + lx, (lz + 1) * nx + lx, (lz + 1) * nx + lx + 1, lz * nx + lx + 1) for lz in range(nz - 1) for lx in range(nx - 1))
                mesh = bpy.data.meshes.new(f"Terrain_C{tz:02d}_{tx:02d}_Mesh")
                mesh.from_pydata(c_verts, (), c_faces)
                mesh.polygons.foreach_set("use_smooth", list(True for _ in c_faces))
                uv_l = mesh.uv_layers.new(name="UVMap")
                lv = list(0 for _ in mesh.loops)
                mesh.loops.foreach_get("vertex_index", lv)
                if assemble_textures and assemble_splat:
                    cu_lut = dict((lz * nx + lx, (x0 + lx) / float(verts_n - 1)) for lz in range(nz) for lx in range(nx))
                    cv_lut = dict((lz * nx + lx, 1.0 - (z0 + lz) / float(verts_n - 1)) for lz in range(nz) for lx in range(nx))
                    uv_l.data.foreach_set("uv", list(c for vi in lv for c in (cu_lut.get(vi), cv_lut.get(vi))))
                    if global_mat:
                        mesh.materials.append(global_mat)
                else:
                    sx, sz = tx // 2, tz // 2
                    sub_u0 = (tx % 2) * 0.5
                    sub_v0 = 0.5 if (tz % 2) == 0 else 0.0
                    cu_lut = dict((lz * nx + lx, sub_u0 + (lx / 64.0) * 0.5) for lz in range(nz) for lx in range(nx))
                    cv_lut = dict((lz * nx + lx, sub_v0 + (1.0 - lz / 64.0) * 0.5) for lz in range(nz) for lx in range(nx))
                    uv_l.data.foreach_set("uv", list(c for vi in lv for c in (cu_lut.get(vi), cv_lut.get(vi))))
                    pd, pa = tex_paths.get((sz, sx))
                    if assemble_splat:
                        c_masks = mask_paths
                        inv_g = 1.0 / grid_n
                        m_scale, m_off = (inv_g, inv_g), (sx * inv_g, (grid_n - 1 - sz) * inv_g)
                    else:
                        c_masks = mask_paths.get((sz, sx))
                        m_scale, m_off = (1.0, 1.0), (0.0, 0.0)
                    c_mat = build_terrain_blender_material(f"Mat_Terrain_C{tz:02d}_{tx:02d}", pd, pa, c_masks, norm_paths, tile_scales=global_scales, mask_uv_scale=m_scale, mask_uv_off=m_off)
                    mesh.materials.append(c_mat)
                ca = mesh.color_attributes.new(name="TerrainWeights", type="BYTE_COLOR", domain="POINT")
                ca.data.foreach_set("color", list(c for lz in range(nz) for lx in range(nx) for c in w_grid.get((z0 + lz) * verts_n + (x0 + lx))))
                mesh.update()
                if hasattr(mesh, "use_auto_smooth"):
                    mesh.use_auto_smooth = True
                mesh.normals_split_custom_set_from_vertices(c_normals)
                col.objects.link(bpy.data.objects.new(f"Terrain_Chunk_Z{tz:02d}_X{tx:02d}", mesh))




import_terrain_complete(PKG_PATH, assemble_terrain=ASSEMBLE_TERRAIN, assemble_textures=ASSEMBLE_TEXTURES, assemble_splat=ASSEMBLE_SPLAT)
