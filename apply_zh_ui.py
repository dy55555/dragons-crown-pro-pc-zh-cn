#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dragon's Crown Pro PC — 启动器界面简体中文汉化

只改界面文字，不改任何功能
==========================
启动器每条界面文本都以英文字面量编译在 dragons_crown_pro.exe 的 .rdata 里。
本工具只做三件事：

1. 把 .rdata 里的英文界面串就地换成中文（中文比英文短时最安全）；
   少数中文更长的，把中文写进 .rdata 的空闲区，只把引用它的
   `lea reg,[rip+xxx]` 指令改成指向新地址。
2. 界面字体名 Segoe UI → 系统中文字体（否则中文显示为方块）。
3. ImGui 默认字形范围由 Latin 扩到 0x20–0x9FFF（让中文字形被光栅化）。
4. 把游戏内 F1 选项 / F10 金手指菜单用的内嵌字体 DejaVuSans.ttf
   换成随包提供的中文子集 zh-overlay.ttf —— 否则这两个菜单里的
   中文因为没有字形而显示成方块（文字其实早已汉化，只是画不出来）。

**不改**：游戏内语言设置（user/dcp.ini 的 text_language）、金手指、
联机、存档、任何选项默认值与逻辑分支。

用法
----
    python apply_zh_ui.py               # 汉化（自动备份官方原版）
    python apply_zh_ui.py --check       # 只看状态
    python apply_zh_ui.py --restore     # 还原官方原版
    python apply_zh_ui.py --exe PATH    # 指定 exe
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "zh-UI.tsv"
OVERLAY_FONT = HERE / "zh-overlay.ttf"   # F1/F10 菜单用的中文子集字体
BACKUP_SUFFIX = ".zhcn-orig"
FONT_SLOT = b"simhei.ttf"          # 10 字符 + NUL，正好填满 11 字节槽

# exe 内嵌的 DejaVuSans.ttf 特征：sfnt 头 + numTables=0x13 + head 表标签。
# 用「字体头 + 固定长度 + 紧跟 18.0f 立即数」三重校验，避免误伤别处数据。
DEJAVU_SIG = bytes.fromhex("000100000013010000040030")
DEJAVU_LEN = 759676                       # 官方原值（源码 third_party/fonts/DejaVuSans.ttf）
FLOAT_18 = bytes.fromhex("00009041")      # 18.0f，紧跟字体之后（AddFontFromMemoryTTF 的 size 参数）
# 跳过：小写配置键 / 明显是取值而非界面文字
# 源码核对：On/Off 在 v1.6.1 里只作为界面开关标签传给 Ui::Toggle/Segmented，
# 真正的配置键是 kVSyncKey 等常量，取值是 "0"/"1"，所以这两个词可以安全汉化。
# 其余仍按内部取值保护，避免把配置键改写掉。
SKIP_EXACT = {
    "ok", "auto", "yes", "no", "none", "true", "false",
    "xbox", "playstation", "windowed", "fullscreen", "borderless",
    # Home 同时是键盘按键名；导航页名由 PageName 偏移表定点处理
    "home",
    # Saves 只出现在 PageName 偏移表里，通用替换够不到真实引用
    "saves",
}
# 这三个词由锚点/指针定点补丁处理，不能走通用替换（原因见 patch_special 注释）
SKIP_SPECIAL = {"play", "about", "russian"}

# 内部键保护：这些位置的 "Cheats" 是代码拿来比较/分类的键，不是界面文字。
# 血泪教训：把它们也译成「作弊」后，launcher/feature_sites.cpp 的
# `std::string_view(spec.feature) != "Cheats"` 恒成立 → 全部金手指站点被跳过
# → 日志 "cheat set sites: incomplete" → 游戏内金手指全军覆没（按钮变「不可用」）。
# 用整段上下文做锚点而不是写死偏移，exe 升级后只要诊断串结构没大改仍能命中。
# 每条 = (定位锚点, 受保护的英文串)。锚点里须含该英文串。
INTERNAL_KEY_ANCHORS = (
    # --- Cheats: 签名表 SiteSpec.feature / 诊断分类键（改了金手指全废）---
    # v1.4.1 换了这三处的上下文，旧锚点全部失效 → Cheats 被译成「作弊」→ 金手指全废。
    # 新锚点取"紧邻的下一串"做定位，跨版本稳定（下行列出旧锚点供 --check 兼容旧版）。
    (b"\x00Cheats\x00hook: damage\x00", b"Cheats"),              # 键1：紧跟机器码+hook: damage
    (b"\x00Cheats\x00site\x00not in the cheat set", b"Cheats"),  # 键2：紧跟 site + cheat set
    (b"\x00Cheats\x00Voice language\x00", b"Cheats"),            # 键3：v1.4.1 把 Japanese NPC voices 换成 Voice language
    (b"\x00Cheats\x00Japanese NPC voices", b"Cheats"),           # 键3 旧版(v1.4.0)兼容
    (b"\x00Cheats\x00Voice language\x00", b"Voice language"),    # 键3 相邻内部键：Voice language 也是 feature 分类键
    (b"49 89 fe\x00Cheats\x00hook: damage", b"Cheats"),          # 键1 旧版(v1.4.0)兼容
    (b"locators\x00%s\x00Cheats\x00site\x00", b"Cheats"),        # 键2 旧版(v1.4.0)兼容
    # --- 联机连接测试：connection_test.cpp:80 用 label == 这两串判断该显示哪条建议 ---
    (b"\x00Direct connections\x00", b"Direct connections"),
    (b"\x00Router configuration\x00", b"Router configuration"),
)

# 非界面用的同名串保护：通用替换按「前一字节是 NUL」匹配整串，
# 这里再加一层上下文保护，避免把游戏侧同名词改坏。
# 例如 v2.2.0 的 Player 1 既出现在启动器选项标签（0x13e47xx 附近），
# 也出现在 Boss Battle 的默认角色名（src/boss_battle_hook.c 的 "Player 1"），
# 后者不是启动器界面，不能改。
EXTRA_SKIP_ANCHORS = (
    (b"\x00Player 1\x00the game's online prompt cannot run here\x00", b"Player 1"),
)

# 定点补丁：(英文锚点, 汉化后锚点, 目标串在英文锚点内的偏移, 英文原文, 中文译文)
# 用整段上下文做锚点，而不是写死文件偏移 —— 这样 exe 升级后只要界面结构没大改，
# 锚点仍能命中，一键汉化可跨版本复用。
# 两份锚点供 --check 精确判断：只看目标词是否落地，不会因别处出现同字而误报。
SPECIAL_ANCHORS = (
    # About 5 字符槽装不下 6 字节的「关于」，但紧邻的下一个字节本来就是 NUL，可借 1 字节
    (b"Bug Report\x00About\x00", "反馈".encode() + b"\x00" * 5 + "关于".encode(),
     11, "About", "关于"),
    # 语言显示名：小写 russian 是内部键（绝不能动），紧跟的才是显示名
    (b"russian\x00Russian\x00", b"russian\x00" + "俄语".encode(), 8, "Russian", "俄语"),
    # v2.2.0 手柄分配提示：前面紧跟 int 常量 0xffffffff 而不是 NUL，
    # 通用替换按「前一字节是 NUL」定位不到，只能按上下文锚点定点写。
    (b"\xff\xff\xff\xffThe list of saved assignments is full. Forget the ones that are not connected first.\x00",
     b"\xff\xff\xff\xff" + "已存分配已满，请先忘记未连接手柄的分配。".encode(),
     4, "The list of saved assignments is full. Forget the ones that are not connected first.",
     "已存分配已满，请先忘记未连接手柄的分配。"),
)

# 源码 PageName() 的返回值不是直接 lea，而是一张 int32 相对偏移表：
#     lea rcx,[rip+table]; movsxd rax,[rcx+idx*4]; add rax,rcx; ret
# 所以 Home/Saves/Play 没有普通 lea 引用。改表项指向新字符串才是正解，
# 不用再借相邻 NUL 写单字。索引按 options.cpp 的 switch 顺序排列。
NAV_TABLE_JOBS = (
    (0, "Play", "开玩"),
    (11, "Saves", "存档"),
    (12, "Home", "主页"),
)
# 底部大按钮 PLAY 有两处 lea 引用，走迁移改写后可以写完整中文。
PLAY_BUTTON_ZH = "开始游戏"


# --------------------------------------------------------------------------- PE
class PE:
    def __init__(self, data: bytes):
        self.data = data
        e = struct.unpack_from("<I", data, 0x3C)[0]
        if data[e:e + 4] != b"PE\0\0":
            raise ValueError("不是有效的 PE 文件")
        nsec = struct.unpack_from("<H", data, e + 6)[0]
        optsz = struct.unpack_from("<H", data, e + 20)[0]
        opt = e + 24
        self.image_base = struct.unpack_from("<Q", data, opt + 24)[0]
        sec = opt + optsz
        self.secs = []
        for i in range(nsec):
            o = sec + i * 40
            name = data[o:o + 8].rstrip(b"\0").decode("latin-1")
            vsz, va, rsz, ra = struct.unpack_from("<IIII", data, o + 8)
            self.secs.append((name, va, vsz, ra, rsz))

    def sec(self, name):
        for s in self.secs:
            if s[0] == name:
                return s
        raise KeyError(name)

    def off2rva(self, off):
        for n, va, vsz, ra, rsz in self.secs:
            if ra <= off < ra + rsz:
                return va + (off - ra)
        return None

    def rva2off(self, rva):
        for n, va, vsz, ra, rsz in self.secs:
            if va <= rva < va + max(vsz, rsz):
                return ra + (rva - va)
        return None


def internal_key_spans(data: bytes) -> set[int]:
    """返回「内部键」字节串的起始偏移集合，这些位置禁止汉化。

    目前是针对 Cheats 的三处：源码把它们当比较键 / 诊断分类键，
    一旦译成中文，金手指签名的按 feature 筛选就会全部落空。
    """
    spans: set[int] = set()
    for anchor, word in INTERNAL_KEY_ANCHORS:
        wb = word.encode() if isinstance(word, str) else word
        word_off = anchor.find(wb)
        if word_off < 0:
            continue
        i = 0
        while True:
            i = data.find(anchor, i)
            if i < 0:
                break
            spans.add(i + word_off)
            i += 1
    return spans


def extra_skip_spans(data: bytes) -> set[int]:
    """返回非启动器界面、不能汉化的同名串位置（见 EXTRA_SKIP_ANCHORS）。"""
    spans: set[int] = set()
    for anchor, word in EXTRA_SKIP_ANCHORS:
        wb = word.encode() if isinstance(word, str) else word
        word_off = anchor.find(wb)
        if word_off < 0:
            continue
        i = 0
        while True:
            i = data.find(anchor, i)
            if i < 0:
                break
            spans.add(i + word_off)
            i += 1
    return spans


def unescape(s: str) -> str:
    """译文表用 \\s / \\n / \\t / \\\\ 表示空格等，这里还原成真实字符。"""
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            c = s[i + 1]
            out.append({"s": " ", "n": "\n", "t": "\t", "\\": "\\"}.get(c, "\\" + c))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def load_table() -> dict[str, str]:
    table = {}
    if not TABLE.exists():
        raise SystemExit(f"找不到译文表：{TABLE}")
    for line in TABLE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition("\t")
        if k:
            table[unescape(k)] = unescape(v)
    return table


# --------------------------------------------------------------- 引用索引
def build_lea_index(pe: PE) -> dict[int, list[tuple[int, int]]]:
    """扫描 .text，收集所有 `lea reg,[rip+disp32]`：目标rva -> [(指令rva, disp文件偏移)]"""
    t = pe.sec(".text")
    tva, tra, rsz = t[1], t[3], t[4]
    code = pe.data[tra:tra + rsz]
    idx: dict[int, list[tuple[int, int]]] = {}
    n = len(code) - 7
    i = 0
    while i < n:
        b0 = code[i]
        if 0x40 <= b0 <= 0x4F and code[i + 1] == 0x8D:
            modrm = code[i + 2]
            if modrm & 0xC7 == 0x05:          # mod=00, rm=101 → RIP 相对
                disp = struct.unpack_from("<i", code, i + 3)[0]
                tgt = tva + i + 7 + disp
                idx.setdefault(tgt, []).append((tva + i, tra + i + 3))
                i += 7
                continue
        i += 1
    return idx


# ------------------------------------------------------- PageName 偏移表
def _page_table_looks_right(pe: PE, data: bytes, table_off: int, table_rva: int) -> bool:
    """校验表项 0/11/12 确实指向 Play/Saves/Home（英文或已汉化都算）。"""
    for idx, en, zh in NAV_TABLE_JOBS:
        entry_off = table_off + 4 * idx
        if entry_off + 4 > len(data):
            return False
        disp = struct.unpack_from("<i", data, entry_off)[0]
        target_off = pe.rva2off(table_rva + disp)
        if target_off is None:
            return False
        raw = data[target_off:target_off + 24]
        if not (raw.startswith(en.encode() + b"\0") or raw.startswith(zh.encode() + b"\0")):
            return False
    return True


def find_page_name_table(pe: PE, data: bytes):
    """定位 options.cpp::PageName() 用的 int32 相对偏移表。

    反汇编特征（v1.6.1）：
        cmp ecx,0dh
        ja  default
        mov eax,ecx
        lea rcx,[rip+table]
        movsxd rax,dword ptr [rcx+rax*4]
        add rax,rcx
        ret
    只认这组特征，避免撞上 exe 里别的「lea + movsxd + add + ret」。
    返回 (表文件偏移, 表RVA)；找不到返回 None。
    """
    _n, tva, _vsz, tra, trsz = pe.sec(".text")
    code = pe.data[tra:tra + trsz]
    head = b"\x48\x8d\x0d"                    # lea rcx,[rip+disp32]
    tail = b"\x48\x63\x04\x81\x48\x01\xc8\xc3"  # movsxd/add/ret
    i = 7
    while i + 15 <= len(code):
        if (code[i:i + 3] == head and code[i + 7:i + 15] == tail
                and code[i - 7:i - 4] == b"\x83\xf9\x0d"   # cmp ecx,0dh
                and code[i - 4] == 0x77                   # ja short
                and code[i - 2:i] == b"\x89\xc8"):         # mov eax,ecx
            disp = struct.unpack_from("<i", code, i + 3)[0]
            table_rva = tva + i + 7 + disp
            off = pe.rva2off(table_rva)
            if off is not None and _page_table_looks_right(pe, data, off, table_rva):
                return off, table_rva
            i += 15
            continue
        i += 1
    return None


def build_page_table_jobs(pe: PE, data: bytes):
    """给 Home/Saves/Play 生成「迁移字符串 + 改表项」任务。

    返回 [(英文, 中文bytes, [("table", 表项文件偏移, 表基址RVA)]), ...]
    只接收仍是英文原文的表项，避免重复应用。
    """
    found = find_page_name_table(pe, data)
    if not found:
        return []
    table_off, table_rva = found
    jobs = []
    for idx, en, zh in NAV_TABLE_JOBS:
        entry_off = table_off + 4 * idx
        if entry_off + 4 > len(data):
            continue
        disp = struct.unpack_from("<i", data, entry_off)[0]
        target_rva = table_rva + disp
        target_off = pe.rva2off(target_rva)
        if target_off is None:
            continue
        if data[target_off:target_off + len(en) + 1] != en.encode() + b"\0":
            continue
        jobs.append((en, zh.encode(), [("table", entry_off, table_rva)]))
    return jobs


def build_play_button_jobs(pe: PE, data: bytes, lea_idx):
    """底部大按钮 PLAY：锚定 INSTALL GAME，改两处 lea 引用。"""
    rdra = pe.sec(".rdata")[3]
    rd_end = rdra + pe.sec(".rdata")[4]
    anchor = b"PLAY\x00INSTALL GAME\x00"
    i = data.find(anchor, rdra, rd_end)
    if i < 0:
        return []
    refs = []
    for lea_rva, disp_off in lea_idx.get(pe.off2rva(i), []):
        refs.append(("lea_disp", disp_off, lea_rva))
    if not refs:
        return []
    return [("PLAY", PLAY_BUTTON_ZH.encode(), refs)]


# --------------------------------------------------------------- 空闲区
def _textual(blob: bytes) -> bool:
    return all(c == 0 or c in (9, 10, 13) or 32 <= c < 127 for c in blob)


def find_hole(pe: PE, need: int):
    name, va, vsz, ra, rsz = pe.sec(".rdata")
    end = ra + rsz
    best = None
    i = ra
    while i < end:
        if pe.data[i] == 0:
            j = i
            while j < end and pe.data[j] == 0:
                j += 1
            ln = j - i
            if ln >= need and _textual(pe.data[max(ra, i - 16):i]) and \
               _textual(pe.data[j:min(end, j + 16)]):
                if best is None or ln > best[2]:
                    best = (va + (i - ra), va + (j - ra), ln)
            i = j
        else:
            i += 1
    if not best:
        raise SystemExit("在 .rdata 中找不到足够的空闲空间")
    return best


# --------------------------------------------------------------- 字体
# 字体名在 exe 里有两套，必须都换掉：
#   .text  —— `movabs rax, "segoeui."` + `mov [..], ".ttf"`，启动器界面用
#   .rdata —— 独立的 "segoeui.ttf" 等字符串，游戏内按 F1 呼出的覆盖菜单用
# 只改前者的话，游戏内菜单仍是真 Segoe UI（没有中文字形），整屏方块。
FONT_NAMES = (b"segoeui.ttf", b"seguisb.ttf", b"segoeuib.ttf")


def patch_fonts(buf: bytearray):
    nums = patch_font_inline(buf)
    lits = patch_font_literals(buf)
    changed = []
    if nums:
        changed.append(f"内联 {nums} 处")
    if lits:
        changed.append(f"字面量 {lits} 处")
    return changed


def patch_font_inline(buf: bytearray) -> int:
    """改 .text 里 movabs 立即数形式的字体名"""
    n = 0
    for orig in (b"segoeui.", b"seguisb.", b"segoeuib"):
        needle = b"\x48\xb8" + orig
        i = buf.find(needle)
        if i < 0:
            continue
        buf[i + 2:i + 10] = FONT_SLOT[:8]
        j = buf.find(b"\x2e\x74\x74\x66", i + 10, i + 40)
        if j < 0:
            continue
        disp8 = buf[j - 1]
        buf[j:j + 4] = b"ttf\0" if disp8 == 7 else b"tf\0\0"
        n += 1
    return n


def patch_font_literals(buf: bytearray) -> int:
    """改 .rdata 里独立存放的字体名字符串（游戏内覆盖菜单用）"""
    n = 0
    for orig in FONT_NAMES:
        i = 0
        while True:
            i = buf.find(orig + b"\0", i)
            if i < 0:
                break
            if i == 0 or buf[i - 1] == 0:
                buf[i:i + len(orig)] = FONT_SLOT[:len(orig)].ljust(len(orig), b"\0")
                n += 1
            i += 1
    return n


def patch_glyph_range(buf: bytearray, pe: PE):
    """ImGui GetGlyphRangesDefault 的 {0x20,0xFF,0} → {0x20,0x9FFF,0}

    这是 u16 数组：低界 0x20、高界 0xFF、结尾 0。高界是小端 u16，必须整体
    写成 0x9FFF（字节 FF 9F）。曾误写成只改一个字节 9F，得到高界 0x009F，
    中文字形不在范围内 → F1 菜单全是菱形缺字符。
    """
    name, va, vsz, ra, rsz = pe.sec(".rdata")
    i = buf.find(b"\x20\x00\xff\x00\x00\x00", ra, ra + rsz)
    if i < 0:
        return False
    struct.pack_into("<H", buf, i + 2, 0x9FFF)
    return True


def patch_overlay_font(buf: bytearray) -> bool:
    """把 F1/F10 菜单的内嵌字体 DejaVuSans.ttf 换成中文子集。

    源码 gpu/shim/dcp_overlay.cpp 用 asm .incbin 把 DejaVuSans.ttf 原样
    嵌进 exe，再 AddFontFromMemoryTTF 加载。这个字体只有拉丁/西里尔字形，
    菜单里的中文自然画成方块。这里就地把它替换成 zh-overlay.ttf（含全部
    译文汉字 + ASCII），补零到原长度，不动任何指针和偏移。

    三重校验确保只改这一处：字体头签名 + 原长度 + 紧随其后的 18.0f。
    已替换过则直接返回 True（幂等）。
    """
    i = buf.find(DEJAVU_SIG)
    if i < 0:
        return False
    # 已汉化：该位置现在应是我们的中文字体头，不再是 DejaVu 签名
    # （函数只在原版数据上调用，这里保留分支以防重复应用）
    end = i + DEJAVU_LEN
    if end + 4 > len(buf):
        return False
    if buf[end:end + 4] != FLOAT_18:
        # 长度不符说明 exe 版本不同，拒绝盲改
        return False
    if not OVERLAY_FONT.exists():
        raise SystemExit(f"找不到 F1/F10 菜单字体资源：{OVERLAY_FONT}")
    font = OVERLAY_FONT.read_bytes()
    if len(font) > DEJAVU_LEN:
        raise SystemExit(f"中文字体 {len(font)} 字节 > 原字体 {DEJAVU_LEN} 字节，无法就地替换")
    buf[i:end] = font + b"\0" * (DEJAVU_LEN - len(font))
    return True


def overlay_font_is_original(data: bytes) -> bool:
    """原版 DejaVu 字体是否还在（签名 + 长度 + 18.0f 三重校验）。

    换成中文子集后 DejaVu 签名消失，此函数返回 False。
    不依赖具体中文字体签名 —— 以后重做子集 / 换字体源也照样判定。
    """
    i = data.find(DEJAVU_SIG)
    return i >= 0 and i + DEJAVU_LEN + 4 <= len(data) and data[i + DEJAVU_LEN:i + DEJAVU_LEN + 4] == FLOAT_18


def overlay_font_state(data: bytes) -> str:
    """返回 F1/F10 字体状态描述。"""
    if overlay_font_is_original(data):
        return "DejaVuSans 原版 → F1/F10 中文会显示方块"
    # 已替换：DejaVu 签名消失，但字体槽位后仍应紧跟 18.0f。
    # 槽位起点 = 18.0f 位置 - DEJAVU_LEN；逐个候选校验其 sfnt 头，避免撞到别处的 18.0f。
    pos = 0
    while True:
        pos = data.find(FLOAT_18, pos)
        if pos < 0:
            break
        start = pos - DEJAVU_LEN
        if start >= 0 and data[start:start + 4] == b"\x00\x01\x00\x00":
            return "中文子集 zh-overlay.ttf → F1/F10 中文可显示（含 ‹ › 箭头）"
        pos += 1
    return "未知（exe 结构可能已变）"


# --------------------------------------------------------------- 代码拼接串
# 少数界面文字不是整串放在 .rdata，而是「.rdata 里的前缀 + 代码里的 8 字节立即数」
# 在运行时拼出来的。例如：
#     movups xmm0, [rd + 0]        ; 拷贝前 16 字节
#     movups xmm0, [rd + 16]       ; 再拷 16 字节
#     movabs rcx, "playing."       ; 最后 8 字节来自指令立即数
#     mov    [rax + 0x1f], rcx     ; 写到偏移 31
#     mov    byte [rax + 0x27], 0  ; 结尾
# 这种串如果写满全长，第 31 字节起会被立即数盖掉，界面上就会出现半个汉字
# （"检查游戏文件并开始游" + 乱码 + "aying."）。所以要先算出上限，写不进去就跳过。
SSE_RIP_LOADS = (
    b"\x0f\x10\x05",        # movups xmm, [rip+d]
    b"\x0f\x28\x05",        # movaps xmm, [rip+d]
    b"\x0f\x6f\x05",        # movdqa/movdqu xmm, [rip+d]（带 66/F3/F2 前缀）
    b"\x66\x0f\x6f\x05",
    b"\xf3\x0f\x6f\x05",
    b"\xf2\x0f\x6f\x05",
)


def bulk_copy_sites(pe: PE) -> dict[int, list[int]]:
    """目标rva -> [代码rva]，表示这些代码把该地址起的 16 字节当常量整块拷走"""
    _n, tva, _vs, tra, trsz = pe.sec(".text")
    code = pe.data[tra:tra + trsz]
    sites: dict[int, list[int]] = {}
    for pat in SSE_RIP_LOADS:
        start = 0
        while True:
            i = code.find(pat, start)
            if i < 0:
                break
            dpos = i + len(pat)          # modrm 之后就是 disp32
            if dpos + 4 <= len(code):
                disp = struct.unpack_from("<i", code, dpos)[0]
                tgt = tva + i + len(pat) + 4 + disp
                sites.setdefault(tgt, []).append(tva + i)
            start = i + 1
    return sites


def inline_tail_caps(pe: PE, jobs, sites) -> dict[str, list[tuple[int, int]]]:
    """找出「由代码拼装」的字符串副本位置。

    返回 {英文原文: [(该副本文件偏移, 安全上限, 立即数文件偏移), ...]}。
    上限 = 该副本前多少字节真正来自 .rdata，其余由代码里的 8 字节立即数补上。

    ★ 关键：必须按「副本位置」分别记录。同一个词在 exe 里常有多份副本，
    只有个别副本是拼接的，其余是完整串。若把拼接头套到所有副本，就会把
    完整串也写残（如 "无边框全" + 残留 "llscreen"）。这是曾经的 bug。
    """
    _n, tva, _vs, tra, trsz = pe.sec(".text")
    code = pe.data[tra:tra + trsz]
    caps: dict[str, list[tuple[int, int, int]]] = {}
    for en, eb, _zb, pos in jobs:
        for off in pos:
            rva = pe.off2rva(off)
            for site in sites.get(rva, ()):
                w0 = site - tva          # 代码点在 .text 里的下标
                window = code[w0:w0 + 128]
                found = False
                for j in range(len(window) - 10):
                    if window[j] != 0x48 or not (0xB8 <= window[j + 1] <= 0xBF):
                        continue
                    imm = window[j + 2:j + 10]
                    k = eb.find(imm, 1)
                    while k > 0:
                        if k <= len(eb) - 8:
                            imm_off = tra + w0 + j + 2
                            caps.setdefault(en, []).append((off, k, imm_off))
                            found = True
                        k = eb.find(imm, k + 1)
                if found:
                    break
    return caps


# --------------------------------------------------------------- 导入名保护
def import_name_spans(pe: PE) -> list[tuple[int, int]]:
    """导入表里所有 DLL 名/函数名在文件中的 (偏移, 长度)。

    这些名字也是 .rdata 里的普通 C 串，一旦被换成中文，Windows 加载器会以
    STATUS_ENTRYPOINT_NOT_FOUND(0xC0000139) 直接拒绝启动。打完补丁后逐条比对，
    有任何一条变了就整批作废。
    """
    d = pe.data
    e = struct.unpack_from("<I", d, 0x3C)[0]
    opt = e + 24
    imp_rva = struct.unpack_from("<I", d, opt + 112 + 8)[0]
    if not imp_rva:
        return []
    off = pe.rva2off(imp_rva)
    if off is None:
        return []
    spans = []
    k = 0
    while True:
        desc = d[off + k * 20: off + k * 20 + 20]
        if len(desc) < 20 or desc == b"\0" * 20:
            break
        oft, _ts, _fc, name_rva, ft = struct.unpack("<IIIII", desc)
        for rva in (name_rva,):
            o = pe.rva2off(rva)
            if o is not None:
                spans.append((o, d.find(b"\0", o) - o))
        thunk = oft or ft
        to = pe.rva2off(thunk)
        if to is not None:
            n = 0
            while True:
                v = struct.unpack_from("<Q", d, to + n * 8)[0]
                if v == 0:
                    break
                if not (v >> 63):
                    o = pe.rva2off(v & 0xFFFFFFFF)
                    if o is not None:
                        spans.append((o + 2, d.find(b"\0", o + 2) - (o + 2)))
                n += 1
        k += 1
    return spans


# --------------------------------------------------------------- 定点补丁
def patch_special(buf: bytearray, pe: PE) -> list[tuple[str, int]]:
    """处理通用替换覆盖不到的少数界面词。

    这两处都是「定长槽 + 紧邻 NUL」结构，直接就地写，绝不移动任何字节：
      1. About   —— 译文 6 字节比原文 5 字节长，通用规则会走迁移分支，
                    但导航块没有 lea 引用，迁移后 UI 仍读旧地址。实际槽后
                    紧邻一个空闲 NUL，借来即可，不移动任何东西。
      2. Russian —— 表里原先没有；小写 russian 是内部语言键不能改，
                    只改紧跟其后的显示名。

    Home/Saves/Play 已改走 PageName 偏移表，底部 PLAY 走 lea 迁移，不再借字节。
    返回 [(英文, 命中处数), ...] 便于输出。
    """
    _n, _va, _vsz, ra, rsz = pe.sec(".rdata")
    end = ra + rsz
    done = []
    for anchor, _zh_anchor, disp, en, zh in SPECIAL_ANCHORS:
        zb = zh.encode()
        hit = 0
        i = ra
        while True:
            i = buf.find(anchor, i, end)
            if i < 0:
                break
            p = i + disp                      # 目标串起点
            slot = len(en) + 1                # 原英文 + NUL 的槽长
            need = len(zb) + 1                # 中文 + NUL
            # 中文比槽长时，借用紧邻的 NUL；若紧邻不是 NUL 则放弃，避免踩坏下一个串
            if need > slot:
                extra = need - slot
                if any(buf[p + slot + k] != 0 for k in range(extra)):
                    i += 1
                    continue
            # 译文比原文短时把原英文槽剩余字节清零，避免残留旧英文 /
            # 干扰 --check 对锚点的判断
            keep = max(slot, need)
            buf[p:p + keep] = b"\0" * keep
            buf[p:p + need] = zb + b"\0"
            hit += 1
            i += len(anchor)
        if hit:
            done.append((en, hit))
    return done


# --------------------------------------------------------------- 状态检查
def page_table_state(pe: PE, data: bytes):
    """读 PageName 偏移表，返回 [(英文, 期望中文, 状态), ...]。"""
    found = find_page_name_table(pe, data)
    if not found:
        return []
    table_off, table_rva = found
    out = []
    for idx, en, zh in NAV_TABLE_JOBS:
        entry_off = table_off + 4 * idx
        if entry_off + 4 > len(data):
            continue
        disp = struct.unpack_from("<i", data, entry_off)[0]
        target_off = pe.rva2off(table_rva + disp)
        if target_off is None:
            continue
        actual = data[target_off:target_off + 32].split(b"\0", 1)[0].decode("utf-8", "replace")
        if actual == zh:
            state = f"已汉化（{zh}）"
        elif actual == en:
            state = "未汉化"
        else:
            state = f"异常：{actual!r}"
        out.append((en, zh, state))
    return out


def play_button_state(pe: PE, data: bytes, lea_idx) -> str:
    """检查底部 PLAY 按钮的两处 lea 是否指向「开始游戏」。"""
    rdra = pe.sec(".rdata")[3]
    rd_end = rdra + pe.sec(".rdata")[4]
    want = PLAY_BUTTON_ZH.encode() + b"\0"

    # 补丁后 lea 已指向新串：先找中文串的引用。
    i = rdra
    while True:
        i = data.find(want, i, rd_end)
        if i < 0:
            break
        refs = lea_idx.get(pe.off2rva(i), [])
        if refs:
            return f"已汉化（{PLAY_BUTTON_ZH}，{len(refs)} 处 lea）"
        i += 1

    # 未补丁时 lea 仍指向 PLAY；用它判断「未汉化」并给出异常细节。
    off = -1
    for suffix in (b"INSTALL GAME\x00", "安装游戏".encode() + b"\0"):
        off = data.find(b"PLAY\x00" + suffix, rdra, rd_end)
        if off >= 0:
            break
    if off < 0:
        return "未找到 PLAY 按钮"
    refs = lea_idx.get(pe.off2rva(off), [])
    if not refs:
        return "未找到 lea 引用"
    seen = []
    for lea_rva, disp_off in refs:
        if disp_off + 4 > len(data):
            continue
        disp = struct.unpack_from("<i", data, disp_off)[0]
        target_off = pe.rva2off(lea_rva + 7 + disp)
        actual = data[target_off:target_off + 32].split(b"\0", 1)[0] if target_off is not None else b""
        seen.append(actual.decode("utf-8", "replace"))
    if all(s == "PLAY" for s in seen):
        return "未汉化"
    return f"异常：{seen}"


def is_patched(data: bytes) -> bool:
    """完整汉化 = 启动器字体已换 + F1/F10 内嵌字体也已换。

    只有启动器字体换了、F1/F10 字体还是 DejaVu 的，是旧版汉化，
    返回 False 让流程补上字体补丁（其余步骤天然幂等，重复无害）。
    """
    launcher_done = b"simhei.t" in data
    overlay_done = not overlay_font_is_original(data)
    return launcher_done and overlay_done


def do_check(exe: Path, orig: Path, data: bytes, rdra: int, rd_end: int,
             patched: bool, table) -> int:
    same_as_orig = orig.exists() and data == orig.read_bytes()
    print(f"exe        : {exe}")
    print(f"SHA-256    : {sha256(data)}")
    print(f"原版备份   : {orig.name if orig.exists() else '（不存在，首次汉化时会自动生成）'}")
    print()
    if same_as_orig:
        print("当前状态   : 官方原版（未汉化）")
    elif patched:
        print("当前状态   : 已汉化")
    else:
        print("当前状态   : 未知（既不是原版备份，也不像汉化版）")

    print(f"字体名     : simhei {data.count(b'simhei.t')} 处，"
          f"Segoe UI 残留 {data.count(b'segoeui.')} 处")
    rng = "0x20–0xFF（未扩展，中文会是方块）"
    if data.find(b"\x20\x00\xff\x9f\x00\x00", rdra, rd_end) >= 0:
        rng = "0x20–0x9FFF（已扩展）"
    elif data.find(b"\x20\x00\x9f\x00\x00\x00", rdra, rd_end) >= 0:
        rng = "0x20–0x9F（改错了！高界只写了单字节，中文仍是方块）"
    print(f"字形范围   : {rng}")
    print(f"F1/F10 字体: {overlay_font_state(data)}")
    # 内部键：这些位置必须保持英文，一旦变成中文功能就坏
    kept = 0
    for anchor, word in INTERNAL_KEY_ANCHORS:
        wb = word.encode() if isinstance(word, str) else word
        wo = anchor.find(wb)
        if wo < 0:
            continue
        i = 0
        while True:
            i = data.find(anchor, i)
            if i < 0:
                break
            if data[i + wo:i + wo + len(wb)] == wb:
                kept += 1
            i += 1
    print(f"内部键保护 : {kept} 处保持英文（Cheats×3 / 联机诊断×2；被改会导致金手指失效）")
    # 定点补丁：导航三词查 PageName 偏移表，底部 PLAY 查 lea，其余查锚点
    pe = PE(data)
    _n, _va, _vsz, rdra, rdrsz = pe.sec(".rdata")
    end = rdra + rdrsz
    nav = page_table_state(pe, data)
    if nav:
        for en, _zh, state in nav:
            print(f"定点 {en:<8}: {state}")
    else:
        print("定点 Home/Saves/Play: 未找到 PageName 偏移表（旧版 exe 结构）")
    print(f"定点 {'PLAY':<8}: {play_button_state(pe, data, build_lea_index(pe))}")
    special_by_word = {}
    for anchor, zh_anchor, disp, en, zh in SPECIAL_ANCHORS:
        g = special_by_word.setdefault(en, {"en": [], "zh": []})
        g["en"].append(anchor)
        g["zh"].append(zh_anchor)
    for en, g in special_by_word.items():
        if any(data.find(a, rdra, end) >= 0 for a in g["en"]):
            state = "未汉化"
        elif any(data.find(a, rdra, end) >= 0 for a in g["zh"]):
            state = "已汉化"
        else:
            state = "（两者都找不到，界面结构可能已变）"
        print(f"定点 {en:<8}: {state}")
    print()
    if patched and data.count(b"segoeui.") > 0:
        print("提醒：还有 Segoe UI 字体名没换掉，启动器界面会是方块。")
    elif patched:
        print("启动器界面字体已换好。")
    print()
    if overlay_font_is_original(data):
        print("提醒：F1 选项 / F10 金手指菜单的内嵌字体还没换，")
        print("      这两个菜单里的中文会显示成方块。请重跑一次一键汉化。")
    else:
        print("F1 选项 / F10 金手指菜单的中文也已能正常显示。")
    return 0


# --------------------------------------------------------------- 主流程
def do_apply(exe: Path, restore: bool, check: bool):
    orig = exe.with_name(exe.name + BACKUP_SUFFIX)
    if restore:
        if not orig.exists():
            raise SystemExit(f"找不到官方原版备份：{orig}")
        shutil.copy2(orig, exe)
        print(f"已还原官方原版 → {exe}")
        print("SHA-256:", sha256(exe))
        return 0

    data = exe.read_bytes()
    pe = PE(data)
    table = load_table()
    lea_idx = build_lea_index(pe)
    rdn, rdva, rdvsz, rdra, rdrsz = pe.sec(".rdata")
    rd_end = ra_end = rdra + rdrsz
    patched = is_patched(data)
    if check:
        return do_check(exe, orig, data, rdra, ra_end, patched, table)
    if patched:
        print("这个 exe 已经是汉化版，无需重复应用。")
        print("要换回官方原版请用 --restore；官方升级覆盖后直接重跑即可。")
        print("SHA-256:", sha256(exe))
        return 0

    # 内部键位置：这些是本该保持英文的比较键/诊断键，全表统一跳过
    protected = internal_key_spans(data)
    if protected:
        print(f"内部键保护 : {len(protected)} 处（如 Cheats 签名筛选键，防止金手指失效）")
    # 非界面同名串（例如 Boss Battle 的默认角色名 "Player 1"）同样跳过
    protected |= extra_skip_spans(data)

    # 逐条收集：字符串副本位置
    jobs = []
    for en, zh in table.items():
        if en.lower() in SKIP_EXACT or en.lower() in SKIP_SPECIAL:
            continue
        eb, zb = en.encode(), zh.encode()
        pos = []
        i = rdra
        while True:
            i = data.find(eb + b"\0", i, rd_end)
            if i < 0:
                break
            # 只认真正的字符串起点：前一个字节必须是 NUL。
            # 否则会撞进更长的串内部，例如导入名 SDL_Quit 里的 Quit、
            # 或 "Cheats: disabled for Online Play" 里的 Play，改坏后 exe 直接加载失败。
            if (i == rdra or data[i - 1] == 0) and i not in protected:
                pos.append(i)
            i += 1
        if pos:
            jobs.append((en, eb, zb, pos))

    buf = bytearray(data)

    # 0) 定点补丁：三处通用规则处理不了的词（Play / About / Russian）
    special = patch_special(buf, pe)

    # 1) 就地替换；代码拼装的串连立即数一起改
    caps = inline_tail_caps(pe, jobs, bulk_copy_sites(pe))
    n_inplace = 0
    n_tail = 0
    need_reloc = []
    skipped = []
    for en, eb, zb, pos in jobs:
        # 按副本位置分离：只有真正被代码拼装的副本才用分段写法，
        # 其余副本是完整串，直接整段写，绝不能套用拼接头。
        pairs = caps.get(en) or []          # [(pos, cap, imm_off), ...]
        tail_by_pos: dict[int, tuple[int, int]] = {}
        for poff, cap, imm_off in pairs:
            tail_by_pos.setdefault(poff, (cap, imm_off))

        plain_pos = [p for p in pos if p not in tail_by_pos]
        total = len(eb) + 1

        # --- 普通副本：整段写，超长则走迁移 ---
        for off in plain_pos:
            if len(zb) <= len(eb):
                buf[off:off + len(zb)] = zb
                buf[off + len(zb):off + total] = b"\0" * (total - len(zb))
                n_inplace += 1
            else:
                need_reloc.append((en, zb, [("lea_src", off, None)]))

        # --- 拼接副本：逐位置按各自的 cap 处理 ---
        for off, (cap, imm_off) in tail_by_pos.items():
            if len(zb) < cap:
                # 中文短于前缀槽：整段写进 .rdata，立即数清掉（避免残留英文尾巴）
                buf[off:off + len(zb)] = zb
                buf[off + len(zb):off + total] = b"\0" * (total - len(zb))
                buf[imm_off:imm_off + 8] = b"\0" * 8
                n_inplace += 1
            elif len(zb) <= cap + 8 and cap >= 8 and len(eb) <= cap + 8:
                # 「前缀 + 立即数」两段：前 cap 字节写 .rdata，剩余写立即数
                payload = zb[cap:].ljust(8, b"\0")[:8]
                buf[off:off + cap] = zb[:cap]
                buf[cap + off:off + total] = b"\0" * (total - cap)
                buf[imm_off:imm_off + 8] = payload
                n_inplace += 1
                n_tail += 1
            else:
                # 放不下：保留英文原串，不动立即数（宁可不译，也不写残）
                skipped.append((en, zb, cap, "超出拼接槽"))
            # 通用保险：无论走哪条分支，中文末尾到原串末尾一律清零。
            # 若 cap 是误判（该副本其实是完整串），这一步能抹掉任何残留英文半截。
            tail = off + min(len(zb), total)
            if tail < off + total:
                buf[tail:off + total] = b"\0" * (off + total - tail)

    # 2) 超长的写入空闲区 + 改引用
    # 导航三词走 PageName 偏移表；底部 PLAY 走 lea；其余长文本走普通 lea 索引。
    nav_jobs = build_page_table_jobs(pe, data)
    play_jobs = build_play_button_jobs(pe, data, lea_idx)
    need_reloc.extend(nav_jobs)
    need_reloc.extend(play_jobs)
    special += [(en, len(refs)) for en, _zb, refs in nav_jobs + play_jobs]

    total_need = sum(len(zb) + 1 for _e, zb, _refs in need_reloc)
    n_reloc = 0
    if need_reloc:
        hole_va, hole_end, hole_len = find_hole(pe, total_need)
        if hole_len < total_need:
            raise SystemExit("空闲区不足")
        base_off = pe.rva2off(hole_va)
        cur = base_off
        for en, zb, refs in need_reloc:
            buf[cur:cur + len(zb)] = zb
            buf[cur + len(zb)] = 0
            new_rva = pe.off2rva(cur)
            cur += len(zb) + 1
            for kind, off, aux in refs:
                if kind == "lea_src":
                    rva = pe.off2rva(off)
                    for lea_rva, disp_off in lea_idx.get(rva, []):
                        d = new_rva - (lea_rva + 7)
                        buf[disp_off:disp_off + 4] = struct.pack("<i", d)
                        n_reloc += 1
                elif kind == "table":
                    # PageName: return table_base + int32_offset
                    buf[off:off + 4] = struct.pack("<i", new_rva - aux)
                    n_reloc += 1
                elif kind == "lea_disp":
                    # lea reg,[rip+disp32]：disp 相对下一条指令
                    buf[off:off + 4] = struct.pack("<i", new_rva - (aux + 7))
                    n_reloc += 1

    # 3) 字体与字形范围（启动器字体 + F1/F10 内嵌字体 + 字形范围）
    fonts = patch_fonts(buf)
    glyph = patch_glyph_range(buf, pe)
    overlay = patch_overlay_font(buf)

    # 4) 保险：导入名一个字节都不许变
    broken = [(o, data[o:o + n], bytes(buf[o:o + n]))
              for o, n in import_name_spans(pe)
              if n > 0 and buf[o:o + n] != data[o:o + n]]
    if broken:
        for o, a, b in broken[:10]:
            print(f"  导入名被误改 @{o:#x}: {a!r} -> {b!r}", file=sys.stderr)
        raise SystemExit(f"中止：{len(broken)} 个导入名会被改坏，exe 将无法启动。")

    if not orig.exists():
        shutil.copy2(exe, orig)
        print(f"已备份官方原版 → {orig.name}")

    exe.write_bytes(buf)
    if special:
        print(f"定点补丁 : " + ", ".join(f"{en}×{n}" for en, n in special))
    print(f"就地替换 : {n_inplace} 处")
    if n_tail:
        print(f"拼接改写 : {n_tail} 条（文字由代码拼装，已连同指令立即数一起改）")
    print(f"迁移改写 : {n_reloc} 处引用（{len(need_reloc)} 条长文本）")
    if skipped:
        print(f"未汉化   : {len(skipped)} 条（改动会超出代码拼装点，保留英文更安全）")
        for en, zb, cap, why in skipped:
            print(f"           上限 {cap:>3} 字节 / 需要 {len(zb):>3}：{en}"
                  + (f"  [{why}]" if why else ""))
    print(f"启动器字体: {', '.join(fonts) if fonts else '已处理'}")
    print(f"字形范围  : {'0x20–0x9FFF' if glyph else '未找到（可能已处理）'}")
    print(f"F1/F10字体: {'已换成中文子集' if overlay else '已是中文或结构已变（详见 --check）'}")
    print(f"新 SHA-256: {sha256(exe)}")
    return 0


def sha256(p):
    raw = p if isinstance(p, (bytes, bytearray)) else Path(p).read_bytes()
    return hashlib.sha256(raw).hexdigest()


def main():
    ap = argparse.ArgumentParser(description="龙之皇冠 Pro PC 启动器界面汉化")
    ap.add_argument("--exe")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    exe = Path(a.exe) if a.exe else HERE.parent / "dragons_crown_pro.exe"
    if not exe.exists():
        for c in (HERE / "dragons_crown_pro.exe", Path.cwd() / "dragons_crown_pro.exe"):
            if c.exists():
                exe = c
                break
    if not exe.exists():
        raise SystemExit("找不到 dragons_crown_pro.exe，请用 --exe 指定")
    return do_apply(exe, a.restore, a.check)


if __name__ == "__main__":
    sys.exit(main())
