# Anime & AI Companion (多角色桌宠插件 v2.0)

集成了 **多角色高清 Q 版桌宠 + 悬浮对话框 + Antigravity 实时工具态与人设联动** 的桌面伴侣插件。支持在 6 位角色之间一键热切换外观、主题配色、互动台词、头像与对话人设。

## 内置角色一览（共 6 位，支持随时热切换）

| 角色 ID | 名称 | 形象特征 | 专属主题色 | 运动方式 |
| :--- | :--- | :--- | :--- | :--- |
| `kurisu` | 🧪 牧濑红莉栖 | 栗红长发、白大褂、红领带 | 绯红 `#b93a42` | 4 帧交替步行 |
| `gpt` | 🐉 GPT 娘（白龙） | 银白长卷发、龙角、龙翼、龙尾 | 银蓝 `#7a8fa8` | 高清立绘短跳巡逻 + 眨眼 |
| `claude` | 🧡 Claude 娘 | 橙色长发、橙花发饰、精装书本 | 琥珀橙 `#e8a33d` | 高清立绘短跳巡逻 + 眨眼 |
| `gemini` | ✨ Gemini 娘（猫耳） | 蓝紫渐变长发、猫耳、金紫异色瞳 | 星紫 `#7b5cd6` | 高清立绘短跳巡逻 |
| `deepseek` | 🐋 DeepSeek 娘（鲸尾女仆） | 深蓝发、鲸鱼尾、女仆装 | 深海蓝 `#3b5bb5` | 高清立绘短跳巡逻 + 眨眼 |
| `marin` | 💖 喜多川海梦 | 金粉渐变长发、黑项圈、格纹校服 | 辣妹粉 `#ec4899` | 4 帧交替步行 |

> 所有角色在激活搭档模式时均遵循**绝对专业边界**：源代码、注释、命令、配置与技术文档正文始终保持 100% 专业、规范、客观、中性。

## 核心亮点

- **实时工具态联动**：通过 `PreInvocation`、`PreToolUse`、`PostToolUse`、`Stop` 全链路 Hook，Agent 在读文件、改代码、搜资料、跑命令、派发子代理、出错或完成任务时，CrossPet 角色会实时切换对应高清动作（`reading`、`writing`、`searching`、`running`、`delegating`、`oops`、`happy`/`proud`）。
- **HiDPI 高清零黑闪渲染**：离屏 `Format_ARGB32_Premultiplied` 动态 DPR 双缓冲，支持 Windows 100%/125%/150%/200% 缩放与多屏跟随，支持按需 LRU 解码缓存控制内存。
- **一键热切换**：右键桌宠或系统托盘图标 →「👤 切换角色」，即时切换精灵图、头像、气泡边框色与台词；若处于唤醒状态，下一轮对话自动同步切换 Antigravity 搭档人设。
- **智能省电**：仅在 Antigravity 前台显示，切走自动隐藏并暂停动画定时器；静止呼吸自动降为 25 FPS，运动与交互自动提至 60 FPS。

## 素材来源与授权声明

- **GPT 娘、Claude 娘、Gemini 娘、DeepSeek 娘** 的高清立绘与头像素材源自开源项目 [CrossPet](https://github.com/lokicorvus/crosspet)（commit `43eaeff`），角色设定参考社区二创（**ZipZipPipe**、**上善无形** 等原作者，完整清单见 [characters/CROSSPET_LICENSE.md](./characters/CROSSPET_LICENSE.md)）。
- 上述四位 AI 娘素材及其改编遵循 **[CC BY-NC-SA 4.0（署名-非商业性使用-相同方式共享 4.0）](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)**，仅供个人与非商业用途使用。
- 插件其余代码及 `kurisu` / `marin` 既有素材独立维护。

## 快速启动

- 无黑框启动桌宠：双击 [scripts/start_pet.vbs](./scripts/start_pet.vbs)
- 调试模式启动（带控制台日志）：运行 [scripts/start_pet_debug.bat](./scripts/start_pet_debug.bat)

## 导入高帧率 AI 视频动画片段（极低内存流式播放）

将 AI 图生视频（绿幕/洋红幕/纯色底）一键抠图对齐并转为透明动态 WebP（放入 `characters/<id>/clips/<pose>.webp`，播放时仅在内存中保留当前 1 帧，约 `0.4–0.6 MiB`）：

```powershell
python scripts\video_to_clip.py input.mp4 --char deepseek --pose idle --fps 12 --size 224 --preview
```

导入后右键桌宠点击「🔄 重新扫描素材 / 动画片段」即可热加载生效。
