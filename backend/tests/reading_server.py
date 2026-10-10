"""Isolated loopback server for frontend reading integration tests (no user DB)."""
import json
import os
import sys
import tempfile
from pathlib import Path

import uvicorn

from app import main
from app.storage import database

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="zhifan-reading-test-") as directory:
        root = Path(directory)
        database.get_default_data_dir = lambda: root
        database.get_default_database_path = lambda: root / "index" / "zhifan.sqlite3"
        main.get_default_database_path = database.get_default_database_path
        os.environ.pop("ZHIFAN_DESKTOP_MODE", None)
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ.pop("ZHIFAN_LLM_API_KEY", None)
        os.environ.pop("OPENAI_API_KEY", None)
        if "--fixtures" in sys.argv:
            # Reuse the exact deterministic four-format API fixtures, not any
            # developer/user learning database or configured provider.
            from fastapi.testclient import TestClient
            from test_document_reading import fixed_input, upload_and_units

            fixtures = {}
            for suffix in ("md", "docx", "pdf", "pptx"):
                document_id, units = upload_and_units(TestClient(main.app), fixed_input(root, suffix))
                fixtures[suffix] = {"documentId": document_id, "unitId": units[0].id,
                                    "chunkId": units[0].source_refs[0].chunkId}
            print("READING_FIXTURES=" + json.dumps(fixtures), flush=True)
        uvicorn.run(main.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
