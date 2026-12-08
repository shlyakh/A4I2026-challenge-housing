"""Register the team's Firestore session adapter with the ADK API server."""

from urllib.parse import urlsplit

from google.adk.cli.service_registry import get_service_registry

from session_state.adk_session_service import FirestoreSessionService


def firestore_session_factory(uri: str, **kwargs) -> FirestoreSessionService:
    return FirestoreSessionService(database=urlsplit(uri).netloc or "(default)")


get_service_registry().register_session_service("firestore", firestore_session_factory)
