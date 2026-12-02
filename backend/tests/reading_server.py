"""Isolated loopback server for frontend reading integration tests (no user DB)."""
import json
import os
import sys
from pathlib import Path

import uvicorn

from app import main
from app.storage import database
from env_isolation import isolated_test_data_directory

class ReadingServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            port = self.servers[0].sockets[0].getsockname()[1]
            print(f"READING_READY={port}", flush=True)


if __name__ == "__main__":
    with isolated_test_data_directory("zhifan-reading-test-") as directory:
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
            from app.services import model_access
            from fastapi.testclient import TestClient
            from model_support import StubModel
            from test_document_reading import fixed_input, upload_and_units

            client = TestClient(main.app)
            fixtures = {}
            for suffix in ("md", "docx", "pdf", "pptx"):
                document_id, units = upload_and_units(client, fixed_input(root, suffix))
                if suffix == "docx":
                    pristine_require = model_access.require_client
                    pristine_resolve = model_access.resolve
                    stub = StubModel()
                    model_access.require_client = lambda: (stub, "stub")
                    model_access.resolve = lambda: model_access.ModelAccess(
                        ready=True, client=stub, provenance="stub"
                    )
                    try:
                        gen = client.post(f"/api/learning-units/{units[0].id}/generate-questions")
                        assert gen.status_code == 200, gen.text
                    finally:
                        model_access.require_client = pristine_require
                        model_access.resolve = pristine_resolve
                fixtures[suffix] = {"documentId": document_id, "unitId": units[0].id,
                                    "chunkId": units[0].source_refs[0].chunkId}
            print("READING_FIXTURES=" + json.dumps(fixtures), flush=True)
        config = uvicorn.Config(main.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
        ReadingServer(config).run()
