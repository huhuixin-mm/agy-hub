# agy-hub

个人持续维护的 **Google Antigravity (AGY) 插件与 Skills 分享仓库**。

## 目录结构

```text
agy-hub/
├── plugins/                     # Antigravity 插件合集
│   └── anime-ai-companion/      # 多角色二次元 & AI 娘桌面宠物插件
└── skills/                      # Antigravity 独立 Skills 合集（持续更新）
```

---

## 插件列表 (`plugins/`)

### 1. [Anime & AI Companion](./plugins/anime-ai-companion) — 多角色桌宠与人设联动插件

一款面向 Windows 的 **极低内存高清桌面宠物（Shimeji）+ 悬浮气泡 + Antigravity 生命周期联动** 插件，支持一键热切换 6 位角色的外观、主题色、头像、互动台词与对话人设：

| 角色 ID | 名称 | 形象特征 | 运动模式 |
| :--- | :--- | :--- | :--- |
| `kurisu` | 🧪 牧濑红莉栖 | 栗红长发、白大褂、红领带 | 4 帧交替步行 |
| `gpt` | 🐉 GPT 娘（白龙） | 银白长卷发、白龙角与龙翼 | 高清立绘短跳巡逻 + 眨眼 |
| `claude` | 🧡 Claude 娘 | 橙色长发、橙花发饰、精装书本 | 高清立绘短跳巡逻 + 眨眼 |
| `gemini` | ✨ Gemini 娘（猫耳） | 蓝紫渐变长发、猫耳、金紫异色瞳 | 高清立绘短跳巡逻 |
| `deepseek` | 🐋 DeepSeek 娘（鲸尾女仆） | 深蓝发、蓝鲸尾、女仆装 | 高清立绘短跳巡逻 + 眨眼 |
| `marin` | 💖 喜多川海梦 | 金粉渐变长发、黑项圈、格纹校服 | 4 帧交替步行 |

**主要特性**：
- **极低内存与 CPU 占用**：静态立绘按屏幕 DPR 缩放解码（缓存硬上限 `10 MiB`），高帧率动画片段支持单帧流式解码（`~0.5 MiB` 内存）；切出 Antigravity 自动隐藏并释放图像缓存（实测私有内存约 `~28–31 MB`，整机 CPU `< 0.2%`）。
- **Antigravity 实时联动**：平时待机不打扰，戳一戳或右键唤醒即同步注入对应角色的搭档人设，对话完成后气泡自动提炼展示口语回复（自动过滤代码块、路径与表格）；同时严格保证源代码、注释、命令与技术文档 100% 专业中性。
- **支持导入 AI 图生视频动态片段**：内置 [`scripts/video_to_clip.py`](./plugins/anime-ai-companion/scripts/video_to_clip.py)，一行命令将绿幕/洋红幕视频或 `3x2` 序列网格图抠图对齐为 `< 400 KB` 的透明动态 WebP，右键热重载即可播放。

#### 快速安装（Windows）

1. 安装依赖（Python 3.10+）：
   ```powershell
   pip install PyQt5
   # 可选：若需使用 video_to_clip.py 转换 AI 视频为动态 WebP
   pip install -r plugins/anime-ai-companion/requirements.txt
   ```
2. 将 `plugins/anime-ai-companion` 复制到 Antigravity 全局插件目录：
   ```powershell
   Copy-Item -Recurse -Force ".\plugins\anime-ai-companion" "$env:USERPROFILE\.gemini\config\plugins\anime-ai-companion"
   ```
   *(若本地 `python` / `pythonw` 不在 `PATH` 中，可将 `hooks.json` 与 `sidecars/pet-companion/sidecar.json` 中的 `python` / `pythonw` 替换为你的解释器绝对路径。)*
3. 在 Antigravity 插件管理中启用插件（或双击 `scripts/start_pet.vbs` 独立启动桌宠）。

---

## Skills 列表 (`skills/`)

详见 [`skills/README.md`](./skills/README.md)（后续将陆续收录自定义工作流、代码协作与效率 Skills）。

---

## 开源协议与素材声明

- 本仓库**代码与文档**采用 [MIT License](./LICENSE)。
- `plugins/anime-ai-companion` 中的 **GPT 娘、Claude 娘、Gemini 娘、DeepSeek 娘** 角色素材源自开源项目 [CrossPet](https://github.com/lokicorvus/crosspet) 及社区二创原作者（ZipZipPipe、上善无形等），遵循 **[CC BY-NC-SA 4.0（署名-非商业性使用-相同方式共享）](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)**，完整署名见 [`CROSSPET_LICENSE.md`](./plugins/anime-ai-companion/characters/CROSSPET_LICENSE.md)。
- 牧濑红莉栖与喜多川海梦为非商业同人二创素材，仅限个人学习与非商业桌宠体验。
