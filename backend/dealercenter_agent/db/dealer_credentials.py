"""Where LoginTool's username/password actually come from — a DB row an
admin can set from the Integrations page, falling back to the original
DEALER_CENTER_USERNAME/PASSWORD env vars when nobody's touched the UI
yet, so existing deployments keep working unmodified."""

import os

from ..config import DBConfig
from .engine import get_session_factory
from .models import DealerCenterCredentials


def get_dealercenter_credentials(session_factory=None) -> tuple[str, str]:
    if session_factory is None:
        session_factory = get_session_factory(DBConfig())
    with session_factory() as session:
        row = session.query(DealerCenterCredentials).first()
        if row is None:
            return os.environ["DEALER_CENTER_USERNAME"], os.environ["DEALER_CENTER_PASSWORD"]
        return row.username, row.password
