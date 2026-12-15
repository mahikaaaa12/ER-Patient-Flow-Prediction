from .supervised_router import router as supervised_router
from .unsupervised_router import router as unsupervised_router
from .deep_learning_router import router as deep_learning_router
from .overview_router import router as overview_router
from .orchestrator_router import router as orchestrator_router
from .auth_router import router as auth_router
from .facility_router import router as facility_router
from .history_router import router as history_router

__all__ = [
    "supervised_router",
    "unsupervised_router",
    "deep_learning_router",
    "overview_router",
    "orchestrator_router",
    "auth_router",
    "facility_router",
    "history_router",
]
