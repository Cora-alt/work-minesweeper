# 🛡️ 轻小说 / 漫画 / 动漫扫雷助手（Work Minesweeper）

> **面向纯爱 / 后宫爽文读者的双轨 AI ACGN 排雷桌面软件**：
> - **🌐 漫画 / 动漫 / 轻小说 · 名称+作者全网风评扫雷（无需上传文本）**：专为日漫、韩漫、国漫、番剧与轻小说打造，只需输入**作品名 + 作者/漫画家**（可选填别名/关注点），自动按载体定制贴吧 / NGA / S1 / Bangumi / 知乎 / 豆瓣 / 巴哈姆特 / X(Twitter) / Fanbox 双轮深搜，解码防吞黑话、识别动画删减与原著差异、列出可溯源原帖链接；
> - **📄 小说全文显微扫雷**：拖入本地 `.txt` / `.epub` 小说，自动完成 **全本正文显微审计 + 全网风评联动 + 结局归宿与男女主双侧雷点档案**，默认输出 **严格零剧透体检报告**。

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![LLM](https://img.shields.io/badge/LLM-DeepSeek%20%7C%20OpenAI%20Compatible%20%7C%20Gemini-purple)

---

## 💡 开发缘起 & 叠甲声明

本项目的灵感源于在百度贴吧「青梅竹马动漫吧」看到的一篇高赞人工排雷长帖 [《胃疼，有雷点的动漫排雷贴》](https://tieba.baidu.com/p/10554325013)。看到帖主和各位吧友人工一本本帮大家排雷非常辛苦，又考虑到人工贴难以兼顾防剧透、长篇网文全本核验以及实时更新，因此萌生了“做一个能按个人红线自动扫雷的小工具”的想法。

**先叠个甲：**
- **独立开发，无隶属关系**：本项目仅为受上述排雷贴启发而独立开发的开源工具，与原帖楼主及贴吧社区无任何商业或官方关联；在此向热心整理避雷情报的各位社区同好致谢！
- **口味因人而异，绝无拉踩之意**：阅读偏好本就千人千面（有人喜欢 1v1 洁癖纯爱，有人喜欢全员排他后宫，也有人完全不介意党争或胃疼剧情）。本工具的「雷点」仅指**违背用户自行设定偏好的情节**，绝无贬低或攻击任何作品、作者及读者的立场；所有规则均可在软件内自由切换预设或魔改。
- **版权与隐私边界**：本仓库不附带任何受版权保护的小说/漫画/动画正文，也不搬运原帖大段正文与配图，仅保留极少量结构化脱敏标签示例用于演示本地黑名单功能；用户本机导入的任何小说与数据均仅留在本地。
- **AI 结论仅供参考**：大模型可能受文本完整度（如爬虫漏章）或联网摘要局限产生误差，请结合折叠区原文摘录自行判断。

---

## ✨ 为什么做这个工具？（专治四大排雷盲区）

1. **时代滤镜盲区**：老牌后宫作品常把“路人/男配看胸看内裤、顺手揩油、女主对人娇对主傲”包装成搞笑福利，普通网评与通用大模型极易洗白漏报。
2. **跨卷慢毒与作者洗脑**：前几卷伪装纯爱，中后期才爆发偷情/送女/回流吃毒草，甚至用大段心理独白或作者后记强行洗白。
3. **非人/擦边豁免漏洞**：借“雄性式神/使魔/人外”或“青年漫未画实质插入”打擦边球，但脱衣、共浴、抚摸敏感部位已实质越界。
4. **后期发病与场外背刺**：动画前期安全，但漫画原著后期、外传特典或作者在 X（Twitter）/ Fanbox 上画出后宫越界内容。

---

## 🚀 核心特性

- **双模式一等入口（v1.1.0 新增漫画/动漫风评专模）**：
  - **模式一：🌐 漫画 / 动漫 / 轻小说 · 名称+作者全网风评扫雷（无需文本）**：按 **漫画（日漫/韩漫/国漫） / 动漫番剧 / 轻小说 / Galgame / 全载体** 自动切换专属检索词矩阵；通过「作品名 + 作者」组合词防止同名撞车，并联动深挖漫画家/原作者 X（Twitter）/ Fanbox 场外前科；首轮高信噪比社区召回稀疏时自动触发**第二轮宽口径补搜**；报告末尾附折叠区**原始参考帖子与社区直达链接**，方便一键核验。
  - **模式二：📄 小说全文显微扫雷（轨道一 + 轨道二联动）**：支持 `.txt`（自动编码检测）与 `.epub`；自动清洗 HTML 残留、拦截残页与防盗重复段，检测**爬虫空章/残缺章**；按章节边界切片 + Overlap 并发扫描，维护**跨卷人物状态账本**（支持身份升级回溯重判与 SQLite 断点续传）。
  - **社区防吞黑话 & 多源交叉核验**：内置免费零 Key 的 Bing + Baidu 中文聚合搜索（可选升级博查 Bocha / Tavily / Gemini Google Search Grounding），自动优先排序贴吧 / NGA / S1 / Bangumi / 知乎 / 巴哈姆特 / PTT 等真实讨论社区，内置**防吞黑话 & Emoji 语义解码词典**（`内酷`、`摸🐻`、`勒🩲`、`圆角女`、`神侍女孩`、`夫前目犯`、`🐢`、`赤石` 等），坚持**近期口碑反转优先**与**孤证去谣言隔离**。
- **严格零剧透设计**：
  - **默认顶层可见区**：仅展示最终徽章（`🟢 放心冲` / `🟡 谨慎入坑` / `🔴 核爆死刑`）、一图流雷点雷达（纯标签 + 次数）、跨载体矩阵与无剧透建议——**绝不泄露角色名与剧情反转**。
  - **主动折叠区（`<details>` / Expanders）**：包含 **💍 结局归宿（男主最后和谁在一起了）& 男女主双侧逐人排雷卡片**、S/A/B 级原文摘录与章节定位、跨卷重点监控名单。
- **代入男主视角放行 + 多套口味预设**：
  - 内置 3 套一键切换预设：[strict_harem.yaml](config/presets/strict_harem.yaml)（纯爱后宫严苛版）、[pure_love_1v1.yaml](config/presets/pure_love_1v1.yaml)（纯爱 1v1 洁癖版）、[light_anti_ntr.yaml](config/presets/light_anti_ntr.yaml)（轻度避 NTR 版），支持软件内可视化微调并导出分享。
- **本地 SQLite 黑名单秒查 & 排雷帖一键洗数入库**：
  - 查书前先命中本地 SQLite 黑名单，**0 Token 毫秒级出结论**。
  - 支持拖入从贴吧 / NGA / 知乎保存的多个 `.html` / `.txt` / `.pdf` 排雷长帖，AI 自动清广告、解码黑话并批量结构化入库。
- **极致省钱 & 隐私安全**：
  - 原生适配 **DeepSeek API**（固定前缀吃满自动上下文缓存，一本 40~50 万字轻小说全本扫描仅需约 **¥0.5 ~ ¥1 元**），同时支持任意 OpenAI 兼容中转/本地模型及 Gemini API。
  - **100% 纯本地运行**：你的小说文件、黑名单数据库与 API Key 仅保存在本机，直连你配置的模型官方接口，绝不经过任何第三方服务器。

---

## 🧩 系统架构

```mermaid
flowchart TD
    U["拖入 .txt/.epub 或输入作品名"] --> DB{"Step 0: 查本地 SQLite 黑名单 & 缓存"}
    DB -->|"命中"| FAST["0 Token 秒出防剧透体检卡"]
    DB -->|"未命中 / 强制深扫"| SPLIT["双轨排雷"]

    SPLIT --> T1["轨道一: 清洗/空章检测 → 章节切片 → 无感情监控取证 → 跨卷人物账本 + 断点续传"]
    SPLIT --> T2["轨道二: 多维并发搜索 (Bing+Baidu/Bocha/Tavily/Gemini) → 黑话解码 + 去谣言"]

    T1 --> JUDGE["S / A / B 确定性规则裁决 (代入男主视角防误报)"]
    T2 --> JUDGE
    JUDGE --> SUM["折叠区合成: 结局归宿 & 男女主双侧逐人排雷档案"]
    SUM --> UI["防剧透报告 (桌面软件折叠卡片 / Markdown 导出)"]
```

---

## 📦 快速开始

### 方式一：下载 Windows 绿色免安装包（推荐给普通读者）
1. 前往本仓库右侧 **Releases** 页面下载最新 `WorkMinesweeper-win64.zip`。
2. 解压后双击 `WorkMinesweeper.exe` 打开独立桌面窗口。
3. 进入 **「🔑 API 与软件设置」** 填入你的 DeepSeek（或任意 OpenAI 兼容 / Gemini）API Key，点「测试连通性」通过即可开始排雷！

### 方式二：源码运行（开发者 / 进阶用户）
需要 Python 3.11+：

```powershell
git clone https://github.com/Cora-alt/work-minesweeper.git
cd work-minesweeper

python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[desktop]"

# 初始化本地 SQLite 数据库（可选导入示例避雷种子）
.\.venv\Scripts\minesweeper.exe init-db

# 方式 A：双击启动本地浏览器软件界面
.\启动排雷助手.bat

# 方式 B：以独立原生桌面窗口运行（需已安装 [desktop]）
.\.venv\Scripts\minesweeper-desktop.exe
```

### 命令行快捷用法

```powershell
# 1. 本地黑名单 0 Token 秒查
minesweeper lookup "装刀凯 第二季"

# 2. 漫画 / 动漫 名称+作者全网风评扫雷（无需上传文本，支持 --media manga/anime/novel/game）
minesweeper scan --title "租借女友" --author "宫岛礼吏" --media manga
minesweeper scan --title "怪怪守护神" --author "滨田义一" --media anime --alias "つぐもも"

# 3. 本地小说全本深扫（默认全本 + 自动断点续传，可用 --max-chapters 34 试扫前 N 章）
minesweeper scan --file "novel.txt" --concurrency 4

# 4. 贴吧/论坛排雷帖一键清洗入库（支持 .txt / .html / .pdf）
minesweeper import-thread "tieba_thread.html" --source-name "贴吧排雷帖"
```

### 本地打包 Windows `.exe`

```powershell
.\.venv\Scripts\pip.exe install -e ".[desktop]"
.\packaging\build_windows.bat
# 输出位于 dist\WorkMinesweeper\WorkMinesweeper.exe
```

---

## 🔒 隐私与免责声明

- 本工具为本地个人阅读辅助软件，**不包含、不提供任何受版权保护的小说/漫画/动画正文资源**。
- 社区避雷标签与 AI 排雷结论仅供个人入坑前参考，请结合自身阅读偏好判断。
- 所有 API Key 仅存储于本机 `.env` 或本地 `user_settings.json`，请勿将含密钥的本地文件提交至公开仓库。

## 🤝 共同作者 / Contributors

- **[@Cora-alt](https://github.com/Cora-alt)** — 项目发起人、核心痛点与排雷规则体系设计、实测校准与产品把关
- **Antigravity (AI 猫猫)** — 系统架构设计、双轨审计与防剧透引擎实现、桌面打包与 CI 自动化

## 📄 License

本项目采用 [MIT License](LICENSE) 开源，欢迎提 Issue、PR 与分享你的自定义口味预设规则模板！

---

> Built with ❤️ by **Cora-alt** & **Antigravity (AI 猫猫)**.
