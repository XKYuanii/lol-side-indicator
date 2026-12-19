# LOL Side Indicator（海克斯大乱斗红蓝方提示）

极简、零注入、无广告的《英雄联盟》（极地大乱斗 / 海克斯大乱斗）选人阶段红蓝方提示工具。

同一仓库内提供**两个独立版本**，按个人喜好直接二选一：

| 对比项 | 极简纯脚本版（`lite/`） | 战桥动画版（根目录） |
| --- | --- | --- |
| **定位** | 极致轻量、单文件纯脚本、纯文字微标 | 微缩海克斯战桥 + 发光底座 + 120fps 透明角色动画 |
| **第三方依赖** | **零依赖**（仅需 Python 3 标准库，免 `pip install`） | `Pillow`（可选 `imageio-ffmpeg` 用于转码） |
| **显示样式** | 客户端同款深墨黑 + 暗金细边 `蓝色方` / `红色方` | 斜向嚎哭深渊战桥（蓝方左下 / 红方右上），支持自定义角色 |
| **入口文件** | [`lite/lol_side_lite.pyw`](lite/lol_side_lite.pyw) | [`lol_side.pyw`](lol_side.pyw) |
| **一键自动触发** | `lite/安装极简版自动触发（WeGame可用）.bat` | `安装自动触发（WeGame可用）.bat` |

---

## 效果预览

### 1. 极简纯脚本版（`lite/`）

![极简纯脚本版预览](docs/previews/lite_preview.gif)

### 2. 战桥动画版（支持自定义 120fps 透明动态角色）

![战桥动画版预览](docs/previews/bridge_preview.gif)

未放入自定义素材时的内置默认外观（纯代码绘制，无外部图片）：

![默认海克斯水晶外观](docs/previews/bridge_default.png)

---

## 共同特性

* **零注入 / 仅本地只读**：仅向本机 `127.0.0.1` 官方客户端 LCU 接口发两个只读 `GET` 请求（`/lol-gameflow/v1/gameflow-phase`、`/lol-champ-select/v1/session`），不改游戏文件、不读游戏内存、不向聊天框发消息。
* **非侵入式贴合**：
  * 大厅、排队、对局中自动隐藏，**只在选人阶段出现**；
  * 自动贴合 LOL 客户端左上角空白处，左键可自由拖动并记住相对位置；
  * Win32 Z 轴真实遮挡检测：切到盖住客户端的大窗口时自动隐藏，点任务栏或截图工具时不会消失。
* **平时 0 后台进程**：支持一键注册 Windows 原生事件计划任务（Event ID 4688）——从 WeGame 或 Riot Client 启动游戏时自动拉起且免 UAC 弹窗，关闭 LOL 客户端约 6 秒后自动退出归零。

---

## 方式 A：使用极简纯脚本版（零依赖，推荐轻度用户）

只需要本机有 **Python 3.10+**，**不需要安装任何第三方库**：

* **WeGame 自动触发（推荐）**：双击 `lite/安装极简版自动触发（WeGame可用）.bat`（卸载双击 `lite/卸载极简版自动触发.bat`）
* **手动启动**：双击 `lite/启动极简版.bat`
* **无客户端预览效果**：

```powershell
python lite/lol_side_lite.pyw --demo=preview
```

---

## 方式 B：使用战桥动画版（支持 120fps 透明角色）

先安装依赖：

```powershell
pip install -r requirements.txt
```

* **WeGame 自动触发（推荐）**：双击 `安装自动触发（WeGame可用）.bat`（卸载双击 `卸载自动触发.bat`）
* **手动启动**：双击 `启动红蓝方提示.bat`
* **无客户端预览效果**：

```powershell
python lol_side.pyw --demo=3d
```

* **右键菜单**：支持「换个英雄」「删除当前英雄（移入 Windows 回收站，可随时还原）」「重置位置」「退出」。

### 自定义角色素材（本仓库不含任何版权素材）

> 本仓库**不包含任何游戏官方图片、图标或 3D 模型素材**。未放入素材时，战桥版自带纯代码绘制的海克斯蓝/红水晶微缩战桥，开箱即用。

如需在战桥底座上显示你自己的透明动态角色或头像，直接放到本地目录即可（每局选人自动随机轮换）：

* 透明动态图（`.webp` / `.gif`）→ 放入 `assets/3d/`
* 静态头像（`.png` / `.jpg` / `.webp`）→ 放入 `assets/champies/`

如果你手头有透明背景 `.mov`（ProRes 4444 等带 Alpha 通道的源视频），可用自带脚本一键裁切并双通道光流插帧为 120fps 透明 WebP：

```powershell
python convert_mov_to_120fps.py input.mov assets/3d/my_character.webp
```

---

## 目录结构

```text
lol-side-indicator/
├── lol_side.pyw                        # 战桥动画版主程序（120fps 分层透明窗口）
├── badge_renderer.py                   # 战桥渲染器 + 自动脚底对齐 + 特效柔边
├── convert_mov_to_120fps.py            # 本地透明 .mov 转 120fps WebP 辅助脚本
├── setup_trigger.ps1                   # Windows 原生事件触发安装/卸载（双版本通用）
├── 启动红蓝方提示.bat
├── 安装自动触发（WeGame可用）.bat
├── 卸载自动触发.bat
├── requirements.txt
└── lite/                               # 极简纯脚本版（零外部依赖，单文件可独立运行）
    ├── lol_side_lite.pyw
    ├── 启动极简版.bat
    ├── 安装极简版自动触发（WeGame可用）.bat
    └── 卸载极简版自动触发.bat
```

## 免责声明

本项目为开源个人工具，与 Riot Games 及腾讯无关，亦未获得其任何认可或背书。本仓库不包含任何受版权保护的游戏素材；请勿用于商业用途或违反游戏用户协议的行为。
