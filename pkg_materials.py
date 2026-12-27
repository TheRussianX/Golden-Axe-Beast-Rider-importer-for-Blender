import bpy
import struct
import os
import re
import zlib

LE = chr(60)
BE = chr(62)
OPEN_BR = chr(91)
CLOSE_BR = chr(93)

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
                deps_by_meta_idx[i] = tuple(u[1 : 1 + dep_cnt])
        prev_end = off + sz
    return deps_by_meta_idx

def _save_tex_dds(sub_dir, tname, raw_blob, w, h, pix_fmt, extracted):
    os.makedirs(sub_dir, exist_ok=True)
    out_dds = os.path.join(sub_dir, f"{tname}.dds")
    is_norm = ("_normal" in tname.lower() or "_nrm" in tname.lower() or "terrainlayer" in tname.lower())
    fourcc, pitch = _fourcc_from_pix_fmt(pix_fmt, is_norm)
    if not os.path.exists(out_dds) or os.path.getsize(out_dds) <= 128:
        untiled = untile_xbox360_dxt(raw_blob, w, h, pitch)
        dds_hdr = build_dds_header(w, h, fourcc, len(untiled))
        with open(out_dds, "wb") as f:
            f.write(dds_hdr + untiled)
    area = w * h
    has_alpha = fourcc in ("DXT5", "RGBA")
    key = tname.lower()
    prev = extracted.get(key)
    if prev is None or area >= prev.get("area", 0):
        extracted[key] = {"path": out_dds, "area": area, "has_alpha": has_alpha, "fourcc": fourcc}

def extract_all_textures(data, sym_map, meta_entries, tex_data_entries, out_dir, be):
    os.makedirs(out_dir, exist_ok=True)
    dir_res = os.path.join(out_dir, "resident")
    dir_base = os.path.join(out_dir, "base")
    dir_hd = os.path.join(out_dir, "hd")
    dir_lm = os.path.join(out_dir, "lightmaps")

    res_blobs = tuple(t for t in tex_data_entries if t.get("tag") == 0x000A1000)
    base_blobs = tuple(t for t in tex_data_entries if t.get("tag") == 0x000B1000)
    strm_blobs = tuple(t for t in tex_data_entries if t.get("tag") == 0x000C1000)

    hdrs_by_meta, strm_groups, res_only, base_only = {}, list(), list(), list()
    for i, m in enumerate(meta_entries):
        tg, off, sz = m.get("tag"), m.get("abs_offset"), m.get("size")
        if tg == 0x00090010 and sz >= 40 and off + 40 <= len(data):
            win = data[max(0, off - 64) : off]
            gu = struct.unpack(be + f"{len(win)//4}I", win[: (len(win)//4) * 4])
            sname = next((sym_map[x] for x in reversed(gu) if x in sym_map and "_Surface" in sym_map[x]), "")
            u = struct.unpack(be + "10I", data[off : off + 40])
            uhd = struct.unpack(be + "7I", data[off + 40 : off + 68]) if (sz >= 68 and off + 68 <= len(data)) else (0, 0, 0, 0, 0, 0, 0)
            rec = {
                "name": sname, "fmt": _at(u, 2), "w0": _at(u, 3), "h0": _at(u, 4), "b0": _at(u, 8),
                "w1": _at(uhd, 0), "h1": _at(uhd, 1), "off1": _at(uhd, 4), "b1": _at(uhd, 5),
            }
            hdrs_by_meta[i] = rec
            if sname.endswith("_SurfaceResident") and not sname.startswith("LM_"):
                res_only.append(rec)
            elif any(sym_map.get(x, "").endswith("_SurfaceBase") for x in gu):
                base_only.append(rec)
        elif tg == 0x00420004 and off + sz <= len(data):
            vals = struct.unpack(be + f"{sz//4}I", data[off : off + sz])
            sl_cnt = _at(vals, 3)
            slices = tuple(hdrs_by_meta[i - sl_cnt + s] for s in range(sl_cnt) if (i - sl_cnt + s) in hdrs_by_meta)
            strm_groups.append(slices)

    extracted = {}
    b_cur = 0
    for h in res_only:
        hit = next((k for k in range(b_cur, len(res_blobs)) if _at(res_blobs, k).get("size") == h.get("b0")), None)
        if hit is not None:
            blob = _at(res_blobs, hit)
            b_cur = hit + 1
            tname = h.get("name", "").replace("_SurfaceResident", "")
            if tname:
                t_buf = blob.get("buf", data)
                raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
                _save_tex_dds(dir_res, tname, raw, h.get("w0"), h.get("h0"), h.get("fmt"), extracted)

    base_cur = 0
    for h in base_only:
        tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h.get("name", ""))
        b0 = h.get("b0")
        hit = next((k for k in range(base_cur, len(base_blobs)) if _at(base_blobs, k).get("uncomp_size") in (0, b0)), None)
        if hit is not None and tname:
            blob = _at(base_blobs, hit)
            base_cur = hit + 1
            t_buf = blob.get("buf", data)
            raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
            if len(raw) >= 2 and _at(raw, 0) == 0x78:
                raw = zlib.decompress(raw)
            if len(raw) >= b0 and h.get("w0") in range(1, 4097):
                _save_tex_dds(dir_base, tname, raw[:b0], h.get("w0"), h.get("h0"), h.get("fmt"), extracted)

    for slices, blob in zip(strm_groups, strm_blobs):
        t_buf = blob.get("buf", data)
        raw = t_buf[blob.get("abs_offset") : blob.get("abs_offset") + blob.get("size")]
        if len(raw) >= 2 and _at(raw, 0) == 0x78:
            raw = zlib.decompress(raw)
        cursor = 0
        for s_i, h in enumerate(slices):
            b1 = h.get("b1") or h.get("b0")
            w1 = h.get("w1") or h.get("w0")
            h1 = h.get("h1") or h.get("h0")
            off1 = h.get("off1", 0)
            tname = re.sub(r"(_SurfaceStreamed|_SurfaceBase|_SurfaceResident)$", "", h.get("name", ""))
            is_lm = tname.startswith("LM_")
            read_pos = off1 if (is_lm and off1 > 0) else cursor
            cursor = read_pos + b1
            if not tname or read_pos + b1 > len(raw) or w1 not in range(1, 4097):
                continue
            target_sub = dir_lm if is_lm else dir_hd
            save_name = f"{tname}_s{s_i}" if (len(slices) > 1 and is_lm) else tname
            _save_tex_dds(target_sub, save_name, raw[read_pos : read_pos + b1], w1, h1, h.get("fmt"), extracted)

    print(f"[TEX] Total texturi unice in _tex_cache: {len(extracted)}")
    return extracted

def _is_real_shader_sym(sym):
    if OPEN_BR not in sym or not sym.endswith(CLOSE_BR):
        return False
    low = sym.lower()
    return ("default_material_instance" not in low) and ("default_weighted_material_instance" not in low)

IRID_RAMP_HASHES = (0x671FEC04, 0x99B6E9F5)

def _parse_mat_constants(blk, shader_class, be):
    sz = len(blk)
    info = {"shader_class": shader_class, "uv_scale": (1.0, 1.0), "has_irid_ramp": False}
    if sz < 0x60:
        return info
    scan_end = min(sz - 12, 0x360)
    for pos in range(0x40, scan_end, 4):
        _, w1, w2, w3 = struct.unpack(be + "4I", blk[pos : pos + 16])
        if w2 in (0x00000555, 0x00001555) and w1 < 16:
            if w3 in IRID_RAMP_HASHES:
                info["has_irid_ramp"] = True
            break

    p_start, p_end = struct.unpack(be + "2I", blk[0x54:0x5C])
    if p_start <= 0 or p_start >= sz:
        return info
    end_c = min(sz, p_end if p_end > p_start else sz)
    cnt = (end_c - p_start) // 4
    if cnt <= 0:
        return info
    f_arr = struct.unpack(be + f"{cnt}f", blk[p_start : p_start + cnt * 4])
    if shader_class in ("CharacterShader", "BeastShader") and cnt >= 36:
        su, sv = _at(f_arr, 32), _at(f_arr, 33)
        if 0.05 < abs(su) < 64.0 and 0.05 < abs(sv) < 64.0:
            info["uv_scale"] = (su, sv)
    return info


def resolve_mesh_materials(data, sym_map, meta_entries, geom_entries, extracted_tex, be, skels_list=None, palettes=None):
    deps_map = _parse_meta_dependencies(data, meta_entries, sym_map, be)
    mat_tmap_by_idx = {}
    mat_sid_to_tex = {}
    placeholders = {"default_black", "default_grey_diffuse", "default_white", "default_normalmap_texture"}

    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00040010:
            dep_sids = deps_map.get(i, ())
            mat_sid = next((s for s in dep_sids if OPEN_BR in sym_map.get(s, "") and sym_map.get(s, "").endswith(CLOSE_BR)), None)
            shd_sym = sym_map.get(mat_sid, "") if mat_sid is not None else ""
            shd_cls = shd_sym.split(".")[-1].rstrip(CLOSE_BR) if "." in shd_sym else "DefaultShader"
            off, sz = m.get("abs_offset"), m.get("size")
            tmap = _parse_mat_constants(data[off : off + sz], shd_cls, be)

            slots = list()
            seen = set()
            for sid in dep_sids:
                sname = sym_map.get(sid, "")
                if not sname or sid == mat_sid or OPEN_BR in sname:
                    continue
                clean_key = re.sub(r"(_SurfaceResident|_SurfaceBase|_SurfaceStreamed)$", "", sname).lower()
                if clean_key in extracted_tex and clean_key not in seen:
                    seen.add(clean_key)
                    slots.append((clean_key, extracted_tex.get(clean_key)))

            if slots:
                s_off = 1 if tmap.get("has_irid_ramp") else 0
                if s_off == 1:
                    tmap["iridescent_lut"] = _at(slots, 0)[1].get("path")
                if len(slots) > s_off:
                    tmap["diffuse"] = _at(slots, s_off)[1].get("path")
                    
                if len(slots) > s_off + 1:
                    k1, r1 = _at(slots, s_off + 1)
                    if shd_cls == "WaterShader":
                        tmap["diffuse2"] = r1.get("path")
                        if len(slots) > s_off + 2:
                            k2, r2 = _at(slots, s_off + 2)
                            tmap["normal"] = r2.get("path")
                            tmap["norm_has_alpha"] = r2.get("has_alpha", False)
                    elif k1 not in placeholders:
                        tmap["normal"] = r1.get("path")
                        tmap["norm_has_alpha"] = r1.get("has_alpha", False)
                if len(slots) > s_off + 2 and "diffuse2" not in tmap:
                    k2, r2 = _at(slots, s_off + 2)    
                    if k2 not in placeholders:
                        if shd_cls == "DefaultShader":
                            tmap["extra_textures"] = (r2.get("path"),)
                        else:
                            tmap["ao"] = r2.get("path")
                if len(slots) > s_off + 3:
                    k3, r3 = _at(slots, s_off + 3)
                    if k3 not in placeholders:
                        tmap["mask"] = r3.get("path")

            mat_tmap_by_idx[i] = tmap
            if mat_sid is not None and len(tmap) > 3:
                mat_sid_to_tex[mat_sid] = tmap

    recent_mats = list()
    for i, m in enumerate(meta_entries):
        tg = m.get("tag")
        if tg == 0x00040010:
            recent_mats.append(i)
        elif tg == 0x00080010:
            shd_sids = tuple(s for s in deps_map.get(i, ()) if _is_real_shader_sym(sym_map.get(s, "")))
            if shd_sids and recent_mats:
                for s_sid, m_idx in zip(reversed(shd_sids), reversed(recent_mats)):
                    if s_sid not in mat_sid_to_tex and len(mat_tmap_by_idx.get(m_idx, {})) > 3:
                        entry = dict(mat_tmap_by_idx.get(m_idx))
                        
                        shd_sym = sym_map.get(s_sid, "")
                        if "." in shd_sym:
                            new_cls = shd_sym.split(".")[-1].rstrip(CLOSE_BR)
                            entry["shader_class"] = new_cls
                            if new_cls == "WaterShader" and "extra_textures" in entry and "normal" in entry:
                                entry["diffuse2"] = entry.pop("normal")
                                entry["normal"] = _at(entry.pop("extra_textures"), 0)
                                norm_clean = os.path.splitext(os.path.basename(entry["normal"]))[0].lower()
                                entry["norm_has_alpha"] = extracted_tex.get(norm_clean, {}).get("has_alpha", False)
                        mat_sid_to_tex[s_sid] = entry
            recent_mats = list()


    result = {}
    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00020010:
            sids = deps_map.get(i, ())
            vb_sym = next((sym_map.get(s) for s in sids if "_vb" in sym_map.get(s, "")), "")
            mat_sid = next((s for s in sids if OPEN_BR in sym_map.get(s, "") and sym_map.get(s, "").endswith(CLOSE_BR)), None)
            if vb_sym:
                mname = _at(vb_sym.split("_vb"), 0) + "_mesh"
                tmap_res = dict(mat_sid_to_tex.get(mat_sid, {})) if mat_sid is not None else {}
                shd_sym = sym_map.get(mat_sid, "") if mat_sid is not None else ""
                if "." in shd_sym:
                    tmap_res["shader_class"] = shd_sym.split(".")[-1].rstrip(CLOSE_BR)
                else:
                    tmap_res.setdefault("shader_class", "DefaultShader")
                diff_p = tmap_res.get("diffuse", "")
                if diff_p:
                    d_stem = re.sub(r"(_diffuse|_d)$", "", os.path.splitext(os.path.basename(diff_p))[0], flags=re.IGNORECASE).lower()
                    for suffix, slot in (("_iridescent", "iridescent_mask"), ("_ao", "ao"), ("_skinmask", "mask"), ("_modmask", "mask"), ("_sm", "mask"), ("_glow", "emissive"), ("_lightemit", "emissive")):
                        if not tmap_res.get(slot) and (d_stem + suffix) in extracted_tex:
                            tmap_res[slot] = extracted_tex.get(d_stem + suffix).get("path")
                if not tmap_res.get("diffuse") and "beastmeat" in shd_sym.lower():
                    if "default_beastmeat_diffuse" in extracted_tex:
                        tmap_res["diffuse"] = extracted_tex.get("default_beastmeat_diffuse").get("path")
                    if "default_beastmeat_normal" in extracted_tex:
                        tmap_res["normal"] = extracted_tex.get("default_beastmeat_normal").get("path")
                if not tmap_res.get("diffuse") and "sky" in mname.lower():
                    tmap_res["shader_class"] = "DefaultSkyBoxMaterial"
                    sky_tex = next((info.get("path") for tn, info in extracted_tex.items() if "skytex" in tn.lower()), "")
                    if sky_tex:
                        tmap_res["diffuse"] = sky_tex
                result[mname] = tmap_res
    return result

def apply_blender_material(obj, tex_map):
    mat = bpy.data.materials.new(name=obj.name + "_Mat")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    out_node = nodes.get("Material Output")
    if bsdf:
        bsdf.location = (260.0, 250.0)
    if out_node:
        out_node.location = (620.0, 250.0)
    shd_cls = tex_map.get("shader_class", "DefaultShader") if tex_map else "DefaultShader"

    uv_out = None
    uv_scale = tex_map.get("uv_scale", (1.0, 1.0)) if tex_map else (1.0, 1.0)
    if uv_scale != (1.0, 1.0):
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (-1220.0, 250.0)
        mp = nodes.new("ShaderNodeMapping")
        mp.location = (-1020.0, 250.0)
        mp.inputs.get("Scale").default_value = (_at(uv_scale, 0), _at(uv_scale, 1), 1.0)
        links.new(tc.outputs.get("UV"), mp.inputs.get("Vector"))
        uv_out = mp.outputs.get("Vector")

    def _add_img(path, non_color=False, loc=(-760.0, 200.0)):
        if not path or not os.path.exists(path):
            return None
        tn = nodes.new("ShaderNodeTexImage")
        img = bpy.data.images.load(path, check_existing=True)
        img.alpha_mode = "CHANNEL_PACKED"
        if non_color:
            img.colorspace_settings.name = "Non-Color"
        tn.image = img
        tn.location = loc
        if uv_out is not None:
            links.new(uv_out, tn.inputs.get("Vector"))
        return tn

    t_irid_lut = _add_img(tex_map.get("iridescent_lut") if tex_map else None, False, (-760.0, 1180.0))
    t_irid_msk = _add_img(tex_map.get("iridescent_mask") if tex_map else None, True, (-760.0, 920.0))
    t_ao = _add_img(tex_map.get("ao") if tex_map else None, True, (-760.0, 620.0))
    t_diff = _add_img(tex_map.get("diffuse") if tex_map else None, False, (-760.0, 320.0))
    t_diff2 = _add_img(tex_map.get("diffuse2") if tex_map else None, False, (-760.0, 160.0))
    t_mask = _add_img(tex_map.get("mask") if tex_map else None, True, (-760.0, -100.0))
    t_spec = _add_img(tex_map.get("specular") if tex_map else None, True, (-760.0, -360.0))
    t_norm = _add_img(tex_map.get("normal") if tex_map else None, True, (-760.0, -640.0))
    t_em = _add_img(tex_map.get("emissive") if tex_map else None, False, (-760.0, -920.0))

    if bsdf and t_diff:
        color_out = t_diff.outputs.get("Color")
        if t_diff2:
            mix_d2 = nodes.new("ShaderNodeMix")
            mix_d2.location = (-440.0, 260.0)
            mix_d2.data_type = "RGBA"
            mix_d2.blend_type = "MIX"
            if shd_cls == "WaterShader":
                links.new(t_diff.outputs.get("Alpha"), mix_d2.inputs.get("Factor"))
            else:
                mix_d2.inputs.get("Factor").default_value = 0.55
            links.new(color_out, _at(mix_d2.inputs, 6))
            links.new(t_diff2.outputs.get("Color"), _at(mix_d2.inputs, 7))
            color_out = _at(mix_d2.outputs, 2)

        if t_ao:
            mix_ao = nodes.new("ShaderNodeMix")
            mix_ao.location = (-360.0, 520.0)
            mix_ao.data_type = "RGBA"
            mix_ao.blend_type = "MULTIPLY"
            mix_ao.inputs.get("Factor").default_value = 0.75
            links.new(color_out, _at(mix_ao.inputs, 6))
            links.new(t_ao.outputs.get("Color"), _at(mix_ao.inputs, 7))
            color_out = _at(mix_ao.outputs, 2)
            
        for ex_i, ex_path in enumerate(tex_map.get("extra_textures", ()) if tex_map else ()):
            if ex_path in (tex_map.get("ao"), tex_map.get("diffuse"), tex_map.get("diffuse2")):
                continue
            t_ex = _add_img(ex_path, False, (-760.0, 1440.0 + ex_i * 260.0))
            if t_ex:
                
                tc_gr = nodes.new("ShaderNodeTexCoord")
                tc_gr.location = (-1220.0, 1440.0 + ex_i * 260.0)
                mp_gr = nodes.new("ShaderNodeMapping")
                mp_gr.location = (-1020.0, 1440.0 + ex_i * 260.0)
                mp_gr.inputs.get("Scale").default_value = (2.0, 2.0, 1.0)
                links.new(tc_gr.outputs.get("UV"), mp_gr.inputs.get("Vector"))
                links.new(mp_gr.outputs.get("Vector"), t_ex.inputs.get("Vector"))
                mix_gr = nodes.new("ShaderNodeMix")
                mix_gr.location = (-250.0, 780.0)
                mix_gr.data_type = "RGBA"
                mix_gr.blend_type = "MULTIPLY"
                mix_gr.inputs.get("Factor").default_value = 0.50
                links.new(color_out, _at(mix_gr.inputs, 6))            
                links.new(t_ex.outputs.get("Color"), _at(mix_gr.inputs, 7))
                color_out = _at(mix_gr.outputs, 2)
        if t_irid_lut:
            lw = nodes.new("ShaderNodeLayerWeight")
            lw.location = (-1220.0, 1140.0)
            lw.inputs.get("Blend").default_value = 0.5
            cxyz = nodes.new("ShaderNodeCombineXYZ")
            cxyz.location = (-1020.0, 1140.0)
            links.new(lw.outputs.get("Facing"), cxyz.inputs.get("X"))
            t_irid_lut.extension = "EXTEND"
            links.new(cxyz.outputs.get("Vector"), t_irid_lut.inputs.get("Vector"))
            mix_ir = nodes.new("ShaderNodeMix")
            mix_ir.location = (-140.0, 520.0)
            mix_ir.data_type = "RGBA"
            mix_ir.blend_type = "OVERLAY"
            if t_irid_msk:
                links.new(t_irid_msk.outputs.get("Color"), mix_ir.inputs.get("Factor"))
            else:
                mix_ir.inputs.get("Factor").default_value = 0.35
            links.new(color_out, _at(mix_ir.inputs, 6))
            links.new(t_irid_lut.outputs.get("Color"), _at(mix_ir.inputs, 7))
            color_out = _at(mix_ir.outputs, 2)
        links.new(color_out, bsdf.inputs.get("Base Color"))

    if bsdf and t_mask and "Subsurface Weight" in bsdf.inputs:
        links.new(t_mask.outputs.get("Color"), bsdf.inputs.get("Subsurface Weight"))
        if "Subsurface Scale" in bsdf.inputs:
            bsdf.inputs.get("Subsurface Scale").default_value = 0.02

    if bsdf and t_norm:
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (-440.0, -580.0)
        comb = nodes.new("ShaderNodeCombineColor")
        comb.location = (-240.0, -580.0)
        comb.inputs.get("Blue").default_value = 1.0
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.location = (-40.0, -580.0)
        links.new(t_norm.outputs.get("Color"), sep.inputs.get("Color"))
        links.new(sep.outputs.get("Red"), comb.inputs.get("Red"))
        links.new(sep.outputs.get("Green"), comb.inputs.get("Green"))
        links.new(comb.outputs.get("Color"), nmap.inputs.get("Color"))
        links.new(nmap.outputs.get("Normal"), bsdf.inputs.get("Normal"))

    if bsdf and t_spec and "Specular IOR Level" in bsdf.inputs:
        links.new(t_spec.outputs.get("Color"), bsdf.inputs.get("Specular IOR Level"))
    elif bsdf and t_diff and shd_cls not in ("DefaultDecoMaterial", "WaterShader") and "Specular IOR Level" in bsdf.inputs:
        links.new(t_diff.outputs.get("Alpha"), bsdf.inputs.get("Specular IOR Level"))

    if bsdf and t_em and "Emission Color" in bsdf.inputs:       
        links.new(t_em.outputs.get("Color"), bsdf.inputs.get("Emission Color"))
        bsdf.inputs.get("Emission Strength").default_value = 1.0

    if bsdf:
        if shd_cls == "WaterShader":
            bsdf.inputs.get("IOR").default_value = 1.333
            bsdf.inputs.get("Roughness").default_value = 0.08
            if "Transmission Weight" in bsdf.inputs:
                bsdf.inputs.get("Transmission Weight").default_value = 0.85
            if "Alpha" in bsdf.inputs:
                bsdf.inputs.get("Alpha").default_value = 0.78
        elif shd_cls == "DefaultSkyBoxMaterial":
            bsdf.inputs.get("IOR").default_value = 1.0
            bsdf.inputs.get("Roughness").default_value = 1.0
            if t_diff and "Emission Color" in bsdf.inputs:
                hsv = nodes.new("ShaderNodeHueSaturation")
                hsv.location = (-160.0, 260.0)
                hsv.inputs.get("Saturation").default_value = 1.25
                hsv.inputs.get("Value").default_value = 0.55
                links.new(t_diff.outputs.get("Color"), hsv.inputs.get("Color"))
                links.new(hsv.outputs.get("Color"), bsdf.inputs.get("Emission Color"))
                bsdf.inputs.get("Emission Strength").default_value = 1.0
        elif shd_cls == "DefaultDecoMaterial":
            bsdf.inputs.get("IOR").default_value = 1.15
            if t_diff and "Alpha" in bsdf.inputs:
                links.new(t_diff.outputs.get("Alpha"), bsdf.inputs.get("Alpha"))
        else:
            bsdf.inputs.get("IOR").default_value = 1.25 if shd_cls in ("CharacterShader", "BeastShader") else 1.15
            norm_path = tex_map.get("normal", "") if tex_map else ""
            norm_has_alpha = tex_map.get("norm_has_alpha", False) if tex_map else False
            if t_norm and norm_has_alpha and "default_normalmap" not in os.path.basename(norm_path).lower() and "Alpha" in bsdf.inputs:
                links.new(t_norm.outputs.get("Alpha"), bsdf.inputs.get("Alpha"))

    obj.data.materials.append(mat)
