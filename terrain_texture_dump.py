import os
import sys
import struct
import zlib

if "bpy" not in sys.modules:
    sys.modules["bpy"] = type("DummyBpy", (), {})()
    sys.modules["mathutils"] = type("DummyMathutils", (), {"Matrix": staticmethod(lambda *a, **kw: a[0]), "Vector": staticmethod(lambda *a, **kw: a[0]), "Quaternion": staticmethod(lambda *a, **kw: a[0])})()

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import import_pkg
import pkg_materials

PKG_PATH = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"
OUT_DIR = os.path.join(os.path.dirname(PKG_PATH), "textures", "terrain")
LE = chr(60)
BE = chr(62)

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
            td = at(tiles_list, tz * grid_n + tx)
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
    print(f"Salvat: {os.path.basename(path)} ({w}x{h} {fourcc})")

def save_tga_gray(path, w, h, gray_bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hdr = struct.pack(LE + "BBBHHBHHHHBB", 0, 0, 3, 0, 0, 0, 0, 0, w, h, 8, 0x20)
    with open(path, "wb") as f:
        f.write(hdr + gray_bytes)

def export_detail_normal_maps(pkg, out_dir):
    norm_dir = os.path.join(out_dir, "detail_normals")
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
def export_bgr_layer_masks(s1_list, out_dir, layer_names):
    grid_n = int(len(s1_list) ** 0.5)
    num_layers = len(layer_names)
    full_w = grid_n * 256
    masks = tuple(bytearray(full_w * full_w) for _ in range(num_layers))
    unpack_blk = struct.Struct(BE + "4H").unpack_from
    unpack_qt = struct.Struct(BE + "128H").unpack_from

    for sz in range(grid_n):
        for sx in range(grid_n):
            mv = memoryview(at(s1_list, sz * grid_n + sx))
            for by in range(64):
                dxt_off = 0x90000 + by * 768
                gy0 = sz * 256 + by * 4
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
                    gx0 = sx * 256 + bx * 4
                    q_slice0 = tuple(q_row0[bx * 2 : bx * 2 + 2])
                    q_slice1 = tuple(q_row1[bx * 2 : bx * 2 + 2])
                    for py, qr in enumerate((q_slice0, q_slice0, q_slice1, q_slice1)):
                        row_idx = (gy0 + py) * full_w + gx0
                        b_shift = py * 8
                        for px in range(4):
                            code = qr[0] if px < 2 else qr[1]
                            w = pal[(bits >> (b_shift + px * 2)) & 0x3]
                            gp = row_idx + px
                            for ch, lid in enumerate(((code >> 10) & 0x1F, (code >> 5) & 0x1F, code & 0x1F)):
                                val = w[ch]
                                if lid < num_layers and val:
                                    mb = masks[lid]
                                    nv = mb[gp] + val
                                    mb[gp] = 255 if nv > 255 else nv

    out_paths = list()
    for idx, nm in enumerate(layer_names):
        p_out = os.path.join(out_dir, f"Terrain_Mask_Layer{idx}_{nm}_{full_w}x{full_w}.tga")
        save_tga_gray(p_out, full_w, full_w, masks[idx])
        out_paths.append(p_out)
        print("Salvat Masca Layer:", os.path.basename(p_out), flush=True)
    return out_paths

def dump_all_terrain_textures(pkg_path, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    pkg = import_pkg.PkgArchive(pkg_path)
    pkg.parse()
    t1_idx = next((e.get("index") for e in pkg.toc_entries if e.get("type") == 0x00040000), 1)
    t1_buf = pkg._get_section_data(t1_idx)
    desc = pkg._find_descriptor(t1_idx)
    subs = pkg._parse_suballoc(desc.get("offset"), t1_buf) if desc else ()

    sub1 = at(subs, 1)
    s1_list = collect_zlib_streams(t1_buf, sub1.get("abs_offset"), sub1.get("abs_offset") + sub1.get("size"))
    grid1 = int(len(s1_list) ** 0.5)
    cnt1 = grid1 * grid1

    norm_paths = export_detail_normal_maps(pkg, out_dir)
    layer_names = tuple(os.path.splitext(os.path.basename(p))[0] for p in norm_paths)
    if not layer_names:
        meta_buf = getattr(pkg, "meta_data", b"")
        for m_ent in pkg.meta_entries:
            if m_ent.get("tag") == 0x000F0010 and m_ent.get("size", 0) >= 0x38:
                off = m_ent.get("abs_offset", 0)
                nl = struct.unpack(BE + "I", meta_buf[off + 0x34 : off + 0x38])[0]
                layer_names = tuple(f"Layer{i}" for i in range(nl))
                break

    mask_paths = export_bgr_layer_masks(s1_list[:cnt1], out_dir, layer_names) if (cnt1 > 0 and layer_names) else ()

    if cnt1 > 0:
        hi_diff = list(swap16(s[0x00000 : 0x90000]) for s in s1_list[:cnt1])
        hi_ao = list(swap16(s[0xAE000 : 0xCE000]) for s in s1_list[:cnt1])
        w_diff, w_ao = grid1 * 768, grid1 * 512
        write_dds(os.path.join(out_dir, f"Terrain_High_Diffuse_{w_diff}x{w_diff}_DXT5.dds"), w_diff, w_diff, "DXT5", stitch_grid_rect(hi_diff, grid1, 768, 768, 16))
        write_dds(os.path.join(out_dir, f"Terrain_High_AO_{w_ao}x{w_ao}_DXT1.dds"), w_ao, w_ao, "DXT1", stitch_grid_rect(hi_ao, grid1, 512, 512, 8))

    if len(subs) > 2:
        sub2 = at(subs, 2)
        s2_list = collect_zlib_streams(t1_buf, sub2.get("abs_offset"), sub2.get("abs_offset") + sub2.get("size"))
        grid2 = int(len(s2_list) ** 0.5)
        cnt2 = grid2 * grid2
        if cnt2 > 0:
            lo_diff = list(swap16(s[0x00000 : 0x10000]) for s in s2_list[:cnt2])
            lo_ao = list(swap16(s[0x6A000 : 0x72000]) for s in s2_list[:cnt2])
            w_lo = grid2 * 256
            write_dds(os.path.join(out_dir, f"Terrain_Low_Diffuse_{w_lo}x{w_lo}_DXT5.dds"), w_lo, w_lo, "DXT5", stitch_grid_rect(lo_diff, grid2, 256, 256, 16))
            write_dds(os.path.join(out_dir, f"Terrain_Low_AO_{w_lo}x{w_lo}_DXT1.dds"), w_lo, w_lo, "DXT1", stitch_grid_rect(lo_ao, grid2, 256, 256, 8))

    return norm_paths, mask_paths

if __name__ == "__main__":
    dump_all_terrain_textures(PKG_PATH, OUT_DIR)
