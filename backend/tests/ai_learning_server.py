"""Real local HTTP server with an isolated controlled model; never user config/data."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from fastapi.testclient import TestClient

from app import main
from app.services import ai_learning_service as ai
from app.services import desktop_config_service as settings
from app.storage import database
from tests.test_ai_learning_tasks import MockModel
from tests.test_document_reading import fixed_input, upload_and_units
from tests.env_isolation import isolated_test_data_directory

if __name__ == '__main__':
    with isolated_test_data_directory('zhifan-ai-task-test-') as directory:
        root = Path(directory)
        database.get_default_data_dir = lambda: root
        database.get_default_database_path = lambda: root / 'index' / 'zhifan.sqlite3'
        main.get_default_database_path = database.get_default_database_path
        settings.CONFIG_DIR = root / 'config'
        settings.CONFIG_FILE = root / 'config' / 'config.json'
        for name in ('ZHIFAN_DESKTOP_MODE', 'DEEPSEEK_API_KEY', 'ZHIFAN_LLM_API_KEY', 'OPENAI_API_KEY'):
            os.environ.pop(name, None)
        mock = MockModel()
        ai._configured_client = lambda: (mock, 'controlled-mock')
        fixtures = {}
        for suffix in ('md', 'docx', 'pdf', 'pptx'):
            doc, units = upload_and_units(TestClient(main.app), fixed_input(root, suffix))
            fixtures[suffix] = {'documentId': doc, 'unitId': units[0].id, 'chunkId': units[0].source_refs[0].chunkId}
        print('READING_FIXTURES=' + json.dumps(fixtures), flush=True)
        uvicorn.run(main.app, host='127.0.0.1', port=int(sys.argv[1]), log_level='warning')
