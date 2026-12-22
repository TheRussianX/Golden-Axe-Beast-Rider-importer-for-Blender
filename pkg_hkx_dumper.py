import os
import struct
import zlib

BE = chr(62)

PKG_PATH = r"d:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"

TAG_FOLDERS = {
    0x280010: "Skeletons",
    0x2A0010: "Animations",
    0x2B0010: "Physics_Ragdolls",
    0x2D0010: "Behavior_Data",
    0x2E0010: "Behavior_Graph",
    0x2F0010: "Behavior_Proj",
}

def _safe_filename(name):
    return "".join(c if (c.isalnum() or c in ("_", "-", ".")) else "_" for c in name)

def _is_valid_hkx_sym(s):
    low = s.lower()
    if any(bad in low for bad in ("_gpudata", "_mesh", "_surface", "_vb", "_ib")):
        return False
    return True

def _parse_manifest_names(buf, syms):
    # 1. Cautam intai in simbolurile din gap (ex. HavokAnim_*)
    valid = list(s for s in syms if _is_valid_hkx_sym(s))
    if valid:
        return valid
    # 2. Altfel extragem sirurile ASCII din interiorul blocului 0x2C0010 / 0x290010 (dupa primii 20 bytes)
    if len(buf) > 20:
        cur, names = bytearray(), list()
        for b in buf[20:]:
            if 32 <= b < 127:
                cur.append(b)
            else:
                if len(cur) >= 4:
                    s = cur.decode("ascii", errors="ignore")
                    if _is_valid_hkx_sym(s):
                        names.append(s)
                cur.clear()
        return names
    return list()

def _extract_char_prefix_from_hkx(hkx_bytes):
    if len(hkx_bytes) < 0xD0:
        return ""
    d_abs, d_loc = struct.unpack(BE + "2I", hkx_bytes[0xB4:0xBC])
    if d_abs + d_loc > len(hkx_bytes):
        return ""
    data_sec = hkx_bytes[d_abs : d_abs + d_loc]
    cur, found = bytearray(), list()
    for b in data_sec:
        if 32 <= b < 127:
            cur.append(b)
        else:
            if len(cur) >= 4:
                s = cur.decode("ascii", errors="ignore")
                if not s.startswith(("hka", "hkp", "hkx", "hkRoot", "Havok-")):
                    found.append(s)
            cur.clear()
    for s in found:
        if ":" in s:
            ns = s.split(":")[0].strip()
            if ns:
                return ns
    return ""

def dump_all_hkx_from_pkg(pkg_path, out_root=None):
    if not os.path.exists(pkg_path):
        print("[EROARE] Nu gasesc fisierul:", pkg_path)
        return

    pkg_base = os.path.splitext(os.path.basename(pkg_path))[0]
    if out_root is None:
        out_root = os.path.join(os.path.dirname(pkg_path), "hkx_extracted", pkg_base)
    os.makedirs(out_root, exist_ok=True)

    with open(pkg_path, "rb") as f:
        data = f.read()

    magic, _ = struct.unpack(BE + "2I", data[0x00:0x08])
    if magic != 0x02000100:
        print("[EROARE] Fisier PKG invalid:", pkg_path)
        return

    _, toc_count, _, str_off, str_size = struct.unpack(BE + "5I", data[0x18:0x2C])
    toc = list()
    for i in range(toc_count):
        off = 0x40 + i * 28
        d_off, d_sz, r_type, flags, _, _, _ = struct.unpack(BE + "7I", data[off : off + 28])
        toc.append({"index": i, "offset": d_off, "size": d_sz, "type": r_type, "flags": flags})

    sym_map = dict()
    sym_count = struct.unpack(BE + "I", data[str_off : str_off + 4])[0]
    for i in range(sym_count):
        p_off = str_off + 4 + i * 8
        sid, rel_off = struct.unpack(BE + "2I", data[p_off : p_off + 8])
        abs_s = str_off + rel_off
        end_s = data.find(b"\x00", abs_s, str_off + str_size)
        if end_s != -1:
            sym_map[sid] = data[abs_s:end_s].decode("ascii", errors="ignore")

    m_idx = next((e["index"] for e in toc if e["type"] == 0x00100000 or e["flags"] == 0x00100007), None)
    if m_idx is None:
        return

    em = toc[m_idx]
    m_raw = data[em["offset"] : em["offset"] + em["size"]]
    meta_buf = zlib.decompress(m_raw) if (len(m_raw) >= 2 and m_raw[0] == 0x78) else m_raw

    dm = next((toc[j] for j in (m_idx + 1, m_idx - 1, m_idx + 2, m_idx - 2) if j in range(len(toc)) and toc[j]["type"] == 1), None)
    if not dm:
        return

    _, _, m_cnt, _ = struct.unpack(BE + "4I", data[dm["offset"] : dm["offset"] + 16])

    entries = list()
    prev_end, cur = 0, dm["offset"] + 16
    for i in range(m_cnt):
        off, sz, tg, _ = struct.unpack(BE + "4I", data[cur : cur + 16])
        cur += 20
        gap = meta_buf[prev_end:off] if off > prev_end else b""
        prev_end = off + sz
        gu = struct.unpack(BE + f"{len(gap)//4}I", gap[: (len(gap)//4)*4]) if len(gap) >= 4 else ()
        syms = tuple(sym_map[x] for x in gu if x in sym_map and x >= 3)
        entries.append((i, off, sz, tg, syms))

    # Pre-mapam loturile consecutive de animatii (0x2A0010) la manifestul imediat urmator (0x2C0010)
    batch_name_by_idx = dict()
    idx = 0
    while idx < len(entries):
        if entries[idx][3] == 0x2A0010:
            end_b = idx
            while end_b + 1 < len(entries) and entries[end_b + 1][3] == 0x2A0010:
                end_b += 1
            if end_b + 1 < len(entries) and entries[end_b + 1][3] == 0x2C0010:
                _, m_off, m_sz, _, m_syms = entries[end_b + 1]
                names = _parse_manifest_names(meta_buf[m_off : m_off + m_sz], m_syms)
                for k, b_idx in enumerate(range(idx, end_b + 1)):
                    if k < len(names):
                        batch_name_by_idx[b_idx] = names[k]
            idx = end_b + 1
        else:
            idx += 1

    counts = dict()
    used_names = set()

    for idx, (i, off, sz, tg, syms) in enumerate(entries):
        if sz < 64 or off + sz > len(meta_buf):
            continue
        if meta_buf[off : off + 8] != b"\x57\xe0\xe0\x57\x10\xc0\xc0\x10":
            continue

        hkx_bytes = meta_buf[off : off + sz]
        folder_name = TAG_FOLDERS.get(tg, f"Other_0x{tg:06X}")
        sub_dir = os.path.join(out_root, folder_name)
        os.makedirs(sub_dir, exist_ok=True)

        raw_name = batch_name_by_idx.get(idx, "")
        if not raw_name:
            valid_syms = tuple(s for s in syms if _is_valid_hkx_sym(s))
            raw_name = valid_syms[0] if valid_syms else ""
        if not raw_name and idx + 1 in range(len(entries)):
            _, n_off, n_sz, n_tg, n_syms = entries[idx + 1]
            if n_tg in (0x290010, 0x2C0010, 0x2E0010, 0x2F0010):
                n_names = _parse_manifest_names(meta_buf[n_off : n_off + n_sz], n_syms)
                if n_names:
                    raw_name = n_names[0]
        if not raw_name:
            char_ns = _extract_char_prefix_from_hkx(hkx_bytes)
            raw_name = f"{char_ns}_hkx_{i:04d}" if char_ns else f"hkx_{i:04d}"

        safe_nm = _safe_filename(raw_name)
        final_key = (folder_name, safe_nm.lower())
        if final_key in used_names:
            safe_nm = f"{safe_nm}_{i:04d}"
        used_names.add((folder_name, safe_nm.lower()))

        out_file = os.path.join(sub_dir, safe_nm + ".hkx")
        with open(out_file, "wb") as wf:
            wf.write(hkx_bytes)

        counts[folder_name] = counts.get(folder_name, 0) + 1

    print(f"=== REZULTAT DUMP HKX: {pkg_base} -> {out_root} ===")
    for k, v in sorted(counts.items()):
        print(f"  {k:20s}: {v:4d} fisiere .hkx")
    print(f"  TOTAL               : {sum(counts.values()):4d} fisiere .hkx")

if __name__ == "__main__":
    dump_all_hkx_from_pkg(PKG_PATH)
