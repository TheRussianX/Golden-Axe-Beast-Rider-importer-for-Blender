import bpy
import struct
import os
import re
import zlib

LE = chr(60)
BE = chr(62)

def _at(seq, idx):
    return next(v for i, v in enumerate(seq) if i == idx)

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
    if fourcc_str == "RGBA":
        return struct.pack(
            LE + "4s7I11I2I4s10I", b"DDS ", 124, 0x100F, height, width, width * 4, 0, 1,
            *([0] * 11), 32, 0x41, b"\x00\x00\x00\x00", 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000, 0x1000, 0, 0, 0, 0,
        )
    return struct.pack(
        LE + "4s7I11I2I4s10I", b"DDS ", 124, 0x81007, height, width, linear_size, 0, 1,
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
    
    if any(k in low for k in ("iridescent", "rainbow", "cloudmap", "noise", "grime", "ramp")):
        return "ignore"
        
    if "_normal" in low or "_nrm" in low or "terrainlayer" in low or "watertexture" in low:
        return "normal"
    if "_ao" in low:
        return "ao"
    if "glow" in low or "lightemit" in low or "emissive" in low:
        return "emissive"
    if "_sm" in low or "_spec" in low:
        return "specular"
    if "skinmask" in low or "modmask" in low or low.endswith("_mask"):
        return "mask"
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
            dep_cnt = _at(u, 0)
            if dep_cnt in range(1, cnt):
                deps_by_meta_idx[i] = list(u[1 : 1 + dep_cnt])
        if i not in deps_by_meta_idx and off >= 8 and off <= len(meta_buf):
            win = meta_buf[max(0, off - 64) : off]
            cnt = len(win) // 4
            u = struct.unpack(be + f"{cnt}I", win[: cnt * 4])
            found = list(x for x in u if x in sym_map and x >= 3)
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

    res_blobs = list(t for t in tex_data_entries if t.get("tag") == 0x000A1000)
    base_blobs = list(t for t in tex_data_entries if t.get("tag") == 0x000B1000)
    strm_blobs = list(t for t in tex_data_entries if t.get("tag") == 0x000C1000)

    hdrs_by_meta, strm_groups, res_only, base_only = {}, [], [], []
    for i, m in enumerate(meta_entries):
        tg, off, sz = m.get("tag"), m.get("abs_offset"), m.get("size")
        if tg == 0x00090010 and sz >= 40 and off + 40 <= len(data):
            win = data[max(0, off - 64) : off]
            gu = struct.unpack(be + f"{len(win)//4}I", win[: (len(win)//4) * 4])
            sname = next((sym_map[x] for x in reversed(gu) if x in sym_map and "_Surface" in sym_map[x]), "")
            u = struct.unpack(be + "10I", data[off : off + 40])
            uhd = struct.unpack(be + "7I", data[off + 40 : off + 68]) if (sz >= 68 and off + 68 <= len(data)) else (0, 0, 0, 0, 0, 0, 0)
            rec = {"name": sname, "fmt": _at(u, 2), "w0": _at(u, 3), "h0": _at(u, 4), "b0": _at(u, 8), "w1": _at(uhd, 0), "h1": _at(uhd, 1), "b1": _at(uhd, 5)}
            hdrs_by_meta[i] = rec
                
            if sname.endswith("_SurfaceResident") and not sname.startswith("LM_"):
                res_only.append(rec)
            elif any(sym_map.get(x, "").endswith("_SurfaceBase") for x in gu):
                base_only.append(rec)

                
        elif tg == 0x00420004 and off + sz <= len(data):
            vals = struct.unpack(be + f"{sz//4}I", data[off : off + sz])
            sl_cnt = _at(vals, 3)
            slices = list(hdrs_by_meta[i - sl_cnt + s] for s in range(sl_cnt) if (i - sl_cnt + s) in hdrs_by_meta)
            strm_groups.append(slices)

    b_cur = 0
    for h in res_only:
        hit = next((k for k in range(b_cur, len(res_blobs)) if _at(res_blobs, k).get("size") == h.get("b0")), None)
        if hit is None and h.get("name", "").startswith("Act1_Level1_SkyTex") and res_blobs:
            hit = len(res_blobs) - 1
        if hit is not None:
            blob = _at(res_blobs, hit)
            b_cur = hit + 1
            tname = h.get("name", "").replace("_SurfaceResident", "")
            if tname and not tname.lower().startswith("default_") and tname not in extracted:
                t_buf = blob.get("buf", data)
                raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
                _save_tex_dds(out_dir, tname, raw, h.get("w0"), h.get("h0"), h.get("fmt"), extracted)

    for idx, (slices, blob) in enumerate(zip(strm_groups, strm_blobs)):
        
        t_buf = blob.get("buf", data)
        raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
        if len(raw) >= 2 and _at(raw, 0) == 0x78:
            raw = zlib.decompress(raw)
        cursor = 0
        for h in slices:
            
            b1 = h.get("b1") or h.get("b0")
            w1 = h.get("w1") or h.get("w0")
            h1 = h.get("h1") or h.get("h0")
            chunk = raw[cursor : cursor + b1]
            cursor += b1
            tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h.get("name", ""))
            if not tname or tname.startswith("LM_") or tname in extracted:
                continue
            if len(chunk) == b1 and w1 in range(1, 4097):
                _save_tex_dds(out_dir, tname, chunk, w1, h1, h.get("fmt"), extracted)


    for h, blob in zip(base_only, base_blobs):
        tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h.get("name", ""))
        if not tname or tname in extracted:
            continue
        t_buf = blob.get("buf", data)
        raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
        if len(raw) >= 2 and _at(raw, 0) == 0x78:
            raw = zlib.decompress(raw)
        if len(raw) >= h.get("b0") and h.get("w0") in range(1, 4097):
            _save_tex_dds(out_dir, tname, raw[: h.get("b0")], h.get("w0"), h.get("h0"), h.get("fmt"), extracted)

    print(f"[TEX] Total texturi HD/Base/Resident extrase: {len(extracted)}")
    return extracted
OPEN_BR = chr(91)
CLOSE_BR = chr(93)

def _is_real_shader_sym(sym):
    if OPEN_BR not in sym or not sym.endswith(CLOSE_BR):
        return False
    low = sym.lower()
    if "default_material_instance" in low or "default_weighted_material_instance" in low:
        return False
    return True

def resolve_mesh_materials(data, sym_map, meta_entries, geom_entries, extracted_tex, be, skels_list=None, palettes=None):
    deps_map = _parse_meta_dependencies(data, meta_entries, sym_map, be)
    mat_tmap_by_idx = dict()
    mat_sid_to_tex = dict()

    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00040010:
            
            dep_sids = deps_map.get(i, ())
            mat_sid = next((s for s in dep_sids if OPEN_BR in sym_map.get(s, "") and sym_map.get(s, "").endswith(CLOSE_BR)), None)
            ordered_tex = list()
            seen_names = set()
            for sid in dep_sids:
                sname = sym_map.get(sid, "")
                if sname and sid != mat_sid and OPEN_BR not in sname:
                    clean_ts = re.sub(r"(_SurfaceResident|_SurfaceBase|_SurfaceStreamed)$", "", sname)
                    if clean_ts in extracted_tex and clean_ts not in seen_names:
                        seen_names.add(clean_ts)
                        ordered_tex.append((clean_ts, extracted_tex.get(clean_ts).get("path")))

            tmap = dict()
            diff_list = list()
            norm_list = list()
            extra_list = list()

            for nm, pth in ordered_tex:
                low_nm = nm.lower()
                
                if "iridescent" in low_nm or "rainbow" in low_nm:
                    tmap["iridescent"] = pth
                elif any(k in low_nm for k in ("cloudmap", "noise", "grime", "ramp")):
                    extra_list.append(pth)

                    
                elif "_normal" in low_nm or "_nrm" in low_nm or "watertexture" in low_nm:
                    norm_list.append(pth)
                elif "_ao" in low_nm:
                    tmap["ao"] = pth
                elif any(k in low_nm for k in ("glow", "lightemit", "emissive")):
                    tmap["emissive"] = pth
                elif "skinmask" in low_nm or "modmask" in low_nm or low_nm.endswith("_mask"):
                    tmap["mask"] = pth
                elif "_sm" in low_nm or "_spec" in low_nm:
                    tmap["specular"] = pth
                else:
                    diff_list.append(pth)

            if diff_list:
                tmap["diffuse"] = _at(diff_list, 0)
            if len(diff_list) >= 2:
                tmap["diffuse2"] = _at(diff_list, 1)
            if norm_list:
                tmap["normal"] = _at(norm_list, 0)
            if extra_list:
                tmap["extra_textures"] = tuple(extra_list)

            mat_tmap_by_idx[i] = tmap
            if mat_sid is not None and tmap:
                mat_sid_to_tex[mat_sid] = tmap


    recent_mats = list()
    for i, m in enumerate(meta_entries):
        tg = m.get("tag")
        if tg == 0x00040010:
            recent_mats.append(i)
        elif tg == 0x00080010:
            shd_sids = list(s for s in deps_map.get(i, ()) if _is_real_shader_sym(sym_map.get(s, "")))
            if shd_sids and recent_mats:
                for s_sid, m_idx in zip(reversed(shd_sids), reversed(recent_mats)):
                    if s_sid not in mat_sid_to_tex and mat_tmap_by_idx.get(m_idx):
                        mat_sid_to_tex[s_sid] = mat_tmap_by_idx.get(m_idx)
            recent_mats = list()

    mat_blocks = list(i for i, m in enumerate(meta_entries) if m.get("tag") == 0x00040010)
    shd_sids_all = list(sid for sid in sorted(sym_map) if _is_real_shader_sym(sym_map.get(sid, "")))
    for b_idx, s_sid in zip(mat_blocks, shd_sids_all):
        if s_sid not in mat_sid_to_tex and mat_tmap_by_idx.get(b_idx):
            mat_sid_to_tex[s_sid] = mat_tmap_by_idx.get(b_idx)

    result = dict()
    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00020010:
            sids = deps_map.get(i, ())
            vb_sym = next((sym_map.get(s) for s in sids if "_vb" in sym_map.get(s, "")), "")
            mat_sid = next((s for s in sids if OPEN_BR in sym_map.get(s, "") and sym_map.get(s, "").endswith(CLOSE_BR)), None)
            if vb_sym:
                mname = _at(vb_sym.split("_vb"), 0) + "_mesh"
                tmap_res = dict(mat_sid_to_tex.get(mat_sid, dict())) if mat_sid is not None else dict()
                mat_sym_str = sym_map.get(mat_sid, "").lower() if mat_sid is not None else ""
                if not tmap_res.get("diffuse") and "humanmeat" in mat_sym_str:
                    for tname, info in extracted_tex.items():
                        if "default_humanmeat_diffuse" in tname.lower():
                            tmap_res["diffuse"] = info.get("path")
                        elif "default_humanmeat_normal" in tname.lower():
                            tmap_res["normal"] = info.get("path")
                result[mname] = tmap_res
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
        tex_files = " ".join(os.path.basename(p) for p in tex_map.values() if isinstance(p, str)).lower() if tex_map else ""
        if any(k in low_obj or k in tex_files for k in ("water", "glass", "crystal", "ice")):
            bsdf.inputs.get("IOR").default_value = 1.333
        elif any(k in low_obj or k in tex_files for k in ("gold", "metal", "armor", "sword", "blade", "shield", "bronze", "iron", "steel", "chrome", "brass", "silver")):
            bsdf.inputs.get("IOR").default_value = 1.6
        else:
            bsdf.inputs.get("IOR").default_value = 1.0

    diff_node = None
    norm_node = None
    has_spec_tex = False

    t_diff1 = None
    base_color_out = None


    uv_scale = tex_map.get("uv_scale") if tex_map else None
    uv_out = None
    if uv_scale:
        tc_node = nodes.new("ShaderNodeTexCoord")
        tc_node.location = (-950.0, 200.0)
        mp_node = nodes.new("ShaderNodeMapping")
        mp_node.inputs.get("Scale").default_value = (_at(uv_scale, 0), _at(uv_scale, 1), 1.0)
        mp_node.location = (-720.0, 200.0)
        links.new(tc_node.outputs.get("UV"), mp_node.inputs.get("Vector"))
        uv_out = mp_node.outputs.get("Vector")

    if tex_map:
        y_pos = 450.0
        for slot_key, input_name, is_noncolor in (("diffuse", "Base Color", False), ("specular", "Specular IOR Level", True)):
            tpath = tex_map.get(slot_key)
            if tpath and os.path.exists(tpath) and bsdf and input_name in bsdf.inputs:
                t_node = nodes.new("ShaderNodeTexImage")
                img = bpy.data.images.load(tpath, check_existing=True)
                img.alpha_mode = "CHANNEL_PACKED"
                t_node.image = img
                t_node.location = (-400.0, y_pos)
                y_pos -= 300.0
                if is_noncolor:
                    t_node.image.colorspace_settings.name = "Non-Color"
                if uv_out is not None:
                    links.new(uv_out, t_node.inputs.get("Vector"))
                links.new(bsdf.inputs.get(input_name), t_node.outputs.get("Color"))
                if slot_key == "diffuse":
                    diff_node = t_node
                    t_diff1 = t_node
                    base_color_out = t_node.outputs.get("Color")

                elif slot_key == "specular":
                    has_spec_tex = True

        diff2_path = tex_map.get("diffuse2")
        if diff2_path and os.path.exists(diff2_path) and bsdf and diff_node is not None:
            t_diff2 = nodes.new("ShaderNodeTexImage")
            img_d2 = bpy.data.images.load(diff2_path, check_existing=True)
            img_d2.alpha_mode = "CHANNEL_PACKED"
            t_diff2.image = img_d2
            t_diff2.location = (-400.0, 150.0)
            mix_d2 = nodes.new("ShaderNodeMix")
            mix_d2.data_type = "RGBA"
            mix_d2.blend_type = "MIX"
            mix_d2.inputs.get("Factor").default_value = 0.5
            mix_d2.location = (-160.0, 320.0)
            links.new(diff_node.outputs.get("Color"), _at(mix_d2.inputs, 6))
            links.new(t_diff2.outputs.get("Color"), _at(mix_d2.inputs, 7))
            
            links.new(_at(mix_d2.outputs, 2), bsdf.inputs.get("Base Color"))
            base_color_out = _at(mix_d2.outputs, 2)


        for ex_idx, ex_path in enumerate(tex_map.get("extra_textures", ())):
            if ex_path and os.path.exists(ex_path):
                t_ex = nodes.new("ShaderNodeTexImage")
                img_ex = bpy.data.images.load(ex_path, check_existing=True)
                img_ex.alpha_mode = "CHANNEL_PACKED"
                t_ex.image = img_ex
                t_ex.location = (-680.0, 750.0 + ex_idx * 260.0)


        ao_path = tex_map.get("ao")
        
        if ao_path and os.path.exists(ao_path) and bsdf and base_color_out is not None:
            t_ao = nodes.new("ShaderNodeTexImage")
            img_ao = bpy.data.images.load(ao_path, check_existing=True)
            img_ao.alpha_mode = "CHANNEL_PACKED"
            img_ao.colorspace_settings.name = "Non-Color"
            t_ao.image = img_ao
            t_ao.location = (-400.0, 750.0)
            if uv_out is not None:
                links.new(uv_out, t_ao.inputs.get("Vector"))
            mix_ao = nodes.new("ShaderNodeMix")
            mix_ao.data_type = "RGBA"
            mix_ao.blend_type = "MULTIPLY"
            mix_ao.inputs.get("Factor").default_value = 0.75
            mix_ao.location = (-80.0, 520.0)
            links.new(base_color_out, _at(mix_ao.inputs, 6))
            links.new(t_ao.outputs.get("Color"), _at(mix_ao.inputs, 7))
            links.new(_at(mix_ao.outputs, 2), bsdf.inputs.get("Base Color"))
            base_color_out = _at(mix_ao.outputs, 2)


        irid_path = tex_map.get("iridescent")
        if irid_path and os.path.exists(irid_path) and bsdf and base_color_out is not None:
            lw_node = nodes.new("ShaderNodeLayerWeight")
            lw_node.inputs.get("Blend").default_value = 0.5
            lw_node.location = (-950.0, 620.0)

            cxyz_node = nodes.new("ShaderNodeCombineXYZ")
            cxyz_node.location = (-740.0, 620.0)
            links.new(lw_node.outputs.get("Facing"), cxyz_node.inputs.get("X"))

            t_irid = nodes.new("ShaderNodeTexImage")
            img_irid = bpy.data.images.load(irid_path, check_existing=True)
            img_irid.alpha_mode = "CHANNEL_PACKED"
            t_irid.image = img_irid
            t_irid.extension = "EXTEND"
            t_irid.location = (-520.0, 620.0)
            links.new(cxyz_node.outputs.get("Vector"), t_irid.inputs.get("Vector"))

            mix_irid = nodes.new("ShaderNodeMix")
            mix_irid.data_type = "RGBA"
            mix_irid.blend_type = "OVERLAY"
            mix_irid.inputs.get("Factor").default_value = 0.35
            mix_irid.location = (60.0, 520.0)
            links.new(base_color_out, _at(mix_irid.inputs, 6))
            links.new(t_irid.outputs.get("Color"), _at(mix_irid.inputs, 7))
            links.new(_at(mix_irid.outputs, 2), bsdf.inputs.get("Base Color"))
            base_color_out = _at(mix_irid.outputs, 2)


        mask_path = tex_map.get("mask")
        if mask_path and os.path.exists(mask_path) and bsdf and "Subsurface Weight" in bsdf.inputs:
            t_mask = nodes.new("ShaderNodeTexImage")
            img_m = bpy.data.images.load(mask_path, check_existing=True)
            img_m.alpha_mode = "CHANNEL_PACKED"
            img_m.colorspace_settings.name = "Non-Color"
            t_mask.image = img_m
            t_mask.location = (-400.0, 1020.0)
            links.new(t_mask.outputs.get("Color"), bsdf.inputs.get("Subsurface Weight"))
            if "Subsurface Scale" in bsdf.inputs:
                bsdf.inputs.get("Subsurface Scale").default_value = 0.02

        em_path = tex_map.get("emissive")
        if em_path and os.path.exists(em_path) and bsdf and "Emission Color" in bsdf.inputs:
            t_em = nodes.new("ShaderNodeTexImage")
            img_em = bpy.data.images.load(em_path, check_existing=True)
            img_em.alpha_mode = "CHANNEL_PACKED"
            t_em.image = img_em
            t_em.location = (-400.0, -720.0)
            links.new(t_em.outputs.get("Color"), bsdf.inputs.get("Emission Color"))
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs.get("Emission Strength").default_value = 1.0

        norm_path = tex_map.get("normal")
        if norm_path and os.path.exists(norm_path) and bsdf:
            tex_norm = nodes.new("ShaderNodeTexImage")
            img_n = bpy.data.images.load(norm_path, check_existing=True)
            img_n.alpha_mode = "CHANNEL_PACKED"
            img_n.colorspace_settings.name = "Non-Color"
            tex_norm.image = img_n
            tex_norm.location = (-680.0, -420.0)
            norm_node = tex_norm
            if uv_out is not None:
                links.new(uv_out, tex_norm.inputs.get("Vector"))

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

        tex_files_all = " ".join(os.path.basename(p) for p in tex_map.values() if isinstance(p, str)).lower()
        has_alpha_content = any(
            k in obj.name.lower() or k in tex_files_all
            for k in ("hair", "leaves", "foliage", "ivy", "wisteria", "shrub", "sheet", "banner", "blood", "grass", "deco", "lupin", "fern", "_ns_")
        )
        if bsdf and "Alpha" in bsdf.inputs and has_alpha_content:
            if norm_node is not None:
                links.new(bsdf.inputs.get("Alpha"), norm_node.outputs.get("Alpha"))
            elif diff_node is not None:
                links.new(bsdf.inputs.get("Alpha"), diff_node.outputs.get("Alpha"))
        elif bsdf and t_diff1 is not None and not has_spec_tex and "Specular IOR Level" in bsdf.inputs:
            links.new(t_diff1.outputs.get("Alpha"), bsdf.inputs.get("Specular IOR Level"))

    obj.data.materials.append(mat)
