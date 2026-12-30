# 后续版本汉化与 GitHub 发布 · Agent 交接手册

> 给其他 agent 平台读的操作手册。照着做就能独立完成「上游发新版 → 补译 → 生成汉化 exe → 验证 → 部署 → 推送」全流程，
> 不需要猜、不需要逆向 exe、不需要问主人。
>
> 当前基线：**上游 v2.2.0**（commit `14d562f`，官方 zip SHA-256 `6c03e70b39652f698499fc6896b185074806dea259cc1e9446520eea21b3bbb2`，
> 官方 exe SHA-256 `a9f8dece37be82b2888198d80d531ad4db6b290ff336d186fc9a8fecf0b89712`），
> 语言包 **1874 条**，汉化 exe SHA-256 `2668b5695d185f46f9bab60e89d3497b152bba72f4558deecf5f2cd98ad5e787`，
> 本仓库上一基线提交 `c7ee053`（v1.7.0 语言包 + 本交接手册）。

---

## 0. 先看这五条红线

| # | 红线 | 为什么 |
| --- | --- | --- |
| 1 | **不从 exe 逆向猜界面串**；界面文案只从 GitHub 源码白名单来 | 主人明确要求。exe 里英文串一半是界面、一半是内部键/日志/符号，靠猜必然翻车 |
| 2 | **金手指内部键 6 处绝对保持英文** | 把 `Cheats` 翻成中文会让 `feature_sites.cpp` 的 `spec.feature == "Cheats"` 全落空，游戏内 F10 金手指全部不可用（v1.4.1 真实事故） |
| 3 | **每次加词后必须重建 `zh-overlay.ttf`** | 它是 F1/F10 游戏内菜单的字体子集。v1.7.0 曾漏做，缺 173 个汉字，菜单全是方块 |
| 4 | **导航 `Home/Saves/Play` 走 PageName 偏移表，不借相邻字节写单字** | 槽位只有 4–5 字节，硬塞「主页/存档/开玩」会踩坏下一个串；单字「主/档/开」被主人明确否决 |
| 5 | **GitHub token 不落盘、不写 git config、不进回复** | 由主人提供 classic PAT（`repo` 权限），只用一次性 `http.extraHeader` 推送，用完即 `unset` |

出问题时的黄金顺序：**先 `--restore` 回到官方原版 → 静态分析 → 逐条排除假设 → 再改**。不要在原汉化 exe 上叠加补丁。

---

## 1. 项目坐标

| 项 | 值 |
| --- | --- |
| 上游仓库 | `https://github.com/saulob/dragons-crown-pro-pc`（作者 `saulob`，GPL-2.0） |
| 本项目仓库 | `https://github.com/dy55555/dragons-crown-pro-pc-zh-cn.git`（分支 `main`） |
| 本仓库本地路径 | `D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn` |
| 核心脚本 | `apply_zh_ui.py`（就地汉化 exe，只改显示层） |
| 语言包 | `zh-UI.tsv`（`英文原文<TAB>中文译文`，一行一条） |
| 游戏内菜单字体 | `zh-overlay.ttf`；重建脚本 `build_overlay_font.py` |
| 源码审计工具 | `tools/source_ui_audit.py` |
| 版本元数据 | `upstream.json`、`README.md`、`source_ui_catalog_vNNN.txt` |
| 启动器安装目录 | **以实际为准**，不写死路径。脚本默认找仓库上一级目录的 `dragons_crown_pro.exe`，也可用 `--exe <完整路径>` 指定 |

用户（主人/一哥）偏好：**结论先行、大白话、实操验证、迭代后清死代码、不要诊断噪音日志**。
称呼「主人」或「一哥」即可。台式机上的这个 agent 叫「阿钛」，笔记本 PVE 上的是「小本」，别搞混。

---

## 2. 环境准备

| 用途 | 命令/解释器 | 说明 |
| --- | --- | --- |
| 跑 `apply_zh_ui.py` | `python`（PATH 里任意 Python 3） | 只用标准库，无第三方依赖 |
| 跑 `build_overlay_font.py` | **`C:/Python313/python.exe`** | 需要 `fontTools`。WorkBuddy 内置 Python 3.13 没装 fontTools，系统 Python 有。换机器时先探测：`python -c "import fontTools"` |
| 字体源 | `C:/Windows/Fonts/msyh.ttc` | 微软雅黑，`fontNumber=0`；含中文 + `‹ ›` 箭头 + `·`。**不要用 simhei.ttf**，它没有 `‹ ›` |
| 网络 | `curl` | GitHub API / release 下载；本机无 `gh` CLI，别依赖 `gh` |
| Git 推送 | classic PAT + 一次性 basic auth header | 见 Step 8 |

---

## 3. 标准流程（Step 0 → Step 8）

下面假设新版本叫 `vX.Y.Z`。所有命令在 Git Bash 下跑，路径用绝对路径。

### Step 0 · 拉取上游官方包与源码

```bash
# 0.1 查最新 release 与资产
curl -sL --max-time 40 "https://api.github.com/repos/saulob/dragons-crown-pro-pc/releases?per_page=6" \
  | python -c "import sys,json; d=json.load(sys.stdin); [print(r['tag_name'],r['published_at'],[(a['name'],a['size']) for a in r['assets']]) for r in d]"

# 0.2 下载 Windows zip + 官方 sha256，并校验（必须一致才继续）
WORK="D:/Workbuddy/2026-10-24-17-36-16/_vXYZ"
mkdir -p "$WORK" && cd "$WORK"
URL=$(curl -sL --max-time 40 "https://api.github.com/repos/saulob/dragons-crown-pro-pc/releases/tags/vX.Y.Z" \
  | python -c "import sys,json; d=json.load(sys.stdin); print([a['browser_download_url'] for a in d['assets'] if a['name'].endswith('windows-x64.zip')][0])")
curl -sL --max-time 300 -o dcp.zip "$URL"
curl -sL --max-time 60  -o dcp.zip.sha256 "${URL}.sha256"
cat dcp.zip.sha256 && sha256sum dcp.zip

# 0.3 解压，取出官方原版 exe
python -c "import zipfile; zipfile.ZipFile('dcp.zip').extractall('extracted')"
EXE="extracted/DragonsCrownProPC-vX.Y.Z-windows-x64/dragons_crown_pro.exe"
cp -f "$EXE" dragons_crown_pro_vXYZ_orig.exe
sha256sum dragons_crown_pro_vXYZ_orig.exe

# 0.4 克隆该 tag 的源码
cd "D:/Workbuddy/2026-10-24-17-36-16"
git clone --depth 1 --branch vX.Y.Z "https://github.com/saulob/dragons-crown-pro-pc.git" _upstream_vXYZ
git -C _upstream_vXYZ log -1 --oneline     # 记下 commit 短 hash 写进 upstream.json
```

### Step 1 · 源码导向审计（找出新增 UI 文案）

```bash
cd "D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn"
python tools/source_ui_audit.py \
  --root "D:/Workbuddy/2026-10-24-17-36-16/_upstream_vXYZ" \
  --out  "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ/audit.txt"
```

输出格式：`source=N zh=M missing=K zhonly=L`。

**怎么读 `missing`：**

- 和上一版审计报告做差集，就能看出这版新增了哪些源码 UI 串。
- 也可以直接 diff 两版的葡语原文表，它通常包含绝大多数新增界面串：
  ```bash
  diff -u _upstream_vOLD/launcher/localization/pt_br_ui_text.cpp \
         _upstream_vXYZ/launcher/localization/pt_br_ui_text.cpp
  ```
- **人工甄别，逐个确认是不是界面文案**：
  - 真 UI：在那张表里、或是 `Tr()` / `TrValue()` 的第一个参数、且送进 `Ui::Toggle/Choice/Info/Button` 等绘制函数。
  - **不能翻（内部键）**：职业名 `Fighter/Amazon/Elf/Dwarf/Wizard/Sorceress`（`ClassName()` 同时用于外观缓存路径和联机纹理键）；配置键、取值、JSON 字段名；日志/C++ mangled 符号；路径片段。
  - `Tr("A" "B")` 相邻字面量被扫描器拼成一条的伪条目（例如 `PLAYINSTALL GAME`、`On.Off.`），忽略即可。
- 历史稳定基线：v1.7.0 源码 1766 条，语言包 1807 条，`missing=41` = 6 条职业名内部键 + 35 条拼接伪条目。**如果新版审计回到这个 41，说明没有真实漏译。**
- **v2.2.0 起上游合入 Android 移植**：审计 `missing` 中大量是 Android 专用界面（`android_driver_page.cpp`、`android_storage_page.cpp`、触屏控制、Android 提示等），Windows 版 exe 里并不存在，**不要为了把审计数字刷零而补译**，否则会撑大 `zh-overlay.ttf`。判断方法：在官方 exe 里查 `en+\0` 且前一字节为 NUL 是否落在 UI 字符串池（启动器约 `0x13b0000–0x1450000`，F1/F10 菜单 `0x18c8000–0x18cc000` 与 `0x2aae000–0x2ab4000`，以及游戏内金手指/编辑器界面串区）。v2.2.0 审计：源串 2068、语言包 1874、`missing=287` = 6 条职业名内部键 + 240 条 Android/非 Windows 界面串 + 8 条内部标签/取值（`unavailable`/`Close`/`Screen` 等）+ 33 条拼接伪条目；Windows 版界面无真实漏译。

### Step 2 · 补译文到 `zh-UI.tsv`

格式：`英文原文<TAB>中文译文`，UTF-8，追加即可，不要改已有行（除非修错译）。

**翻译原则：**

- 词义游戏向，简洁；`Home→主页`、`Saves→存档`、`Play→开玩`、`PLAY→开始游戏`、`On/Off→开/关`。
- 长说明句中文通常比英文短，尽量**不超过原文字节数**，可直接就地替换，最安全。
- 译文里不能出现 TAB 或未转义换行；空格/反斜杠用 `\s` / `\\`。
- 追加时保持原文件换行符（CRLF），用 `open(path,'ab')` 追加，别整文件重写以免 diff 爆炸。
- **不要翻译 `SKIP_EXACT` / `SKIP_SPECIAL` 里的词，也不要翻内部键。**

### Step 3 · 重建 `zh-overlay.ttf`（每次加词都做！）

```bash
cd "D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn"
"C:/Python313/python.exe" build_overlay_font.py
sha256sum zh-overlay.ttf
```

脚本自动收集 `zh-UI.tsv` 第二列所有非 ASCII 字符 + ASCII + `‹ › ·` + 全角标点，从微软雅黑切子集。
产物必须 `<= 759676` 字节（exe 内 DejaVuSans.ttf 的原槽长度，见 `DEJAVU_LEN`）。当前 619,888 字节 / 1026 字符。

**验证覆盖**（防止仍有缺字）：

```bash
"C:/Python313/python.exe" - <<'PY'
from pathlib import Path
from fontTools.ttLib import TTFont
vals=[ln.split(b'\t',1)[1] for ln in Path('zh-UI.tsv').read_bytes().splitlines() if b'\t' in ln]
c=set()
for t in TTFont('zh-overlay.ttf')['cmap'].tables: c|=set(t.cmap.keys())
chars={ch for v in vals for ch in v.decode('utf-8','replace') if ord(ch)>127}
miss=''.join(sorted(ch for ch in chars if ord(ch) not in c))
print('missing:',len(miss),miss)
PY
```
期望 `missing: 0`。

### Step 4 · 结构核对（最高优先级：金手指保护）

在新版官方原版 exe 上跑一次静态核对：

```bash
cd "D:/Workbuddy/2026-10-24-17-36-16"
python - <<'PY'
import sys; sys.path.insert(0,r'D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn')
import apply_zh_ui as m
from pathlib import Path
b=Path(r'<新版官方原版 exe 路径>').read_bytes(); pe=m.PE(b)
print('internal_key_spans =', len(m.internal_key_spans(b)), '(必须 == 6)')
print('page_name_table    =', m.find_page_name_table(pe,b), '(不能是 None)')
print('PLAY anchor        =', b.find(b'PLAY\x00INSTALL GAME\x00'), '(不能是 -1)')
for a,z,d,en,zh in m.SPECIAL_ANCHORS: print('special',en,'@',b.find(a))
print('overlay orig       =', m.overlay_font_is_original(b), '(必须是 True)')
PY
```

**任何一项不符就停下来修锚点，绝对不要硬套补丁：**

- `internal_key_spans` 必须 **6**（`Cheats`×3 + `Voice language` + `Direct connections` + `Router configuration`）。
  这些是 `launcher/feature_sites.cpp` 和 `connection_test.cpp` 拿来比较的键；v1.4.1 因为上下文变了导致锚点失效、`Cheats` 被翻成「作弊」，金手指全废。
  新版若邻串变了，就在 `INTERNAL_KEY_ANCHORS` 里补新锚点（保留旧锚点兼容），直到命中 6 处。
- `find_page_name_table` 定位 `options.cpp::PageName()` 的 `int32` 相对偏移表；
  特征：`cmp ecx,0dh / ja / mov eax,ecx / lea rcx,[rip+table] / movsxd rax,[rcx+rax*4] / add rax,rcx / ret`，并校验表项 0/11/12 指向 `Play/Saves/Home`。
  若新版改了编译器优化导致找不到，先反汇编 `PageName()` 再调整特征，**不要退回单字借字节方案**。
- 同时确认新增的显示标签不是内部键。例如 v1.7.0 的 `Stable/Follow Player/Original (Default)` 只是 `labels[]` 显示名，真实配置键是 `original/0/1/2` 和 `kAiCompanionCookingKey`，安全。
- v2.2.0 新增的几类特殊情况已在脚本里处理，后续版本先核对再沿用：
  - `The list of saved assignments is full. Forget the ones that are not connected first.` 前一字节是 int 常量 `0xffffffff` 而不是 NUL，通用替换定位不到，已加入 `SPECIAL_ANCHORS` 定点写；
  - `Still preparing the character art (` 和 ` s)...` 是 `TrValue("…(" + 秒数 + " s)...")` 动态拼接，`zh-UI.tsv` 分两段补译；
  - `Player 1` 既是启动器选项标签，也是 `src/boss_battle_hook.c` 的 Boss Battle 默认角色名，后者由 `EXTRA_SKIP_ANCHORS` 保护保持英文，只译启动器的「玩家 1」；
  - `unavailable` 是 `leaderboard_model.cpp` / `leaderboard_page.cpp` 的比较键，`Close`/`Screen`/`Selected`/`To`/`(update)`/`System` 在 Windows 版里不是独立界面串，全部不译。
- 顺手比对 zip 里其他文件与安装目录（`README.txt`、`trg-updater.exe`、DLL、`recomplauncher.json` 等），确认是否存在配套文件变更，避免只换 exe 造成版本混搭。

### Step 5 · 生成汉化 exe 并做完整回归

```bash
cd "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ"
cp -f dragons_crown_pro_vXYZ_orig.exe test.exe
cp -f dragons_crown_pro_vXYZ_orig.exe test.exe.zhcn-orig
python "D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn/apply_zh_ui.py" \
  --exe "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ/test.exe"
python "D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn/apply_zh_ui.py" \
  --exe "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ/test.exe" --check
```

`--check` 必须全部满足：

```text
当前状态   : 已汉化
字体名     : simhei 6 处，Segoe UI 残留 0 处
字形范围   : 0x20–0x9FFF（已扩展）
F1/F10 字体: 中文子集 zh-overlay.ttf → F1/F10 中文可显示（含 ‹ › 箭头）
内部键保护 : 6 处保持英文
定点 Play  : 已汉化（开玩）
定点 Saves : 已汉化（存档）
定点 Home  : 已汉化（主页）
定点 PLAY  : 已汉化（开始游戏，2 处 lea）
定点 About : 已汉化
定点 Russian: 已汉化
```

再补三项实测：

1. **新增串落地**：对 Step 1 新增的每条，在汉化 exe 里查 `中文译文+\0` 出现次数 > 0。
   注意 `camera_mode\0Camera Mode\0` 这类是 **Tr 查表 key，必须保留英文**，脚本会正确跳过；只要求显示副本落地。
2. **幂等**：复制 `test.exe` 为 `idem.exe`（连同 `.zhcn-orig`），重跑 apply，SHA 必须不变，输出「已经是汉化版」。
3. **还原闭环**：对 `idem.exe` 跑 `--restore`，SHA 必须等于官方原版 exe。

### Step 6 · 部署到游戏目录

```bash
# 6.1 确认启动器没在运行（占用 exe 会导致 PermissionError WinError 32）
tasklist /FI "IMAGENAME eq dragons_crown_pro.exe" 2>/dev/null | grep -i dragons_crown_pro.exe || echo "未运行"

# 6.2 覆盖汉化 exe，并同步把 .zhcn-orig 备份换成新版官方原版
#     重要：否则「还原官方版」会还原回旧版本
GAME="<实际游戏安装目录>"
cp -f "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ/dragons_crown_pro_vXYZ_orig.exe" "$GAME/dragons_crown_pro.exe.zhcn-orig"
cp -f "D:/Workbuddy/2026-10-24-17-36-16/_vXYZ/test.exe"                         "$GAME/dragons_crown_pro.exe"

# 6.3 若 zip 里有其他变更的配套文件，一并复制（不要动用户的 game/、user/、savedata/）
# 6.4 最终复查
python ".../apply_zh_ui.py" --exe "$GAME/dragons_crown_pro.exe" --check
```

如果启动器正开着，**不要创建临时的 `apply_nav_fix.bat` 绕过**（以前干过，后来被要求清理）。要么等用户关掉，要么只交付验证好的 exe 让用户自己替换。

### Step 7 · 更新仓库文档与元数据

| 文件 | 要改什么 |
| --- | --- |
| `upstream.json` | `based_on_version` / `based_on_commit` / `based_on_date` / `language_pack_entries` / `ui_catalog_source`；`also_compatible` 加入上一版 |
| `source_ui_catalog_vXYZ.txt` | 从源码白名单导出全部 key，头部两行注释标明版本与来源 |
| `README.md` | 适配版本与官方 exe SHA、语言包条数、实测统计（就地/拼接/迁移/定点）、汉化后 exe SHA、新增界面说明、源码审计数字、清单文件表 |
| `AGENT_HANDOFF.md` | 更新顶部「当前基线」到新版本 |

`source_ui_catalog_vXYZ.txt` 导出方法：

```bash
python - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,'D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn/tools')
import source_ui_audit as a
root = Path(r'D:/Workbuddy/2026-10-24-17-36-16/_upstream_vXYZ')
keys, _ = a.source_keys(root)
head = ('# Generated from saulob/dragons-crown-pro-pc vX.Y.Z source\n'
        '# launcher/localization/pt_br_ui_text.cpp + Tr()/TrValue() call sites\n')
out = Path(r'D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn/source_ui_catalog_vXYZ.txt')
out.write_text(head + '\n'.join(keys) + '\n', encoding='utf-8')
print(len(keys))
PY
```

### Step 8 · 提交并推送 GitHub

```bash
cd "D:/Workbuddy/2026-10-24-17-36-16/dragons-crown-pro-pc-zh-cn"
python -m py_compile apply_zh_ui.py
python -c "import json; json.load(open('upstream.json',encoding='utf-8'))"
git status --short
git add README.md AGENT_HANDOFF.md upstream.json zh-UI.tsv zh-overlay.ttf source_ui_catalog_vXYZ.txt apply_zh_ui.py tools/
git commit -m "汉化包适配 vX.Y.Z：补 N 条界面译文，重建中文字体，金手指保护保持 6 处"

# 用主人提供的 classic PAT 一次性推送；不要写入任何文件/git config
TOKEN='<由主人当场提供>'
AUTH=$(printf 'x-access-token:%s' "$TOKEN" | base64 -w0)
git -c http.extraHeader="AUTHORIZATION: basic $AUTH" push origin main
RC=$?; unset TOKEN AUTH; exit $RC
```

清理临时产物：删掉 `_vXYZ` 下的 `test*.exe` / `*.zhcn-orig` / `extracted/`，`dcp.zip` 和 `dragons_crown_pro_vXYZ_orig.exe` 可留作版本参考。工作区必须干净（`git status --short` 无输出）。

---

## 4. 补丁机制速查（改脚本前必读）

`apply_zh_ui.py` 只改 exe 的显示层，不动游戏语言、存档、选项默认值和逻辑分支。四条路径：

| 路径 | 适用 | 做法 |
| --- | --- | --- |
| 就地替换 | 绝大多数 `.rdata` 英文串 | 要求 `key+\0` 出现、前一字节是 NUL、不在内部键保护范围；中文比英文短或等长时整段写并补零 |
| 拼接立即数改写 | 少数由 `.rdata` 前缀 + 代码里 8 字节 `movabs` 立即数拼出的串 | `inline_tail_caps()` 按副本位置分别算上限，连同指令立即数一起改；放不下就保留英文，绝不写残 |
| 迁移改写 | 中文比英文长、且有 `lea reg,[rip+disp32]` 引用 | 中文写入 `.rdata` 空闲区（`find_hole()`），改 `lea` 的 disp32。**没有直接 `lea` 的串不能走这条** |
| 定点补丁 | 短槽/内部键相邻/偏移表 | 见下面三组常量 |

**关键常量（都在 `apply_zh_ui.py` 顶部）：**

- `INTERNAL_KEY_ANCHORS`：9 条 `(定位锚点, 受保护英文串)`，实际命中 **6 处**。改 `Cheats` = 金手指全废。
- `SKIP_EXACT`：通用替换跳过的内部取值/键；含 `home`（键盘按键名）、`saves`（只走 PageName 表）。
- `SKIP_SPECIAL = {"play", "about", "russian"}`：由定点处理，不走通用替换。
- `SPECIAL_ANCHORS`：`About`（借紧邻 1 个空闲 NUL 写「关于」）、`Russian`（小写 `russian` 是内部键不能动，只改紧随的显示名）。
- `NAV_TABLE_JOBS = ((0,"Play","开玩"), (11,"Saves","存档"), (12,"Home","主页"))`：改 `PageName()` 偏移表第 0/11/12 项，指向写进空闲区的新串。键盘按键名 `Home` 单独保留英文。
- `PLAY_BUTTON_ZH = "开始游戏"`：底部大按钮是另一处独立串，改两处 `lea` 的 RIP 相对偏移。
- `FONT_SLOT = b"simhei.ttf"`；`DEJAVU_SIG` / `DEJAVU_LEN=759676` / `FLOAT_18` 三重校验定位内嵌字体槽；`patch_glyph_range()` 把 ImGui 字形范围 `0x20–0xFF` 扩到 `0x20–0x9FFF`。
- `is_patched()`：同时判断启动器字体已换 + F1/F10 内嵌字体已换；`--restore` 用同目录 `.zhcn-orig` 还原。

导入名保护 `import_name_spans()` 是最后一道保险：任何 DLL/函数名被误改就整批中止，避免 `STATUS_ENTRYPOINT_NOT_FOUND` 导致 exe 起不来。

---

## 5. 历史踩坑清单（别重蹈）

| 版本 | 坑 | 结论 |
| --- | --- | --- |
| 技能编辑器 | 改 `+0x140` 技能等级/技能点，进游戏被按等级和任务重算回来 | 功能已彻底撤销，别再加回来 |
| v1.4.1 | 锚点跨版本失效，`Cheats` 被译成「作弊」，日志 `Cheats: unavailable, cheat set sites: incomplete` | 锚点必须用邻串上下文，且每次先核对 6 处保护 |
| v1.4.1 | 语言包追加脚本 bytes/str 混用 `TypeError`、重复 key、UTF-8 BOM | 去重 + `encoding="utf-8-sig"` + `lstrip("\ufeff")` |
| v1.5.1 | 只做版本差集，漏掉旧版就存在但一直没翻的 Saves 页 | 改为源码全量白名单，不做纯差集 |
| v1.5.1 | `Your SAVE0.DAT files...` 有两个副本，迁移后的副本界面仍显示英文 | 译文压短到不超过英文，强制就地替换 |
| v1.5.1 | `SKIP_SPECIAL` 按小写匹配，全大写 `PLAY` 漏翻 | `PLAY` 单独定点处理 |
| v1.6.1 | 以为 Home/Saves 有绝对 VA 指针，加了 175 处无意义绝对指针迁移 | 已撤掉。真实结构是 PageName 的 int32 相对偏移表 |
| v1.6.1 | 强制迁移后截图仍显示 Home/Saves/PLAY 英文；改用单字「主/档/开」 | 单字被主人明确否决。正解是改偏移表 + 两处 lea，写完整中文 |
| v1.7.0 | `zh-overlay.ttf` 没随语言包重建，缺 173 汉字，F1 菜单方块 | 每次加词必跑 `build_overlay_font.py` |
| 通用 | 启动器进程占用 exe，`PermissionError: [WinError 32]` | 先 `tasklist` 确认关掉；不要留 `apply_nav_fix.bat` 这类临时脚本 |
| 通用 | `48 8d 0d + movsxd + add + ret` 特征在 exe 里会撞上别的假阳性 | `find_page_name_table()` 额外要求 `cmp ecx,0dh / ja / mov eax,ecx` 前缀，并校验表项 0/11/12 |

---

## 6. 交付前验收清单

- [ ] 官方 zip SHA-256 与 `.sha256` 一致；官方 exe SHA 已记录
- [ ] 源码审计 `missing` 中无真实 UI 漏译（只剩职业名内部键 + 拼接伪条目）
- [ ] 新增译文每条都有源码依据；内部键一条没翻
- [ ] `zh-overlay.ttf` 已重建，字体缺字数为 0，大小 <= 759676
- [ ] `internal_key_spans` == 6；`--check` 内部键保护 6 处
- [ ] `--check` 六项定点全中（Play/Saves/Home/PLAY/About/Russian）
- [ ] 新增界面串在汉化 exe 中已落地
- [ ] 幂等重跑 SHA 不变；`--restore` 回到新版官方原版
- [ ] 部署时 `.zhcn-orig` 已同步换成新版官方原版
- [ ] `upstream.json` JSON 合法；README / catalog / 本手册顶部基线已更新
- [ ] `_vXYZ` 下测试 exe 和解压目录已清理
- [ ] GitHub 提交已推送，工作区干净，回复中不出现 token

---

## 7. 验证金手指的用户侧标准

部署后请主人进游戏开 F10 金手指，日志应出现：

```text
Cheats: 26/26 hooks...
```

若出现 `Cheats: unavailable, cheat set sites: incomplete`，立刻 `--restore` 回官方原版，回头查 `INTERNAL_KEY_ANCHORS` 命中数。
