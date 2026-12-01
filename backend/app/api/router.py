from fastapi import APIRouter

from app.api.desktop_config import router as desktop_router
from app.api.documents import router as documents_router
from app.api.learning_units import router as learning_units_router
from app.api.questions import router as questions_router
from app.api.weakness import router as weakness_router
from app.api.review_tasks import router as review_tasks_router
from app.api.recall import router as recall_router
from app.api.activities import router as activities_router
from app.api.agent import router as agent_router
from app.api.notes import router as notes_router
from app.api.goals import router as goals_router
from app.api.review_sessions import router as review_sessions_router
from app.api.workspaces import router as workspaces_router
from app.api.backups import router as backups_router
from app.api.artifacts import router as artifacts_router
from app.api.study_threads import router as study_threads_router
from app.api.objectives import router as objectives_router
from app.api.release import router as release_router

api_router = APIRouter(prefix="/api")
api_router.include_router(documents_router)
api_router.include_router(learning_units_router)
api_router.include_router(questions_router)
api_router.include_router(weakness_router)
api_router.include_router(desktop_router)
api_router.include_router(review_tasks_router)
api_router.include_router(recall_router)
api_router.include_router(activities_router)
api_router.include_router(agent_router)
api_router.include_router(notes_router)
api_router.include_router(goals_router)
api_router.include_router(review_sessions_router)
api_router.include_router(workspaces_router)
api_router.include_router(backups_router)
api_router.include_router(artifacts_router)
api_router.include_router(study_threads_router)
api_router.include_router(objectives_router)
api_router.include_router(release_router)
