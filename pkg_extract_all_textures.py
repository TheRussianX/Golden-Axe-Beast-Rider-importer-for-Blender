import os
import struct
import zlib

PKG_FILE = r"D:\Download\Golden_Axe_BR\model\DVD_Act1_Level1.pkg"
OUT_DIR = r"D:\Download\Golden_Axe_BR\model\extracted_textures\DVD_Act1_Level1_ALL"

def xg_x(off, w, pitch):
    aw = (w + 31) & ~31
    lb = (pitch >> 2) + ((pitch >> 1) >> (pitch >> 2))
    ob = off << lb
    ot = ((ob & ~4095) >> 3) + ((ob & 1792) >> 2) + (ob & 63)
    om = ot >> (7 + lb)
    mx = (om % (aw >> 5)) << 2
    tl = (((ot >> (5 + lb)) & 2) + (ob >> 6)) & 3
    mc = (mx + tl) << 3
    mi = ((((ot >> 1) & ~15) + (ot & 15)) & ((pitch << 3) - 1)) >> lb
    return mc + mi

def xg_y(off, w, pitch):
    aw = (w + 31) & ~31
    lb = (pitch >> 2) + ((pitch >> 1) >> (pitch >> 2))
    ob = off << lb
    ot = ((ob & ~4095) >> 3) + ((ob & 1792) >> 2) + (ob & 63)
    om = ot >> (7 + lb)
    my = (om // (aw >> 5)) << 2
    tl = ((ot >> (6 + lb)) & 1) + ((ob & 2048) >> 10)
    mc = (my + tl) << 3
    mi = ((((ot & (((pitch << 6) - 1) & ~31)) + ((ot & 15) << 1)) >> (3 + lb)) & ~1)
    return mc + mi + ((ot & 16) >> 4)

def untile_360(raw, w, h, pitch):
    sz = len(raw) & ~1
    sw = bytearray(sz)
    if pitch == 4:
        for i in range(0, len(raw) - 3, 4):
            sw[i : i + 4] = bytes((raw[i + 3], raw[i + 2], raw[i + 1], raw[i]))
        bw, bh = w, h
    elif pitch == 2:
        sw[0::2], sw[1::2] = raw[1:sz:2], raw[0:sz:2]
        bw, bh = w, h
    else:
        sw[0::2], sw[1::2] = raw[1:sz:2], raw[0:sz:2]
        bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    tw, th = max(32, (bw + 31) & ~31), max(32, (bh + 31) & ~31)
    out = bytearray(bw * bh * pitch)
    for i in range(tw * th):
        so = i * pitch
        if so + pitch > len(sw):
            break
        bx, by = xg_x(i, tw, pitch), xg_y(i, tw, pitch)
        if bx in range(bw) and by in range(bh):
            do = (by * bw + bx) * pitch
            out[do : do + pitch] = sw[so : so + pitch]
    if pitch == 2:
        rgba = bytearray(w * h * 4)
        for p in range(w * h):
            rgba[p * 4 : p * 4 + 4] = bytes((out[p * 2], out[p * 2 + 1], 0, 255))
        return bytes(rgba)
    return bytes(out)

def save_dds(path, raw, w, h, fmt, is_norm):
    if fmt == 0x06: fcc, pitch = "ATI2", 16
    elif fmt in (0x0E, 0x12): fcc, pitch = "RGBA", 4
    elif fmt == 0x16: fcc, pitch = "RGBA", 2
    elif fmt in (0x00, 0x02, 0x04, 0x07, 0x52): fcc, pitch = "DXT1", 8
    else: fcc, pitch = ("ATI2" if is_norm else "DXT5"), 16
    untiled = untile_360(raw, w, h, pitch)
    if fcc == "RGBA":
        hdr = struct.pack("<4s7I11I2I4s10I", b"DDS ", 124, 0x100F, h, w, w * 4, 0, 1,
                          *([0] * 11), 32, 0x41, b"\x00\x00\x00\x00", 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000, 0x1000, 0, 0, 0, 0)
    else:
        hdr = struct.pack("<4s7I11I2I4s10I", b"DDS ", 124, 0x81007, h, w, len(untiled), 0, 1,
                          *([0] * 11), 32, 0x4, fcc.encode("ascii"), 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(hdr + untiled)

def extract_all(pkg_path, out_dir):
    with open(pkg_path, "rb") as f:
        data = f.read()

    _, toc_cnt, _, str_off, str_sz = struct.unpack(">5I", data[0x18:0x2C])
    toc = [struct.unpack(">7I", data[0x40 + i * 28 : 0x40 + (i + 1) * 28]) for i in range(toc_cnt)]
    sym_map = {}
    scnt = struct.unpack(">I", data[str_off : str_off + 4])[0]
    for i in range(scnt):
        sid, rel = struct.unpack(">2I", data[str_off + 4 + i * 8 : str_off + 12 + i * 8])
        es = data.find(b"\x00", str_off + rel, str_off + str_sz)
        if es != -1:
            sym_map[sid] = data[str_off + rel : es].decode("ascii", errors="ignore")

    def get_sec_and_desc(sec_idx, desc_idx, decomp=False):
        s_off, s_sz = toc[sec_idx][0], toc[sec_idx][1]
        buf = data[s_off : s_off + s_sz]
        if decomp and buf[0] == 0x78:
            buf = zlib.decompress(buf)
        d_off = toc[desc_idx][0]
        cnt = struct.unpack(">4I", data[d_off : d_off + 16])[2]
        entries = [struct.unpack(">5I", data[d_off + 16 + k * 20 : d_off + 36 + k * 20]) for k in range(cnt)]
        return buf, entries

    print("Incarc sectiunile...", flush=True)
    res_buf, res_blobs = get_sec_and_desc(5, 6, decomp=True)
    strm_buf, strm_blobs = get_sec_and_desc(7, 8, decomp=False)
    meta, ment = get_sec_and_desc(11, 12, decomp=True)

    hdrs_by_meta, strm_groups, res_only = {}, [], []
    for i, (off, sz, tg, u3, u4) in enumerate(ment):
        if tg == 0x00090010 and sz >= 40:
            win = meta[max(0, off - 64) : off]
            gu = struct.unpack(f">{len(win)//4}I", win[: (len(win)//4) * 4])
            sname = next((sym_map[x] for x in reversed(gu) if x in sym_map and "_Surface" in sym_map[x]), f"UNK_{i}")
            u = struct.unpack(">10I", meta[off : off + 40])
            uhd = struct.unpack(">7I", meta[off + 40 : off + 68]) if sz >= 68 else (0, 0, 0, 0, 0, 0, 0)
            hdrs_by_meta[i] = {"name": sname, "fmt": u[2], "w0": u[3], "h0": u[4], "b0": u[8], "w1": uhd[0], "h1": uhd[1], "b1": uhd[5]}
            if sz == 40:
                res_only.append(hdrs_by_meta[i])
        elif tg == 0x00420004:
            vals = struct.unpack(f">{sz//4}I", meta[off : off + sz])
            sl_cnt = vals[3]
            slices = [hdrs_by_meta[i - sl_cnt + s] for s in range(sl_cnt) if (i - sl_cnt + s) in hdrs_by_meta]
            strm_groups.append(slices)

    # 1. RESIDENT: aliniere exacta dupa b0 == bsz in ordine (cu fereastra de siguranta +3)
    b_cur, res_ok = 0, 0
    for h in res_only:
        hit = next((k for k in range(b_cur, min(len(res_blobs), b_cur + 4)) if res_blobs[k][1] == h["b0"]), None)
        if hit is None and h["name"].startswith("Act1_Level1_SkyTex"):
            hit = len(res_blobs) - 1
        if hit is not None:
            boff, bsz, _, _, _ = res_blobs[hit]
            b_cur = hit + 1
            tname = h["name"].replace("_SurfaceResident", "")
            save_dds(os.path.join(out_dir, "resident", f"{tname}.dds"), res_buf[boff : boff + bsz], h["w0"], h["h0"], h["fmt"], "_normal" in tname.lower())
            res_ok += 1
    print(f"Resident extrase: {res_ok}/{len(res_only)}", flush=True)

    # 2. HD STREAMED: toate cele 217 hd_objects + 496 lightmaps_hd
    hd_ok = 0
    for idx, (slices, (boff, bsz, _, _, _)) in enumerate(zip(strm_groups, strm_blobs)):
        raw = strm_buf[boff : boff + bsz]
        if len(raw) >= 2 and raw[0] == 0x78:
            raw = zlib.decompress(raw)
        cursor = 0
        for s_i, h in enumerate(slices):
            tname = h["name"].replace("_SurfaceStreamed", "").replace("_SurfaceBase", "").replace("_SurfaceResident", "")
            sub_dir = "hd_objects" if idx in range(217) else "lightmaps_hd"
            fname = f"{tname}.dds" if len(slices) == 1 else f"{tname}_s{s_i}.dds"
            chunk = raw[cursor : cursor + h["b1"]]
            cursor += h["b1"]
            if len(chunk) == h["b1"]:
                save_dds(os.path.join(out_dir, sub_dir, fname), chunk, h["w1"], h["h1"], h["fmt"], "_normal" in tname.lower())
                hd_ok += 1
    print(f"HD Streamed (obiecte + lightmaps) extrase: {hd_ok}", flush=True)

if __name__ == "__main__":
    extract_all(PKG_FILE, OUT_DIR)
