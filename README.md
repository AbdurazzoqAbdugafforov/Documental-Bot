# DocuAI — Advanced AI Document Assistant for Telegram

**DocuAI** is a production-ready, modular, scalable Telegram AI document platform supporting **Uzbek (`uz`)**, **English (`en`)**, and **Russian (`ru`)**.

Users can summarize PDFs, chat with documents using grounded RAG retrieval, convert between document/image/spreadsheet formats, run multi-language OCR on scans and tables, translate full documents while preserving structure, and generate professional DOCX/PDF documents — all inside Telegram.

---

## Architecture Overview

```text
DocuAI/
├── app/
│   ├── api/                    # FastAPI Backend & Web Admin Dashboard (/admin)
│   │   ├── dependencies/       # Async DB session & constant-time Admin API Key auth
│   │   ├── routes/             # /health, /api/admin/*, /admin
│   │   └── main.py
│   ├── bot/                    # aiogram 3.x Telegram Bot
│   │   ├── filters/            # Admin authorization filter
│   │   ├── handlers/           # start, ai_pdf, converter, ocr, translator, generator
│   │   ├── keyboards/          # Inline keyboards for all workflows
│   │   ├── middlewares/        # User registration, block check, rate limiting, DB session
│   │   ├── states.py           # FSM state groups
│   │   ├── utils.py            # Secure Telegram file download, validation, output registration
│   │   └── main.py
│   ├── core/                   # Settings, security/MIME checks, secret-redacting logging, i18n, rate limiter
│   ├── database/               # SQLAlchemy 2.0 async engine, 9 normalized models, repositories, Alembic
│   │   ├── models/             # users, plans, subscriptions, documents, processing_jobs, usage_logs, transactions, announcements, system_settings
│   │   ├── repositories/       # Data access with strict user ownership & daily quota checks
│   │   └── migrations/         # Alembic migrations
│   ├── locales/                # en.json, uz.json, ru.json
│   ├── services/
│   │   ├── ai/                 # Provider-independent AI (Groq, OpenRouter, Gemini, Ollama, OpenAI-compat) + RAG (Embeddings + BM25 fallback)
│   │   ├── pdf/                # Summarization, grounded Q&A, key points, entities, explanations, multi-doc analysis
│   │   ├── converter/          # PDF↔DOCX, PDF→JPG, JPG/PNG→PDF, XLSX→PDF, Merge, Split, Compress, Rotate, Extract
│   │   ├── ocr/                # Image→Text, Scanned PDF→Text, Image→DOCX, Table→XLSX (UZ/EN/RU)
│   │   ├── translator/         # Text & structured document translation (DOCX/PDF/TXT + page selection)
│   │   └── generator/          # CV, Cover Letter, Business Letter, Application, Invoice, Report, Meeting Summary, Proposal (DOCX & PDF)
│   ├── workers/                # Celery + Redis background tasks & scheduled temp cleanup (Celery Beat)
│   └── utils/                  # Page range parser, LibreOffice & Unicode font helpers
├── docker/entrypoint.sh
├── tests/
│   ├── unit/                   # Security, i18n, converter, AI failover, RAG, translator, generator
│   └── integration/            # DB models, quotas, ownership isolation, FastAPI Admin API
├── alembic.ini
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Core Features

| Module | Capabilities |
|---|---|
| **AI PDF Assistant** | Short/Medium/Detailed summaries, grounded RAG Q&A chat (never invents facts absent from the PDF), key points, names/dates/numbers extraction, difficult text explanation, multi-PDF comparison |
| **File Converter** | PDF→DOCX, DOCX→PDF, PDF→JPG, JPG→PDF, PNG→PDF, XLSX→PDF, Merge PDFs, Split PDF, Compress PDF, Rotate PDF, Extract Pages (works 100% even if AI is unavailable) |
| **OCR Scanner** | Image→Text, Scanned PDF→Text, Image→DOCX, Table Extraction→XLSX in **Uzbek, English, and Russian** |
| **AI Translator** | Text translation + full DOCX/PDF/TXT document translation preserving headings/tables and optional page selection |
| **Document Generator** | Professional CV/Resume, Cover Letter, Business Letter, Application, Invoice, Report, Meeting Summary, Project Proposal exported to **DOCX and PDF** |
| **User & Subscription System** | Auto-registration by Telegram ID, language preferences, **FREE / PRO / BUSINESS** plans, DB-configurable daily limits & file size caps, personal file history with strict ownership checks |
| **Admin Panel** | Built-in Web Dashboard (`/admin`) + REST API (`/api/admin/*`) + Telegram `/broadcast` & Admin summary: stats, user search, block/unblock, plan switching, editable limits, announcements, error logs, health |
| **Security** | Extension allowlist + executable denylist, magic-byte & MIME validation, filename sanitization, path-traversal protection, isolated per-user storage, automatic temp cleanup, rate limiting, secret-redacting logs |

---

## Windows Installation Guide (Exact Step-by-Step)

### 1. Prerequisites
1. **Python 3.12+** — Download from https://www.python.org/downloads/windows/ and check **"Add python.exe to PATH"**.
2. **Git** — https://git-scm.com/download/win
3. **(Optional for full local OCR)** **Tesseract OCR for Windows**:
   - Download the installer from: https://github.com/UB-Mannheim/tesseract/wiki
   - Install to `C:\Program Files\Tesseract-OCR\`.
   - **Install Uzbek & Russian OCR language packs**:
     - During installation, expand **"Additional language data (download)"** and select **Uzbek (`uzb`)**, **Uzbek - Cyrillic (`uzb_cyrl`)**, **Russian (`rus`)**, and **English (`eng`)**.
     - Or download `.traineddata` files manually from https://github.com/tesseract-ocr/tessdata_best and place `uzb.traineddata`, `uzb_cyrl.traineddata`, `rus.traineddata`, `eng.traineddata` into `C:\Program Files\Tesseract-OCR\tessdata\`.
   - Add `C:\Program Files\Tesseract-OCR` to your Windows `PATH` (or set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` in `.env`).
4. **(Optional for high-fidelity Office→PDF)** **LibreOffice**:
   - Download from https://www.libreoffice.org/download/download-libreoffice/
   - Note: Even without LibreOffice installed, DocuAI includes a built-in pure-Python Unicode PDF fallback for DOCX→PDF and XLSX→PDF.
5. **(Optional for local free AI)** **Ollama**:
   - Download from https://ollama.com/download/windows
   - Pull a model:
     ```powershell
     ollama pull llama3.2
     ollama pull nomic-embed-text
     ```

### 2. Clone & Set Up Virtual Environment (PowerShell)
```powershell
cd "C:\Users\acer\Documents\Document Bot"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables
```powershell
Copy-Item .env.example .env
notepad .env
```
Fill in at minimum:
- `TELEGRAM_BOT_TOKEN` — Create a bot via `@BotFather` in Telegram.
- `ADMIN_TELEGRAM_IDS` — Your numeric Telegram ID (get it from `@userinfobot`).
- `ADMIN_API_KEY` — A strong random secret key for the FastAPI Admin Panel.
- **Database**:
  - For quick local testing without PostgreSQL:
    ```env
    DATABASE_URL=sqlite+aiosqlite:///./storage/docuai.db
    DATABASE_URL_SYNC=sqlite:///./storage/docuai.db
    ```
  - For PostgreSQL (production):
    ```env
    DATABASE_URL=postgresql+asyncpg://docuai:docuai_password@localhost:5432/docuai
    DATABASE_URL_SYNC=postgresql+psycopg2://docuai:docuai_password@localhost:5432/docuai
    ```
- **AI Providers** (configure one or more; DocuAI automatically fails over in `AI_PROVIDER_PRIORITY` order):
  - **Groq (Free tier)**: set `GROQ_API_KEY`
  - **OpenRouter (Free models)**: set `OPENROUTER_API_KEY`
  - **Google Gemini (Free tier)**: set `GEMINI_API_KEY`
  - **Ollama (100% Local & Free)**: keep `OLLAMA_BASE_URL=http://localhost:11434`

### 4. Run Database Migrations
```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

### 5. Run the Backend API & Admin Panel
Open a PowerShell terminal:
```powershell
.\.venv\Scripts\uvicorn.exe app.api.main:app --host 0.0.0.0 --port 8000 --reload
```
- Health check: http://localhost:8000/health
- Interactive API docs: http://localhost:8000/docs
- **Web Admin Panel**: http://localhost:8000/admin (enter your `ADMIN_API_KEY` from `.env`)

### 6. Run the Telegram Bot
Open a second PowerShell terminal:
```powershell
.\.venv\Scripts\python.exe -m app.bot.main
```

### 7. (Optional) Run Celery Worker & Beat (Requires Redis)
```powershell
.\.venv\Scripts\celery.exe -A app.workers.celery_app:celery_app worker --loglevel=info --pool=solo
.\.venv\Scripts\celery.exe -A app.workers.celery_app:celery_app beat --loglevel=info
```

---

## Docker Compose Deployment (Recommended for Production)

Docker includes PostgreSQL 16, Redis 7, Tesseract OCR with **Uzbek, English, and Russian** language packs, LibreOffice headless, Unicode fonts, FastAPI API, Telegram Bot, Celery Worker, and Celery Beat out of the box.

1. Copy `.env.example` to `.env` and fill in `TELEGRAM_BOT_TOKEN`, `ADMIN_TELEGRAM_IDS`, `ADMIN_API_KEY`, and your chosen AI provider key(s).
2. Start the full stack:
   ```powershell
   docker compose up --build -d
   ```
3. To also start local **Ollama** in Docker:
   ```powershell
   docker compose --profile local-ai up --build -d
   docker compose exec ollama ollama pull llama3.2
   ```
4. View logs:
   ```powershell
   docker compose logs -f bot api worker
   ```

---

## Running Automated Tests

```powershell
.\.venv\Scripts\pytest.exe tests/
```

---

## Security Notes
- Never commit `.env` to version control.
- Uploaded files are validated by extension, size limit, magic bytes, and MIME type, and are never executed.
- All file downloads and deletions verify strict user ownership (`document.user_id == current_user.id`).
- Secrets and API tokens are automatically redacted from structured logs.
