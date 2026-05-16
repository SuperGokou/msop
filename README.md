<p align="center">
  <img src="icon.png" alt="Blueprint Vision" height="64" />
</p>

<h1 align="center">Blueprint Vision</h1>

<p align="center">
  <strong>FAI Dimension Extractor for Engineering Drawings</strong><br/>
  Parse callout bubbles from CAD drawings with Vision Language Models, structure them into First Article Inspection data, and learn from human corrections.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10+-blue" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-0.128-009688" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Ollama-MiniCPM--V-purple" alt="Ollama" />
  <img src="https://img.shields.io/badge/DeepSeek-API-orange" alt="DeepSeek" />
  <img src="https://img.shields.io/badge/PaddleOCR-2.x-red" alt="PaddleOCR" />
  <img src="https://img.shields.io/badge/SQLite-WAL-003B57" alt="SQLite" />
</p>

---

## Features

- **Three-Pipeline Detection** - Vector PDFs via `pdfplumber` (<2s/page CPU), raster/scans via MiniCPM-V on Ollama, fast mode via regex-only parser
- **VLM + OCR Hybrid** - Vision model identifies callout content, PaddleOCR locates bubble pixel coordinates
- **Structured FAI Output** - 9-column data: serial, FAI No., CC/SC, nominal, tol+, tol-, description, machine, fixture
- **RAG Correction Loop** - Approved edits persist to SQLite and feed back as few-shot examples to DeepSeek prompts
- **Live Review UI** - Single-page web app with red-box annotated previews, inline field editing, batch approval
- **Approval-Gated Export** - CSV (Excel-compatible) and PPT (template-based) with optional "approved-only" filter
- **Real-Time Progress** - Server-Sent Events stream per-file processing status
- **Batch Processing** - Up to 100 files per job

## Quick Start

```bash
# Activate Python environment (choose one)
.\.venv\Scripts\activate          # Local .venv
conda activate tf                 # Conda tf env

# Install dependencies
pip install -r requirements.txt

# Start Ollama and pull the vision model
ollama serve
ollama pull openbmb/minicpm-v4.5

# Configure API keys
cp .env.example .env
# Edit .env: DEEPSEEK_API_KEY, QWEN_API_KEY

# Launch the web server
python run_web.py
```

| Service | URL |
|---------|-----|
| Web UI | http://localhost:8000 |
| Ollama | http://localhost:11434 |
| DeepSeek API | https://api.deepseek.com/v1 |

## Prerequisites

- **Python** 3.10+ (3.9 works with `eval_type_backport` for `str \| None` syntax)
- **Ollama** with `openbmb/minicpm-v4.5` (~4 GB VRAM)
  ```bash
  ollama serve
  ollama pull openbmb/minicpm-v4.5
  ```
- **NVIDIA GPU** recommended (RTX 3090+ for sub-minute page processing). CPU mode works for vector PDFs only.
- **DeepSeek API key** for structured FAI parsing (https://platform.deepseek.com)
- **Qwen-VL-Max API key** (optional fallback when no GPU; https://dashscope.aliyun.com)

## Windows Launcher

Two `.bat` files bootstrap everything for non-developer users:

| Launcher | Environment | Use When |
|----------|------------|----------|
| `START_APP.bat` | Bundled `.miniconda` + `.venv` (auto-downloads on first run) | Fresh machine, no Python setup |
| `START_APP_CONDA_TF.bat` | System Conda `tf` env | Developer machine with Anaconda |

## Architecture

```
numberDetect/
├── run_web.py                # Web server entrypoint (UTF-8 + browser launcher)
├── main.py                   # CLI batch processor
│
├── src/                      # Core detection logic
│   ├── config.py             # Global config, model routes, prompts
│   ├── file_reader.py        # PDF/PNG loading (pypdfium2 + Pillow)
│   ├── detector.py           # CalloutResult data model
│   ├── local_vlm.py          # MiniCPM-V client + PaddleOCR positioner
│   ├── vector_extractor.py   # pdfplumber Bezier-circle pipeline
│   ├── api_client.py         # DeepSeek client with RAG injection
│   ├── annotator.py          # Red-box + Unicode label renderer
│   ├── circle_detector.py    # OpenCV Hough fallback
│   └── report_generator.py   # HTML report builder
│
├── web/                      # FastAPI server
│   ├── server.py             # Routes (upload, SSE, export)
│   ├── jobs.py               # In-memory JobStore, dataclasses
│   ├── processing.py         # Background pipeline orchestrator
│   ├── correction_store.py   # SQLite RAG store (WAL mode)
│   ├── text_utils.py         # Dimension text normalization
│   ├── dim_parser.py         # Regex parser (fast-mode fallback)
│   └── export_pptx.py        # python-pptx template-based export
│
├── static/                   # Single-page frontend
│   ├── index.html            # Embedded React, no build step
│   └── favicon.png
│
├── TEMPLATE_DIR/
│   ├── template.pptx         # 21-slide PPT template (covers + summary + per-FAI)
│   └── template.xlsx         # FAI Excel template
│
└── data/
    ├── pdf/                  # Input PDFs (gitignored — company files)
    ├── png/                  # Input images
    └── corrections.db        # SQLite RAG correction store (gitignored)
```

## System Design

### High-Level Architecture

```mermaid
graph TB
    subgraph Client["Frontend (Embedded React SPA)"]
        UI[Single-Page App]
        UPLOAD[Drag-and-Drop Upload]
        REVIEW[Per-Callout Review Panel]
        EXPORT[Approval-Gated Export]
    end

    subgraph Server["Backend (FastAPI + Uvicorn)"]
        ROUTER[REST + SSE Routes]
        JOBSTORE[In-Memory JobStore]
        DISPATCH[Pipeline Dispatcher]
    end

    subgraph Pipelines["Detection Pipelines"]
        VEC[Vector Extractor<br/>pdfplumber + Bezier]
        VLM[Local VLM<br/>MiniCPM-V via Ollama]
        OCR[PaddleOCR<br/>Position Finder]
        FAST[Regex Parser<br/>dim_parser]
    end

    subgraph External["External Services"]
        OLLAMA[Ollama Daemon<br/>localhost:11434]
        DS[DeepSeek API<br/>FAI Parser]
        QWEN[Qwen-VL-Max API<br/>No-GPU Fallback]
    end

    subgraph Storage["Persistence"]
        CORR[corrections.db<br/>SQLite WAL]
        TPL[template.pptx<br/>Page-8 Layout]
    end

    UPLOAD --> ROUTER
    ROUTER --> JOBSTORE
    JOBSTORE --> DISPATCH
    DISPATCH -->|Vector PDF| VEC
    DISPATCH -->|Raster/Scan| VLM
    DISPATCH -->|Fast Mode| FAST
    VLM --> OLLAMA
    VLM --> OCR
    VEC --> DS
    VLM --> DS
    DISPATCH --> QWEN
    DS <-->|few-shot examples| CORR
    REVIEW -->|approved edits| CORR
    EXPORT --> TPL

    style Client fill:#EFF6FF,stroke:#2563EB,stroke-width:2px
    style Server fill:#F0FDF4,stroke:#10B981,stroke-width:2px
    style Pipelines fill:#FEF3C7,stroke:#D97706,stroke-width:2px
    style External fill:#F5F3FF,stroke:#8B5CF6,stroke-width:2px
    style Storage fill:#FFF7ED,stroke:#F59E0B,stroke-width:2px
```

### Data Flow Pipeline

```mermaid
sequenceDiagram
    participant U as User
    participant FE as Web UI
    participant BE as FastAPI
    participant DET as Detector
    participant DS as DeepSeek
    participant DB as corrections.db

    U->>FE: Drag PDF/PNG
    FE->>BE: POST /api/upload
    BE->>BE: Create JobData
    BE-->>FE: { job_id }

    FE->>BE: GET /api/jobs/{id}/stream (SSE)

    par Background Processing
        BE->>DET: Pipeline route
        alt Vector PDF
            DET->>DET: pdfplumber: find Bezier circles
            DET->>DET: Match digits inside circles
            DET->>DET: Extract adjacent text
        else Raster / Scan
            DET->>DET: Split image into 4 quadrants
            DET->>DET: VLM scan per quadrant
            DET->>DET: PaddleOCR locate numbers
            DET->>DET: Merge VLM text + OCR bbox
        end
        DET->>DB: Query similar past corrections
        DB-->>DET: Top-5 few-shot examples
        DET->>DS: Batch parse with injected examples
        DS-->>DET: FAI 9-column data
        DET->>BE: Store annotated image + callouts
        BE-->>FE: SSE event: page_done
    end

    U->>FE: Edit FAI fields, click Approve
    FE->>BE: PUT /api/jobs/.../callouts/{i}
    BE->>DB: UPSERT verified correction

    U->>FE: Click Export PPT
    FE->>BE: POST /api/jobs/{id}/export/pptx
    BE->>BE: Filter approved-only
    BE-->>FE: PPTX binary stream
```

### Three-Pipeline Detection Router

```mermaid
flowchart TD
    START([Input file]) --> EXT{File extension?}

    EXT -->|.pdf| VECCHECK{Vector PDF?<br/>pdfplumber finds text + curves}
    EXT -->|.png/.jpg/.bmp/.tiff| RASTER[Raster pipeline]

    VECCHECK -->|Yes| VECTOR[Vector Pipeline<br/>~2s per page CPU]
    VECCHECK -->|No| RASTER

    VECTOR --> V1[Find small Bezier circles<br/>3-40pt diameter]
    V1 --> V2[Match ASCII digits inside circles]
    V2 --> V3[Extract dimension text<br/>within MERGE_X_GAP=80px]

    RASTER --> R1{Image > 2500px?}
    R1 -->|Yes| R2[Split into 4 overlapping quadrants]
    R1 -->|No| R3[Single full image]
    R2 --> VLM[MiniCPM-V VLM Scan]
    R3 --> VLM
    VLM --> V4[VLM emits: number + dimension text<br/>JSON, no coordinates]
    V4 --> OCR[PaddleOCR full-image scan]
    OCR --> V5[Match digit text → pixel bbox]
    V5 --> MERGE[Merge: VLM content + OCR position]

    V3 --> FASTCHECK{Fast mode?}
    MERGE --> FASTCHECK

    FASTCHECK -->|No| DEEPSEEK[DeepSeek API batch parse]
    FASTCHECK -->|Yes| REGEX[Local dim_parser regex]

    DEEPSEEK --> RAG[Inject top-5 corrections<br/>from corrections.db]
    RAG --> FAI[9-column FAI output]
    REGEX --> FAI3[3-column output only]

    FAI --> DONE([Annotated image + structured data])
    FAI3 --> DONE

    style START fill:#3B82F6,color:#fff
    style DONE fill:#10B981,color:#fff
    style VECTOR fill:#FEF3C7,stroke:#D97706
    style VLM fill:#F5F3FF,stroke:#8B5CF6
    style DEEPSEEK fill:#FFF7ED,stroke:#F59E0B
    style RAG fill:#FEE2E2,stroke:#DC2626
```

### RAG Correction Loop

```mermaid
graph LR
    subgraph Detection["Detection Phase"]
        VLM_OUT[Raw VLM/Vector Output]
        DS_IN[DeepSeek Prompt]
    end

    subgraph Review["Human Review"]
        EDIT[User edits FAI fields]
        APPROVE[Click Approve]
    end

    subgraph RAG["SQLite RAG Store"]
        T1[Tier 1: Exact text match<br/>UNIQUE on normalized]
        T2[Tier 2: Numeric signature<br/>sorted digits]
        T3[Tier 3: Nominal value match<br/>first number]
    end

    VLM_OUT --> DS_IN
    RAG -.->|inject top-5 examples| DS_IN
    DS_IN -->|FAI output| EDIT
    EDIT --> APPROVE
    APPROVE -->|UPSERT| T1
    T1 --> T2
    T2 --> T3

    style Detection fill:#F0FDF4,stroke:#10B981
    style Review fill:#EFF6FF,stroke:#2563EB
    style RAG fill:#FEE2E2,stroke:#DC2626
```

### How It Works

1. **Upload** a PDF or image via drag-and-drop. The server creates a job and streams progress over SSE.
2. **Route** to the right pipeline: vector PDFs go to `pdfplumber`, scans go to the VLM, fast mode skips DeepSeek.
3. **Detect** callout bubbles: vector pipeline finds Bezier circles; raster pipeline uses MiniCPM-V (content) + PaddleOCR (position).
4. **Enrich** raw text via DeepSeek API into 9 structured FAI columns. Similar past corrections from SQLite are injected as few-shot examples.
5. **Review** each callout in the UI. Edit any field, then click Approve — the correction persists to `corrections.db`.
6. **Export** to CSV or PPT (template-based). The "approved only" toggle filters out unverified rows by default.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/upload` | Create a job from one or more files (multipart) |
| `GET` | `/api/jobs/{job_id}/stream` | SSE stream of per-file progress events |
| `GET` | `/api/jobs/{job_id}` | Job snapshot with all files, pages, callouts |
| `GET` | `/api/jobs/{job_id}/files/{file_id}/pages/{page}/image` | Original page image (PNG) |
| `GET` | `/api/jobs/{job_id}/files/{file_id}/pages/{page}/annotated` | Page image with red-box overlays |
| `PUT` | `/api/jobs/.../callouts/{index}` | Update one callout (status, fields). Approve writes to RAG store. |
| `POST` | `/api/jobs/{job_id}/export/csv` | Download CSV (Excel-compatible) |
| `POST` | `/api/jobs/{job_id}/export/pptx` | Download PPT (template-based) |

## Supported Models

| Model | Role | Where |
|-------|------|-------|
| `openbmb/minicpm-v4.5` | Vision (callout + text recognition) | Local Ollama |
| `qwen-vl-max` | Vision fallback when no GPU | Aliyun DashScope |
| `deepseek-chat` | Structured FAI parsing | DeepSeek API |
| `PaddleOCR` (ch) | Bubble position locator | Local CPU/GPU |

## FAI Parsing Logic

The DeepSeek system prompt encodes Chinese battery cap drawing conventions:

| Field | Source | Default / Rule |
|-------|--------|----------------|
| `nominal` | Parsed value | Keep prefixes (Phi, R, M, C). Empty for GD&T |
| `tol_plus` | Upper tolerance | Default per GB/T 1804-f (0.5-6mm: +0.05, 6-30mm: +0.10, 30-120mm: +0.15) |
| `tol_minus` | Lower tolerance | Same defaults, sign-flipped |
| `cc_sc` | Significance | `/` default. `SC` for sealing/critical-fit. `CC` only for safety-critical |
| `description` | Feature description | Specific Chinese term (e.g. 顶盖片厚度, 注液孔直径) |
| `machine` | Measurement equipment | `MIC` micrometer, `CA` caliper, `HG` height gauge, `OMM` optical |
| `fixture` | Holding fixture | `Free` default |

## Configuration

`.env` file (copy from `.env.example`):

```env
DEEPSEEK_API_KEY=sk-...                                    # Required
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_API_KEY=sk-...                                        # Optional fallback
QWEN_MODEL_NAME=qwen-vl-max

# Optional remote Ollama (when no local GPU)
# OLLAMA_BASE_URL=https://ollama.com
# OLLAMA_API_KEY=...
```

Constants in `src/config.py`:

| Constant | Default | Purpose |
|----------|---------|---------|
| `PDF_DPI` | 300 | PDF render resolution |
| `LOCAL_VLM_TIMEOUT` | 120s | Ollama call ceiling |
| `DEEPSEEK_TIMEOUT` | 60s | DeepSeek API ceiling |
| `DEEPSEEK_MAX_RETRIES` | 3 | Retry on transient failures |
| `CORRECTIONS_MAX_EXAMPLES` | 5 | Few-shot examples per DeepSeek call |
| `MERGE_X_GAP` | 80px | Callout → text horizontal proximity |
| `MAX_CALLOUT_VALUE` | 999 | Reject implausible callout numbers |

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | HTML + embedded React (no build step) |
| Backend | FastAPI 0.128 + Uvicorn |
| Vision Model | MiniCPM-V 4B via Ollama (local) / Qwen-VL-Max (cloud) |
| Text Parser | DeepSeek Chat API |
| OCR | PaddleOCR 2.x (Chinese mode) |
| Vector PDF | pdfplumber + pypdfium2 |
| Image | OpenCV + Pillow |
| Database | SQLite (WAL mode) |
| Export | python-pptx + XlsxWriter |
| Runtime | Python 3.10+ (3.9 with `eval_type_backport`) |

## Limitations

- **VLM mispairs numbers and dimension text** on dense drawings (12+ callouts). See [V2 Roadmap](#future-development).
- **Two-digit callouts** (48, 49, 51) often misread. Manual correction trains the RAG store, but cold start is rough.
- **Title-block text** occasionally bleeds into callout detection despite content filtering.
- **Single-page focus** — multi-page PDFs are processed but no cross-page reasoning.
- **No detection confidence score** in current UI. All callouts surfaced equally; user must review every row.
- **Vector circle detection** assumes 4-Bezier-curve representation; some CAD exporters emit polygons or splines instead.

## Future Development

### Roadmap

```mermaid
timeline
    title Blueprint Vision Development Roadmap
    section v1.x (Current)
        Three-pipeline detection : RAG correction loop
        Template-based PPT export : Approval-gated review UI
    section v2.0 (Next)
        Qwen-VL-Max grounding : Spatial coordinate output
        Bubble ROI slicing : Per-callout VLM inference
        Evaluation harness : Ground-truth test set
    section v3.0 (Future)
        YOLO bubble detector : Finetuned on 50 labeled images
        Confidence scoring : Low-confidence row highlighting
        Multi-page reasoning : Cross-page dimension reference
    section v4.0 (Vision)
        Trainable from corrections.db : Image-patch supervision
        Auto-routing per drawing type : Battery cap, machined parts, sheet metal
        On-device deployment : Quantized model for tablet QA stations
```

### Planned Features

#### Near-term (v2.0)

| Feature | Description | Priority |
|---------|-------------|----------|
| Switch to Qwen-VL-Max | Replace MiniCPM-V 4B with cloud Qwen-VL-Max for higher recognition accuracy | High |
| Spatial grounding prompt | Force VLM to emit normalized bubble + text coordinates, validate proximity | High |
| Evaluation harness | 10-image ground-truth set + automated accuracy metric per error category | High |
| Bubble ROI slicing | Pre-detect bubbles with OpenCV, crop 200×200 ROI, run VLM per-bubble | Medium |
| Debug overlay UI | Visualize VLM input, OCR boxes, confidence per callout for diagnosis | Medium |
| Per-callout confidence | Combine VLM logprobs + OCR conf + pairing distance into one score | Medium |

#### Mid-term (v3.0)

| Feature | Description | Priority |
|---------|-------------|----------|
| YOLO bubble detector | Finetuned on ~50 labeled drawings, replaces heuristic circle finder | High |
| Multi-page reasoning | Cross-reference dimensions on a drawing's view sheets and detail sheets | Medium |
| Tolerance source detection | Identify which dimensions use GB/T 1804-f default vs explicit tolerance | Medium |
| GD&T symbol recognition | Parse flatness, concentricity, perpendicularity glyphs from drawings | Medium |
| Batch correction approval | Approve multiple callouts at once with shared edits | Low |

#### Long-term (v4.0)

| Feature | Description | Priority |
|---------|-------------|----------|
| Self-supervised training | Use corrections.db as labeled data to retrain detection model | Exploratory |
| Drawing-type routing | Auto-detect part family (battery cap, sheet metal, machined) and adjust prompts | Exploratory |
| On-device deployment | Quantized model running on tablet for shop-floor QA stations | Exploratory |
| MES / QMS integration | Push FAI data directly to Manufacturing Execution Systems | Exploratory |
| OCR-free vector reasoning | For 100% vector PDFs, skip OCR entirely and use geometric features | Exploratory |

### Architecture Evolution

```mermaid
graph LR
    subgraph Current["v1.x (Current)"]
        A1[MiniCPM-V 4B] --> A2[PaddleOCR]
        A2 --> A3[DeepSeek API]
        A3 --> A4[corrections.db]
    end

    subgraph Next["v2.0 (Next)"]
        B1[Qwen-VL-Max<br/>w/ grounding] --> B2[Bubble ROI slicer]
        B2 --> B3[DeepSeek API]
        B3 --> B4[corrections.db]
        B5[eval harness] -.-> B1
    end

    subgraph Future["v3.0+ (Future)"]
        C1[YOLO detector] --> C2[Qwen-VL-Max ROI]
        C2 --> C3[DeepSeek API]
        C3 --> C4[corrections.db]
        C5[Confidence scorer] --> C6[Active learning loop]
        C4 --> C6
        C6 --> C1
    end

    Current --> Next --> Future

    style Current fill:#FEF3C7,stroke:#D97706,stroke-width:2px
    style Next fill:#EFF6FF,stroke:#2563EB,stroke-width:2px
    style Future fill:#F0FDF4,stroke:#10B981,stroke-width:2px
```

### Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/my-feature`)
3. Set up the dev environment (`pip install -r requirements.txt`)
4. Run the server (`python run_web.py --no-browser`)
5. Submit a pull request
