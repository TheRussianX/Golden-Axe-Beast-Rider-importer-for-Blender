import bpy
import struct
import os
import re
import zlib

def _xg_address_2d_tiled_x(offset, width, texel_pitch):
    aligned_width = (width + 31) & ~31
    log_bpp = (texel_pitch >> 2) + ((texel_pitch >> 1) >> (texel_pitch >> 2))
    offset_b = offset << log_bpp
    offset_t = ((offset_b & ~4095) >> 3) + ((offset_b & 1792) >> 2) + (offset_b & 63)
    offset_m = offset_t >> (7 + log_bpp)
    macro_x = ((offset_m % (aligned_width >> 5)) << 2)
    tile = (((offset_t >> (5 + log_bpp)) & 2) + (offset_b >> 6)) & 3
    macro = (macro_x + tile) << 3
    micro = ((((offset_t >> 1) & ~15) + (offset_t & 15)) & ((texel_pitch << 3) - 1)) >> log_bpp
    return macro + micro

def _xg_address_2d_tiled_y(offset, width, texel_pitch):
    aligned_width = (width + 31) & ~31
    log_bpp = (texel_pitch >> 2) + ((texel_pitch >> 1) >> (texel_pitch >> 2))
    offset_b = offset << log_bpp
    offset_t = ((offset_b & ~4095) >> 3) + ((offset_b & 1792) >> 2) + (offset_b & 63)
    offset_m = offset_t >> (7 + log_bpp)
    macro_y = ((offset_m // (aligned_width >> 5)) << 2)
    tile = ((offset_t >> (6 + log_bpp)) & 1) + (((offset_b & 2048) >> 10))
    macro = (macro_y + tile) << 3
    micro = ((((offset_t & (((texel_pitch << 6) - 1) & ~31)) + ((offset_t & 15) << 1)) >> (3 + log_bpp)) & ~1)
    return macro + micro + ((offset_t & 16) >> 4)

def untile_xbox360_dxt(raw_data, width, height, texel_pitch=16):
    size = len(raw_data) & ~1
    swapped = bytearray(size)
    if texel_pitch == 4:
        for i in range(0, len(raw_data) - 3, 4):
            swapped[i : i + 4] = bytes((raw_data[i + 3], raw_data[i + 2], raw_data[i + 1], raw_data[i]))
        blocks_w, blocks_h = width, height
    elif texel_pitch == 2:
        swapped[0::2], swapped[1::2] = raw_data[1:size:2], raw_data[0:size:2]
        blocks_w, blocks_h = width, height
    else:
        swapped[0::2], swapped[1::2] = raw_data[1:size:2], raw_data[0:size:2]
        blocks_w = max(1, (width + 3) // 4)
        blocks_h = max(1, (height + 3) // 4)

    tiled_w = max(32, (blocks_w + 31) & ~31)
    tiled_h = max(32, (blocks_h + 31) & ~31)
    untiled = bytearray(blocks_w * blocks_h * texel_pitch)

    for i in range(tiled_w * tiled_h):
        src_off = i * texel_pitch
        if src_off + texel_pitch > len(swapped):
            break
        bx = _xg_address_2d_tiled_x(i, tiled_w, texel_pitch)
        by = _xg_address_2d_tiled_y(i, tiled_w, texel_pitch)
        if bx in range(blocks_w) and by in range(blocks_h):
            dst_off = (by * blocks_w + bx) * texel_pitch
            untiled[dst_off : dst_off + texel_pitch] = swapped[src_off : src_off + texel_pitch]

    if texel_pitch == 2:
        rgba = bytearray(width * height * 4)
        for p in range(width * height):
            rgba[p * 4 : p * 4 + 4] = bytes((untiled[p * 2], untiled[p * 2 + 1], 255, 255))
        return bytes(rgba)
    return bytes(untiled)

def build_dds_header(width, height, fourcc_str, linear_size):
    le = chr(60)
    if fourcc_str == "RGBA":
        return struct.pack(
            le + "4s7I11I2I4s10I", b"DDS ", 124, 0x100F, height, width, width * 4, 0, 1,
            *([0] * 11), 32, 0x41, b"\x00\x00\x00\x00", 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000, 0x1000, 0, 0, 0, 0,
        )
    return struct.pack(
        le + "4s7I11I2I4s10I", b"DDS ", 124, 0x81007, height, width, linear_size, 0, 1,
        *([0] * 11), 32, 0x4, fourcc_str.encode("ascii"), 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0,
    )

def _fourcc_from_pix_fmt(pix_fmt, is_normal=False):
    if pix_fmt == 0x06: return "ATI2", 16
    if pix_fmt in (0x0E, 0x12): return "RGBA", 4
    if pix_fmt == 0x16: return "RGBA", 2
    if pix_fmt in (0x00, 0x02, 0x04, 0x07, 0x52): return "DXT1", 8
    return ("ATI2" if is_normal else "DXT5"), 16

def _tex_kind(tname):
    low = tname.lower()
    if "_normal" in low or "_nrm" in low or "terrainlayer" in low: return "normal"
    if "_ao" in low: return "ao"
    if "_sm" in low or "_spec" in low: return "specular"
    if "_skin" in low or "mask" in low: return "mask"
    return "diffuse"

def _save_tex_dds(out_dir, tname, raw_blob, w, h, pix_fmt, extracted):
    is_norm = ("_normal" in tname.lower() or "_nrm" in tname.lower() or "terrainlayer" in tname.lower())
    fourcc, pitch = _fourcc_from_pix_fmt(pix_fmt, is_norm)
    untiled = untile_xbox360_dxt(raw_blob, w, h, pitch)
    dds_hdr = build_dds_header(w, h, fourcc, len(untiled))
    out_dds = os.path.join(out_dir, f"{tname}.dds")
    for img in list(bpy.data.images):
        if img.filepath and os.path.normpath(bpy.path.abspath(img.filepath)) == os.path.normpath(out_dds):
            bpy.data.images.remove(img)
    with open(out_dds, "wb") as f:
        f.write(dds_hdr + untiled)
    extracted[tname] = {"path": out_dds, "kind": _tex_kind(tname)}
    
def _parse_meta_dependencies(meta_buf, meta_entries, sym_map, be):
    deps_by_meta_idx = {}
    prev_end = 0
    for i, m in enumerate(meta_entries):
        off, sz = m.get("abs_offset"), m.get("size")
        if off > prev_end and (off - prev_end) >= 8 and off <= len(meta_buf):
            gap = meta_buf[prev_end:off]
            cnt = len(gap) // 4
            u = struct.unpack(be + f"{cnt}I", gap[: cnt * 4])
            dep_cnt = u[0]
            if dep_cnt in range(1, cnt):
                deps_by_meta_idx[i] = list(u[1 : 1 + dep_cnt])
        if i not in deps_by_meta_idx and off >= 8 and off <= len(meta_buf):
            win = meta_buf[max(0, off - 64) : off]
            cnt = len(win) // 4
            u = struct.unpack(be + f"{cnt}I", win[: cnt * 4])
            found = [x for x in u if x in sym_map and x >= 3]
            if found:
                deps_by_meta_idx[i] = found
        prev_end = off + sz
    return deps_by_meta_idx

def _load_existing_textures(out_dir):
    found = dict()
    search_dirs = list((out_dir,))
    parent_dir = os.path.dirname(out_dir)
    ext_root = os.path.join(parent_dir, "extracted_textures")
    if os.path.isdir(ext_root):
        for root, _, files in os.walk(ext_root):
            search_dirs.append(root)
    for d in search_dirs:
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.lower().endswith(".dds"):
                    fp = os.path.join(d, fn)
                    if os.path.getsize(fp) > 128:
                        tname = os.path.splitext(fn)[0]
                        if tname not in found:
                            found[tname] = {"path": fp, "kind": _tex_kind(tname)}
    return found




def extract_all_textures(data, sym_map, meta_entries, tex_data_entries, out_dir, be):
    os.makedirs(out_dir, exist_ok=True)
    
    extracted = _load_existing_textures(out_dir)
    if extracted:
        print(f"[TEX] Refolosite {len(extracted)} texturi existente din {out_dir}")

    
    res_blobs = [t for t in tex_data_entries if t.get("tag") == 0x000A1000]
    base_blobs = [t for t in tex_data_entries if t.get("tag") == 0x000B1000]
    strm_blobs = [t for t in tex_data_entries if t.get("tag") == 0x000C1000]

    hdrs_by_meta, strm_groups, res_only, base_only = {}, [], [], []
    for i, m in enumerate(meta_entries):
        tg, off, sz = m.get("tag"), m.get("abs_offset"), m.get("size")
        if tg == 0x00090010 and sz >= 40 and off + 40 <= len(data):
            win = data[max(0, off - 64) : off]
            gu = struct.unpack(be + f"{len(win)//4}I", win[: (len(win)//4) * 4])
            sname = next((sym_map[x] for x in reversed(gu) if x in sym_map and "_Surface" in sym_map[x]), "")
            u = struct.unpack(be + "10I", data[off : off + 40])
            uhd = struct.unpack(be + "7I", data[off + 40 : off + 68]) if (sz >= 68 and off + 68 <= len(data)) else (0, 0, 0, 0, 0, 0, 0)
            rec = {"name": sname, "fmt": u[2], "w0": u[3], "h0": u[4], "b0": u[8], "w1": uhd[0], "h1": uhd[1], "b1": uhd[5]}
            hdrs_by_meta[i] = rec
            if sz == 40 and sname.endswith("_SurfaceResident") and not sname.startswith("LM_"):
                res_only.append(rec)
            elif any(sym_map.get(x, "").endswith("_SurfaceBase") for x in gu):
                base_only.append(rec)
        elif tg == 0x00420004 and off + sz <= len(data):
            vals = struct.unpack(be + f"{sz//4}I", data[off : off + sz])
            sl_cnt = vals[3]
            slices = [hdrs_by_meta[i - sl_cnt + s] for s in range(sl_cnt) if (i - sl_cnt + s) in hdrs_by_meta]
            strm_groups.append(slices)


    b_cur = 0
    for h in res_only:
        hit = next((k for k in range(b_cur, min(len(res_blobs), b_cur + 4)) if res_blobs[k].get("size") == h["b0"]), None)
        if hit is None and h["name"].startswith("Act1_Level1_SkyTex") and res_blobs:
            hit = len(res_blobs) - 1
        if hit is not None:
            blob = res_blobs[hit]
            b_cur = hit + 1
            tname = h["name"].replace("_SurfaceResident", "")
            if tname and not tname.lower().startswith("default_") and tname not in extracted:
                t_buf = blob.get("buf", data)
                raw = t_buf[blob["abs_offset"] : blob["abs_offset"] + blob["size"]]

                _save_tex_dds(out_dir, tname, raw, h["w0"], h["h0"], h["fmt"], extracted)

    for idx, (slices, blob) in enumerate(zip(strm_groups, strm_blobs)):
        if len(slices) != 1:
            continue
        h = slices[0]
        tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h["name"])
        if not tname or tname.startswith("LM_") or tname in extracted:
            continue
        t_buf = blob.get("buf", data)
        raw = t_buf[blob["abs_offset"] : blob["abs_offset"] + blob["size"]]
        if len(raw) >= 2 and raw[0] == 0x78:
            raw = zlib.decompress(raw)
        if len(raw) >= h["b1"] and h["w1"] in range(1, 4097):
            _save_tex_dds(out_dir, tname, raw[: h["b1"]], h["w1"], h["h1"], h["fmt"], extracted)

    for h, blob in zip(base_only, base_blobs):
        tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h["name"])
        if not tname or tname in extracted:
            continue
        t_buf = blob.get("buf", data)
        raw = t_buf[blob["abs_offset"] : blob["abs_offset"] + blob["size"]]
        if len(raw) >= 2 and raw[0] == 0x78:
            raw = zlib.decompress(raw)
        if len(raw) >= h["b0"] and h["w0"] in range(1, 4097):
            _save_tex_dds(out_dir, tname, raw[: h["b0"]], h["w0"], h["h0"], h["fmt"], extracted)

    print(f"[TEX] Total texturi HD/Base/Resident extrase: {len(extracted)}")
    return extracted

def resolve_mesh_materials(data, sym_map, meta_entries, geom_entries, extracted_tex, be, skels_list=None, palettes=None):
    deps_map = _parse_meta_dependencies(data, meta_entries, sym_map, be)
    mat_tmap_by_idx = dict()
    mat_sid_to_tex = dict()

    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00040010:
            dep_sids = deps_map.get(i, ())
            mat_sid = next((s for s in dep_sids if "[" in sym_map.get(s, "") and sym_map.get(s, "").endswith("]")), None)
            tmap = dict()
            for sid in dep_sids:
                sname = sym_map.get(sid, "")
                if sname and sid != mat_sid and "[" not in sname:
                    clean_ts = re.sub(r"(_SurfaceResident|_SurfaceBase|_SurfaceStreamed)$", "", sname)
                    if clean_ts in extracted_tex:
                        tinfo = extracted_tex.get(clean_ts)
                        if tinfo.get("kind") != "mask":
                            tmap[tinfo.get("kind")] = tinfo.get("path")
            mat_tmap_by_idx[i] = tmap
            if mat_sid is not None and tmap:
                mat_sid_to_tex[mat_sid] = tmap

    recent_mats = list()
    for i, m in enumerate(meta_entries):
        tg = m.get("tag")
        if tg == 0x00040010:
            recent_mats.append(i)
        elif tg == 0x00080010:
            shd_sids = list(s for s in deps_map.get(i, ()) if "[" in sym_map.get(s, "") and sym_map.get(s, "").endswith("]"))
            if shd_sids and recent_mats:
                for s_sid, m_idx in zip(reversed(shd_sids), reversed(recent_mats)):
                    if s_sid not in mat_sid_to_tex and mat_tmap_by_idx.get(m_idx):
                        mat_sid_to_tex[s_sid] = mat_tmap_by_idx.get(m_idx)
            recent_mats = list()



    mat_blocks = list(i for i, m in enumerate(meta_entries) if m.get("tag") == 0x00040010)
    shd_sids_all = list(sid for sid in sorted(sym_map) if "[" in sym_map.get(sid, "") and sym_map.get(sid, "").endswith("]"))
    for b_idx, s_sid in zip(mat_blocks, shd_sids_all):
        if s_sid not in mat_sid_to_tex and mat_tmap_by_idx.get(b_idx):
            mat_sid_to_tex[s_sid] = mat_tmap_by_idx.get(b_idx)

    result = dict()
    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00020010:
            sids = deps_map.get(i, ())
            vb_sym = next((sym_map.get(s) for s in sids if "_vb" in sym_map.get(s, "")), "")
            mat_sid = next((s for s in sids if "[" in sym_map.get(s, "") and sym_map.get(s, "").endswith("]")), None)
            if vb_sym:
                mname = vb_sym.split("_vb")[0] + "_mesh"
                result[mname] = dict(mat_sid_to_tex.get(mat_sid, dict())) if mat_sid is not None else dict()
    return result





def apply_blender_material(obj, tex_map):
    mat = bpy.data.materials.new(name=obj.name + "_Mat")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    out_node = nodes.get("Material Output")
    if bsdf:
        bsdf.location = (250.0, 200.0)
    if out_node:
        out_node.location = (600.0, 200.0)

    if bsdf and "IOR" in bsdf.inputs:
        low_obj = obj.name.lower()
        tex_files = " ".join(os.path.basename(p) for p in tex_map.values()).lower() if tex_map else ""
        if any(k in low_obj or k in tex_files for k in ("water", "glass", "crystal", "ice")):
            bsdf.inputs.get("IOR").default_value = 1.333
        elif any(k in low_obj or k in tex_files for k in ("gold", "metal", "armor", "sword", "blade", "shield", "bronze", "iron", "steel", "chrome", "brass", "silver")):
            bsdf.inputs.get("IOR").default_value = 1.6
        else:
            bsdf.inputs.get("IOR").default_value = 1.0

    if tex_map:
        y_pos = 450.0
        for slot_key, input_name, is_noncolor in (("diffuse", "Base Color", False), ("specular", "Specular IOR Level", True)):
            tpath = tex_map.get(slot_key)
            if tpath and os.path.exists(tpath) and bsdf and input_name in bsdf.inputs:
                t_node = nodes.new("ShaderNodeTexImage")
                img = bpy.data.images.load(tpath, check_existing=True)
                if slot_key == "diffuse":
                    img.alpha_mode = "NONE"
                t_node.image = img
                t_node.location = (-400.0, y_pos)
                y_pos -= 300.0
                if is_noncolor:
                    t_node.image.colorspace_settings.name = "Non-Color"
                links.new(bsdf.inputs.get(input_name), t_node.outputs.get("Color"))

                t_low = os.path.basename(tpath).lower()
                is_hair = ("hair" in t_low or "hair" in obj.name.lower())
                is_foliage = any(k in t_low for k in ("leaves", "foliage", "ivy", "wisteria", "shrub", "sheet", "banner", "blood"))
                if slot_key == "diffuse" and (is_hair or is_foliage) and "Alpha" in bsdf.inputs:

                    a_node = nodes.new("ShaderNodeTexImage")
                    img_a = img.copy()
                    img_a.alpha_mode = "STRAIGHT"
                    img_a.colorspace_settings.name = "Non-Color"
                    a_node.image = img_a
                    a_node.location = (-400.0, 150.0)
                    y_pos = -150.0

                    alpha_clip = nodes.new("ShaderNodeMath")
                    alpha_clip.operation = "GREATER_THAN"
                    alpha_clip.inputs[1].default_value = 0.3 if is_hair else 0.01
                    alpha_clip.location = (-80.0, 150.0)
                    links.new(a_node.outputs.get("Alpha"), alpha_clip.inputs[0])
                    links.new(alpha_clip.outputs.get("Value"), bsdf.inputs.get("Alpha"))

        norm_path = tex_map.get("normal")
        if norm_path and os.path.exists(norm_path) and bsdf:
            tex_norm = nodes.new("ShaderNodeTexImage")
            tex_norm.image = bpy.data.images.load(norm_path, check_existing=True)
            tex_norm.image.colorspace_settings.name = "Non-Color"
            tex_norm.location = (-680.0, -420.0)

            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-380.0, -420.0)

            comb = nodes.new("ShaderNodeCombineColor")
            comb.inputs.get("Blue").default_value = 1.0
            comb.location = (-180.0, -420.0)

            norm_map = nodes.new("ShaderNodeNormalMap")
            norm_map.location = (20.0, -420.0)

            links.new(tex_norm.outputs.get("Color"), sep.inputs.get("Color"))
            links.new(sep.outputs.get("Red"), comb.inputs.get("Red"))
            links.new(sep.outputs.get("Green"), comb.inputs.get("Green"))
            links.new(comb.outputs.get("Color"), norm_map.inputs.get("Color"))
            links.new(norm_map.outputs.get("Normal"), bsdf.inputs.get("Normal"))

    obj.data.materials.append(mat)

