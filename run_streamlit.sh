#!/usr/bin/env bash
set -euo pipefail

if [ -f ".env" ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
else
    echo "Warning: .env not found; using current environment." >&2
fi

python -c "from camp_news.db import ensure_schema; ensure_schema()"
streamlit run streamlit_app.py
