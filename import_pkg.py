import bpy
import struct
import os
import sys
import zlib
import importlib
from mathutils import Matrix
import re
import math

SCRIPT_DIR = r"d:\Download\Golden_Axe_BR\model"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import pkg_geometry
import pkg_materials
import pkg_skinning

importlib.reload(pkg_geometry)
importlib.reload(pkg_materials)
importlib.reload(pkg_skinning)

PKG_FILE = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"
EXPORT_ROOT = r"D:\Download\Golden_Axe_BR\model\MOD_WORKSPACE"

IMPORT_CHARACTERS = True
IMPORT_PROPS = True

class PkgArchive:
    def __init__(self, pkg_path):
        self.pkg_path = pkg_path
        with open(pkg_path, "rb") as f:
            self.data = f.read()
        self.file_size = len(self.data)
        self.be = chr(62)

        self.toc_entries = []
        self.sym_map = {}
        self.rev_sym = {}
        self.strings = []
        self.geom_entries = []
        self.tex_data_entries = []
        self.meta_entries = []
        self.section_buffers = {}
        self.meta_data = b""

    def _get_section_data(self, toc_idx):
        if toc_idx in self.section_buffers:
            return self.section_buffers[toc_idx]
        entry = self.toc_entries[toc_idx]
        off, sz = entry.get("offset"), entry.get("size")
        if off + 2 > self.file_size or sz == 0:
            return b""
        end = min(self.file_size, off + sz)
        raw = self.data[off:end]
        if raw[0] == 0x78 and raw[1] in (0x01, 0x5E, 0x9C, 0xDA):
            print(f"[ZLIB] Decomprim TOC[{toc_idx}] ({len(raw) / (1024*1024):.1f} MB)...")
            raw = zlib.decompress(raw)
        self.section_buffers[toc_idx] = raw
        return raw

    def parse(self):
        magic, _ = struct.unpack(self.be + "2I", self.data[0x00:0x08])
        if magic != 0x02000100:
            raise ValueError(f"Magic invalid: 0x{magic:08X}")

        _, toc_count, _, str_off, str_size = struct.unpack(self.be + "5I", self.data[0x18:0x2C])
        for i in range(toc_count):
            off = 0x40 + i * 28
            if off + 28 > self.file_size:
                break
            d_off, d_sz, r_type, flags, _, _, _ = struct.unpack(self.be + "7I", self.data[off : off + 28])
            self.toc_entries.append({"index": i, "offset": d_off, "size": d_sz, "type": r_type, "flags": flags})

        if str_off + 4 <= self.file_size:
            sym_count = struct.unpack(self.be + "I", self.data[str_off : str_off + 4])[0]
            for i in range(sym_count):
                p_off = str_off + 4 + i * 8
                if p_off + 8 > self.file_size:
                    break
                sid, rel_off = struct.unpack(self.be + "2I", self.data[p_off : p_off + 8])
                abs_s = str_off + rel_off
                end_s = self.data.find(b"\x00", abs_s, min(self.file_size, str_off + str_size))
                if end_s != -1:
                    s_val = self.data[abs_s:end_s].decode("ascii", errors="ignore")
                    self.sym_map[sid] = s_val
                    self.rev_sym[s_val] = sid
                    self.strings.append(s_val)

        for idx, entry in enumerate(self.toc_entries):
            t, fl = entry.get("type"), entry.get("flags")
            desc = self._find_descriptor(idx)
            if not desc:
                continue
            if t == 0x00090006 or fl == 0x10000003:
                sec_buf = self._get_section_data(idx)
                self.geom_entries.extend(self._parse_suballoc(desc.get("offset"), sec_buf))
            elif t == 0x000A0006 or fl == 0x10000005:
                sec_buf = self._get_section_data(idx)
                self.tex_data_entries.extend(self._parse_suballoc(desc.get("offset"), sec_buf))
            elif t in (0x000B0006, 0x000D0006):
                raw_sec = self.data[entry.get("offset") : entry.get("offset") + entry.get("size")]
                self.tex_data_entries.extend(self._parse_suballoc(desc.get("offset"), raw_sec))
            elif t == 0x00100000 or fl == 0x00100007:
                self.meta_data = self._get_section_data(idx)
                self.meta_entries.extend(self._parse_suballoc(desc.get("offset"), self.meta_data))

    def _find_descriptor(self, toc_idx):
        for j in (toc_idx + 1, toc_idx - 1, toc_idx + 2, toc_idx - 2):
            if j in range(len(self.toc_entries)) and self.toc_entries[j].get("type") == 0x00000001:
                return self.toc_entries[j]
        return None

    def _parse_suballoc(self, desc_off, target_buf):
        if desc_off + 16 > self.file_size or not target_buf:
            return []
        _, _, buf_cnt, _ = struct.unpack(self.be + "4I", self.data[desc_off : desc_off + 16])
        results, cursor = [], desc_off + 16
        for i in range(buf_cnt):
            if cursor + 16 > self.file_size:
                break
            rel_off, buf_sz, tag, u3 = struct.unpack(self.be + "4I", self.data[cursor : cursor + 16])
            results.append({"index": i, "abs_offset": rel_off, "size": buf_sz, "uncomp_size": u3, "tag": tag, "buf": target_buf})
            cursor += 20
        return results




def extract_level_instances(pkg):
    meta_buf = pkg.meta_data
    idx16 = next((i for i, m in enumerate(pkg.meta_entries) if m.get("tag") == 0x00160010), None)
    if idx16 is None or idx16 == 0:
        return []

    prev_m = pkg.meta_entries[idx16 - 1]
    cur_m = pkg.meta_entries[idx16]
    prev_end = prev_m["abs_offset"] + prev_m["size"]
    b16_off, b16_sz = cur_m["abs_offset"], cur_m["size"]

    gap = meta_buf[prev_end:b16_off]
    if len(gap) < 8:
        return []
    dep_u32 = struct.unpack(pkg.be + f"{len(gap)//4}I", gap[: (len(gap)//4) * 4])
    sid_cnt = dep_u32[0]
    sids_list = dep_u32[1 : 1 + sid_cnt]

    b16 = meta_buf[b16_off : b16_off + b16_sz]
    _, rec_cnt = struct.unpack(pkg.be + "2I", b16[4:12])
    recs_base = 12 + rec_cnt * 4
    rec_offs = struct.unpack(pkg.be + f"{rec_cnt}I", b16[12:recs_base])

    instances = []
    for r in range(rec_cnt - 1):
        p0 = recs_base + rec_offs[r]
        p1 = recs_base + rec_offs[r + 1]
        if p1 - p0 < 0xD8 or p1 > len(b16):
            continue
        rec = b16[p0:p1]
        fl = struct.unpack(pkg.be + "16f", rec[0x3C:0x7C])
        # Matricea in fisier este row-major cu translatia pe randul 3 (fl[12..14]);
        # in Blender (coloana 3 = translatie) o transpunem:
        mat = Matrix((
            (fl[0], fl[4], fl[8],  fl[12]),
            (fl[1], fl[5], fl[9],  fl[13]),
            (fl[2], fl[6], fl[10], fl[14]),
            (fl[3], fl[7], fl[11], fl[15]),
        ))
        ids = struct.unpack(pkg.be + "8I", rec[0xB8:0xD8])
        m_idx = ids[0]
        if m_idx not in range(len(sids_list)):
            continue
        model_name = pkg.sym_map.get(sids_list[m_idx], "")
        if not model_name:
            continue

        lm_idx = ids[1]
        lm_name = pkg.sym_map.get(sids_list[lm_idx], "") if lm_idx in range(len(sids_list)) else ""
        inline_name = rec[0xD8:].rstrip(b"\x00").decode("ascii", errors="ignore") if len(rec) > 0xD8 else ""
        inst_name = inline_name if inline_name else f"{model_name}_{r:04d}"

        instances.append({
            "index": r,
            "name": inst_name,
            "model_name": model_name,
            "lightmap": lm_name,
            "matrix": mat,
        })
    return instances




def build_maya_scene_graph(pkg):
    meta_buf = pkg.meta_data
    deps_map = pkg_materials._parse_meta_dependencies(meta_buf, pkg.meta_entries, pkg.sym_map, pkg.be)

    geom_list = pkg.geom_entries
    vb_pairs = list((g_pos, e) for g_pos, e in enumerate(geom_list) if e.get("tag") == 0x003C1000)
    used_vb = set()

    vb_hdr_by_base, vb_blob_by_base, ib_blob_by_base = dict(), dict(), dict()
    vb_cur = 0
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x00000010:

            sz = m.get("size", 0)
            if sz in range(36, 1024):
                off = m.get("abs_offset")
                if sz >= 52:
                    u32s = struct.unpack(pkg.be + "13I", meta_buf[off : off + 52])
                    nv, fmt, s0_st, s1_st, s1_off = u32s[3], u32s[5], u32s[7], u32s[11], u32s[12]
                else:
                    u32s = struct.unpack(pkg.be + "9I", meta_buf[off : off + 36])
                    nv, fmt, s0_st, s1_st, s1_off = u32s[3], u32s[5], u32s[7], 0, 0

                if s1_st > 0 and s1_off > 0:
                    exp_sz = s1_off + nv * s1_st
                elif s1_st > 0:
                    exp_sz = nv * (s0_st + s1_st)
                else:
                    exp_sz = nv * s0_st
                exp_aln = (exp_sz + 15) & ~15

                hit = None
                if vb_cur in range(len(vb_pairs)) and vb_cur not in used_vb:
                    cur_sz = vb_pairs[vb_cur][1].get("size")
                    if cur_sz in range(exp_sz, exp_aln + 1):
                        hit = vb_cur
                if hit is None:
                    hit = next((k for k in range(len(vb_pairs)) if k not in used_vb and vb_pairs[k][1].get("size") in range(exp_sz, exp_aln + 1)), None)

                if hit is not None:
                    used_vb.add(hit)
                    vb_cur = hit + 1
                    sids = deps_map.get(i, ())
                    vb_sym = next((pkg.sym_map.get(s) for s in sids if "_vb" in pkg.sym_map.get(s, "")), "")
                    if vb_sym:
                        base_m = vb_sym.split("_vb")[0]
                        g_pos, vb_blob = vb_pairs[hit]
                        vb_hdr_by_base[base_m] = {
                            "num_verts": nv, "fmt_flags": fmt,
                            "s0_stride": s0_st, "s1_stride": s1_st, "s1_offset": s1_off,
                        }
                        vb_blob_by_base[base_m] = vb_blob
                        if g_pos > 0 and geom_list[g_pos - 1].get("tag") == 0x003D1000:
                            ib_blob_by_base[base_m] = geom_list[g_pos - 1]
            else:
                vb_cur += 1


    submesh_nodes = list()
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x00020010:
            sids = deps_map.get(i, ())
            vb_sym = next((pkg.sym_map.get(s) for s in sids if "_vb" in pkg.sym_map.get(s, "")), "")
            ib_sym = next((pkg.sym_map.get(s) for s in sids if "_ib" in pkg.sym_map.get(s, "")), "")
            if vb_sym and ib_sym:
                base_m = vb_sym.split("_vb")[0]
                submesh_nodes.append({
                    "meta_idx": i,
                    "mesh_name": base_m + "_mesh",
                    "vb_hdr": vb_hdr_by_base.get(base_m),
                    "vb_blob": vb_blob_by_base.get(base_m),
                    "ib_blob": ib_blob_by_base.get(base_m),
                    "palette": pkg_skinning.extract_palette_from_dc(meta_buf, m, pkg.be),
                })

    skeletons = pkg_skinning.extract_skeletons(meta_buf, pkg.meta_entries, pkg.be)
    skels_by_meta = sorted(skeletons, key=lambda s: s.get("meta_idx"))

    mesh_to_skel = dict()
    if len(skels_by_meta) <= 2:
        sorted_skels = sorted(skeletons, key=lambda s: len(s.get("bones")))
        main_skel = sorted_skels[-1] if sorted_skels else None
        rag_skel = sorted_skels[0] if len(sorted_skels) == 2 else None
        split_meta = next((i for i, m in enumerate(pkg.meta_entries) if m.get("tag") in (0x00330010, 0x00370010)), len(pkg.meta_entries))
        for node in submesh_nodes:
            pal = node.get("palette")
            if not pal or not main_skel:
                continue
            is_first_block = (node.get("meta_idx") in range(split_meta)) and (rag_skel is not None)
            if is_first_block and max(pal) in range(len(rag_skel.get("bones"))):
                mesh_to_skel[node.get("mesh_name")] = rag_skel
            elif max(pal) in range(len(main_skel.get("bones"))):
                mesh_to_skel[node.get("mesh_name")] = main_skel
    else:
        for node in submesh_nodes:
            pal = node.get("palette")
            if not pal:
                continue
            m_idx = node.get("meta_idx")
            cand = next((s for s in skels_by_meta if s.get("meta_idx") > m_idx and max(pal) in range(len(s.get("bones")))), None)
            if cand is None:
                cand = next((s for s in reversed(skels_by_meta) if max(pal) in range(len(s.get("bones")))), None)
            if cand is not None:
                mesh_to_skel[node.get("mesh_name")] = cand

    return submesh_nodes, skeletons, mesh_to_skel




def _build_model_groups(pkg, deps_map):
    """Mapeaza fiecare model_name (ex. 'Axir_Column_Tall', 'AX_MediumRocks_2') la lista exacta de *_mesh din 0x00080010."""
    model_to_meshes = {}
    for i, m in enumerate(pkg.meta_entries):
        if m.get("tag") == 0x00080010:
            sids = deps_map.get(i, [])
            syms = [pkg.sym_map[s] for s in sids if s in pkg.sym_map]
            mesh_names = [s for s in syms if s.endswith("_mesh")]
            if not mesh_names:
                continue

            keys = set()
            shd_sym = next((s for s in syms if "[" in s and s.endswith("]")), "")
            if shd_sym:
                keys.add(shd_sym.split("[")[0])
            for mn in mesh_names:
                stem = mn[:-5]
                keys.add(stem)
                keys.add(stem.rstrip("0123456789"))

            for k in keys:
                if k:
                    lst = model_to_meshes.setdefault(k, [])
                    for mn in mesh_names:
                        if mn not in lst:
                            lst.append(mn)
    return model_to_meshes



def _get_tex_map_with_fallback(part_name, mesh_tex_maps, extracted_tex, deps_map, meta_entries, sym_map):
    tmap = dict(mesh_tex_maps.get(part_name, {}))
    if tmap.get("diffuse"):
        return tmap
    base_v = part_name.replace("_mesh", "") + "_vb"
    for i, m in enumerate(meta_entries):
        if m.get("tag") == 0x00020010:
            syms = [sym_map.get(s, "") for s in deps_map.get(i, ())]
            if base_v in syms:
                shd = next((s for s in syms if "[" in s and s.endswith("]")), "")
                if shd:
                    for j, m2 in enumerate(meta_entries):
                        if m2.get("tag") == 0x00040010:
                            s2 = [sym_map.get(x, "") for x in deps_map.get(j, ())]
                            if shd in s2:
                                for cand in s2:
                                    clean = re.sub(r"(_SurfaceResident|_SurfaceBase|_SurfaceStreamed)$", "", cand)
                                    if clean in extracted_tex and extracted_tex[clean].get("kind") != "mask":
                                        tmap[extracted_tex[clean].get("kind")] = extracted_tex[clean].get("path")
                break
    if not tmap.get("diffuse"):
        stem = part_name.replace("_mesh", "").rstrip("0123456789").lower()
        for tname, info in extracted_tex.items():
            if info.get("kind") == "diffuse":
                tlow = tname.lower()
                if stem in tlow or ("grass" in stem and "grass" in tlow):
                    tmap["diffuse"] = info.get("path")
                    break
    return tmap





def import_pkg(pkg_path):
    if not os.path.exists(pkg_path):
        print(f"[EROARE] Nu gasesc fisierul: {pkg_path}")
        return

    pkg = PkgArchive(pkg_path)
    pkg.parse()
    meta_buf = pkg.meta_data if pkg.meta_data else pkg.data

    base_name = os.path.splitext(os.path.basename(pkg_path))[0]
    tex_cache_dir = os.path.join(EXPORT_ROOT, base_name, "_tex_cache")
    old_col = bpy.data.collections.get(base_name)
    if old_col:
        for obj in list(old_col.all_objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old_col)

    extracted_tex = pkg_materials.extract_all_textures(
        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.tex_data_entries, tex_cache_dir, pkg.be
    )
    mesh_tex_maps = pkg_materials.resolve_mesh_materials(


        meta_buf, pkg.sym_map, pkg.meta_entries, pkg.geom_entries, extracted_tex, pkg.be
    )

    submesh_nodes, skeletons, mesh_to_skel = build_maya_scene_graph(pkg)
    deps_map = pkg_materials._parse_meta_dependencies(meta_buf, pkg.meta_entries, pkg.sym_map, pkg.be)
    model_to_meshes = _build_model_groups(pkg, deps_map)

    root_col = bpy.data.collections.new(base_name)
    bpy.context.scene.collection.children.link(root_col)
    sub_cols = {
        "main": bpy.data.collections.new(f"{base_name}_Main"),
        "torso_alt": bpy.data.collections.new(f"{base_name}_TorsoGRP"),
        "limbs": bpy.data.collections.new(f"{base_name}_Limbs_LOD"),
        "rigged": bpy.data.collections.new(f"{base_name}_Characters_Rigged"),
    }
    for sc in sub_cols.values():
        root_col.children.link(sc)

    level_instances = extract_level_instances(pkg)
    is_level = len(level_instances) > 0

    # Gasim un nume reprezentativ pentru fiecare schelet din mesh-urile asociate lui
    skel_labels = dict()
    for m_name, sk in mesh_to_skel.items():
        sm = sk.get("meta_idx")
        if sm not in skel_labels:
            clean_lbl = re.sub(r"\d+_mesh$", "", m_name).replace("_mesh", "")
            skel_labels[sm] = clean_lbl

    main_skel = max(skeletons, key=lambda s: len(s.get("bones"))) if skeletons else None
    arm_by_meta = dict()
    if IMPORT_CHARACTERS:
        for s_idx, skel in enumerate(skeletons):
            sm = skel.get("meta_idx")
            is_main = (skel is main_skel) and not is_level
            s_label = base_name if is_main else skel_labels.get(sm, f"{base_name}_Skel{s_idx}")
            s_col = sub_cols["rigged"] if is_level else (sub_cols["main"] if is_main else sub_cols["torso_alt"])
            arm_obj = pkg_skinning.build_blender_armature(s_label, skel, s_col)
            if is_level:
                arm_obj.location.x = s_idx * 2.5
            arm_by_meta[sm] = arm_obj

    mesh_data_by_name = dict()
    imported_rigged = 0
    for node in submesh_nodes:
        part_name = node["mesh_name"]
        vb_hdr, vb_info, ib_info = node["vb_hdr"], node["vb_blob"], node["ib_blob"]
        if not vb_hdr or not vb_info or not ib_info:
            continue

        skel = mesh_to_skel.get(part_name)
        is_char_part = bool(node["palette"] and skel)

        if is_char_part and not IMPORT_CHARACTERS:
            continue
        if is_level and not is_char_part and not IMPORT_PROPS:
            continue

        geom_data = pkg_geometry.parse_submesh_geometry(
            vb_info.get("buf"), ib_info.get("abs_offset"), ib_info.get("size"),
            vb_info.get("abs_offset"), vb_info.get("size"), vb_hdr, pkg.be
        )
        if not geom_data or not geom_data["faces"]:
            continue

        has_skin = bool(geom_data.get("weights") and is_char_part)

        if is_level and not has_skin:
            tmp_obj = pkg_geometry.create_blender_mesh(part_name + "_TPL", geom_data, sub_cols["main"])
            pkg_materials.apply_blender_material(tmp_obj, _get_tex_map_with_fallback(part_name, mesh_tex_maps, extracted_tex, deps_map, pkg.meta_entries, pkg.sym_map))
            mesh_data_by_name[part_name] = tmp_obj.data
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
            continue

        is_secondary_skel = (skel is not None and main_skel is not None and skel is not main_skel)
        p_low = part_name.lower()
        if is_level:
            target_col = sub_cols["rigged"]
        elif "armgrp" in p_low or "headgrp" in p_low or "group" in p_low:
            target_col = sub_cols["limbs"]
        elif "_torso" in p_low or is_secondary_skel:
            target_col = sub_cols["torso_alt"]
        else:
            target_col = sub_cols["main"]

        obj = pkg_geometry.create_blender_mesh(part_name, geom_data, target_col)
        pkg_materials.apply_blender_material(obj, mesh_tex_maps.get(part_name, {}))
        if has_skin:
            arm_obj = arm_by_meta.get(skel["meta_idx"])
            if arm_obj and max(node["palette"]) in range(len(skel["bones"])):
                pkg_skinning.apply_skin_weights(obj, geom_data, node["palette"], skel["bones"], arm_obj)

        imported_rigged += 1

    if is_level and IMPORT_PROPS:
        yup_to_zup = Matrix.Rotation(math.radians(90.0), 4, "X")
        placed = 0
        main_col = sub_cols["main"]
        for inst in level_instances:
            mname = inst["model_name"]
            m_names = model_to_meshes.get(mname, [])
            m_datas = list(mesh_data_by_name[mn] for mn in m_names if mn in mesh_data_by_name)
            if not m_datas:
                continue

            world_m = yup_to_zup @ inst["matrix"]
            for sub_i, m_data in enumerate(m_datas):
                obj_name = inst["name"] if len(m_datas) == 1 else f"{inst['name']}_p{sub_i}"
                obj = bpy.data.objects.new(obj_name, m_data)
                obj.matrix_world = world_m
                if inst["lightmap"]:
                    obj["lightmap"] = inst["lightmap"]
                main_col.objects.link(obj)
                placed += 1


    # Importam si toate mesh-urile ramase (iarba, OBJ_*, arme, skybox) in origine
    if is_level and IMPORT_PROPS:
        extra_col = bpy.data.collections.new(f"{base_name}_Extra_Unplaced")
        root_col.children.link(extra_col)
        used_template_names = {
            mn for inst in level_instances for mn in model_to_meshes.get(inst["model_name"], ())
        }
        extra_count = 0
        for part_name, m_data in sorted(mesh_data_by_name.items()):
            if part_name not in used_template_names:
                obj = bpy.data.objects.new(part_name, m_data)
                obj.matrix_world = yup_to_zup
                extra_col.objects.link(obj)
                extra_count += 1
        print(f"[EXTRA] Adaugate {extra_count} mesh-uri neinstantiate in origine!")
        print(f"[LEVEL] Plasate {placed} obiecte din {len(level_instances)} instante + {imported_rigged} submesh-uri rigged in {base_name}!")
    else:
        print(f"[FINAL] Importate {imported_rigged} sub-mesh-uri in {base_name} (Schelete: {len(arm_by_meta)})")


if __name__ == "__main__":
    import_pkg(PKG_FILE)



