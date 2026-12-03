# 🛡️ Work Minesweeper（作品 AI 排雷助手）

> **面向纯爱 / 后宫爽文读者的双轨 AI 作品排雷桌面软件**：拖入本地 `.txt` / `.epub` 小说，或输入动漫/漫画/轻小说作品名，自动完成 **全本正文显微审计 + 全网最新风评检索 + 结局归宿与男女主双侧雷点档案**，默认输出 **严格零剧透体检报告**。

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![LLM](https://img.shields.io/badge/LLM-DeepSeek%20%7C%20OpenAI%20Compatible%20%7C%20Gemini-purple)

---

## ✨ 为什么做这个工具？（专治四大排雷盲区）

1. **时代滤镜盲区**：老牌后宫作品常把“路人/男配看胸看内裤、顺手揩油、女主对人娇对主傲”包装成搞笑福利，普通网评与通用大模型极易洗白漏报。
2. **跨卷慢毒与作者洗脑**：前几卷伪装纯爱，中后期才爆发偷情/送女/回流吃毒草，甚至用大段心理独白或作者后记强行洗白。
3. **非人/擦边豁免漏洞**：借“雄性式神/使魔/人外”或“青年漫未画实质插入”打擦边球，但脱衣、共浴、抚摸敏感部位已实质越界。
4. **后期发病与场外背刺**：动画前期安全，但漫画原著后期、外传特典或作者在 X（Twitter）/ Fanbox 上画出后宫越界内容。

---

## 🚀 核心特性

- **双轨排雷引擎**：
  - **轨道一（本地正文显微审计）**：支持 `.txt`（自动编码检测）与 `.epub`；自动清洗 HTML 残留、拦截残页与防盗重复段，检测**爬虫空章/残缺章**；按章节边界切片 + Overlap 并发扫描，维护**跨卷人物状态账本**（支持身份升级回溯重判与 SQLite 断点续传）。
  - **轨道二（全网最新风评检索）**：内置免费零 Key 的 Bing + Baidu 中文聚合搜索（可选升级博查 Bocha / Tavily / Gemini Google Search Grounding），内置**社区防吞黑话 & Emoji 语义解码词典**（`内酷`、`摸🐻`、`勒🩲`、`圆角女`、`神侍女孩`、`夫前目犯`、`🐢`、`赤石` 等），坚持**近期口碑反转优先**与**孤证去谣言隔离**。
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

# 2. 纯书名全网风评排雷
minesweeper scan --title "怪怪守护神"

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

## 📄 License

本项目采用 [MIT License](LICENSE) 开源，欢迎提 Issue、PR 与分享你的自定义口味预设规则模板！

---

> Built with ❤️ by **Cora-alt** & **Antigravity** (AI Pair Programmer).
