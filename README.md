# Blueprint Vision - 工程图纸尺寸标注OCR验证工具

自动检测工程图纸中的编号标注气泡，提取尺寸文本，生成结构化FAI（首件检验）数据，并通过人工审核纠错机制持续提升准确率。

## 目录

- [功能概述](#功能概述)
- [系统架构](#系统架构)
- [环境要求](#环境要求)
- [安装与启动](#安装与启动)
- [使用流程](#使用流程)
- [纠错与自学习机制（RAG反馈循环）](#纠错与自学习机制rag反馈循环)
- [导出与审批控制](#导出与审批控制)
- [检测管线详解](#检测管线详解)
- [配置参数说明](#配置参数说明)
- [项目结构](#项目结构)
- [常见问题](#常见问题)

---

## 功能概述

| 功能 | 说明 |
|------|------|
| 多格式支持 | PDF（矢量/扫描）、PNG、JPG、BMP、TIFF |
| 三路检测管线 | 矢量PDF走pdfplumber（<2秒/页）；扫描件走MiniCPM-V视觉模型；快速模式跳过DeepSeek |
| 结构化FAI输出 | 9列数据：序号、尺寸编号、CC/SC、标称值、上公差、下公差、说明、设备、治具 |
| 人工审核验证 | 每条标注可编辑、可批准/标记，支持逐字段修改 |
| RAG纠错自学习 | 批准的修正持久化到SQLite，后续同类文本自动获得正确示例 |
| 批量处理 | 一次最多上传100个文件，实时SSE进度推送 |
| 导出 | CSV（Excel兼容）和PPT（套用模板），支持"仅导出已批准数据"开关 |

---

## 系统架构

```
浏览器（index.html 单页应用）
    |
    | HTTP / SSE
    v
FastAPI 服务器 (web/server.py)
    |
    |--- 上传文件 ---> 创建Job ---> 后台线程处理
    |                                    |
    |                     +--------------+--------------+
    |                     |              |              |
    |                矢量PDF        扫描件/图片      快速模式
    |                pdfplumber     MiniCPM-V       MiniCPM-V
    |                     |              |              |
    |                     +------+-------+          dim_parser
    |                            |                  (正则解析)
    |                       DeepSeek API
    |                    (结构化FAI解析)
    |                            |
    |                    注入纠错示例 <--- corrections.db (SQLite)
    |                            |
    |--- 批准/修改 ---> 保存纠错 ---> corrections.db
    |
    |--- 导出CSV/PPT ---> 过滤已批准数据 ---> 下载
```

---

## 环境要求

### 硬件

- NVIDIA GPU（推荐 RTX 3090 Ti 或以上，至少4GB显存）
- CPU模式可运行矢量PDF管线（无需GPU）

### 软件

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | >= 3.9 | 运行环境 |
| Ollama | 最新版 | 本地VLM推理服务 |
| MiniCPM-V | openbmb/minicpm-v4.5 | 视觉语言模型（~4GB显存） |
| DeepSeek API | - | 结构化FAI解析（需API Key） |

### Python依赖

```
opencv-python >= 4.8.0
Pillow >= 10.0.0
numpy >= 1.24.0
pypdfium2 >= 4.0.0
pdfplumber >= 0.10.0
requests >= 2.31.0
fastapi >= 0.104.0
uvicorn[standard] >= 0.24.0
python-multipart >= 0.0.6
python-pptx >= 0.6.21
python-dotenv >= 1.0.0
```

---

## 安装与启动

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

在项目根目录创建 `.env` 文件：

```
DEEPSEEK_API_KEY=你的DeepSeek API密钥
```

### 3. 启动Ollama和VLM模型

```bash
# 安装MiniCPM-V模型（首次需要下载）
ollama pull openbmb/minicpm-v4.5

# Ollama服务默认运行在 http://localhost:11434
```

### 4. 启动Web服务器

```bash
python run_web.py                  # 默认端口8000，自动打开浏览器
python run_web.py --port 3000      # 自定义端口
python run_web.py --no-browser     # 不自动打开浏览器
```

启动后访问 **http://localhost:8000**

---

## 使用流程

### 基本流程

```
上传文件 --> 等待处理 --> 查看检测结果 --> 逐条审核修改 --> 批准 --> 导出
```

### 详细步骤

**第一步：上传文件**
- 拖拽文件到上传区域，或点击选择文件
- 支持PDF、PNG、JPG等格式，一次最多100个文件
- 可勾选"快速模式"跳过DeepSeek解析（更快但只有3列数据）

**第二步：等待处理**
- 实时进度条显示处理状态
- 每个文件/页面处理完成后即可查看

**第三步：查看与审核**
- 左侧：文件列表
- 中间：带标注的图纸预览（红色框标识检测到的标注）
- 右侧：每条标注的FAI数据卡片，所有字段均可编辑

**第四步：修改与批准**
- 直接在输入框中修改错误的字段值
- 修改后点击"批准"按钮确认
- **批准操作会同时将修正写入纠错数据库**（详见下文）

**第五步：导出**
- 点击"导出CSV"或"导出PPT"
- 开关"需要批准才能导出"默认开启，仅导出已批准的数据

---

## 纠错与自学习机制（RAG反馈循环）

这是本系统的核心特性：**用户的每一次修正都会让系统变得更聪明**。

### 工作原理

```
                    用户修改FAI字段
                         |
                    点击"批准"按钮
                         |
          +------- 写入 corrections.db -------+
          |         (持久化存储)               |
          |                                    |
    下次上传同类图纸                           |
          |                                    |
    提取尺寸文本                              |
          |                                    |
    查询 corrections.db                        |
    找到相似的历史修正                         |
          |                                    |
    作为 few-shot 示例                         |
    注入 DeepSeek 提示词                       |
          |                                    |
    DeepSeek 参考示例                          |
    输出更准确的结果  -------------------------+
          |
       循环往复，准确率持续提升
```

### 三级匹配策略

当新文件需要解析时，系统从纠错数据库中检索相似的历史修正，优先级从高到低：

| 级别 | 匹配方式 | 示例 | 可信度 |
|------|----------|------|--------|
| **Tier 1** | 精确文本匹配 | `15.75+0.1/-0.05` 完全一致 | 最高 |
| **Tier 2** | 数字签名匹配 | 提取所有数字排序后相同，如 `0.02,0.05,45.0` | 高 |
| **Tier 3** | 公称值匹配 | 首个数值相同（如都是 `45.0`） | 中等 |

每次最多检索5条最相关的修正，注入到DeepSeek的提示词中作为参考示例。

### 提示词注入格式

修正被注入后，DeepSeek收到的提示词类似：

```
Reference examples from previously verified dimensions:
  Verified: "15.75+0.1/-0.05" => nominal="15.75", tol_plus="+0.1", tol_minus="-0.05", ...
  Verified: "Phi45.00-0.02-0.05" => nominal="Phi45", tol_plus="-0.02", tol_minus="-0.05", ...

Parse the following callout entries:
- Callout 1: "15.75+0.10/-0.05"
- Callout 2: "Phi45+/-0.03"
```

### 数据存储

修正数据存储在 `data/corrections.db`（SQLite数据库），表结构：

| 字段 | 说明 |
|------|------|
| `raw_text` | 原始尺寸文本 |
| `normalized` | 标准化后的文本（用于精确匹配，UNIQUE约束） |
| `nominal` | 标称值 |
| `tol_plus` | 上公差 |
| `tol_minus` | 下公差 |
| `cc_sc` | 关键质量特性（CC/SC//） |
| `description` | 尺寸说明 |
| `machine` | 测量设备 |
| `fixture` | 治具 |
| `numeric_sig` | 数字签名（用于Tier 2匹配） |
| `created_at` | 首次创建时间 |
| `updated_at` | 最近更新时间 |

### 关键设计决策

1. **只有批准才会学习** -- 中间编辑不会写入纠错库，避免半成品数据污染
2. **覆盖语义** -- 同一标准化文本再次批准时，以最新修正为准（无重复）
3. **冷启动兼容** -- 纠错库为空时，系统行为与不启用纠错完全一致
4. **token预算可控** -- 每条示例约80 token，最多5条 = 400 token，不会超出限制
5. **跨会话持久** -- SQLite文件在服务器重启后保留，知识不会丢失
6. **线程安全** -- WAL模式 + 写入锁，支持并发读写

### 准确率提升曲线

```
修正数量    准确率提升幅度
  0-10     基线（纯模型输出）
 10-30     显著提升（常见模式覆盖）
 30-50     高原期（核心模式已覆盖）
 50+       边际递减（新模式越来越少）
```

对于同一产品线（如电池盖板），通常20-50条修正即可覆盖大部分常见尺寸模式。

### 什么会改善 vs 什么不会

| 会改善 | 不会改善 |
|--------|----------|
| DeepSeek对尺寸文本的解析（标称值、公差、说明等） | VLM对图纸的视觉识别（是否漏检标注） |
| 相同/相似尺寸的一致性输出 | 全新未见过的尺寸格式 |
| 公差格式解析（+0.1/-0.05 vs +/-0.1） | 图纸扫描质量导致的OCR错误 |
| 测量设备和治具的正确选择 | 标注气泡的定位精度 |

---

## 导出与审批控制

### "需要批准才能导出"开关

位于右侧验证面板的导出按钮下方，默认**开启**。

| 开关状态 | 审批情况 | 导出行为 |
|---------|---------|---------|
| 开启 | 0条已批准 | 弹窗提示："请先审核批准后再导出，AI不是100%准确" |
| 开启 | 部分已批准 | 确认框显示统计："共X条，已批准Y条，Z条未批准不导出" |
| 开启 | 全部已批准 | 直接导出所有数据 |
| 关闭 | 任意 | 直接导出全部数据（不过滤） |

### 推荐工作流

```
1. 上传图纸 --> 处理完成
2. 逐条检查FAI数据
3. 修正错误字段（标称值、公差、说明等）
4. 每条确认无误后点"批准"  <-- 同时触发纠错学习
5. 全部批准后点导出         <-- 仅导出已验证数据
```

这个流程实现了**双重保障**：
- 导出的数据经过人工验证，质量可靠
- 每次验证同时训练系统，下次同类数据更准确

---

## 检测管线详解

### 管线1：矢量PDF（pdfplumber，CPU，<2秒/页）

适用于从CAD软件直接导出的PDF（文字可选中）。

```
矢量PDF --> pdfplumber提取 --> 查找贝塞尔圆弧（标注气泡）
                |
                +--> 匹配圆弧内的数字字符
                |
                +--> 提取圆弧周围的尺寸文本
                |
                +--> DeepSeek结构化解析 --> FAI数据
```

### 管线2：扫描件/图片（MiniCPM-V，GPU，约120秒/页）

适用于扫描件PDF或拍照图片。

```
扫描件 --> 300DPI渲染 --> MiniCPM-V检测（Ollama）
               |
               +--> 大图自动四象限切割（>2500px）
               |
               +--> 去重合并
               |
               +--> DeepSeek结构化解析 --> FAI数据
```

### 管线3：快速模式（MiniCPM-V + 正则，无API调用）

不调用DeepSeek，使用本地正则解析器，只输出3列（序号、标称值、文本）。

```
图片 --> MiniCPM-V检测 --> dim_parser正则解析 --> 3列数据
```

---

## 配置参数说明

### 核心配置（src/config.py）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `LOCAL_VLM_BASE_URL` | `http://localhost:11434` | Ollama服务地址 |
| `LOCAL_VLM_MODEL` | `openbmb/minicpm-v4.5` | 视觉模型名称 |
| `LOCAL_VLM_TIMEOUT` | 120秒 | 模型推理超时 |
| `PDF_DPI` | 300 | PDF转图片分辨率 |
| `DEEPSEEK_API_BASE` | `https://api.deepseek.com/v1` | DeepSeek接口地址 |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 文本模型名称 |
| `DEEPSEEK_TIMEOUT` | 60秒 | API调用超时 |
| `DEEPSEEK_MAX_RETRIES` | 3 | 失败重试次数 |
| `CORRECTIONS_DB_PATH` | `data/corrections.db` | 纠错数据库路径 |
| `CORRECTIONS_MAX_EXAMPLES` | 5 | 每批次最多注入的示例数 |
| `MERGE_X_GAP` | 80px | 标注与文本的水平合并距离 |
| `MAX_CALLOUT_VALUE` | 999 | 标注编号最大值 |

### 环境变量（.env）

```
DEEPSEEK_API_KEY=your_api_key_here
```

---

## 项目结构

```
numberDetect/
|-- main.py                 # CLI批处理入口
|-- run_web.py              # Web服务器启动器
|-- requirements.txt        # Python依赖
|-- .env                    # 环境变量（API密钥）
|
|-- src/                    # 核心检测逻辑
|   |-- config.py           # 全局配置与提示词
|   |-- file_reader.py      # 文件加载（PNG/PDF）
|   |-- detector.py         # CalloutResult 数据模型
|   |-- local_vlm.py        # MiniCPM-V 视觉模型客户端
|   |-- vector_extractor.py # 矢量PDF空间锚点管线
|   |-- api_client.py       # DeepSeek API客户端（含纠错注入）
|   |-- annotator.py        # 图像标注（红框+Unicode标签）
|   |-- circle_detector.py  # OpenCV圆形检测（备用）
|   +-- report_generator.py # HTML报告生成
|
|-- web/                    # Web服务器
|   |-- server.py           # FastAPI应用与API端点
|   |-- jobs.py             # 内存任务存储与数据模型
|   |-- processing.py       # 后台处理管线
|   |-- correction_store.py # SQLite纠错存储（RAG）
|   |-- text_utils.py       # 文本标准化工具
|   |-- dim_parser.py       # 正则尺寸解析器（快速模式）
|   +-- export_pptx.py      # PPT导出
|
|-- static/                 # 前端
|   |-- index.html          # 单页应用（嵌入式React）
|   +-- favicon.png         # 浏览器图标
|
|-- data/                   # 输入文件与数据
|   |-- png/                # PNG图片
|   |-- pdf/                # PDF文件
|   +-- corrections.db      # 纠错数据库（自动创建）
|
+-- output/                 # 生成输出（CLI模式）
    |-- annotated/          # 标注后的图片
    +-- reports/            # HTML报告
```

---

## 常见问题

### Q: 服务器启动后浏览器显示旧界面？
**A:** 按 `Ctrl+Shift+R` 强制刷新浏览器，清除缓存加载最新代码。

### Q: 矢量PDF走了扫描件管线，速度很慢？
**A:** 检查PDF是否真正是矢量格式（文字可选中）。部分PDF看似矢量实际是扫描件嵌入。

### Q: DeepSeek API调用失败？
**A:** 检查 `.env` 中的 `DEEPSEEK_API_KEY` 是否正确。系统会自动降级为 dim_parser 正则解析。

### Q: MiniCPM-V/Ollama连接失败？
**A:** 确认Ollama服务正在运行（`ollama serve`），且已下载模型（`ollama pull openbmb/minicpm-v4.5`）。

### Q: 纠错数据库在哪里？
**A:** 位于 `data/corrections.db`，首次批准时自动创建。可用任何SQLite工具查看内容。

### Q: 如何清空纠错数据库重新开始？
**A:** 删除 `data/corrections.db` 文件，重启服务器即可。系统会自动创建空数据库。

### Q: 两位数标注（48、49等）经常识别错误？
**A:** 这是VLM的已知局限。VLM提示词已特别强调两位数识别。建议在验证面板手动修正后批准，系统会通过纠错机制逐步改善。

### Q: 标题栏/注释文字被误识别为标注？
**A:** 系统通过内容过滤（而非位置过滤）排除标题栏文本。如仍有误检，可在验证面板中标记或忽略。

---

## 技术栈

| 层级 | 技术 | 说明 |
|------|------|------|
| 前端 | HTML + JavaScript | 单文件应用，无构建步骤 |
| 后端 | FastAPI + Uvicorn | 异步ASGI服务器 |
| 视觉检测 | MiniCPM-V (Ollama) | 本地运行，约4GB显存 |
| 文本解析 | DeepSeek API | 结构化FAI数据提取 |
| 矢量提取 | pdfplumber | 贝塞尔曲线+空间锚点 |
| 图像处理 | OpenCV + Pillow | 图片加载与Unicode标注 |
| 数据库 | SQLite (WAL模式) | 纠错存储，线程安全 |
| 导出 | python-pptx | 套用模板生成PPT报告 |
